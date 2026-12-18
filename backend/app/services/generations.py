"""Generation rows: the 3-attempt rules, context loading, results (spec 02 §2.2, 06 §8, FR-4).

* Only `completed` generations count as attempts (FR-4.8). A failed attempt is replaced by the
  retry, which gets the same attempt number (GEN-06).
* One active generation per analysis and one selected generation are also enforced by
  partial unique indexes in the database; the analysis row lock makes the checks race-free.
"""

import hashlib
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import (
    AnalysisNotReady,
    AttemptsExhausted,
    ExportNotReady,
    GenerationInProgress,
    NotFound,
)
from app.db.models import Analysis, CvDocument, Export, Generation, GenerationStage, JobPosting
from app.schemas.ai import AtsReport, CandidateProfile, JobProfile, MatchResult, OptimizedCV, OutLang
from app.services.analyses import MAX_ATTEMPTS, RESUME_WINDOW
from app.services.generation.rewrite import Previous
from app.services.ingest.extract import numbered
from app.services.structuring import resolve_output_language


@dataclass(frozen=True)
class NewAttempt:
    generation: Generation
    replaced_ids: list[uuid.UUID]  # failed attempts removed by this retry (their checkpoints too)


async def create_attempt(
    db: AsyncSession, *, analysis_id: uuid.UUID, session_id: uuid.UUID, instruction: str | None
) -> NewAttempt:
    analysis = await db.scalar(
        select(Analysis)
        .where(Analysis.id == analysis_id, Analysis.session_id == session_id)
        .with_for_update()
    )
    if analysis is None:
        raise NotFound
    if analysis.status != "completed":
        raise AnalysisNotReady
    rows = (await db.scalars(select(Generation).where(Generation.analysis_id == analysis_id))).all()
    if any(g.status in ("queued", "running") for g in rows):
        raise GenerationInProgress
    completed = sorted((g for g in rows if g.status == "completed"), key=lambda g: g.attempt_no)
    if len(completed) >= MAX_ATTEMPTS:
        raise AttemptsExhausted
    attempt_no = len(completed) + 1
    replaced = [g.id for g in rows if g.status == "failed"]
    if replaced:
        await db.execute(delete(Generation).where(Generation.id.in_(replaced)))
    gen = Generation(
        analysis_id=analysis.id,
        session_id=session_id,
        attempt_no=attempt_no,
        parent_id=completed[-1].id if completed else None,
        user_instruction=instruction,
        status="queued",
        model_quality=analysis.model_quality,
        prompt_version=analysis.prompt_version,
        hr_rules_version=analysis.hr_rules_version,
    )
    db.add(gen)
    await db.flush()
    return NewAttempt(gen, replaced)


async def get_for_session(
    db: AsyncSession, generation_id: uuid.UUID, session_id: uuid.UUID
) -> Generation | None:
    return await db.scalar(
        select(Generation).where(Generation.id == generation_id, Generation.session_id == session_id)
    )


async def list_for_analysis(db: AsyncSession, analysis_id: uuid.UUID) -> list[Generation]:
    rows = await db.scalars(
        select(Generation).where(Generation.analysis_id == analysis_id).order_by(Generation.attempt_no)
    )
    return list(rows)


async def select_generation(db: AsyncSession, gen: Generation) -> None:
    if gen.status != "completed":
        raise ExportNotReady
    await db.execute(
        update(Generation)
        .where(Generation.analysis_id == gen.analysis_id, Generation.id != gen.id)
        .values(is_selected=False)
    )
    await db.flush()  # the partial unique index needs the others cleared first
    await db.execute(update(Generation).where(Generation.id == gen.id).values(is_selected=True))


async def exports(db: AsyncSession, generation_id: uuid.UUID) -> dict[str, Export]:
    rows = await db.scalars(select(Export).where(Export.generation_id == generation_id))
    return {e.format: e for e in rows}


async def set_stage(db: AsyncSession, generation_id: uuid.UUID, stage: GenerationStage) -> bool:
    result = await db.execute(
        update(Generation)
        .where(Generation.id == generation_id, Generation.status.in_(("queued", "running")))
        .values(status="running", stage=stage, updated_at=func.now())
    )
    return bool(result.rowcount)  # type: ignore[attr-defined]


async def mark_failed(db: AsyncSession, generation_id: uuid.UUID, code: str) -> None:
    await db.execute(
        update(Generation)
        .where(Generation.id == generation_id, Generation.status != "completed")
        .values(status="failed", error_code=code, updated_at=func.now())
    )


@dataclass(frozen=True)
class Context:
    generation_id: uuid.UUID
    analysis_id: uuid.UUID
    session_id: uuid.UUID
    attempt_no: int
    instruction: str | None
    profile: CandidateProfile
    lines: list[str]
    numbered_text: str
    job: JobProfile
    match: MatchResult
    lang: OutLang
    previous: Previous | None


async def load_context(db: AsyncSession, generation_id: uuid.UUID) -> Context | None:
    gen = await db.get(Generation, generation_id)
    if gen is None:
        return None
    analysis = await db.get(Analysis, gen.analysis_id)
    if analysis is None or analysis.match_result is None or analysis.job_posting_id is None:
        return None
    doc = await db.get(CvDocument, analysis.cv_document_id)
    posting = await db.get(JobPosting, analysis.job_posting_id)
    if doc is None or doc.profile is None or posting is None or posting.profile is None:
        return None
    profile = CandidateProfile.model_validate(doc.profile)
    lines = (doc.extracted_text or "").split("\n")
    previous = None
    if gen.parent_id is not None:
        parent = await db.get(Generation, gen.parent_id)
        if parent is not None and parent.optimized_cv is not None:
            previous = Previous(
                cv=OptimizedCV.model_validate(parent.optimized_cv),
                qa=parent.qa_report,
                ats=AtsReport.model_validate(parent.ats_report) if parent.ats_report else None,
            )
    return Context(
        generation_id=gen.id,
        analysis_id=analysis.id,
        session_id=gen.session_id,
        attempt_no=gen.attempt_no,
        instruction=gen.user_instruction,
        profile=profile,
        lines=lines,
        numbered_text=numbered(lines),
        job=JobProfile.model_validate(posting.profile),
        match=MatchResult.model_validate(analysis.match_result),
        lang=resolve_output_language(analysis.output_language, profile.language),
        previous=previous,
    )


@dataclass(frozen=True)
class StoredFile:
    key: str
    data: bytes


async def complete(
    db: AsyncSession,
    generation_id: uuid.UUID,
    *,
    cv: OptimizedCV,
    qa_report: dict[str, object],
    repaired: bool,
    ats: AtsReport,
    page_count: int,
    docx: StoredFile,
    pdf: StoredFile,
    recall: float,
) -> None:
    gen = await db.get(Generation, generation_id)
    if gen is None:
        return
    await db.execute(delete(Export).where(Export.generation_id == generation_id))  # idempotent on resume
    for fmt, f in (("docx", docx), ("pdf", pdf)):
        db.add(
            Export(
                generation_id=generation_id,
                session_id=gen.session_id,
                format=fmt,
                storage_key=f.key,
                size_bytes=len(f.data),
                sha256=hashlib.sha256(f.data).digest(),
                roundtrip_recall=round(recall, 4) if fmt == "pdf" else None,
            )
        )
    await db.execute(
        update(Generation)
        .where(Generation.id == generation_id)
        .values(
            status="completed",
            stage="done",
            error_code=None,
            optimized_cv=cv.model_dump(mode="json"),
            qa_report=qa_report,
            repaired=repaired,
            ats_score=ats.score,
            ats_report=ats.model_dump(mode="json"),
            page_count=page_count,
            completed_at=func.now(),
            updated_at=func.now(),
        )
    )


async def pending_runs(db: AsyncSession) -> tuple[list[uuid.UUID], list[uuid.UUID]]:
    """(resumable, too_old): queued/running generations split by the 30-minute resume window."""
    cutoff = datetime.now(UTC) - RESUME_WINDOW
    rows = (
        await db.execute(
            select(Generation.id, Generation.updated_at).where(Generation.status.in_(("queued", "running")))
        )
    ).all()
    return [r.id for r in rows if r.updated_at >= cutoff], [r.id for r in rows if r.updated_at < cutoff]
