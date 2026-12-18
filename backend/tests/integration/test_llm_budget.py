import asyncio

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import LlmCall
from app.services.llm.budget import DbBudget, db_recorder
from app.services.llm.client import CallRecord

pytestmark = pytest.mark.db


async def test_llm_05_db_budget_is_atomic(db: async_sessionmaker[AsyncSession]) -> None:
    budget = DbBudget(db, daily_limit=5)
    results = await asyncio.gather(*(budget.consume() for _ in range(8)))
    assert results.count(True) == 5
    assert await budget.remaining() == 0


async def test_call_records_contain_no_content(db: async_sessionmaker[AsyncSession]) -> None:
    await db_recorder(db)(CallRecord("cv_structure", "1", "m", "ok", 120, 10, 20))
    async with db() as s:
        row = (await s.scalars(select(LlmCall))).one()
    assert (row.prompt_id, row.outcome, row.latency_ms) == ("cv_structure", "ok", 120)
