"""Job description input: text rule, SSRF-safe URL fetcher, main-text extraction (T07)."""

from app.services.jobs.fetcher import FetchedJob, extract_job_text, fetch_job_text, validate_job_url
from app.services.jobs.text import (
    MAX_JOB_CHARS,
    MIN_JOB_CHARS,
    JobInput,
    normalize_job_text,
    validate_job_input,
)
from app.services.jobs.url_policy import DEFAULT_POLICY, FetchPolicy, check_url, is_public_ip

__all__ = [
    "DEFAULT_POLICY",
    "MAX_JOB_CHARS",
    "MIN_JOB_CHARS",
    "FetchPolicy",
    "FetchedJob",
    "JobInput",
    "check_url",
    "extract_job_text",
    "fetch_job_text",
    "is_public_ip",
    "normalize_job_text",
    "validate_job_input",
    "validate_job_url",
]
