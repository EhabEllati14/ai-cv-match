"""T08: POST/GET /analyses and the LangGraph analysis runtime.

API-03…API-08, WF-01…WF-04, WF-06, WF-08, LG-01…LG-03, LG-06…LG-08 (plus JOB-02/03/04/07 end to end).
LG-04/LG-05 belong to the generation graph (T13/T15); WF-07 and the generation/download part of
API-05 need the generation endpoints (T13/T15); WF-05 is a UI test (T18).

Runs use the real Postgres checkpointer and the FakeProvider, so nothing leaves the machine.
"""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.analyses import CONSENT_VERSION
from app.core.container import Container
from app.core.errors import AiUnavailable, JobUrlBlocked, JobUrlUnreadable, ProviderBusy, ValidationFailed
from app.db.models import Analysis, CvDocument, Generation, JobPosting, LlmCall, SessionRow
from app.graph import analysis as graph_module
from app.graph.analysis import AnalysisDeps, build_analysis_graph, is_transient
from app.graph.runner import NullQueue
from app.main import create_app
from app.prompts import PROMPT_VERSION, hr_rules_version
from app.services import analyses as analyses_service
from app.services import vectors
from app.services.jobs import FetchedJob
from app.services.llm.client import TransientProviderError
from tests.conftest import CSRF, make_settings
from tests.fixtures import builders, jobs
from tests.integration.conftest import CV_PDF, JOB_URL, Pipeline, new_client, run, submit

pytestmark = pytest.mark.db


async def _count(db: async_sessionmaker[AsyncSession], model: Any, *where: Any) -> int:
    async with db() as s:
        return int(await s.scalar(select(func.count()).select_from(model).where(*where)) or 0)


# ---------------------------------------------------------------- API


async def test_api_03_create_analysis(
    user: AsyncClient, pipe: Pipeline, db: async_sessionmaker[AsyncSession]
) -> None:
    pipe.container.queue = NullQueue()  # inspect the queued row before any work starts
    resp = await submit(user, output_language="ar", mode="analysis_only")
    assert resp.status_code == 202
    body = resp.json()
    assert body["status"] == "queued" and body["poll_after_ms"] == 2000
    async with db() as s:
        row = await s.get(Analysis, uuid.UUID(body["analysis_id"]))
        assert row is not None
        assert (row.status, row.prompt_version, row.hr_rules_version) == (
            "queued",
            PROMPT_VERSION,
            hr_rules_version(),
        )
        assert (row.mode, row.output_language, row.model_fast) == ("analysis_only", "ar", "fake-fast")
        doc = await s.get(CvDocument, row.cv_document_id)
        posting = await s.get(JobPosting, row.job_posting_id)
        session = await s.scalar(select(SessionRow))
    assert doc is not None and doc.original_name == "my cv.pdf" and doc.file_kind == "pdf"
    assert await pipe.container.store.get(doc.storage_key) == CV_PDF
    assert (
        posting is not None
        and posting.source_type == "text"
        and posting.raw_text == jobs.JOB_AI_ENGINEER.strip()
    )
    assert session is not None and session.consent_at is not None  # PRV-02
    assert session.consent_version == CONSENT_VERSION


@pytest.mark.parametrize("consent", [None, "false", "yes", ""])
async def test_api_04_consent_missing_nothing_stored(
    user: AsyncClient, pipe: Pipeline, db: async_sessionmaker[AsyncSession], consent: str | None
) -> None:
    resp = await submit(user, consent=consent)
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "CONSENT_REQUIRED"
    assert await _count(db, Analysis) == await _count(db, CvDocument) == await _count(db, JobPosting) == 0
    assert not any(p.is_file() for p in pipe.container.settings.local_storage_dir.rglob("*"))


async def test_api_05_other_session_gets_404(user: AsyncClient, pipe: Pipeline) -> None:
    body = await run(user, pipe)
    other = await new_client(pipe.container)
    try:
        resp = await other.get(f"/api/v1/analyses/{body['id']}")
    finally:
        await other.aclose()
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "NOT_FOUND"
    assert "ALEX" not in resp.text


async def test_api_06_polling_shows_stages(
    user: AsyncClient, pipe: Pipeline, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[str] = []
    at_matching, release = asyncio.Event(), asyncio.Event()
    real = analyses_service.set_stage

    async def spy(db: AsyncSession, analysis_id: uuid.UUID, stage: Any) -> bool:
        if not seen or seen[-1] != stage:
            seen.append(stage)
        ok = await real(db, analysis_id, stage)
        if stage == "matching" and not at_matching.is_set():
            await db.commit()  # make the stage visible to the poller while this node waits
            at_matching.set()
            await release.wait()
        return ok

    monkeypatch.setattr(analyses_service, "set_stage", spy)
    resp = await submit(user)
    aid = resp.json()["analysis_id"]
    await asyncio.wait_for(at_matching.wait(), 10)
    mid = (await user.get(f"/api/v1/analyses/{aid}")).json()
    assert (mid["status"], mid["stage"], mid["result"]) == ("running", "matching", None)
    release.set()
    await pipe.drain()
    done = (await user.get(f"/api/v1/analyses/{aid}")).json()
    assert seen == ["extracting_cv", "reading_job", "matching", "writing_report"]
    assert (done["status"], done["stage"], done["error"]) == ("completed", "done", None)
    result = done["result"]
    assert result["job"] == {"title": "AI Engineer", "seniority": "mid", "language": "en"}
    assert result["candidate"] == {"name": "ALEX MORGAN", "language": "en"}
    by_id = {r["id"]: r for r in result["requirements"]}
    assert by_id["r2"]["status"] == "demonstrated" and by_id["r2"]["verified"] is True
    assert by_id["r2"]["evidence"][0]["quote"].startswith("Built REST APIs with FastAPI")
    assert {g["requirement_id"] for g in result["gaps"]} == {"r5", "r6"}
    assert result["strengths"] == [{"title": "Production Python APIs", "evidence_ref": ["r2", "r3"]}]
    assert 0 <= result["match_score"] <= 100 and result["verdict"] in {"strong", "good", "partial", "weak"}


@pytest.mark.parametrize(
    "bad", ["not-a-uuid", "123", "00000000-0000-0000-0000-00000000000g", str(uuid.uuid4())]
)
async def test_api_07_invalid_or_unknown_id_is_404_envelope(user: AsyncClient, bad: str) -> None:
    resp = await user.get(f"/api/v1/analyses/{bad}")
    assert resp.status_code == 404
    error = resp.json()["error"]
    assert error["code"] == "NOT_FOUND" and error["request_id"]


async def test_api_08_rate_limit_on_analyses(user: AsyncClient, pipe: Pipeline) -> None:
    pipe.container.queue = NullQueue()
    codes = [(await submit(user)).status_code for _ in range(6)]
    assert codes == [202] * 5 + [429]
    last = await submit(user)
    assert last.json()["error"]["code"] == "RATE_LIMITED"
    assert int(last.headers["Retry-After"]) > 0


async def test_session_required(pipe: Pipeline) -> None:
    app = create_app(pipe.container.settings, pipe.container)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as anon:
        resp = await submit(anon)
    assert resp.status_code == 401 and resp.json()["error"]["code"] == "SESSION_REQUIRED"


@pytest.mark.parametrize(
    ("fields", "code"),
    [
        ({"job_url": JOB_URL}, "JOB_INPUT_CONFLICT"),  # JOB-03: text and URL
        ({"job_text": None}, "JOB_INPUT_CONFLICT"),  # JOB-04: neither
        ({"job_text": "x" * 120}, "VALIDATION_ERROR"),  # JOB-05
        ({"output_language": "fr"}, "VALIDATION_ERROR"),
    ],
)
async def test_synchronous_validation(
    user: AsyncClient, db: async_sessionmaker[AsyncSession], fields: dict[str, Any], code: str
) -> None:
    resp = await submit(user, **fields)
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == code
    assert await _count(db, Analysis) == 0


async def test_bad_file_rejected_before_storing(
    user: AsyncClient, db: async_sessionmaker[AsyncSession]
) -> None:
    resp = await submit(user, cv=b"MZ\x90\x00 not a cv")
    assert resp.status_code == 415
    assert await _count(db, Analysis) == 0


async def test_blocked_url_rejected_at_request_time(
    user: AsyncClient, pipe: Pipeline, db: async_sessionmaker[AsyncSession]
) -> None:
    async def block(_: str) -> None:
        raise JobUrlBlocked

    pipe.container.check_job_url = block
    resp = await submit(user, job_text=None, job_url="http://127.0.0.1/")
    assert resp.status_code == 422 and resp.json()["error"]["code"] == "JOB_URL_BLOCKED"
    assert await _count(db, Analysis) == 0


# ---------------------------------------------------------------- workflow


async def test_wf_01_full_analysis_queues_generation_1(
    user: AsyncClient, pipe: Pipeline, db: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    started: list[uuid.UUID] = []
    real = pipe.runtime.runner.enqueue

    async def spy(kind: Any, run_id: uuid.UUID) -> None:
        if kind == "generation":
            started.append(run_id)
        await real(kind, run_id)

    monkeypatch.setattr(pipe.runtime.runner, "enqueue", spy)
    body = await run(user, pipe)
    assert body["status"] == "completed"
    async with db() as s:
        gens = (await s.scalars(select(Generation))).all()
        calls = (await s.scalars(select(LlmCall))).all()
    assert [(g.attempt_no, g.status) for g in gens] == [(1, "completed")]  # generation 1 ran (GEN-01)
    assert body["result"]["generation_ids"] == [str(gens[0].id)]
    assert started == [gens[0].id]  # LG-02: mode=full hands attempt 1 to the queue
    assert {c.prompt_id for c in calls} >= {
        "cv_structure",
        "job_structure",
        "match_evidence",
        "recruiter_assessment",
    }
    assert all(c.analysis_id == uuid.UUID(body["id"]) for c in calls)  # llm_calls linked to the run


async def test_wf_02_restart_resumes_from_checkpoint(
    user: AsyncClient, pipe: Pipeline, db: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    real = analyses_service.set_stage
    matching_calls = {"n": 0}
    at_verify = asyncio.Event()

    async def stop_at_verify(s: AsyncSession, analysis_id: uuid.UUID, stage: Any) -> bool:
        ok = await real(s, analysis_id, stage)
        if stage == "matching":
            matching_calls["n"] += 1
            if matching_calls["n"] == 4:  # index, retrieve, match_evidence done; verify_evidence starts
                await s.commit()
                at_verify.set()
                await asyncio.Event().wait()  # hangs until the process "dies"
        return ok

    monkeypatch.setattr(analyses_service, "set_stage", stop_at_verify)
    resp = await submit(user)
    aid = uuid.UUID(resp.json()["analysis_id"])
    await asyncio.wait_for(at_verify.wait(), 10)
    await pipe.runtime.runner.aclose()  # the backend is killed mid-run
    async with db() as s:
        row = await s.get(Analysis, aid)
    assert row is not None and (row.status, row.stage, row.error_code) == ("running", "matching", None)
    llm_before = list(pipe.provider.calls)
    monkeypatch.setattr(analyses_service, "set_stage", real)

    pipe.start()  # restart within 30 minutes: new graph, runner and client on the same database
    assert await pipe.runtime.resume_pending() == 1
    await pipe.drain()
    body = (await user.get(f"/api/v1/analyses/{aid}")).json()
    assert body["status"] == "completed"
    for prompt in ("cv_structure", "job_structure", "match_evidence"):
        assert pipe.provider.calls.count(prompt) == llm_before.count(prompt) == 1  # not repeated
    assert pipe.provider.calls.count("recruiter_assessment") == 1


async def test_wf_02_stale_run_marked_interrupted(
    user: AsyncClient, pipe: Pipeline, db: async_sessionmaker[AsyncSession]
) -> None:
    pipe.container.queue = NullQueue()
    aid = uuid.UUID((await submit(user)).json()["analysis_id"])
    async with db() as s, s.begin():
        await s.execute(
            update(Analysis)
            .where(Analysis.id == aid)
            .values(status="running", updated_at=datetime.now(UTC) - timedelta(minutes=31))
        )
    assert await pipe.runtime.resume_pending() == 0
    body = (await user.get(f"/api/v1/analyses/{aid}")).json()
    assert body["status"] == "failed"
    assert body["error"]["code"] == "INTERRUPTED" and body["error"]["message"]


async def test_wf_03_concurrency_limit(
    user: AsyncClient, pipe: Pipeline, db: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    pipe.start(worker_concurrency=2)
    real = analyses_service.set_stage

    async def slow(db: AsyncSession, analysis_id: uuid.UUID, stage: Any) -> bool:
        await asyncio.sleep(0.02)
        return await real(db, analysis_id, stage)

    monkeypatch.setattr(analyses_service, "set_stage", slow)
    for _ in range(5):
        assert (await submit(user, mode="analysis_only")).status_code == 202
    await asyncio.sleep(0.05)
    async with db() as s:
        statuses = (await s.scalars(select(Analysis.status))).all()
    assert statuses.count("queued") >= 3 and pipe.runtime.runner.active == 2  # others wait in queued
    await pipe.drain()
    assert pipe.runtime.runner.peak == 2
    assert await _count(db, Analysis, Analysis.status == "completed") == 5


async def test_wf_04_provider_failure_mid_pipeline(
    user: AsyncClient, pipe: Pipeline, db: async_sessionmaker[AsyncSession]
) -> None:
    pipe.ai.fail_transient["match_evidence"] = 9  # a real outage: longer than every retry
    body = await run(user, pipe)
    assert body["status"] == "failed" and body["stage"] == "matching"
    assert body["error"]["code"] == "AI_UNAVAILABLE"
    # 3 node attempts (graph RetryPolicy, spec 02 §3.4) x 3 client tries
    assert pipe.provider.calls.count("match_evidence") == 9
    async with db() as s:
        doc = (await s.scalars(select(CvDocument))).one()
        posting = (await s.scalars(select(JobPosting))).one()
    assert doc.profile is not None and doc.extracted_text  # earlier stage results kept
    assert posting.profile is not None
    retry = await run(user, pipe)  # the user can simply run it again
    assert retry["status"] == "completed"


async def test_wf_06_analysis_only_mode(
    user: AsyncClient, pipe: Pipeline, db: async_sessionmaker[AsyncSession]
) -> None:
    body = await run(user, pipe, mode="analysis_only")
    assert body["status"] == "completed"
    assert body["result"]["generation_ids"] == []
    assert await _count(db, Generation) == 0  # all 3 attempts still available


@pytest.mark.parametrize("mode", ["rewrite_only", "FULL", "analysis-only"])
async def test_wf_08_invalid_mode(user: AsyncClient, db: async_sessionmaker[AsyncSession], mode: str) -> None:
    resp = await submit(user, mode=mode)
    assert resp.status_code == 400 and resp.json()["error"]["code"] == "VALIDATION_ERROR"
    assert await _count(db, Analysis) == 0


async def test_blank_mode_means_default(
    user: AsyncClient, pipe: Pipeline, db: async_sessionmaker[AsyncSession]
) -> None:
    pipe.container.queue = NullQueue()
    assert (await submit(user, mode="")).status_code == 202  # blank form fields count as omitted
    async with db() as s:
        assert (await s.scalars(select(Analysis.mode))).one() == "full"


# ---------------------------------------------------------------- job URL end to end


async def test_job_02_url_job_read_and_source_url_stored(
    user: AsyncClient, pipe: Pipeline, db: async_sessionmaker[AsyncSession]
) -> None:
    body = await run(user, pipe, job_text=None, job_url=JOB_URL)
    assert body["status"] == "completed"
    async with db() as s:
        posting = (await s.scalars(select(JobPosting))).one()
    assert (posting.source_type, posting.source_url) == ("url", JOB_URL)
    assert posting.raw_text == jobs.JOB_AI_ENGINEER.strip() and posting.profile is not None


@pytest.mark.parametrize(
    ("error", "code"), [(JobUrlUnreadable, "JOB_URL_UNREADABLE"), (JobUrlBlocked, "JOB_URL_BLOCKED")]
)
async def test_job_07_lg_03_unreadable_or_blocked_url_fails_run(
    user: AsyncClient, pipe: Pipeline, error: type[Exception], code: str
) -> None:
    async def fetch(_: str) -> FetchedJob:
        raise error

    pipe.fetch_job = fetch
    body = await run(user, pipe, job_text=None, job_url=JOB_URL)
    assert (body["status"], body["error"]["code"]) == ("failed", code)
    assert "job_structure" not in pipe.provider.calls and "embed" not in pipe.provider.calls


# ---------------------------------------------------------------- graph


EXPECTED_EDGES = {
    ("__start__", "validate_cv_text"),
    ("validate_cv_text", "structure_cv"),
    ("validate_cv_text", "fail"),
    ("structure_cv", "load_job"),
    ("structure_cv", "fail"),
    ("load_job", "structure_job"),
    ("load_job", "fail"),
    ("structure_job", "index_cv_chunks"),
    ("structure_job", "fail"),
    ("index_cv_chunks", "retrieve_evidence"),
    ("retrieve_evidence", "match_evidence"),
    ("match_evidence", "verify_evidence"),
    ("verify_evidence", "recheck_borderline"),
    ("recheck_borderline", "score"),
    ("score", "assess"),
    ("assess", "finalize"),
    ("finalize", "start_generation"),
    ("finalize", "__end__"),
    ("start_generation", "__end__"),
    ("fail", "__end__"),
}


def test_lg_01_graph_matches_spec(pipe: Pipeline) -> None:
    drawn = pipe.runtime.analysis_graph.get_graph()
    edges = {(e.source, e.target) for e in drawn.edges}
    assert edges == EXPECTED_EDGES
    nodes = set(drawn.nodes)
    reachable, todo = {"__start__"}, ["__start__"]
    while todo:
        here = todo.pop()
        for a, b in edges:
            if a == here and b not in reachable:
                reachable.add(b)
                todo.append(b)
    assert reachable == nodes  # no unreachable nodes
    mermaid = drawn.draw_mermaid()
    assert "validate_cv_text" in mermaid and "start_generation" in mermaid


async def test_lg_03_not_a_cv_stops_early(user: AsyncClient, pipe: Pipeline) -> None:
    pipe.ai.is_cv = False
    body = await run(user, pipe)
    assert (body["status"], body["error"]["code"], body["stage"]) == ("failed", "NOT_A_CV", "extracting_cv")
    assert pipe.provider.calls == ["cv_structure"]


async def test_lg_03_not_a_job_description_stops_early(user: AsyncClient, pipe: Pipeline) -> None:
    pipe.ai.is_job = False
    body = await run(user, pipe)
    assert (body["status"], body["error"]["code"]) == ("failed", "NOT_A_JOB_DESCRIPTION")
    assert pipe.provider.calls == ["cv_structure", "job_structure"]


async def test_cv_without_text_fails_with_cv_text_empty(user: AsyncClient, pipe: Pipeline) -> None:
    body = await run(user, pipe, cv=builders.scanned_pdf())  # no text layer; fake OCR returns nothing
    assert (body["status"], body["error"]["code"]) == ("failed", "CV_TEXT_EMPTY")
    assert pipe.provider.calls == ["ocr_pdf"]


async def test_lg_06_recursion_limit_guard(user: AsyncClient, pipe: Pipeline) -> None:
    pipe.start(graph_recursion_limit=10)  # the full path needs more steps than this
    body = await run(user, pipe)
    assert (body["status"], body["error"]["code"]) == ("failed", "INTERNAL_ERROR")
    assert pipe.runtime.runner.active == 0  # worker freed


async def test_lg_07_transient_node_error_retried(
    user: AsyncClient, pipe: Pipeline, monkeypatch: pytest.MonkeyPatch
) -> None:
    real, failures = vectors.retrieve, {"left": 2}

    async def flaky(*args: Any, **kw: Any) -> Any:
        if failures["left"]:
            failures["left"] -= 1
            raise TransientProviderError("503")
        return await real(*args, **kw)

    monkeypatch.setattr(vectors, "retrieve", flaky)
    body = await run(user, pipe)
    assert body["status"] == "completed" and failures["left"] == 0


async def test_lg_07_overload_burst_outlasted_by_node_retry(user: AsyncClient, pipe: Pipeline) -> None:
    """Golden eval (T23): a 503 burst longer than the client's own retries failed the analysis; the
    graph now re-runs the step (ProviderBusy is transient), so a short burst completes."""
    pipe.ai.fail_transient["match_evidence"] = 3  # exhausts one client call (1 + 2 retries)
    body = await run(user, pipe)
    assert body["status"] == "completed"
    assert pipe.provider.calls.count("match_evidence") == 4


async def test_lg_07_validation_errors_are_not_retried(
    user: AsyncClient, pipe: Pipeline, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = {"n": 0}

    async def invalid(*args: Any, **kw: Any) -> Any:
        calls["n"] += 1
        raise ValidationFailed

    monkeypatch.setattr(vectors, "retrieve", invalid)
    body = await run(user, pipe)
    assert (body["status"], body["error"]["code"], calls["n"]) == ("failed", "VALIDATION_ERROR", 1)


def test_lg_07_retry_classifier() -> None:
    assert (
        is_transient(TransientProviderError())
        and is_transient(TimeoutError())
        and is_transient(ConnectionError())
    )
    assert not is_transient(ValidationFailed()) and not is_transient(ValueError())
    assert is_transient(ProviderBusy()) and not is_transient(AiUnavailable())  # permanent 4xx stays final


async def test_lg_08_checkpoint_isolation_and_deletion(pipe: Pipeline, user: AsyncClient) -> None:
    other = await new_client(pipe.container)
    try:
        a = await run(user, pipe, mode="analysis_only")
        b = await run(other, pipe, mode="analysis_only")
        saver = pipe.checkpoints.saver
        for body, client in ((a, user), (b, other)):
            tup = await saver.aget_tuple({"configurable": {"thread_id": body["id"]}})
            assert tup is not None  # thread_id = analysis id
            assert tup.checkpoint["channel_values"]["analysis_id"] == body["id"]
            assert (await client.get(f"/api/v1/analyses/{body['id']}")).status_code == 200
        assert (await other.get(f"/api/v1/analyses/{a['id']}")).status_code == 404
        assert (await other.delete("/api/v1/session", headers=CSRF)).status_code == 204
        assert (
            await saver.aget_tuple({"configurable": {"thread_id": b["id"]}}) is None
        )  # deleted with the session
        assert await saver.aget_tuple({"configurable": {"thread_id": a["id"]}}) is not None
    finally:
        await other.aclose()


async def test_deleted_session_mid_run_stops_quietly(
    user: AsyncClient, pipe: Pipeline, db: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    real = analyses_service.set_stage

    async def delete_then_continue(s: AsyncSession, analysis_id: uuid.UUID, stage: Any) -> bool:
        if stage == "reading_job":
            async with db() as other, other.begin():
                await other.execute(SessionRow.__table__.delete())
        return await real(s, analysis_id, stage)

    monkeypatch.setattr(analyses_service, "set_stage", delete_then_continue)
    aid = (await submit(user)).json()["analysis_id"]
    await pipe.drain()
    assert await _count(db, Analysis) == 0
    assert await pipe.checkpoints.saver.aget_tuple({"configurable": {"thread_id": aid}}) is None


def test_graph_builds_without_database() -> None:
    deps = AnalysisDeps(db=None, store=None, llm=None, settings=make_settings(), start_generation=None)  # type: ignore[arg-type]
    assert "assess" in build_analysis_graph(deps).compile().get_graph().nodes
    assert graph_module.STAGE_OF["finalize"] == "writing_report"


async def test_app_startup_builds_runtime_and_resumes(db_url: str, tmp_path: Any) -> None:
    """The real lifespan: container, checkpointer, runner; a stale run is failed at startup."""
    settings = make_settings(database_url=db_url, local_storage_dir=tmp_path)
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        container: Container = app.state.container
        assert container.llm is not None and container.llm.provider.model_name("fast") == "fake-fast"
        assert container.queue.__class__.__name__ == "InProcessRunner"
        async with container.db() as s, s.begin():
            session = SessionRow(
                token_hash=uuid.uuid4().bytes * 2, expires_at=datetime.now(UTC) + timedelta(hours=1)
            )
            s.add(session)
            await s.flush()
            doc = CvDocument(
                session_id=session.id,
                file_kind="pdf",
                size_bytes=1,
                sha256=b"x",
                storage_key=f"{session.id}/k.pdf",
            )
            s.add(doc)
            await s.flush()
            old = Analysis(
                session_id=session.id,
                cv_document_id=doc.id,
                job_url=JOB_URL,
                status="running",
                prompt_version="p",
                hr_rules_version="h",
                updated_at=datetime.now(UTC) - timedelta(hours=1),
            )
            s.add(old)
        await container.delete_threads([str(uuid.uuid4())])  # wired to the real checkpointer
    app2 = create_app(settings)
    async with app2.router.lifespan_context(app2):
        async with app2.state.container.db() as s:
            row = await s.get(Analysis, old.id)
        assert row is not None and (row.status, row.error_code) == ("failed", "INTERRUPTED")
        async with app2.state.container.db() as s, s.begin():
            await s.execute(SessionRow.__table__.delete())
