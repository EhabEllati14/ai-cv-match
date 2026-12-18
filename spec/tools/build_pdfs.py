"""Build the specification PDFs from the Markdown sources in spec/.

Outputs (in spec/):
  AI-CV-Match-Full-Specification.pdf  every spec document, HR rules, DDL and all test cases
  AI-CV-Match-Test-Cases.pdf          test cases only

Usage:  python spec/tools/build_pdfs.py
Needs:  reportlab, arabic-reshaper, python-bidi; Windows fonts Arial + Consolas
        (or set SPEC_FONT_DIR to a folder with arial.ttf, arialbd.ttf, ariali.ttf, consola.ttf).
"""
from __future__ import annotations

import datetime as dt
import os
import re
import sys
from pathlib import Path
from xml.sax.saxutils import escape

import arabic_reshaper
from bidi.algorithm import get_display
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    BaseDocTemplate, Frame, KeepTogether, NextPageTemplate, PageBreak, PageTemplate,
    Paragraph, Preformatted, Spacer, Table, TableStyle,
)
from reportlab.platypus.tableofcontents import TableOfContents

SPEC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_cases import SECTIONS  # noqa: E402

FONT_DIR = Path(os.environ.get("SPEC_FONT_DIR", "C:/Windows/Fonts"))
pdfmetrics.registerFont(TTFont("Body", str(FONT_DIR / "arial.ttf")))
pdfmetrics.registerFont(TTFont("Body-Bold", str(FONT_DIR / "arialbd.ttf")))
pdfmetrics.registerFont(TTFont("Body-Italic", str(FONT_DIR / "ariali.ttf")))
pdfmetrics.registerFont(TTFont("Body-BoldItalic", str(FONT_DIR / "arialbi.ttf")))
pdfmetrics.registerFont(TTFont("Mono", str(FONT_DIR / "consola.ttf")))
pdfmetrics.registerFontFamily("Body", normal="Body", bold="Body-Bold",
                              italic="Body-Italic", boldItalic="Body-BoldItalic")

INK = colors.HexColor("#1f2933")
MUTED = colors.HexColor("#52606d")
ACCENT = colors.HexColor("#1d4ed8")
RULE = colors.HexColor("#cbd2d9")
HEAD_BG = colors.HexColor("#e4e7eb")
CODE_BG = colors.HexColor("#f5f7fa")

ST = {
    "title": ParagraphStyle("title", fontName="Body-Bold", fontSize=26, leading=32, textColor=INK, alignment=TA_CENTER),
    "subtitle": ParagraphStyle("subtitle", fontName="Body", fontSize=13, leading=18, textColor=MUTED, alignment=TA_CENTER),
    "h1": ParagraphStyle("h1", fontName="Body-Bold", fontSize=17, leading=22, textColor=INK, spaceBefore=4, spaceAfter=8),
    "h2": ParagraphStyle("h2", fontName="Body-Bold", fontSize=13, leading=17, textColor=ACCENT, spaceBefore=10, spaceAfter=5),
    "h3": ParagraphStyle("h3", fontName="Body-Bold", fontSize=11, leading=14, textColor=INK, spaceBefore=8, spaceAfter=3),
    "body": ParagraphStyle("body", fontName="Body", fontSize=9.5, leading=13, textColor=INK, spaceAfter=4),
    "bullet": ParagraphStyle("bullet", fontName="Body", fontSize=9.5, leading=13, textColor=INK, leftIndent=12, bulletIndent=2, spaceAfter=1.5),
    "bullet2": ParagraphStyle("bullet2", fontName="Body", fontSize=9.5, leading=13, textColor=INK, leftIndent=24, bulletIndent=14, spaceAfter=1.5),
    "quote": ParagraphStyle("quote", fontName="Body-Italic", fontSize=9.5, leading=13, textColor=MUTED, leftIndent=10, spaceAfter=4),
    "cell": ParagraphStyle("cell", fontName="Body", fontSize=8, leading=10, textColor=INK),
    "cellh": ParagraphStyle("cellh", fontName="Body-Bold", fontSize=8, leading=10, textColor=INK),
    "code": ParagraphStyle("code", fontName="Mono", fontSize=7.2, leading=9, textColor=INK),
    "toc1": ParagraphStyle("toc1", fontName="Body-Bold", fontSize=10, leading=15, leftIndent=0),
    "toc2": ParagraphStyle("toc2", fontName="Body", fontSize=9, leading=12, leftIndent=14, textColor=MUTED),
}

RTL_RE = re.compile(r"[\u0590-\u05FF\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF]")


def visual(text: str) -> str:
    """Shape Arabic and reorder RTL runs for reportlab (which has no bidi engine)."""
    if not RTL_RE.search(text):
        return text
    return get_display(arabic_reshaper.reshape(text))


def inline(md: str) -> str:
    """Convert inline Markdown (code, bold, italic, links) to reportlab mini-HTML."""
    md = visual(md)
    parts = re.split(r"(`[^`]+`)", md)
    out = []
    for p in parts:
        if p.startswith("`") and p.endswith("`") and len(p) > 1:
            out.append(f'<font face="Mono" color="#9a3412">{escape(p[1:-1])}</font>')
            continue
        s = escape(p)
        s = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"<u>\1</u>", s)
        s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
        s = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<i>\1</i>", s)
        out.append(s)
    return "".join(out)


def md_table(lines: list[str], width: float) -> Table:
    rows = []
    for ln in lines:
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        rows.append(cells)
    header, body = rows[0], [r for r in rows[2:]]
    ncol = len(header)
    data = [[Paragraph(inline(c), ST["cellh"]) for c in header]]
    for r in body:
        r = (r + [""] * ncol)[:ncol]
        data.append([Paragraph(inline(c), ST["cell"]) for c in r])
    # column widths proportional to content length, with floor
    lens = [max(len(row[i]) if i < len(row) else 0 for row in rows if row) for i in range(ncol)]
    lens = [min(max(l, 6), 70) for l in lens]
    tot = sum(lens)
    widths = [width * l / tot for l in lens]
    t = Table(data, colWidths=widths, repeatRows=1)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), HEAD_BG),
        ("GRID", (0, 0), (-1, -1), 0.4, RULE),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3),
        ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
    ]))
    return t


CODE_BOX = ParagraphStyle("codebox", parent=ST["code"], backColor=CODE_BG, borderColor=RULE,
                          borderWidth=0.4, borderPadding=4, leftIndent=4, rightIndent=4,
                          spaceBefore=6, spaceAfter=6)


def code_block(text: str, width: float) -> Preformatted:
    """Splittable code block; long lines wrap at ~110 monospace characters."""
    del width  # width is fixed by the frame; kept for a uniform call signature
    return Preformatted(text.rstrip("\n"), CODE_BOX, maxLineLength=110, newLineChars="  ")


def markdown_flowables(md: str, width: float, chapter: str) -> list:
    """Small Markdown renderer covering what the spec files use."""
    flow: list = []
    lines = md.splitlines()
    i = 0
    first_h1 = True
    para: list[str] = []

    def flush_para():
        if para:
            flow.append(Paragraph(inline(" ".join(para)), ST["body"]))
            para.clear()

    while i < len(lines):
        ln = lines[i]
        s = ln.strip()
        if s.startswith("```"):
            flush_para()
            j = i + 1
            buf = []
            while j < len(lines) and not lines[j].strip().startswith("```"):
                buf.append(lines[j])
                j += 1
            flow.append(code_block("\n".join(buf), width))
            flow.append(Spacer(1, 5))
            i = j + 1
            continue
        if s.startswith("|") and i + 1 < len(lines) and re.match(r"^\s*\|?\s*:?-{2,}", lines[i + 1]):
            flush_para()
            buf = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                buf.append(lines[i])
                i += 1
            flow.append(md_table(buf, width))
            flow.append(Spacer(1, 6))
            continue
        m = re.match(r"^(#{1,4})\s+(.*)", s)
        if m:
            flush_para()
            level, text = len(m.group(1)), m.group(2)
            if level == 1:
                if first_h1:
                    p = Paragraph(inline(chapter), ST["h1"])
                    p._toc = (0, chapter)
                    flow.append(p)
                    first_h1 = False
                else:
                    flow.append(Paragraph(inline(text), ST["h2"]))
            elif level == 2:
                p = Paragraph(inline(text), ST["h2"])
                p._toc = (1, text)
                flow.append(p)
            else:
                flow.append(Paragraph(inline(text), ST["h3"]))
            i += 1
            continue
        bm = re.match(r"^(\s*)([*-]|\d+\.)\s+(.*)", ln)
        if bm:
            flush_para()
            indent = len(bm.group(1).replace("\t", "    "))
            marker = bm.group(2)
            text = bm.group(3)
            # continuation lines
            j = i + 1
            while j < len(lines) and lines[j].startswith("   ") and lines[j].strip() and \
                    not re.match(r"^\s*([*-]|\d+\.)\s+", lines[j]) and not lines[j].strip().startswith(("```", "|")):
                text += " " + lines[j].strip()
                j += 1
            style = ST["bullet2"] if indent >= 2 else ST["bullet"]
            bullet = "•" if marker in "*-" else marker
            flow.append(Paragraph(inline(text), style, bulletText=bullet))
            i = j
            continue
        if s.startswith(">"):
            flush_para()
            flow.append(Paragraph(inline(s.lstrip("> ")), ST["quote"]))
            i += 1
            continue
        if not s:
            flush_para()
            i += 1
            continue
        para.append(s)
        i += 1
    flush_para()
    return flow


class SpecDoc(BaseDocTemplate):
    def __init__(self, path: Path, title: str, footer: str, **kw):
        super().__init__(str(path), pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm,
                         topMargin=16 * mm, bottomMargin=16 * mm, title=title,
                         author="AI CV Match & Optimize project", **kw)
        self.footer = footer
        portrait = Frame(self.leftMargin, self.bottomMargin, self.width, self.height, id="p")
        lw, lh = landscape(A4)
        land = Frame(14 * mm, 14 * mm, lw - 28 * mm, lh - 30 * mm, id="l")
        self.addPageTemplates([
            PageTemplate(id="portrait", frames=[portrait], onPage=self._decorate, pagesize=A4),
            PageTemplate(id="landscape", frames=[land], onPage=self._decorate, pagesize=landscape(A4)),
        ])

    def _decorate(self, canv, doc):
        canv.saveState()
        w, _h = canv._pagesize
        canv.setFont("Body", 7.5)
        canv.setFillColor(MUTED)
        canv.drawString(16 * mm, 9 * mm, self.footer)
        canv.drawRightString(w - 16 * mm, 9 * mm, f"Page {doc.page}")
        canv.setStrokeColor(RULE)
        canv.line(16 * mm, 12 * mm, w - 16 * mm, 12 * mm)
        canv.restoreState()

    def afterFlowable(self, flowable):
        toc = getattr(flowable, "_toc", None)
        if toc:
            level, text = toc
            text = text.replace("`", "").replace("**", "")
            key = f"k{id(flowable)}"
            self.canv.bookmarkPage(key)
            self.canv.addOutlineEntry(re.sub(r"<[^>]+>", "", text), key, level=level, closed=level > 0)
            self.notify("TOCEntry", (level, escape(text), self.page, key))


def test_case_flowables(width: float) -> list:
    flow: list = []
    total = sum(len(c) for *_x, c in SECTIONS)
    counts: dict[str, int] = {}
    prios: dict[str, int] = {}
    for *_x, cases in SECTIONS:
        for c in cases:
            counts[c[2]] = counts.get(c[2], 0) + 1
            prios[c[1]] = prios.get(c[1], 0) + 1
    h = Paragraph("Test Cases — Complete Catalogue", ST["h1"])
    h._toc = (0, "Test Cases — Complete Catalogue")
    flow.append(h)
    flow.append(Paragraph(
        f"<b>{total}</b> test cases in <b>{len(SECTIONS)}</b> areas. "
        "By type: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())) + ". "
        "By priority: " + ", ".join(f"{k} {v}" for k, v in sorted(prios.items())) + ". "
        "P1 blocks release; P2 must be fixed soon or waived in writing; P3 is optional. "
        "Tests marked with the Fake LLM run offline in CI; EVAL cases use the real Gemini model.", ST["body"]))
    summ = [["Area", "Name", "Task", "Cases", "P1"]]
    for code, name, task, cases in SECTIONS:
        summ.append([code, name, task, str(len(cases)), str(sum(1 for c in cases if c[1] == "P1"))])
    t = Table([[Paragraph(inline(c), ST["cellh" if r == 0 else "cell"]) for c in row] for r, row in enumerate(summ)],
              colWidths=[width * x for x in (0.1, 0.5, 0.16, 0.12, 0.12)], repeatRows=1)
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), HEAD_BG), ("GRID", (0, 0), (-1, -1), 0.4, RULE),
                           ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    flow += [t, NextPageTemplate("landscape"), PageBreak()]
    lw = landscape(A4)[0] - 28 * mm
    cw = [lw * x for x in (0.07, 0.04, 0.065, 0.165, 0.33, 0.33)]
    type_color = {"Happy": "#166534", "Negative": "#9a3412", "Edge": "#854d0e", "Security": "#991b1b", "Quality": "#1e40af"}
    for code, name, task, cases in SECTIONS:
        hdr = Paragraph(f"{escape(code)} — {escape(name)}  <font color='#52606d' size='9'>(implements {escape(task)})</font>", ST["h2"])
        hdr._toc = (1, f"{code} — {name}")
        rows = [[Paragraph(x, ST["cellh"]) for x in ("ID", "Pri", "Type", "Title", "Steps / input", "Expected result")]]
        for cid, pri, typ, title, steps, exp in cases:
            rows.append([
                Paragraph(f"<b>{escape(cid)}</b>", ST["cell"]),
                Paragraph(escape(pri), ST["cell"]),
                Paragraph(f"<font color='{type_color.get(typ, '#000000')}'>{escape(typ)}</font>", ST["cell"]),
                Paragraph(inline(title), ST["cell"]),
                Paragraph(inline(steps), ST["cell"]),
                Paragraph(inline(exp), ST["cell"]),
            ])
        tbl = Table(rows, colWidths=cw, repeatRows=1)
        tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), HEAD_BG), ("GRID", (0, 0), (-1, -1), 0.4, RULE),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#fafbfc")]),
        ]))
        flow += [KeepTogether([hdr, Spacer(1, 2)]), tbl, Spacer(1, 8)]
    return flow


def cover(title: str, subtitle: str, lines: list[str]) -> list:
    out = [Spacer(1, 60 * mm), Paragraph(title, ST["title"]), Spacer(1, 6 * mm),
           Paragraph(subtitle, ST["subtitle"]), Spacer(1, 18 * mm)]
    for ln in lines:
        out.append(Paragraph(ln, ParagraphStyle("c", parent=ST["body"], alignment=TA_CENTER, textColor=MUTED)))
    out.append(PageBreak())
    return out


def toc_block() -> list:
    toc = TableOfContents()
    toc.levelStyles = [ST["toc1"], ST["toc2"]]
    return [Paragraph("Contents", ST["h1"]), toc, PageBreak()]


CHAPTERS = [
    ("README.md", "0. Overview, Decisions and Product Rules"),
    ("01-product-requirements.md", "1. Product Requirements"),
    ("02-architecture.md", "2. Architecture"),
    ("03-tech-stack.md", "3. Technology Stack and Libraries"),
    ("04-database.md", "4. Database Design"),
    ("db/001_init.sql", "4a. Database DDL (001_init.sql)"),
    ("05-api-contract.md", "5. API Contract"),
    ("06-ai-pipeline-and-scoring.md", "6. AI Pipeline, Schemas and Scoring"),
    ("07-security-and-privacy.md", "7. Security and Privacy"),
    ("08-tasks-and-schedule.md", "8. Tasks and Schedule"),
    ("09-test-strategy.md", "9. Test Strategy"),
    ("hr-instructions/hr_standards.md", "10.1 HR Rules — HR Standards"),
    ("hr-instructions/job_analysis.md", "10.2 HR Rules — Job Analysis"),
    ("hr-instructions/matching_rules.md", "10.3 HR Rules — Matching"),
    ("hr-instructions/cv_rewriting.md", "10.4 HR Rules — CV Rewriting"),
    ("hr-instructions/ats_validation.md", "10.5 HR Rules — ATS Validation"),
    ("hr-instructions/cv_design_spec.md", "10.6 HR Rules — CV Design Specification"),
    ("hr-instructions/quality_assurance.md", "10.7 HR Rules — Quality Assurance"),
]


def build_full(out: Path) -> None:
    doc = SpecDoc(out, "AI CV Match & Optimize — Full Specification", "AI CV Match & Optimize · Full Specification v1.1")
    width = doc.width
    hr_version = (SPEC / "hr-instructions" / "VERSION").read_text(encoding="utf-8").strip()
    story = cover("AI CV Match &amp; Optimize", "Full Product, Architecture, AI and Test Specification",
                  ["Version 1.1 · MVP", f"HR rules: {hr_version}",
                   f"Generated {dt.date.today():%d %B %Y} from the Markdown sources in spec/"])
    story += toc_block()
    for rel, chapter in CHAPTERS:
        path = SPEC / rel
        text = path.read_text(encoding="utf-8")
        if rel.endswith(".sql"):
            h = Paragraph(chapter, ST["h1"])
            h._toc = (0, chapter)
            story += [h, code_block(text, width)]
        else:
            story += markdown_flowables(text, width, chapter)
        story.append(PageBreak())
    story += test_case_flowables(width)
    doc.multiBuild(story)


def build_tests(out: Path) -> None:
    doc = SpecDoc(out, "AI CV Match & Optimize — Test Cases", "AI CV Match & Optimize · Test Cases v1.1")
    story = cover("AI CV Match &amp; Optimize", "Test Case Catalogue — Happy Path, Negative, Edge, Security and AI Quality",
                  ["Version 1.1 · MVP", "Strategy and release gate: spec/09-test-strategy.md",
                   f"Generated {dt.date.today():%d %B %Y}"])
    story += toc_block()
    story += test_case_flowables(doc.width)
    doc.multiBuild(story)


if __name__ == "__main__":
    build_full(SPEC / "AI-CV-Match-Full-Specification.pdf")
    build_tests(SPEC / "AI-CV-Match-Test-Cases.pdf")
    print("ok")
