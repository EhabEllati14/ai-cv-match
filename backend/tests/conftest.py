from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.core.config import Settings
from app.core.container import Container
from app.main import create_app

CSRF = {"X-Requested-With": "cvm-web"}


def make_settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "app_env": "test",
        "llm_provider": "fake",
        "session_secret": "test-session-secret-0123456789abcdef0123456789",
        "allowed_origins": ["http://localhost:3000"],
    }
    base.update(overrides)
    return Settings(_env_file=None, **base)  # type: ignore[call-arg]


@pytest.fixture
def settings() -> Settings:
    return make_settings()


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    return create_app(settings)


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as c:
        yield c


@pytest.fixture
def client_factory() -> Callable[[FastAPI], AsyncClient]:
    def factory(app: FastAPI) -> AsyncClient:
        return AsyncClient(
            transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://testserver"
        )

    return factory


# ---------------------------------------------------------------- database fixtures
import asyncio  # noqa: E402
import os  # noqa: E402
import sys  # noqa: E402
from pathlib import Path  # noqa: E402

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker  # noqa: E402
from sqlalchemy.pool import NullPool  # noqa: E402

from app.db.session import make_engine, make_sessionmaker  # noqa: E402

BACKEND_DIR = Path(__file__).resolve().parents[1]
ALL_TABLES = (
    "exports, generations, analyses, cv_chunks, job_postings, cv_documents, sessions, "
    "skill_aliases, embedding_cache, llm_calls, daily_usage"
)


# psycopg's async driver needs a selector event loop; Windows defaults to Proactor.
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())  # type: ignore[attr-defined]


def _test_db_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL")
    if url:
        return url
    base = Settings().database_url  # local .env
    return base.rsplit("/", 1)[0] + "/cvmatch_test"


def alembic_config(url: str) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.attributes["database_url"] = url
    return cfg


@pytest.fixture(scope="session")
def db_url() -> str:
    url = _test_db_url()
    engine = create_engine(url, poolclass=NullPool, isolation_level="AUTOCOMMIT")
    with engine.connect() as conn:
        conn.exec_driver_sql("drop schema if exists langgraph cascade")
        conn.exec_driver_sql("drop schema public cascade; create schema public")
        # Supabase's public API roles, so the RLS/revoke rules are tested for real (DB-06).
        for role in ("anon", "authenticated"):
            exists = conn.execute(text("select 1 from pg_roles where rolname = :r"), {"r": role}).scalar()
            if not exists:
                conn.exec_driver_sql(f"create role {role} nologin")
            conn.exec_driver_sql(f"grant usage on schema public to {role}")
            conn.exec_driver_sql(f"grant select on all tables in schema public to {role}")
    engine.dispose()
    command.upgrade(alembic_config(url), "head")
    return url


@pytest.fixture
async def db(db_url: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = make_engine(db_url, pool_size=2)
    try:
        yield make_sessionmaker(engine)
    finally:
        async with engine.begin() as conn:
            await conn.execute(text(f"truncate {ALL_TABLES} restart identity cascade"))
        await engine.dispose()


@pytest.fixture
def container(db: async_sessionmaker[AsyncSession], tmp_path: Path) -> Container:
    from app.services.storage import LocalFileStore  # noqa: PLC0415

    return Container(
        settings=make_settings(local_storage_dir=tmp_path), db=db, store=LocalFileStore(tmp_path)
    )


@pytest.fixture
async def api(container: Container) -> AsyncIterator[AsyncClient]:
    """HTTP client against an app wired to the test database and a temp file store."""
    app = create_app(container.settings, container)
    async with AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://testserver"
    ) as c:
        yield c


async def new_session(client: AsyncClient) -> AsyncClient:
    resp = await client.post("/api/v1/session", headers=CSRF)
    assert resp.status_code == 200, resp.text
    return client


# ---------------------------------------------------------------- LibreOffice
import shutil  # noqa: E402

SOFFICE = os.environ.get("LIBREOFFICE_PATH", "soffice")


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """`soffice` tests need a real LibreOffice (CI and the Docker image have it). Without one they
    are reported as skipped with the reason, never silently passed."""
    if shutil.which(SOFFICE):
        return
    reason = pytest.mark.skip(reason=f"LibreOffice not found ({SOFFICE}); runs in CI / Docker")
    for item in items:
        if "soffice" in item.keywords:
            item.add_marker(reason)
