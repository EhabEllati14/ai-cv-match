"""Shared fixtures for pipeline tests: real Postgres checkpointer + FakeProvider, no network."""

from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient, Response
from langgraph.types import RetryPolicy

from app.core.container import Container
from app.graph.analysis import is_transient
from app.graph.checkpoint import Checkpoints, open_checkpoints
from app.graph.runtime import Runtime, build_runtime
from app.main import create_app
from app.services.jobs import FetchedJob
from app.services.llm.budget import db_recorder
from app.services.llm.fake import FakeProvider
from tests.conftest import CSRF, make_settings
from tests.fixtures import builders, jobs
from tests.fixtures.fake_llm import FakeAi
from tests.fixtures.fake_render import FakeAts, FakeRenderer

CV_PDF = builders.pdf_from_lines(builders.EN_CV)
FAST_RETRY = RetryPolicy(max_attempts=3, initial_interval=0.01, jitter=False, retry_on=is_transient)
JOB_URL = "https://jobs.example.com/ai-engineer"


async def _allow_url(_: str) -> None:
    return None


async def _fetch_ok(url: str) -> FetchedJob:
    return FetchedJob(text=jobs.JOB_AI_ENGINEER.strip(), final_url=url, truncated=False)


@dataclass
class Pipeline:
    container: Container
    checkpoints: Checkpoints
    ai: FakeAi
    provider: FakeProvider
    runtime: Runtime
    fetch_job: Callable[[str], Awaitable[FetchedJob]]
    renderer: FakeRenderer = field(default_factory=FakeRenderer)
    ats: FakeAts = field(default_factory=FakeAts)

    def start(self, **settings: Any) -> Runtime:
        """(Re)build the runtime, like a process start; same database and checkpoints."""
        if settings:
            self.container.settings = make_settings(
                local_storage_dir=self.container.settings.local_storage_dir, **settings
            )
        llm = self.ai.client(self.provider)
        llm.record = db_recorder(self.container.db)
        self.container.llm = llm
        self.runtime = build_runtime(
            db=self.container.db,
            store=self.container.store,
            llm=llm,
            settings=self.container.settings,
            checkpointer=self.checkpoints.saver,
            fetch_job=self._fetch,  # looked up per call, so a test can swap `fetch_job`
            renderer=self.renderer,
            ats=self.ats,
            deps_overrides={"retry": FAST_RETRY},
        )
        self.container.queue = self.runtime.runner
        return self.runtime

    async def drain(self) -> None:
        await self.runtime.runner.drain()

    async def _fetch(self, url: str) -> FetchedJob:
        return await self.fetch_job(url)


@pytest.fixture
async def pipe(container: Container, db_url: str) -> AsyncIterator[Pipeline]:
    checkpoints = await open_checkpoints(db_url, max_size=2)
    container.delete_threads = checkpoints.delete_threads
    container.check_job_url = _allow_url
    ai = FakeAi()
    p = Pipeline(container, checkpoints, ai, ai.provider(), runtime=None, fetch_job=_fetch_ok)  # type: ignore[arg-type]
    p.start()
    try:
        yield p
    finally:
        await p.runtime.runner.aclose()
        await checkpoints.aclose()


async def new_client(container: Container) -> AsyncClient:
    app = create_app(container.settings, container)
    client = AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://testserver"
    )
    resp = await client.post("/api/v1/session", headers=CSRF)
    assert resp.status_code == 200, resp.text
    return client


@pytest.fixture
async def user(pipe: Pipeline) -> AsyncIterator[AsyncClient]:
    client = await new_client(pipe.container)
    try:
        yield client
    finally:
        await client.aclose()


async def submit(
    client: AsyncClient,
    *,
    job_text: str | None = jobs.JOB_AI_ENGINEER,
    job_url: str | None = None,
    consent: str | None = "true",
    cv: bytes = CV_PDF,
    **fields: str,
) -> Response:
    data = {
        k: v
        for k, v in {"job_text": job_text, "job_url": job_url, "consent": consent, **fields}.items()
        if v is not None
    }
    return await client.post(
        "/api/v1/analyses", files={"cv_file": ("my cv.pdf", cv, "application/pdf")}, data=data, headers=CSRF
    )


async def run(client: AsyncClient, pipe: Pipeline, **fields: Any) -> dict[str, Any]:
    resp = await submit(client, **fields)
    assert resp.status_code == 202, resp.text
    await pipe.drain()
    got = await client.get(f"/api/v1/analyses/{resp.json()['analysis_id']}")
    assert got.status_code == 200, got.text
    body: dict[str, Any] = got.json()
    return body
