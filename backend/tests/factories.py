"""Row factories for database tests (synthetic data only)."""

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Analysis, CvDocument, Generation, JobPosting, SessionRow

JOB_TEXT = "Senior Python Engineer. Requirements: 5+ years Python, FastAPI, PostgreSQL. " * 6


async def make_session(db: AsyncSession, *, expires_in: timedelta = timedelta(hours=24)) -> SessionRow:
    row = SessionRow(
        token_hash=hashlib.sha256(secrets.token_bytes(32)).digest(),
        expires_at=datetime.now(UTC) + expires_in,
    )
    db.add(row)
    await db.flush()
    return row


async def make_analysis_graph(db: AsyncSession, session_id: uuid.UUID, **analysis: Any) -> Analysis:
    cv = CvDocument(
        session_id=session_id,
        file_kind="pdf",
        size_bytes=1000,
        page_count=1,
        sha256=hashlib.sha256(b"x").digest(),
        storage_key=f"{session_id}/{secrets.token_urlsafe(24)}.pdf",
    )
    job = JobPosting(session_id=session_id, source_type="text", raw_text=JOB_TEXT)
    db.add_all([cv, job])
    await db.flush()
    a = Analysis(
        session_id=session_id,
        cv_document_id=cv.id,
        job_posting_id=job.id,
        prompt_version="p1",
        hr_rules_version="hr-rules-1.0.0",
        **analysis,
    )
    db.add(a)
    await db.flush()
    return a


async def make_generation(db: AsyncSession, a: Analysis, attempt_no: int, **kw: Any) -> Generation:
    g = Generation(
        analysis_id=a.id,
        session_id=a.session_id,
        attempt_no=attempt_no,
        prompt_version="p1",
        hr_rules_version="hr-rules-1.0.0",
        **kw,
    )
    db.add(g)
    await db.flush()
    return g
