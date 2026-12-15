"""Phase 3: structure-aware (heading-based) chunking with recursive fallback, no overlap, plus metadata.

Method (PRD §5.1):
  1. Split the main content at H1–H3 headings: each section is a candidate passage.
     H4–H6 stay inside their section as text.
  2. Sections under 40 words are merged into the following section (or the previous one, if
     they're last). Both heading paths are kept. Heading-only sections with no text are dropped:
     their heading already appears in the next section's path when it is a parent.
     Exception (not in the PRD): a section under a *question* heading with at least 15 words is
     kept on its own. A short, direct answer to a question heading is the most quotable kind of
     passage (think FAQ answers); merging it would hide exactly what the audit should reward.
  3. Sections over 300 words are split at paragraph boundaries, then sentence boundaries, then
     (for one giant run-on sentence) by word count, aiming for even pieces of 120–300 words.
  4. Exact repeats are dropped (pages often render the same block several times for mobile,
     desktop or carousels; a repeat would count twice in relevance and specificity).
  5. At most 60 chunks per page; the tail is dropped and reported.

Why heading-based, not fixed-size: fixed windows cut mid-thought. GEO asks whether a passage
stands on its own, so the audit must see passages the way the author structured them.
Why not semantic chunking: headings already mark topic boundaries; semantic splitting would cost
extra embedding calls for no clear gain on one page.
Why no overlap: each chunk is scored as a standalone unit. Overlap would repeat sentences across
chunks, inflate "how many passages answer the query", and hide a passage that only makes sense
with its neighbour, which is exactly the weakness being audited.

The heading path leaves out the page's first H1 (it is the page title and would prefix every
chunk); it is kept only for the text that sits directly under it. Text before any heading has
an empty path.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from core.extract import count_words, markdown_to_text
from core.text import has_numbers, is_question

MAX_WORDS = 300
TARGET_MIN_WORDS = 120
MIN_SECTION_WORDS = 40
MIN_QUESTION_ANSWER_WORDS = 15  # short answers under question headings stay standalone
MAX_CHUNKS = 60

_HEADING_LINE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_LIST_LINE = re.compile(r"^\s*([-*+]|\d+[.)])\s+", re.M)
_SENTENCE_END = re.compile(r"(?<=[.!?…])[\"”’)\]]*\s+(?=[\"“‘(\[]?[A-Z0-9])")
_PARAGRAPH = re.compile(r"\n\s*\n")


@dataclass
class Section:
    path: list[str]  # heading texts from the top level down to this section's own heading
    level: int  # level of this section's own heading; 0 for text before any heading
    body: str  # markdown under the heading, up to the next H1–H3
    merged_paths: list[list[str]] = field(default_factory=list)

    @property
    def words(self) -> int:
        return count_words(markdown_to_text(self.body))

    @property
    def too_small(self) -> bool:
        n = self.words
        if n >= MIN_SECTION_WORDS:
            return False
        is_answer = self.level > 0 and bool(self.path) and is_question(self.path[-1])
        return not (is_answer and n >= MIN_QUESTION_ANSWER_WORDS)


@dataclass
class ChunkResult:
    chunks: list[dict]
    total_before_cap: int
    truncated: int
    duplicates_removed: int
    warnings: list[str]


# ---------------------------------------------------------------- 1. sections


def split_sections(markdown: str) -> list[Section]:
    """Cut markdown at H1–H3 lines, tracking the heading path with a stack."""
    stack: list[tuple[int, str]] = []
    main_h1: str | None = None
    sections: list[Section] = []
    current = Section(path=[], level=0, body="")

    for line in markdown.splitlines():
        m = _HEADING_LINE.match(line)
        level = len(m.group(1)) if m else 0
        if not m or level > 3:
            current.body += line + "\n"
            continue
        sections.append(current)
        text = markdown_to_text(m.group(2)) or m.group(2).strip()
        while stack and stack[-1][0] >= level:
            stack.pop()
        stack.append((level, text))
        if level == 1 and main_h1 is None:
            main_h1 = text
        path = [t for lvl, t in stack if not (lvl == 1 and t == main_h1)] or [text]
        current = Section(path=path, level=level, body="")
    sections.append(current)

    for s in sections:
        s.body = s.body.strip()
    # Text before the first heading keeps an empty path. (It used to borrow the first H1, but on
    # pages where that H1 comes later, e.g. a customer-story heading on stripe.com, it mislabelled
    # the hero text.)
    return [s for s in sections if s.body]  # heading-only sections carry no text


# ---------------------------------------------------------------- 2. merge small sections


def _join(a: Section, b: Section) -> Section:
    """Merge b into a. b's heading goes into the text so the merged passage still reads right."""
    b_heading = b.path[-1] if b.path and b.level else None
    body = a.body + "\n\n" + (f"{'#' * max(b.level, 2)} {b_heading}\n\n" if b_heading else "") + b.body
    return Section(path=a.path, level=a.level, body=body,
                   merged_paths=[*(a.merged_paths or [a.path]), *(b.merged_paths or [b.path])])


def merge_small(sections: list[Section]) -> list[Section]:
    out: list[Section] = []
    pending: Section | None = None
    for s in sections:
        if pending is not None:
            s = _join(pending, s)
            pending = None
        if s.too_small:
            pending = s  # carry forward into the next section
        else:
            out.append(s)
    if pending is not None:  # small last section: fold into the previous one
        if out:
            out[-1] = _join(out[-1], pending)
        else:
            out.append(pending)
    return out


# ---------------------------------------------------------------- 3. split large sections


def _units(text: str) -> list[str]:
    """Break text into pieces no longer than MAX_WORDS: paragraphs, then sentences, then words."""
    units: list[str] = []
    for para in (p.strip() for p in _PARAGRAPH.split(text)):
        if not para:
            continue
        if count_words(markdown_to_text(para)) <= MAX_WORDS:
            units.append(para)
            continue
        for sentence in _SENTENCE_END.split(para):
            if count_words(markdown_to_text(sentence)) <= MAX_WORDS:
                units.append(sentence)
            else:  # one giant run-on sentence: fall back to word windows
                words = sentence.split()
                units.extend(" ".join(words[i:i + MAX_WORDS]) for i in range(0, len(words), MAX_WORDS))
    return units


def split_large(section: Section) -> list[str]:
    """Pack units greedily into pieces of roughly equal size, none over MAX_WORDS."""
    total = section.words
    if total <= MAX_WORDS:
        return [section.body]
    target = max(TARGET_MIN_WORDS, total / math.ceil(total / MAX_WORDS))
    pieces: list[str] = []
    current: list[str] = []
    current_words = 0
    for unit in _units(section.body):
        n = count_words(markdown_to_text(unit))
        if current and (current_words + n > MAX_WORDS or current_words >= target):
            pieces.append("\n\n".join(current))
            current, current_words = [], 0
        current.append(unit)
        current_words += n
    if current:
        pieces.append("\n\n".join(current))
    return pieces


# ---------------------------------------------------------------- 4. metadata + cap


def chunk(markdown: str) -> ChunkResult:
    sections = merge_small(split_sections(markdown))
    chunks: list[dict] = []
    seen: set[str] = set()
    duplicates = 0
    for s in sections:
        heading = s.path[-1] if s.path else ""
        for piece in split_large(s):
            text = markdown_to_text(piece)
            key = " ".join(text.lower().split())
            if key in seen:
                duplicates += 1
                continue
            seen.add(key)
            chunks.append({
                "id": len(chunks),
                "heading_path": list(s.path),
                "heading_level": s.level,
                "heading_is_question": bool(heading) and s.level > 0 and is_question(heading),
                "position": len(chunks),
                "word_count": count_words(text),
                "has_numbers": has_numbers(text),
                "has_list": bool(_LIST_LINE.search(piece)),
                "merged_paths": [list(p) for p in s.merged_paths],
                "text": text,
            })

    total = len(chunks)
    warnings = []
    if total > MAX_CHUNKS:
        warnings.append(f"Page split into {total} passages; only the first {MAX_CHUNKS} were analysed.")
        chunks = chunks[:MAX_CHUNKS]
    return ChunkResult(chunks=chunks, total_before_cap=total, truncated=total - len(chunks),
                       duplicates_removed=duplicates, warnings=warnings)


def embedding_text(c: dict) -> str:
    """What gets embedded in Phase 4: '{last heading}: {chunk text}' (PRD §5.4)."""
    return f"{c['heading_path'][-1]}: {c['text']}" if c["heading_path"] else c["text"]
