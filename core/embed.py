"""Phase 4: Gemini embedding calls + cosine ranking in numpy + keyword coverage.

Dense retrieval in four steps:
  1. Embed every chunk as "{last heading}: {chunk text}" with task type RETRIEVAL_DOCUMENT.
  2. Embed the query once with task type RETRIEVAL_QUERY. The model was trained to place a
     question and the passage that answers it close together; the task types tell it which is which.
  3. Normalise every vector to length 1. Cosine similarity is then just a dot product:
     cos(q, d) = (q · d) / (|q| |d|)  →  q̂ · d̂. It measures the angle between the vectors,
     i.e. how similar the *direction of meaning* is, ignoring vector length.
  4. One matrix-vector product scores all chunks at once; sort descending.

No vector database: a page has at most 60 chunks, which fit in memory as a 60 × 768 array.

Why dense, not BM25/SPLADE: BM25's IDF needs corpus statistics, and one page with 15–60 chunks
is far too small for them to mean anything. Queries here are natural-language questions, where
dense matching handles paraphrase ("cost" vs "pricing") and sparse matching doesn't.
The lexical ranking below exists only as the baseline for the Phase 9 ablation.

Raw cosine scores have a high floor: in the Phase 0 check an unrelated passage still scored 0.59
(the relevant one 0.80). So "strongly answers" thresholds are calibrated on labelled pages, never
guessed, and relative position matters as much as the raw number.
"""

from __future__ import annotations

import os
import re
from typing import Callable

import numpy as np

from core.chunk import embedding_text
from core.errors import ModelUnavailable

EMBED_DIM = 768  # gemini-embedding-001 supports 768/1536/3072 (Matryoshka); 768 keeps payloads small
BATCH_SIZE = 100  # max texts per embed request
TIMEOUT_MS = 20_000
ATTEMPTS = 2  # first try + one retry on 429/5xx

# embed(texts, task_type) -> array of shape (len(texts), dim)
Embedder = Callable[[list[str], str], np.ndarray]

_client = None


def _get_client():
    global _client
    if _client is None:
        from google import genai
        from google.genai import types

        key = os.getenv("GEMINI_API_KEY")
        if not key:  # local dev: read .env; on Vercel the env var is set directly
            from dotenv import load_dotenv
            load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"))
            key = os.getenv("GEMINI_API_KEY")
        if not key:
            raise ModelUnavailable("GEMINI_API_KEY is not configured.", code="missing_api_key")
        _client = genai.Client(
            api_key=key,
            http_options=types.HttpOptions(
                timeout=TIMEOUT_MS,
                retry_options=types.HttpRetryOptions(attempts=ATTEMPTS, http_status_codes=[429, 500, 502, 503, 504]),
            ),
        )
    return _client


def embed_model() -> str:
    return os.getenv("GEMINI_EMBED_MODEL", "gemini-embedding-001")


def gemini_embed(texts: list[str], task_type: str) -> np.ndarray:
    """Embed texts in batches with the Gemini API. Raises ModelUnavailable (503) on failure."""
    from google.genai import errors, types

    client = _get_client()
    vectors: list[list[float]] = []
    for start in range(0, len(texts), BATCH_SIZE):
        batch = texts[start:start + BATCH_SIZE]
        try:
            resp = client.models.embed_content(
                model=embed_model(),
                contents=batch,
                config=types.EmbedContentConfig(task_type=task_type, output_dimensionality=EMBED_DIM),
            )
        except errors.APIError as e:
            quota = getattr(e, "code", None) == 429
            raise ModelUnavailable(
                "The embedding quota is used up for now." if quota else f"The embedding service failed ({e.code}).",
                code="embedding_quota" if quota else "embedding_failed",
            )
        except Exception as e:  # network errors, timeouts
            raise ModelUnavailable(f"The embedding service could not be reached ({type(e).__name__}).",
                                   code="embedding_failed")
        if not resp.embeddings or len(resp.embeddings) != len(batch):
            raise ModelUnavailable("The embedding service returned an incomplete result.", code="embedding_failed")
        vectors.extend(e.values for e in resp.embeddings)
    return np.asarray(vectors, dtype=np.float32)


# ---------------------------------------------------------------- dense ranking


def normalize(m: np.ndarray) -> np.ndarray:
    """Scale each row to length 1 (rows of zeros stay zero)."""
    norms = np.linalg.norm(m, axis=-1, keepdims=True)
    return m / np.where(norms == 0, 1, norms)


def cosine_scores(query_vec: np.ndarray, doc_vecs: np.ndarray) -> np.ndarray:
    """Cosine similarity of one query vector against every row of doc_vecs."""
    return normalize(doc_vecs) @ normalize(query_vec)


def dense_rank(query: str, chunks: list[dict], embed: Embedder = gemini_embed) -> list[dict]:
    """Rank chunks by cosine similarity to the query. Returns [{"id", "relevance"}] best first.

    Two embedding requests in total: one for all chunks (batched), one for the query.
    """
    if not chunks:
        return []
    doc_vecs = embed([embedding_text(c) for c in chunks], "RETRIEVAL_DOCUMENT")
    query_vec = embed([query], "RETRIEVAL_QUERY")[0]
    scores = cosine_scores(query_vec, doc_vecs)
    order = np.argsort(-scores, kind="stable")  # stable: ties keep page order
    return [{"id": chunks[i]["id"], "relevance": round(float(scores[i]), 4)} for i in order]


# ---------------------------------------------------------------- lexical side


STOPWORDS = set("""
a an the and or but if then so of to in on at by for with from into onto over under about as
is are was were be been being am do does did done doing have has had having can could should
would will shall may might must i me my we our you your he she it its they them their this that
these those there here what which who whom whose when where why how all any some no not only
own same than too very just also more most other such each few both up down out off again
further once s t vs via per get got
""".split())

_TOKEN = re.compile(r"[a-z0-9]+")


def stem(word: str) -> str:
    """Tiny suffix stripper: pricing/prices/priced → pric, agencies → agency. Not linguistics,
    just enough that a query term matches its plural and -ing forms."""
    for suffix, repl, min_len in (("ies", "y", 5), ("ing", "", 6), ("ed", "", 5), ("es", "", 5), ("s", "", 4)):
        if len(word) >= min_len and word.endswith(suffix) and not word.endswith("ss"):
            word = word[: -len(suffix)] + repl
            break
    return word.rstrip("e") if len(word) > 4 else word


def tokens(text: str) -> list[str]:
    return [stem(t) for t in _TOKEN.findall(text.lower().replace("’", "'").replace("'s", ""))]


def key_terms(query: str) -> list[str]:
    """Query words that carry meaning: stopwords removed, stemmed, de-duplicated, in order."""
    seen: list[str] = []
    for raw in _TOKEN.findall(query.lower()):
        if raw in STOPWORDS or len(raw) < 2:
            continue
        t = stem(raw)
        if t not in seen:
            seen.append(t)
    return seen


def coverage(terms: list[str], text: str) -> float:
    if not terms:
        return 0.0
    present = set(tokens(text))
    return sum(t in present for t in terms) / len(terms)


def keyword_coverage(query: str, page_text: str, top_chunk: dict | None) -> dict:
    """Share of the query's key terms found on the page and in the top passage (PRD §5.5).

    A diagnostic shown next to dense relevance, not fused into it: exact terms still matter to
    some engines, and a page that never uses the searcher's words is a fixable gap.
    """
    terms = key_terms(query)
    top_text = (" ".join(top_chunk["heading_path"]) + " " + top_chunk["text"]) if top_chunk else ""
    page_tokens = set(tokens(page_text))
    return {
        "terms": terms,
        "page": round(coverage(terms, page_text), 3),
        "top_passage": round(coverage(terms, top_text), 3),
        "missing_from_page": [t for t in terms if t not in page_tokens],
    }


def lexical_rank(query: str, chunks: list[dict]) -> list[dict]:
    """Baseline for the ablation: rank by share of query terms present (heading included),
    ties broken by how often they occur per 100 words. Returns [{"id", "relevance"}] best first."""
    terms = key_terms(query)
    scored = []
    for c in chunks:
        toks = tokens(" ".join(c["heading_path"]) + " " + c["text"])
        present = set(toks)
        share = sum(t in present for t in terms) / len(terms) if terms else 0.0
        density = sum(toks.count(t) for t in terms) / max(len(toks), 1) * 100
        scored.append((share, density, -c["id"], c["id"]))
    scored.sort(reverse=True)
    return [{"id": cid, "relevance": round(share, 4)} for share, _, _, cid in scored]
