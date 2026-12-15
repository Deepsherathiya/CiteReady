"""Tests for the API and the pipeline. Fetch, embeddings and the LLM are faked: no network."""

from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from api.index import app
from core import pipeline
from core.analyze import AnalysisResult
from core.errors import ModelUnavailable
from core.fetch import FetchResult

FIX = Path(__file__).parent / "fixtures"
client = TestClient(app, raise_server_exceptions=False)
BODY = {"url": "https://agencytools.test/guides/crm", "query": "how much does a CRM cost for a small agency"}


def fixture_fetch(name):
    def fetcher(url):
        html = (FIX / name).read_text(encoding="utf-8")
        return FetchResult(url, url, 200, "text/html", html, len(html), [])
    return fetcher


def word_embedder(texts, task):
    out = np.zeros((len(texts), 32), dtype=np.float32)
    for i, t in enumerate(texts):
        for w in t.lower().split():
            out[i, sum(map(ord, w)) % 32] += 1
    return out


def fake_analyzer(query, title, headings, ranked, rules_summary):
    best = ranked[0]
    quote = " ".join(best["text"].split()[:6])
    return AnalysisResult(
        analysis={"answers_query_directly": True, "best_passage_chunk_id": best["id"],
                  "best_passage_reason": "Gives the price range.", "missing_subtopics": ["Contract terms"],
                  "vague_claims": [{"chunk_id": best["id"], "text": quote, "suggestion": "Be specific"}],
                  "suggested_faqs": [{"question": "Is there a free plan?", "answer": "[Yes/No]."}],
                  "intro_rewrite": "A CRM costs $15–$60 per user per month."},
        first_try_valid=True, attempts=1, partial=False, model="fake-llm")


def failing(code):
    def f(*a, **k):
        raise ModelUnavailable("down", code=code)
    return f


@pytest.fixture
def fakes(monkeypatch):
    def install(page="article.html", embedder=word_embedder, analyzer=fake_analyzer):
        monkeypatch.setattr(pipeline, "fetch", fixture_fetch(page))
        monkeypatch.setattr(pipeline, "gemini_embed", embedder)
        monkeypatch.setattr(pipeline, "analyze", analyzer)
    return install


# ---------------------------------------------------------------- basics and input errors


def test_health():
    assert client.get("/api/health").json() == {"ok": True}


@pytest.mark.parametrize("body,code", [
    ({"url": "ftp://x.test/a", "query": "valid query"}, "invalid_scheme"),
    ({"url": "https://x.test/", "query": "ab"}, "invalid_query"),
    ({"url": "https://x.test/"}, "invalid_input"),  # missing field
])
def test_bad_input_is_400(body, code):
    r = client.post("/api/audit", json=body)
    assert r.status_code == 400 and r.json()["error"]["code"] == code


def test_non_json_body_is_400():
    r = client.post("/api/audit", content=b"not json", headers={"content-type": "application/json"})
    assert r.status_code == 400


def test_private_address_is_403():
    r = client.post("/api/audit", json={"url": "http://127.0.0.1/admin", "query": "valid query"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "blocked_host"


def test_js_only_page_is_422(fakes):
    fakes(page="spa.html")
    r = client.post("/api/audit", json=BODY)
    assert r.status_code == 422 and r.json()["error"]["code"] == "js_rendered"


def test_unexpected_error_does_not_leak(fakes, monkeypatch):
    fakes()
    monkeypatch.setattr(pipeline, "run_rules", lambda *a: 1 / 0)
    r = client.post("/api/audit", json=BODY)
    assert r.status_code == 500 and "ZeroDivision" not in r.text


# ---------------------------------------------------------------- full audit


def test_full_audit(fakes):
    fakes()
    r = client.post("/api/audit", json=BODY)
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"meta", "score", "rules", "chunks", "ranking_method", "keyword_coverage",
                         "analysis", "analysis_info", "errors"}
    assert body["errors"] == [] and body["ranking_method"] == "dense"
    assert 0 <= body["score"]["total"] <= 100
    assert body["score"]["total"] == sum(body["score"]["components"].values())
    assert len(body["rules"]) == 12
    assert body["meta"]["query"] == BODY["query"] and body["meta"]["models"]["llm"] == "fake-llm"
    assert set(body["meta"]["timings"]) == {"fetch", "extract", "embed", "llm", "total"}
    chunks = body["chunks"]
    assert [c["id"] for c in chunks] == sorted(c["id"] for c in chunks)  # page order
    assert sorted(c["rank"] for c in chunks) == list(range(1, len(chunks) + 1))
    assert all(isinstance(c["relevance"], float) for c in chunks)
    assert body["analysis"]["vague_claims"] and body["analysis_info"]["first_try_valid"]


def test_embeddings_down_falls_back_to_lexical(fakes):
    fakes(embedder=failing("embedding_quota"))
    r = client.post("/api/audit", json=BODY)
    body = r.json()
    assert r.status_code == 503
    assert body["ranking_method"] == "lexical"
    assert all(c["relevance"] is None for c in body["chunks"]) and all(c["rank"] for c in body["chunks"])
    assert body["score"]["partial"] and body["score"]["max_available"] == 85
    assert body["analysis"] is not None  # LLM still ran on the keyword-ranked passages
    assert body["errors"][0]["code"] == "embedding_quota"


def test_llm_down_still_returns_rules_and_relevance(fakes):
    fakes(analyzer=failing("llm_quota"))
    r = client.post("/api/audit", json=BODY)
    body = r.json()
    assert r.status_code == 503
    assert body["analysis"] is None and body["analysis_info"] is None
    assert len(body["rules"]) == 12 and body["chunks"][0]["relevance"] is not None
    assert body["score"]["max_available"] == 75
    assert body["meta"]["models"]["llm"] is None


def test_partial_analysis_is_200_with_note(fakes):
    def partial(*a, **k):
        return AnalysisResult(analysis={"missing_subtopics": ["x"]}, first_try_valid=False, attempts=2,
                              partial=True, errors=["AI output failed validation twice: ..."], model="fake-llm")
    fakes(analyzer=partial)
    r = client.post("/api/audit", json=BODY)
    assert r.status_code == 200
    assert r.json()["errors"][0]["code"] == "analysis_partial"
    assert r.json()["analysis"]["answers_query_directly"] is None
