"""Job text normalisation and the job input rule (spec 05 §2.1, FR-2)."""

import re
import unicodedata
from dataclasses import dataclass

from app.core.errors import AppError, JobInputConflict, ValidationFailed
from app.services.jobs.url_policy import MAX_URL_LENGTH

MIN_JOB_CHARS = 300
MAX_JOB_CHARS = 20_000

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_BLANK_RUN = re.compile(r"\n{3,}")


@dataclass(frozen=True)
class JobInput:
    """Exactly one of `text` / `url` is set."""

    text: str | None = None
    url: str | None = None


def normalize_job_text(raw: str) -> str:
    """NFC, unified newlines, no control characters, no trailing spaces, at most one blank line."""
    text = unicodedata.normalize("NFC", raw).replace("\r\n", "\n").replace("\r", "\n")
    text = _CONTROL.sub("", text)
    lines = [line.rstrip() for line in text.split("\n")]
    return _BLANK_RUN.sub("\n\n", "\n".join(lines)).strip()


def _field_error(field: str, issue: str, **limits: int) -> AppError:
    return ValidationFailed(details={"fields": [{"field": field, "issue": issue, **limits}]})


def validate_job_input(job_text: str | None, job_url: str | None) -> JobInput:
    """Blank values count as omitted (HTML forms send empty fields)."""
    text = normalize_job_text(job_text) if job_text else ""
    url = job_url.strip() if job_url else ""
    if bool(text) == bool(url):
        raise JobInputConflict
    if url:
        if len(url) > MAX_URL_LENGTH:
            raise _field_error("job_url", "too_long", max=MAX_URL_LENGTH)
        return JobInput(url=url)
    if len(text) < MIN_JOB_CHARS:
        raise _field_error("job_text", "too_short", min=MIN_JOB_CHARS)
    if len(text) > MAX_JOB_CHARS:
        raise _field_error("job_text", "too_long", max=MAX_JOB_CHARS)
    return JobInput(text=text)
