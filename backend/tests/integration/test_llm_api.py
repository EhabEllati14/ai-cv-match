"""T09 at the API level: LLM-05 (budget), LLM-07 (key never exposed), LLM-08 (readiness)."""

import sys
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.container import Container
from app.db.models import Analysis, CvDocument
from app.main import create_app
from app.services.llm.budget import DbBudget
from app.services.llm.client import CALLS_PER_ANALYSIS, LLMClient
from app.services.llm.fake import FakeProvider
from tests.conftest import CSRF, make_settings
from tests.integration.conftest import Pipeline, new_client, run, submit

pytestmark = pytest.mark.db

SECRET_KEY = "test-only-fake-gemini-key-do-not-use"
REPO = Path(__file__).resolve().parents[3]


async def _set_used(db: async_sessionmaker[AsyncSession], used: int) -> None:
    async with db() as s, s.begin():
        await s.execute(
            text(
                "insert into daily_usage (usage_date, llm_calls) values (:d, :n) "
                "on conflict (usage_date) do update set llm_calls = :n"
            ),
            {"d": datetime.now(UTC).date(), "n": used},
        )


# ---------------------------------------------------------------- LLM-05


async def test_llm_05_new_analysis_refused_when_budget_too_low(
    pipe: Pipeline, user: AsyncClient, db: async_sessionmaker[AsyncSession]
) -> None:
    llm = pipe.container.llm
    assert llm is not None
    llm.budget = DbBudget(db, daily_limit=5)  # LLM_DAILY_CALL_BUDGET=5 < one analysis
    resp = await submit(user)
    assert resp.status_code == 503 and resp.json()["error"]["code"] == "QUOTA_EXHAUSTED"
    async with db() as s:
        assert await s.scalar(select(func.count()).select_from(Analysis)) == 0
        assert await s.scalar(select(func.count()).select_from(CvDocument)) == 0
    assert pipe.provider.calls == []  # refused before any model call


async def test_llm_05_budget_boundary(
    pipe: Pipeline, user: AsyncClient, db: async_sessionmaker[AsyncSession]
) -> None:
    llm = pipe.container.llm
    assert llm is not None
    llm.budget = DbBudget(db, daily_limit=100)
    await _set_used(db, 100 - CALLS_PER_ANALYSIS)  # exactly enough left: accepted
    assert (await submit(user, mode="analysis_only")).status_code == 202
    await pipe.drain()
    await _set_used(db, 100 - CALLS_PER_ANALYSIS + 1)  # one call short: refused
    assert (await submit(user, mode="analysis_only")).json()["error"]["code"] == "QUOTA_EXHAUSTED"


async def test_llm_05_running_job_fails_cleanly_when_budget_runs_out(
    pipe: Pipeline, user: AsyncClient, db: async_sessionmaker[AsyncSession]
) -> None:
    llm = pipe.container.llm
    assert llm is not None
    budget = DbBudget(db, daily_limit=3)  # enough for structure + embeddings, not for the rest

    class LetOneIn:
        async def remaining(self) -> int:
            return CALLS_PER_ANALYSIS  # the up-front check passes ...

        async def consume(self, n: int = 1) -> bool:
            return await budget.consume(n)  # ... but the real counter runs out mid-run

    llm.budget = LetOneIn()
    body = await run(user, pipe, mode="analysis_only")
    assert (body["status"], body["error"]["code"]) == ("failed", "QUOTA_EXHAUSTED")
    assert body["error"]["message"]


# ---------------------------------------------------------------- LLM-07


@pytest.fixture
async def secret_container(container: Container) -> AsyncIterator[Container]:
    container.settings = make_settings(
        local_storage_dir=container.settings.local_storage_dir,
        gemini_api_key=SECRET_KEY,
        libreoffice_path="missing-soffice",
    )
    container.llm = LLMClient(FakeProvider())
    yield container


async def test_llm_07_api_key_never_exposed(
    secret_container: Container, capsys: pytest.CaptureFixture[str]
) -> None:
    client = await new_client(secret_container)
    try:
        bodies: list[str] = []
        for method, url, kw in (
            ("GET", "/api/v1/health/live", {}),
            ("GET", "/api/v1/health/ready", {}),
            ("GET", "/api/v1/openapi.json", {}),
            ("GET", "/api/v1/analyses/not-a-uuid", {}),
            ("POST", "/api/v1/analyses", {"data": {"consent": "true"}}),
            (
                "POST",
                "/api/v1/analyses",
                {
                    "files": {"cv_file": ("x.pdf", b"junk", "application/pdf")},
                    "data": {"consent": "true", "job_text": "x" * 400},
                },
            ),
        ):
            resp = await client.request(method, url, headers=CSRF, **kw)
            bodies.append(resp.text + str(resp.headers))
    finally:
        await client.aclose()
    logs = capsys.readouterr()
    for blob in (
        *bodies,
        logs.out,
        logs.err,
        repr(secret_container.settings),
        str(secret_container.settings),
    ):
        assert SECRET_KEY not in blob


def test_llm_07_frontend_never_references_server_secrets() -> None:
    names = ("GEMINI_API_KEY", "SUPABASE_SERVICE_ROLE_KEY", "SESSION_SECRET")
    sources = [
        p
        for p in (REPO / "frontend").rglob("*")
        if p.is_file()
        and p.suffix in {".ts", ".tsx", ".js", ".mjs", ".json"}
        and not {"node_modules", ".next"} & set(p.parts)
    ]
    assert sources, "frontend sources not found"
    for path in sources:
        content = path.read_text(encoding="utf-8", errors="ignore")
        assert not any(name in content for name in names), path


# ---------------------------------------------------------------- LLM-08


class Models(FakeProvider):
    def __init__(self, ok: bool) -> None:
        super().__init__()
        self.ok, self.checks = ok, 0

    async def check_models(self) -> bool:
        self.checks += 1
        return self.ok


async def _ready(container: Container) -> tuple[int, dict[str, Any]]:
    client = await new_client(container)
    try:
        resp = await client.get("/api/v1/health/ready")
    finally:
        await client.aclose()
    return resp.status_code, resp.json()


async def test_llm_08_ready_reports_missing_model(secret_container: Container) -> None:
    provider = Models(ok=False)
    secret_container.llm = LLMClient(provider)
    status, body = await _ready(secret_container)
    assert status == 503 and body["status"] == "unavailable"
    assert (
        "llm_model" in body["failing"]
        and body["checks"]["database"] is True
        and body["checks"]["storage"] is True
    )
    assert SECRET_KEY not in str(body) and "postgresql" not in str(body)


async def test_ready_ok_and_model_check_cached(container: Container) -> None:
    container.settings = make_settings(
        local_storage_dir=container.settings.local_storage_dir, libreoffice_path=sys.executable
    )
    provider = Models(ok=True)
    container.llm = LLMClient(provider)
    assert await _ready(container) == (
        200,
        {
            "status": "ok",
            "checks": {"database": True, "storage": True, "libreoffice": True, "llm_model": True},
            "failing": [],
        },
    )
    await _ready(container)
    assert provider.checks == 1  # cached for 5 minutes


async def test_ready_reports_database_and_missing_llm(container: Container) -> None:
    from sqlalchemy.ext.asyncio import create_async_engine  # noqa: PLC0415

    from app.db.session import make_sessionmaker  # noqa: PLC0415

    broken = create_async_engine("postgresql+psycopg://nobody:wrong@127.0.0.1:1/none")
    container.db = make_sessionmaker(broken)
    container.llm = None
    status, body = await _ready_without_session(container)
    await broken.dispose()
    assert status == 503 and {"database", "llm_model"} <= set(body["failing"])


async def _ready_without_session(container: Container) -> tuple[int, dict[str, Any]]:
    app = create_app(container.settings, container)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        resp = await client.get("/api/v1/health/ready")
    return resp.status_code, resp.json()
