"""Pipeline runtime (spec 02 §3.4): compiled graphs + checkpointer + runner, and run lifecycle.

* thread_id = run id (analysis or generation id, LG-08); `recursion_limit` from settings (LG-06).
* A run starts from its DB row or resumes from its last checkpoint (WF-02).
* Failures become `status=failed` with the domain code; anything unexpected is INTERNAL_ERROR.
* The generation graph is wired only when a renderer and an ATS evaluator are given.
"""

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.errors import GraphRecursionError, NodeCancelledError
from langgraph.graph.state import CompiledStateGraph
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.context import reset_run_ids, set_run_ids
from app.core.errors import AppError, Interrupted
from app.core.logging import get_logger
from app.db.models import Analysis, Generation
from app.graph.analysis import AnalysisDeps, AnalysisState, RunGone, build_analysis_graph
from app.graph.generation import GenerationDeps, GenerationState, build_generation_graph
from app.graph.runner import InProcessRunner, RunKind
from app.services import analyses, generations
from app.services.generation.ports import AtsEvaluator, Renderer
from app.services.jobs import FetchedJob, fetch_job_text
from app.services.llm.client import LLMClient
from app.services.storage import FileStore

log = get_logger(__name__)

Graph = CompiledStateGraph[Any, Any, Any, Any]
StartFn = Callable[[uuid.UUID], Awaitable[dict[str, Any] | None]]
FailFn = Callable[[AsyncSession, uuid.UUID, str], Awaitable[None]]


@dataclass
class Runtime:
    db: async_sessionmaker[AsyncSession]
    settings: Settings
    runner: InProcessRunner
    checkpointer: BaseCheckpointSaver[Any]
    analysis_graph: Graph
    generation_graph: Graph | None = None

    def config(self, run_id: uuid.UUID) -> RunnableConfig:
        return {
            "configurable": {"thread_id": str(run_id)},
            "recursion_limit": self.settings.graph_recursion_limit,
        }

    async def _execute(
        self,
        *,
        kind: RunKind,
        graph: Graph,
        run_id: uuid.UUID,
        start: StartFn,
        fail: FailFn,
        ids: tuple[Any, Any],
    ) -> None:
        config = self.config(run_id)
        snapshot = await graph.aget_state(config)
        initial: dict[str, Any] | None
        if snapshot.values:
            if not snapshot.next:
                return  # already finished
            initial = None  # resume after the last finished node (WF-02)
        else:
            initial = await start(run_id)
            if initial is None:
                return  # row deleted before it started
        token = set_run_ids(*ids)
        try:
            # "sync": each node's checkpoint is written before the next node starts (WF-02).
            await graph.ainvoke(initial, config, durability="sync")
        except RunGone:
            await self.checkpointer.adelete_thread(str(run_id))
        except NodeCancelledError as exc:
            # Shutdown or restart: keep the run `running`; the next process resumes it (WF-02).
            log.info("run_paused", kind=kind, run_id=str(run_id))
            raise asyncio.CancelledError from exc
        except GraphRecursionError:
            log.exception(
                "run_failed", kind=kind, run_id=str(run_id), code="INTERNAL_ERROR", reason="recursion"
            )
            await self._fail(fail, run_id, "INTERNAL_ERROR")
        except AppError as exc:
            log.warning("run_failed", kind=kind, run_id=str(run_id), code=exc.code)
            await self._fail(fail, run_id, exc.code)
        except Exception:
            log.exception("run_failed", kind=kind, run_id=str(run_id), code="INTERNAL_ERROR")
            await self._fail(fail, run_id, "INTERNAL_ERROR")
        finally:
            reset_run_ids(token)

    async def _fail(self, fail: FailFn, run_id: uuid.UUID, code: str) -> None:
        async with self.db() as db, db.begin():
            await fail(db, run_id, code)

    # ---------------------------------------------------------------- analysis

    async def run_analysis(self, analysis_id: uuid.UUID) -> None:
        await self._execute(
            kind="analysis",
            graph=self.analysis_graph,
            run_id=analysis_id,
            start=self._analysis_start,
            fail=analyses.mark_failed,
            ids=(analysis_id, None),
        )

    async def _analysis_start(self, analysis_id: uuid.UUID) -> dict[str, Any] | None:
        async with self.db() as db:
            row = await db.scalar(select(Analysis).where(Analysis.id == analysis_id))
        if row is None or (row.job_posting_id is None and not row.job_url):
            return None
        state = AnalysisState(
            analysis_id=str(row.id),
            session_id=str(row.session_id),
            cv_document_id=str(row.cv_document_id),
            job_posting_id=str(row.job_posting_id) if row.job_posting_id else "",
            mode=row.mode,  # type: ignore[typeddict-item]
            output_language=row.output_language,
            error_code=None,
        )
        return dict(state)

    # ---------------------------------------------------------------- generation

    async def run_generation(self, generation_id: uuid.UUID) -> None:
        if self.generation_graph is None:
            return
        async with self.db() as db:
            analysis_id = await db.scalar(
                select(Generation.analysis_id).where(Generation.id == generation_id)
            )
        await self._execute(
            kind="generation",
            graph=self.generation_graph,
            run_id=generation_id,
            start=self._generation_start,
            fail=generations.mark_failed,
            ids=(analysis_id, generation_id),
        )

    async def _generation_start(self, generation_id: uuid.UUID) -> dict[str, Any] | None:
        async with self.db() as db:
            exists = await db.scalar(select(Generation.id).where(Generation.id == generation_id))
        if exists is None:
            return None
        return dict(GenerationState(generation_id=str(generation_id), error_code=None))

    # ---------------------------------------------------------------- startup

    async def resume_pending(self) -> int:
        """At startup: resume recent queued/running runs; older ones fail with INTERRUPTED."""
        async with self.db() as db, db.begin():
            resumable, too_old = await analyses.pending_runs(db)
            for analysis_id in too_old:
                await analyses.mark_failed(db, analysis_id, Interrupted.code)
            gen_resumable, gen_old = await generations.pending_runs(db)
            for generation_id in gen_old:
                await generations.mark_failed(db, generation_id, Interrupted.code)
        for analysis_id in resumable:
            await self.runner.enqueue("analysis", analysis_id)
        for generation_id in gen_resumable:
            await self.runner.enqueue("generation", generation_id)
        total = len(resumable) + len(gen_resumable)
        if total or too_old or gen_old:
            log.info("runs_resumed", resumed=total, interrupted=len(too_old) + len(gen_old))
        return total


def build_runtime(
    *,
    db: async_sessionmaker[AsyncSession],
    store: FileStore,
    llm: LLMClient,
    settings: Settings,
    checkpointer: BaseCheckpointSaver[Any],
    fetch_job: Callable[[str], Awaitable[FetchedJob]] = fetch_job_text,
    renderer: Renderer | None = None,
    ats: AtsEvaluator | None = None,
    deps_overrides: dict[str, Any] | None = None,
) -> Runtime:
    runner = InProcessRunner(settings.worker_concurrency)

    async def start_generation(generation_id: uuid.UUID) -> None:
        await runner.enqueue("generation", generation_id)

    deps = AnalysisDeps(
        db=db,
        store=store,
        llm=llm,
        settings=settings,
        start_generation=start_generation,
        fetch_job=fetch_job,
        **(deps_overrides or {}),
    )
    runtime = Runtime(
        db=db,
        settings=settings,
        runner=runner,
        checkpointer=checkpointer,
        analysis_graph=build_analysis_graph(deps).compile(checkpointer=checkpointer),
    )
    runner.register("analysis", runtime.run_analysis)
    if renderer is not None and ats is not None:
        shared = {k: v for k, v in (deps_overrides or {}).items() if k in ("retry", "today")}
        gen_deps = GenerationDeps(
            db=db, store=store, llm=llm, settings=settings, renderer=renderer, ats=ats, **shared
        )
        runtime.generation_graph = build_generation_graph(gen_deps).compile(checkpointer=checkpointer)
        runner.register("generation", runtime.run_generation)
    return runtime
