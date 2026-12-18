"""Pure ASGI middleware: request id, security headers, body-size limit, CSRF header (spec 05 §1, 07 §4).

Pure ASGI (not BaseHTTPMiddleware) so streaming bodies are not buffered and limits apply while
reading, which is what protects memory (SEC-09, UPL-03).
"""

import json
import re
import secrets
import time
from typing import Any

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.context import reset_request_id, set_request_id
from app.core.errors import CsrfHeaderMissing, FileTooLarge, InternalError, envelope
from app.core.logging import get_logger

log = get_logger("http")

_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9\-]{8,64}$")
_UNSAFE_METHODS = {b"POST", b"PUT", b"PATCH", b"DELETE"}
_CSRF_HEADER = b"x-requested-with"
_CSRF_VALUE = b"cvm-web"

SECURITY_HEADERS: list[tuple[bytes, bytes]] = [
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"strict-origin-when-cross-origin"),
    (b"x-frame-options", b"DENY"),
    (b"content-security-policy", b"default-src 'none'; frame-ancestors 'none'; base-uri 'none'"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=(), interest-cohort=()"),
    (b"cross-origin-opener-policy", b"same-origin"),
    (b"cross-origin-resource-policy", b"same-origin"),
]
HSTS = (b"strict-transport-security", b"max-age=63072000; includeSubDomains")


async def _send_json(
    send: Send, status: int, body: bytes, extra: list[tuple[bytes, bytes]] | None = None
) -> None:
    headers = [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]
    await send({"type": "http.response.start", "status": status, "headers": headers + (extra or [])})
    await send({"type": "http.response.body", "body": body})


def _json_bytes(data: dict[str, Any]) -> bytes:
    return json.dumps(data, ensure_ascii=False).encode()


class RequestContextMiddleware:
    """Assigns X-Request-Id, adds security headers, logs one line per request (no PII)."""

    def __init__(self, app: ASGIApp, *, hsts: bool) -> None:
        self.app = app
        self.hsts = hsts

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        incoming = dict(scope["headers"]).get(b"x-request-id", b"").decode("latin-1")
        request_id = incoming if _REQUEST_ID_RE.match(incoming) else secrets.token_hex(12)
        token = set_request_id(request_id)
        started = time.perf_counter()
        status_holder = {"status": 500}

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                status_holder["status"] = message["status"]
                headers = list(message.get("headers", []))
                existing = {k.lower() for k, _ in headers}
                headers.append((b"x-request-id", request_id.encode()))
                for k, v in SECURITY_HEADERS + ([HSTS] if self.hsts else []):
                    if k not in existing:
                        headers.append((k, v))
                message["headers"] = headers
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            log.info(
                "request",
                method=scope["method"],
                path=scope["path"],  # ids only; never query strings
                status=status_holder["status"],
                duration_ms=round((time.perf_counter() - started) * 1000, 1),
            )
            reset_request_id(token)


class BodySizeLimitMiddleware:
    """Rejects bodies over `max_bytes` by Content-Length and while streaming."""

    def __init__(self, app: ASGIApp, *, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        length = dict(scope["headers"]).get(b"content-length")
        if length is not None and (not length.isdigit() or int(length) > self.max_bytes):
            err = FileTooLarge()
            await _send_json(send, err.status, _json_bytes(envelope(err.code, err.message)))
            return

        received = 0
        response_started = False

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    # Raised as a domain error so FastAPI's handler renders the 413 envelope.
                    raise FileTooLarge
            return message

        async def tracking_send(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracking_send)
        except FileTooLarge:
            if not response_started:
                err = FileTooLarge()
                await _send_json(send, err.status, _json_bytes(envelope(err.code, err.message)))


class CsrfHeaderMiddleware:
    """State-changing API requests must carry `X-Requested-With: cvm-web` (SEC-11)."""

    def __init__(self, app: ASGIApp, *, protected_prefix: str) -> None:
        self.app = app
        self.prefix = protected_prefix

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] == "http"
            and scope["method"].encode() in _UNSAFE_METHODS
            and scope["path"].startswith(self.prefix)
            and dict(scope["headers"]).get(_CSRF_HEADER) != _CSRF_VALUE
        ):
            err = CsrfHeaderMissing()
            await _send_json(send, err.status, _json_bytes(envelope(err.code, err.message)))
            return
        await self.app(scope, receive, send)


class UnhandledErrorMiddleware:
    """Innermost safety net: an unexpected exception becomes a generic 500 envelope (API-02).

    Placed inside RequestContextMiddleware so the response still carries the request id and
    security headers, and the full exception goes only to the log.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def tracking_send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, tracking_send)
        except Exception as exc:
            log.exception("unhandled_exception", exc_type=type(exc).__name__)
            if not started:
                err = InternalError()
                await _send_json(send, err.status, _json_bytes(envelope(err.code, err.message)))
