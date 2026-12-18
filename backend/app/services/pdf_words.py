"""PDF text in reading order, for Arabic and Hebrew as well as Latin text.

pdfplumber orders glyphs by their x position. A PDF that *looks* right draws Arabic and Hebrew
right to left, so read by x they come out backwards ("سارة" -> "ةراس", "(2021)" -> ")2021(").
This module turns each line's visual order back into reading order with a simplified Unicode bidi
reordering at glyph level (two levels: right-to-left runs inside a left-to-right line, or the
reverse), including bracket mirroring. The page's direction comes from its words: a Hebrew CV
reads right to left even on a line that starts with an e-mail address.
Used for uploaded CVs (UPL-14) and for the round-trip check of rendered PDFs (REN-05/06).
"""

import re
import unicodedata
from typing import Any

_RTL_CHAR = re.compile(r"[\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufeff]")
_STRONG_LTR = re.compile(r"[^\W_]", re.UNICODE)  # a letter or digit that is not RTL
_MIRROR = str.maketrans("()[]{}<>«»", ")(][}{><»«")
_LINE_TOLERANCE_PT = 3.0  # Arabic/Hebrew and Latin fonts on one line sit at slightly different tops

Word = dict[str, Any]  # pdfplumber's untyped word dict (external boundary)


def is_rtl(text: str) -> bool:
    return bool(_RTL_CHAR.search(text))


def _direction(text: str) -> str:
    """R (Arabic/Hebrew), EN (digits), L (other letters) or N (spaces and punctuation)."""
    if is_rtl(text):
        return "R"
    if text.isdigit():
        return "EN"
    return "L" if _STRONG_LTR.search(text) else "N"


_NUMBER_SEPARATORS = frozenset("+-,./:")


def _number_types(dirs: list[str], glyphs: list[str]) -> list[str]:
    """Bidi rules W4 and W7 on visual order: one separator between digits joins the number
    ("050-0000000", "3.12"); digits whose nearest letter is Latin are Latin ("Python 3", an
    e-mail next to a phone number), digits whose nearest letter is RTL stay numbers in RTL text."""
    out = list(dirs)
    for i in range(1, len(out) - 1):
        if out[i] == "N" and glyphs[i] in _NUMBER_SEPARATORS and out[i - 1] == out[i + 1] == "EN":
            out[i] = "EN"
    letters = [i for i, d in enumerate(out) if d in ("L", "R")]
    for i, d in enumerate(out):
        if d == "EN" and letters:
            nearest = min(letters, key=lambda j: abs(j - i))
            if out[nearest] == "L":
                out[i] = "L"
    return out


def _levels(dirs: list[str], base: str) -> list[int]:
    """Bidi embedding levels: 0/1 for the paragraph direction, LTR inside RTL (and digits) one higher."""
    # Digits act as RTL for the punctuation around them (bidi rule N1).
    strong = ["R" if d == "EN" else d for d in dirs]
    pos = [i for i, d in enumerate(strong) if d != "N"]
    resolved: list[str] = []
    for i, d in enumerate(strong):
        if d != "N":
            resolved.append(d)
            continue
        # Punctuation joins its neighbours when they agree, else follows the paragraph.
        before = next((strong[j] for j in reversed(pos) if j < i), base)
        after = next((strong[j] for j in pos if j > i), base)
        resolved.append(before if before == after else base)
    out: list[int] = []
    for d, kind in zip(resolved, dirs, strict=True):
        if kind == "EN":
            out.append(2)
        elif base == "R":
            out.append(1 if d == "R" else 2)
        else:
            out.append(1 if d == "R" else 0)
    return out


def _balanced(text: str) -> bool:
    depth = 0
    for ch in text:
        depth += {"(": 1, ")": -1}.get(ch, 0)
        if depth < 0:
            return False
    return depth == 0


def reading_order(glyphs: list[str], base: str) -> str:
    """Glyph texts of one line in visual (left-to-right) order -> the line in reading order.

    `base` is the paragraph direction, "R" or "L". Reverses every run at or above each level,
    highest level first (bidi rule L2), which maps visual order back to reading order. A glyph
    may hold several characters (a ligature such as "لا"); its own text is kept as it is.
    PDF producers differ on whether brackets in RTL text are stored mirrored; the reading
    whose brackets balance is kept."""
    levels = _levels(_number_types([_direction(g) for g in glyphs], glyphs), base)
    order = list(range(len(glyphs)))
    for k in range(max(levels, default=0), 0, -1):
        i = 0
        while i < len(order):
            if levels[order[i]] < k:
                i += 1
                continue
            j = i
            while j < len(order) and levels[order[j]] >= k:
                j += 1
            order[i:j] = reversed(order[i:j])
            i = j
    readings = []
    for mirror in (True, False):
        items = [
            unicodedata.normalize("NFKC", g.translate(_MIRROR) if mirror else g) if lvl % 2 else g
            for g, lvl in zip(glyphs, levels, strict=True)
        ]
        readings.append("".join(items[i] for i in order).strip())
    return next((r for r in readings if _balanced(r)), readings[0])


def _x0(item: Word) -> float:
    return float(item["x0"])


def page_lines(words: list[Word]) -> list[str]:
    """pdfplumber words, extracted with `return_chars=True` -> text lines in reading order.

    Arabic presentation forms (ﺳﺎﺭﺓ, as some PDFs store them) become plain letters (سارة)."""
    lines: list[list[Word]] = []
    for w in sorted(words, key=lambda w: float(w["top"])):
        if lines and float(w["top"]) - float(lines[-1][0]["top"]) <= _LINE_TOLERANCE_PT:
            lines[-1].append(w)
        else:
            lines.append([w])
    dirs = [_direction(str(w["text"])) for w in words]
    base = "R" if dirs.count("R") > dirs.count("L") else "L"
    out: list[str] = []
    for line in lines:
        glyphs: list[str] = []
        for w in sorted(line, key=_x0):
            if glyphs:
                glyphs.append(" ")
            glyphs += [str(c["text"]) for c in sorted(w["chars"], key=_x0)]
        out.append(reading_order(glyphs, base))
    return out
