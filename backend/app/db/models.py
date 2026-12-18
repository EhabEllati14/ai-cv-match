"""ORM mapping of `migrations/sql/001_init.sql` (spec 04).

The SQL file is the schema authority (applied by Alembic); these classes only map it.
`tests/integration/test_db_schema.py` checks the two stay in sync.
"""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    LargeBinary,
    Numeric,
    SmallInteger,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import ENUM, JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

EMBED_DIM = 768

JobStatus = Literal["queued", "running", "completed", "failed"]
AnalysisStage = Literal["extracting_cv", "reading_job", "matching", "writing_report", "done"]
GenerationStage = Literal["rewriting", "validating", "rendering", "scoring", "done"]
DocLanguage = Literal["en", "ar", "he", "other"]
AnalysisMode = Literal["full", "analysis_only"]
OutputLanguage = Literal["auto", "en", "ar", "he"]


def _enum(name: str, *values: str) -> ENUM:
    return ENUM(*values, name=name, create_type=False)


job_status = _enum("job_status", "queued", "running", "completed", "failed")
analysis_stage = _enum("analysis_stage", "extracting_cv", "reading_job", "matching", "writing_report", "done")
generation_stage = _enum("generation_stage", "rewriting", "validating", "rendering", "scoring", "done")
job_source_type = _enum("job_source_type", "text", "url")
doc_language = _enum("doc_language", "en", "ar", "he", "other")
file_kind = _enum("file_kind", "pdf", "docx")
export_format = _enum("export_format", "pdf", "docx")
analysis_mode = _enum("analysis_mode", "full", "analysis_only")
chunk_section = _enum(
    "chunk_section", "summary", "experience", "project", "education", "skills", "certification", "other"
)


class Base(DeclarativeBase):
    pass


def _pk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())


def _created() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


def _session_fk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), ForeignKey("sessions.id", ondelete="CASCADE"))


class SessionRow(Base):
    __tablename__ = "sessions"
    id: Mapped[uuid.UUID] = _pk()
    token_hash: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    ip_hash: Mapped[bytes | None] = mapped_column(LargeBinary)
    consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    consent_version: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created()
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class CvDocument(Base):
    __tablename__ = "cv_documents"
    id: Mapped[uuid.UUID] = _pk()
    session_id: Mapped[uuid.UUID] = _session_fk()
    file_kind: Mapped[str] = mapped_column(file_kind)
    size_bytes: Mapped[int] = mapped_column(Integer)
    page_count: Mapped[int | None] = mapped_column(SmallInteger)
    sha256: Mapped[bytes] = mapped_column(LargeBinary)
    storage_key: Mapped[str] = mapped_column(Text)
    original_name: Mapped[str | None] = mapped_column(Text)
    language: Mapped[str | None] = mapped_column(doc_language)
    used_ocr: Mapped[bool] = mapped_column(Boolean, server_default="false")
    extracted_text: Mapped[str | None] = mapped_column(Text)
    profile: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    schema_version: Mapped[int] = mapped_column(SmallInteger, server_default="1")
    created_at: Mapped[datetime] = _created()


class JobPosting(Base):
    __tablename__ = "job_postings"
    id: Mapped[uuid.UUID] = _pk()
    session_id: Mapped[uuid.UUID] = _session_fk()
    source_type: Mapped[str] = mapped_column(job_source_type)
    source_url: Mapped[str | None] = mapped_column(Text)
    raw_text: Mapped[str] = mapped_column(Text)
    language: Mapped[str | None] = mapped_column(doc_language)
    profile: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    schema_version: Mapped[int] = mapped_column(SmallInteger, server_default="1")
    created_at: Mapped[datetime] = _created()


class Analysis(Base):
    __tablename__ = "analyses"
    id: Mapped[uuid.UUID] = _pk()
    session_id: Mapped[uuid.UUID] = _session_fk()
    cv_document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("cv_documents.id", ondelete="CASCADE")
    )
    job_posting_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("job_postings.id", ondelete="CASCADE")
    )
    status: Mapped[str] = mapped_column(job_status, server_default="queued")
    stage: Mapped[str | None] = mapped_column(analysis_stage)
    error_code: Mapped[str | None] = mapped_column(Text)
    match_score: Mapped[int | None] = mapped_column(SmallInteger)
    verdict: Mapped[str | None] = mapped_column(Text)
    match_result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    assessment: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    model_fast: Mapped[str | None] = mapped_column(Text)
    model_quality: Mapped[str | None] = mapped_column(Text)
    prompt_version: Mapped[str] = mapped_column(Text)
    hr_rules_version: Mapped[str] = mapped_column(Text)
    mode: Mapped[str] = mapped_column(analysis_mode, server_default="full")
    output_language: Mapped[str] = mapped_column(Text, server_default="auto")
    job_url: Mapped[str | None] = mapped_column(Text)
    schema_version: Mapped[int] = mapped_column(SmallInteger, server_default="1")
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Generation(Base):
    __tablename__ = "generations"
    id: Mapped[uuid.UUID] = _pk()
    analysis_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("analyses.id", ondelete="CASCADE")
    )
    session_id: Mapped[uuid.UUID] = _session_fk()
    attempt_no: Mapped[int] = mapped_column(SmallInteger)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("generations.id", ondelete="SET NULL")
    )
    user_instruction: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(job_status, server_default="queued")
    stage: Mapped[str | None] = mapped_column(generation_stage)
    error_code: Mapped[str | None] = mapped_column(Text)
    optimized_cv: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    qa_report: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    repaired: Mapped[bool] = mapped_column(Boolean, server_default="false")
    ats_score: Mapped[int | None] = mapped_column(SmallInteger)
    ats_report: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    page_count: Mapped[int | None] = mapped_column(SmallInteger)
    is_selected: Mapped[bool] = mapped_column(Boolean, server_default="false")
    model_quality: Mapped[str | None] = mapped_column(Text)
    prompt_version: Mapped[str] = mapped_column(Text)
    hr_rules_version: Mapped[str] = mapped_column(Text)
    schema_version: Mapped[int] = mapped_column(SmallInteger, server_default="1")
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Export(Base):
    __tablename__ = "exports"
    id: Mapped[uuid.UUID] = _pk()
    generation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("generations.id", ondelete="CASCADE")
    )
    session_id: Mapped[uuid.UUID] = _session_fk()
    format: Mapped[str] = mapped_column(export_format)
    storage_key: Mapped[str] = mapped_column(Text)
    size_bytes: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[bytes] = mapped_column(LargeBinary)
    roundtrip_recall: Mapped[Decimal | None] = mapped_column(Numeric(5, 4))
    created_at: Mapped[datetime] = _created()


class CvChunk(Base):
    __tablename__ = "cv_chunks"
    id: Mapped[uuid.UUID] = _pk()
    cv_document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("cv_documents.id", ondelete="CASCADE")
    )
    session_id: Mapped[uuid.UUID] = _session_fk()
    section: Mapped[str] = mapped_column(chunk_section)
    entry_id: Mapped[str | None] = mapped_column(Text)
    line_start: Mapped[int] = mapped_column(Integer)
    line_end: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBED_DIM))
    embed_model: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _created()


class SkillAlias(Base):
    __tablename__ = "skill_aliases"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    canonical: Mapped[str] = mapped_column(Text)
    alias: Mapped[str] = mapped_column(Text)
    language: Mapped[str] = mapped_column(doc_language, server_default="en")
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBED_DIM))


class EmbeddingCache(Base):
    __tablename__ = "embedding_cache"
    text_hash: Mapped[bytes] = mapped_column(LargeBinary, primary_key=True)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBED_DIM))
    embed_model: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _created()


class LlmCall(Base):
    __tablename__ = "llm_calls"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    analysis_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    generation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    prompt_id: Mapped[str] = mapped_column(Text)
    prompt_version: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(Text)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    outcome: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _created()


class DailyUsage(Base):
    __tablename__ = "daily_usage"
    usage_date: Mapped[datetime] = mapped_column(Date, primary_key=True)
    llm_calls: Mapped[int] = mapped_column(Integer, server_default="0")
