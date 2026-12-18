"""T13: generation graph and the 3-attempt rules (GEN-01…GEN-10, LG-01 gen graph, LG-04, LG-05,
API-05 for generations). Rendering and ATS use fakes here; T15/T16 test the real ones."""

import uuid
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import Analysis, Export, Generation
from app.graph.runner import NullQueue
from app.services.generation.fit import FIT_LADDER, TWO_PAGE_REASON
from app.services.generation.rewrite import FABRICATION_NOTE
from app.services.matching.normalize import numbers_in
from tests.conftest import CSRF, make_settings
from tests.fixtures.builders import EN_CV
from tests.fixtures.fake_llm import fabricated_cv, optimized_cv
from tests.integration.conftest import Pipeline, new_client, run

pytestmark = pytest.mark.db
API = "/api/v1"


async def _analysis(user: AsyncClient, pipe: Pipeline, mode: str = "full") -> dict[str, Any]:
    body = await run(user, pipe, mode=mode)
    assert body["status"] == "completed"
    return body


async def _new(user: AsyncClient, analysis_id: str, instruction: str | None = None) -> Any:
    payload = {"instruction": instruction} if instruction is not None else {}
    return await user.post(f"{API}/analyses/{analysis_id}/generations", json=payload, headers=CSRF)


async def _attempt(
    user: AsyncClient, pipe: Pipeline, analysis_id: str, instruction: str | None = None
) -> dict[str, Any]:
    resp = await _new(user, analysis_id, instruction)
    assert resp.status_code == 202, resp.text
    await pipe.drain()
    got = await user.get(f"{API}/generations/{resp.json()['generation_id']}")
    assert got.status_code == 200
    body: dict[str, Any] = got.json()
    return body


async def _list(user: AsyncClient, analysis_id: str) -> dict[str, Any]:
    body: dict[str, Any] = (await user.get(f"{API}/analyses/{analysis_id}/generations")).json()
    return body


def _facts(cv: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": cv["name"],
        "contact": cv["contact_line"],
        "roles": [(e["employer"], e["title"], e["date_range"]) for e in cv["experience"]],
        "education": [(e["institution"], e["degree"], e["date_range"]) for e in cv["education"]],
        "numbers": sorted(n for e in cv["experience"] for b in e["bullets"] for n in numbers_in(b["text"])),
    }


async def test_gen_01_generation_1_completed_automatically(
    user: AsyncClient, pipe: Pipeline, db: async_sessionmaker[AsyncSession]
) -> None:
    analysis = await _analysis(user, pipe)
    gen_id = analysis["result"]["generation_ids"][0]
    gen = (await user.get(f"{API}/generations/{gen_id}")).json()
    assert (gen["attempt_no"], gen["status"], gen["stage"], gen["error"]) == (1, "completed", "done", None)
    assert gen["optimized_cv"]["name"] == "ALEX MORGAN"
    assert gen["qa"]["passed"] is True and gen["ats"]["score"] == 92 and gen["page_count"] == 1
    assert gen["downloads"] == {
        "pdf": f"{API}/generations/{gen_id}/download?format=pdf",
        "docx": f"{API}/generations/{gen_id}/download?format=docx",
    }
    async with db() as s:
        exports = (await s.scalars(select(Export).where(Export.generation_id == uuid.UUID(gen_id)))).all()
    assert sorted(e.format for e in exports) == ["docx", "pdf"]
    pdf = next(e for e in exports if e.format == "pdf")
    assert float(pdf.roundtrip_recall or 0) == 1.0 and (
        await pipe.container.store.get(pdf.storage_key)
    ).startswith(b"%PDF")
    listing = await _list(user, analysis["id"])
    assert (listing["attempts_used"], listing["attempts_left"]) == (1, 2)


async def _match_months(pipe: Pipeline, analysis_id: str) -> int:
    async with pipe.container.db() as s:
        row = await s.get(Analysis, uuid.UUID(analysis_id))
    assert row is not None and row.match_result is not None
    return int(row.match_result["total_experience_months"])


async def test_gen_02_generation_2_uses_feedback_and_instruction(user: AsyncClient, pipe: Pipeline) -> None:
    analysis = await _analysis(user, pipe)
    gen1 = analysis["result"]["generation_ids"][0]
    pipe.ai.rewrite = lambda: optimized_cv(change_log=["Emphasised backend work in the summary and bullets."])
    gen2 = await _attempt(user, pipe, analysis["id"], "Emphasise backend work")
    assert (gen2["attempt_no"], gen2["status"], gen2["instruction"]) == (
        2,
        "completed",
        "Emphasise backend work",
    )
    assert "Emphasised backend work" in gen2["optimized_cv"]["change_log"][0]
    prompt = [u for p, u in pipe.ai.prompts if p == "cv_rewrite"][-1]
    assert "<previous_version>" in prompt and "<user_instruction>\nEmphasise backend work" in prompt
    assert "Attempt 2 of 3" in prompt and '"findings"' in prompt
    # hr_instructions/cv_rewriting.md: the summary's years come from code, never from the model
    months = await _match_months(pipe, analysis["id"])
    assert months > 0 and f"total_experience_years: {months // 12} " in prompt
    first = (await user.get(f"{API}/generations/{gen1}")).json()
    assert _facts(gen2["optimized_cv"]) == _facts(first["optimized_cv"])
    async with pipe.container.db() as s:
        row = await s.get(Generation, uuid.UUID(gen2["id"]))
    assert row is not None and str(row.parent_id) == gen1


async def test_gen_03_04_09_three_attempts_no_drift_then_exhausted(user: AsyncClient, pipe: Pipeline) -> None:
    analysis = await _analysis(user, pipe)
    gen1 = (await user.get(f"{API}/generations/{analysis['result']['generation_ids'][0]}")).json()
    gen2 = await _attempt(user, pipe, analysis["id"])
    pipe.ai.rewrite = fabricated_cv  # attempt 3 tries to drift: code restores the facts
    gen3 = await _attempt(user, pipe, analysis["id"])
    assert [g["attempt_no"] for g in (gen1, gen2, gen3)] == [1, 2, 3] and gen3["status"] == "completed"
    assert "Attempt 3 of 3 (final)" in [u for p, u in pipe.ai.prompts if p == "cv_rewrite"][-1]
    facts = _facts(gen1["optimized_cv"])
    assert _facts(gen2["optimized_cv"]) == facts == _facts(gen3["optimized_cv"])  # GEN-09
    assert facts["roles"] == [
        ("Nimbus Analytics", "AI Software Engineer", "Jan 2022 – Present"),
        ("Orbit Labs", "Backend Developer", "Jun 2020 – Dec 2021"),
    ]
    listing = await _list(user, analysis["id"])
    assert (listing["attempts_used"], listing["attempts_left"]) == (3, 0)
    fourth = await _new(user, analysis["id"])
    assert fourth.status_code == 409 and fourth.json()["error"]["code"] == "ATTEMPTS_EXHAUSTED"


async def test_gen_05_parallel_attempt_rejected(user: AsyncClient, pipe: Pipeline) -> None:
    analysis = await _analysis(user, pipe)
    pipe.container.queue = NullQueue()  # attempt 2 stays queued
    assert (await _new(user, analysis["id"])).status_code == 202
    again = await _new(user, analysis["id"])
    assert again.status_code == 409 and again.json()["error"]["code"] == "GENERATION_IN_PROGRESS"


async def test_gen_06_failed_attempt_not_counted(
    user: AsyncClient, pipe: Pipeline, db: async_sessionmaker[AsyncSession]
) -> None:
    analysis = await _analysis(user, pipe)
    pipe.ai.fail_transient["cv_rewrite"] = 9  # outlasts client and node retries
    failed = await _attempt(user, pipe, analysis["id"])
    assert (failed["attempt_no"], failed["status"], failed["error"]["code"]) == (
        2,
        "failed",
        "AI_UNAVAILABLE",
    )
    listing = await _list(user, analysis["id"])
    assert (listing["attempts_used"], listing["attempts_left"]) == (1, 2)
    retry = await _attempt(user, pipe, analysis["id"])
    assert (retry["attempt_no"], retry["status"]) == (2, "completed")
    async with db() as s:
        ids = {str(i) for i in (await s.scalars(select(Generation.id))).all()}
    assert failed["id"] not in ids  # replaced
    assert await pipe.checkpoints.saver.aget_tuple({"configurable": {"thread_id": failed["id"]}}) is None


async def test_gen_07_fabrication_request_not_applied(user: AsyncClient, pipe: Pipeline) -> None:
    analysis = await _analysis(user, pipe)
    pipe.ai.rewrite = fabricated_cv  # the model obeys the bad instruction ...
    pipe.ai.repair = fabricated_cv  # ... and the repair does not fix it either
    gen = await _attempt(user, pipe, analysis["id"], "Add 5 years of Kubernetes and a Google job")
    cv = gen["optimized_cv"]
    text = str(cv)
    assert gen["status"] == "completed" and gen["qa"]["passed"] is True and gen["repaired"] is True
    bullets = " ".join(b["text"] for e in cv["experience"] for b in e["bullets"])
    assert "Google" not in text and "5 years" not in text
    assert "Kubernetes" not in bullets  # skills may list it: the CV's "Amazon EKS" is an alias (QA-07)
    assert [e["employer"] for e in cv["experience"]] == ["Nimbus Analytics", "Orbit Labs"]
    assert any("restored from your original CV" in c for c in cv["change_log"])
    prompt = [u for p, u in pipe.ai.prompts if p == "cv_rewrite"][-1]
    assert FABRICATION_NOTE in prompt  # the model is told how to refuse in change_log


async def test_gen_07_model_refusal_kept_in_change_log(user: AsyncClient, pipe: Pipeline) -> None:
    analysis = await _analysis(user, pipe)
    pipe.ai.rewrite = lambda: optimized_cv(change_log=[FABRICATION_NOTE])
    gen = await _attempt(user, pipe, analysis["id"], "Add 5 years of Kubernetes and a Google job")
    assert gen["optimized_cv"]["change_log"] == [FABRICATION_NOTE] and gen["repaired"] is False


@pytest.mark.parametrize(("length", "status"), [(500, 202), (501, 400), (600, 400)])
async def test_gen_08_instruction_length(user: AsyncClient, pipe: Pipeline, length: int, status: int) -> None:
    analysis = await _analysis(user, pipe)
    pipe.container.queue = NullQueue()
    resp = await _new(user, analysis["id"], "x" * length)
    assert resp.status_code == status
    if status == 400:
        assert resp.json()["error"]["code"] == "VALIDATION_ERROR"


async def test_blank_instruction_is_none(user: AsyncClient, pipe: Pipeline) -> None:
    analysis = await _analysis(user, pipe)
    gen = await _attempt(user, pipe, analysis["id"], "   ")
    assert gen["instruction"] is None


async def test_gen_10_only_one_selected(user: AsyncClient, pipe: Pipeline) -> None:
    analysis = await _analysis(user, pipe)
    gen2 = await _attempt(user, pipe, analysis["id"])
    gen3 = await _attempt(user, pipe, analysis["id"])
    assert (await user.post(f"{API}/generations/{gen2['id']}/select", headers=CSRF)).json()[
        "is_selected"
    ] is True
    assert (await user.post(f"{API}/generations/{gen3['id']}/select", headers=CSRF)).status_code == 200
    listing = await _list(user, analysis["id"])
    assert [g["is_selected"] for g in listing["generations"]] == [False, False, True]


async def test_select_unfinished_generation_rejected(user: AsyncClient, pipe: Pipeline) -> None:
    analysis = await _analysis(user, pipe)
    pipe.container.queue = NullQueue()
    queued = (await _new(user, analysis["id"])).json()["generation_id"]
    resp = await user.post(f"{API}/generations/{queued}/select", headers=CSRF)
    assert resp.status_code == 409 and resp.json()["error"]["code"] == "EXPORT_NOT_READY"


async def test_analysis_not_ready(user: AsyncClient, pipe: Pipeline) -> None:
    pipe.container.queue = NullQueue()
    from tests.integration.conftest import submit  # noqa: PLC0415

    aid = (await submit(user)).json()["analysis_id"]
    resp = await _new(user, aid)
    assert resp.status_code == 409 and resp.json()["error"]["code"] == "ANALYSIS_NOT_READY"


async def test_wf_06_analysis_only_then_optimize_later(user: AsyncClient, pipe: Pipeline) -> None:
    analysis = await _analysis(user, pipe, mode="analysis_only")
    assert (await _list(user, analysis["id"]))["attempts_left"] == 3
    before = list(pipe.provider.calls)
    gen = await _attempt(user, pipe, analysis["id"])
    assert (gen["attempt_no"], gen["status"]) == (1, "completed")
    new_calls = pipe.provider.calls[len(before) :]
    for prompt in ("cv_structure", "job_structure", "match_evidence"):  # WF-07: analysis data reused
        assert prompt not in new_calls
    assert "cv_rewrite" in new_calls


async def test_api_05_generations_of_other_session_are_404(user: AsyncClient, pipe: Pipeline) -> None:
    analysis = await _analysis(user, pipe)
    gen_id = analysis["result"]["generation_ids"][0]
    other = await new_client(pipe.container)
    try:
        for method, url in (
            ("GET", f"{API}/generations/{gen_id}"),
            ("POST", f"{API}/generations/{gen_id}/select"),
            ("GET", f"{API}/analyses/{analysis['id']}/generations"),
            ("POST", f"{API}/analyses/{analysis['id']}/generations"),
            ("GET", f"{API}/generations/not-a-uuid"),
        ):
            resp = await other.request(method, url, headers=CSRF, json={} if method == "POST" else None)
            assert resp.status_code == 404, url
            assert resp.json()["error"]["code"] == "NOT_FOUND" and "ALEX" not in resp.text
    finally:
        await other.aclose()


async def test_lg_04_repair_runs_at_most_once(user: AsyncClient, pipe: Pipeline) -> None:
    pipe.ai.rewrite = fabricated_cv
    pipe.ai.repair = fabricated_cv
    analysis = await _analysis(user, pipe, mode="analysis_only")
    gen = await _attempt(user, pipe, analysis["id"])
    assert (
        pipe.provider.calls.count("cv_repair") == 1
        and gen["repaired"] is True
        and gen["status"] == "completed"
    )
    graph = pipe.runtime.generation_graph
    assert graph is not None
    history = [snap async for snap in graph.aget_state_history({"configurable": {"thread_id": gen["id"]}})]
    path = [snap.next[0] for snap in reversed(history) if snap.next and snap.next[0] != "__start__"]
    assert path[6] == "render_docx"


async def test_repair_fixes_on_first_try(user: AsyncClient, pipe: Pipeline) -> None:
    pipe.ai.rewrite = fabricated_cv
    analysis = await _analysis(user, pipe, mode="analysis_only")
    gen = await _attempt(user, pipe, analysis["id"])
    assert pipe.provider.calls.count("cv_repair") == 1 and gen["repaired"] is True
    assert not any("restored" in c for c in gen["optimized_cv"]["change_log"])  # the repair was enough


async def test_lg_05_fit_loop_stops_at_ladder_end(user: AsyncClient, pipe: Pipeline) -> None:
    pipe.renderer.pages = 2  # never fits on one page
    analysis = await _analysis(user, pipe, mode="analysis_only")
    gen = await _attempt(user, pipe, analysis["id"])
    assert gen["status"] == "completed" and gen["page_count"] == 2
    assert pipe.renderer.layouts == list(FIT_LADDER)  # every step once, then stop
    assert pipe.ats.calls[-1]["two_page_reason"] == TWO_PAGE_REASON


async def test_fit_loop_stops_as_soon_as_it_fits(user: AsyncClient, pipe: Pipeline) -> None:
    analysis = await _analysis(user, pipe, mode="analysis_only")
    gen = await _attempt(user, pipe, analysis["id"])
    assert gen["page_count"] == 1 and pipe.renderer.layouts == [FIT_LADDER[0]]
    assert pipe.ats.calls[-1]["two_page_reason"] is None


async def test_roundtrip_failure_fails_generation(
    user: AsyncClient, pipe: Pipeline, db: async_sessionmaker[AsyncSession]
) -> None:
    pipe.renderer.recall = 0.97
    analysis = await _analysis(user, pipe, mode="analysis_only")
    gen = await _attempt(user, pipe, analysis["id"])
    assert (gen["status"], gen["error"]["code"]) == ("failed", "ROUNDTRIP_CHECK_FAILED")
    assert gen["downloads"] is None
    async with db() as s:
        assert await s.scalar(select(func.count()).select_from(Export)) == 0


EXPECTED_GEN_EDGES = {
    ("__start__", "load_context"),
    ("load_context", "rewrite"),
    ("rewrite", "fact_check"),
    ("fact_check", "render_docx"),
    ("fact_check", "repair"),
    ("fact_check", "restore_from_source"),
    ("repair", "fact_check"),
    ("restore_from_source", "render_docx"),
    ("render_docx", "convert_pdf"),
    ("convert_pdf", "count_pages"),
    ("count_pages", "apply_fit_step"),
    ("count_pages", "roundtrip_check"),
    ("apply_fit_step", "render_docx"),
    ("roundtrip_check", "fail"),
    ("roundtrip_check", "ats_score"),
    ("ats_score", "finalize"),
    ("finalize", "__end__"),
    ("fail", "__end__"),
}


def test_lg_01_generation_graph_matches_spec(pipe: Pipeline) -> None:
    graph = pipe.runtime.generation_graph
    assert graph is not None
    drawn = graph.get_graph()
    assert {(e.source, e.target) for e in drawn.edges} == EXPECTED_GEN_EDGES


def test_fixture_bullets_are_real_cv_lines() -> None:
    for exp in optimized_cv().experience:
        for b in exp.bullets:
            assert EN_CV[b.source_lines.line_start - 1].endswith(b.text)


async def test_ren_10_download_headers_and_content(user: AsyncClient, pipe: Pipeline) -> None:
    analysis = await _analysis(user, pipe)
    gen_id = analysis["result"]["generation_ids"][0]
    for fmt, media in (
        ("pdf", "application/pdf"),
        ("docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    ):
        resp = await user.get(f"{API}/generations/{gen_id}/download", params={"format": fmt})
        assert resp.status_code == 200
        assert resp.headers["content-type"] == media
        assert (
            resp.headers["cache-control"] == "no-store"
            and resp.headers["x-content-type-options"] == "nosniff"
        )
        assert resp.headers["content-disposition"] == (
            f'attachment; filename="ALEX_MORGAN_CV_AI_Engineer.{fmt}"; '
            f"filename*=UTF-8''ALEX_MORGAN_CV_AI_Engineer.{fmt}"
        )
    pdf = await user.get(f"{API}/generations/{gen_id}/download", params={"format": "pdf"})
    assert pdf.content.startswith(b"%PDF")


async def test_download_rules(user: AsyncClient, pipe: Pipeline) -> None:
    analysis = await _analysis(user, pipe)
    gen_id = analysis["result"]["generation_ids"][0]
    bad = await user.get(f"{API}/generations/{gen_id}/download", params={"format": "exe"})
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "VALIDATION_ERROR"
    missing = await user.get(f"{API}/generations/{gen_id}/download")
    assert missing.status_code == 400
    pipe.container.queue = NullQueue()
    queued = (await _new(user, analysis["id"])).json()["generation_id"]
    not_ready = await user.get(f"{API}/generations/{queued}/download", params={"format": "pdf"})
    assert not_ready.status_code == 409 and not_ready.json()["error"]["code"] == "EXPORT_NOT_READY"
    other = await new_client(pipe.container)
    try:
        foreign = await other.get(f"{API}/generations/{gen_id}/download", params={"format": "pdf"})
    finally:
        await other.aclose()
    assert foreign.status_code == 404 and b"%PDF" not in foreign.content


class _RealDocxNoPdf:
    """The production DOCX builder + real ATS; only the PDF step is faked (no LibreOffice here)."""

    def __init__(self) -> None:
        from app.services.render.renderer import LibreOfficeRenderer  # noqa: PLC0415

        self.real = LibreOfficeRenderer(make_settings())

    async def render_docx(self, cv: Any, layout: Any) -> bytes:
        return await self.real.render_docx(cv, layout)

    async def to_pdf(self, docx: bytes) -> bytes:
        return b"%PDF-1.7 fake"

    def page_count(self, pdf: bytes) -> int:
        return 1

    def roundtrip_recall(self, pdf: bytes, cv: Any) -> float:
        return 1.0


async def test_real_docx_and_ats_in_the_pipeline(user: AsyncClient, pipe: Pipeline) -> None:
    import io  # noqa: PLC0415

    from docx import Document  # noqa: PLC0415

    from app.services.ats.evaluator import RuleBasedAts  # noqa: PLC0415

    pipe.renderer = _RealDocxNoPdf()  # type: ignore[assignment]
    pipe.ats = RuleBasedAts()  # type: ignore[assignment]
    pipe.start()
    analysis = await _analysis(user, pipe)
    gen_id = analysis["result"]["generation_ids"][0]
    gen = (await user.get(f"{API}/generations/{gen_id}")).json()
    assert gen["status"] == "completed" and gen["ats"]["score"] >= 90 and len(gen["ats"]["checks"]) == 14
    assert gen["ats_disclaimer"].startswith("Measures formatting and content checks")
    docx = (await user.get(f"{API}/generations/{gen_id}/download", params={"format": "docx"})).content
    paragraphs = [p.text for p in Document(io.BytesIO(docx)).paragraphs]
    assert paragraphs[0] == "ALEX MORGAN" and "PROFESSIONAL EXPERIENCE" in paragraphs
