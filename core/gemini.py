"""One shared Gemini client for embeddings (Phase 4) and analysis (Phase 5).

The API key is read from the GEMINI_API_KEY env var (set in Vercel's dashboard in production,
loaded from .env locally) and never leaves the server.
"""

from __future__ import annotations

import os

from core.errors import ModelUnavailable

DEFAULT_TIMEOUT_MS = 20_000
ATTEMPTS = 2  # first try + one retry, only for rate limits and server errors
RETRY_STATUS = [429, 500, 502, 503, 504]

_client = None


def get_client():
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
                timeout=DEFAULT_TIMEOUT_MS,
                retry_options=types.HttpRetryOptions(attempts=ATTEMPTS, http_status_codes=RETRY_STATUS),
            ),
        )
    return _client


def llm_model() -> str:
    return os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")


def llm_fallback_model() -> str | None:
    """Tried once when the main model is overloaded (503/504). Empty string disables it."""
    return os.getenv("GEMINI_FALLBACK_MODEL", "gemini-3.1-flash-lite") or None


def embed_model() -> str:
    return os.getenv("GEMINI_EMBED_MODEL", "gemini-embedding-001")
