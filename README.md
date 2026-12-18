# CV Match: evidence-based CV analysis and optimization

Upload your CV, add a job description, and see how well you match it, **with a quote from your own
CV as proof for every requirement**. Then get up to three ATS-ready versions of your CV, in PDF and
Word, that never invent a fact.

Works in **English, Arabic and Hebrew** (right-to-left), with the CV preview and the PDF in the CV's
own direction.

![Match report](docs/screenshots/03-report.png)

## What it does

| | |
|---|---|
| **Match score** | A score out of 100 and a verdict, broken down by category (technical skills, experience, responsibilities, …). The score is computed in code from the evidence, not guessed by the model. |
| **Evidence for each requirement** | Each job requirement is marked *demonstrated*, *indirect* or *missing*, with the exact CV lines that prove it. Every quote is checked against the CV text. |
| **Gaps to fix first** | Missing requirements, mandatory ones first, with concrete advice. |
| **Recruiter assessment** | A short summary, recommendations, and what an interviewer should verify. |
| **Optimized CV** | Up to three tailored versions. Employers, titles, dates and numbers are verified by code against the original. A changed fact is repaired or restored from the source. |
| **ATS check** | 14 deterministic checks: single column, standard headings, one page, extractable PDF text, keyword coverage, and more. |
| **Privacy** | No accounts. Files are deleted after 24 hours, or immediately with *Delete my data*. |

## Screens

| Start an analysis | Progress |
|---|---|
| ![Home](docs/screenshots/01-home.png) | ![Progress](docs/screenshots/02-progress.png) |

| Requirements and evidence | Optimized CV with ATS check |
|---|---|
| ![Requirements and evidence](docs/screenshots/04-requirements-evidence.png) | ![Optimized CV](docs/screenshots/05-optimized-cv.png) |

| Mobile | Privacy notice |
|---|---|
| ![Mobile report](docs/screenshots/06-mobile-report.png) | ![Privacy](docs/screenshots/07-privacy.png) |

*The screens show a synthetic test candidate, not a real person.*

## How it works

Two **LangGraph** workflows run in the backend. Their state is saved in Postgres after every step,
so a run continues after a restart, and each step retries when the model provider is busy.

**Analysis graph**

```
validate_cv_text → structure_cv → load_job → structure_job → index_cv_chunks
  → retrieve_evidence → match_evidence → verify_evidence → recheck_borderline
  → score → assess → finalize → (start_generation)
```

* The CV and the job are turned into structured data with **Gemini** (JSON schemas validated by Pydantic).
* CV chunks are embedded into **pgvector**. For each requirement, the most relevant CV lines are retrieved and matched.
* Every quote the model returns must exist in the CV (`verify_evidence`). Scores and the verdict are computed in code.

**Generation graph**

```
load_context → rewrite → fact_check ─┬→ render_docx → convert_pdf → count_pages ─┬→ roundtrip_check → ats_score → finalize
                                     ├→ repair → fact_check                       └→ apply_fit_step → render_docx
                                     └→ restore_from_source → render_docx
```

* The rewrite follows written HR rules ([hr_standards.md](backend/hr_instructions/hr_standards.md)).
* `fact_check` compares every employer, title, date and number with the original CV.
* The DOCX is built with python-docx and converted to PDF with LibreOffice. The layout is tightened step by step until the CV fits on one page.
* `roundtrip_check` reads the text back out of the PDF (Arabic and Hebrew included) to prove an ATS can read it.

**Model fallback.** Each kind of call (fast, quality, embedding) has a chain of Gemini models. When one
model hits its quota or is overloaded, the next model in the chain is used and the failing one rests for a while.

## Tech stack

| Layer | Tools |
|---|---|
| Backend | Python 3.12, FastAPI, Pydantic, SQLAlchemy (async), LangGraph, uv |
| AI | Google Gemini (structured output, embeddings), deterministic scoring and fact checks |
| Data | PostgreSQL 16 + pgvector, Alembic migrations |
| Documents | python-docx, LibreOffice (PDF), pdfplumber |
| Frontend | Next.js 16, React 19, TypeScript, Tailwind CSS 4 |
| Quality | pytest, ruff, mypy (strict), Vitest, Testing Library, axe, Playwright, Bandit, pip-audit, GitHub Actions |

## Quality

* **Backend:** 640+ tests (unit, integration on real Postgres, LangGraph pipelines, security, real LibreOffice PDFs in CI), about 95 % coverage, strict typing.
* **Frontend:** unit and accessibility tests (axe), plus end-to-end browser journeys with Playwright, including a 360 px mobile check.
* **Security:** SSRF-safe job link fetching, upload validation (type sniffing, zip-bomb guard), prompt-injection tests, session-scoped data, no personal data in logs.
* **Golden evaluation** on real Gemini (10 English, Arabic and Hebrew CV and job pairs): 0 unsupported facts, 48 of 48 human labels matched. See [backend/evals](backend/evals).

## Run it locally

Prerequisites: Python 3.12 with [uv](https://docs.astral.sh/uv/), Node.js 22, Docker, and LibreOffice for PDF export.

```bash
cp .env.example .env            # add your GEMINI_API_KEY (never commit .env)

docker compose up -d db         # Postgres 16 + pgvector on localhost

# Backend: http://localhost:8000/api/v1/health/live
cd backend
uv sync
uv run alembic upgrade head
uv run uvicorn app.asgi:app --reload --port 8000

# Frontend: http://localhost:3000 (second terminal)
cd frontend
npm ci
npm run dev
```

## Tests

```bash
# backend
cd backend
uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest --cov=app

# frontend
cd frontend
npm run lint && npm run typecheck && npm test -- --run && npm run build
npx playwright test             # end-to-end journeys
```

## Repository layout

```
backend/     FastAPI app (app/), LangGraph graphs (app/graph/), tests, golden evaluation (evals/)
frontend/    Next.js app (src/) and Playwright journeys (e2e/)
spec/        product specification, HR rules, database DDL, test-case catalogue
docs/        screenshots
```

The full specification is in [spec/](spec/) (also as one PDF:
[AI-CV-Match-Full-Specification.pdf](spec/AI-CV-Match-Full-Specification.pdf)). Build progress: [PROGRESS.md](PROGRESS.md).
