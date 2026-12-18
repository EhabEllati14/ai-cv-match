"""CV chunking, embedding and pgvector retrieval (spec 02 §3.5, T10b)."""

import hashlib
import math
import uuid
from dataclasses import dataclass

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import CvChunk, EmbeddingCache
from app.schemas.ai import CandidateProfile, Requirement
from app.services.llm.client import LLMClient
from app.services.skills import aliases_of

MAX_CHUNK_CHARS = 2000


@dataclass(frozen=True)
class Chunk:
    section: str
    entry_id: str | None
    line_start: int
    line_end: int
    content: str


@dataclass(frozen=True)
class ChunkHit:
    chunk: Chunk
    similarity: float


def _clip(a: int, b: int, n: int) -> tuple[int, int]:
    a, b = max(1, min(a, n)), max(1, min(b, n))
    return (a, b) if a <= b else (b, a)


def chunk_profile(profile: CandidateProfile, lines: list[str]) -> list[Chunk]:
    """One chunk per bullet / project / education entry / skills line / summary (VEC-01)."""
    n = len(lines)
    chunks: list[Chunk] = []

    def add(section: str, entry_id: str | None, a: int, b: int, content: str) -> None:
        a, b = _clip(a, b, n)
        text = content.strip()[:MAX_CHUNK_CHARS]
        if text:
            chunks.append(Chunk(section, entry_id, a, b, text))

    if profile.summary:
        line = _find_line(lines, profile.summary, 1, n)
        add("summary", None, line, line, profile.summary)
    for exp in profile.experience:
        head = f"{exp.title} at {exp.employer}"
        if not exp.bullets:
            add("experience", exp.id, exp.source.line_start, exp.source.line_end, head)
        for bullet in exp.bullets:
            line = _find_line(lines, bullet, exp.source.line_start, exp.source.line_end)
            add("experience", exp.id, line, line, f"{head}: {bullet}")
    for proj in profile.projects:
        add(
            "project",
            proj.id,
            proj.source.line_start,
            proj.source.line_end,
            f"{proj.name}: {proj.description} ({', '.join(proj.technologies)})",
        )
    for edu in profile.education:
        add(
            "education",
            edu.id,
            edu.source.line_start,
            edu.source.line_end,
            " ".join(filter(None, [edu.degree, edu.field, edu.institution, edu.minor])),
        )
    if profile.skills:
        skills_line = next((i for i, ln in enumerate(lines, 1) if profile.skills[0] in ln), n)
        add("skills", None, skills_line, skills_line, ", ".join(profile.skills))
    for cert in profile.certifications:
        add("certification", None, 1, n, cert)
    return chunks


def _find_line(lines: list[str], text: str, start: int, end: int) -> int:
    probe = text.strip()[:40].casefold()
    for i in range(max(1, start), min(len(lines), max(start, end)) + 1):
        if probe and probe in lines[i - 1].casefold():
            return i
    return max(1, start)


async def index_chunks(
    db: AsyncSession,
    llm: LLMClient,
    *,
    session_id: uuid.UUID,
    cv_document_id: uuid.UUID,
    chunks: list[Chunk],
    model: str,
) -> None:
    vectors = [
        l2_normalize(v) for v in await llm.embed([c.content for c in chunks], task="document", model=model)
    ]
    await db.execute(delete(CvChunk).where(CvChunk.cv_document_id == cv_document_id))  # idempotent re-run
    db.add_all(
        CvChunk(
            cv_document_id=cv_document_id,
            session_id=session_id,
            section=c.section,
            entry_id=c.entry_id,
            line_start=c.line_start,
            line_end=c.line_end,
            content=c.content,
            embedding=v,
            embed_model=model,
        )
        for c, v in zip(chunks, vectors, strict=True)
    )
    await db.flush()


async def retrieve(
    db: AsyncSession,
    llm: LLMClient,
    *,
    cv_document_id: uuid.UUID,
    requirements: list[Requirement],
    top_k: int,
    dim: int,
) -> dict[str, list[ChunkHit]]:
    """Top-k chunks per requirement, always scoped to one CV (VEC-04)."""
    if not requirements:
        return {}
    # Queries use the model that indexed this CV: vectors of different models are not comparable.
    model = await db.scalar(
        select(CvChunk.embed_model).where(CvChunk.cv_document_id == cv_document_id).limit(1)
    )
    if model is None:
        return {}
    vectors = await embed_queries(db, llm, [query_text(r) for r in requirements], dim=dim, model=model)
    out: dict[str, list[ChunkHit]] = {}
    for req, vec in zip(requirements, vectors, strict=True):
        distance = CvChunk.embedding.cosine_distance(vec)
        rows = (
            await db.execute(
                select(CvChunk, distance.label("d"))
                .where(CvChunk.cv_document_id == cv_document_id)
                .order_by(distance)
                .limit(top_k)
            )
        ).all()
        out[req.id] = [
            ChunkHit(
                Chunk(
                    r.CvChunk.section,
                    r.CvChunk.entry_id,
                    r.CvChunk.line_start,
                    r.CvChunk.line_end,
                    r.CvChunk.content,
                ),
                round(1.0 - float(r.d), 4),
            )
            for r in rows
        ]
    return out


def l2_normalize(vector: list[float]) -> list[float]:
    """Unit length, so cosine distance in pgvector equals 1 - dot product (spec 02 §3.5)."""
    norm = math.sqrt(sum(v * v for v in vector))
    return [v / norm for v in vector] if norm else vector


def query_text(req: Requirement) -> str:
    """Requirement text plus canonical keywords and their known aliases ("Kubernetes" also
    searches "EKS", "k8s"), so wording differences between job and CV still retrieve (VEC-03)."""
    terms: list[str] = []
    for keyword in req.keywords:
        terms += [keyword, *sorted(aliases_of(keyword))]
    return " ".join([req.text, *dict.fromkeys(terms)]).strip()


def cache_key(model: str, dim: int, text: str) -> bytes:
    return hashlib.sha256(f"{model}\x1f{dim}\x1f{text}".encode()).digest()


async def embed_queries(
    db: AsyncSession, llm: LLMClient, texts: list[str], *, dim: int, model: str | None = None
) -> list[list[float]]:
    """Requirement embeddings through `embedding_cache` (VEC-07). Only job text is cached here;
    CV chunks are embedded by `index_chunks` and stored with the CV, never in the cache."""
    model = model or llm.provider.model_name("embed")
    keys = [cache_key(model, dim, t) for t in texts]
    found = {
        row.text_hash: list(row.embedding)
        for row in (
            await db.execute(select(EmbeddingCache).where(EmbeddingCache.text_hash.in_(keys)))
        ).scalars()
    }
    missing = [i for i, k in enumerate(keys) if k not in found]
    if missing:
        fresh = [
            l2_normalize(v) for v in await llm.embed([texts[i] for i in missing], task="query", model=model)
        ]
        rows = [
            {"text_hash": keys[i], "embedding": v, "embed_model": model}
            for i, v in zip(missing, fresh, strict=True)
        ]
        await db.execute(
            insert(EmbeddingCache).values(rows).on_conflict_do_nothing(index_elements=["text_hash"])
        )
        for i, v in zip(missing, fresh, strict=True):
            found[keys[i]] = v
    return [found[k] for k in keys]
