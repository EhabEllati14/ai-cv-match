"""Backend for the Playwright E2E suite (T22): the real API, graphs, Postgres and DOCX/ATS code,
with three stand-ins so it runs offline: the AI (FakeAi), the PDF conversion (no LibreOffice on
dev machines) and job-page fetching (no internet).

With E2E_REAL_AI=1 the AI is the real Gemini (key and model names from the environment / .env):
used by the Arabic and Hebrew journeys (E2E-03/04), which need real answers in those languages.

Run: `PYTHONPATH=. uv run python tests/e2e_server.py` (Playwright starts it). Uses the
`cvmatch_e2e` database, which is rebuilt from the migrations on every start.
"""

import asyncio
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

import uvicorn
from alembic import command
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

from app.core.config import Settings
from app.core.container import build_container
from app.core.errors import JobUrlBlocked
from app.graph.checkpoint import open_checkpoints
from app.graph.runtime import build_runtime
from app.main import create_app
from app.schemas.ai import OptimizedCV
from app.services.ats.evaluator import RuleBasedAts
from app.services.generation.fit import Layout
from app.services.jobs import FetchedJob, check_url
from app.services.render.docx_builder import build_docx
from tests.conftest import alembic_config
from tests.fixtures import jobs
from tests.fixtures.fake_llm import FakeAi

PORT = int(os.environ.get("E2E_BACKEND_PORT", "8001"))
REAL_AI = os.environ.get("E2E_REAL_AI") == "1"
# Same server and credentials as the local .env database, separate `cvmatch_e2e` database.
DB_URL = os.environ.get("E2E_DATABASE_URL") or Settings().database_url.rsplit("/", 1)[0] + "/cvmatch_e2e"


class DocxWithFakePdf:
    """Real DOCX builder; the PDF is the DOCX wrapped in a minimal marker (LibreOffice-free)."""

    async def render_docx(self, cv: OptimizedCV, layout: Layout) -> bytes:
        return await asyncio.to_thread(build_docx, cv, layout)

    async def to_pdf(self, docx: bytes) -> bytes:
        return b"%PDF-1.7\n% e2e stand-in\n" + docx[:64]

    def page_count(self, pdf: bytes) -> int:
        return 1

    def roundtrip_recall(self, pdf: bytes, cv: OptimizedCV) -> float:
        return 1.0


async def check_job_url(url: str) -> None:
    """Static policy only (literal private IPs, schemes, ports); no DNS in E2E."""
    check_url(url)


async def fetch_job(url: str) -> FetchedJob:
    if "blocked" in url:
        raise JobUrlBlocked
    return FetchedJob(text=jobs.JOB_AI_ENGINEER.strip(), final_url=url, truncated=False)


def reset_database() -> None:
    engine = create_engine(DB_URL, poolclass=NullPool, isolation_level="AUTOCOMMIT")
    with engine.connect() as conn:
        conn.exec_driver_sql("drop schema if exists langgraph cascade")
        conn.exec_driver_sql("drop schema public cascade; create schema public")
    engine.dispose()
    command.upgrade(alembic_config(DB_URL), "head")


async def main() -> None:
    reset_database()
    storage = Path(tempfile.mkdtemp(prefix="cvmatch-e2e-"))
    common: dict[str, Any] = {
        "app_env": "test",
        "database_url": DB_URL,
        "local_storage_dir": storage,
        "session_secret": "e2e-session-secret-0123456789abcdef0123456789",
        "allowed_origins": ["http://127.0.0.1:3100"],
    }
    if REAL_AI:  # key and models from the environment / .env; slow models get more time
        settings = Settings(llm_provider="gemini", llm_timeout_s=120.0, llm_daily_call_budget=1000, **common)
        container = build_container(settings)
    else:
        settings = Settings(_env_file=None, llm_provider="fake", **common)  # type: ignore[call-arg]
        container = build_container(settings)
        container.llm = FakeAi().client()
    checkpoints = await open_checkpoints(DB_URL)
    runtime = build_runtime(
        db=container.db,
        store=container.store,
        llm=container.llm,
        settings=settings,
        checkpointer=checkpoints.saver,
        fetch_job=fetch_job,
        renderer=DocxWithFakePdf(),
        ats=RuleBasedAts(),
    )
    container.queue = runtime.runner
    container.delete_threads = checkpoints.delete_threads
    container.check_job_url = check_job_url
    app = create_app(settings, container)
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning", loop="none")
    )
    try:
        await server.serve()
    finally:
        await runtime.runner.aclose()
        await checkpoints.aclose()
        await container.aclose()


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())  # type: ignore[attr-defined]
    asyncio.run(main())
