"""Analysis rows: create, stage/status updates, results, generation 1 (spec 02 §2.1, §3.4).

Every function takes an `AsyncSession`; callers own the transaction. Reads are always scoped to
a session id (spec 05 §1: another session's resource is `404 NOT_FOUND`).
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    Analysis,
    AnalysisMode,
    AnalysisStage,
    CvDocument,
    Generation,
    JobPosting,
    OutputLanguage,
)
from app.schemas.ai import CandidateProfile, JobProfile, MatchResult, RecruiterAssessment
from app.services.ingest.validate import ValidatedFile

MAX_ATTEMPTS = 3
RESUME_WINDOW = timedelta(minutes=30)


@dataclass(frozen=True)
class NewAnalysis:
    session_id: uuid.UUID
    file: ValidatedFile
    storage_key: str
    sha256: bytes
    original_name: str | None
    job_text: str | None
    job_url: str | None
    mode: AnalysisMode
    output_language: OutputLanguage
    prompt_version: str
    hr_rules_version: str
    model_fast: str
    model_quality: str


async def create(db: AsyncSession, new: NewAnalysis) -> Analysis:
    """CV document + analysis(status=queued), in the caller's transaction.

    Pasted text gets its `job_postings` row now; a URL is kept on the analysis until the page is
    read (the posting needs its text, spec 04: `raw_text` 300-20,000 chars).
    """
    doc = CvDocument(
        session_id=new.session_id,
        file_kind=new.file.kind,
        size_bytes=len(new.file.data),
        page_count=new.file.page_count,
        sha256=new.sha256,
        storage_key=new.storage_key,
        original_name=new.original_name,
    )
    posting = (
        JobPosting(session_id=new.session_id, source_type="text", raw_text=new.job_text)
        if new.job_text
        else None
    )
    db.add_all([doc, posting] if posting else [doc])
    await db.flush()
    analysis = Analysis(
        session_id=new.session_id,
        cv_document_id=doc.id,
        job_posting_id=posting.id if posting else None,
        job_url=new.job_url,
        status="queued",
        mode=new.mode,
        output_language=new.output_language,
        prompt_version=new.prompt_version,
        hr_rules_version=new.hr_rules_version,
        model_fast=new.model_fast,
        model_quality=new.model_quality,
    )
    db.add(analysis)
    await db.flush()
    return analysis


async def get_for_session(db: AsyncSession, analysis_id: uuid.UUID, session_id: uuid.UUID) -> Analysis | None:
    return await db.scalar(
        select(Analysis).where(Analysis.id == analysis_id, Analysis.session_id == session_id)
    )


async def generation_ids(db: AsyncSession, analysis_id: uuid.UUID) -> list[uuid.UUID]:
    rows = await db.scalars(
        select(Generation.id).where(Generation.analysis_id == analysis_id).order_by(Generation.attempt_no)
    )
    return list(rows)


async def set_stage(db: AsyncSession, analysis_id: uuid.UUID, stage: AnalysisStage) -> bool:
    """Mark running at `stage` (also the heartbeat used by resume). False if the row is gone."""
    result = await db.execute(
        update(Analysis)
        .where(Analysis.id == analysis_id, Analysis.status.in_(("queued", "running")))
        .values(status="running", stage=stage, updated_at=func.now())
    )
    return bool(result.rowcount)  # type: ignore[attr-defined]


async def mark_failed(db: AsyncSession, analysis_id: uuid.UUID, code: str) -> None:
    await db.execute(
        update(Analysis)
        .where(Analysis.id == analysis_id, Analysis.status != "completed")
        .values(status="failed", error_code=code, updated_at=func.now())
    )


async def save_cv_text(
    db: AsyncSession, cv_document_id: uuid.UUID, *, text: str, language: str, used_ocr: bool
) -> None:
    await db.execute(
        update(CvDocument)
        .where(CvDocument.id == cv_document_id)
        .values(extracted_text=text, language=language, used_ocr=used_ocr)
    )


async def save_candidate(db: AsyncSession, cv_document_id: uuid.UUID, profile: CandidateProfile) -> None:
    await db.execute(
        update(CvDocument)
        .where(CvDocument.id == cv_document_id)
        .values(profile=profile.model_dump(mode="json"), language=profile.language)
    )


async def add_url_posting(db: AsyncSession, analysis: Analysis, url: str, text: str) -> JobPosting:
    """The job page was read: store it and link it to the analysis."""
    posting = JobPosting(session_id=analysis.session_id, source_type="url", source_url=url, raw_text=text)
    db.add(posting)
    await db.flush()
    analysis.job_posting_id = posting.id
    await db.flush()
    return posting


async def save_job(db: AsyncSession, job_posting_id: uuid.UUID, job: JobProfile) -> None:
    await db.execute(
        update(JobPosting)
        .where(JobPosting.id == job_posting_id)
        .values(profile=job.model_dump(mode="json"), language=job.language)
    )


async def complete(
    db: AsyncSession, analysis_id: uuid.UUID, match: MatchResult, assessment: RecruiterAssessment
) -> None:
    await db.execute(
        update(Analysis)
        .where(Analysis.id == analysis_id)
        .values(
            status="completed",
            stage="done",
            error_code=None,
            match_score=match.match_score,
            verdict=match.verdict,
            match_result=match.model_dump(mode="json"),
            assessment=assessment.model_dump(mode="json"),
            completed_at=func.now(),
            updated_at=func.now(),
        )
    )


async def queue_first_generation(db: AsyncSession, analysis: Analysis) -> Generation | None:
    """Attempt 1 for Mode A. Idempotent: a resumed run never creates a second attempt 1."""
    existing = await db.scalar(
        select(Generation).where(Generation.analysis_id == analysis.id, Generation.attempt_no == 1)
    )
    if existing is not None:
        return None
    gen = Generation(
        analysis_id=analysis.id,
        session_id=analysis.session_id,
        attempt_no=1,
        status="queued",
        model_quality=analysis.model_quality,
        prompt_version=analysis.prompt_version,
        hr_rules_version=analysis.hr_rules_version,
    )
    db.add(gen)
    await db.flush()
    return gen


async def pending_runs(
    db: AsyncSession, now: datetime | None = None
) -> tuple[list[uuid.UUID], list[uuid.UUID]]:
    """(resumable, too_old): queued/running analyses split by the 30-minute resume window."""
    cutoff = (now or datetime.now(UTC)) - RESUME_WINDOW
    rows = (
        await db.execute(
            select(Analysis.id, Analysis.updated_at).where(Analysis.status.in_(("queued", "running")))
        )
    ).all()
    resumable = [r.id for r in rows if r.updated_at >= cutoff]
    too_old = [r.id for r in rows if r.updated_at < cutoff]
    return resumable, too_old
