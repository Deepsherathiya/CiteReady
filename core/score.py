"""Phase 6: GEO Readiness Score from weighted, explainable components.

The score is never a number the LLM writes. It is the sum of small, named items, each computed
from a rule result, a retrieval measurement or a *checked* LLM field (verified quotes, a boolean
verdict, a list length). Every item is returned with its points, its maximum and why, so any
total can be explained line by line.

Weights (PRD §6.3) are v1 design heuristics, not research findings:
  relevance 25 · structure 25 · evidence 20 · credibility 15 · coverage 15

Relevance thresholds are PROVISIONAL until calibrated on the labelled eval set (Phase 9). Set
from the Phase 4 measurements: on four real pages the best passage scored 0.70–0.79 cosine and
the median chunk 0.64–0.71, so raw cosine has a high floor and only the upper band carries signal.

When the LLM (or the embedding API) is unavailable, the items that depend on it are marked
"not assessed": they earn nothing and are removed from `max_available`, so the UI can show
"52 of 75 assessable points" instead of silently punishing the page.
"""

from __future__ import annotations

WEIGHTS = {"relevance": 25, "structure": 25, "evidence": 20, "credibility": 15, "coverage": 15}

# --- relevance calibration (eval run 20261215-222423-baseline, 17 hand-labelled pages, 1 annotator)
# Top cosine ranged 0.67–0.77 across all pages, so the ramp spans that band instead of the old guess
# (0.60–0.80). STRONG_MATCH is the Youden-J cut-off separating labelled best passages from the rest
# (TPR 0.92, FPR 0.27, AUC 0.85). Small sample: re-check as labels grow.
COSINE_FLOOR = 0.67  # lowest top cosine seen on any page
COSINE_CEIL = 0.77  # highest top cosine on a page you labelled as answering the query
STRONG_MATCH = 0.70
CALIBRATED = True

CHUNK_BAND = (40, 300)  # words; passages in this band stand alone well


def _item(label: str, points: float | None, max_points: float, detail: str) -> dict:
    """points=None means "not assessed" (a model was unavailable)."""
    return {"label": label, "points": None if points is None else round(points, 2),
            "max": max_points, "detail": detail}


def _status_points(status: str, max_points: float) -> float:
    return {"pass": max_points, "warn": max_points / 2, "fail": 0.0}[status]


def _ramp(value: float, low: float, high: float) -> float:
    """0 at or below `low`, 1 at or above `high`, linear between."""
    if high <= low:
        return 1.0 if value >= high else 0.0
    return min(1.0, max(0.0, (value - low) / (high - low)))


# ---------------------------------------------------------------- components


def relevance_items(ranking: list[dict] | None, analysis: dict | None) -> list[dict]:
    items = []
    if ranking:
        top = ranking[0]["relevance"]
        items.append(_item("Best passage match strength", 10 * _ramp(top, COSINE_FLOOR, COSINE_CEIL), 10,
                           f"top cosine {top:.3f} (0 pts at ≤{COSINE_FLOOR}, full at ≥{COSINE_CEIL})"))
        strong = sum(r["relevance"] >= STRONG_MATCH for r in ranking)
        pts = {0: 0, 1: 3, 2: 4}.get(strong, 5)
        items.append(_item("Passages that strongly match", pts, 5,
                           f"{strong} passage{'s' if strong != 1 else ''} at ≥{STRONG_MATCH} cosine"))
    else:
        items.append(_item("Best passage match strength", None, 10, "not assessed: embeddings unavailable"))
        items.append(_item("Passages that strongly match", None, 5, "not assessed: embeddings unavailable"))
    direct = (analysis or {}).get("answers_query_directly")
    if direct is None:
        items.append(_item("Answers the query directly", None, 10, "not assessed: AI analysis unavailable"))
    else:
        items.append(_item("Answers the query directly", 10 if direct else 0, 10,
                           "a passage answers the query on its own" if direct else "no passage answers the query on its own"))
    return items


def structure_items(rules: dict, chunks: list[dict]) -> list[dict]:
    hier = rules["heading_hierarchy"]
    skips = hier["value"] or 0
    hier_pts = 0 if hier["status"] == "fail" else 5 if skips == 0 else 3 if skips <= 2 else 0
    q = rules["question_headings"]["value"] or 0
    faq = rules["faq"]["value"] or 0
    in_band = sum(CHUNK_BAND[0] <= c["word_count"] <= CHUNK_BAND[1] for c in chunks)
    share = in_band / len(chunks) if chunks else 0.0
    return [
        _item("Heading hierarchy", hier_pts, 5, hier["detail"]),
        _item("Question-style headings", min(q, 3) * 2, 6, f"{q} question heading{'s' if q != 1 else ''} (2 pts each, max 3)"),
        _item("FAQ section or schema", {0: 0, 1: 3}.get(faq, 4), 4, rules["faq"]["detail"]),
        _item("Passages of quotable length", 6 * share, 6,
              f"{in_band} of {len(chunks)} passages are {CHUNK_BAND[0]}–{CHUNK_BAND[1]} words"),
        _item("Single H1", _status_points(rules["single_h1"]["status"], 4), 4, rules["single_h1"]["detail"]),
    ]


def evidence_items(rules: dict, analysis: dict | None) -> list[dict]:
    ratio = rules["specificity"]["value"] or 0.0
    links = rules["outbound_citations"]["value"] or 0
    items = [
        _item("Specific figures in passages", 10 * min(ratio / 0.5, 1.0), 10,
              f"{ratio:.0%} of passages contain a figure (full points at 50%)"),
        _item("Links to outside sources", {0: 0, 1: 3, 2: 4}.get(links, 5), 5,
              f"{links} outbound link{'s' if links != 1 else ''} in the main content"),
    ]
    if analysis is None or "vague_claims" not in analysis:
        items.append(_item("Few vague claims", None, 5, "not assessed: AI analysis unavailable"))
    else:
        n = len(analysis["vague_claims"])
        items.append(_item("Few vague claims", max(0, 5 - n), 5,
                           f"{n} verified vague claim{'s' if n != 1 else ''} (−1 pt each)"))
    return items


def credibility_items(rules: dict) -> list[dict]:
    return [
        _item("Author", _status_points(rules["author"]["status"], 4), 4, rules["author"]["detail"]),
        _item("Published or updated date", _status_points(rules["date"]["status"], 4), 4, rules["date"]["detail"]),
        _item("Structured data", 4 if rules["structured_data"]["status"] == "pass" else 0, 4, rules["structured_data"]["detail"]),
        _item("Title", _status_points(rules["title"]["status"], 1.5), 1.5, rules["title"]["detail"]),
        _item("Meta description", _status_points(rules["meta_description"]["status"], 1.5), 1.5,
              rules["meta_description"]["detail"]),
    ]


def coverage_items(analysis: dict | None, keyword_coverage: dict | None) -> list[dict]:
    items = []
    if analysis is None or "missing_subtopics" not in analysis:
        items.append(_item("Covers the expected subtopics", None, 10, "not assessed: AI analysis unavailable"))
    else:
        missing = len(analysis["missing_subtopics"])
        items.append(_item("Covers the expected subtopics", max(0, 10 - 2 * missing), 10,
                           f"{missing} missing subtopic{'s' if missing != 1 else ''} (−2 pts each)"))
    if keyword_coverage and keyword_coverage["terms"]:
        page, top = keyword_coverage["page"], keyword_coverage["top_passage"]
        items.append(_item("Uses the searcher's words", 3 * page + 2 * top, 5,
                           f"query terms found: {page:.0%} on the page, {top:.0%} in the top passage"))
    else:
        items.append(_item("Uses the searcher's words", None, 5, "not assessed: no key terms in the query"))
    return items


# ---------------------------------------------------------------- total


def score(rules: list[dict], chunks: list[dict], ranking: list[dict] | None,
          analysis: dict | None, keyword_coverage: dict | None) -> dict:
    """Total + per-component points + every item behind them (PRD §6.3, §7)."""
    by_id = {r["id"]: r for r in rules}
    groups = {
        "relevance": relevance_items(ranking, analysis),
        "structure": structure_items(by_id, chunks),
        "evidence": evidence_items(by_id, analysis),
        "credibility": credibility_items(by_id),
        "coverage": coverage_items(analysis, keyword_coverage),
    }
    components, breakdown = {}, {}
    total = max_available = 0
    for name, items in groups.items():
        assert sum(i["max"] for i in items) == WEIGHTS[name], name  # items must add up to the weight
        earned = round(sum(i["points"] for i in items if i["points"] is not None))
        available = sum(i["max"] for i in items if i["points"] is not None)
        components[name] = earned
        breakdown[name] = {"points": earned, "max": WEIGHTS[name], "max_available": available, "items": items}
        total += earned
        max_available += available
    return {
        "total": total,
        "max_available": round(max_available, 2),
        "partial": max_available < 100,
        "components": components,
        "breakdown": breakdown,
        "calibrated": CALIBRATED,
    }
