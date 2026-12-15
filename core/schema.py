"""API request/response models (PRD §7). Shared by /api/audit and /api/report.docx (Phase 7b),
which validates an uploaded audit against the same model before building a document."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from core.analyze import FAQ, VagueClaim


class AuditRequest(BaseModel):
    url: str = Field(max_length=2048)
    query: str = Field(max_length=500)  # the 3–200 rule is checked in fetch.validate_input for a clear message


class Timings(BaseModel):
    fetch: float = 0
    extract: float = 0
    embed: float = 0
    llm: float = 0
    total: float = 0


class Meta(BaseModel):
    url: str
    final_url: str
    query: str
    title: str | None
    lang: str | None
    fetched_at: str
    word_count: int
    main_source: str
    warnings: list[str]
    models: dict[str, str | None]
    timings: Timings


class ScoreItem(BaseModel):
    label: str
    points: float | None
    max: float
    detail: str


class ScoreComponent(BaseModel):
    points: int
    max: int
    max_available: float
    items: list[ScoreItem]


class Score(BaseModel):
    total: int = Field(ge=0, le=100)
    max_available: float
    partial: bool
    components: dict[str, int]
    breakdown: dict[str, ScoreComponent]
    calibrated: bool


class Rule(BaseModel):
    id: str
    label: str
    status: Literal["pass", "warn", "fail"]
    detail: str
    value: float | int | str | None = None


class ChunkOut(BaseModel):
    id: int
    heading_path: list[str]
    heading_level: int
    heading_is_question: bool
    word_count: int
    has_numbers: bool
    has_list: bool
    relevance: float | None
    rank: int | None
    text: str


class KeywordCoverage(BaseModel):
    terms: list[str]
    page: float
    top_passage: float
    missing_from_page: list[str]


class AnalysisOut(BaseModel):
    """Every field optional: a partial analysis (failed validation twice) keeps only valid fields."""
    answers_query_directly: bool | None = None
    best_passage_chunk_id: int | None = None
    best_passage_reason: str | None = None
    missing_subtopics: list[str] = []
    vague_claims: list[VagueClaim] = []
    suggested_faqs: list[FAQ] = []
    intro_rewrite: str | None = None


class AnalysisInfo(BaseModel):
    first_try_valid: bool
    attempts: int
    partial: bool
    dropped_claims: int
    dropped_subtopics: list[str] = []
    best_passage_fallback: bool


class ApiError(BaseModel):
    code: str
    message: str


class AuditResponse(BaseModel):
    meta: Meta
    score: Score
    rules: list[Rule]
    chunks: list[ChunkOut]
    ranking_method: Literal["dense", "lexical"]
    keyword_coverage: KeywordCoverage
    analysis: AnalysisOut | None
    analysis_info: AnalysisInfo | None
    errors: list[ApiError]
