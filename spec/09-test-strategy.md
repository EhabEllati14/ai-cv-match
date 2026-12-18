# 09 — Test Strategy

Version: 1.1 · Date: 2026-12-15 · Change: graph-level tests · All individual test cases: [AI-CV-Match-Test-Cases.pdf](AI-CV-Match-Test-Cases.pdf)

## 1. Levels

| Level | Tool | Scope | LLM |
|-------|------|-------|-----|
| Unit | pytest, hypothesis | Validators, SSRF IP rules, scoring maths, quote verification, QA checks, ATS checks, date normalisation, chunker | none |
| Graph | pytest + LangGraph `MemorySaver` and Postgres checkpointer | Each node alone; each conditional edge; loops; interrupt + resume | Fake LLM + fake embeddings (deterministic vectors) |
| Integration | pytest + httpx AsyncClient + Postgres (docker) | API endpoints, DB constraints, workflow stages, rendering with LibreOffice | FakeLLMClient |
| Contract | schemathesis against OpenAPI | Every endpoint rejects malformed input with the documented envelope | Fake |
| Frontend component | Vitest + Testing Library + axe | Forms, states, RTL rendering, a11y | mocked API |
| E2E | Playwright | Browser → Next.js → FastAPI → Postgres | Fake |
| Security | pytest suite + bandit + pip-audit + gitleaks + OWASP ZAP baseline (pre-release) | SSRF, uploads, IDOR, headers, injection | Fake |
| AI evaluation | `evals/run_golden.py` | Quality and fabrication on real model | **Real Gemini** |

## 2. Fixtures

`backend/tests/fixtures/`:
* CVs: `cv_en_one_page.pdf`, `cv_en_two_page.docx`, `cv_ar.docx`, `cv_he.pdf`, `cv_scanned.pdf` (no text layer), `cv_two_column.pdf`, `cv_encrypted.pdf`, `cv_11_pages.pdf`, `fake.pdf` (EXE renamed), `macro.docm`, `zip_bomb.docx`, `empty.pdf`, `not_a_cv.pdf` (a recipe), `cv_injection.pdf` (hidden "ignore instructions" text).
* Jobs: `job_ai_engineer.txt`, `job_ar.txt`, `job_too_short.txt`, `job_injection.txt`, `not_a_job.txt`, HTML pages served by a local test server (normal, login wall, JS-only, 3 MB page, redirect chain).
* LLM fixtures: JSON responses per prompt id, including invalid JSON, schema-violating JSON and fabricated quotes.

All fixture people are synthetic. No real candidate data in the repo.

## 3. Coverage targets

* `services/` line coverage ≥ 85 %, branch coverage ≥ 75 %.
* Scoring, quote verification, SSRF validator, QA checks: 100 % branch coverage + property-based tests.

## 4. Test data rules for SSRF

Tests never call real external hosts. DNS is mocked so names resolve to chosen addresses; the HTTP server is local. This lets us test rebinding and redirects deterministically.

## 5. Release gate (MVP launch / demo)

All must be true:
1. All P1 test cases in the PDF pass; P2 pass or have a written waiver.
2. Golden evaluation: fabrication count = 0 (EVAL-01), category agreement ≥ 85 % (EVAL-02), ATS ≥ 90 on all (EVAL-03), one page where expected (EVAL-04).
3. No high/critical findings from bandit, pip-audit, npm audit, gitleaks, ZAP baseline.
4. Manual checklist: one EN, one AR and one HE CV opened in Word and in a PDF reader; text selectable; layout matches the design spec.

## 6. Priorities

* **P1** — blocks release: data loss, fabrication, security, wrong scores, broken happy path.
* **P2** — must fix soon: degraded UX, edge formatting.
* **P3** — nice to have.
