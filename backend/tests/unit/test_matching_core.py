"""T11 deterministic core: quote verification, dates, scoring (MAT-05/07/08/09/10/12, QAT-14)."""

from datetime import date

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.schemas.ai import Evidence, Requirement, SourceRef
from app.services.matching.dates import parse_point, required_years, total_months
from app.services.matching.normalize import normalize, numbers_in
from app.services.matching.scoring import CATEGORY_WEIGHT, experience_status, score
from app.services.matching.verify import quote_is_in_cv

LINES = [
    "ALEX MORGAN",
    "• Built REST APIs with FastAPI and",
    "PostgreSQL serving 1,200 daily users.",
    "سارة طـــورت واجهات برمجية",
    "Used “curly quotes” – and dashes",
]


def ev(quote: str, a: int, b: int) -> Evidence:
    return Evidence(quote=quote, source=SourceRef(line_start=a, line_end=b))


@pytest.mark.parametrize(
    ("quote", "a", "b", "ok"),
    [
        ("Built REST APIs with FastAPI", 2, 2, True),
        ("Built REST APIs with FastAPI and PostgreSQL", 2, 3, True),  # across a line break (MAT-05)
        ("Built REST APIs with FastAPI and PostgreSQL", 9, 9, True),  # wrong line numbers, verbatim text
        ("سارة طورت واجهات", 4, 4, True),  # tatweel ignored
        ('Used "curly quotes" - and dashes', 5, 5, True),
        ("Expert in Terraform and Kubernetes", 2, 3, False),  # fabricated (MAT-04)
        ("Built GraphQL APIs with FastAPI", 2, 2, False),
        ("ab", 1, 1, False),
    ],
)
def test_quote_verification(quote: str, a: int, b: int, ok: bool) -> None:
    assert quote_is_in_cv(ev(quote, a, b), LINES) is ok


def test_numbers_normalised() -> None:  # QAT-14
    assert numbers_in("serving 1,200 users and 30% faster") == {"1200", "30"}
    assert numbers_in("٣٠٪ أسرع") == {"30"}
    assert numbers_in("v3.5 and 2.0") >= {"2"} or "2.0" in numbers_in("2.0")
    assert numbers_in("no digits") == set()


def test_normalize_is_casefold_and_space_collapsing() -> None:
    assert normalize("  FastAPI\u00a0\n  Service ") == "fastapi service"


TODAY = date(2026, 12, 15)


@pytest.mark.parametrize(
    ("text", "is_end", "expected"),
    [
        ("Jan 2022", False, (2022, 1)),
        ("September 2019", True, (2019, 9)),
        ("06/2021", False, (2021, 6)),
        ("2020", False, (2020, 1)),
        ("2020", True, (2020, 12)),
        ("Present", True, (2026, 12)),
        ("حتى الآن", True, (2026, 12)),
        ("היום", True, (2026, 12)),
        ("أيار 2021", False, (2021, 5)),
        ("unknown", False, None),
        (None, False, None),
        ("13/2020", False, (2020, 1)),
        ("2020-06", False, (2020, 6)),  # ISO year-month (structured profiles)
        ("2021/12", True, (2021, 12)),
        ("2020-13", False, (2020, 1)),  # invalid month: year only
    ],
)
def test_parse_point(text: str | None, is_end: bool, expected: tuple[int, int] | None) -> None:
    got = parse_point(text, TODAY, is_end=is_end)
    assert ((got.year, got.month) if got else None) == expected


def test_mat_07_overlap_merged() -> None:
    ranges = [("Jan 2020", "Dec 2021", False), ("Jun 2021", None, True)]
    # Jan 2020 .. Dec 2026 inclusive = 84 months, overlap not double-counted
    assert total_months(ranges, TODAY) == 84


def test_invalid_or_reversed_ranges_ignored() -> None:
    assert total_months([("2022", "2020", False), (None, "2021", False), ("x", "y", False)], TODAY) == 0


@pytest.mark.parametrize(
    ("text", "years"),
    [
        ("3+ years of Python", 3),
        ("Minimum 5 years experience", 5),
        ("2-4 yrs", 2),
        ("خبرة 3 سنوات", 3),
        ("לפחות 4 שנות ניסיון", 4),
        ("Python experience", None),
    ],
)
def test_required_years(text: str, years: int | None) -> None:
    assert required_years(text) == years


@pytest.mark.parametrize(("months", "status"), [(36, "demonstrated"), (27, "supported"), (26, "missing")])
def test_experience_thresholds(months: int, status: str) -> None:
    assert experience_status(months, 3) == status


def R(i: str, cat: str = "technical_skills", imp: str = "mandatory") -> Requirement:  # noqa: N802
    return Requirement(id=i, text=i, category=cat, importance=imp)  # type: ignore[arg-type]


def test_mat_08_score_formula_by_hand() -> None:
    reqs = [R("a"), R("b", imp="preferred"), R("c", "experience"), R("d", "education", "preferred")]
    statuses = {"a": "demonstrated", "b": "supported", "c": "supported", "d": "missing"}
    res = score(reqs, statuses)  # type: ignore[arg-type]
    by = {c.category: c.score for c in res.categories}
    # technical: (1*2 + 0.6*1)/3 = 86.67 -> 87 ; experience: 60 ; education: 0
    assert by == {"technical_skills": 87, "experience": 60, "education": 0}
    # overall: (30*86.667 + 25*60 + 10*0) / 65 = 63.08 -> 63
    assert res.overall == 63 and res.verdict == "partial" and not res.capped_by_mandatory_gap


def test_mat_09_verdict_capped_by_mandatory_gap() -> None:
    reqs = [R(f"t{i}") for i in range(9)] + [R("m", "experience")]
    statuses = {f"t{i}": "demonstrated" for i in range(9)} | {"m": "missing"}
    res = score(reqs, statuses)  # type: ignore[arg-type]
    assert res.overall >= 55  # sanity
    reqs2 = [R(f"t{i}") for i in range(30)] + [R("m", "soft_skills")]
    res2 = score(reqs2, {f"t{i}": "demonstrated" for i in range(30)} | {"m": "missing"})  # type: ignore[arg-type]
    assert res2.overall >= 80
    assert res2.verdict == "good" and res2.capped_by_mandatory_gap


def test_mat_10_category_without_requirements_excluded() -> None:
    res = score([R("a")], {"a": "demonstrated"})
    assert res.overall == 100 and [c.category for c in res.categories] == ["technical_skills"]


def test_no_requirements() -> None:
    assert score([], {}).overall == 0


_cats = st.sampled_from(list(CATEGORY_WEIGHT))
_req = st.tuples(
    _cats,
    st.sampled_from(["mandatory", "preferred"]),
    st.sampled_from(["demonstrated", "supported", "missing"]),
)


@settings(max_examples=300, deadline=None)
@given(st.lists(_req, min_size=1, max_size=30), _cats, st.sampled_from(["mandatory", "preferred"]))
def test_mat_12_bounds_and_monotonicity(reqs: list[tuple[str, str, str]], cat: str, imp: str) -> None:
    requirements = [R(f"r{i}", c, m) for i, (c, m, _) in enumerate(reqs)]
    statuses = {f"r{i}": s for i, (_, _, s) in enumerate(reqs)}
    base = score(requirements, statuses)  # type: ignore[arg-type]
    assert 0 <= base.overall <= 100 and all(0 <= c.score <= 100 for c in base.categories)
    more = score([*requirements, R("new", cat, imp)], {**statuses, "new": "demonstrated"})  # type: ignore[arg-type]
    assert more.overall >= base.overall - 1  # rounding tolerance of 1 point only


def test_iso_dates_keep_their_month() -> None:
    from app.services.matching.dates import has_month, total_months  # noqa: PLC0415

    assert has_month("2020-06") and not has_month("2020")
    # Jun 2020 - Dec 2021 = 19 months, not 24 (the old year-only reading started in January).
    assert total_months([("2020-06", "2021-12", False)], date(2026, 12, 16)) == 19
