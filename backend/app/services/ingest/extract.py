"""Text extraction with structure and correct reading order (FR-1.3, UPL-01/02/12/13/14).

Output is a list of clean lines in logical reading order. Lines are later numbered (`numbered`)
so every LLM quote can be traced back to exact source lines.
"""

import io
import re
import unicodedata
from collections.abc import Iterator
from statistics import median
from typing import Any

import pdfplumber
from docx import Document
from docx.document import Document as DocxDocument
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph

from app.core.errors import FileCorrupt
from app.services.pdf_words import page_lines

RTL_RE = re.compile(r"[\u0590-\u05FF\u0600-\u06FF\u0750-\u077F\uFB1D-\uFDFF\uFE70-\uFEFF]")
_CONTROL_RE = re.compile(
    r"[\x00-\x08\x0B\x0C\x0E-\x1F\x7F\u200B\u200E\u200F\u202A-\u202E\u2066-\u2069\uFEFF]"
)
_SPACE_RE = re.compile(r"[ \t\u00A0\u2000-\u200A\u3000]+")
BULLET_CHARS = (
    "\u2022\u25cf\u25aa\u25a0\u25e6\u2023\u2219\u00b7-\u2013*"  # bullets, hyphen, en dash, asterisk
)
MAX_LINE_CHARS = 1000
MIN_GUTTER_PT = 18
COLUMN_LINE_SHARE = 0.6


def clean_line(text: str) -> str:
    text = unicodedata.normalize("NFC", text)
    text = _CONTROL_RE.sub("", text)
    text = _SPACE_RE.sub(" ", text).strip()
    if text[:1] in BULLET_CHARS and len(text) > 1 and text[1:2] == " ":
        text = "• " + text[2:].strip()
    elif text[:1] in BULLET_CHARS[:8] and len(text) > 1:
        text = "• " + text[1:].strip()
    return text[:MAX_LINE_CHARS]


# ------------------------------------------------------------------ PDF


def _find_gutter(words: list[dict[str, Any]], width: float) -> float | None:
    """x position of a vertical gap shared by most lines in the middle of the page, if any."""
    if len(words) < 20:  # noqa: PLR2004 - too little text to decide
        return None
    lo, hi = width * 0.3, width * 0.7
    step = 2.0
    best: tuple[float, float] | None = None
    x = lo
    while x <= hi:
        crossing = sum(1 for w in words if w["x0"] < x < w["x1"])
        left = sum(1 for w in words if w["x1"] <= x)
        right = sum(1 for w in words if w["x0"] >= x)
        if crossing == 0 and min(left, right) >= len(words) * 0.15:
            start = x
            while x <= hi and sum(1 for w in words if w["x0"] < x < w["x1"]) == 0:
                x += step
            gap = x - start
            if gap >= MIN_GUTTER_PT and (best is None or gap > best[1]):
                best = (start + gap / 2, gap)
        x += step
    if best is None:
        return None
    # Confirm a real two-column layout: both sides carry text on most rows. A "title .... dates"
    # layout has a crossing-free gap too, but only a few rows have text on the right.
    rows: dict[int, list[dict[str, Any]]] = {}
    for w in words:
        rows.setdefault(round(w["top"] / 3), []).append(w)
    with_left = sum(1 for r in rows.values() if any(w["x1"] <= best[0] for w in r))
    with_right = sum(1 for r in rows.values() if any(w["x0"] >= best[0] for w in r))
    share = min(with_left, with_right) / len(rows)
    return best[0] if share >= COLUMN_LINE_SHARE else None


def _page_lines(page: Any) -> Iterator[str]:
    words = page.extract_words(keep_blank_chars=False, use_text_flow=False)
    gutter = _find_gutter(words, float(page.width))
    regions = (
        [page]
        if gutter is None
        else [page.crop((0, 0, gutter, page.height)), page.crop((gutter, 0, page.width, page.height))]
    )
    for region in regions:
        # Words in reading order, Arabic and Hebrew included (pdfplumber alone spells them backwards).
        yield from page_lines(region.extract_words(return_chars=True))


def extract_pdf(data: bytes) -> list[str]:
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            raw = [line for page in pdf.pages for line in _page_lines(page)]
    except Exception as exc:  # pdfminer raises many unrelated types on malformed input
        raise FileCorrupt from exc
    return finalize_lines(raw)


# ------------------------------------------------------------------ DOCX


def _iter_block_items(doc: DocxDocument) -> Iterator[Paragraph | Table]:
    body = doc.element.body
    for child in body.iterchildren():
        if child.tag == qn("w:p"):
            yield Paragraph(child, doc)
        elif child.tag == qn("w:tbl"):
            yield Table(child, doc)


def _paragraph_text(p: Paragraph) -> str:
    text = p.text
    is_list = p._p.pPr is not None and p._p.pPr.numPr is not None
    style = (p.style.name or "").lower() if p.style is not None else ""
    if text.strip() and (is_list or "list" in style):
        return "• " + text.strip()
    return text


def _table_lines(table: Table) -> Iterator[str]:
    for row in table.rows:
        seen: set[int] = set()
        cells = []
        for cell in row.cells:
            if id(cell._tc) in seen:
                continue
            seen.add(id(cell._tc))
            for p in cell.paragraphs:
                cells.append(_paragraph_text(p))
            for inner in cell.tables:
                cells.extend(_table_lines(inner))
        yield from cells


def extract_docx(data: bytes) -> list[str]:
    try:
        doc = Document(io.BytesIO(data))
    except Exception as exc:
        raise FileCorrupt from exc
    raw: list[str] = []
    # CVs often keep name and contact details in the page header: read it first, once.
    header_seen: set[str] = set()
    for section in doc.sections:
        for p in section.header.paragraphs:
            if p.text.strip() and p.text not in header_seen:
                header_seen.add(p.text)
                raw.append(p.text)
    for block in _iter_block_items(doc):
        if isinstance(block, Paragraph):
            raw.extend(_paragraph_text(block).split("\n"))
        else:
            raw.extend(_table_lines(block))
    return finalize_lines(raw)


# ------------------------------------------------------------------ common


def finalize_lines(raw: list[str]) -> list[str]:
    lines: list[str] = []
    for item in raw:
        line = clean_line(item)
        if line and not (lines and lines[-1] == line and len(line) < 3):  # noqa: PLR2004
            lines.append(line)
    return lines


def numbered(lines: list[str]) -> str:
    """`001| text` format used in prompts and for SourceRef line numbers (1-based)."""
    width = max(3, len(str(len(lines))))
    return "\n".join(f"{i:0{width}d}| {line}" for i, line in enumerate(lines, start=1))


def text_length(lines: list[str]) -> int:
    return sum(len(line) for line in lines)


def median_line_length(lines: list[str]) -> float:
    return float(median(len(line) for line in lines)) if lines else 0.0
