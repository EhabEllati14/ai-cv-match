"""T16: ATS Readiness evaluator (ATST-01…ATST-08) on real DOCX output from the renderer."""

import io
from datetime import date

import pytest
from docx import Document

from app.schemas.ai import AtsReport, MatchResult, OptimizedCV
from app.services import analysis
from app.services.ats.evaluator import DISCLAIMER, WEIGHTS, RuleBasedAts
from app.services.generation.fit import FIT_LADDER, TWO_PAGE_REASON
from app.services.generation.source import enforce_source_facts
from app.services.render.docx_builder import build_docx
from tests.fixtures.builders import EN_CV
from tests.fixtures.fake_llm import candidate, evidence, job, optimized_cv

TODAY = date(2026, 12, 16)


def _cv() -> OptimizedCV:
    cv = optimized_cv()
    enforce_source_facts(cv, candidate(), "en", TODAY)
    return cv


def _match() -> MatchResult:
    return analysis.verify_and_score(
        job=job(), candidate=candidate(), evidence=evidence(), lines=EN_CV, retrieved={}, today=TODAY
    )


def _eval(cv: OptimizedCV | None = None, docx: bytes | None = None, **kw: object) -> AtsReport:
    cv = cv or _cv()
    args: dict[str, object] = {
        "pdf": b"%PDF",
        "match": _match(),
        "page_count": 1,
        "two_page_reason": None,
        "recall": 1.0,
    }
    args.update(kw)
    return RuleBasedAts().evaluate(cv=cv, docx=docx or build_docx(cv, FIT_LADDER[0]), **args)  # type: ignore[arg-type]


def _by_id(report: AtsReport) -> dict[str, bool]:
    return {c.id: c.passed for c in report.checks}


def _edit(docx: bytes, change: object) -> bytes:
    doc = Document(io.BytesIO(docx))
    change(doc)  # type: ignore[operator]
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def test_atst_01_clean_document_scores_high() -> None:
    report = _eval()
    assert report.score >= 90
    assert [c.id for c in report.checks] == list(WEIGHTS) and sum(c.weight for c in report.checks) == 100
    failed = [c.id for c in report.checks if not c.passed]
    assert set(failed) <= {"ATS-10"}, failed  # one sample bullet is 58 characters (< 60)


def test_atst_02_table_detected() -> None:
    clean = _eval()
    with_table = _edit(build_docx(_cv(), FIT_LADDER[0]), lambda d: d.add_table(rows=2, cols=2))
    report = _eval(docx=with_table)
    assert not _by_id(report)["ATS-01"] and clean.score - report.score == 10


def test_atst_03_contact_in_header() -> None:
    cv = _cv()
    cv.contact_line = []  # email only in the page header

    def header(d: Document) -> None:
        d.sections[0].header.paragraphs[0].text = "alex.morgan@example.com"

    report = _eval(cv, docx=_edit(build_docx(cv, FIT_LADDER[0]), header))
    checks = _by_id(report)
    assert not checks["ATS-02"] and not checks["ATS-04"]


def test_atst_04_mixed_date_formats() -> None:
    cv = _cv()
    cv.experience[0].date_range = "Jan 2020 – Present"
    cv.experience[1].date_range = "03/2021 – 12/2021"
    assert not _by_id(_eval(cv))["ATS-06"]
    cv.experience[1].date_range = "Mar 2021 – Dec 2021"
    assert _by_id(_eval(cv))["ATS-06"]


def test_atst_05_keyword_coverage_partial_credit() -> None:
    match = _match()
    mandatory = [r for r in match.requirements if r.importance == "mandatory" and r.status != "missing"]
    assert {k for r in mandatory for k in r.keywords} == {"Python", "FastAPI", "PostgreSQL", "Docker"}
    cv = _cv()
    cv.skills = []
    for exp in cv.experience:  # remove every bullet that names Docker: 3 of 4 keywords stay
        exp.bullets = [b for b in exp.bullets if "Docker" not in b.text]
    report = _eval(cv)
    ats08 = next(c for c in report.checks if c.id == "ATS-08")
    assert not ats08.passed and ats08.points == round(14 * 3 / 4, 2)


def test_atst_05_alternative_keyword_not_in_evidence_not_counted() -> None:
    """Regression (golden eval, T23): "Kafka or RabbitMQ" proven by a RabbitMQ quote expects only
    RabbitMQ; an honest CV cannot add Kafka, so it must still get full ATS-08 credit."""
    match = _match()
    r2 = next(r for r in match.requirements if r.id == "r2")
    r2.keywords = ["FastAPI", "Django"]  # alternative named by the job, absent from the CV and quote
    ats08 = next(c for c in _eval(match=match).checks if c.id == "ATS-08")
    assert ats08.passed and ats08.points == 14


def test_atst_05_keyword_named_only_through_an_alias_counts() -> None:
    match = _match()
    r3 = next(r for r in match.requirements if r.id == "r3")
    r3.keywords = ["Postgres"]  # alias of PostgreSQL, which the quote and the CV use
    ats08 = next(c for c in _eval(match=match).checks if c.id == "ATS-08")
    assert ats08.passed


def test_atst_05_unevidenced_requirements_not_counted() -> None:
    match = _match()
    match.requirements = [r for r in match.requirements if r.status == "missing"]  # nothing evidenced
    ats08 = next(c for c in _eval(match=match).checks if c.id == "ATS-08")
    assert ats08.passed and ats08.points == 14


@pytest.mark.parametrize(
    "text",
    [
        "I developed services in Python for the platform team and their clients.",
        "Responsible for my team's Python services and the deployment pipelines.",
    ],
)
def test_atst_06_first_person_or_weak_bullets(text: str) -> None:
    cv = _cv()
    cv.experience[0].bullets[0] = cv.experience[0].bullets[0].model_copy(update={"text": text})
    assert not _by_id(_eval(cv))["ATS-09"]


def test_atst_07_deterministic() -> None:
    cv = _cv()
    docx = build_docx(cv, FIT_LADDER[0])
    reports = [_eval(cv, docx=docx).model_dump() for _ in range(10)]
    assert all(r == reports[0] for r in reports)


def test_atst_08_disclaimer_text_matches_fr_6_2() -> None:
    assert DISCLAIMER == (
        "Measures formatting and content checks in our own evaluator. "
        "It is not a score from any employer's ATS."
    )


def test_ats_07_reverse_chronological() -> None:
    cv = _cv()
    cv.experience.reverse()
    assert not _by_id(_eval(cv))["ATS-07"]


def test_ats_10_lengths_and_count() -> None:
    cv = _cv()
    for exp in cv.experience:
        exp.bullets = [b for b in exp.bullets if len(b.text) >= 60]
    assert _by_id(_eval(cv))["ATS-10"]
    cv.experience[0].bullets = [cv.experience[0].bullets[0]] * 7
    assert not _by_id(_eval(cv))["ATS-10"]


@pytest.mark.parametrize(("recall", "ok"), [(0.98, True), (0.979, False)])
def test_ats_11_roundtrip(recall: float, ok: bool) -> None:
    assert _by_id(_eval(recall=recall))["ATS-11"] is ok


@pytest.mark.parametrize(
    ("pages", "reason", "ok"),
    [(1, None, True), (2, TWO_PAGE_REASON, True), (2, None, False), (3, TWO_PAGE_REASON, False)],
)
def test_ats_12_page_count(pages: int, reason: str | None, ok: bool) -> None:
    assert _by_id(_eval(page_count=pages, two_page_reason=reason))["ATS-12"] is ok


def test_ats_13_and_05_metadata_and_fonts() -> None:
    def tamper(d: Document) -> None:
        d.core_properties.title = "Resume template"
        d.paragraphs[3].runs[0].font.name = "Comic Sans MS"

    checks = _by_id(_eval(docx=_edit(build_docx(_cv(), FIT_LADDER[0]), tamper)))
    assert not checks["ATS-13"] and not checks["ATS-05"]


def test_ats_14_glyph_bullets() -> None:
    def glyphs(d: Document) -> None:
        d.add_paragraph("➢ Built things")

    assert not _by_id(_eval(docx=_edit(build_docx(_cv(), FIT_LADDER[0]), glyphs)))["ATS-14"]


def test_ats_03_rtl_headings() -> None:
    from tests.unit.test_render import _rtl  # noqa: PLC0415

    cv = _rtl("ar")
    assert _by_id(_eval(cv))["ATS-03"]
