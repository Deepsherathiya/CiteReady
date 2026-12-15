"""Fetch + extract + rule-check one or more real URLs and print what came out. Manual check.

Run:  .venv\\Scripts\\python scripts\\try_page.py https://example.com/article [more urls...]
Add --save to keep the HTML in tests/fixtures/live/ (git-ignored) for offline experiments.
Add --chunks to list every chunk with its heading path and word count.
Add --query "your question" to rank chunks by relevance (calls the Gemini embedding API).
Add --analyze (with --query) to run the LLM analysis on the top passages.
A path to a local .html file works in place of a URL (no fetch, for fixtures).
"""

import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
# Windows consoles default to cp1252, which can't print characters like → or “ ”.
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from core.chunk import chunk  # noqa: E402
from core.analyze import analyze  # noqa: E402
from core.embed import dense_rank, keyword_coverage, lexical_rank  # noqa: E402
from core.errors import AuditError  # noqa: E402
from core.extract import extract  # noqa: E402
from core.fetch import fetch  # noqa: E402
from core.rules import run_rules  # noqa: E402

LIVE = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "live"


def main(urls: list[str], save: bool, show_chunks: bool, query: str | None, run_llm: bool = False):
    for url in urls:
        print("=" * 80)
        print(url)
        t = time.monotonic()
        try:
            if Path(url).is_file():  # local fixture: skip the fetch
                html = Path(url).read_text(encoding="utf-8")
                fr = type("F", (), {"html": html, "final_url": f"https://local.test/{Path(url).name}",
                                    "redirects": [], "size_bytes": len(html.encode())})()
            else:
                fr = fetch(url)
            page = extract(fr.html, fr.final_url)
        except AuditError as e:
            print(f"  ERROR {e.status} {e.code}: {e.message}  ({time.monotonic() - t:.1f}s)")
            continue
        if save:
            LIVE.mkdir(parents=True, exist_ok=True)
            name = re.sub(r"[^a-z0-9]+", "-", fr.final_url.lower().split("://", 1)[1]).strip("-")[:80]
            (LIVE / f"{name}.html").write_text(fr.html, encoding="utf-8")
        h = page.headings
        print(f"  final url   : {fr.final_url}  ({len(fr.redirects)} redirects, {fr.size_bytes:,} bytes, {time.monotonic() - t:.1f}s)")
        print(f"  title       : {page.title!r}")
        print(f"  meta desc   : {(page.meta_description or '')[:90]!r}")
        print(f"  canonical   : {page.canonical}   lang: {page.lang}")
        print(f"  headings    : H1={sum(x['level'] == 1 for x in h)} H2={sum(x['level'] == 2 for x in h)} H3={sum(x['level'] == 3 for x in h)}")
        for x in h[:6]:
            print(f"                {'  ' * (x['level'] - 1)}H{x['level']} {x['text'][:70]}")
        print(f"  main text   : {page.word_count} words via {page.main_source}, {len(re.findall(r'^#{1,6} ', page.main_markdown, re.M))} heading markers kept")
        print(f"  json-ld     : {page.jsonld_types}")
        print(f"  author/dates: {page.author!r} / published {page.published} / modified {page.modified}   sources: {page.signal_sources}")
        print(f"  outbound    : {page.outbound_links} links in main content")
        print(f"  scripts     : {page.script_count} tags, {page.script_bytes:,} inline bytes")
        cr = chunk(page.main_markdown)
        print(f"  warnings    : {page.warnings + cr.warnings}")
        wc = sorted(c["word_count"] for c in cr.chunks)
        print(f"  chunks      : {len(cr.chunks)} (of {cr.total_before_cap}), words min {wc[0]} / median {wc[len(wc) // 2]} / max {wc[-1]}, "
              f"{sum(c['has_numbers'] for c in cr.chunks)} with figures, {sum(c['heading_is_question'] for c in cr.chunks)} under question headings, "
              f"{sum(bool(c['merged_paths']) for c in cr.chunks)} merged, {cr.duplicates_removed} repeats dropped")
        if show_chunks:
            for c in cr.chunks:
                path = " > ".join(p[:35] for p in c["heading_path"]) or "(no heading)"
                flags = ("Q " if c["heading_is_question"] else "") + ("# " if c["has_numbers"] else "") + ("M" if c["merged_paths"] else "")
                print(f"    {c['id']:>2} {c['word_count']:>4}w {flags:6} {path[:90]}")
        rules = run_rules(page, cr.chunks)
        if query:
            dense = show_ranking(query, page, cr.chunks)
            if run_llm and dense:
                by_id = {c["id"]: c for c in cr.chunks}
                show_analysis(query, page, [by_id[r["id"]] for r in dense], rules)
        counts = {s: sum(r["status"] == s for r in rules) for s in ("pass", "warn", "fail")}
        print(f"  rules       : {counts['pass']} pass, {counts['warn']} warn, {counts['fail']} fail")
        for r in rules:
            print(f"    {r['status'].upper():4}  {r['label'][:42]:42}  {r['detail'][:90]}")


def show_analysis(query, page, ranked_chunks, rules):
    from core.rules import summarize
    try:
        r = analyze(query, page.title, page.headings, ranked_chunks, summarize(rules))
    except AuditError as e:
        print(f"  analysis    : ERROR {e.status} {e.code}: {e.message}")
        return
    print(f"  analysis    : {r.model}, {r.latency_s}s, attempts {r.attempts}, first-try valid {r.first_try_valid}, "
          f"partial {r.partial}, claims dropped {len(r.dropped_claims)}, best-id fallback {r.best_passage_fallback}")
    a = r.analysis or {}
    print(f"    answers directly : {a.get('answers_query_directly')}   best passage #{a.get('best_passage_chunk_id')}: {a.get('best_passage_reason')}")
    print(f"    missing subtopics: {a.get('missing_subtopics')}")
    for c in a.get("vague_claims", []):
        print(f"    vague  #{c['chunk_id']}: {c['text']!r}  ->  {c['suggestion']!r}")
    for d in r.dropped_claims:
        print(f"    DROPPED #{d['chunk_id']} ({d['reason']}): {d['text']!r}")
    for f in a.get("suggested_faqs", []):
        print(f"    faq    : {f['question']}  ->  {f['answer'][:110]!r}")
    print(f"    intro ({len(a.get('intro_rewrite', '').split())}w): {a.get('intro_rewrite')!r}")
    for e in r.errors:
        print(f"    ERROR  : {e}")


def show_ranking(query: str, page, chunks: list[dict]):
    t = time.monotonic()
    try:
        dense = dense_rank(query, chunks)
    except AuditError as e:
        print(f"  ranking     : ERROR {e.status} {e.code}: {e.message}")
        return None
    took = time.monotonic() - t
    by_id = {c["id"]: c for c in chunks}
    scores = [r["relevance"] for r in dense]
    print(f"  query       : {query!r}")
    print(f"  dense       : {len(chunks)} chunks embedded in {took:.1f}s; cosine top {scores[0]:.3f}, "
          f"median {scores[len(scores) // 2]:.3f}, bottom {scores[-1]:.3f}, gap top-1 to top-2 {scores[0] - scores[1] if len(scores) > 1 else 0:.3f}")
    for r in dense[:5]:
        c = by_id[r["id"]]
        path = " > ".join(p[:30] for p in c["heading_path"]) or "(no heading)"
        print(f"    #{r['id']:<3} {r['relevance']:.3f}  {path[:60]:60}  {c['text'][:70]!r}")
    lex = lexical_rank(query, chunks)
    print(f"  lexical top3: " + ", ".join(f"#{r['id']} ({r['relevance']:.2f})" for r in lex[:3]))
    cov = keyword_coverage(query, page.main_text, by_id[dense[0]["id"]])
    print(f"  keywords    : terms {cov['terms']}, page {cov['page']:.0%}, top passage {cov['top_passage']:.0%}, missing {cov['missing_from_page']}")
    return dense


if __name__ == "__main__":
    argv = sys.argv[1:]
    query = None
    if "--query" in argv:
        i = argv.index("--query")
        query = argv[i + 1] if i + 1 < len(argv) else None
        del argv[i:i + 2]
    args = [a for a in argv if not a.startswith("--")]
    if not args:
        sys.exit(__doc__)
    main(args, save="--save" in argv, show_chunks="--chunks" in argv, query=query, run_llm="--analyze" in argv)
