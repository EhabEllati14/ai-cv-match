"""Date parsing and experience-month calculation (06 §5: the LLM never does date maths)."""

import re
from dataclasses import dataclass
from datetime import date

_MONTHS = {
    m: i + 1
    for i, names in enumerate(
        [
            ("jan", "january", "يناير", "كانون الثاني", "ינואר"),
            ("feb", "february", "فبراير", "شباط", "פברואר"),
            ("mar", "march", "مارس", "آذار", "מרץ"),
            ("apr", "april", "أبريل", "ابريل", "نيسان", "אפריל"),
            ("may", "مايو", "أيار", "מאי"),
            ("jun", "june", "يونيو", "حزيران", "יוני"),
            ("jul", "july", "يوليو", "تموز", "יולי"),
            ("aug", "august", "أغسطس", "آب", "אוגוסט"),
            ("sep", "sept", "september", "سبتمبر", "أيلول", "ספטמבר"),
            ("oct", "october", "أكتوبر", "تشرين الأول", "אוקטובר"),
            ("nov", "november", "نوفمبر", "تشرين الثاني", "נובמבר"),
            ("dec", "december", "ديسمبر", "كانون الأول", "דצמבר"),
        ]
    )
    for m in names
}
PRESENT_WORDS = (
    "present",
    "current",
    "now",
    "today",
    "ongoing",
    "حتى الآن",
    "الآن",
    "حاليا",
    "היום",
    "עד היום",
    "כיום",
)
_PRESENT = re.compile(r"(?<!\w)(?:" + "|".join(re.escape(w) for w in PRESENT_WORDS) + r")(?!\w)")
_YEAR = re.compile(r"(19[5-9]\d|20\d\d)")
_NUMERIC = re.compile(r"\b(\d{1,2})[/.\-](19[5-9]\d|20\d\d)\b")
_ISO = re.compile(r"\b(19[5-9]\d|20\d\d)[/.\-](\d{1,2})\b")  # 2020-06, 2020/6


@dataclass(frozen=True)
class YearMonth:
    year: int
    month: int

    def index(self) -> int:
        return self.year * 12 + (self.month - 1)


def has_month(text: str) -> bool:
    t = text.casefold()
    return bool(_NUMERIC.search(t) or _ISO.search(t)) or any(
        re.search(rf"(?<!\w){re.escape(n)}(?!\w)", t) for n in _MONTHS
    )


def _numeric_point(t: str) -> YearMonth | None:
    """06/2021 (month first) or 2021-06 (ISO, as structured profiles store it)."""
    for pattern, year_group, month_group in ((_NUMERIC, 2, 1), (_ISO, 1, 2)):
        m = pattern.search(t)
        if m and 1 <= int(m.group(month_group)) <= 12:  # noqa: PLR2004
            return YearMonth(int(m.group(year_group)), int(m.group(month_group)))
    return None


def parse_point(text: str | None, today: date, *, is_end: bool) -> YearMonth | None:
    if not text:
        return None
    t = text.strip().casefold()
    if _PRESENT.search(t):
        return YearMonth(today.year, today.month)
    numeric = _numeric_point(t)
    if numeric is not None:
        return numeric
    y = _YEAR.search(t)
    if not y:
        return None
    for name, num in sorted(_MONTHS.items(), key=lambda kv: -len(kv[0])):
        if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", t):
            return YearMonth(int(y.group(1)), num)
    # Year only: count the whole year conservatively (start in Jan is generous, so use Jul/Jun).
    return YearMonth(int(y.group(1)), 12 if is_end else 1)


def total_months(ranges: list[tuple[str | None, str | None, bool]], today: date) -> int:
    """Total experience in months with overlapping periods merged (MAT-07)."""
    spans: list[tuple[int, int]] = []
    for start_s, end_s, is_current in ranges:
        start = parse_point(start_s, today, is_end=False)
        end = YearMonth(today.year, today.month) if is_current else parse_point(end_s, today, is_end=True)
        if start is None or end is None or end.index() < start.index():
            continue
        spans.append((start.index(), end.index() + 1))  # inclusive months
    spans.sort()
    merged: list[list[int]] = []
    for s, e in spans:
        if merged and s <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    return sum(e - s for s, e in merged)


_REQ_YEARS = re.compile(
    r"(\d{1,2})\s*\+?\s*(?:-\s*\d{1,2}\s*)?(?:years?|yrs?|سنوات|سنة|أعوام|שנים|שנות)", re.I
)


def required_years(requirement_text: str) -> int | None:
    m = _REQ_YEARS.search(requirement_text)
    return int(m.group(1)) if m else None
