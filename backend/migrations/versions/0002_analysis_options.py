"""Analysis mode and output language (spec/db/002_analysis_options.sql).

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-16
"""

from pathlib import Path

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

_SQL = Path(__file__).resolve().parents[1] / "sql" / "002_analysis_options.sql"


def upgrade() -> None:
    op.get_bind().connection.driver_connection.execute(_SQL.read_text(encoding="utf-8"))


def downgrade() -> None:
    bind = op.get_bind()
    bind.exec_driver_sql("alter table analyses drop column if exists job_url")
    bind.exec_driver_sql("alter table analyses drop column if exists output_language")
    bind.exec_driver_sql("alter table analyses drop column if exists mode")
    bind.exec_driver_sql("drop type if exists analysis_mode")
