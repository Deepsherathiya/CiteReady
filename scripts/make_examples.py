"""Regenerate the pre-run example reports in public/examples/ (calls the live pipeline + Gemini).

Run:  .venv\\Scripts\\python scripts\\make_examples.py

Licensing: MDN (CC BY-SA 2.5) and web.dev (CC BY 4.0) are openly licensed, so their audits ship in
full with attribution. Pages without an open licence keep only a 25-word preview of each passage.
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

from core.pipeline import run_audit  # noqa: E402

OUT = ROOT / "public" / "examples"

EXAMPLES = [
    {"file": "mdn.json", "url": "https://developer.mozilla.org/en-US/docs/Web/HTTP/Guides/Caching",
     "query": "how does the browser decide if a cached response is still fresh",
     "licence": "MDN Web Docs content, CC BY-SA 2.5, by Mozilla Contributors."},
    {"file": "webdev.json", "url": "https://web.dev/articles/vitals",
     "query": "what are the core web vitals metrics and their good thresholds",
     "licence": "web.dev content, CC BY 4.0, by Google."},
    {"file": "razorpay.json", "url": "https://razorpay.com",
     "query": "what payment methods does razorpay support",
     "licence": None},
]
PREVIEW_WORDS = 25


def main():
    index = []
    for ex in EXAMPLES:
        status, body = run_audit(ex["url"], ex["query"])
        if status != 200:
            sys.exit(f"{ex['url']}: HTTP {status} {body.get('errors')} (not saving a degraded example; try again)")
        if ex["licence"] is None:
            for c in body["chunks"]:
                words = c["text"].split()
                c["text"] = " ".join(words[:PREVIEW_WORDS]) + (" …" if len(words) > PREVIEW_WORDS else "")
            note = "Passage text shortened to previews; the page belongs to its owner."
        else:
            note = ex["licence"]
        body["example"] = {"source_note": note}
        (OUT / ex["file"]).write_text(json.dumps(body, ensure_ascii=False, indent=1), encoding="utf-8")
        index.append({"file": ex["file"], "title": body["meta"]["title"], "url": body["meta"]["final_url"],
                      "query": body["meta"]["query"], "score": body["score"]["total"]})
        a = body["analysis"] or {}
        print(f"{ex['file']}: score {body['score']['total']}, {body['meta']['timings']['total']}s, "
              f"model {body['meta']['models']['llm']}, reason: {a.get('best_passage_reason', '')[:110]!r}")
    (OUT / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
