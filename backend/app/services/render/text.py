"""Checks on the rendered PDF: page count and round-trip text recall (REN-07, ATS-11, ATS-12)."""

import io
import re
from collections import Counter

import pdfplumber
from pypdf import PdfReader

from app.schemas.ai import OptimizedCV
from app.services.matching.normalize import normalize
from app.services.pdf_words import page_lines
from app.services.render.docx_builder import clean_text

_TOKEN = re.compile(r"[\w#+]+", re.UNICODE)


def page_count(pdf: bytes) -> int:
    return len(PdfReader(io.BytesIO(pdf)).pages)


def pdf_text(pdf: bytes) -> str:
    with pdfplumber.open(io.BytesIO(pdf)) as doc:
        return "\n".join(
            line for page in doc.pages for line in page_lines(page.extract_words(return_chars=True))
        )


def intended_text(cv: OptimizedCV) -> str:
    parts: list[str] = [cv.name, cv.headline, *cv.contact_line, cv.summary]
    for g in cv.skills:
        parts += [g.label, *g.skills]
    for e in cv.experience:
        parts += [e.title, e.employer, e.location or "", e.date_range, *(b.text for b in e.bullets)]
    for p in cv.projects:
        parts += [p.name, p.description, *(b.text for b in p.bullets)]
    for ed in cv.education:
        parts += [ed.degree, ed.institution, ed.date_range, ed.details or ""]
    parts += [*cv.certifications, *cv.languages]
    return "\n".join(clean_text(p) for p in parts if p)


def tokens(text: str) -> Counter[str]:
    return Counter(_TOKEN.findall(normalize(text)))


def recall(intended: str, extracted: str) -> float:
    """Share of intended tokens found in the extracted text (multiset; order-independent, so RTL
    visual order in extraction does not matter, but missing glyphs do)."""
    want = tokens(intended)
    total = sum(want.values())
    if total == 0:
        return 1.0
    got = tokens(extracted)
    return sum(min(n, got[t]) for t, n in want.items()) / total
