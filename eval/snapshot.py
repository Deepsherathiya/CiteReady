"""Phase 9, step 1: save every eval page once, so labels and eval runs use the same HTML.

Run:  .venv\\Scripts\\python eval\\snapshot.py            (only fetches pages not saved yet)
      .venv\\Scripts\\python eval\\snapshot.py --refetch  (fetch everything again: labels may go stale!)

Why: chunk ids depend on the exact HTML. Live pages change, so labelling today and evaluating
next week against a re-fetched page could silently point labels at different passages. Each
page is fetched once into eval/snapshots/ (git-ignored: third-party HTML) and eval/pages.json
records its SHA-256, so every run can prove it used the same bytes.

No model calls here: fetch + extract + chunk only.
"""

import csv
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

from core.chunk import chunk  # noqa: E402
from core.errors import AuditError  # noqa: E402
from core.extract import extract  # noqa: E402
from core.fetch import fetch  # noqa: E402

EVAL = ROOT / "eval"
SNAP = EVAL / "snapshots"
LABELS = EVAL / "labels.csv"
PAGES = EVAL / "pages.json"


def page_id(n: int) -> str:
    return f"p{n:02d}"


def load_rows() -> list[dict]:
    with LABELS.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def chunks_for(html: str, url: str) -> tuple[dict, list[dict]]:
    page = extract(html, url)
    result = chunk(page.main_markdown)
    info = {"title": page.title, "word_count": page.word_count, "main_source": page.main_source,
            "n_chunks": len(result.chunks), "warnings": page.warnings + result.warnings}
    return info, result.chunks


def main(refetch: bool):
    SNAP.mkdir(exist_ok=True)
    rows = load_rows()
    old = json.loads(PAGES.read_text(encoding="utf-8")) if PAGES.exists() else {}
    pages = {}
    for n, row in enumerate(rows, 1):
        pid = page_id(n)
        path = SNAP / f"{pid}.json"
        entry = {"id": pid, "url": row["url"], "query": row["query"]}
        try:
            saved = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
            if refetch or saved is None or saved.get("url") != row["url"]:  # new row or URL edited in labels.csv
                fetched = fetch(row["url"])
                saved = {"url": row["url"], "final_url": fetched.final_url, "html": fetched.html}
                path.write_text(json.dumps(saved), encoding="utf-8")
            entry["final_url"] = saved["final_url"]
            entry["sha256"] = hashlib.sha256(saved["html"].encode("utf-8")).hexdigest()
            info, chunks = chunks_for(saved["html"], saved["final_url"])
            entry.update(info, status="ok")
            if pid in old and old[pid].get("sha256") not in (None, entry["sha256"]):
                entry["warnings"] = entry["warnings"] + ["HTML changed since the last snapshot: re-check labels"]
            print(f"{pid} ok    {info['n_chunks']:>3} chunks  {info['word_count']:>5} words  {row['url']}")
        except AuditError as e:
            entry.update(status="error", error=f"{e.status} {e.code}: {e.message}")
            print(f"{pid} ERROR {e.status} {e.code:<16} {row['url']}")
        pages[pid] = entry
    PAGES.write_text(json.dumps(pages, ensure_ascii=False, indent=1), encoding="utf-8")
    ok = sum(p["status"] == "ok" for p in pages.values())
    print(f"\n{ok} of {len(pages)} pages usable. Saved eval/pages.json")


if __name__ == "__main__":
    main(refetch="--refetch" in sys.argv)
