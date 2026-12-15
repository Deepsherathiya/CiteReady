"""FastAPI app: routes + pipeline orchestration.

Vercel runs this file as one Python serverless function. vercel.json rewrites
every /api/* request here, and the original path is preserved, so routes are
declared with their full /api/... path.
"""

import os
import sys

# Make the project root importable so `core.*` resolves both locally and on Vercel.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi import FastAPI  # noqa: E402

app = FastAPI(title="CiteReady", version="0.1.0", docs_url="/api/docs", openapi_url="/api/openapi.json")


@app.get("/api/health")
def health() -> dict:
    return {"ok": True}
