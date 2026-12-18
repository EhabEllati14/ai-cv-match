"""Domain errors and the error envelope (spec 05 §1, §3).

Every error the API returns is an `AppError` subclass rendered as
`{"error": {"code", "message", "request_id", "details"}}`. Messages are written for end users;
internal details only go to logs.
"""

from http import HTTPStatus
from typing import Any, ClassVar, cast

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ExceptionHandler

from app.core.context import get_request_id
from app.core.logging import get_logger

log = get_logger(__name__)


class AppError(Exception):
    status: ClassVar[int] = 400
    code: ClassVar[str] = "VALIDATION_ERROR"
    default_message: ClassVar[str] = "The request is not valid."

    def __init__(self, message: str | None = None, details: dict[str, Any] | None = None) -> None:
        self.message = message or self.default_message
        self.details = details or {}
        super().__init__(self.message)


def _err(status: int, code: str, message: str) -> type[AppError]:
    return type(
        code.title().replace("_", "") + "Error",
        (AppError,),
        {
            "status": status,
            "code": code,
            "default_message": message,
        },
    )


ValidationFailed = _err(400, "VALIDATION_ERROR", "Some fields are not valid.")
JobInputConflict = _err(
    400, "JOB_INPUT_CONFLICT", "Provide either the job description text or a job URL, not both."
)
ConsentRequired = _err(400, "CONSENT_REQUIRED", "Please accept the data processing notice to continue.")
SessionRequired = _err(401, "SESSION_REQUIRED", "Your session has expired. Please start again.")
CsrfHeaderMissing = _err(403, "CSRF_HEADER_MISSING", "This request was blocked for security reasons.")
NotFound = _err(404, "NOT_FOUND", "We could not find what you were looking for.")
MethodNotAllowed = _err(405, "METHOD_NOT_ALLOWED", "This action is not supported here.")
AnalysisNotReady = _err(409, "ANALYSIS_NOT_READY", "The analysis is not finished yet.")
GenerationInProgress = _err(
    409, "GENERATION_IN_PROGRESS", "A CV version is already being created. Please wait."
)
AttemptsExhausted = _err(409, "ATTEMPTS_EXHAUSTED", "You have used all 3 optimization attempts for this job.")
ExportNotReady = _err(409, "EXPORT_NOT_READY", "This file is not ready yet.")
FileTooLarge = _err(413, "FILE_TOO_LARGE", "The file is too large. The maximum size is 5 MB.")
UnsupportedFileType = _err(
    415, "UNSUPPORTED_FILE_TYPE", "Please upload your CV as a PDF or Word (.docx) file."
)
FileEncrypted = _err(
    422, "FILE_ENCRYPTED", "This PDF is password-protected. Remove the password and upload it again."
)
TooManyPages = _err(422, "TOO_MANY_PAGES", "This document has too many pages. The maximum is 10 pages.")
CvTextEmpty = _err(422, "CV_TEXT_EMPTY", "We could not read any text in this file.")
FileCorrupt = _err(422, "FILE_CORRUPT", "This file seems to be damaged. Please export it again and retry.")
NotACv = _err(422, "NOT_A_CV", "This document does not look like a CV.")
NotAJobDescription = _err(422, "NOT_A_JOB_DESCRIPTION", "This text does not look like a job description.")
JobUrlBlocked = _err(
    422, "JOB_URL_BLOCKED", "This link cannot be used. Please paste the job description instead."
)
JobUrlUnreadable = _err(
    422, "JOB_URL_UNREADABLE", "We could not read that page. Please paste the job description instead."
)
RateLimited = _err(429, "RATE_LIMITED", "Too many requests. Please wait and try again.")
QuotaExhausted = _err(
    503, "QUOTA_EXHAUSTED", "The service has reached today's limit. Please try again tomorrow."
)
AiUnavailable = _err(503, "AI_UNAVAILABLE", "The AI service is temporarily unavailable. Please try again.")


class ProviderBusy(AiUnavailable):  # type: ignore[misc,valid-type]
    """AI_UNAVAILABLE after the client's own retries on overload/rate limits: the graph may run the
    whole step again later (spec 02 §3.4 node retry); permanent provider errors stay AiUnavailable."""


InternalError = _err(500, "INTERNAL_ERROR", "Something went wrong on our side. Please try again.")
# Reported only on asynchronous runs (spec 05 §3, last paragraph).
Interrupted = _err(500, "INTERRUPTED", "The analysis was interrupted. Please start it again.")
RenderFailed = _err(500, "RENDER_FAILED", "We could not create the CV file. Please try again.")
RoundtripCheckFailed = _err(
    500, "ROUNDTRIP_CHECK_FAILED", "The CV file did not pass our text check. Please try again."
)


def message_for(code: str) -> str:
    """User-facing message for an error code stored on a failed run."""
    for cls in _all_errors(AppError):
        if cls.code == code:
            return cls.default_message
    return InternalError.default_message


def _all_errors(base: type[AppError]) -> list[type[AppError]]:
    out: list[type[AppError]] = []
    for sub in base.__subclasses__():
        out += [sub, *_all_errors(sub)]
    return out


def envelope(code: str, message: str, details: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "error": {"code": code, "message": message, "request_id": get_request_id(), "details": details or {}}
    }


def error_response(exc: AppError, headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse(envelope(exc.code, exc.message, exc.details), status_code=exc.status, headers=headers)


async def _app_error(_: Request, exc: AppError) -> JSONResponse:
    headers = {"Retry-After": str(exc.details["retry_after"])} if "retry_after" in exc.details else None
    if exc.status >= HTTPStatus.INTERNAL_SERVER_ERROR:
        log.warning("app_error", code=exc.code)
    return error_response(exc, headers)


async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
    fields = [
        {"field": ".".join(str(p) for p in e.get("loc", ())[1:]) or "body", "issue": e.get("type", "invalid")}
        for e in exc.errors()
    ]
    return error_response(ValidationFailed(details={"fields": fields}))


async def _http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
    if exc.status_code == HTTPStatus.METHOD_NOT_ALLOWED:
        return error_response(MethodNotAllowed())
    if exc.status_code == HTTPStatus.NOT_FOUND:
        return error_response(NotFound())
    return JSONResponse(
        envelope("HTTP_ERROR", "The request could not be processed."), status_code=exc.status_code
    )


async def _unhandled(_: Request, exc: Exception) -> JSONResponse:
    # Full detail only in logs (API-02). The response never exposes internals.
    log.error("unhandled_exception", exc_type=type(exc).__name__, exc_info=exc)
    return error_response(InternalError())


def install_error_handlers(app: FastAPI) -> None:
    # Starlette types handlers as (Request, Exception); each handler is registered for its own type.
    app.add_exception_handler(AppError, cast(ExceptionHandler, _app_error))
    app.add_exception_handler(RequestValidationError, cast(ExceptionHandler, _validation_error))
    app.add_exception_handler(StarletteHTTPException, cast(ExceptionHandler, _http_error))
    app.add_exception_handler(Exception, _unhandled)
