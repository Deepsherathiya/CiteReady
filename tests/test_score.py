"""Tests for core/score.py: hand-built inputs → expected points."""

import pytest

from core import score as S


def rules(**over):
    """All 12 rules passing with strong values; override any by id with (status, value)."""
    base = {
        "title": ("pass", 40), "meta_description": ("pass", 120), "single_h1": ("pass", 1),
        "heading_hierarchy": ("pass", 0), "question_headings": ("pass", 3), "faq": ("pass", 2),
        "structured_data": ("pass", 2), "author": ("pass", "jsonld"), "date": ("pass", "jsonld"),
        "specificity": ("pass", 0.5), "outbound_citations": ("pass", 3), "content_depth": ("pass", 900),
    }
    base.update(over)
    return [{"id": k, "label": k, "status": st, "detail": f"{k} detail", "value": v} for k, (st, v) in base.items()]


CHUNKS = [{"id": i, "word_count": 150} for i in range(4)]
RANKING = [{"id": 0, "relevance": 0.85}, {"id": 1, "relevance": 0.80}, {"id": 2, "relevance": 0.75}, {"id": 3, "relevance": 0.6}]  # 3 strong
ANALYSIS = {"answers_query_directly": True, "vague_claims": [], "missing_subtopics": []}
COVERAGE = {"terms": ["crm", "cost"], "page": 1.0, "top_passage": 1.0, "missing_from_page": []}


def item(result, component, label):
    return next(i for i in result["breakdown"][component]["items"] if i["label"] == label)


def test_perfect_page_scores_100():
    r = S.score(rules(), CHUNKS, RANKING, ANALYSIS, COVERAGE)
    assert r["total"] == 100 and r["components"] == S.WEIGHTS
    assert r["max_available"] == 100 and not r["partial"] and r["calibrated"] is True


def test_worst_page_scores_0():
    bad = rules(title=("fail", 0), meta_description=("fail", 0), single_h1=("fail", 0),
                heading_hierarchy=("fail", 0), question_headings=("warn", 0), faq=("warn", 0),
                structured_data=("fail", 0), author=("fail", None), date=("fail", None),
                specificity=("fail", 0.0), outbound_citations=("warn", 0))
    analysis = {"answers_query_directly": False, "vague_claims": [{}] * 5, "missing_subtopics": ["x"] * 6}
    cov = {"terms": ["a"], "page": 0.0, "top_passage": 0.0, "missing_from_page": ["a"]}
    chunks = [{"id": 0, "word_count": 500}]
    r = S.score(bad, chunks, [{"id": 0, "relevance": 0.50}], analysis, cov)
    assert r["total"] == 0


def test_total_is_sum_of_components_and_items_sum_to_weights():
    r = S.score(rules(specificity=("warn", 0.3), author=("warn", "heuristic")), CHUNKS, RANKING, ANALYSIS, COVERAGE)
    assert r["total"] == sum(r["components"].values())
    for name, comp in r["breakdown"].items():
        assert sum(i["max"] for i in comp["items"]) == S.WEIGHTS[name]


# ---------------------------------------------------------------- individual formulas


def test_match_strength_ramp():
    mid = (S.COSINE_FLOOR + S.COSINE_CEIL) / 2
    for top, pts in [(S.COSINE_FLOOR, 0), (mid, 5), (S.COSINE_CEIL, 10), (0.95, 10), (0.5, 0)]:
        r = S.score(rules(), CHUNKS, [{"id": 0, "relevance": top}], ANALYSIS, COVERAGE)
        assert item(r, "relevance", "Best passage match strength")["points"] == pts


@pytest.mark.parametrize("n_strong,pts", [(0, 0), (1, 3), (2, 4), (3, 5), (6, 5)])
def test_strong_match_count(n_strong, pts):
    ranking = [{"id": i, "relevance": 0.9 if i < n_strong else 0.5} for i in range(6)]
    r = S.score(rules(), CHUNKS, ranking, ANALYSIS, COVERAGE)
    assert item(r, "relevance", "Passages that strongly match")["points"] == pts


def test_warn_is_half_points():
    r = S.score(rules(author=("warn", "heuristic"), single_h1=("warn", 3)), CHUNKS, RANKING, ANALYSIS, COVERAGE)
    assert item(r, "credibility", "Author")["points"] == 2
    assert item(r, "structure", "Single H1")["points"] == 2


def test_penalties_are_capped():
    analysis = {"answers_query_directly": True, "vague_claims": [{}] * 9, "missing_subtopics": ["x"] * 9}
    r = S.score(rules(), CHUNKS, RANKING, analysis, COVERAGE)
    assert item(r, "evidence", "Few vague claims")["points"] == 0
    assert item(r, "coverage", "Covers the expected subtopics")["points"] == 0


def test_specificity_and_chunk_band_scale():
    chunks = [{"id": 0, "word_count": 20}, {"id": 1, "word_count": 100}, {"id": 2, "word_count": 400}, {"id": 3, "word_count": 300}]
    r = S.score(rules(specificity=("warn", 0.25)), chunks, RANKING, ANALYSIS, COVERAGE)
    assert item(r, "evidence", "Specific figures in passages")["points"] == 5  # 25% of the 50% target
    assert item(r, "structure", "Passages of quotable length")["points"] == 3  # 2 of 4 in band


def test_keyword_coverage_points():
    cov = {"terms": ["a", "b"], "page": 0.5, "top_passage": 0.5, "missing_from_page": ["b"]}
    r = S.score(rules(), CHUNKS, RANKING, ANALYSIS, cov)
    assert item(r, "coverage", "Uses the searcher's words")["points"] == 2.5


# ---------------------------------------------------------------- models unavailable


def test_llm_unavailable_items_not_assessed():
    r = S.score(rules(), CHUNKS, RANKING, None, COVERAGE)
    assert r["partial"] and r["max_available"] == 75  # 10 verdict + 5 vague + 10 subtopics not assessed
    assert r["total"] == 75
    assert item(r, "relevance", "Answers the query directly")["points"] is None


def test_embeddings_unavailable_items_not_assessed():
    r = S.score(rules(), CHUNKS, None, ANALYSIS, COVERAGE)
    assert r["max_available"] == 85 and r["total"] == 85


def test_partial_analysis_scores_only_fields_present():
    r = S.score(rules(), CHUNKS, RANKING, {"missing_subtopics": ["x"]}, COVERAGE)
    assert item(r, "coverage", "Covers the expected subtopics")["points"] == 8
    assert item(r, "evidence", "Few vague claims")["points"] is None
    assert item(r, "relevance", "Answers the query directly")["points"] is None
