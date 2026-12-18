"""Analysis graph (spec 02 §3.2). Nodes are thin: they load inputs, call one service, save output.

Early exits (not a CV, unreadable/blocked job URL, not a job description) are expected outcomes:
the node stores `error_code` and the graph routes to `fail`. Anything else raises and the run
is failed by `app.graph.runtime`. Every node first records its stage (polling, resume heartbeat).
"""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any, Literal, Protocol, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import RetryPolicy
from sqlalchemy import exc as sa_exc
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.errors import (
    AiUnavailable,
    AppError,
    CvTextEmpty,
    JobUrlBlocked,
    JobUrlUnreadable,
    NotACv,
    NotAJobDescription,
    ProviderBusy,
    QuotaExhausted,
)
from app.core.logging import get_logger
from app.db.models import Analysis, AnalysisStage, CvDocument, JobPosting
from app.schemas.ai import CandidateProfile, EvidenceSet, JobProfile, MatchResult, RecruiterAssessment
from app.services import analyses, analysis, guard, structuring, vectors
from app.services.ingest import extract_cv
from app.services.ingest.extract import numbered
from app.services.ingest.validate import ValidatedFile
from app.services.jobs import FetchedJob, fetch_job_text
from app.services.llm.client import LLMClient, TransientProviderError
from app.services.storage import FileStore
from app.services.structuring import resolve_output_language
from app.services.vectors import ChunkHit

log = get_logger(__name__)

NodeName = Literal[
    "validate_cv_text",
    "structure_cv",
    "load_job",
    "structure_job",
    "index_cv_chunks",
    "retrieve_evidence",
    "match_evidence",
    "verify_evidence",
    "recheck_borderline",
    "score",
    "assess",
    "finalize",
    "start_generation",
    "fail",
]

STAGE_OF: dict[NodeName, AnalysisStage] = {
    "validate_cv_text": "extracting_cv",
    "structure_cv": "extracting_cv",
    "load_job": "reading_job",
    "structure_job": "reading_job",
    "index_cv_chunks": "matching",
    "retrieve_evidence": "matching",
    "match_evidence": "matching",
    "verify_evidence": "matching",
    "recheck_borderline": "matching",
    "score": "matching",
    "assess": "writing_report",
    "finalize": "writing_report",
}


class AnalysisState(TypedDict, total=False):
    analysis_id: str
    session_id: str
    cv_document_id: str
    job_posting_id: str
    mode: Literal["full", "analysis_only"]
    output_language: str
    cv_lines: list[str]
    cv_text_numbered: str
    candidate: CandidateProfile
    job_text: str
    job: JobProfile
    retrieved: dict[str, list[ChunkHit]]
    evidence: EvidenceSet
    match: MatchResult
    assessment: RecruiterAssessment
    retrieval_degraded: bool
    error_code: str | None


class RunGone(Exception):  # noqa: N818 - a signal, not an error: the analysis was deleted mid-run
    """The analysis row no longer exists (session deleted while running)."""


def is_transient(exc: BaseException) -> bool:
    """Node retry policy (LG-07): provider hiccups and dropped DB connections, never domain errors."""
    if isinstance(exc, ProviderBusy):
        return True  # the client already retried; a later node attempt can outlast the burst
    if isinstance(exc, AppError):
        return False
    return isinstance(exc, TransientProviderError | TimeoutError | ConnectionError | sa_exc.OperationalError)


def _today() -> date:
    return datetime.now(UTC).date()


@dataclass(frozen=True)
class AnalysisDeps:
    db: async_sessionmaker[AsyncSession]
    store: FileStore
    llm: LLMClient
    settings: Settings
    start_generation: Callable[[uuid.UUID], Awaitable[None]]
    fetch_job: Callable[[str], Awaitable[FetchedJob]] = fetch_job_text
    today: Callable[[], date] = _today
    retry: RetryPolicy = field(
        default_factory=lambda: RetryPolicy(
            max_attempts=3, initial_interval=5.0, retry_on=is_transient
        )  # ~5 s, ~10 s
    )


Update = dict[str, Any]


class Node(Protocol):
    async def __call__(self, state: AnalysisState) -> Update: ...


def _uuid(state: AnalysisState, key: Literal["analysis_id", "cv_document_id", "job_posting_id"]) -> uuid.UUID:
    return uuid.UUID(state[key])


def build_analysis_graph(deps: AnalysisDeps) -> StateGraph[AnalysisState]:  # noqa: PLR0915 - one place lists every node
    async def enter(state: AnalysisState, node: NodeName) -> None:
        stage = STAGE_OF.get(node)
        if stage is None:
            return
        async with deps.db() as db, db.begin():
            if not await analyses.set_stage(db, _uuid(state, "analysis_id"), stage):
                raise RunGone

    def staged(node: NodeName, fn: Node) -> Node:
        async def run(state: AnalysisState) -> Update:
            await enter(state, node)
            return await fn(state)

        run.__name__ = node
        return run

    async def validate_cv_text(state: AnalysisState) -> Update:
        async with deps.db() as db:
            doc = await db.get(CvDocument, _uuid(state, "cv_document_id"))
        if doc is None:
            raise RunGone
        data = await deps.store.get(doc.storage_key)
        try:
            cv = await extract_cv(ValidatedFile(doc.file_kind, data, doc.page_count), ocr=deps.llm.ocr_pdf)  # type: ignore[arg-type]
        except CvTextEmpty:
            return {"error_code": CvTextEmpty.code}
        lines = guard.neutralize_lines(
            cv.lines, where="cv"
        )  # INJ-01: hidden instructions never reach a model
        async with deps.db() as db, db.begin():
            await analyses.save_cv_text(
                db, doc.id, text="\n".join(lines), language=cv.language, used_ocr=cv.used_ocr
            )
        return {"cv_lines": lines, "cv_text_numbered": numbered(lines)}

    async def structure_cv(state: AnalysisState) -> Update:
        try:
            candidate = await analysis.structure_cv(deps.llm, state["cv_text_numbered"])
        except NotACv:
            return {"error_code": NotACv.code}
        candidate = structuring.clean_candidate(candidate, state["cv_lines"])
        async with deps.db() as db, db.begin():
            await analyses.save_candidate(db, _uuid(state, "cv_document_id"), candidate)
        return {"candidate": candidate}

    async def load_job(state: AnalysisState) -> Update:
        if state.get("job_posting_id"):
            async with deps.db() as db:
                posting = await db.get(JobPosting, _uuid(state, "job_posting_id"))
            if posting is None:
                raise RunGone
            return {"job_text": posting.raw_text}
        async with deps.db() as db:
            row = await db.get(Analysis, _uuid(state, "analysis_id"))
        if row is None or not row.job_url:
            raise RunGone
        try:
            fetched = await deps.fetch_job(row.job_url)
        except (JobUrlBlocked, JobUrlUnreadable) as exc:
            return {"error_code": exc.code}
        async with deps.db() as db, db.begin():
            row = await db.get(Analysis, _uuid(state, "analysis_id"))
            if row is None:
                raise RunGone
            posting = await analyses.add_url_posting(db, row, row.job_url or "", fetched.text)
        return {"job_text": fetched.text, "job_posting_id": str(posting.id)}

    async def structure_job(state: AnalysisState) -> Update:
        try:
            job = await analysis.structure_job(
                deps.llm, guard.neutralize_text(state["job_text"], where="job")
            )
        except NotAJobDescription:
            return {"error_code": NotAJobDescription.code}
        async with deps.db() as db, db.begin():
            await analyses.save_job(db, _uuid(state, "job_posting_id"), job)
        return {"job": job}

    async def index_cv_chunks(state: AnalysisState) -> Update:
        chunks = vectors.chunk_profile(state["candidate"], state["cv_lines"])
        try:
            async with deps.db() as db, db.begin():
                await vectors.index_chunks(
                    db,
                    deps.llm,
                    session_id=uuid.UUID(state["session_id"]),
                    cv_document_id=_uuid(state, "cv_document_id"),
                    chunks=chunks,
                    model=deps.llm.provider.model_name("embed"),
                )
        except (AiUnavailable, QuotaExhausted):  # VEC-08: also the embedding model's own daily quota
            return degraded("index")
        return {"retrieval_degraded": False}

    def degraded(step: str) -> Update:
        # VEC-08: retrieval is only a hint; matching still sees the whole numbered CV.
        log.warning("retrieval_degraded", step=step)
        return {"retrieved": {}, "retrieval_degraded": True}

    async def retrieve_evidence(state: AnalysisState) -> Update:
        if state.get("retrieval_degraded"):
            return {"retrieved": {}}
        try:
            return await _retrieve(state)
        except (AiUnavailable, QuotaExhausted):  # VEC-08: also the embedding model's own daily quota
            return degraded("retrieve")

    async def _retrieve(state: AnalysisState) -> Update:
        async with deps.db() as db:
            retrieved = await vectors.retrieve(
                db,
                deps.llm,
                cv_document_id=_uuid(state, "cv_document_id"),
                requirements=state["job"].requirements,
                top_k=deps.settings.retrieval_top_k,
                dim=deps.settings.embed_dim,
            )
            await db.commit()  # keep the requirement embeddings in the cache
        return {"retrieved": retrieved}

    async def match_evidence(state: AnalysisState) -> Update:
        evidence = await analysis.match_evidence(
            deps.llm, numbered_text=state["cv_text_numbered"], job=state["job"], retrieved=state["retrieved"]
        )
        return {"evidence": evidence}

    async def verify_evidence(state: AnalysisState) -> Update:
        match = analysis.verify_and_score(
            job=state["job"],
            candidate=state["candidate"],
            evidence=state["evidence"],
            lines=state["cv_lines"],
            retrieved=state["retrieved"],
            today=deps.today(),
        )
        return {"match": match}

    async def recheck_borderline(state: AnalysisState) -> Update:
        match = await analysis.recheck_borderline(
            deps.llm,
            match=state["match"],
            job=state["job"],
            candidate=state["candidate"],
            numbered_text=state["cv_text_numbered"],
            lines=state["cv_lines"],
            retrieved=state["retrieved"],
        )
        return {"match": match}

    async def score(state: AnalysisState) -> Update:
        return {"match": analysis.rescore(state["job"], state["match"])}

    async def assess(state: AnalysisState) -> Update:
        lang = resolve_output_language(state["output_language"], state["candidate"].language)
        assessment = await analysis.assess(deps.llm, match=state["match"], job=state["job"], lang=lang)
        return {"assessment": assessment}

    async def finalize(state: AnalysisState) -> Update:
        async with deps.db() as db, db.begin():
            await analyses.complete(db, _uuid(state, "analysis_id"), state["match"], state["assessment"])
        return {}

    async def start_generation(state: AnalysisState) -> Update:
        async with deps.db() as db, db.begin():
            row = await db.scalar(select(Analysis).where(Analysis.id == _uuid(state, "analysis_id")))
            if row is None:
                raise RunGone
            gen = await analyses.queue_first_generation(db, row)
        if gen is not None:
            await deps.start_generation(gen.id)
        return {}

    async def fail(state: AnalysisState) -> Update:
        async with deps.db() as db, db.begin():
            await analyses.mark_failed(
                db, _uuid(state, "analysis_id"), state.get("error_code") or "INTERNAL_ERROR"
            )
        return {}

    nodes: dict[NodeName, Node] = {
        "validate_cv_text": validate_cv_text,
        "structure_cv": structure_cv,
        "load_job": load_job,
        "structure_job": structure_job,
        "index_cv_chunks": index_cv_chunks,
        "retrieve_evidence": retrieve_evidence,
        "match_evidence": match_evidence,
        "verify_evidence": verify_evidence,
        "recheck_borderline": recheck_borderline,
        "score": score,
        "assess": assess,
        "finalize": finalize,
        "start_generation": start_generation,
        "fail": fail,
    }
    graph = StateGraph(AnalysisState)
    for name, fn in nodes.items():
        graph.add_node(name, staged(name, fn), retry_policy=deps.retry)

    def on_error(next_node: NodeName) -> Callable[[AnalysisState], str]:
        def route(state: AnalysisState) -> str:
            return "fail" if state.get("error_code") else next_node

        return route

    graph.add_edge(START, "validate_cv_text")
    for node, nxt in (
        ("validate_cv_text", "structure_cv"),
        ("structure_cv", "load_job"),
        ("load_job", "structure_job"),
        ("structure_job", "index_cv_chunks"),
    ):
        graph.add_conditional_edges(node, on_error(nxt), [nxt, "fail"])  # type: ignore[arg-type]
    for a, b in (
        ("index_cv_chunks", "retrieve_evidence"),
        ("retrieve_evidence", "match_evidence"),
        ("match_evidence", "verify_evidence"),
        ("verify_evidence", "recheck_borderline"),
        ("recheck_borderline", "score"),
        ("score", "assess"),
        ("assess", "finalize"),
    ):
        graph.add_edge(a, b)

    def by_mode(state: AnalysisState) -> str:
        return "start_generation" if state.get("mode", "full") == "full" else END

    graph.add_conditional_edges("finalize", by_mode, ["start_generation", END])
    graph.add_edge("start_generation", END)
    graph.add_edge("fail", END)
    return graph
