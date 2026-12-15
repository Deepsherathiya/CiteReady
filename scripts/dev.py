"""Local dev server: the API plus the front-end files, on one port.

Run:  .venv\\Scripts\\python scripts\\dev.py      → http://localhost:8787

Only the front-end files are served, by name. Mounting the whole project folder would
also serve .env (the API key) and the source code.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import uvicorn  # noqa: E402
from fastapi.responses import FileResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402

from api.index import app  # noqa: E402

FRONTEND = {"/": "index.html", "/index.html": "index.html", "/styles.css": "styles.css", "/app.js": "app.js"}


def _serve(name: str):
    return lambda: FileResponse(ROOT / name, headers={"Cache-Control": "no-store"})


for path, name in FRONTEND.items():
    app.add_api_route(path, _serve(name), methods=["GET"], include_in_schema=False)
app.mount("/examples", StaticFiles(directory=ROOT / "examples"), name="examples")

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]) if len(sys.argv) > 1 else 8787, log_level="warning")
