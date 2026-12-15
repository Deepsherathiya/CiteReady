"""Phase 9: run the full pipeline on every snapshotted eval page and compute the PRD §10 metrics.

Run:  .venv\\Scripts\\python eval\\run_eval.py                     full run (embeddings + LLM)
      .venv\\Scripts\\python eval\\run_eval.py --repeat 2          run twice: measures score variance
      .venv\\Scripts\\python eval\\run_eval.py --skip-llm --embed-model gemini-embedding-2 --tag emb2
                                                              ranking-only comparison, saves LLM quota
      .venv\\Scripts\\python eval\\run_eval.py --metrics-only eval/runs/<run>   recompute from a saved run

Each run is saved to eval/runs/<timestamp>[-tag]/ as results.json (per-page outputs: ids, scores,
verdicts; no page text), metrics.json and report.md. Runs are committed so every number in the
README can be traced to the run that produced it.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

from core import gemini  # noqa: E402
from core.embed import lexical_rank  # noqa: E402
from core.errors import AuditError, ModelUnavailable  # noqa: E402
from core.fetch import FetchResult  # noqa: E402
from core.pipeline import run_audit  # noqa: E402
from core.score import COSINE_CEIL, COSINE_FLOOR, STRONG_MATCH  # noqa: E402
from eval import metrics as M  # noqa: E402

EVAL = ROOT / "eval"
RUNS = EVAL / "runs"
JUDGEMENTS = EVAL / "subtopic_judgements.csv"


# ---------------------------------------------------------------- inputs


def load_labels() -> dict[str, dict]:
    with (EVAL / "labels.csv").open(encoding="utf-8", newline="") as f:
        return {f"p{n:02d}": row for n, row in enumerate(csv.DictReader(f), 1)}


def load_pages() -> dict[str, dict]:
    return json.loads((EVAL / "pages.json").read_text(encoding="utf-8"))


def snapshot_fetcher(pid: str, expected_sha: str):
    saved = json.loads((EVAL / "snapshots" / f"{pid}.json").read_text(encoding="utf-8"))
    sha = hashlib.sha256(saved["html"].encode("utf-8")).hexdigest()
    if sha != expected_sha:
        raise SystemExit(f"{pid}: snapshot changed since labelling (hash mismatch). Re-run eval/snapshot.py and re-check labels.")

    def fetch(url):
        return FetchResult(url, saved["final_url"], 200, "text/html", saved["html"], len(saved["html"]), [])
    return fetch


def llm_unavailable(*args, **kwargs):
    raise ModelUnavailable("Skipped for a ranking-only run.", code="llm_skipped")


# ---------------------------------------------------------------- one page


def run_page(pid: str, page: dict, skip_llm: bool) -> dict:
    fetcher = snapshot_fetcher(pid, page["sha256"])
    started = time.monotonic()
    try:
        status, body = run_audit(page["url"], page["query"], fetcher=fetcher,
                                 analyzer=llm_unavailable if skip_llm else None)
    except AuditError as e:
        return {"pid": pid, "status": "error", "error": f"{e.status} {e.code}: {e.message}"}
    chunks = body["chunks"]
    dense = sorted((c for c in chunks if c["relevance"] is not None), key=lambda c: c["rank"])
    analysis = body["analysis"] or {}
    return {
        "pid": pid,
        "status": status,
        "wall_s": round(time.monotonic() - started, 2),
        "n_chunks": len(chunks),
        "ranking_method": body["ranking_method"],
        "dense_order": [c["id"] for c in dense] if body["ranking_method"] == "dense" else None,
        "dense_scores": {str(c["id"]): c["relevance"] for c in dense} if body["ranking_method"] == "dense" else None,
        "lexical_order": [r["id"] for r in lexical_rank(page["query"], chunks)],
        "score": body["score"]["total"],
        "components": body["score"]["components"],
        "score_partial": body["score"]["partial"],
        "verdict_pred": analysis.get("answers_query_directly"),
        "best_pred": analysis.get("best_passage_chunk_id"),
        "missing_subtopics": analysis.get("missing_subtopics", []),
        "analysis_info": body["analysis_info"],
        "models": body["meta"]["models"],
        "timings": body["meta"]["timings"],
        "errors": [e["code"] for e in body["errors"]],
    }


# ---------------------------------------------------------------- metrics


def load_judgements() -> dict[tuple[str, str], bool]:
    if not JUDGEMENTS.exists():
        return {}
    with JUDGEMENTS.open(encoding="utf-8", newline="") as f:
        return {(r["pid"], r["subtopic"]): r["useful"] == "yes" for r in csv.DictReader(f)}


def compute(results: list[dict], labels: dict[str, dict], primary_llm: str | None) -> dict:
    first = [r for r in results if r.get("repeat", 0) == 0 and r["status"] != "error"]
    lab = {pid: l for pid, l in labels.items() if l.get("answers_query_directly") in ("yes", "no")}
    out: dict = {"pages_run": len(first), "pages_labelled": sum(r["pid"] in lab for r in first)}

    # 1. verdict agreement (LLM answers_query_directly vs your label)
    pairs = [(r["verdict_pred"], lab[r["pid"]]["answers_query_directly"] == "yes")
             for r in first if r["pid"] in lab and r["verdict_pred"] is not None]
    out["verdict"] = M.accuracy(pairs)

    # 2–4. best passage: dense vs lexical ranking vs the LLM's own pick
    gold_rows = [r for r in first if r["pid"] in lab and lab[r["pid"]]["best_passage_chunk_id"] not in ("", "none")]
    gold = [int(lab[r["pid"]]["best_passage_chunk_id"]) for r in gold_rows]
    dense_rows = [(r, g) for r, g in zip(gold_rows, gold) if r["dense_order"]]
    if dense_rows:
        d_rank, d_gold = [r["dense_order"] for r, _ in dense_rows], [g for _, g in dense_rows]
        out["dense"] = {"hit@1": M.hit_at_k(d_rank, d_gold, 1), "hit@3": M.hit_at_k(d_rank, d_gold, 3), "mrr": M.mrr(d_rank, d_gold)}
    l_rank = [r["lexical_order"] for r in gold_rows]
    out["lexical"] = {"hit@1": M.hit_at_k(l_rank, gold, 1), "hit@3": M.hit_at_k(l_rank, gold, 3), "mrr": M.mrr(l_rank, gold)}
    picks = [(r["best_pred"], g) for r, g in zip(gold_rows, gold) if r["best_pred"] is not None]
    out["llm_best_passage"] = {"n": len(picks), "agree": sum(p == g for p, g in picks),
                               "rate": round(sum(p == g for p, g in picks) / len(picks), 3) if picks else None}

    # 5. schema pass rate and model use
    infos = [r["analysis_info"] for r in first if r["analysis_info"]]
    out["schema"] = {"n": len(infos), "first_try_valid": sum(i["first_try_valid"] for i in infos),
                     "rate": round(sum(i["first_try_valid"] for i in infos) / len(infos), 3) if infos else None,
                     "partial": sum(i["partial"] for i in infos),
                     "quotes_dropped": sum(i["dropped_claims"] for i in infos),
                     "subtopics_dropped": sum(len(i.get("dropped_subtopics", [])) for i in infos)}
    llms = [r["models"]["llm"] for r in first if r["models"]["llm"]]
    out["llm_models"] = {m: llms.count(m) for m in sorted(set(llms))}
    out["fallback_used"] = sum(m != primary_llm for m in llms) if primary_llm else None

    # 6. missing-subtopic precision (your yes/no per suggestion)
    judged = load_judgements()
    verdicts = [judged[(r["pid"], s)] for r in first for s in r["missing_subtopics"] if (r["pid"], s) in judged]
    total = sum(len(r["missing_subtopics"]) for r in first)
    out["subtopics"] = {**M.precision(verdicts), "suggested": total, "judged": len(verdicts)}

    # 7. latency (snapshots: no fetch time; live fetch measured separately)
    t = [r["timings"] for r in first]
    out["latency"] = {"total": M.latency([x["total"] for x in t]), "embed": M.latency([x["embed"] for x in t]),
                      "llm": M.latency([x["llm"] for x in t if x["llm"] > 0.05])}

    # 8. calibration of the relevance thresholds
    pos, neg, top_yes, top_no = [], [], [], []
    for r, g in dense_rows:
        scores = r["dense_scores"]
        if str(g) in scores:
            pos.append(scores[str(g)])
            neg += [v for k, v in scores.items() if k != str(g)]
    for r in first:
        if r["pid"] in lab and r["dense_order"]:
            top = r["dense_scores"][str(r["dense_order"][0])]
            (top_yes if lab[r["pid"]]["answers_query_directly"] == "yes" else top_no).append(top)
    cut = M.best_threshold(top_yes, top_no)
    out["calibration"] = {
        "current": {"floor": COSINE_FLOOR, "ceil": COSINE_CEIL, "strong_match": STRONG_MATCH},
        "best_vs_others_auc": M.auc(pos, neg),
        "strong_match_suggested": M.best_threshold(pos, neg),
        "top_cosine_answering_pages": sorted(top_yes), "top_cosine_non_answering_pages": sorted(top_no),
        "top_cosine_verdict_cutoff": cut,
        "top_cosine_verdict_auc": M.auc(top_yes, top_no),
    }

    # 9. run-to-run variance (when --repeat > 1)
    by_page: dict[str, list[dict]] = {}
    for r in results:
        if r["status"] != "error":
            by_page.setdefault(r["pid"], []).append(r)
    repeated = {pid: rs for pid, rs in by_page.items() if len(rs) > 1}
    if repeated:
        spreads = [M.spread([x["score"] for x in rs]) for rs in repeated.values()]
        flips = sum(len({x["verdict_pred"] for x in rs if x["verdict_pred"] is not None}) > 1 for rs in repeated.values())
        out["variance"] = {"pages": len(repeated), "score_range_median": M.percentile([s["range"] for s in spreads], 50),
                           "score_range_max": max(s["range"] for s in spreads), "verdict_flips": flips}
    return out


# ---------------------------------------------------------------- report


def pct(x):
    return "–" if x is None else f"{x:.0%}"


def report(m: dict, meta: dict) -> str:
    L = [f"# Eval run {meta['run']}", "",
         f"- Pages run: {m['pages_run']} · labelled: {m['pages_labelled']} · repeats: {meta['repeat']}",
         f"- Models: embeddings `{meta['embed_model']}`, LLM `{meta['llm_model']}` (fallback `{meta['fallback_model']}`)"
         + (" · LLM skipped (ranking-only run)" if meta["skip_llm"] else ""),
         f"- Labels: one annotator; page snapshots fixed by SHA-256 in eval/pages.json", "",
         "| Metric | Result | n |", "|---|---|---|"]
    v = m["verdict"]
    if v["n"]:
        L.append(f"| Verdict agreement (answers directly) | {pct(v['accuracy'])} (TP {v['tp']}, TN {v['tn']}, FP {v['fp']}, FN {v['fn']}) | {v['n']} |")
    if "dense" in m:
        d = m["dense"]
        L.append(f"| Best passage, dense ranking hit@1 / hit@3 / MRR | {pct(d['hit@1']['rate'])} / {pct(d['hit@3']['rate'])} / {d['mrr']} | {d['hit@1']['n']} |")
    lx = m["lexical"]
    if lx["hit@1"]["n"]:
        L.append(f"| Best passage, lexical ranking hit@1 / hit@3 / MRR (ablation) | {pct(lx['hit@1']['rate'])} / {pct(lx['hit@3']['rate'])} / {lx['mrr']} | {lx['hit@1']['n']} |")
    b = m["llm_best_passage"]
    if b["n"]:
        L.append(f"| LLM best-passage agreement | {pct(b['rate'])} | {b['n']} |")
    s = m["schema"]
    if s["n"]:
        L.append(f"| Schema valid on first try | {pct(s['rate'])} ({s['partial']} partial) | {s['n']} |")
    st = m["subtopics"]
    if st["judged"]:
        L.append(f"| Missing-subtopic precision | {pct(st['precision'])} | {st['judged']} judged of {st['suggested']} |")
    lt = m["latency"]
    L.append(f"| Latency, no fetch (median / p90) | {lt['total']['median']} s / {lt['total']['p90']} s | {lt['total']['n']} |")
    if "variance" in m:
        va = m["variance"]
        L.append(f"| Score range across repeats (median / max) | {va['score_range_median']} / {va['score_range_max']} pts; {va['verdict_flips']} verdict flips | {va['pages']} |")
    c = m["calibration"]
    L += ["", "## Calibration", "",
          f"- Labelled best passage vs other passages, cosine AUC: {c['best_vs_others_auc']}",
          f"- Suggested strong-match threshold (max Youden J): {c['strong_match_suggested']}",
          f"- Top cosine on answering pages: {c['top_cosine_answering_pages']}",
          f"- Top cosine on non-answering pages: {c['top_cosine_non_answering_pages']}",
          f"- Verdict from top cosine alone: cut-off {c['top_cosine_verdict_cutoff']}, AUC {c['top_cosine_verdict_auc']}",
          f"- Current thresholds: {c['current']}", "",
          f"LLM models used: {m['llm_models']} · fallback used on {m['fallback_used']} page(s) · "
          f"quotes dropped {s['quotes_dropped']} · subtopics dropped as already covered {s['subtopics_dropped']}"]
    return "\n".join(L) + "\n"


# ---------------------------------------------------------------- main


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--pause", type=float, default=4.0, help="seconds between pages (free-tier pacing)")
    ap.add_argument("--tag", default="")
    ap.add_argument("--pages", default="", help="comma-separated ids, e.g. p03,p05")
    ap.add_argument("--embed-model")
    ap.add_argument("--llm-model")
    ap.add_argument("--skip-llm", action="store_true")
    ap.add_argument("--metrics-only", help="recompute metrics for a saved run folder")
    a = ap.parse_args()

    if a.embed_model:
        os.environ["GEMINI_EMBED_MODEL"] = a.embed_model
    if a.llm_model:
        os.environ["GEMINI_MODEL"] = a.llm_model
    labels = load_labels()

    if a.metrics_only:
        folder = Path(a.metrics_only).resolve()
        meta = json.loads((folder / "metrics.json").read_text(encoding="utf-8"))["meta"]
        results = json.loads((folder / "results.json").read_text(encoding="utf-8"))
    else:
        pages = {pid: p for pid, p in load_pages().items() if p["status"] == "ok"}
        if a.pages:
            pages = {pid: p for pid, p in pages.items() if pid in a.pages.split(",")}
        gemini.get_client()  # loads .env before reading model names
        meta = {"run": datetime.now().strftime("%Y%m%d-%H%M%S") + (f"-{a.tag}" if a.tag else ""),
                "repeat": a.repeat, "skip_llm": a.skip_llm, "embed_model": gemini.embed_model(),
                "llm_model": gemini.llm_model(), "fallback_model": gemini.llm_fallback_model(),
                "pages": sorted(pages)}
        results = []
        for rep in range(a.repeat):
            for i, (pid, page) in enumerate(pages.items()):
                r = run_page(pid, page, a.skip_llm)
                r["repeat"] = rep
                results.append(r)
                print(f"[{rep + 1}/{a.repeat}] {pid} status {r['status']} score {r.get('score')} "
                      f"verdict {r.get('verdict_pred')} best {r.get('best_pred')} "
                      f"dense#1 {(r.get('dense_order') or [None])[0]} {r.get('wall_s')}s {r.get('errors') or ''}")
                if i < len(pages) - 1 or rep < a.repeat - 1:
                    time.sleep(a.pause)
        folder = RUNS / meta["run"]
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")

    m = compute(results, labels, meta["llm_model"] if not meta["skip_llm"] else None)
    (folder / "metrics.json").write_text(json.dumps({"meta": meta, "metrics": m}, ensure_ascii=False, indent=1), encoding="utf-8")
    text = report(m, meta)
    (folder / "report.md").write_text(text, encoding="utf-8")
    print("\n" + text + f"\nSaved {folder.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
