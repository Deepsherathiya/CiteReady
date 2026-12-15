"""Errors the pipeline raises on purpose. Each one carries the HTTP status the API returns.

Status codes follow PRD §7: 400 invalid input · 403 blocked host · 413 page too large ·
422 unreadable/JS-only page · 429 rate limited · 502 fetch failed · 503 LLM unavailable.
"""


class AuditError(Exception):
    status = 500
    code = "internal_error"

    def __init__(self, message: str, code: str | None = None):
        super().__init__(message)
        self.message = message
        if code:
            self.code = code

    def to_dict(self) -> dict:
        return {"code": self.code, "message": self.message}


class InvalidInput(AuditError):
    status = 400
    code = "invalid_input"


class BlockedHost(AuditError):
    status = 403
    code = "blocked_host"


class PageTooLarge(AuditError):
    status = 413
    code = "page_too_large"


class UnreadablePage(AuditError):
    status = 422
    code = "unreadable_page"


class FetchFailed(AuditError):
    status = 502
    code = "fetch_failed"


class ModelUnavailable(AuditError):
    """Gemini (embeddings or LLM) failed or hit its quota. The API still returns what it can."""
    status = 503
    code = "model_unavailable"
