# 08 — Tasks and Schedule

Version: 1.1 · Date: 2026-12-15 · Change: T10b vector store, LangGraph tasks

Each task is **done** only when its acceptance criteria pass and the listed test cases (IDs from the test-case PDF) are green in CI.

## 0. Today's plan (one long working day)

| Block | Time | Tasks | Demo checkpoint |
|-------|------|-------|-----------------|
| A | 0:00–1:00 | T01–T04 | Repo, CI, DB migrated, `/health/ready` green |
| B | 1:00–3:00 | T05–T08 | Upload a PDF/DOCX + job text/URL → stored, validated |
| C | 3:00–6:00 | T09–T12 (incl. T10b) | Full analysis report from a real CV, with retrieval |
| D | 6:00–8:30 | T13–T16 | Generation 1 renders a one-page PDF with QA + ATS |
| E | 8:30–10:30 | T17–T20 | UI complete: report, 3 generations, compare, download |
| F | 10:30–12:30 | T21–T24 | Security tests, E2E, golden eval, deploy |

What makes this possible in one day: one backend, structured outputs instead of free text, a Fake LLM for tests, and no auth/payments. **What can slip:** Arabic/Hebrew PDF polish (T15) and deployment (T24). If time runs out, these move to day 2 and are listed as known gaps; nothing else is cut silently.

## 1. Task list

### Foundation
**T01 — Repository and tooling** (30 min)
New GitHub repo `ai-cv-match`; `backend/` (uv, FastAPI skeleton, ruff, mypy, pytest), `frontend/` (create-next-app, TS strict, Tailwind, ESLint), `.gitignore`, `.env.example`, `docker-compose.yml` (`pgvector/pgvector:pg16`), README with run commands.
*Accept:* `uv run pytest` and `npm run build` pass; `.env` is ignored by git.

**T02 — CI pipeline** (20 min)
GitHub Actions: backend lint/type/test/bandit/pip-audit, frontend lint/tsc/vitest/build, gitleaks.
*Accept:* CI green on the first PR.

**T03 — Config, logging, errors, middleware** (30 min)
pydantic-settings config; structlog JSON with request id; error envelope; security headers; body-size limit; CORS allow-list; CSRF header check.
*Tests:* SEC-10…SEC-14, API-01, API-02.

**T04 — Database and migrations** (40 min)
SQLAlchemy models + Alembic migration equal to `db/001_init.sql`; repository layer scoped by session; cleanup job.
*Tests:* DB-01…DB-08.

### Input
**T05 — Session endpoints** (30 min) — `POST/DELETE /session`, cookie, hashing, expiry. *Tests:* SES-01…SES-06.

**T06 — Upload validation and extraction** (75 min) — magic bytes, size, pages, encryption, ZIP guards; pdfplumber/python-docx extraction to numbered lines; language detection; OCR fallback via Gemini. *Tests:* UPL-01…UPL-16.

**T07 — Job input and SSRF-safe fetcher** (60 min) — text validation; URL fetcher (07 §3); trafilatura extraction. *Tests:* JOB-01…JOB-10, SSRF-01…SSRF-12.

**T08 — `POST /analyses` + LangGraph runtime** (60 min) — synchronous validation, storage, in-process runner, LangGraph analysis graph skeleton (nodes as stubs), Postgres checkpointer, stage updates, resume on restart. *Tests:* API-03…API-08, WF-01…WF-08, LG-01…LG-08.

### Intelligence
**T09 — LLM client layer** (45 min) — `LLMClient` protocol, GeminiClient with structured output, retries, BudgetGuard, FakeLLMClient, `llm_calls` logging. *Tests:* LLM-01…LLM-08.

**T10 — CV and job structuring prompts** (45 min) — `cv_structure`, `job_structure` prompts v1; NOT_A_CV / NOT_A_JOB detection. *Tests:* AI-01…AI-06.

**T10b — Vector store and retrieval** (45 min) — pgvector migration, chunker, embeddings with cache, `index_cv_chunks` and `retrieve_evidence` nodes, `skill_aliases` seed (~500 skills). *Tests:* VEC-01…VEC-10.

**T11 — Matching engine** (60 min) — `match_evidence` prompt with retrieved chunks; quote verification; experience-years calculator; embeddings tie-break; deterministic scores; verdict cap. *Tests:* MAT-01…MAT-14.

**T12 — Recruiter assessment** (30 min) — prompt + `GET /analyses/{id}` result. *Tests:* AI-07, AI-08.

### Optimization and documents
**T13 — Generation graph: CV rewrite + 3-attempt logic** (60 min) — LangGraph generation graph with QA/repair and fit-loop conditional edges; `cv_rewrite` prompt with HR instructions; attempt counting; parent feedback; user instruction. *Tests:* GEN-01…GEN-10.

**T14 — Fact-preservation QA + repair** (60 min) — QA-01…QA-11, `cv_repair`, fallback to source wording. *Tests:* QAT-01…QAT-14.

**T15 — DOCX renderer + PDF + fit loop + RTL** (90 min) — design spec, LibreOffice conversion, page counting, fit ladder, bidi for ar/he, round-trip check. *Tests:* REN-01…REN-12.

**T16 — ATS Readiness evaluator** (40 min) — ATS-01…ATS-14 checks on DOCX + PDF. *Tests:* ATST-01…ATST-08.

### Frontend
**T17 — Input screen** (60 min) — dropzone, job text/URL tabs, consent, client validation, submit. *Tests:* UI-01…UI-08.

**T18 — Progress + report** (60 min) — polling, stepper, score card, category bars, strengths, gaps, assessment, error states. *Tests:* UI-09…UI-14.

**T19 — CV workspace** (75 min) — generation timeline, preview (LTR/RTL), ATS checklist, QA badge, new attempt with instruction, compare, select, download. *Tests:* UI-15…UI-22.

**T20 — Privacy page + delete data + i18n** (30 min) — privacy notice, delete button, `dir` handling. *Tests:* UI-23…UI-25, PRV-01…PRV-04.

### Quality and release
**T21 — Security test suite** (40 min) — SSRF, upload, IDOR, injection, headers. *Tests:* all SEC-, SSRF-, INJ-, LOG- cases.

**T22 — E2E tests (Playwright, Fake LLM)** (45 min) — full happy path + main failure paths. *Tests:* E2E-01…E2E-08.

**T23 — Golden evaluation (real Gemini)** (45 min) — 10 CV/job pairs (anonymised/synthetic), run, record metrics. *Tests:* EVAL-01…EVAL-06.

**T24 — Deploy** (45 min) — Render (Docker with LibreOffice + Noto fonts), Vercel, Supabase migration, smoke test. *Tests:* DEP-01…DEP-05.

## 2. Dependencies

```
T01 → T02, T03 → T04 → T05 → T06, T07 → T08 → T09 → T10 → T10b → T11 → T12
T12 → T13 → T14 → T15 → T16
T08 → T17 → T18 (needs T12) → T19 (needs T16) → T20
T16 + T20 → T21, T22 → T23 → T24
```

## 3. Definition of done (every task)

* Code follows the spec section it implements; the PR description links it.
* Unit tests for new logic; listed test cases pass; coverage on `services/` ≥ 85 %.
* ruff, mypy, ESLint, tsc clean; no new `pip-audit`/`npm audit` high findings.
* No secrets, no PII in logs (checked by test LOG-01).
* Error paths return the documented error codes.
