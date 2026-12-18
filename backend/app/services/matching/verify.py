"""Evidence quote verification: the main guard against invented matches (06 §4, MAT-04/05)."""

from rapidfuzz import fuzz

from app.schemas.ai import Evidence
from app.services.matching.normalize import normalize

PARTIAL_RATIO_MIN = 90
CONTEXT_LINES = 2
MIN_QUOTE_CHARS = 3


def quote_is_in_cv(evidence: Evidence, lines: list[str]) -> bool:
    quote = normalize(evidence.quote)
    if len(quote) < MIN_QUOTE_CHARS:
        return False
    start = max(1, min(evidence.source.line_start, evidence.source.line_end) - CONTEXT_LINES)
    end = min(len(lines), max(evidence.source.line_start, evidence.source.line_end) + CONTEXT_LINES)
    window = normalize(" ".join(lines[start - 1 : end])) if start <= end else ""
    if window and (quote in window or fuzz.partial_ratio(quote, window) >= PARTIAL_RATIO_MIN):
        return True
    # Line numbers from the model can be off; the quote itself must still be verbatim somewhere.
    return quote in normalize(" ".join(lines))
