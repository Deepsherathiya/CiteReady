"""The whole audit, start to finish (PRD §3). Used by /api/audit and by the eval script.

  validate → fetch → extract → chunk → rules → embed + rank → LLM analysis → score

Graceful degradation: if the embedding API fails, passages are ordered by keyword overlap
instead and relevance is "not assessed"; if the LLM fails, analysis is null. Either way the rule
checks and everything else still come back, with the failure listed in `errors` and HTTP 503.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone

from core import gemini
from core.analyze import analyze
from core.chunk import chunk
from core.embed import dense_rank, gemini_embed, keyword_coverage, lexical_rank
from core.errors import ModelUnavailable
from core.extract import extract
from core.fetch import fetch, validate_input
from core.rules import run_rules, summarize
from core.schema import AuditResponse
from core.score import score


def run_audit(url: str, query: str, *, fetcher=None, embedder=None, analyzer=None) -> tuple[int, dict]:
    """Returns (http_status, body). Raises AuditError for failures that leave nothing to report
    (bad input, blocked host, fetch failure, unreadable page).

    fetcher/embedder/analyzer default to the real ones; the eval script and tests pass their own.
    """
    fetcher, embedder, analyzer = fetcher or fetch, embedder or gemini_embed, analyzer or analyze
    started = time.monotonic()
    timings: dict[str, float] = {}

    def lap(name: str, since: float) -> float:
        now = time.monotonic()
        timings[name] = round(now - since, 2)
        return now

    url, query = validate_input(url, query)
    t = time.monotonic()
    fetched = fetcher(url)
    t = lap("fetch", t)
    page = extract(fetched.html, fetched.final_url)
    chunked = chunk(page.main_markdown)
    rules = run_rules(page, chunked.chunks)
    t = lap("extract", t)

    errors: list[dict] = []
    by_id = {c["id"]: c for c in chunked.chunks}

    # --- relevance
    dense = None
    try:
        dense = dense_rank(query, chunked.chunks, embed=embedder)
        order, method = dense, "dense"
    except ModelUnavailable as e:
        errors.append(e.to_dict())
        order, method = lexical_rank(query, chunked.chunks), "lexical"
    t = lap("embed", t)
    ranked_chunks = [by_id[r["id"]] for r in order]
    coverage = keyword_coverage(query, page.main_text, ranked_chunks[0] if ranked_chunks else None)

    # --- LLM analysis
    analysis, info = None, None
    try:
        result = analyzer(query, page.title, page.headings, ranked_chunks, summarize(rules))
        analysis = result.analysis
        info = {
            "first_try_valid": result.first_try_valid,
            "attempts": result.attempts,
            "partial": result.partial,
            "dropped_claims": len(result.dropped_claims),
            "dropped_subtopics": result.dropped_subtopics,
            "best_passage_fallback": result.best_passage_fallback,
        }
        errors += [{"code": "analysis_partial", "message": m} for m in result.errors]
        llm_model = result.model or gemini.llm_model()
    except ModelUnavailable as e:
        errors.append(e.to_dict())
        llm_model = None
    t = lap("llm", t)

    # --- score and response
    points = score(rules, chunked.chunks, dense, analysis, coverage)
    dense_by_id = {r["id"]: r["relevance"] for r in dense} if dense else {}
    rank_by_id = {r["id"]: i + 1 for i, r in enumerate(order)}
    chunks_out = [
        {
            "id": c["id"],
            "heading_path": c["heading_path"],
            "heading_level": c["heading_level"],
            "heading_is_question": c["heading_is_question"],
            "word_count": c["word_count"],
            "has_numbers": c["has_numbers"],
            "has_list": c["has_list"],
            "relevance": dense_by_id.get(c["id"]),
            "rank": rank_by_id.get(c["id"]),
            "text": c["text"],
        }
        for c in chunked.chunks
    ]
    timings["total"] = round(time.monotonic() - started, 2)
    body = {
        "meta": {
            "url": url,
            "final_url": fetched.final_url,
            "query": query,
            "title": page.title,
            "lang": page.lang,
            "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "word_count": page.word_count,
            "main_source": page.main_source,
            "warnings": page.warnings + chunked.warnings,
            "models": {"llm": llm_model, "embedding": gemini.embed_model() if dense else None},
            "timings": timings,
        },
        "score": points,
        "rules": rules,
        "chunks": chunks_out,
        "ranking_method": method,
        "keyword_coverage": coverage,
        "analysis": analysis,
        "analysis_info": info,
        "errors": errors,
    }
    body = AuditResponse.model_validate(body).model_dump(mode="json")  # the contract is enforced, not assumed
    model_failed = any(e["code"] != "analysis_partial" for e in errors)
    return (503 if model_failed else 200), body
