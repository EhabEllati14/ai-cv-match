"""Daily LLM call budget and call log in Postgres (spec 02 §4, NFR-6)."""

from datetime import UTC, datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.context import get_run_ids
from app.db.models import LlmCall
from app.services.llm.client import CallRecord, Recorder


class DbBudget:
    def __init__(self, factory: async_sessionmaker[AsyncSession], daily_limit: int) -> None:
        self.factory = factory
        self.limit = daily_limit

    async def consume(self, n: int = 1) -> bool:
        """Atomically add `n` calls for today; False (and nothing added) if over the limit."""
        async with self.factory() as db, db.begin():
            row = await db.execute(
                text(
                    "insert into daily_usage (usage_date, llm_calls) values (:d, :n) "
                    "on conflict (usage_date) do update set llm_calls = daily_usage.llm_calls + :n "
                    "where daily_usage.llm_calls + :n <= :limit returning llm_calls"
                ),
                {"d": datetime.now(UTC).date(), "n": n, "limit": self.limit},
            )
            value = row.scalar()
            return value is not None and value <= self.limit

    async def remaining(self) -> int:
        async with self.factory() as db:
            used = await db.scalar(
                text("select llm_calls from daily_usage where usage_date = :d"),
                {"d": datetime.now(UTC).date()},
            )
        return max(0, self.limit - int(used or 0))


def db_recorder(factory: async_sessionmaker[AsyncSession]) -> Recorder:
    async def record(rec: CallRecord) -> None:
        analysis_id, generation_id = get_run_ids()
        async with factory() as db, db.begin():
            db.add(
                LlmCall(
                    analysis_id=analysis_id,
                    generation_id=generation_id,
                    prompt_id=rec.prompt_id,
                    prompt_version=rec.prompt_version,
                    model=rec.model,
                    input_tokens=rec.input_tokens,
                    output_tokens=rec.output_tokens,
                    latency_ms=rec.latency_ms,
                    outcome=rec.outcome,
                )
            )

    return record
