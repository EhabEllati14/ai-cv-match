"""T10b: chunking, pgvector index and retrieval, embedding cache, degradation (VEC-01…VEC-10).

VEC-09 (EMBED_DIM must equal the vector(768) schema) is enforced when settings load:
`tests/unit/test_config.py::test_embed_dim_must_match_schema`.
"""

import math
import uuid
from datetime import date
from typing import Any, Literal

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.errors import QuotaExhausted
from app.db.models import CvChunk, CvDocument, EmbeddingCache, SessionRow
from app.schemas.ai import Evidence, EvidenceSet, RequirementJudgement, SourceRef
from app.services import analysis, vectors
from app.services.llm.client import LLMClient, TransientProviderError
from app.services.llm.fake import FakeProvider
from app.services.skills import canonical
from tests.conftest import CSRF
from tests.factories import make_session
from tests.fixtures.builders import EN_CV
from tests.fixtures.fake_llm import candidate, job
from tests.integration.conftest import Pipeline, run

pytestmark = pytest.mark.db
DIM = 768


class CountingProvider(FakeProvider):
    def __init__(self) -> None:
        super().__init__()
        self.batches: list[tuple[str, int]] = []

    async def embed(
        self, texts: list[str], *, task: Literal["document", "query"], model: str | None = None
    ) -> list[list[float]]:
        self.batches.append((task, len(texts)))
        return [
            [v * 3.0 for v in vec] for vec in await super().embed(texts, task=task, model=model)
        ]  # not unit length


async def _cv_doc(db: AsyncSession, session_id: uuid.UUID) -> CvDocument:
    doc = CvDocument(
        session_id=session_id, file_kind="pdf", size_bytes=1, sha256=b"x", storage_key=f"{session_id}/a.pdf"
    )
    db.add(doc)
    await db.flush()
    return doc


async def _index(db: AsyncSession, llm: LLMClient) -> CvDocument:
    session = await make_session(db)
    doc = await _cv_doc(db, session.id)
    chunks = vectors.chunk_profile(candidate(), EN_CV)
    await vectors.index_chunks(
        db, llm, session_id=session.id, cv_document_id=doc.id, chunks=chunks, model="fake-embed"
    )
    return doc


def test_vec_01_chunking_keeps_provenance() -> None:
    chunks = vectors.chunk_profile(candidate(), EN_CV)
    sections = [c.section for c in chunks]
    assert sections.count("experience") == 5  # one per bullet
    assert sections.count("project") == sections.count("education") == sections.count("skills") == 1
    assert sections.count("summary") == 1
    for c in chunks:
        assert 1 <= c.line_start <= c.line_end <= len(EN_CV)
        if c.section in ("experience", "project", "education"):
            assert c.entry_id
    by_text = {c.content.split(": ", 1)[-1]: c for c in chunks if c.section == "experience"}
    eks = by_text["• Deployed services on Amazon EKS with Docker and GitHub Actions."]
    assert EN_CV[eks.line_start - 1].startswith("• Deployed services on Amazon EKS")  # exact line
    summary = next(c for c in chunks if c.section == "summary")
    assert EN_CV[summary.line_start - 1] == EN_CV[4]


async def test_vec_02_index_rows_normalised_one_batch(db: async_sessionmaker[AsyncSession]) -> None:
    provider = CountingProvider()
    async with db() as s, s.begin():
        doc = await _index(s, LLMClient(provider))
    async with db() as s:
        rows = (await s.scalars(select(CvChunk).where(CvChunk.cv_document_id == doc.id))).all()
    assert provider.batches == [("document", len(rows))]  # one batched call
    assert len(rows) == len(vectors.chunk_profile(candidate(), EN_CV))
    for row in rows:
        assert len(row.embedding) == DIM and row.embed_model == "fake-embed"
        assert math.isclose(math.sqrt(sum(v * v for v in row.embedding)), 1.0, rel_tol=1e-5)


async def test_vec_02_reindex_is_idempotent(db: async_sessionmaker[AsyncSession]) -> None:
    llm = LLMClient(FakeProvider())
    async with db() as s, s.begin():
        doc = await _index(s, llm)
        chunks = vectors.chunk_profile(candidate(), EN_CV)
        await vectors.index_chunks(
            s, llm, session_id=doc.session_id, cv_document_id=doc.id, chunks=chunks, model="m"
        )
        count = await s.scalar(select(func.count()).select_from(CvChunk))
    assert count == len(chunks)


async def test_vec_03_alias_aware_retrieval(db: async_sessionmaker[AsyncSession]) -> None:
    llm = LLMClient(FakeProvider())
    k8s = job().requirements[5].model_copy(update={"text": "Kubernetes", "keywords": ["Kubernetes"]})
    async with db() as s, s.begin():
        doc = await _index(s, llm)
        hits = await vectors.retrieve(s, llm, cv_document_id=doc.id, requirements=[k8s], top_k=3, dim=DIM)
    top3 = [h.chunk.content for h in hits[k8s.id]]
    assert any("Amazon EKS" in c for c in top3), top3
    assert all(0.0 <= h.similarity <= 1.0 for h in hits[k8s.id])


async def test_vec_04_retrieval_scoped_to_one_cv(db: async_sessionmaker[AsyncSession]) -> None:
    llm = LLMClient(FakeProvider())
    async with db() as s, s.begin():
        doc_a = await _index(s, llm)
        doc_b = await _index(s, llm)  # another session, same CV text
        hits = await vectors.retrieve(
            s, llm, cv_document_id=doc_a.id, requirements=job().requirements, top_k=20, dim=DIM
        )
        ids_a = set(
            (await s.scalars(select(CvChunk.content).where(CvChunk.cv_document_id == doc_a.id))).all()
        )
        count_b = await s.scalar(
            select(func.count()).select_from(CvChunk).where(CvChunk.cv_document_id == doc_b.id)
        )
    assert count_b and all(len(v) == len(ids_a) for v in hits.values())  # never more than A's own chunks
    assert {h.chunk.content for v in hits.values() for h in v} <= ids_a


def test_vec_05_similarity_never_decides_status() -> None:
    req = job().requirements[4]  # LangGraph: not in the CV
    invented = Evidence(quote="Built agent graphs with LangGraph", source=SourceRef(line_start=8, line_end=8))
    similar = vectors.ChunkHit(vectors.Chunk("experience", "e1", 8, 8, EN_CV[7]), similarity=0.99)
    match = analysis.verify_and_score(
        job=job().model_copy(update={"requirements": [req]}),
        candidate=candidate(),
        evidence=EvidenceSet(
            judgements=[
                RequirementJudgement(requirement_id=req.id, status="demonstrated", evidence=[invented])
            ]
        ),
        lines=EN_CV,
        retrieved={req.id: [similar]},
        today=date(2026, 12, 16),
    )
    assert match.requirements[0].status == "missing" and match.requirements[0].evidence == []
    assert match.requirements[0].similarity == 0.99  # kept as information only


@pytest.mark.parametrize(
    ("alias", "expected"),
    [
        ("K8s", "Kubernetes"),
        ("JS", "JavaScript"),
        ("Postgres", "PostgreSQL"),
        ("كوبرنيتس", "Kubernetes"),
        ("קוברנטיס", "Kubernetes"),
    ],
)
def test_vec_06_skill_alias_canonicalisation(alias: str, expected: str) -> None:
    assert canonical(alias) == expected


async def test_vec_07_requirement_embeddings_cached_cv_never(db: async_sessionmaker[AsyncSession]) -> None:
    provider = CountingProvider()
    llm = LLMClient(provider)
    reqs = job().requirements
    async with db() as s, s.begin():
        doc1 = await _index(s, llm)
        await vectors.retrieve(s, llm, cv_document_id=doc1.id, requirements=reqs, top_k=3, dim=DIM)
        doc2 = await _index(s, llm)  # second CV, same job
        provider.batches.clear()
        await vectors.retrieve(s, llm, cv_document_id=doc2.id, requirements=reqs, top_k=3, dim=DIM)
        cached = (await s.scalars(select(EmbeddingCache))).all()
    assert provider.batches == []  # all requirement embeddings came from the cache
    assert len(cached) == len(reqs)
    expected = {vectors.cache_key("fake-embed", DIM, vectors.query_text(r)) for r in reqs}
    assert {c.text_hash for c in cached} == expected  # only job text keys; CV chunks never cached
    assert vectors.cache_key("fake-embed", DIM, "x") != vectors.cache_key("fake-embed", 3072, "x")


async def test_vec_08_embedding_failure_degrades_gracefully(
    pipe: Pipeline, user: AsyncClient, capsys: pytest.CaptureFixture[str]
) -> None:
    async def broken_embed(texts: list[str], *, task: Any, model: str | None = None) -> list[list[float]]:
        raise TransientProviderError("503")

    pipe.provider.embed = broken_embed  # type: ignore[method-assign]
    body = await run(user, pipe, mode="analysis_only")
    assert body["status"] == "completed"  # matching still ran on the full CV text
    assert "match_evidence" in pipe.provider.calls
    assert "retrieval_degraded" in capsys.readouterr().out


async def test_vec_08_embedding_daily_quota_degrades_too(
    pipe: Pipeline, user: AsyncClient, capsys: pytest.CaptureFixture[str]
) -> None:
    """Local smoke test (T23): the embedding model's own daily quota (EmbedContentRequestsPerDay)
    failed the whole analysis; embeddings are only a hint, so it must degrade like other failures."""

    async def quota_embed(texts: list[str], *, task: Any, model: str | None = None) -> list[list[float]]:
        raise QuotaExhausted

    pipe.provider.embed = quota_embed  # type: ignore[method-assign]
    body = await run(user, pipe, mode="analysis_only")
    assert body["status"] == "completed"
    assert "retrieval_degraded" in capsys.readouterr().out


async def test_vec_08_matching_failure_still_fails(pipe: Pipeline, user: AsyncClient) -> None:
    async def broken_embed(texts: list[str], *, task: Any, model: str | None = None) -> list[list[float]]:
        raise TransientProviderError("503")

    pipe.provider.embed = broken_embed  # type: ignore[method-assign]
    pipe.ai.fail_transient["match_evidence"] = 9  # outlasts client and node retries
    body = await run(user, pipe, mode="analysis_only")
    assert (body["status"], body["error"]["code"]) == ("failed", "AI_UNAVAILABLE")


async def test_vec_10_vectors_deleted_with_session(
    pipe: Pipeline, user: AsyncClient, db: async_sessionmaker[AsyncSession]
) -> None:
    await run(user, pipe, mode="analysis_only")
    async with db() as s:
        assert await s.scalar(select(func.count()).select_from(CvChunk)) > 0
    assert (await user.delete("/api/v1/session", headers=CSRF)).status_code == 204
    async with db() as s:
        assert await s.scalar(select(func.count()).select_from(CvChunk)) == 0
        assert await s.scalar(select(func.count()).select_from(SessionRow)) == 0


def test_l2_normalize_zero_vector() -> None:
    assert vectors.l2_normalize([0.0, 0.0]) == [0.0, 0.0]
    assert vectors.l2_normalize([3.0, 4.0]) == [0.6, 0.8]
