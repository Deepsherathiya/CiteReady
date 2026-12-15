"""Fetch + extract + rule-check one or more real URLs and print what came out. Manual check.

Run:  .venv\\Scripts\\python scripts\\try_page.py https://example.com/article [more urls...]
Add --save to keep the HTML in tests/fixtures/live/ (git-ignored) for offline experiments.
Add --chunks to list every chunk with its heading path and word count.
"""

import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
# Windows consoles default to cp1252, which can't print characters like → or “ ”.
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from core.chunk import chunk  # noqa: E402
from core.errors import AuditError  # noqa: E402
from core.extract import extract  # noqa: E402
from core.fetch import fetch  # noqa: E402
from core.rules import run_rules  # noqa: E402

LIVE = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "live"


def main(urls: list[str], save: bool, show_chunks: bool):
    for url in urls:
        print("=" * 80)
        print(url)
        t = time.monotonic()
        try:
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
        counts = {s: sum(r["status"] == s for r in rules) for s in ("pass", "warn", "fail")}
        print(f"  rules       : {counts['pass']} pass, {counts['warn']} warn, {counts['fail']} fail")
        for r in rules:
            print(f"    {r['status'].upper():4}  {r['label'][:42]:42}  {r['detail'][:90]}")


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        sys.exit(__doc__)
    main(args, save="--save" in sys.argv, show_chunks="--chunks" in sys.argv)
