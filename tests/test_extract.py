"""Offline tests for core/extract.py, using hand-written fixture pages."""

from pathlib import Path

import pytest

from core.errors import UnreadablePage
from core.extract import JS_WARNING, extract, site_key

FIX = Path(__file__).parent / "fixtures"
URL = "https://agencytools.test/guides/crm"


def load(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def article():
    return extract(load("article.html"), URL)


def test_page_metadata(article):
    assert article.title == "How to Choose a CRM for a Small Agency (2026 Guide)"
    assert article.meta_description.startswith("A practical guide")
    assert article.canonical == "https://agencytools.test/guides/crm-for-agencies"
    assert article.lang == "en-GB"


def test_heading_outline_in_order(article):
    assert article.headings[:3] == [
        {"level": 1, "text": "How to choose a CRM for a small agency"},
        {"level": 2, "text": "What does a CRM cost for small teams?"},
        {"level": 3, "text": "Hidden costs to check"},
    ]
    assert sum(h["level"] == 1 for h in article.headings) == 1


def test_main_content_keeps_structure_and_drops_boilerplate(article):
    md = article.main_markdown
    assert "## What does a CRM cost for small teams?" in md
    assert "### Hidden costs to check" in md
    assert "62%" in article.main_text
    assert "All rights reserved" not in md  # footer
    assert "Twitter" not in md  # nav
    assert "](" not in article.main_text  # link markup stripped from plain text
    assert 150 < article.word_count < 400


def test_jsonld_types_from_graph_and_arrays(article):
    assert {"Article", "Organization", "Brand", "FAQPage", "Person", "Question"} <= set(article.jsonld_types)


def test_author_and_dates_prefer_jsonld(article):
    assert article.author == "Priya Shah"
    assert article.published == "2026-03-02"
    assert article.modified == "2026-06-10"


def test_outbound_links_count_only_other_sites_in_main_content(article):
    # two external links in the article; the internal checklist link and the nav Twitter link don't count
    assert article.outbound_links == 2


def test_clean_article_has_no_warnings(article):
    assert article.warnings == []


def test_bare_page_survives_bad_markup():
    page = extract(load("bare.html"), "https://bare.test/")
    assert page.title == "Hi"
    assert page.meta_description is None
    assert page.jsonld_types == []  # invalid JSON-LD skipped, not crashed on
    assert page.author is None
    assert [h["level"] for h in page.headings] == [1, 3, 1]
    assert page.outbound_links == 0


def test_spa_shell_is_rejected_as_js_rendered():
    with pytest.raises(UnreadablePage) as e:
        extract(load("spa.html"), "https://app.test/")
    assert e.value.code == "js_rendered"


def test_thin_script_heavy_page_gets_warning():
    words = " ".join(["word"] * 80)
    scripts = "".join(f"<script src='/s{i}.js'></script>" for i in range(25))
    html = f"<html><head><title>x</title>{scripts}</head><body><article><h1>Title</h1><p>{words}.</p></article></body></html>"
    page = extract(html, "https://thin.test/")
    assert JS_WARNING in page.warnings


@pytest.mark.parametrize("a,b,same", [
    ("www.example.com", "blog.example.com", True),
    ("example.co.uk", "shop.example.co.uk", True),
    ("example.com", "example.org", False),
    ("a.co.uk", "b.co.uk", False),
])
def test_site_key(a, b, same):
    assert (site_key(a) == site_key(b)) is same


def test_signal_sources_recorded(article):
    assert article.signal_sources == {"author": "jsonld", "published": "jsonld", "modified": "jsonld"}
    assert article.main_source == "trafilatura"


def test_heading_text_skips_hidden_and_button_content():
    html = """<html><body><article><h1>Web Vitals<span hidden>Save to collection</span>
    <button>Share</button><span aria-hidden="true">#</span></h1>
    <p>""" + "Real body text about the topic. " * 20 + """</p></article></body></html>"""
    assert extract(html, "https://x.test/").headings[0]["text"] == "Web Vitals"


def test_hidden_headings_are_ignored():
    html = "<html><body><h1>Shown</h1><h2 style='display:none'>Hidden</h2><p>" + "word " * 60 + "</p></body></html>"
    assert [h["text"] for h in extract(html, "https://x.test/").headings] == ["Shown"]


def test_dom_fallback_restores_headings(monkeypatch):
    """When trafilatura returns text but no headings, the DOM rebuild is used instead."""
    import core.extract as E

    flat = "\n\n".join(["Plain paragraph text with several words in it."] * 10)
    monkeypatch.setattr(E.trafilatura, "extract", lambda *a, **k: flat)
    html = "<html><body><header><nav>Menu Home Pricing</nav></header><main>" + "".join(
        f"<section><h2>Section {i}?</h2><p>{'Specific detail number %d for buyers. ' % i * 4}</p></section>" for i in range(4)
    ) + "</main><footer>Copyright notice here</footer></body></html>"
    page = E.extract(html, "https://x.test/")
    assert page.main_source == "dom_fallback"
    assert "## Section 0?" in page.main_markdown
    assert "Menu" not in page.main_markdown and "Copyright" not in page.main_markdown


def test_markdown_to_text_keeps_underscores_inside_words():
    from core.extract import markdown_to_text
    assert markdown_to_text("Set **user_id** and _note_ in `config`") == "Set user_id and note in config"


def test_markdown_to_text_removes_escapes():
    from core.extract import markdown_to_text
    assert markdown_to_text(r"One-Click Checkout \ T\&C apply, 5 \* 3, \#1") == "One-Click Checkout T&C apply, 5 * 3, #1"


def test_markdown_to_text_leaves_no_space_before_punctuation():
    from core.extract import markdown_to_text
    assert markdown_to_text("two states: **fresh** and **stale**.") == "two states: fresh and stale."
    assert markdown_to_text("falling back to `fetch()`.") == "falling back to fetch()."
    assert markdown_to_text("| a | b |") == "a b"
