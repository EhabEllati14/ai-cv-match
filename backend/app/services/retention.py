"""Data deletion: on request (DELETE /session) and by expiry (spec 04 §3, 07 §6).

Order matters: files first, then LangGraph checkpoints, then rows (the row delete cascades to
documents, chunks/embeddings, analyses, generations and exports). If a step fails, the session
row still exists, so the next hourly run retries — nothing is orphaned silently.
"""

import uuid
from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.logging import get_logger
from app.db.models import Analysis, DailyUsage, Generation, LlmCall, SessionRow
from app.services.storage import FileStore

log = get_logger(__name__)

DeleteThreads = Callable[[Sequence[str]], Awaitable[None]]
USAGE_RETENTION_DAYS = 90


async def _noop_threads(_: Sequence[str]) -> None:
    return None


async def purge_session(
    factory: async_sessionmaker[AsyncSession],
    store: FileStore,
    session_id: uuid.UUID,
    delete_threads: DeleteThreads = _noop_threads,
) -> None:
    async with factory() as db:
        analysis_ids = (await db.scalars(select(Analysis.id).where(Analysis.session_id == session_id))).all()
        generation_ids = (
            await db.scalars(select(Generation.id).where(Generation.session_id == session_id))
        ).all()
    await store.delete_session(session_id)
    await delete_threads([str(i) for i in (*analysis_ids, *generation_ids)])
    async with factory() as db, db.begin():
        await db.execute(delete(SessionRow).where(SessionRow.id == session_id))


async def purge_expired(
    factory: async_sessionmaker[AsyncSession],
    store: FileStore,
    now: datetime,
    delete_threads: DeleteThreads = _noop_threads,
) -> int:
    async with factory() as db:
        expired = (await db.scalars(select(SessionRow.id).where(SessionRow.expires_at < now))).all()
    purged = 0
    for session_id in expired:
        try:
            await purge_session(factory, store, session_id, delete_threads)
            purged += 1
        except Exception:  # keep going; this session is retried on the next run
            log.exception("purge_failed", session_id=str(session_id))
    async with factory() as db, db.begin():
        cutoff = now - timedelta(days=USAGE_RETENTION_DAYS)
        await db.execute(delete(LlmCall).where(LlmCall.created_at < cutoff))
        await db.execute(delete(DailyUsage).where(DailyUsage.usage_date < cutoff.date()))
    if purged:
        log.info("retention_purge", sessions=purged)
    return purged
