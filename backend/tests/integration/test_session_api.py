"""T05: session endpoints (SES-01…SES-06, SEC-13)."""

import asyncio
import hashlib
import socket
import time
from datetime import UTC, datetime, timedelta

import httpx
import psycopg
import pytest
import uvicorn
from httpx import AsyncClient
from sqlalchemy import event, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Session

from app.core.container import Container
from app.db.models import SessionRow
from app.main import create_app
from app.services import sessions
from tests.conftest import CSRF, make_settings

pytestmark = pytest.mark.db


async def test_ses_01_create_session_cookie_and_hash(
    api: AsyncClient, db: async_sessionmaker[AsyncSession]
) -> None:
    resp = await api.post("/api/v1/session", headers=CSRF)
    assert resp.status_code == 200
    set_cookie = resp.headers["set-cookie"]
    assert "cvm_session=" in set_cookie
    for flag in ("HttpOnly", "Path=/api", "SameSite=lax", "Max-Age=86400"):
        assert flag.lower() in set_cookie.lower()
    assert "secure" not in set_cookie.lower()  # http in tests; production covered by SEC-13
    token = resp.cookies["cvm_session"]
    assert len(token) >= 43
    async with db() as s:
        rows = (await s.scalars(select(SessionRow))).all()
    assert len(rows) == 1
    assert rows[0].token_hash == hashlib.sha256(token.encode()).digest()
    assert token.encode() not in rows[0].token_hash
    assert rows[0].ip_hash is not None and len(rows[0].ip_hash) == 32


async def test_ses_01_refresh_keeps_same_session(
    api: AsyncClient, db: async_sessionmaker[AsyncSession]
) -> None:
    await api.post("/api/v1/session", headers=CSRF)
    again = await api.post("/api/v1/session", headers=CSRF)
    assert again.status_code == 200
    assert "set-cookie" not in again.headers
    async with db() as s:
        assert len((await s.scalars(select(SessionRow))).all()) == 1


async def test_ses_02_missing_session_on_delete(api: AsyncClient) -> None:
    resp = await api.delete("/api/v1/session", headers=CSRF)
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "SESSION_REQUIRED"


@pytest.mark.parametrize("token", ["random-token-value", "", "x" * 5000, "a\u0000b"])
async def test_ses_03_tampered_token(api: AsyncClient, token: str) -> None:
    api.cookies.set("cvm_session", token, domain="testserver", path="/api")
    resp = await api.delete("/api/v1/session", headers=CSRF)
    assert resp.status_code == 401


async def test_ses_04_expired_session(api: AsyncClient, db: async_sessionmaker[AsyncSession]) -> None:
    await api.post("/api/v1/session", headers=CSRF)
    async with db() as s:
        await s.execute(update(SessionRow).values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
        await s.commit()
    assert (await api.delete("/api/v1/session", headers=CSRF)).status_code == 401
    fresh = await api.post("/api/v1/session", headers=CSRF)  # frontend creates a new one
    assert "cvm_session=" in fresh.headers["set-cookie"]


async def test_ses_05_delete_my_data(api: AsyncClient, db: async_sessionmaker[AsyncSession]) -> None:
    await api.post("/api/v1/session", headers=CSRF)
    resp = await api.delete("/api/v1/session", headers=CSRF)
    assert resp.status_code == 204
    assert 'cvm_session=""' in resp.headers["set-cookie"] or "max-age=0" in resp.headers["set-cookie"].lower()
    async with db() as s:
        assert (await s.scalars(select(SessionRow))).all() == []


async def test_ses_06_sliding_expiry_capped(db: async_sessionmaker[AsyncSession]) -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    async with db() as s:
        _row, token = await sessions.create(s, retention=timedelta(hours=24), ip_hash=None, now=start)
        await s.commit()
        for hour in range(1, 81):
            now = start + timedelta(hours=hour)
            got = await sessions.resolve(
                s, token, retention=timedelta(hours=24), max_age=timedelta(hours=72), now=now
            )
            if now < start + timedelta(hours=72):
                assert got is not None, hour
                assert got.expires_at <= start + timedelta(hours=72)
            else:
                assert got is None, hour
            await s.commit()


async def test_session_creation_rate_limited_per_ip(container: Container) -> None:
    app = create_app(container.settings, container)
    from httpx import ASGITransport  # noqa: PLC0415

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as c:
        statuses = []
        for _ in range(31):
            c.cookies.clear()
            statuses.append((await c.post("/api/v1/session", headers=CSRF)).status_code)
    assert statuses[:30] == [200] * 30
    assert statuses[30] == 429


async def test_sec_13_cookie_flags_in_production(container: Container) -> None:
    prod = make_settings(
        app_env="production",
        llm_provider="gemini",
        gemini_api_key="k",
        gemini_model_fast="m",
        gemini_model_quality="m",
        gemini_embed_model="e",
        allowed_origins=["https://cv.example"],
    )
    container.settings = prod
    app = create_app(prod, container)
    from httpx import ASGITransport  # noqa: PLC0415

    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://testserver") as c:
        resp = await c.post("/api/v1/session", headers=CSRF)
    cookie = resp.headers["set-cookie"].lower()
    assert "secure" in cookie and "httponly" in cookie and "samesite=lax" in cookie


def test_ip_hash_rotates_daily_and_is_keyed() -> None:
    d1, d2 = datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 1, 2, tzinfo=UTC)
    assert sessions.hash_ip("1.2.3.4", "k" * 32, d1) != sessions.hash_ip("1.2.3.4", "k" * 32, d2)
    assert sessions.hash_ip("1.2.3.4", "k" * 32, d1) != sessions.hash_ip("1.2.3.4", "j" * 32, d1)


async def test_ses_commit_finishes_before_the_response(container: Container, db_url: str) -> None:
    """Regression (real-AI E2E run, T23): FastAPI sent the response before the request's commit, so
    a browser could use a new session cookie before the row existed and get SESSION_REQUIRED.

    The commit is made slow on purpose; a client in another thread checks the database the moment
    the response arrives. With the commit after the response, the row would not be there yet."""

    def slow_commit(_: Session) -> None:
        time.sleep(0.4)  # blocks the server's loop: nothing after the commit can run earlier

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(container.settings, container), host="127.0.0.1", port=port, log_level="error"
        )
    )
    task = asyncio.create_task(server.serve())
    for _ in range(250):  # uvicorn exposes no start event; up to 5 s
        if server.started:
            break
        await asyncio.sleep(0.02)
    assert server.started
    conninfo = db_url.replace("postgresql+psycopg://", "postgresql://")

    def create_then_look() -> tuple[int, int]:
        resp = httpx.post(f"http://127.0.0.1:{port}/api/v1/session", headers=CSRF, timeout=10)
        with psycopg.connect(conninfo) as conn:
            rows = conn.execute("select count(*) from sessions").fetchone()
        return resp.status_code, rows[0] if rows else 0

    event.listen(Session, "before_commit", slow_commit)
    try:
        status, rows = await asyncio.to_thread(create_then_look)
    finally:
        event.remove(Session, "before_commit", slow_commit)
        server.should_exit = True
        await task
    assert (status, rows) == (200, 1)
