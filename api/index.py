"""FastAPI app: routes + pipeline orchestration.

Vercel runs this file as one Python serverless function. vercel.json rewrites
every /api/* request here, and the original path is preserved, so routes are
declared with their full /api/... path.

Error contract (PRD §7): every failure returns {"error": {"code", "message"}} with
400 invalid input · 403 blocked host · 413 page too large · 422 unreadable/JS-only page ·
429 rate limited · 502 fetch failed. A 503 (model unavailable) still returns the full audit
body with whatever could be computed, plus the reason in `errors`.
"""

import logging
import os
import sys

# Make the project root importable so `core.*` resolves both locally and on Vercel.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi import FastAPI, Request  # noqa: E402
from fastapi.exceptions import RequestValidationError  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402

from core.errors import AuditError  # noqa: E402
from core.pipeline import run_audit  # noqa: E402
from core.schema import AuditRequest  # noqa: E402

log = logging.getLogger("citeready")

app = FastAPI(title="CiteReady", version="0.1.0", docs_url="/api/docs", openapi_url="/api/openapi.json")


def error_response(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message}})


@app.exception_handler(AuditError)
def audit_error(_: Request, e: AuditError):
    return error_response(e.status, e.code, e.message)


@app.exception_handler(RequestValidationError)
def bad_request(_: Request, e: RequestValidationError):
    first = e.errors()[0] if e.errors() else {}
    field = ".".join(str(p) for p in first.get("loc", [])[1:]) or "body"
    return error_response(400, "invalid_input", f"Invalid request: {field}: {first.get('msg', 'bad value')}")


@app.exception_handler(Exception)
def unexpected(_: Request, e: Exception):
    log.exception("unhandled error")  # details go to the server log, never to the client
    return error_response(500, "internal_error", "Something went wrong while running the audit.")


@app.get("/api/health")
def health() -> dict:
    return {"ok": True}


@app.post("/api/audit")
def audit(req: AuditRequest):
    # A plain `def` route: FastAPI runs it in a worker thread, so the blocking fetch and API
    # calls don't stall the event loop.
    status, body = run_audit(req.url, req.query)
    return JSONResponse(status_code=status, content=body)
