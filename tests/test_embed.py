"""Tests for core/embed.py. The Gemini API is replaced by fakes: no network calls."""

import numpy as np
import pytest

from core import embed as E
from core import gemini
from core.errors import ModelUnavailable


def chunk(i, heading, text):
    return {"id": i, "heading_path": [heading] if heading else [], "text": text}


CHUNKS = [
    chunk(0, "Intro", "Welcome to our guide about software for teams."),
    chunk(1, "What does a CRM cost?", "Prices start at $15 per user per month for small agencies."),
    chunk(2, "Features", "Pipelines, shared inboxes and reporting matter most."),
]


def bag_of_words_embedder(vocab_size=64):
    """Deterministic stand-in for the API: hashed word counts, so shared words mean similar vectors."""
    calls = []

    def embed(texts, task_type):
        calls.append((len(texts), task_type))
        out = np.zeros((len(texts), vocab_size), dtype=np.float32)
        for row, text in enumerate(texts):
            for tok in E.tokens(text):
                out[row, sum(map(ord, tok)) % vocab_size] += 1
        return out

    embed.calls = calls
    return embed


# ---------------------------------------------------------------- cosine math


def test_cosine_known_vectors():
    q = np.array([1.0, 0.0])
    docs = np.array([[1.0, 0.0], [0.0, 3.0], [-2.0, 0.0], [1.0, 1.0]])
    np.testing.assert_allclose(E.cosine_scores(q, docs), [1.0, 0.0, -1.0, 1 / np.sqrt(2)], atol=1e-6)


def test_cosine_ignores_vector_length():
    q = np.array([0.3, 0.4])
    assert E.cosine_scores(q, np.array([[3.0, 4.0]]))[0] == pytest.approx(E.cosine_scores(q * 10, np.array([[30.0, 40.0]]))[0])


def test_normalize_leaves_zero_rows_alone():
    out = E.normalize(np.array([[0.0, 0.0], [3.0, 4.0]]))
    np.testing.assert_allclose(out, [[0, 0], [0.6, 0.8]])


# ---------------------------------------------------------------- dense ranking


def test_dense_rank_orders_by_similarity_and_uses_task_types():
    embed = bag_of_words_embedder()
    ranked = E.dense_rank("what does a CRM cost for agencies", CHUNKS, embed=embed)
    assert ranked[0]["id"] == 1
    assert [r["relevance"] for r in ranked] == sorted((r["relevance"] for r in ranked), reverse=True)
    assert embed.calls == [(3, "RETRIEVAL_DOCUMENT"), (1, "RETRIEVAL_QUERY")]  # two requests in total


def test_dense_rank_embeds_heading_with_text():
    seen = []

    def embed(texts, task_type):
        seen.extend(texts)
        return np.ones((len(texts), 4))

    E.dense_rank("q", CHUNKS[:2], embed=embed)
    assert seen[:2] == ["Intro: Welcome to our guide about software for teams.",
                        "What does a CRM cost?: Prices start at $15 per user per month for small agencies."]


def test_dense_rank_ties_keep_page_order():
    flat = lambda texts, task: np.ones((len(texts), 4))
    assert [r["id"] for r in E.dense_rank("anything", CHUNKS, embed=flat)] == [0, 1, 2]


def test_dense_rank_empty():
    assert E.dense_rank("q", [], embed=bag_of_words_embedder()) == []


# ---------------------------------------------------------------- Gemini wrapper (fake client)


class FakeModels:
    def __init__(self, fail=None, short=False):
        self.batches, self.fail, self.short = [], fail, short

    def embed_content(self, model, contents, config):
        if self.fail:
            raise self.fail
        self.batches.append(len(contents))
        n = len(contents) - (1 if self.short else 0)

        class R:
            embeddings = [type("V", (), {"values": [1.0, 0.0, 0.0]})() for _ in range(n)]

        assert config.output_dimensionality == E.EMBED_DIM
        return R()


@pytest.fixture
def fake_client(monkeypatch):
    def install(**kwargs):
        models = FakeModels(**kwargs)
        monkeypatch.setattr(gemini, "_client", type("C", (), {"models": models})())
        return models
    return install


def test_batches_of_100(fake_client):
    models = fake_client()
    out = E.gemini_embed([f"t{i}" for i in range(230)], "RETRIEVAL_DOCUMENT")
    assert models.batches == [100, 100, 30]
    assert out.shape == (230, 3)


def test_quota_error_becomes_503(fake_client):
    from google.genai import errors
    fake_client(fail=errors.ClientError(429, {"error": {"message": "quota", "status": "RESOURCE_EXHAUSTED"}}))
    with pytest.raises(ModelUnavailable) as e:
        E.gemini_embed(["x"], "RETRIEVAL_QUERY")
    assert e.value.status == 503 and e.value.code == "embedding_quota"


def test_network_error_becomes_503(fake_client):
    fake_client(fail=ConnectionError("down"))
    with pytest.raises(ModelUnavailable) as e:
        E.gemini_embed(["x"], "RETRIEVAL_QUERY")
    assert e.value.code == "embedding_failed"


def test_incomplete_response_rejected(fake_client):
    fake_client(short=True)
    with pytest.raises(ModelUnavailable):
        E.gemini_embed(["a", "b"], "RETRIEVAL_DOCUMENT")


def test_missing_key_is_503(monkeypatch):
    monkeypatch.setattr(gemini, "_client", None)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr("dotenv.load_dotenv", lambda *a, **k: None)
    with pytest.raises(ModelUnavailable) as e:
        gemini.get_client()
    assert e.value.code == "missing_api_key"


# ---------------------------------------------------------------- lexical side


@pytest.mark.parametrize("words", [
    ["price", "prices", "pricing", "priced"],
    ["agency", "agencies"],
    ["cache", "caching", "cached"],
])
def test_stem_groups_word_forms(words):
    assert len({E.stem(w) for w in words}) == 1


def test_key_terms_drop_stopwords_and_duplicates():
    assert E.key_terms("How to choose a CRM for a small agency? Small agencies!") == ["choos", "crm", "small", "agency"]


def test_keyword_coverage():
    page = "Choosing a CRM is hard. Our agency guide covers pricing."
    top = {"heading_path": ["Pricing for a small team"], "text": "A CRM costs money."}
    cov = E.keyword_coverage("how to choose a CRM for a small agency", page, top)
    assert cov["terms"] == ["choos", "crm", "small", "agency"]
    assert cov["page"] == 0.75 and cov["missing_from_page"] == ["small"]
    assert cov["top_passage"] == 0.5  # crm + small (from the heading)


def test_keyword_coverage_no_terms_or_no_chunk():
    assert E.keyword_coverage("how is it", "text", None) == {"terms": [], "page": 0.0, "top_passage": 0.0, "missing_from_page": []}


def test_lexical_rank():
    ranked = E.lexical_rank("CRM cost for small agencies", CHUNKS)
    assert ranked[0]["id"] == 1 and ranked[0]["relevance"] == 1.0
    assert ranked[-1]["relevance"] == 0.0
