"""Text normalisation shared by quote verification and QA checks (06 §4)."""

import re
import unicodedata

_ARABIC_DIACRITICS = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")  # incl. tatweel
_HEBREW_POINTS = re.compile(r"[\u0591-\u05C7]")
_QUOTES = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2013": "-",
        "\u2014": "-",
        "\u2212": "-",
        "\u00a0": " ",
        "\u2022": " ",
    }
)
_DIGITS = str.maketrans(
    "\u0660\u0661\u0662\u0663\u0664\u0665\u0666\u0667\u0668\u0669"
    "\u06f0\u06f1\u06f2\u06f3\u06f4\u06f5\u06f6\u06f7\u06f8\u06f9",
    "01234567890123456789",
)
_SPACE = re.compile(r"\s+")


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).translate(_QUOTES).translate(_DIGITS)
    text = _ARABIC_DIACRITICS.sub("", text)
    text = _HEBREW_POINTS.sub("", text)
    return _SPACE.sub(" ", text).strip().casefold()


_NUMBER = re.compile(r"(?<![\w.])\d[\d,.\s]*\d(?![\w])|(?<![\w.])\d(?![\w])")


def numbers_in(text: str) -> set[str]:
    """Numbers as canonical strings: '1,200' == '1200', Arabic-Indic digits == ASCII (QAT-14)."""
    out: set[str] = set()
    for raw in _NUMBER.findall(normalize(text)):
        compact = raw.replace(",", "").replace(" ", "")
        if compact.count(".") > 1:
            compact = compact.replace(".", "")
        try:
            value = float(compact)
        except ValueError:
            continue
        out.add(str(int(value)) if value.is_integer() else str(value))
    return out
