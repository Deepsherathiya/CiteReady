"""Tests for the DOCX report and /api/report.docx. Built from the committed example audits."""

import copy
import io
import json
from pathlib import Path

import pytest
from docx import Document
from fastapi.testclient import TestClient

from api.index import app
from core.report_docx import build_docx, clean, filename

EXAMPLES = Path(__file__).parent.parent / "public" / "examples"
client = TestClient(app)


def example(name="webdev") -> dict:
    return json.loads((EXAMPLES / f"{name}.json").read_text(encoding="utf-8"))


def open_docx(data: bytes):
    return Document(io.BytesIO(data))


def all_text(doc) -> str:
    parts = [p.text for p in doc.paragraphs]
    for t in doc.tables:
        for row in t.rows:
            parts += [c.text for c in row.cells]
    return "\n".join(parts)


# ---------------------------------------------------------------- document contents


def test_sections_use_built_in_heading_styles():
    doc = open_docx(build_docx(example()))
    h1 = [p.text for p in doc.paragraphs if p.style.name == "Heading 1"]
    assert h1 == ["Score breakdown", "Summary", "Fixes", "Technical checks", "Method and limitations"]
    assert doc.paragraphs[0].style.name == "Title" and doc.paragraphs[0].text == "GEO Readiness Report"


def test_cover_has_page_details_and_score():
    audit = example()
    text = all_text(open_docx(build_docx(audit)))
    for expected in (audit["meta"]["title"], audit["meta"]["final_url"], audit["meta"]["query"], str(audit["score"]["total"])):
        assert expected in text


def test_score_table_and_checks_table():
    audit = example()
    doc = open_docx(build_docx(audit))
    score_table, items_table, checks_table = doc.tables
    assert [c.text for c in score_table.rows[0].cells] == ["Component", "Points", "Weight"]
    assert score_table.rows[-1].cells[1].text == str(audit["score"]["total"])
    assert len(checks_table.rows) == 1 + len(audit["rules"])
    assert {row.cells[1].text for row in checks_table.rows[1:]} <= {"Pass", "Warn", "Fail"}  # status as text
    assert len(items_table.rows) > 15  # every scoring item explained


def test_fixes_and_best_passage_present():
    audit = example()
    text = all_text(open_docx(build_docx(audit)))
    an = audit["analysis"]
    for c in an["vague_claims"]:
        assert c["text"] in text and c["suggestion"] in text
    for f in an["suggested_faqs"]:
        assert f["question"] in text
    best = next(c for c in audit["chunks"] if c["id"] == an["best_passage_chunk_id"])
    assert best["text"].split("\n\n")[0].strip()[:60] in text


def test_heading_fonts_are_not_theme_fonts():
    from docx.oxml.ns import qn
    doc = open_docx(build_docx(example()))
    for name in ("Title", "Heading 1", "Heading 2"):
        fonts = doc.styles[name].element.rPr.find(qn("w:rFonts"))
        assert fonts.get(qn("w:ascii")) == "Georgia" and fonts.get(qn("w:asciiTheme")) is None


def test_white_label_metadata():
    props = open_docx(build_docx(example())).core_properties
    assert props.author == "" and props.last_modified_by == ""
    assert "python-docx" not in (props.comments or "")
    assert props.title.startswith("GEO Readiness Report")


def test_works_without_analysis():
    audit = example()
    audit["analysis"], audit["analysis_info"] = None, None
    text = all_text(open_docx(build_docx(audit)))
    assert "AI analysis was unavailable" in text and "Not assessed" in text


def test_control_characters_from_pages_are_removed():
    audit = example()
    audit["chunks"][0]["text"] = "Bad\x00chars\x0bhere\x1f and fine"
    audit["analysis"]["best_passage_chunk_id"] = audit["chunks"][0]["id"]
    text = all_text(open_docx(build_docx(audit)))
    assert "Badcharshere and fine" in text
    assert clean("a\x00b\tc\nd") == "ab\tc\nd"


@pytest.mark.parametrize("url,day,expected", [
    ("https://www.Example.com/a", "2026-12-15T10:00:00+00:00", "geo-audit-example.com-2026-12-15.docx"),
    ("https://blog.site.co.uk/x", "2026-01-02T00:00:00+00:00", "geo-audit-blog.site.co.uk-2026-01-02.docx"),
])
def test_filename(url, day, expected):
    assert filename({"meta": {"final_url": url, "fetched_at": day}}) == expected


# ---------------------------------------------------------------- endpoint


def test_endpoint_returns_docx():
    r = client.post("/api/report.docx", json=example("mdn"))
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    assert r.headers["content-disposition"] == 'attachment; filename="geo-audit-developer.mozilla.org-2026-12-15.docx"'
    assert r.content[:2] == b"PK"  # a .docx is a zip file
    open_docx(r.content)


def test_endpoint_rejects_over_1mb():
    big = copy.deepcopy(example())
    big["chunks"][0]["text"] = "x" * 1_100_000
    r = client.post("/api/report.docx", json=big)
    assert r.status_code == 413 and r.json()["error"]["code"] == "report_too_large"


def test_endpoint_rejects_non_json():
    r = client.post("/api/report.docx", content=b"{not json", headers={"content-type": "application/json"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_report"


def test_endpoint_rejects_incomplete_audit():
    audit = example()
    del audit["score"]
    r = client.post("/api/report.docx", json=audit)
    assert r.status_code == 400 and "score" in r.json()["error"]["message"]


def test_endpoint_rejects_out_of_range_score():
    audit = example()
    audit["score"]["total"] = 250  # a tampered audit can't print an impossible score
    assert client.post("/api/report.docx", json=audit).status_code == 400
