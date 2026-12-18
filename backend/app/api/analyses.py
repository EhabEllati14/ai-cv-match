"""`POST /analyses`, `GET /analyses/{id}` (spec 05 §2, 02 §2.1).

POST validates synchronously (rate limit, consent, options, job input, URL policy, file), stores
the file and rows, then hands the run to the queue and returns 202. All reads are session-scoped.
"""

import asyncio
import hashlib
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, File, Form, Request, UploadFile
from pydantic import BaseModel
from sqlalchemy import update

from app.api.deps import ContainerDep, DbDep, SessionDep, limit_ip, limit_session
from app.core.errors import ConsentRequired, JobUrlUnreadable, NotFound, QuotaExhausted, message_for
from app.core.ratelimit import ANALYSES_PER_IP, ANALYSES_PER_SESSION
from app.db.models import Analysis, CvDocument, JobPosting, SessionRow
from app.prompts import PROMPT_VERSION, hr_rules_version
from app.schemas.ai import CandidateProfile, JobProfile, MatchResult, RecruiterAssessment
from app.services import analyses
from app.services.ingest.validate import sanitize_filename, validate_upload
from app.services.jobs import validate_job_input
from app.services.llm.client import CALLS_PER_ANALYSIS
from app.services.storage import new_key

router = APIRouter(prefix="/analyses", tags=["analyses"])

POLL_AFTER_MS = 2000
URL_CHECK_TIMEOUT_S = 5.0
CONSENT_VERSION = "2026-12-15"
_CONTENT_TYPES = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


class AnalysisCreated(BaseModel):
    analysis_id: uuid.UUID
    status: Literal["queued"] = "queued"
    poll_after_ms: int = POLL_AFTER_MS


class ErrorInfo(BaseModel):
    code: str
    message: str


class AnalysisView(BaseModel):
    id: uuid.UUID
    status: str
    stage: str | None
    error: ErrorInfo | None
    result: dict[str, Any] | None


@router.post("", status_code=202, response_model=AnalysisCreated)
async def create_analysis(
    *,
    request: Request,
    session: SessionDep,
    request_db: DbDep,
    container: ContainerDep,
    cv_file: Annotated[UploadFile, File()],
    job_text: Annotated[str | None, Form()] = None,
    job_url: Annotated[str | None, Form()] = None,
    consent: Annotated[str | None, Form()] = None,
    output_language: Annotated[Literal["auto", "en", "ar", "he"], Form()] = "auto",
    mode: Annotated[Literal["full", "analysis_only"], Form()] = "full",
) -> AnalysisCreated:
    await limit_session(container, session, "analyses", ANALYSES_PER_SESSION)
    await limit_ip(container, request, "analyses", ANALYSES_PER_IP)
    if consent != "true":
        raise ConsentRequired
    if container.llm is not None and await container.llm.budget.remaining() < CALLS_PER_ANALYSIS:
        raise QuotaExhausted  # LLM-05: refuse before storing anything or calling the model
    job = validate_job_input(job_text, job_url)
    if job.url is not None:
        try:
            async with asyncio.timeout(URL_CHECK_TIMEOUT_S):
                await container.check_job_url(job.url)
        except TimeoutError:
            raise JobUrlUnreadable from None
    s = container.settings
    data = await cv_file.read(s.max_upload_bytes + 1)
    file = validate_upload(data, max_bytes=s.max_upload_bytes, max_pages=s.max_pdf_pages)

    key = new_key(session.id, file.kind)
    await container.store.put(key, file.data, _CONTENT_TYPES[file.kind])
    llm = container.llm
    # Same transaction that resolved the session (it holds the row lock for the sliding expiry).
    await request_db.execute(
        update(SessionRow)
        .where(SessionRow.id == session.id)
        .values(consent_at=datetime.now(UTC), consent_version=CONSENT_VERSION)
    )
    # Own transaction, committed before the run is queued so the runner sees the rows.
    async with container.db() as db, db.begin():
        row = await analyses.create(
            db,
            analyses.NewAnalysis(
                session_id=session.id,
                file=file,
                storage_key=key,
                sha256=hashlib.sha256(file.data).digest(),
                original_name=sanitize_filename(cv_file.filename),
                job_text=job.text,
                job_url=job.url,
                mode=mode,
                output_language=output_language,
                prompt_version=PROMPT_VERSION,
                hr_rules_version=hr_rules_version(),
                model_fast=llm.provider.model_name("fast") if llm else "",
                model_quality=llm.provider.model_name("quality") if llm else "",
            ),
        )
    await container.queue.enqueue("analysis", row.id)  # after commit: the runner must see the row
    return AnalysisCreated(analysis_id=row.id)


@router.get("/{analysis_id}", response_model=AnalysisView)
async def get_analysis(analysis_id: str, session: SessionDep, container: ContainerDep) -> AnalysisView:
    try:
        aid = uuid.UUID(analysis_id)
    except ValueError:
        raise NotFound from None  # API-07: same answer as an unknown id
    async with container.db() as db:
        row = await analyses.get_for_session(db, aid, session.id)
        if row is None:
            raise NotFound
        result = await _result(db, row) if row.status == "completed" else None
    error = ErrorInfo(code=row.error_code, message=message_for(row.error_code)) if row.error_code else None
    return AnalysisView(id=row.id, status=row.status, stage=row.stage, error=error, result=result)


async def _result(db: Any, row: Analysis) -> dict[str, Any] | None:
    if row.match_result is None or row.assessment is None:
        return None
    match = MatchResult.model_validate(row.match_result)
    assessment = RecruiterAssessment.model_validate(row.assessment)
    doc = await db.get(CvDocument, row.cv_document_id)
    posting = await db.get(JobPosting, row.job_posting_id) if row.job_posting_id else None
    candidate = CandidateProfile.model_validate(doc.profile) if doc and doc.profile else None
    job = JobProfile.model_validate(posting.profile) if posting and posting.profile else None
    return report(match, assessment, job, candidate, await analyses.generation_ids(db, row.id))


def report(
    match: MatchResult,
    assessment: RecruiterAssessment,
    job: JobProfile | None,
    candidate: CandidateProfile | None,
    generation_ids: list[uuid.UUID],
) -> dict[str, Any]:
    """The `result` object of spec 05 §2 `GET /analyses/{id}`."""
    advice = {g.requirement_id: g.advice for g in assessment.gap_advice}
    return {
        "match_score": match.match_score,
        "verdict": match.verdict,
        "verdict_capped_by_mandatory_gap": match.verdict_capped_by_mandatory_gap,
        "categories": [c.model_dump() for c in match.categories],
        "requirements": [
            {
                "id": r.id,
                "text": r.text,
                "category": r.category,
                "importance": r.importance,
                "status": r.status,
                "evidence": [
                    {"quote": e.quote, "line_start": e.source.line_start, "line_end": e.source.line_end}
                    for e in r.evidence
                ],
                "verified": r.verified,
            }
            for r in match.requirements
        ],
        "strengths": [{"title": s.title, "evidence_ref": s.requirement_ids} for s in assessment.strengths],
        "gaps": [
            {"requirement_id": r.id, "importance": r.importance, "advice": advice.get(r.id, "")}
            for r in match.requirements
            if r.status == "missing"
        ],
        "assessment": {
            "summary": assessment.summary,
            "recommendations": assessment.recommendations,
            "verify_in_interview": assessment.verify_in_interview,
        },
        "job": {"title": job.title, "seniority": job.seniority, "language": job.language} if job else None,
        "candidate": (
            {"name": candidate.contact.full_name, "language": candidate.language} if candidate else None
        ),
        "generation_ids": [str(g) for g in generation_ids],
    }
