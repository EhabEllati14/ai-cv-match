"""PDF text in reading order for Arabic, Hebrew and Latin (UPL-14, REN-05/06).

Glyphs are given in visual order, left to right, the way pdfplumber returns them."""

import pytest

from app.services.pdf_words import page_lines, reading_order
from app.services.render.text import recall


@pytest.mark.parametrize(
    ("visual", "base", "logical"),
    [
        (list("ןהכ העונ"), "R", "נועה כהן"),  # Hebrew line
        (list("ةراس"), "R", "سارة"),  # Arabic word
        (["م", "ال", "س"], "R", "سالم"),  # a ligature glyph ("ال") keeps its own text order
        (list("ﺓﺭﺎﺳ"), "R", "سارة"),  # presentation forms become plain letters
        (list("Python 3.12"), "L", "Python 3.12"),  # Latin and numbers stay as they are
        (list("Python ﺓﺭﺎﺳ"), "L", "Python سارة"),  # RTL word inside an English line
        (list(".תונמזה תוכרעמ"), "R", "מערכות הזמנות."),  # sentence punctuation stays at the end
        (list("FastAPI-ו"), "R", "ו-FastAPI"),  # Hebrew prefix on a Latin word
        (list("(2021 – 2017) הפיח"), "R", "חיפה (2017 – 2021)"),  # year range in RTL text, mirrored
        (list(")2021 – 2017( הפיח"), "R", "חיפה (2017 – 2021)"),  # same, brackets stored unmirrored
        (list("ביבא לת · noa@example.com · 050-0000000"), "R", "noa@example.com · 050-0000000 · תל אביב"),
    ],
)
def test_reading_order(visual: list[str], base: str, logical: str) -> None:
    assert reading_order(visual, base) == logical


def _word(text: str, x0: float, top: float) -> dict[str, object]:
    chars = [{"text": g, "x0": x0 + i * 5, "top": top} for i, g in enumerate(text)]
    return {"text": text, "x0": x0, "top": top, "chars": chars}


def test_page_lines_groups_lines_and_detects_the_page_direction() -> None:
    # Hebrew page: the Latin word's font sits 1.5 pt lower but is on the same line.
    words = [
        _word("Python", 10, 101.5),
        _word("תוריש", 60, 100),
        _word("החתיפ", 110, 100),
        _word("ןהכ", 10, 120),
        _word("העונ", 40, 120),
    ]
    assert page_lines(words) == ["פיתחה שירות Python", "נועה כהן"]


def test_english_page_unchanged_and_recall_complete() -> None:
    words = [_word("Backend", 10, 100), _word("engineer", 60, 100), _word("2021", 10, 120)]
    lines = page_lines(words)
    assert lines == ["Backend engineer", "2021"]
    assert recall("Backend engineer 2021", "\n".join(lines)) == 1.0


def test_empty_page() -> None:
    assert page_lines([]) == []
