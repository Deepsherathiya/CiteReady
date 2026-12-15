"""Local dev server: the API plus the front end, on one port, laid out like Vercel.

Run:  .venv\\Scripts\\python scripts\\dev.py      → http://localhost:8787

On Vercel, files in public/ are served from the CDN at the site root and everything else runs
as the Python function. Here the same public/ folder is mounted after the API routes, so /api/*
still reaches FastAPI. Only public/ is served: never the project root, which holds .env.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import uvicorn  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402

from api.index import app  # noqa: E402

app.mount("/", StaticFiles(directory=ROOT / "public", html=True), name="public")

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]) if len(sys.argv) > 1 else 8787, log_level="warning")
