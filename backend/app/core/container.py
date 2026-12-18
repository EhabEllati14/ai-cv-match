"""Service container: everything the API needs, built once per process.

Tests build a container with a test database, a temp-dir file store and fakes, then pass it to
`create_app`, so no test touches real external services.
"""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.ratelimit import RateLimiter
from app.db.session import make_engine, make_sessionmaker
from app.graph.runner import JobQueue, NullQueue
from app.services.jobs import validate_job_url
from app.services.llm import build_llm
from app.services.llm.client import LLMClient
from app.services.storage import FileStore, LocalFileStore, SupabaseFileStore


async def _no_threads(_: Sequence[str]) -> None:
    return None


@dataclass
class Container:
    settings: Settings
    db: async_sessionmaker[AsyncSession]
    store: FileStore
    rate_limiter: RateLimiter = field(default_factory=RateLimiter)
    engine: AsyncEngine | None = None
    delete_threads: Callable[[Sequence[str]], Awaitable[None]] = _no_threads
    llm: LLMClient | None = None
    queue: JobQueue = field(default_factory=NullQueue)
    # Request-time job URL policy check (422 JOB_URL_BLOCKED before anything is stored).
    check_job_url: Callable[[str], Awaitable[None]] = validate_job_url
    extras: dict[str, Any] = field(default_factory=dict)

    async def aclose(self) -> None:
        if self.engine is not None:
            await self.engine.dispose()


def build_container(settings: Settings) -> Container:
    engine = make_engine(settings.database_url)
    store: FileStore
    if settings.storage_backend == "supabase":
        store = SupabaseFileStore(
            settings.supabase_url,
            settings.supabase_service_role_key.get_secret_value(),
            settings.storage_bucket,
        )
    else:
        store = LocalFileStore(settings.local_storage_dir)
    db = make_sessionmaker(engine)
    return Container(settings=settings, db=db, store=store, engine=engine, llm=build_llm(settings, db))
