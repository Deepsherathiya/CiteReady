"""Phase 2: deterministic rule checks (no LLM). Each returns {id, label, status, detail, value}.

Why rules before the LLM: they are free, instant, testable with fixtures, give the same answer
every run, and page text can't talk them into a different result (no prompt injection).
The LLM is kept for what rules can't judge: meaning, coverage, rewriting.

Status policy:
  fail  a basic signal is missing entirely (no title, no H1, no structured data, no author...)
  warn  present but outside convention, only guessed from text, or a clear GEO opportunity
  pass  meets the condition

Length thresholds (title 10–60, meta description 50–160) are common SEO conventions, not GEO
research findings. Specificity and depth bands are v1 design heuristics, to be revisited with
the eval set.

`value` carries the raw measurement (a count, ratio or length) so scoring (Phase 6) can use it
without re-computing anything.
"""

from __future__ import annotations

import re

from core.extract import Extracted, count_words
from core.text import has_numbers, is_question

TITLE_MIN, TITLE_MAX = 10, 60
META_MIN, META_MAX = 50, 160
SPECIFIC_PASS, SPECIFIC_WARN = 0.40, 0.20  # share of passages with a specific number
DEPTH_FAIL, DEPTH_WARN = 150, 300  # main-text words
PASSAGE_MIN_WORDS = 15  # paragraph fallback for specificity until chunks exist

_FAQ_HEADING = re.compile(r"\b(faqs?|frequently asked|common questions)\b", re.I)
_FAQ_TYPES = {"FAQPage", "QAPage"}


def _rule(id_: str, label: str, status: str, detail: str, value=None) -> dict:
    return {"id": id_, "label": label, "status": status, "detail": detail, "value": value}


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


# ---------------------------------------------------------------- individual checks


def check_title(title: str | None) -> dict:
    label = f"Title present, {TITLE_MIN}–{TITLE_MAX} characters"
    if not title:
        return _rule("title", label, "fail", "No <title> found", 0)
    n = len(title)
    if n < TITLE_MIN:
        return _rule("title", label, "warn", f"{n} characters: too short to describe the page", n)
    if n > TITLE_MAX:
        return _rule("title", label, "warn", f"{n} characters: likely cut off in results", n)
    return _rule("title", label, "pass", f"{n} characters", n)


def check_meta_description(desc: str | None) -> dict:
    label = f"Meta description, {META_MIN}–{META_MAX} characters"
    if not desc:
        return _rule("meta_description", label, "fail", "No meta description found", 0)
    n = len(desc)
    if n < META_MIN:
        return _rule("meta_description", label, "warn", f"{n} characters: too short to summarise the page", n)
    if n > META_MAX:
        return _rule("meta_description", label, "warn", f"{n} characters: likely cut off", n)
    return _rule("meta_description", label, "pass", f"{n} characters", n)


def check_single_h1(headings: list[dict]) -> dict:
    label = "Exactly one H1"
    h1s = [h["text"] for h in headings if h["level"] == 1]
    if not h1s:
        return _rule("single_h1", label, "fail", "No H1 found", 0)
    if len(h1s) > 1:
        distinct = list(dict.fromkeys(h1s))
        shown = "; ".join(f"“{t[:50]}”" for t in distinct[:3])
        extra = " (some repeated, often mobile/desktop copies of one banner)" if len(distinct) < len(h1s) else ""
        return _rule("single_h1", label, "warn", f"{len(h1s)} H1s found{extra}: {shown}", len(h1s))
    return _rule("single_h1", label, "pass", "1 found", 1)


def check_heading_hierarchy(headings: list[dict]) -> dict:
    """No skipped levels going deeper (H1 → H3 with no H2 between). Going back up is fine."""
    label = "Heading hierarchy has no skipped levels"
    if not headings:
        return _rule("heading_hierarchy", label, "fail", "No H1–H3 headings found", 0)
    skips = []
    prev = 1  # a page is expected to start at H1, so a leading H3 counts as a skip
    for h in headings:
        if h["level"] > prev + 1:
            skips.append(f"H{prev} → H{h['level']} at “{h['text'][:40]}”")
        prev = h["level"]
    if skips:
        more = f" (+{len(skips) - 2} more)" if len(skips) > 2 else ""
        return _rule("heading_hierarchy", label, "warn", "; ".join(skips[:2]) + more, len(skips))
    return _rule("heading_hierarchy", label, "pass", f"{_plural(len(headings), 'heading')}, no skips", 0)


def check_question_headings(headings: list[dict]) -> dict:
    label = "At least one H2/H3 phrased as a question"
    questions = [h["text"] for h in headings if h["level"] in (2, 3) and is_question(h["text"])]
    if not questions:
        return _rule("question_headings", label, "warn",
                     "No question-style H2/H3: answer engines match questions to headings", 0)
    return _rule("question_headings", label, "pass",
                 f"{len(questions)} found, e.g. “{questions[0][:60]}”", len(questions))


def check_faq(headings: list[dict], jsonld_types: list[str]) -> dict:
    label = "FAQ section or FAQPage schema"
    schema = sorted(_FAQ_TYPES & set(jsonld_types))
    section = next((h["text"] for h in headings if _FAQ_HEADING.search(h["text"])), None)
    if schema and section:
        return _rule("faq", label, "pass", f"{schema[0]} schema and “{section[:40]}” section", 2)
    if schema:
        return _rule("faq", label, "pass", f"{schema[0]} schema", 1)
    if section:
        return _rule("faq", label, "pass", f"“{section[:40]}” section (no FAQPage schema)", 1)
    return _rule("faq", label, "warn", "No FAQ section or FAQPage schema", 0)


def check_structured_data(jsonld_types: list[str]) -> dict:
    label = "Structured data (JSON-LD)"
    if not jsonld_types:
        return _rule("structured_data", label, "fail", "No JSON-LD found", 0)
    shown = ", ".join(jsonld_types[:6]) + (f" +{len(jsonld_types) - 6} more" if len(jsonld_types) > 6 else "")
    return _rule("structured_data", label, "pass", shown, len(jsonld_types))


_SOURCE_LABEL = {"jsonld": "JSON-LD", "meta": "meta tag", "rel": "rel=author link"}


def check_author(author: str | None, source: str | None) -> dict:
    label = "Author signal"
    if not author:
        return _rule("author", label, "fail", "No author found", None)
    if source == "heuristic":
        return _rule("author", label, "warn",
                     f"“{author[:40]}” guessed from page text; not in markup crawlers read", source)
    return _rule("author", label, "pass", f"“{author[:40]}” from {_SOURCE_LABEL.get(source, source)}", source)


def check_date(published: str | None, modified: str | None, sources: dict) -> dict:
    label = "Published or updated date"
    found = [(kind, value, sources.get(kind)) for kind, value in (("published", published), ("modified", modified)) if value]
    if not found:
        return _rule("date", label, "fail", "No published or updated date found", None)
    marked = [f for f in found if f[2] != "heuristic"]
    if marked:
        parts = [f"{kind} {value[:10]} ({_SOURCE_LABEL.get(src, src)})" for kind, value, src in marked]
        return _rule("date", label, "pass", "; ".join(parts), marked[0][2])
    kind, value, _ = found[0]
    return _rule("date", label, "warn", f"{kind} {value[:10]} guessed from page text; not in markup", "heuristic")


def passages_from_markdown(md: str) -> list[str]:
    """Paragraph-level passages, used for specificity until Phase 3 chunks replace them."""
    blocks = [b.strip() for b in re.split(r"\n\s*\n", md)]
    return [b for b in blocks if not b.startswith("#") and count_words(b) >= PASSAGE_MIN_WORDS]


def check_specificity(passages: list[str]) -> dict:
    label = "Specific numbers and stats in passages"
    if not passages:
        return _rule("specificity", label, "fail", "No passages to check", 0.0)
    with_numbers = sum(has_numbers(p) for p in passages)
    ratio = with_numbers / len(passages)
    detail = f"{with_numbers} of {len(passages)} passages ({ratio:.0%}) contain a figure"
    status = "pass" if ratio >= SPECIFIC_PASS else "warn" if ratio >= SPECIFIC_WARN else "fail"
    return _rule("specificity", label, status, detail, round(ratio, 3))


def check_outbound_citations(outbound_links: int) -> dict:
    label = "Cites outside sources"
    if outbound_links == 0:
        return _rule("outbound_citations", label, "warn", "No links to other sites in the main content", 0)
    return _rule("outbound_citations", label, "pass",
                 f"{_plural(outbound_links, 'outbound link')} in the main content", outbound_links)


def check_content_depth(word_count: int) -> dict:
    label = "Content depth"
    if word_count < DEPTH_FAIL:
        return _rule("content_depth", label, "fail", f"{word_count} words: thin", word_count)
    if word_count < DEPTH_WARN:
        return _rule("content_depth", label, "warn", f"{word_count} words: short", word_count)
    band = "long" if word_count >= 2000 else "in-depth" if word_count >= 800 else "medium"
    return _rule("content_depth", label, "pass", f"{word_count} words: {band}", word_count)


# ---------------------------------------------------------------- all rules


def run_rules(page: Extracted, chunks: list[dict] | None = None) -> list[dict]:
    """All checks in PRD §4.3 order. Pass `chunks` once Phase 3 exists; until then paragraphs are used."""
    passages = [c["text"] for c in chunks] if chunks is not None else passages_from_markdown(page.main_markdown)
    return [
        check_title(page.title),
        check_meta_description(page.meta_description),
        check_single_h1(page.headings),
        check_heading_hierarchy(page.headings),
        check_question_headings(page.headings),
        check_faq(page.headings, page.jsonld_types),
        check_structured_data(page.jsonld_types),
        check_author(page.author, page.signal_sources.get("author")),
        check_date(page.published, page.modified, page.signal_sources),
        check_specificity(passages),
        check_outbound_citations(page.outbound_links),
        check_content_depth(page.word_count),
    ]


def summarize(rules: list[dict]) -> str:
    """Compact text form for the LLM prompt (Phase 5)."""
    return "\n".join(f"[{r['status'].upper()}] {r['label']}: {r['detail']}" for r in rules)
