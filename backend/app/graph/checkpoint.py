"""LangGraph Postgres checkpointer (spec 02 §3, §3.4).

Checkpoint tables live in their own schema (`langgraph`), created by `AsyncPostgresSaver.setup()`.
Checkpoints hold personal data, so they are deleted with the session and by the retention job.
"""

import inspect
from collections.abc import Sequence
from dataclasses import dataclass

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel

from app.schemas import ai
from app.services import vectors

SCHEMA = "langgraph"


def state_types() -> list[tuple[str, str]]:
    """Every type the graphs keep in state; anything else is refused when a checkpoint is loaded."""
    models = [
        obj
        for obj in vars(ai).values()
        if inspect.isclass(obj) and issubclass(obj, BaseModel) and obj.__module__ == ai.__name__
    ]
    types: list[type] = [*models, vectors.Chunk, vectors.ChunkHit]
    return sorted((t.__module__, t.__name__) for t in types)


def libpq_url(database_url: str) -> str:
    """SQLAlchemy URL (`postgresql+psycopg://`) → libpq URL for psycopg."""
    scheme, sep, rest = database_url.partition("://")
    return f"{scheme.split('+', 1)[0]}{sep}{rest}"


@dataclass
class Checkpoints:
    saver: AsyncPostgresSaver
    pool: AsyncConnectionPool

    async def delete_threads(self, thread_ids: Sequence[str]) -> None:
        for thread_id in thread_ids:
            await self.saver.adelete_thread(thread_id)

    async def aclose(self) -> None:
        await self.pool.close()


async def open_checkpoints(database_url: str, *, max_size: int = 4) -> Checkpoints:
    pool = AsyncConnectionPool(
        libpq_url(database_url),
        min_size=1,
        max_size=max_size,
        open=False,
        kwargs={
            "autocommit": True,
            "prepare_threshold": None,  # transaction poolers (Supabase) cannot keep prepared statements
            "row_factory": dict_row,
            "options": f"-c search_path={SCHEMA}",
        },
    )
    await pool.open()
    async with pool.connection() as conn:
        await conn.execute(f"create schema if not exists {SCHEMA}")
    saver = AsyncPostgresSaver(pool, serde=JsonPlusSerializer(allowed_msgpack_modules=state_types()))  # type: ignore[arg-type]
    await saver.setup()
    return Checkpoints(saver, pool)
