"""T07: job text input rule (JOB-01, JOB-03…JOB-06, JOB-10 at service level) and normalisation."""

import pytest

from app.core.errors import AppError
from app.services.jobs import MAX_JOB_CHARS, MIN_JOB_CHARS, normalize_job_text, validate_job_input
from tests.fixtures import jobs


def _error(job_text: str | None, job_url: str | None) -> AppError:
    with pytest.raises(AppError) as exc:
        validate_job_input(job_text, job_url)
    return exc.value


def test_job_01_pasted_job_text_accepted() -> None:
    assert 2000 <= len(jobs.JOB_AI_ENGINEER) <= 3000  # the spec's ~2,400-char fixture
    job = validate_job_input(jobs.JOB_AI_ENGINEER, None)
    assert job.url is None
    assert job.text == jobs.JOB_AI_ENGINEER.strip()


def test_job_03_text_and_url_together_conflict() -> None:
    err = _error(jobs.JOB_AI_ENGINEER, "https://jobs.example.com/1")
    assert (err.status, err.code) == (400, "JOB_INPUT_CONFLICT")


@pytest.mark.parametrize(("text", "url"), [(None, None), ("", ""), ("   \n\t ", "  "), (None, "")])
def test_job_04_neither_text_nor_url_conflict(text: str | None, url: str | None) -> None:
    err = _error(text, url)
    assert (err.status, err.code) == (400, "JOB_INPUT_CONFLICT")


def test_job_05_text_too_short() -> None:
    err = _error("x" * 120, None)
    assert (err.status, err.code) == (400, "VALIDATION_ERROR")
    assert err.details == {"fields": [{"field": "job_text", "issue": "too_short", "min": 300}]}


def test_job_06_text_too_long() -> None:
    err = _error("x" * 25_000, None)
    assert (err.status, err.code) == (400, "VALIDATION_ERROR")
    assert err.details == {"fields": [{"field": "job_text", "issue": "too_long", "max": 20_000}]}


@pytest.mark.parametrize(
    ("length", "ok"),
    [(MIN_JOB_CHARS - 1, False), (MIN_JOB_CHARS, True), (MAX_JOB_CHARS, True), (MAX_JOB_CHARS + 1, False)],
)
def test_job_text_length_boundaries(length: int, ok: bool) -> None:
    text = "a" * length
    if ok:
        assert validate_job_input(text, None).text == text
    else:
        assert _error(text, None).code == "VALIDATION_ERROR"


def test_job_text_padding_does_not_count_toward_minimum() -> None:
    padded = "\n\n   " + "a" * (MIN_JOB_CHARS - 1) + "   \n\n\n"
    assert _error(padded, None).code == "VALIDATION_ERROR"


def test_job_text_arabic_counts_characters_not_bytes() -> None:
    text = "مهندس ذكاء اصطناعي " * 16  # 304 characters, ~560 UTF-8 bytes
    assert len(text.strip()) >= MIN_JOB_CHARS
    job = validate_job_input(text, None)
    assert job.text == text.strip()


def test_job_10_nice_to_have_only_text_is_valid_input() -> None:
    assert validate_job_input(jobs.NICE_TO_HAVE_ONLY, None).text == jobs.NICE_TO_HAVE_ONLY.strip()


def test_job_url_only_is_accepted_and_trimmed() -> None:
    job = validate_job_input(None, "  https://jobs.example.com/ai-engineer  ")
    assert job == type(job)(text=None, url="https://jobs.example.com/ai-engineer")


def test_job_url_over_2048_chars_is_validation_error() -> None:
    url = "https://jobs.example.com/" + "a" * 2048
    err = _error(None, url)
    assert (err.code, err.details["fields"][0]["field"]) == ("VALIDATION_ERROR", "job_url")


def test_normalize_job_text() -> None:
    raw = "Title\r\n\r\n\r\n\r\nLine\x00 one   \rLine\x07 two\t\n\n\n"
    assert normalize_job_text(raw) == "Title\n\nLine one\nLine two"
    assert normalize_job_text("école") == "école"  # NFC
