"""Phase 7b: build the editable DOCX report from audit JSON with python-docx (PRD §8.8).

Why DOCX on the server and PDF in the browser: the browser's print engine already renders the
results page pixel-accurately, so PDF costs nothing server-side. But agencies need a file they
can edit and rebrand (white-label), which means a real Word document, and there is no reliable
way to make one in the browser without a heavy library. python-docx is pure Python and small,
so it fits the serverless bundle (WeasyPrint-style PDF rendering would need native libraries).

Input is an audit that already passed AuditResponse validation; nothing is fetched or re-run.
All text from the audited page goes through `clean()`, because XML rejects control characters
that real web pages sometimes contain.

White-label: no logo, empty author fields, built-in Word styles (so the navigation pane and
"change styles" work), one accent colour the agency can swap in the style gallery.
"""

from __future__ import annotations

import io
import re
from datetime import datetime
from urllib.parse import urlsplit

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

ACCENT = RGBColor(0x1F, 0x4D, 0x3F)
MUTED = RGBColor(0x5B, 0x61, 0x70)
BORDER_HEX = "D9D6CE"
HEADER_FILL = "F0EEE8"
BODY_FONT = "Calibri"
HEADING_FONT = "Georgia"

COMPONENT_LABELS = {
    "relevance": "Query relevance",
    "structure": "Extractability & structure",
    "evidence": "Evidence & specificity",
    "credibility": "Credibility signals",
    "coverage": "Topic coverage",
}
STATUS_TEXT = {"pass": "Pass", "warn": "Warn", "fail": "Fail"}

METHOD_TEXT = (
    "The GEO Readiness Score estimates how likely this page is to be retrieved and quoted by AI answer "
    "engines (such as ChatGPT, Perplexity and Google AI Overviews) for the target query. It is the sum of "
    "five components: query relevance, extractability and structure, evidence and specificity, credibility "
    "signals, and topic coverage. Their weights are v1 design heuristics, not research findings. Relevance "
    "is measured with text embeddings; the verdict, vague claims, missing subtopics and suggested copy come "
    "from an AI model whose quotes were checked word for word against the page. The score is never a number "
    "the AI model chose. The report estimates readiness only: it does not measure whether any engine actually "
    "cites the page."
)

# XML 1.0 allows tab, newline, carriage return and everything from U+0020, minus surrogates/FFFE/FFFF.
_INVALID_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff￾￿]")


def clean(text) -> str:
    return _INVALID_XML.sub("", "" if text is None else str(text))


def filename(audit: dict) -> str:
    """geo-audit-<domain>-<YYYY-MM-DD>.docx (PRD §7)."""
    host = (urlsplit(audit["meta"]["final_url"]).hostname or "page").lower()
    host = re.sub(r"^www\.", "", host)
    host = re.sub(r"[^a-z0-9.-]", "-", host)[:60] or "page"
    day = (audit["meta"].get("fetched_at") or "")[:10]
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        day = datetime.utcnow().strftime("%Y-%m-%d")
    return f"geo-audit-{host}-{day}.docx"


# ---------------------------------------------------------------- styling helpers


def _set_font(style_or_run, name: str):
    """Set a font for every script (Word keeps separate East-Asian / complex-script slots)."""
    style_or_run.font.name = name
    el = style_or_run.element if hasattr(style_or_run, "element") else style_or_run._element
    rpr = el.get_or_add_rPr()
    fonts = rpr.find(qn("w:rFonts"))
    if fonts is None:
        fonts = OxmlElement("w:rFonts")
        rpr.append(fonts)
    for attr in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
        fonts.set(qn(attr), name)
    # Built-in styles point at *theme* fonts (e.g. Calibri Light), which override the names above.
    for attr in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
        if fonts.get(qn(attr)) is not None:
            del fonts.attrib[qn(attr)]


def _setup_styles(doc: Document):
    normal = doc.styles["Normal"]
    _set_font(normal, BODY_FONT)
    normal.font.size = Pt(10.5)
    normal.paragraph_format.space_after = Pt(6)
    normal.paragraph_format.line_spacing = 1.2

    for name, size, before in (("Title", 30, 0), ("Heading 1", 18, 18), ("Heading 2", 13, 12)):
        st = doc.styles[name]
        _set_font(st, HEADING_FONT)
        st.font.size = Pt(size)
        st.font.bold = name == "Heading 2"
        st.font.color.rgb = ACCENT if name != "Title" else RGBColor(0x16, 0x18, 0x1D)
        st.paragraph_format.space_before = Pt(before)
        st.paragraph_format.space_after = Pt(6)
    # the Title style draws a bottom border by default; the report doesn't want it
    ppr = doc.styles["Title"].element.find(qn("w:pPr"))
    if ppr is not None and ppr.find(qn("w:pBdr")) is not None:
        ppr.remove(ppr.find(qn("w:pBdr")))

    quote = doc.styles["Quote"]
    _set_font(quote, BODY_FONT)
    quote.font.italic = False
    quote.font.size = Pt(10.5)
    quote.font.color.rgb = RGBColor(0x16, 0x18, 0x1D)
    quote.paragraph_format.left_indent = Cm(0.6)
    _left_border(quote.element.get_or_add_pPr(), ACCENT)


def _left_border(ppr, color: RGBColor):
    borders = OxmlElement("w:pBdr")
    left = OxmlElement("w:left")
    for k, v in (("w:val", "single"), ("w:sz", "18"), ("w:space", "8"), ("w:color", str(color))):
        left.set(qn(k), v)
    borders.append(left)
    ppr.append(borders)


def _shade(cell, fill: str):
    tcpr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    tcpr.append(shd)


def _table(doc: Document, header: list[str], rows: list[list[str]], widths_cm: list[float],
           right_align: set[int] = frozenset()):
    """A table with light grey borders and a shaded header row."""
    table = doc.add_table(rows=1, cols=len(header))
    table.alignment = WD_TABLE_ALIGNMENT.LEFT
    tblpr = table._tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        el = OxmlElement(f"w:{edge}")
        for k, v in (("w:val", "single"), ("w:sz", "4"), ("w:space", "0"), ("w:color", BORDER_HEX)):
            el.set(qn(k), v)
        borders.append(el)
    tblpr.append(borders)

    def fill(cells, values, bold=False):
        for i, (cell, value) in enumerate(zip(cells, values)):
            cell.width = Cm(widths_cm[i])
            p = cell.paragraphs[0]
            p.paragraph_format.space_after = Pt(2)
            if i in right_align:
                p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            run = p.add_run(clean(value))
            run.bold = bold

    fill(table.rows[0].cells, header, bold=True)
    for cell in table.rows[0].cells:
        _shade(cell, HEADER_FILL)
    for values in rows:
        fill(table.add_row().cells, values)
    doc.add_paragraph()
    return table


def _muted(paragraph, text: str, size: float = 9.5):
    run = paragraph.add_run(clean(text))
    run.font.color.rgb = MUTED
    run.font.size = Pt(size)
    return run


def _page_number_footer(doc: Document, label: str):
    footer = doc.sections[0].footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    _muted(footer, f"{label} · page ", 8.5)
    run = footer.add_run()
    run.font.size = Pt(8.5)
    run.font.color.rgb = MUTED
    for kind, text in (("begin", None), (None, " PAGE "), ("end", None)):
        if kind:
            fld = OxmlElement("w:fldChar")
            fld.set(qn("w:fldCharType"), kind)
            run._r.append(fld)
        else:
            instr = OxmlElement("w:instrText")
            instr.set(qn("xml:space"), "preserve")
            instr.text = text
            run._r.append(instr)


def _path(path: list[str]) -> str:
    return " › ".join(path) if path else "(no heading)"


# ---------------------------------------------------------------- the report


def build_docx(audit: dict) -> bytes:
    """Return the .docx file for one validated audit (the /api/audit response shape)."""
    meta, score, analysis = audit["meta"], audit["score"], audit.get("analysis")
    chunks = {c["id"]: c for c in audit["chunks"]}
    host = (urlsplit(meta["final_url"]).hostname or meta["final_url"]).removeprefix("www.")
    day = (meta.get("fetched_at") or "")[:10]

    doc = Document()
    _setup_styles(doc)
    section = doc.sections[0]
    section.left_margin = section.right_margin = Cm(2.2)
    section.top_margin = section.bottom_margin = Cm(2.0)

    props = doc.core_properties  # white-label: no tool or person named as the author
    props.title = clean(f"GEO Readiness Report: {meta.get('title') or host}")
    props.subject = clean(meta["query"])
    props.author = ""
    props.last_modified_by = ""
    props.comments = ""
    props.keywords = "GEO, AI search, readiness"

    _page_number_footer(doc, f"GEO readiness report · {host}")

    # 1. cover
    doc.add_paragraph("GEO Readiness Report", style="Title")
    sub = doc.add_paragraph()
    sub_run = sub.add_run(clean(meta.get("title") or "Untitled page"))
    sub_run.font.size = Pt(15)
    sub_run.font.name = HEADING_FONT
    for label, value in (("URL", meta["final_url"]), ("Target query", meta["query"]), ("Audited", day)):
        p = doc.add_paragraph()
        p.paragraph_format.space_after = Pt(2)
        _muted(p, f"{label}: ", 10)
        p.add_run(clean(value))

    big = doc.add_paragraph()
    big.paragraph_format.space_before = Pt(36)
    big.paragraph_format.space_after = Pt(0)
    num = big.add_run(str(score["total"]))
    num.font.size = Pt(72)
    num.font.name = HEADING_FONT
    num.font.color.rgb = ACCENT
    out_of = big.add_run(" / 100")
    out_of.font.size = Pt(20)
    out_of.font.color.rgb = MUTED
    label = "Strong" if score["total"] >= 75 else "Fair" if score["total"] >= 50 else "Weak"
    _muted(doc.add_paragraph(), f"GEO Readiness Score · {label} readiness", 11)
    if score.get("partial"):
        _muted(doc.add_paragraph(), f"{score['max_available']:g} of 100 points could be assessed in this run.", 10)
    doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)

    # 2. score breakdown
    doc.add_heading("Score breakdown", level=1)
    rows = [[COMPONENT_LABELS.get(k, k), str(c["points"]), str(c["max"])] for k, c in score["breakdown"].items()]
    rows.append(["Total", str(score["total"]), "100"])
    table = _table(doc, ["Component", "Points", "Weight"], rows, [9.5, 3, 3], right_align={1, 2})
    for cell in table.rows[-1].cells:
        for run in cell.paragraphs[0].runs:
            run.bold = True
    if not score.get("calibrated", True):
        _muted(doc.add_paragraph(), "Relevance thresholds are provisional: not yet calibrated on labelled pages.")

    doc.add_heading("How each point was earned", level=2)
    item_rows = []
    for k, comp in score["breakdown"].items():
        for it in comp["items"]:
            pts = "not assessed" if it["points"] is None else f"{round(it['points'], 1):g} / {it['max']:g}"
            item_rows.append([f"{COMPONENT_LABELS.get(k, k)}: {it['label']}", it["detail"], pts])
    _table(doc, ["Item", "Why", "Points"], item_rows, [5.5, 8, 3], right_align={2})

    # 3. summary
    doc.add_heading("Summary", level=1)
    verdict = analysis.get("answers_query_directly") if analysis else None
    p = doc.add_paragraph()
    p.add_run("Does the page answer the query directly? ").bold = True
    p.add_run("Not assessed (AI analysis unavailable)." if verdict is None else
              "Yes. At least one passage answers the query on its own." if verdict else
              "No. No single passage answers the query on its own.")
    best_id = analysis.get("best_passage_chunk_id") if analysis else None
    best = chunks.get(best_id) or next((c for c in audit["chunks"] if c.get("rank") == 1), None)
    if best:
        doc.add_heading("Most quotable passage", level=2)
        _muted(doc.add_paragraph(), _path(best["heading_path"]))
        for para in [x for x in clean(best["text"]).split("\n\n") if x.strip()]:
            doc.add_paragraph(para.strip(), style="Quote")
        if analysis and analysis.get("best_passage_reason"):
            doc.add_paragraph(clean(analysis["best_passage_reason"]))
    kc = audit["keyword_coverage"]
    if kc["terms"]:
        p = doc.add_paragraph()
        p.add_run("Keyword coverage: ").bold = True
        p.add_run(f"{kc['page']:.0%} of the query's key terms appear on the page, {kc['top_passage']:.0%} in the top passage.")
        if kc["missing_from_page"]:
            p.add_run(" Not found: " + ", ".join(kc["missing_from_page"]) + ".")

    # 4. fixes
    doc.add_heading("Fixes", level=1)
    if not analysis:
        doc.add_paragraph("The AI analysis was unavailable for this audit, so no content fixes were generated. "
                          "The technical checks below still apply.")
    else:
        doc.add_heading("Vague claims to sharpen", level=2)
        if analysis.get("vague_claims"):
            _muted(doc.add_paragraph(), "Each quote was checked word for word against the page. "
                                        "[Brackets] mark facts only the site owner can fill in.")
            for c in analysis["vague_claims"]:
                p = doc.add_paragraph(style="List Bullet")
                p.add_run(f"“{clean(c['text'])}”").italic = True
                p.add_run(" → ")
                p.add_run(clean(c["suggestion"]))
                if c["chunk_id"] in chunks:
                    _muted(p, f"  (section: {_path(chunks[c['chunk_id']]['heading_path'])})")
        else:
            doc.add_paragraph("No vague claims found in the most relevant passages.")

        doc.add_heading("Missing subtopics", level=2)
        if analysis.get("missing_subtopics"):
            for t in analysis["missing_subtopics"]:
                doc.add_paragraph(clean(t), style="List Bullet")
        else:
            doc.add_paragraph("No essential subtopics missing for this query.")

        doc.add_heading("Suggested FAQs", level=2)
        if analysis.get("suggested_faqs"):
            for f in analysis["suggested_faqs"]:
                q = doc.add_paragraph()
                q.paragraph_format.space_after = Pt(0)
                q.add_run(clean(f["question"])).bold = True
                doc.add_paragraph(clean(f["answer"]))
        else:
            doc.add_paragraph("No FAQ suggestions.")

        if analysis.get("intro_rewrite"):
            doc.add_heading("Answer-first intro", level=2)
            doc.add_paragraph(clean(analysis["intro_rewrite"]), style="Quote")
            _muted(doc.add_paragraph(), "Answers the query in its first sentence. [Brackets] mark facts to fill in.")

    # 5. technical checks
    doc.add_heading("Technical checks", level=1)
    _table(doc, ["Check", "Status", "Detail"],
           [[r["label"], STATUS_TEXT.get(r["status"], r["status"]), r["detail"]] for r in audit["rules"]],
           [6, 2, 8.5])

    # 6. method and limitations
    doc.add_heading("Method and limitations", level=1)
    doc.add_paragraph(METHOD_TEXT)
    if audit.get("errors"):
        _muted(doc.add_paragraph(), "Notes from this run: " + " ".join(clean(e["message"]) for e in audit["errors"]))

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
