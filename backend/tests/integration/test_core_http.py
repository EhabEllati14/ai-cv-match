"""T03: error envelope, security headers, CSRF, CORS, body limit, methods (SEC-09…SEC-14, API-01, API-02)."""

from collections.abc import Callable

import pytest
from fastapi import APIRouter, FastAPI, Request
from httpx import AsyncClient
from pydantic import BaseModel

from app.core.errors import FileTooLarge, NotFound, RateLimited
from app.main import create_app
from tests.conftest import CSRF, make_settings


class _Body(BaseModel):
    name: str


def _app_with_probe_routes() -> FastAPI:
    app = create_app(make_settings(max_upload_mb=1))
    r = APIRouter()

    @r.get("/probe/boom")
    async def boom() -> None:
        raise RuntimeError("secret internal detail /etc/passwd SELECT * FROM users")

    @r.get("/probe/not-found")
    async def nf() -> None:
        raise NotFound()

    @r.get("/probe/limited")
    async def limited() -> None:
        raise RateLimited(details={"retry_after": 42})

    @r.post("/probe/echo")
    async def echo(body: _Body) -> dict[str, str]:
        return {"name": body.name}

    @r.post("/probe/upload")
    async def upload(request: Request) -> dict[str, int]:
        return {"received": len(await request.body())}

    app.include_router(r, prefix="/api/v1")
    return app


def _assert_envelope(resp_json: dict[str, object], code: str, request_id: str) -> None:
    err = resp_json["error"]
    assert isinstance(err, dict)
    assert set(err) == {"code", "message", "request_id", "details"}
    assert err["code"] == code
    assert err["request_id"] == request_id
    assert isinstance(err["message"], str) and err["message"]


@pytest.fixture
async def probe(client_factory: Callable[[FastAPI], AsyncClient]) -> AsyncClient:
    return client_factory(_app_with_probe_routes())


async def test_api_01_error_envelope_for_each_status(probe: AsyncClient) -> None:
    cases = [
        ("GET", "/api/v1/probe/not-found", None, 404, "NOT_FOUND"),
        ("GET", "/api/v1/nope", None, 404, "NOT_FOUND"),
        ("PUT", "/api/v1/health/live", None, 405, "METHOD_NOT_ALLOWED"),
        ("POST", "/api/v1/probe/echo", {"wrong": 1}, 400, "VALIDATION_ERROR"),
        ("GET", "/api/v1/probe/limited", None, 429, "RATE_LIMITED"),
        ("GET", "/api/v1/probe/boom", None, 500, "INTERNAL_ERROR"),
        ("POST", "/api/v1/probe/upload", None, 403, "CSRF_HEADER_MISSING"),
    ]
    async with probe as c:
        for method, url, body, status, code in cases:
            headers = {} if code == "CSRF_HEADER_MISSING" else dict(CSRF)
            resp = await c.request(method, url, json=body, headers=headers)
            assert resp.status_code == status, (url, resp.text)
            _assert_envelope(resp.json(), code, resp.headers["x-request-id"])


async def test_api_01_validation_error_lists_fields(probe: AsyncClient) -> None:
    async with probe as c:
        resp = await c.post("/api/v1/probe/echo", json={}, headers=CSRF)
    assert resp.json()["error"]["details"]["fields"] == [{"field": "name", "issue": "missing"}]


async def test_api_01_retry_after_header_on_429(probe: AsyncClient) -> None:
    async with probe as c:
        resp = await c.get("/api/v1/probe/limited")
    assert resp.headers["retry-after"] == "42"


async def test_api_02_500_hides_internals(probe: AsyncClient) -> None:
    async with probe as c:
        resp = await c.get("/api/v1/probe/boom")
    body = resp.text
    assert resp.status_code == 500
    for leak in ("secret", "/etc/passwd", "SELECT", "Traceback", "RuntimeError"):
        assert leak not in body
    assert resp.headers["x-content-type-options"] == "nosniff"  # headers still applied on 500


async def test_request_id_is_echoed_when_valid_and_replaced_when_not(client: AsyncClient) -> None:
    ok = await client.get("/api/v1/health/live", headers={"X-Request-Id": "abcDEF12-3456"})
    assert ok.headers["x-request-id"] == "abcDEF12-3456"
    bad = await client.get("/api/v1/health/live", headers={"X-Request-Id": "<script>\r\nx"})
    assert bad.headers["x-request-id"] != "<script>\r\nx"
    assert len(bad.headers["x-request-id"]) == 24


async def test_sec_10_security_headers(client: AsyncClient) -> None:
    resp = await client.get("/api/v1/health/live")
    h = resp.headers
    assert h["x-content-type-options"] == "nosniff"
    assert h["referrer-policy"] == "strict-origin-when-cross-origin"
    assert h["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in h["content-security-policy"]
    assert "strict-transport-security" not in h  # only in production


async def test_sec_10_hsts_in_production(client_factory: Callable[[FastAPI], AsyncClient]) -> None:
    prod = make_settings(
        app_env="production",
        llm_provider="gemini",
        gemini_api_key="k",
        gemini_model_fast="m",
        gemini_model_quality="m",
        gemini_embed_model="e",
        allowed_origins=["https://cv.example"],
    )
    async with client_factory(create_app(prod)) as c:
        resp = await c.get("/api/v1/health/live")
        assert resp.headers["strict-transport-security"].startswith("max-age=")
        assert (await c.get("/api/v1/docs")).status_code == 404  # DEP-03
        assert (await c.get("/api/v1/openapi.json")).status_code == 404


async def test_sec_11_csrf_header_required(probe: AsyncClient) -> None:
    async with probe as c:
        missing = await c.post("/api/v1/probe/upload")
        wrong = await c.post("/api/v1/probe/upload", headers={"X-Requested-With": "XMLHttpRequest"})
        ok = await c.post("/api/v1/probe/upload", headers=CSRF)
    assert missing.status_code == wrong.status_code == 403
    assert ok.status_code == 200


async def test_sec_11_safe_methods_do_not_need_csrf(client: AsyncClient) -> None:
    assert (await client.get("/api/v1/health/live")).status_code == 200


async def test_sec_12_cors_allows_only_listed_origin(client: AsyncClient) -> None:
    pre = {"Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "x-requested-with"}
    evil = await client.options("/api/v1/health/live", headers={"Origin": "https://evil.example", **pre})
    good = await client.options("/api/v1/health/live", headers={"Origin": "http://localhost:3000", **pre})
    assert "access-control-allow-origin" not in evil.headers
    assert good.headers["access-control-allow-origin"] == "http://localhost:3000"
    assert good.headers["access-control-allow-credentials"] == "true"


async def test_sec_14_unsupported_methods_return_405_envelope(client: AsyncClient) -> None:
    for method in ("PUT", "PATCH", "DELETE"):
        resp = await client.request(method, "/api/v1/health/live", headers=CSRF)
        assert resp.status_code == 405
        assert resp.json()["error"]["code"] == "METHOD_NOT_ALLOWED"


@pytest.mark.parametrize(
    ("size_delta", "expected"),
    [(0, 200), (1, 413)],  # boundary: exactly at limit passes, one byte over fails
)
async def test_sec_09_body_limit_boundary(probe: AsyncClient, size_delta: int, expected: int) -> None:
    limit = make_settings(max_upload_mb=1).max_body_bytes
    async with probe as c:
        resp = await c.post("/api/v1/probe/upload", content=b"x" * (limit + size_delta), headers=CSRF)
    assert resp.status_code == expected
    if expected == 413:
        assert resp.json()["error"]["code"] == FileTooLarge.code


async def test_sec_09_streamed_body_without_length_is_cut(probe: AsyncClient) -> None:
    limit = make_settings(max_upload_mb=1).max_body_bytes

    async def chunks():  # type: ignore[no-untyped-def]
        for _ in range(limit // 65536 + 2):
            yield b"x" * 65536

    async with probe as c:
        resp = await c.post("/api/v1/probe/upload", content=chunks(), headers=CSRF)
    assert resp.status_code == 413


async def test_sec_09_invalid_content_length_rejected(probe: AsyncClient) -> None:
    async with probe as c:
        resp = await c.post("/api/v1/probe/upload", content=b"x", headers={**CSRF, "content-length": "-1"})
    assert resp.status_code in (400, 413)
