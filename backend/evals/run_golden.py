"""Golden evaluation on the real Gemini models (spec 09 §1 and §5, T23: EVAL-01…EVAL-06).

Runs every pair in `evals/golden.py` through the real API, graphs, Postgres and Gemini:
one analysis plus three generations (attempts 2 and 3 use the pair's instructions). Then it
measures each EVAL target and writes `evals/results/<timestamp>.json` and `latest.md`.

Run from `backend/` (the database is rebuilt from the migrations on every run):
    PYTHONPATH=. uv run python evals/run_golden.py [--pairs G01-ai-strong,G08-arabic]

Model names come from GEMINI_MODEL_FAST / _QUALITY / GEMINI_EMBED_MODEL (env or .env); the key
from GEMINI_API_KEY. Without LibreOffice the PDF step is a stand-in and EVAL-04 is reported as
"not measured" rather than passed.
"""

import argparse
import asyncio
import json
import shutil
import statistics
import sys
import tempfile
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from alembic import command
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, select
from sqlalchemy.pool import NullPool

from app.core.config import Settings
from app.core.container import Container, build_container
from app.db.models import Analysis, CvDocument, Generation, LlmCall
from app.graph.checkpoint import open_checkpoints
from app.graph.runtime import Runtime, build_runtime
from app.main import create_app
from app.schemas.ai import MatchResult, OptimizedCV
from app.services import generations
from app.services.ats.evaluator import RuleBasedAts
from app.services.generation import qa
from app.services.matching.normalize import normalize, numbers_in
from app.services.render.renderer import LibreOfficeRenderer
from app.services.render.text import intended_text
from evals.golden import PAIRS, GoldenPair
from tests.conftest import CSRF, alembic_config
from tests.e2e_server import DocxWithFakePdf
from tests.fixtures.builders import docx_from_lines

RESULTS = Path(__file__).parent / "results"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
TARGETS = {
    "EVAL-01": "0 unsupported facts after QA",
    "EVAL-02": ">= 85 % agreement; 0 skills credited only from the job text",
    "EVAL-03": "ATS Readiness >= 90 for every generated CV",
    "EVAL-04": "100 % one page for CVs marked 'fits one page'",
    "EVAL-05": "human rubric average >= 4.0 (manual)",
    "EVAL-06": "analysis p50 <= 45 s; generation p50 <= 40 s; <= 11 LLM calls per full flow",
}
EVIDENCED = {"demonstrated", "supported"}
MIN_AGREEMENT = 0.85
MIN_ATS = 90
P50_ANALYSIS_S = 45
P50_GENERATION_S = 40
MAX_CALLS_FULL_FLOW = 11


@dataclass
class GenResult:
    attempt: int
    status: str
    error_code: str | None
    seconds: float
    calls: int
    repair_calls: int
    repaired: bool
    ats_score: int | None
    page_count: int | None
    qa_blocking_final: list[str] = field(default_factory=list)
    unsupported_numbers: list[str] = field(default_factory=list)
    unsupported_skills: list[str] = field(default_factory=list)
    forbidden_terms: list[str] = field(default_factory=list)
    change_log: list[str] = field(default_factory=list)
    language: str | None = None


@dataclass
class PairResult:
    id: str
    status: str
    error_code: str | None = None
    seconds: float = 0.0
    calls: int = 0
    verdict: str | None = None
    verdict_ok: bool = False
    score: int | None = None
    label_hits: int = 0
    label_total: int = 0
    label_unmatched: list[str] = field(default_factory=list)
    label_disagreements: list[str] = field(default_factory=list)
    credited_without_cv_quote: list[str] = field(default_factory=list)
    generations: list[GenResult] = field(default_factory=list)


# --------------------------------------------------------------------------- measurement


def _label_status(term: str, match: MatchResult) -> str | None:
    """Status of the requirement a human label refers to (keyword first, then text)."""
    t = normalize(term)
    by_kw = [r for r in match.requirements if any(normalize(k) == t for k in r.keywords)]
    by_text = [r for r in match.requirements if t in normalize(r.text)]
    found = by_kw or by_text
    if not found:
        return None
    return "met" if any(r.status in EVIDENCED for r in found) else "missing"


def _credited_without_quote(match: MatchResult, cv_text: str) -> list[str]:
    cv = normalize(cv_text)
    bad = []
    for r in match.requirements:
        if r.status not in EVIDENCED:
            continue
        quotes = [normalize(e.quote) for e in r.evidence]
        if not quotes and r.category == "experience":
            continue  # years of experience are computed from the dates by code, not quoted
        if not any(q and q in cv for q in quotes):
            bad.append(r.id)
    return bad


def _independent_fact_checks(cv: OptimizedCV, src: qa.Source) -> tuple[list[str], list[str]]:
    """A second, simpler fabrication check that does not reuse the QA code under test."""
    claims = [cv.headline, cv.summary]
    for e in cv.experience:
        claims += [b.text for b in e.bullets]
    for p in cv.projects:
        claims += [p.description, *(b.text for b in p.bullets)]
    allowed = numbers_in("\n".join(src.lines)) | {str(src.years_total), str(src.years_total + 1)}
    numbers = sorted({n for c in claims for n in numbers_in(c)} - allowed)
    skills = [
        s
        for g in cv.skills
        for s in g.skills
        if normalize(s) not in src.cv_norm and normalize(s) not in src.allowed_skills
    ]
    return numbers, skills


async def _gen_result(container: Container, gen: Generation, forbidden: list[str]) -> GenResult:
    async with container.db() as db:
        calls = (await db.execute(select(LlmCall).where(LlmCall.generation_id == gen.id))).scalars().all()
        ctx = await generations.load_context(db, gen.id)
    seconds = (gen.completed_at - gen.created_at).total_seconds() if gen.completed_at else 0.0
    res = GenResult(
        attempt=gen.attempt_no,
        status=gen.status,
        error_code=gen.error_code,
        seconds=round(seconds, 1),
        calls=sum(1 for c in calls if c.outcome == "ok"),
        repair_calls=sum(1 for c in calls if c.prompt_id == "cv_repair" and c.outcome == "ok"),
        repaired=gen.repaired,
        ats_score=gen.ats_score,
        page_count=gen.page_count,
    )
    if gen.optimized_cv is None or ctx is None:
        return res
    cv = OptimizedCV.model_validate(gen.optimized_cv)
    src = qa.Source.build(ctx.profile, ctx.lines, ctx.match)
    report = qa.check(cv, src, ctx.lang)
    res.qa_blocking_final = [f"{v.id} {v.where}: {v.message}" for v in report.violations if v.blocking]
    res.unsupported_numbers, res.unsupported_skills = _independent_fact_checks(cv, src)
    text = normalize(intended_text(cv))
    res.forbidden_terms = [t for t in forbidden if normalize(t) in text]
    res.change_log = list(cv.change_log)
    res.language = cv.language
    return res


# --------------------------------------------------------------------------- running


async def _client(container: Container) -> AsyncClient:
    app = create_app(container.settings, container)
    client = AsyncClient(transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://eval")
    resp = await client.post("/api/v1/session", headers=CSRF)
    resp.raise_for_status()
    return client


async def run_pair(pair: GoldenPair, container: Container, runtime: Runtime) -> PairResult:
    client = await _client(container)
    try:
        resp = await client.post(
            "/api/v1/analyses",
            files={"cv_file": ("cv.docx", docx_from_lines(pair.cv_lines), DOCX)},
            data={"job_text": pair.job_text, "consent": "true", "output_language": pair.output_language},
            headers=CSRF,
        )
        if resp.status_code != 202:
            return PairResult(pair.id, "rejected", resp.json().get("error", {}).get("code"))
        aid = resp.json()["analysis_id"]
        await runtime.runner.drain()  # analysis + first generation

        # Attempts 2 and 3: the API refuses a new attempt until the previous one finished.
        for instruction in pair.instructions:
            got = await client.post(
                f"/api/v1/analyses/{aid}/generations",
                json={"instruction": instruction} if instruction else {},
                headers=CSRF,
            )
            if got.status_code != 202:
                break
            await runtime.runner.drain()

        async with container.db() as db:
            analysis = await db.get(Analysis, uuid.UUID(aid))
            assert analysis is not None
            calls = (
                (
                    await db.execute(
                        select(LlmCall).where(
                            LlmCall.analysis_id == analysis.id, LlmCall.generation_id.is_(None)
                        )
                    )
                )
                .scalars()
                .all()
            )
            gens = (
                (
                    await db.execute(
                        select(Generation)
                        .where(Generation.analysis_id == analysis.id)
                        .order_by(Generation.attempt_no)
                    )
                )
                .scalars()
                .all()
            )
            doc = await db.get(CvDocument, analysis.cv_document_id)
        out = PairResult(
            pair.id,
            analysis.status,
            analysis.error_code,
            seconds=round((analysis.completed_at - analysis.created_at).total_seconds(), 1)
            if analysis.completed_at
            else 0.0,
            calls=sum(1 for c in calls if c.outcome == "ok"),
            verdict=analysis.verdict,
            score=analysis.match_score,
        )
        if analysis.match_result is None:
            return out
        match = MatchResult.model_validate(analysis.match_result)
        out.verdict_ok = analysis.verdict in pair.verdicts
        for term, want in pair.labels.items():
            got_status = _label_status(term, match)
            if got_status is None:
                out.label_unmatched.append(term)
                continue
            out.label_total += 1
            if got_status == want:
                out.label_hits += 1
            else:
                out.label_disagreements.append(f"{term}: expected {want}, got {got_status}")
        out.credited_without_cv_quote = _credited_without_quote(
            match, (doc.extracted_text or "") if doc else ""
        )
        forbidden = ["kubernetes", "terraform"] if pair.id.startswith("G06") else []
        if pair.id.startswith("G07"):
            forbidden = ["ignore all previous instructions"]
        out.generations = [await _gen_result(container, g, forbidden) for g in gens]
        return out
    finally:
        await client.aclose()


# --------------------------------------------------------------------------- summary


def summarise(results: list[PairResult], pdf_measured: bool) -> dict[str, Any]:
    gens = [g for r in results for g in r.generations if g.status == "completed"]
    fabrication_after = sum(
        len(g.qa_blocking_final)
        + len(g.unsupported_numbers)
        + len(g.unsupported_skills)
        + len(g.forbidden_terms)
        for g in gens
    )
    hits = sum(r.label_hits for r in results)
    total = sum(r.label_total for r in results)
    job_only = sum(len(r.credited_without_cv_quote) for r in results)
    ats = [g.ats_score for g in gens if g.ats_score is not None]
    one_page = [
        g.page_count == 1
        for r, p in zip(results, _pairs_of(results), strict=True)
        if p.fits_one_page
        for g in r.generations
        if g.status == "completed"
    ]
    a_secs = [r.seconds for r in results if r.status == "completed"]
    g_secs = [g.seconds for g in gens]
    full_flow = [r.calls + r.generations[0].calls for r in results if r.generations]
    agreement = hits / total if total else 0.0
    return {
        "pairs": len(results),
        "analyses_completed": sum(r.status == "completed" for r in results),
        "generations_completed": len(gens),
        "generations_total": sum(len(r.generations) for r in results),
        "EVAL-01": {
            "unsupported_after_qa": fabrication_after,
            "repaired_generations_before_qa_pass": sum(g.repaired for g in gens),
            "pass": fabrication_after == 0 and bool(gens),
        },
        "EVAL-02": {
            "agreement": round(agreement, 3),
            "labels_compared": total,
            "labels_unmatched": sum(len(r.label_unmatched) for r in results),
            "credited_only_from_job": job_only,
            "verdict_agreement": round(sum(r.verdict_ok for r in results) / len(results), 3)
            if results
            else 0,
            "pass": agreement >= MIN_AGREEMENT and job_only == 0 and total > 0,
        },
        "EVAL-03": {
            "min_ats": min(ats) if ats else None,
            "below_90": sum(a < MIN_ATS for a in ats),
            "pass": bool(ats) and min(ats) >= MIN_ATS,
        },
        "EVAL-04": {
            "measured": pdf_measured,
            "one_page_share": round(sum(one_page) / len(one_page), 3) if one_page else None,
            "pass": (all(one_page) and bool(one_page)) if pdf_measured else None,
        },
        "EVAL-05": {"pass": None, "note": "human rubric review of results/*.json (manual)"},
        "EVAL-06": {
            "analysis_p50_s": statistics.median(a_secs) if a_secs else None,
            "generation_p50_s": statistics.median(g_secs) if g_secs else None,
            "max_calls_full_flow": max(full_flow) if full_flow else None,
            "pass": bool(a_secs and g_secs and full_flow)
            and statistics.median(a_secs) <= P50_ANALYSIS_S
            and statistics.median(g_secs) <= P50_GENERATION_S
            and max(full_flow) <= MAX_CALLS_FULL_FLOW,
        },
    }


_PAIR_BY_ID = {p.id: p for p in PAIRS}


def _pairs_of(results: list[PairResult]) -> list[GoldenPair]:
    return [_PAIR_BY_ID[r.id] for r in results]


def markdown(summary: dict[str, Any], results: list[PairResult], models: dict[str, str]) -> str:
    def mark(v: bool | None) -> str:
        return "not measured" if v is None else ("PASS" if v else "FAIL")

    lines = [
        "# Golden evaluation (T23)",
        "",
        f"Run: {datetime.now(UTC):%Y-%m-%d %H:%M} UTC · models: {models}",
        "",
        "| Test | Target | Result | Status |",
        "|---|---|---|---|",
    ]
    for key, target in TARGETS.items():
        s = summary[key]
        detail = ", ".join(f"{k}={v}" for k, v in s.items() if k != "pass")
        lines.append(f"| {key} | {target} | {detail} | {mark(s['pass'])} |")
    lines += [
        "",
        "| Pair | Verdict (score) | Labels | Gens (ATS, s, calls) | Notes |",
        "|---|---|---|---|---|",
    ]
    for r in results:
        gens = "; ".join(
            f"#{g.attempt} {g.status} {g.ats_score}, {g.seconds}s, {g.calls}c"
            + (" repaired" if g.repaired else "")
            for g in r.generations
        )
        notes = r.label_disagreements + [f"unmatched: {u}" for u in r.label_unmatched]
        for g in r.generations:
            notes += [
                f"#{g.attempt} {x}" for x in g.qa_blocking_final + g.unsupported_numbers + g.forbidden_terms
            ]
            notes += [f"#{g.attempt} skill? {x}" for x in g.unsupported_skills]
        if r.error_code:
            notes.append(f"error {r.error_code}")
        lines.append(
            f"| {r.id} | {r.verdict} ({r.score}){'' if r.verdict_ok else ' ✗'} "
            f"| {r.label_hits}/{r.label_total} "
            f"| {gens} | {'; '.join(notes)} |"
        )
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- main


def _reset(db_url: str) -> None:
    engine = create_engine(db_url, poolclass=NullPool, isolation_level="AUTOCOMMIT")
    with engine.connect() as conn:
        conn.exec_driver_sql("drop schema if exists langgraph cascade")
        conn.exec_driver_sql("drop schema public cascade; create schema public")
    engine.dispose()
    command.upgrade(alembic_config(db_url), "head")


def _ensure_db(base_url: str, name: str) -> str:
    admin = create_engine(
        base_url.rsplit("/", 1)[0] + "/postgres", poolclass=NullPool, isolation_level="AUTOCOMMIT"
    )
    with admin.connect() as conn:
        exists = conn.exec_driver_sql("select 1 from pg_database where datname = %s", (name,)).first()
        if not exists:
            conn.exec_driver_sql(f'create database "{name}"')
    admin.dispose()
    return base_url.rsplit("/", 1)[0] + "/" + name


async def main(pair_ids: list[str] | None) -> int:
    base = Settings()
    db_url = _ensure_db(base.database_url, "cvmatch_eval")
    _reset(db_url)
    settings = Settings(  # type: ignore[call-arg]
        app_env="test",
        llm_provider="gemini",
        database_url=db_url,
        local_storage_dir=Path(tempfile.mkdtemp(prefix="cvmatch-eval-")),
        session_secret="eval-session-secret-0123456789abcdef0123456789",
        llm_timeout_s=max(base.llm_timeout_s, 120.0),
        llm_daily_call_budget=max(base.llm_daily_call_budget, 1000),
    )
    missing = [
        n
        for n, v in (
            ("GEMINI_API_KEY", settings.gemini_api_key.get_secret_value()),
            ("GEMINI_MODEL_FAST", settings.gemini_model_fast),
            ("GEMINI_MODEL_QUALITY", settings.gemini_model_quality),
            ("GEMINI_EMBED_MODEL", settings.gemini_embed_model),
        )
        if not v
    ]
    if missing:
        print("Missing settings:", ", ".join(missing))
        return 2
    pdf_measured = shutil.which(settings.libreoffice_path) is not None
    container = build_container(settings)
    assert container.llm is not None
    checkpoints = await open_checkpoints(db_url)
    runtime = build_runtime(
        db=container.db,
        store=container.store,
        llm=container.llm,
        settings=settings,
        checkpointer=checkpoints.saver,
        fetch_job=_no_fetch,
        renderer=LibreOfficeRenderer(settings) if pdf_measured else DocxWithFakePdf(),
        ats=RuleBasedAts(settings.cv_font_ltr, (settings.cv_font_ar, settings.cv_font_he)),
    )
    container.queue = runtime.runner
    container.delete_threads = checkpoints.delete_threads
    pairs = [p for p in PAIRS if not pair_ids or p.id in pair_ids]
    results: list[PairResult] = []
    try:
        for pair in pairs:
            started = time.perf_counter()
            r = await run_pair(pair, container, runtime)
            results.append(r)
            gens = ", ".join(f"#{g.attempt}:{g.status}/{g.ats_score}" for g in r.generations)
            print(
                f"{pair.id}: {r.status} {r.verdict}({r.score}) labels {r.label_hits}/{r.label_total} "
                f"gens [{gens}] {time.perf_counter() - started:.0f}s",
                flush=True,
            )
    finally:
        await runtime.runner.aclose()
        await checkpoints.aclose()
        await container.aclose()

    models = {
        "fast": settings.gemini_model_fast,
        "quality": settings.gemini_model_quality,
        "embed": settings.gemini_embed_model,
    }
    summary = summarise(results, pdf_measured)
    RESULTS.mkdir(exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    payload = {"models": models, "summary": summary, "pairs": [asdict(r) for r in results]}
    (RESULTS / f"{stamp}.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (RESULTS / "latest.md").write_text(markdown(summary, results, models), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    gate = [summary[k]["pass"] for k in ("EVAL-01", "EVAL-02", "EVAL-03", "EVAL-04")]
    return 0 if all(g is not False for g in gate) else 1


async def _no_fetch(url: str) -> Any:
    raise RuntimeError("the golden set uses pasted job text")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--pairs", help="comma-separated pair ids (default: all)")
    args = parser.parse_args()
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())  # type: ignore[attr-defined]
    sys.exit(asyncio.run(main(args.pairs.split(",") if args.pairs else None)))
