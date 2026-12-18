"""Generation endpoints (spec 05 §2): create attempt, read one, list per analysis, select.

Downloads arrive with the renderer (T15). All reads are scoped to the caller's session.
"""

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Body, Query, Response
from pydantic import BaseModel, Field, field_validator

from app.api.deps import ContainerDep, SessionDep, limit_session
from app.core.errors import ExportNotReady, NotFound, message_for
from app.core.ratelimit import DOWNLOADS_PER_SESSION, GENERATIONS_PER_SESSION
from app.db.models import Analysis, Generation, JobPosting
from app.services import analyses, generations
from app.services.analyses import MAX_ATTEMPTS
from app.services.ats.evaluator import DISCLAIMER
from app.services.render.filenames import content_disposition

router = APIRouter(tags=["generations"])

INSTRUCTION_MAX = 500


class NewGeneration(BaseModel):
    instruction: str | None = Field(default=None, max_length=INSTRUCTION_MAX)

    @field_validator("instruction")
    @classmethod
    def _blank_is_none(cls, value: str | None) -> str | None:
        return value.strip() or None if value is not None else None


class GenerationCreated(BaseModel):
    generation_id: uuid.UUID
    attempt_no: int
    status: Literal["queued"] = "queued"


class ErrorInfo(BaseModel):
    code: str
    message: str


class GenerationView(BaseModel):
    id: uuid.UUID
    attempt_no: int
    status: str
    stage: str | None
    error: ErrorInfo | None
    repaired: bool
    optimized_cv: dict[str, Any] | None
    qa: dict[str, Any] | None
    ats: dict[str, Any] | None
    page_count: int | None
    is_selected: bool
    instruction: str | None
    downloads: dict[str, str] | None
    ats_disclaimer: str = DISCLAIMER  # FR-6.2: always shown next to the score


class GenerationSummary(BaseModel):
    id: uuid.UUID
    attempt_no: int
    status: str
    ats_score: int | None
    page_count: int | None
    is_selected: bool
    created_at: datetime


class GenerationList(BaseModel):
    generations: list[GenerationSummary]
    attempts_used: int
    attempts_left: int


def _uuid(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError:
        raise NotFound from None


@router.post("/analyses/{analysis_id}/generations", status_code=202, response_model=GenerationCreated)
async def create_generation(
    analysis_id: str,
    session: SessionDep,
    container: ContainerDep,
    body: Annotated[NewGeneration | None, Body()] = None,
) -> GenerationCreated:
    aid = _uuid(analysis_id)
    await limit_session(container, session, "generations", GENERATIONS_PER_SESSION)
    async with container.db() as db, db.begin():
        created = await generations.create_attempt(
            db, analysis_id=aid, session_id=session.id, instruction=body.instruction if body else None
        )
    if created.replaced_ids:
        await container.delete_threads([str(i) for i in created.replaced_ids])  # GEN-06
    await container.queue.enqueue("generation", created.generation.id)
    return GenerationCreated(generation_id=created.generation.id, attempt_no=created.generation.attempt_no)


@router.get("/analyses/{analysis_id}/generations", response_model=GenerationList)
async def list_generations(analysis_id: str, session: SessionDep, container: ContainerDep) -> GenerationList:
    aid = _uuid(analysis_id)
    async with container.db() as db:
        if await analyses.get_for_session(db, aid, session.id) is None:
            raise NotFound
        rows = await generations.list_for_analysis(db, aid)
    used = sum(1 for g in rows if g.status == "completed")
    return GenerationList(
        generations=[
            GenerationSummary(
                id=g.id,
                attempt_no=g.attempt_no,
                status=g.status,
                ats_score=g.ats_score,
                page_count=g.page_count,
                is_selected=g.is_selected,
                created_at=g.created_at,
            )
            for g in rows
        ],
        attempts_used=used,
        attempts_left=MAX_ATTEMPTS - used,
    )


@router.get("/generations/{generation_id}", response_model=GenerationView)
async def get_generation(generation_id: str, session: SessionDep, container: ContainerDep) -> GenerationView:
    async with container.db() as db:
        gen = await generations.get_for_session(db, _uuid(generation_id), session.id)
        if gen is None:
            raise NotFound
        files = await generations.exports(db, gen.id)
    return _view(gen, has_files=bool(files))


@router.post("/generations/{generation_id}/select", response_model=GenerationView)
async def select_generation(
    generation_id: str, session: SessionDep, container: ContainerDep
) -> GenerationView:
    async with container.db() as db, db.begin():
        gen = await generations.get_for_session(db, _uuid(generation_id), session.id)
        if gen is None:
            raise NotFound
        await generations.select_generation(db, gen)
        await db.refresh(gen)
        files = await generations.exports(db, gen.id)
    return _view(gen, has_files=bool(files))


_MEDIA = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


@router.get("/generations/{generation_id}/download")
async def download(
    generation_id: str,
    session: SessionDep,
    container: ContainerDep,
    file_format: Annotated[Literal["pdf", "docx"], Query(alias="format")],
) -> Response:
    """The rendered file (REN-10): attachment, never cached, never sniffed."""
    await limit_session(container, session, "downloads", DOWNLOADS_PER_SESSION)
    async with container.db() as db:
        gen = await generations.get_for_session(db, _uuid(generation_id), session.id)
        if gen is None:
            raise NotFound
        export = (await generations.exports(db, gen.id)).get(file_format)
        if gen.status != "completed" or export is None:
            raise ExportNotReady
        analysis = await db.get(Analysis, gen.analysis_id)
        posting = (
            await db.get(JobPosting, analysis.job_posting_id)
            if analysis and analysis.job_posting_id
            else None
        )
    data = await container.store.get(export.storage_key)
    name = str((gen.optimized_cv or {}).get("name") or "CV")
    title = str((posting.profile or {}).get("title") or "") if posting else ""
    return Response(
        content=data,
        media_type=_MEDIA[file_format],
        headers={
            "Content-Disposition": content_disposition(name, title, file_format),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


def _view(gen: Generation, *, has_files: bool) -> GenerationView:
    base = f"/api/v1/generations/{gen.id}/download?format="
    return GenerationView(
        id=gen.id,
        attempt_no=gen.attempt_no,
        status=gen.status,
        stage=gen.stage,
        error=ErrorInfo(code=gen.error_code, message=message_for(gen.error_code)) if gen.error_code else None,
        repaired=gen.repaired,
        optimized_cv=gen.optimized_cv,
        qa=gen.qa_report,
        ats=gen.ats_report,
        page_count=gen.page_count,
        is_selected=gen.is_selected,
        instruction=gen.user_instruction,
        downloads={"pdf": f"{base}pdf", "docx": f"{base}docx"}
        if has_files and gen.status == "completed"
        else None,
    )
