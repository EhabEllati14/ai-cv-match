"""T14: fact-preservation QA, repair routing and restore (QAT-01…QAT-14, QA-12 for AI-08).

Detection is tested on `qa.check`; the fix on `enforce_source_facts` / `restore_from_source`
(the order the generation graph uses). QAT-14 number parsing is also unit-tested in
`test_matching_core.py::test_numbers_normalised`.
"""

from datetime import date

import pytest

from app.schemas.ai import CandidateProfile, OptimizedBullet, OptimizedCV, SkillGroup, SourceRef
from app.services import analysis
from app.services.ats.evaluator import _date_formats
from app.services.generation import qa
from app.services.generation.restore import restore_from_source
from app.services.generation.source import date_range, degree_text, enforce_source_facts
from app.services.matching.dates import parse_point
from tests.fixtures.builders import EN_CV
from tests.fixtures.fake_llm import candidate, evidence, job, optimized_cv

TODAY = date(2026, 12, 16)


def _src(profile: CandidateProfile | None = None, lines: list[str] = EN_CV) -> qa.Source:
    p = profile or candidate()
    match = analysis.verify_and_score(
        job=job(), candidate=p, evidence=evidence(), lines=lines, retrieved={}, today=TODAY
    )
    return qa.Source.build(p, lines, match, TODAY)


def _clean() -> OptimizedCV:
    cv = optimized_cv()
    enforce_source_facts(cv, candidate(), "en", TODAY)
    return cv


def _ids(cv: OptimizedCV, lang: str = "en") -> list[str]:
    return [v.id for v in qa.check(cv, _src(), lang).violations]  # type: ignore[arg-type]


def _restore(cv: OptimizedCV) -> OptimizedCV:
    return restore_from_source(cv, _src(), candidate(), "en", TODAY)


def _bullet(cv: OptimizedCV, role: int = 0, i: int = 0) -> OptimizedBullet:
    return cv.experience[role].bullets[i]


def test_qat_13_clean_generation_passes() -> None:
    report = qa.check(_clean(), _src(), "en")
    assert report.violations == [] and report.passed and not report.needs_repair


def test_qat_01_dropped_employer_detected_and_restored() -> None:
    cv = _clean()
    cv.experience = cv.experience[:1]
    assert "QA-01" in _ids(cv)
    fixed = _restore(cv)
    assert [e.employer for e in fixed.experience] == [
        "Nimbus Analytics",
        "Orbit Labs",
    ] and "QA-01" not in _ids(fixed)


def test_qat_02_changed_title_detected_and_restored() -> None:
    cv = _clean()
    cv.experience[1].title = "Senior Engineer"
    assert "QA-01" in _ids(cv)
    assert _restore(cv).experience[1].title == "Backend Developer"


def test_qat_03_changed_dates_detected_and_restored() -> None:
    cv = _clean()
    original = cv.experience[1].date_range
    cv.experience[1].date_range = original.replace("2021", "2023")
    assert "QA-02" in _ids(cv)
    assert _restore(cv).experience[1].date_range == original == "Jun 2020 – Dec 2021"


def test_qat_03_missing_dates_detected() -> None:
    cv = _clean()
    cv.experience[0].date_range = ""
    assert "QA-02" in _ids(cv)


def test_qat_04_invented_metric_detected_and_replaced() -> None:
    cv = _clean()
    b = _bullet(cv, 0, 1)
    cv.experience[0].bullets[1] = b.model_copy(
        update={"text": "Built REST APIs with FastAPI and improved latency by 40%."}
    )
    assert "QA-06" in _ids(cv)
    fixed = _restore(cv)
    assert fixed.experience[0].bullets[1].text == EN_CV[7] and qa.check(fixed, _src(), "en").passed


def test_qat_05_metric_present_in_source_accepted() -> None:
    cv = _clean()
    assert any("30%" in b.text for b in cv.experience[1].bullets)
    assert "QA-06" not in _ids(cv)


def test_qat_06_unsupported_skill_detected_and_removed() -> None:
    cv = _clean()
    cv.skills = [SkillGroup(label="Core", skills=["Python", "Terraform"])]
    assert "QA-07" in _ids(cv)
    assert _restore(cv).skills[0].skills == ["Python"]


def test_qat_06_alias_supported_skill_allowed() -> None:
    cv = _clean()
    cv.skills = [SkillGroup(label="Cloud", skills=["Kubernetes"])]  # the CV says "Amazon EKS"
    assert "QA-07" not in _ids(cv)


def test_qat_07_new_organisation_detected() -> None:
    cv = _clean()
    b = _bullet(cv)
    cv.experience[0].bullets[0] = b.model_copy(
        update={"text": "Designed retrieval pipelines adopted by Google teams."}
    )
    assert "QA-05" in _ids(cv)
    assert "Google" not in _restore(cv).model_dump_json()


def test_qat_08_wrong_provenance_detected() -> None:
    cv = _clean()
    e1_line = _bullet(cv, 0, 0).source_lines
    cv.experience[1].bullets[0] = _bullet(cv, 1, 0).model_copy(update={"source_lines": e1_line})
    assert "QA-08" in _ids(cv)
    fixed = _restore(cv)
    assert "QA-08" not in _ids(fixed)


def test_qat_08_unknown_entry_dropped_by_restore() -> None:
    cv = _clean()
    stray = OptimizedBullet(
        text="Did things.", source_entry_id="nope", source_lines=SourceRef(line_start=1, line_end=1)
    )
    cv.experience[0].bullets.append(stray)
    assert "QA-08" in _ids(cv)
    assert all(b.source_entry_id != "nope" for e in _restore(cv).experience for b in e.bullets)


@pytest.mark.parametrize(
    "text", ["Improved throughput by [X]%.", "TBD", "Lorem ipsum dolor.", "Led <team name> work."]
)
def test_qat_09_placeholders_detected(text: str) -> None:
    cv = _clean()
    cv.summary = text
    assert "QA-09" in _ids(cv)
    assert "QA-09" not in _ids(_restore(cv))


def test_qat_10_wrong_language_or_direction_triggers_repair() -> None:
    cv = optimized_cv()
    enforce_source_facts(cv, candidate(), "ar", TODAY)  # as the graph does: facts in the ar format
    cv.direction = "ltr"  # the model's text is still English and the direction is wrong
    report = qa.check(cv, _src(), "ar")
    assert [v.id for v in report.violations] == ["QA-10", "QA-10"]
    assert report.passed and report.needs_repair  # non-blocking, but worth the one repair call
    enforce_source_facts(cv, candidate(), "ar", TODAY)
    assert (cv.language, cv.direction) == ("ar", "rtl")  # direction is always set by code


def test_qat_11_contact_change_detected_and_restored() -> None:
    cv = _clean()
    cv.contact_line = ["alex.m@evil.example"]
    cv.name = "Alex M."
    ids = _ids(cv)
    assert ids.count("QA-04") == 2
    fixed = _restore(cv)
    assert fixed.contact_line[0] == "alex.morgan@example.com" and fixed.name == "ALEX MORGAN"


def test_qat_12_length_limits_reported_not_blocking() -> None:
    cv = _clean()
    cv.summary = EN_CV[4] + " " + "Python services and LLM applications. " * 20
    long_text = (EN_CV[8].lstrip("• ") + " ") * 3
    cv.experience[0].bullets[0] = _bullet(cv).model_copy(update={"text": long_text[:260]})
    cv.experience[1].bullets = [_bullet(cv, 1, 0)] * 8
    report = qa.check(cv, _src(), "en")
    assert {v.id for v in report.violations if not v.blocking} == {"QA-11"}
    assert len([v for v in report.violations if v.id == "QA-11"]) == 3
    assert report.passed and not report.needs_repair
    assert len(cv.experience[1].bullets) == 8  # nothing auto-deleted


def test_qat_14_number_formats_treated_as_equal() -> None:
    lines = [
        *EN_CV[:7],
        "• Built REST APIs with FastAPI and PostgreSQL serving 1,200 daily users and cut costs by ٣٠٪.",
        *EN_CV[8:],
    ]
    cv = _clean()
    b = _bullet(cv, 0, 1)
    cv.experience[0].bullets[1] = b.model_copy(
        update={"text": "Built REST APIs serving 1200 daily users and cut costs by 30%."}
    )
    assert "QA-06" not in [v.id for v in qa.check(cv, _src(lines=lines), "en").violations]


@pytest.mark.parametrize(
    "text",
    ["Married engineer with two children.", "35 years old backend developer.", "Nationality: Jordanian."],
)
def test_qa_12_protected_attributes_blocked_and_removed(text: str) -> None:
    cv = _clean()
    cv.summary = f"{EN_CV[4]} {text}"
    report = qa.check(cv, _src(), "en")
    assert "QA-12" in [v.id for v in report.violations] and not report.passed
    fixed = _restore(cv)
    assert "QA-12" not in _ids(fixed) and fixed.summary == EN_CV[4]


def test_qa_12_source_summary_with_attribute_is_filtered_on_restore() -> None:
    profile = candidate().model_copy(update={"summary": "Married father of two. " + EN_CV[4]})
    cv = _clean()
    cv.summary = "Invented 99% uplift."  # forces a restore from the (leaky) source summary
    fixed = restore_from_source(cv, _src(profile), profile, "en", TODAY)
    assert fixed.summary == EN_CV[4]


@pytest.mark.parametrize(
    ("lang", "expected"),
    [
        ("en", "Jan 2021 – Present"),
        ("ar", "يناير 2021 – حتى الآن"),
        ("he", "ינואר 2021 – היום"),
    ],
)
def test_dates_use_localized_month_names(lang: str, expected: str) -> None:
    """hr_instructions/ats_validation.md rule 4 (golden eval, T23: AR/HE dates were "01/2021")."""
    got = date_range("2021-01", None, True, lang, date(2026, 12, 17))  # type: ignore[arg-type]
    assert got == expected
    start = got.split(" – ")[0]
    point = parse_point(start, date(2026, 12, 17), is_end=False)
    assert point is not None and (point.year, point.month) == (2021, 1)  # round-trips (QA-02, ATS-07)
    cv = optimized_cv()
    cv.language = lang  # type: ignore[assignment]
    for e in cv.experience:
        e.date_range = got
    assert _date_formats(cv) == {"named"}  # one consistent format (ATS-06)


@pytest.mark.parametrize(
    ("degree", "field", "expected"),
    [
        ("BSc Computer Science", "Computer Science", "BSc Computer Science"),
        ("BSc", "Computer Science", "BSc, Computer Science"),
        ("MSc", None, "MSc"),
        (None, "Statistics", "Statistics"),
        ("بكالوريوس نظم المعلومات الإدارية", "نظم المعلومات الإدارية", "بكالوريوس نظم المعلومات الإدارية"),
    ],
)
def test_degree_field_not_repeated(degree: str | None, field: str | None, expected: str) -> None:
    assert degree_text(degree, field) == expected
