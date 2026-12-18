"""Generation graph (spec 02 §3.3).

load_context → rewrite → fact_check ─(violations, repair_count = 0)→ repair → fact_check
                                   ├─(violations, repair_count = 1)→ restore_from_source → render_docx
                                   └─(passed)──────────────────────→ render_docx
render_docx → convert_pdf → count_pages ─(pages > 1, ladder left)→ apply_fit_step → render_docx
                                        └─(fits / ladder exhausted)→ roundtrip_check
roundtrip_check ─(recall < 0.98)→ fail(ROUNDTRIP_CHECK_FAILED) → END
                └→ ats_score → finalize → END

State holds validated models and storage keys, never file bytes.
"""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal, Protocol, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import RetryPolicy

from app.core.config import Settings
from app.core.errors import RoundtripCheckFailed
from app.core.logging import get_logger
from app.db.models import GenerationStage
from app.graph.analysis import RunGone, _today, is_transient
from app.schemas.ai import AtsReport, CandidateProfile, JobProfile, MatchResult, OptimizedCV, OutLang
from app.services import generations, guard
from app.services.generation import qa
from app.services.generation.fit import LAST_STEP, TWO_PAGE_REASON, layout
from app.services.generation.ports import AtsEvaluator, Renderer
from app.services.generation.restore import restore_from_source
from app.services.generation.rewrite import Previous, repair, rewrite
from app.services.generation.source import enforce_source_facts
from app.services.llm.client import LLMClient
from app.services.storage import FileStore, new_key

MIN_ROUNDTRIP_RECALL = 0.98
log = get_logger(__name__)
DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

GenNode = Literal[
    "load_context",
    "rewrite",
    "fact_check",
    "repair",
    "restore_from_source",
    "render_docx",
    "convert_pdf",
    "count_pages",
    "apply_fit_step",
    "roundtrip_check",
    "ats_score",
    "finalize",
    "fail",
]
STAGE_OF: dict[GenNode, GenerationStage] = {
    "load_context": "rewriting",
    "rewrite": "rewriting",
    "fact_check": "validating",
    "repair": "validating",
    "restore_from_source": "validating",
    "render_docx": "rendering",
    "convert_pdf": "rendering",
    "count_pages": "rendering",
    "apply_fit_step": "rendering",
    "roundtrip_check": "rendering",
    "ats_score": "scoring",
    "finalize": "scoring",
}


class GenerationState(TypedDict, total=False):
    generation_id: str
    session_id: str
    attempt_no: int
    instruction: str | None
    lang: OutLang
    profile: CandidateProfile
    lines: list[str]
    numbered_text: str
    job: JobProfile
    match: MatchResult
    previous_cv: OptimizedCV | None
    previous_qa: dict[str, Any] | None
    previous_ats: AtsReport | None
    optimized: OptimizedCV
    qa: dict[str, Any]
    qa_passed: bool
    repair_count: int
    repaired: bool
    fit_step: int
    docx_key: str
    pdf_key: str
    page_count: int
    roundtrip_recall: float
    ats: AtsReport
    error_code: str | None


Update = dict[str, Any]


class Node(Protocol):
    async def __call__(self, state: GenerationState) -> Update: ...


@dataclass(frozen=True)
class GenerationDeps:
    db: Any  # async_sessionmaker[AsyncSession]; Any keeps this module free of the SQLAlchemy generic
    store: FileStore
    llm: LLMClient
    settings: Settings
    renderer: Renderer
    ats: AtsEvaluator
    today: Callable[[], date] = _today
    retry: RetryPolicy = field(
        default_factory=lambda: RetryPolicy(
            max_attempts=3, initial_interval=5.0, retry_on=is_transient
        )  # ~5 s, ~10 s
    )


def _gid(state: GenerationState) -> uuid.UUID:
    return uuid.UUID(state["generation_id"])


def build_generation_graph(deps: GenerationDeps) -> StateGraph[GenerationState]:  # noqa: PLR0915 - one place lists every node
    def staged(node: GenNode, fn: Callable[[GenerationState], Awaitable[Update]]) -> Node:
        async def run(state: GenerationState) -> Update:
            stage = STAGE_OF.get(node)
            if stage is not None:
                async with deps.db() as db, db.begin():
                    if not await generations.set_stage(db, _gid(state), stage):
                        raise RunGone
            return await fn(state)

        run.__name__ = node
        return run

    def source(state: GenerationState) -> qa.Source:
        return qa.Source.build(state["profile"], state["lines"], state["match"], deps.today())

    def facts(cv: OptimizedCV, state: GenerationState) -> OptimizedCV:
        enforce_source_facts(cv, state["profile"], state["lang"], deps.today())  # code owns the facts
        return cv

    async def load_context(state: GenerationState) -> Update:
        async with deps.db() as db:
            ctx = await generations.load_context(db, _gid(state))
        if ctx is None:
            raise RunGone
        prev: Previous | None = ctx.previous
        return {
            "session_id": str(ctx.session_id),
            "attempt_no": ctx.attempt_no,
            "instruction": ctx.instruction,
            "lang": ctx.lang,
            "profile": ctx.profile,
            "lines": ctx.lines,
            "numbered_text": ctx.numbered_text,
            "job": ctx.job,
            "match": ctx.match,
            "previous_cv": prev.cv if prev else None,
            "previous_qa": prev.qa if prev else None,
            "previous_ats": prev.ats if prev else None,
            "repair_count": 0,
            "repaired": False,
            "fit_step": 0,
            "docx_key": new_key(ctx.session_id, "docx"),
            "pdf_key": new_key(ctx.session_id, "pdf"),
        }

    async def do_rewrite(state: GenerationState) -> Update:
        prev_cv = state.get("previous_cv")
        previous = (
            Previous(prev_cv, state.get("previous_qa"), state.get("previous_ats"))
            if prev_cv is not None
            else None
        )
        instruction, note = guard.screen_instruction(state.get("instruction"))  # INJ-03, INJ-05
        cv = await rewrite(
            deps.llm,
            profile=state["profile"],
            numbered_text=state["numbered_text"],
            job=state["job"],
            match=state["match"],
            lang=state["lang"],
            attempt_no=state["attempt_no"],
            previous=previous,
            instruction=instruction,
        )
        if note and note not in cv.change_log:
            cv.change_log = [*cv.change_log, note][-8:]
        return {"optimized": facts(cv, state)}

    async def fact_check(state: GenerationState) -> Update:
        report = qa.check(state["optimized"], source(state), state["lang"])
        log.info(  # check ids and places only, never CV text (LOG-01)
            "qa_checked",
            attempt_no=state["attempt_no"],
            repair_count=state.get("repair_count", 0),
            passed=report.passed,
            violations=[f"{v.id}@{v.where}" for v in report.violations],
        )
        return {"qa": report.as_dict(), "qa_passed": report.passed}

    async def do_repair(state: GenerationState) -> Update:
        violations = [v for v in state["qa"]["violations"] if v["blocking"]]
        cv = await repair(
            deps.llm,
            cv=state["optimized"],
            profile=state["profile"],
            numbered_text=state["numbered_text"],
            violations=violations,
        )
        return {
            "optimized": facts(cv, state),
            "repair_count": state.get("repair_count", 0) + 1,
            "repaired": True,
        }

    async def do_restore(state: GenerationState) -> Update:
        src = source(state)
        cv = restore_from_source(state["optimized"], src, state["profile"], state["lang"], deps.today())
        report = qa.check(cv, src, state["lang"])
        return {"optimized": cv, "qa": report.as_dict(), "qa_passed": report.passed, "repaired": True}

    async def render_docx(state: GenerationState) -> Update:
        docx = await deps.renderer.render_docx(state["optimized"], layout(state.get("fit_step", 0)))
        await deps.store.put(state["docx_key"], docx, DOCX_TYPE)
        return {}

    async def convert_pdf(state: GenerationState) -> Update:
        pdf = await deps.renderer.to_pdf(await deps.store.get(state["docx_key"]))
        await deps.store.put(state["pdf_key"], pdf, "application/pdf")
        return {}

    async def count_pages(state: GenerationState) -> Update:
        return {"page_count": deps.renderer.page_count(await deps.store.get(state["pdf_key"]))}

    async def apply_fit_step(state: GenerationState) -> Update:
        return {"fit_step": state.get("fit_step", 0) + 1}

    async def roundtrip_check(state: GenerationState) -> Update:
        recall = deps.renderer.roundtrip_recall(await deps.store.get(state["pdf_key"]), state["optimized"])
        if recall < MIN_ROUNDTRIP_RECALL:
            return {"roundtrip_recall": recall, "error_code": RoundtripCheckFailed.code}
        return {"roundtrip_recall": recall}

    async def ats_score(state: GenerationState) -> Update:
        report = deps.ats.evaluate(
            cv=state["optimized"],
            docx=await deps.store.get(state["docx_key"]),
            pdf=await deps.store.get(state["pdf_key"]),
            match=state["match"],
            page_count=state["page_count"],
            two_page_reason=TWO_PAGE_REASON if state["page_count"] > 1 else None,
            recall=state["roundtrip_recall"],
        )
        return {"ats": report}

    async def finalize(state: GenerationState) -> Update:
        docx = await deps.store.get(state["docx_key"])
        pdf = await deps.store.get(state["pdf_key"])
        async with deps.db() as db, db.begin():
            await generations.complete(
                db,
                _gid(state),
                cv=state["optimized"],
                qa_report=state["qa"],
                repaired=state.get("repaired", False),
                ats=state["ats"],
                page_count=state["page_count"],
                docx=generations.StoredFile(state["docx_key"], docx),
                pdf=generations.StoredFile(state["pdf_key"], pdf),
                recall=state["roundtrip_recall"],
            )
        return {}

    async def fail(state: GenerationState) -> Update:
        async with deps.db() as db, db.begin():
            await generations.mark_failed(db, _gid(state), state.get("error_code") or "INTERNAL_ERROR")
        return {}

    nodes: dict[GenNode, Callable[[GenerationState], Awaitable[Update]]] = {
        "load_context": load_context,
        "rewrite": do_rewrite,
        "fact_check": fact_check,
        "repair": do_repair,
        "restore_from_source": do_restore,
        "render_docx": render_docx,
        "convert_pdf": convert_pdf,
        "count_pages": count_pages,
        "apply_fit_step": apply_fit_step,
        "roundtrip_check": roundtrip_check,
        "ats_score": ats_score,
        "finalize": finalize,
        "fail": fail,
    }
    graph = StateGraph(GenerationState)
    for name, fn in nodes.items():
        graph.add_node(name, staged(name, fn), retry_policy=deps.retry)

    def after_check(state: GenerationState) -> str:
        if not state["qa"].get("needs_repair"):
            return "render_docx"
        if state.get("repair_count", 0) == 0:
            return "repair"  # one repair for blocking violations or a language/direction problem
        return "render_docx" if state.get("qa_passed") else "restore_from_source"

    def after_count(state: GenerationState) -> str:
        if state["page_count"] > 1 and state.get("fit_step", 0) < LAST_STEP:
            return "apply_fit_step"
        return "roundtrip_check"

    def after_roundtrip(state: GenerationState) -> str:
        return "fail" if state.get("error_code") else "ats_score"

    graph.add_edge(START, "load_context")
    graph.add_edge("load_context", "rewrite")
    graph.add_edge("rewrite", "fact_check")
    graph.add_conditional_edges("fact_check", after_check, ["render_docx", "repair", "restore_from_source"])
    graph.add_edge("repair", "fact_check")
    graph.add_edge("restore_from_source", "render_docx")
    graph.add_edge("render_docx", "convert_pdf")
    graph.add_edge("convert_pdf", "count_pages")
    graph.add_conditional_edges("count_pages", after_count, ["apply_fit_step", "roundtrip_check"])
    graph.add_edge("apply_fit_step", "render_docx")
    graph.add_conditional_edges("roundtrip_check", after_roundtrip, ["fail", "ats_score"])
    graph.add_edge("ats_score", "finalize")
    graph.add_edge("finalize", END)
    graph.add_edge("fail", END)
    return graph
