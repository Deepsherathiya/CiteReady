"""Tests for core/rules.py: each check on small inputs, then all rules on three fixture pages."""

from pathlib import Path

import pytest

from core import rules as R
from core.extract import extract
from core.text import has_numbers, is_question

FIX = Path(__file__).parent / "fixtures"


def H(*spec):
    """H(1, 'Title', 2, 'Sub') -> heading dicts."""
    return [{"level": spec[i], "text": spec[i + 1]} for i in range(0, len(spec), 2)]


def status(rules, rule_id):
    return next(r for r in rules if r["id"] == rule_id)["status"]


# ---------------------------------------------------------------- text helpers


@pytest.mark.parametrize("text,expected", [
    ("Plans cost $15 per user", True),
    ("62% of agencies", True),
    ("over 1,200 customers", True),
    ("3x faster", True),
    ("125+ payment methods", True),
    ("In 2026 we launched", False),
    ("Step 3 is the easy one", False),
    ("1. Do this\n2. Then that", False),
    ("No figures in here at all", False),
])
def test_has_numbers(text, expected):
    assert has_numbers(text) is expected


@pytest.mark.parametrize("text,expected", [
    ("What does it cost?", True),
    ("How to choose a CRM", True),
    ("Is a free CRM enough?", True),
    ("Is a free CRM enough", False),  # auxiliary start needs a "?"
    ("Do not share with others", False),  # a command, not a question (seen on MDN)
    ("Pricing", False),
    ("FAQ", False),
    ("How", False),
])
def test_is_question(text, expected):
    assert is_question(text) is expected


# ---------------------------------------------------------------- single checks


@pytest.mark.parametrize("title,expected", [
    (None, "fail"), ("Hi", "warn"), ("A" * 61, "warn"), ("A good title here", "pass"),
])
def test_title(title, expected):
    assert R.check_title(title)["status"] == expected


@pytest.mark.parametrize("desc,expected", [
    (None, "fail"), ("Too short", "warn"), ("x" * 161, "warn"), ("x" * 120, "pass"),
])
def test_meta_description(desc, expected):
    assert R.check_meta_description(desc)["status"] == expected


def test_single_h1():
    assert R.check_single_h1(H(2, "Only an H2"))["status"] == "fail"
    assert R.check_single_h1(H(1, "One"))["status"] == "pass"
    many = R.check_single_h1(H(1, "Banner", 1, "Banner", 1, "Other"))
    assert many["status"] == "warn" and many["value"] == 3 and "repeated" in many["detail"]


def test_heading_hierarchy():
    assert R.check_heading_hierarchy([])["status"] == "fail"
    assert R.check_heading_hierarchy(H(1, "a", 2, "b", 3, "c", 2, "d", 3, "e"))["status"] == "pass"
    assert R.check_heading_hierarchy(H(1, "a", 3, "skip"))["value"] == 1
    assert R.check_heading_hierarchy(H(3, "starts deep", 1, "x"))["status"] == "warn"
    # going back up two levels is fine
    assert R.check_heading_hierarchy(H(1, "a", 2, "b", 3, "c", 1, "d"))["status"] == "pass"


def test_question_headings_ignore_h1():
    assert R.check_question_headings(H(1, "What is a CRM?", 2, "Pricing"))["status"] == "warn"
    assert R.check_question_headings(H(1, "CRM", 3, "Is a free CRM enough?"))["status"] == "pass"


def test_faq():
    assert R.check_faq(H(2, "Pricing"), [])["status"] == "warn"
    assert R.check_faq(H(2, "Frequently asked questions"), [])["status"] == "pass"
    assert R.check_faq(H(2, "Pricing"), ["FAQPage"])["value"] == 1
    assert R.check_faq(H(2, "FAQs"), ["FAQPage"])["value"] == 2


def test_structured_data():
    assert R.check_structured_data([])["status"] == "fail"
    assert R.check_structured_data(["Article"])["status"] == "pass"


def test_author_sources():
    assert R.check_author(None, None)["status"] == "fail"
    assert R.check_author("Priya", "jsonld")["status"] == "pass"
    assert R.check_author("Priya", "heuristic")["status"] == "warn"


def test_date_prefers_marked_up_value():
    assert R.check_date(None, None, {})["status"] == "fail"
    assert R.check_date("2026-01-01", None, {"published": "heuristic"})["status"] == "warn"
    mixed = R.check_date("2020-05-04", "2024-10-31", {"published": "heuristic", "modified": "jsonld"})
    assert mixed["status"] == "pass" and "modified 2024-10-31" in mixed["detail"]


def test_specificity_bands():
    with_num = "This passage says agencies pay $40 per seat on average for their tools."
    without = "This passage talks in general terms about tools without any figure at all."
    assert R.check_specificity([])["status"] == "fail"
    assert R.check_specificity([with_num, with_num, without])["status"] == "pass"  # 67%
    assert R.check_specificity([with_num, without, without, without])["status"] == "warn"  # 25%
    assert R.check_specificity([without] * 6)["status"] == "fail"


def test_outbound_and_depth():
    assert R.check_outbound_citations(0)["status"] == "warn"
    assert R.check_outbound_citations(3)["status"] == "pass"
    assert R.check_content_depth(100)["status"] == "fail"
    assert R.check_content_depth(250)["status"] == "warn"
    assert R.check_content_depth(900)["detail"].endswith("in-depth")


def test_passages_skip_headings_and_fragments():
    md = "# Title\n\nShort bit.\n\n" + "A real paragraph with enough words to count as a passage for checking. " * 2
    assert len(R.passages_from_markdown(md)) == 1


def test_chunks_override_paragraph_fallback():
    page = extract((FIX / "article.html").read_text(encoding="utf-8"), "https://a.test/")
    chunks = [{"text": "No figures here, just general words about tools and teams."}] * 3
    assert status(R.run_rules(page, chunks), "specificity") == "fail"


# ---------------------------------------------------------------- three fixture pages


def run(name: str, url: str) -> list[dict]:
    return R.run_rules(extract((FIX / name).read_text(encoding="utf-8"), url))


def test_every_rule_has_the_contract_shape():
    rules = run("article.html", "https://agencytools.test/guides/crm")
    assert len(rules) == 12
    assert len({r["id"] for r in rules}) == 12
    for r in rules:
        assert set(r) == {"id", "label", "status", "detail", "value"}
        assert r["status"] in {"pass", "warn", "fail"}


def test_well_built_article_passes_everything_but_length():
    rules = run("article.html", "https://agencytools.test/guides/crm")
    # the fixture is ~250 words, inside the "short" band; every other check passes
    assert {r["id"]: r["status"] for r in rules if r["status"] != "pass"} == {"content_depth": "warn"}


def test_bare_page_fails_basics():
    rules = run("bare.html", "https://bare.test/")
    got = {r["id"]: r["status"] for r in rules}
    assert got == {
        "title": "warn",  # "Hi": too short
        "meta_description": "fail",
        "single_h1": "warn",  # two H1s
        "heading_hierarchy": "warn",  # H1 → H3
        "question_headings": "warn",
        "faq": "warn",
        "structured_data": "fail",  # the only JSON-LD block is invalid
        "author": "fail",
        "date": "fail",
        "specificity": "fail",  # vague marketing copy, no figures
        "outbound_citations": "warn",
        "content_depth": "fail",  # under 150 words
    }


def test_product_page_mixed_results():
    rules = run("product.html", "https://pipelinecrm.test/")
    got = {r["id"]: r["status"] for r in rules}
    assert got["title"] == "pass"
    assert got["meta_description"] == "warn"  # over 160 characters
    assert got["single_h1"] == "warn"  # mobile + desktop copies
    assert got["heading_hierarchy"] == "warn"  # H1 → H3
    assert got["structured_data"] == "pass"
    assert got["question_headings"] == "warn"
    assert got["specificity"] == "warn"  # 1 of 5 passages has figures
    assert "repeated" in next(r for r in rules if r["id"] == "single_h1")["detail"]


def test_summarize_for_prompt():
    text = R.summarize(run("bare.html", "https://bare.test/"))
    assert text.count("\n") == 11
    assert "[FAIL] Meta description" in text
