"""Phase 9, step 2: a local page for labelling the eval set by hand.

Run:  .venv\\Scripts\\python eval\\label_tool.py      → http://localhost:8790

For each page you see the target query and every chunk in page order, exactly as the audit cuts
them, and you answer two questions (PRD §10):
  1. Does the page answer the query directly? (yes / no)
  2. Which chunk is the best passage for the query? (or "none is relevant")

Blind on purpose: no relevance scores, ranks or AI verdicts are shown, so the labels are your
judgement rather than a reaction to the model's. Each save writes that row of eval/labels.csv,
including an "anchor" (heading path + first words) so a label can be re-matched if chunking
ever changes.

Phase 9, step 4 adds a second tab here for judging the AI's suggested missing subtopics.
"""

import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import uvicorn  # noqa: E402
from fastapi import FastAPI, HTTPException  # noqa: E402
from fastapi.responses import HTMLResponse  # noqa: E402
from pydantic import BaseModel  # noqa: E402

from eval.snapshot import LABELS, PAGES, SNAP, chunks_for  # noqa: E402

FIELDS = ["url", "query", "answers_query_directly", "best_passage_chunk_id", "best_passage_anchor", "notes"]
app = FastAPI()


def read_rows() -> list[dict]:
    with LABELS.open(encoding="utf-8", newline="") as f:
        return [{k: (r.get(k) or "") for k in FIELDS} for r in csv.DictReader(f)]


def write_rows(rows: list[dict]):
    tmp = LABELS.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    tmp.replace(LABELS)  # atomic: a crash mid-write can't leave a half-written labels file


def anchor(c: dict) -> str:
    words = c["text"].split()[:10]
    return f"{' > '.join(c['heading_path']) or '(no heading)'} :: {' '.join(words)}"


def load_chunks(pid: str) -> list[dict]:
    saved = json.loads((SNAP / f"{pid}.json").read_text(encoding="utf-8"))
    return chunks_for(saved["html"], saved["final_url"])[1]


@app.get("/api/pages")
def pages():
    meta = json.loads(PAGES.read_text(encoding="utf-8"))
    rows = read_rows()
    out = []
    for n, row in enumerate(rows, 1):
        pid = f"p{n:02d}"
        m = meta.get(pid, {})
        out.append({"id": pid, "url": row["url"], "query": row["query"], "status": m.get("status", "missing"),
                    "error": m.get("error"), "n_chunks": m.get("n_chunks"),
                    "labelled": bool(row["answers_query_directly"])})
    return out


@app.get("/api/pages/{pid}")
def page(pid: str):
    meta = json.loads(PAGES.read_text(encoding="utf-8")).get(pid)
    if not meta or meta.get("status") != "ok":
        raise HTTPException(404, "No usable snapshot for this page.")
    row = read_rows()[int(pid[1:]) - 1]
    chunks = load_chunks(pid)
    return {"id": pid, "url": row["url"], "query": row["query"], "title": meta.get("title"),
            "label": {k: row[k] for k in ("answers_query_directly", "best_passage_chunk_id", "notes")},
            "chunks": [{"id": c["id"], "heading_path": c["heading_path"], "word_count": c["word_count"],
                        "text": c["text"]} for c in chunks]}


class Label(BaseModel):
    answers_query_directly: str  # "yes" | "no"
    best_passage_chunk_id: str  # chunk id, or "none"
    notes: str = ""


@app.post("/api/pages/{pid}")
def save(pid: str, label: Label):
    if label.answers_query_directly not in ("yes", "no"):
        raise HTTPException(400, "answers_query_directly must be yes or no")
    rows = read_rows()
    i = int(pid[1:]) - 1
    chunks = {str(c["id"]): c for c in load_chunks(pid)}
    if label.best_passage_chunk_id != "none" and label.best_passage_chunk_id not in chunks:
        raise HTTPException(400, "unknown chunk id")
    rows[i]["answers_query_directly"] = label.answers_query_directly
    rows[i]["best_passage_chunk_id"] = label.best_passage_chunk_id
    rows[i]["best_passage_anchor"] = "" if label.best_passage_chunk_id == "none" else anchor(chunks[label.best_passage_chunk_id])
    rows[i]["notes"] = label.notes.replace("\n", " ").strip()
    write_rows(rows)
    return {"ok": True}


PAGE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>CiteReady · label the eval set</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
  :root { --bg:#F7F6F2; --surface:#fff; --border:#E3E0D8; --text:#16181D; --muted:#5B6170; --accent:#1F4D3F; --soft:#E3EEE9; --bad:#B3362B; }
  * { box-sizing: border-box; } body { margin:0; font:15px/1.55 Inter, system-ui, sans-serif; background:var(--bg); color:var(--text); }
  header { padding:14px 24px; border-bottom:1px solid var(--border); display:flex; gap:16px; align-items:center; flex-wrap:wrap; background:var(--surface); position:sticky; top:0; z-index:2; }
  h1 { font:400 22px Georgia, serif; margin:0; } .muted { color:var(--muted); } .small { font-size:13px; }
  main { display:grid; grid-template-columns:300px 1fr; min-height:calc(100vh - 60px); }
  nav { border-right:1px solid var(--border); padding:12px; overflow:auto; max-height:calc(100vh - 60px); position:sticky; top:60px; }
  nav button { display:block; width:100%; text-align:left; font:inherit; font-size:13.5px; background:none; border:1px solid transparent; border-radius:8px; padding:8px 10px; cursor:pointer; color:var(--text); }
  nav button[aria-current="true"] { border-color:var(--accent); background:var(--soft); }
  nav button:disabled { color:var(--muted); cursor:not-allowed; text-decoration:line-through; }
  .dot { display:inline-block; width:16px; } section { padding:20px 28px 80px; max-width:980px; }
  .query { font:400 26px/1.2 Georgia, serif; margin:4px 0 6px; }
  .q { background:var(--surface); border:1px solid var(--border); border-radius:10px; padding:14px 16px; margin:16px 0; }
  .q legend { font-weight:600; padding:0 4px; } .q label { margin-right:18px; cursor:pointer; }
  .chunk { background:var(--surface); border:1px solid var(--border); border-radius:10px; margin:10px 0; }
  .chunk.picked { border-color:var(--accent); box-shadow:0 0 0 1px var(--accent); }
  .chunk > label { display:flex; gap:10px; padding:10px 14px; cursor:pointer; align-items:baseline; }
  .path { font-weight:600; } .text { white-space:pre-line; padding:0 14px 12px 38px; font-size:14.5px; }
  .text.clamped { max-height:7.5em; overflow:hidden; -webkit-mask-image:linear-gradient(#000 60%, transparent); mask-image:linear-gradient(#000 60%, transparent); }
  .more { margin:0 0 10px 38px; font:inherit; font-size:13px; color:var(--accent); background:none; border:0; cursor:pointer; text-decoration:underline; }
  textarea { width:100%; font:inherit; padding:8px; border:1px solid var(--border); border-radius:8px; }
  .bar { position:fixed; bottom:0; left:300px; right:0; background:var(--surface); border-top:1px solid var(--border); padding:12px 28px; display:flex; gap:12px; align-items:center; }
  .btn { font:600 14px Inter, sans-serif; padding:10px 16px; border-radius:8px; border:1px solid var(--accent); background:var(--accent); color:#fff; cursor:pointer; }
  .btn.ghost { background:none; color:var(--accent); } .err { color:var(--bad); } :focus-visible { outline:2px solid #2F6FEB; outline-offset:2px; }
</style></head>
<body>
<header><h1>Label the eval set</h1><span class="muted small" id="progress"></span>
<span class="muted small">Blind labelling: no model scores are shown. Judge only from the query and the passages.</span></header>
<main><nav id="nav" aria-label="Pages"></nav><section id="page"><p class="muted">Pick a page on the left.</p></section></main>
<div class="bar"><button class="btn" id="save">Save and next</button><button class="btn ghost" id="save-only">Save</button><span id="msg" class="small" role="status"></span></div>
<script>
const $ = (s) => document.querySelector(s);
let pages = [], current = null;
function el(tag, attrs = {}, ...kids) { const e = document.createElement(tag); for (const [k, v] of Object.entries(attrs)) { if (v === false || v == null) continue; if (k.startsWith("on")) e.addEventListener(k.slice(2), v); else e.setAttribute(k, v === true ? "" : v); } for (const k of kids.flat()) if (k != null) e.append(k instanceof Node ? k : document.createTextNode(k)); return e; }
async function loadNav() {
  pages = await (await fetch("/api/pages")).json();
  const done = pages.filter(p => p.labelled).length, usable = pages.filter(p => p.status === "ok").length;
  $("#progress").textContent = `${done} of ${usable} usable pages labelled`;
  $("#nav").replaceChildren(...pages.map(p => el("button", { disabled: p.status !== "ok", title: p.error || p.url, "aria-current": String(current === p.id), onclick: () => open(p.id) },
    el("span", { class: "dot" }, p.status !== "ok" ? "✕" : p.labelled ? "✓" : "•"), `${p.id} · ${new URL(p.url).host}`)));
}
async function open(id) {
  current = id; await loadNav();
  const p = await (await fetch(`/api/pages/${id}`)).json();
  const L = p.label;
  const answers = el("fieldset", { class: "q" }, el("legend", {}, "1. Does the page answer the query directly?"),
    ...["yes", "no"].map(v => el("label", {}, el("input", { type: "radio", name: "answers", value: v, checked: L.answers_query_directly === v }), ` ${v}`)),
    el("p", { class: "muted small" }, "Yes = at least one passage answers the query on its own, completely enough to quote."));
  const list = el("div", {});
  const pick = (v) => { for (const c of list.children) c.classList.toggle("picked", c.dataset.id === v); };
  for (const c of p.chunks) {
    const text = el("div", { class: "text" + (c.word_count > 70 ? " clamped" : "") }, c.text);
    const more = c.word_count > 70 ? el("button", { class: "more", type: "button", onclick: (e) => { text.classList.toggle("clamped"); e.target.textContent = text.classList.contains("clamped") ? "show all" : "show less"; } }, "show all") : null;
    list.append(el("div", { class: "chunk", "data-id": String(c.id) },
      el("label", {}, el("input", { type: "radio", name: "best", value: String(c.id), checked: L.best_passage_chunk_id === String(c.id), onchange: () => pick(String(c.id)) }),
        el("span", {}, el("span", { class: "path" }, c.heading_path.join(" › ") || "(no heading)"), el("span", { class: "muted small" }, `  · chunk ${c.id} · ${c.word_count} words`))),
      text, more));
  }
  const none = el("label", { class: "small" }, el("input", { type: "radio", name: "best", value: "none", checked: L.best_passage_chunk_id === "none", onchange: () => pick("none") }), " None of the passages is relevant to the query");
  $("#page").replaceChildren(
    el("p", { class: "muted small" }, `${p.id} · `, el("a", { href: p.url, target: "_blank", rel: "noopener" }, p.url)),
    el("p", { class: "query" }, `“${p.query}”`), el("p", { class: "muted small" }, p.title || ""),
    answers,
    el("fieldset", { class: "q" }, el("legend", {}, "2. Which passage would you quote to answer the query?"), el("p", { class: "muted small" }, `${p.chunks.length} passages, in page order. Pick the single best one.`), none, list),
    el("fieldset", { class: "q" }, el("legend", {}, "Notes (optional)"), el("textarea", { id: "notes", rows: 2 }, L.notes || "")));
  pick(L.best_passage_chunk_id); $("#msg").textContent = ""; window.scrollTo(0, 0);
}
async function save(next) {
  if (!current) return;
  const a = document.querySelector('input[name="answers"]:checked'), b = document.querySelector('input[name="best"]:checked');
  if (!a || !b) { $("#msg").className = "small err"; $("#msg").textContent = "Answer both questions first."; return; }
  const res = await fetch(`/api/pages/${current}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ answers_query_directly: a.value, best_passage_chunk_id: b.value, notes: $("#notes").value }) });
  $("#msg").className = "small" + (res.ok ? "" : " err"); $("#msg").textContent = res.ok ? `Saved ${current}.` : "Save failed.";
  await loadNav();
  if (res.ok && next) { const todo = pages.find(p => p.status === "ok" && !p.labelled && p.id !== current) || pages.find(p => p.status === "ok" && p.id > current); if (todo) open(todo.id); }
}
$("#save").onclick = () => save(true); $("#save-only").onclick = () => save(false);
loadNav().then(() => { const first = pages.find(p => p.status === "ok" && !p.labelled); if (first) open(first.id); });
</script></body></html>"""


@app.get("/", response_class=HTMLResponse)
def index():
    return PAGE


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8790, log_level="warning")
