"""Small text tests shared by rules (Phase 2) and chunk metadata (Phase 3)."""

from __future__ import annotations

import re

# A "specific" number: a stat, price, percentage, count or measurement.
# Bare years (1999, 2026) and list numbering ("1.", "Step 3") are not evidence, so they don't count.
_YEAR = re.compile(r"^(1[89]|20)\d{2}$")
_NUMBER = re.compile(r"(?<![\w.])([$€£₹]\s?)?(\d[\d,]*(?:\.\d+)?)(\s?(%|percent\b|x\b|k\b|m\b|bn\b|million\b|billion\b|thousand\b))?", re.I)
_STEP = re.compile(r"\b(step|part|chapter|section|phase|day|week|no\.?)\s+\d+\b", re.I)

# Wh-words make a question on their own ("How to choose a CRM").
WH_WORDS = {"how", "what", "why", "when", "where", "which", "who", "whom", "whose"}
# Auxiliaries also start commands ("Do not share with others", "Can't miss"), so they only
# count when the heading ends with "?".


def has_numbers(text: str) -> bool:
    """True if the text contains at least one specific number (not just a year or a step number)."""
    cleaned = _STEP.sub(" ", text)
    for m in _NUMBER.finditer(cleaned):
        currency, digits, unit = m.group(1), m.group(2), m.group(3)
        if currency or unit:
            return True
        if _YEAR.match(digits.replace(",", "")):
            continue
        # skip list numbering at the start of a line ("1. Do this")
        start = m.start()
        line_start = cleaned.rfind("\n", 0, start) + 1
        rest = cleaned[m.end():m.end() + 2]
        if cleaned[line_start:start].strip() == "" and rest[:1] in (".", ")"):
            continue
        return True
    return False


def is_question(heading: str) -> bool:
    """A heading phrased as a question: ends with '?', or starts with a wh-word (3+ words).

    "What we do" still matches. Accepted as a known false positive: the heading at least frames
    the section around a question-shaped phrase.
    """
    text = heading.strip()
    if text.endswith("?"):
        return True
    first = re.split(r"[\s,:]+", text.lower(), maxsplit=1)[0] if text else ""
    return first in WH_WORDS and len(text.split()) >= 3
