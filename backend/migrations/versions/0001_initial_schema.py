"""Initial schema from the reviewed DDL (spec/db/001_init.sql).

Revision ID: 0001
Revises:
Create Date: 2026-12-15
"""

from pathlib import Path

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

_SQL = Path(__file__).resolve().parents[1] / "sql" / "001_init.sql"

_TABLES = [
    "exports",
    "generations",
    "analyses",
    "cv_chunks",
    "job_postings",
    "cv_documents",
    "sessions",
    "skill_aliases",
    "embedding_cache",
    "llm_calls",
    "daily_usage",
]
_TYPES = [
    "job_status",
    "analysis_stage",
    "generation_stage",
    "job_source_type",
    "doc_language",
    "file_kind",
    "export_format",
    "chunk_section",
]


def upgrade() -> None:
    # Executed on the raw psycopg connection without parameters, so the file runs exactly as
    # reviewed (no placeholder parsing of '%' or ':' characters in the SQL).
    driver_conn = op.get_bind().connection.driver_connection
    driver_conn.execute(_SQL.read_text(encoding="utf-8"))


def downgrade() -> None:
    bind = op.get_bind()
    for table in _TABLES:
        bind.exec_driver_sql(f'drop table if exists "{table}" cascade')
    for typ in _TYPES:
        bind.exec_driver_sql(f'drop type if exists "{typ}"')
