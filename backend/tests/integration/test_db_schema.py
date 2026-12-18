"""T04: schema, constraints, RLS, cascade and retention (DB-01…DB-08, PRV-01, PRV-03)."""

import asyncio
import hashlib
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import (
    Analysis,
    Base,
    CvChunk,
    CvDocument,
    Export,
    Generation,
    JobPosting,
    LlmCall,
    SessionRow,
)
from app.services.retention import purge_expired, purge_session
from app.services.storage import LocalFileStore, new_key
from tests.conftest import BACKEND_DIR, alembic_config
from tests.factories import make_analysis_graph, make_generation, make_session

pytestmark = pytest.mark.db
SPEC_DB = BACKEND_DIR.parent / "spec" / "db"


@pytest.mark.parametrize("name", ["001_init.sql", "002_analysis_options.sql"])
def test_migration_sql_is_identical_to_spec(name: str) -> None:
    copy = BACKEND_DIR / "migrations" / "sql" / name
    spec = SPEC_DB / name
    assert copy.read_bytes().replace(b"\r\n", b"\n") == spec.read_bytes().replace(b"\r\n", b"\n")


async def test_db_01_all_tables_exist_and_match_orm(db: async_sessionmaker[AsyncSession]) -> None:
    async with db() as s:
        rows = (
            await s.execute(
                text(
                    "select table_name, column_name from information_schema.columns "
                    "where table_schema='public'"
                )
            )
        ).all()
    actual: dict[str, set[str]] = {}
    for table, column in rows:
        actual.setdefault(table, set()).add(column)
    for table in Base.metadata.sorted_tables:
        assert table.name in actual, table.name
        assert {c.name for c in table.columns} == actual[table.name], table.name


def test_db_01_downgrade_then_upgrade(db_url: str) -> None:
    cfg = alembic_config(db_url)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")


async def test_db_02_fourth_attempt_rejected(db: async_sessionmaker[AsyncSession]) -> None:
    async with db() as s:
        sess = await make_session(s)
        a = await make_analysis_graph(s, sess.id)
        for n in (1, 2, 3):
            await make_generation(s, a, n, status="completed")
        await s.commit()
        with pytest.raises(IntegrityError, match="attempt_no"):
            await make_generation(s, a, 4)


async def test_db_02_attempt_zero_rejected(db: async_sessionmaker[AsyncSession]) -> None:
    async with db() as s:
        sess = await make_session(s)
        a = await make_analysis_graph(s, sess.id)
        with pytest.raises(IntegrityError):
            await make_generation(s, a, 0)


async def test_db_03_concurrent_duplicate_attempt(db: async_sessionmaker[AsyncSession]) -> None:
    async with db() as s:
        sess = await make_session(s)
        a = await make_analysis_graph(s, sess.id)
        await s.commit()

    async def insert() -> bool:
        async with db() as s2:
            try:
                await make_generation(s2, a, 2, status="completed")
                await s2.commit()
            except IntegrityError:
                return False
            return True

    results = await asyncio.gather(insert(), insert())
    assert sorted(results) == [False, True]


async def test_db_04_only_one_active_generation(db: async_sessionmaker[AsyncSession]) -> None:
    async with db() as s:
        sess = await make_session(s)
        a = await make_analysis_graph(s, sess.id)
        await make_generation(s, a, 1, status="running")
        with pytest.raises(IntegrityError, match="generations_one_active_idx"):
            await make_generation(s, a, 2, status="queued")


async def test_db_04_one_selected_generation(db: async_sessionmaker[AsyncSession]) -> None:
    async with db() as s:
        sess = await make_session(s)
        a = await make_analysis_graph(s, sess.id)
        await make_generation(s, a, 1, status="completed", is_selected=True)
        with pytest.raises(IntegrityError, match="generations_one_selected_idx"):
            await make_generation(s, a, 2, status="completed", is_selected=True)


async def _populate(s: AsyncSession) -> SessionRow:
    sess = await make_session(s)
    a = await make_analysis_graph(s, sess.id)
    for n in (1, 2, 3):
        g = await make_generation(s, a, n, status="completed")
        s.add(
            Export(
                generation_id=g.id,
                session_id=sess.id,
                format="pdf",
                storage_key=new_key(sess.id, "pdf"),
                size_bytes=10,
                sha256=b"h",
            )
        )
    s.add(
        CvChunk(
            cv_document_id=a.cv_document_id,
            session_id=sess.id,
            section="experience",
            entry_id="exp1",
            line_start=1,
            line_end=2,
            content="Built APIs",
            embedding=[0.01] * 768,
            embed_model="m",
        )
    )
    s.add(LlmCall(analysis_id=a.id, prompt_id="cv_structure", prompt_version="1", model="m", outcome="ok"))
    await s.flush()
    return sess


async def _count(s: AsyncSession, model: type[Base]) -> int:
    return int(await s.scalar(select(func.count()).select_from(model)) or 0)


async def test_db_05_cascade_delete_from_session(
    db: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    store = LocalFileStore(tmp_path)
    async with db() as s:
        sess = await _populate(s)
        await s.commit()
    await store.put(new_key(sess.id, "pdf"), b"%PDF-1.7", "application/pdf")
    deleted_threads: list[str] = []

    async def delete_threads(ids: list[str]) -> None:  # type: ignore[override]
        deleted_threads.extend(ids)

    await purge_session(db, store, sess.id, delete_threads)  # type: ignore[arg-type]
    async with db() as s:
        for model in (SessionRow, CvDocument, JobPosting, Analysis, Generation, Export, CvChunk):
            assert await _count(s, model) == 0, model.__name__
        assert await _count(s, LlmCall) == 1  # no PII, kept for cost analysis
    assert not (tmp_path / str(sess.id)).exists()  # PRV-03
    assert len(deleted_threads) == 4  # 1 analysis + 3 generations


async def test_db_06_supabase_public_roles_read_nothing(db: async_sessionmaker[AsyncSession]) -> None:
    async with db() as s:
        await make_session(s)
        await s.commit()
    for role in ("anon", "authenticated"):
        for table in ("sessions", "cv_documents", "cv_chunks", "generations", "llm_calls"):
            async with db() as s:
                await s.execute(text(f"set local role {role}"))
                with pytest.raises(DBAPIError, match="permission denied"):
                    await s.execute(text(f"select * from {table}"))  # noqa: S608 - fixed identifiers


async def test_db_06_rls_enabled_everywhere(db: async_sessionmaker[AsyncSession]) -> None:
    async with db() as s:
        rows = (
            await s.execute(
                text(
                    "select relname from pg_class c join pg_namespace n on n.oid=c.relnamespace "
                    "where n.nspname='public' and c.relkind='r' and not c.relrowsecurity "
                    "and relname <> 'alembic_version'"
                )
            )
        ).all()
    assert rows == []


@pytest.mark.parametrize(
    ("table", "column", "value"),
    [
        ("analyses", "match_score", 101),
        ("generations", "ats_score", -1),
        ("analyses", "match_score", -1),
    ],
)
async def test_db_07_score_range(
    db: async_sessionmaker[AsyncSession], table: str, column: str, value: int
) -> None:
    async with db() as s:
        sess = await make_session(s)
        a = await make_analysis_graph(s, sess.id)
        await make_generation(s, a, 1)
        with pytest.raises(IntegrityError, match="check"):
            await s.execute(text(f"update {table} set {column} = :v"), {"v": value})  # noqa: S608


async def test_db_07_score_boundaries_accepted(db: async_sessionmaker[AsyncSession]) -> None:
    async with db() as s:
        sess = await make_session(s)
        a = await make_analysis_graph(s, sess.id)
        for v in (0, 100):
            await s.execute(update(Analysis).where(Analysis.id == a.id).values(match_score=v))


async def test_db_constraints_on_inputs(db: async_sessionmaker[AsyncSession]) -> None:
    async with db() as s:
        sess = await make_session(s)
        await s.commit()
    cases = [
        JobPosting(session_id=sess.id, source_type="text", raw_text="too short"),
        JobPosting(session_id=sess.id, source_type="url", raw_text="x" * 400),  # url type needs url
        CvDocument(
            session_id=sess.id, file_kind="pdf", size_bytes=5 * 1024 * 1024 + 1, sha256=b"h", storage_key="k"
        ),
        CvDocument(
            session_id=sess.id, file_kind="pdf", size_bytes=10, page_count=11, sha256=b"h", storage_key="k"
        ),
    ]
    for row in cases:
        async with db() as s:
            s.add(row)
            with pytest.raises(IntegrityError):
                await s.flush()


async def test_db_08_cleanup_expired_only(db: async_sessionmaker[AsyncSession], tmp_path: Path) -> None:
    store = LocalFileStore(tmp_path)
    async with db() as s:
        expired = await _populate(s)
        await s.execute(
            update(SessionRow)
            .where(SessionRow.id == expired.id)
            .values(expires_at=datetime.now(UTC) - timedelta(minutes=1))
        )
        alive = await make_session(s)
        old_call = LlmCall(
            prompt_id="x",
            prompt_version="1",
            model="m",
            outcome="ok",
            created_at=datetime.now(UTC) - timedelta(days=91),
        )
        s.add(old_call)
        await s.commit()
    await store.put(new_key(expired.id, "pdf"), b"x", "application/pdf")
    await store.put(new_key(alive.id, "pdf"), b"x", "application/pdf")

    assert await purge_expired(db, store, datetime.now(UTC)) == 1
    assert await purge_expired(db, store, datetime.now(UTC)) == 0  # idempotent
    async with db() as s:
        ids = set((await s.scalars(select(SessionRow.id))).all())
        assert ids == {alive.id}
        assert await _count(s, LlmCall) == 1  # 91-day-old call removed, recent kept
    assert not (tmp_path / str(expired.id)).exists()
    assert (tmp_path / str(alive.id)).exists()


async def test_prv_01_retention_after_25_hours(db: async_sessionmaker[AsyncSession], tmp_path: Path) -> None:
    async with db() as s:
        await _populate(s)
        await s.commit()
    store = LocalFileStore(tmp_path)
    assert await purge_expired(db, store, datetime.now(UTC) + timedelta(hours=23)) == 0
    assert await purge_expired(db, store, datetime.now(UTC) + timedelta(hours=25)) == 1
    async with db() as s:
        assert await _count(s, CvDocument) == 0


async def test_token_hash_unique(db: async_sessionmaker[AsyncSession]) -> None:
    h = hashlib.sha256(b"same").digest()
    async with db() as s:
        s.add(SessionRow(token_hash=h, expires_at=datetime.now(UTC)))
        await s.flush()
        s.add(SessionRow(token_hash=h, expires_at=datetime.now(UTC)))
        with pytest.raises(IntegrityError):
            await s.flush()
