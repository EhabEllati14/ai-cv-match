# 03 — Technology Stack

Version: 1.1 · Date: 2026-12-15 · Change: LangGraph, pgvector

Rule: use the latest stable release of each package on the day the project is scaffolded, then pin it in a lock file (`uv.lock`, `package-lock.json`). Dependabot keeps the pins current.

## 1. Backend (Python 3.12)

| Concern | Choice | Licence | Why |
|---------|--------|---------|-----|
| Package/env manager | `uv` | MIT/Apache | Fast, reproducible lock file |
| Web framework | FastAPI + Uvicorn | MIT/BSD | Async, OpenAPI out of the box, Pydantic-native |
| Validation / schemas | Pydantic v2, pydantic-settings | MIT | Validates every LLM output and config |
| DB access | SQLAlchemy 2 (async, psycopg 3 dialect) + Alembic | MIT | Typed models, migrations |
| Orchestration | `langgraph` + `langgraph-checkpoint-postgres` | MIT | StateGraph workflows, conditional loops, Postgres checkpoints for resume after restart |
| LLM | `google-genai` (official Gemini SDK), called from LangGraph nodes through our `LLMClient` | Apache-2.0 | Structured output with a JSON schema; embeddings. No LangChain model wrappers needed |
| Vector store | `pgvector` extension + `pgvector` Python package (SQLAlchemy type) | PostgreSQL / MIT | Embeddings in the same database: no extra service, same RLS and deletion |
| Postgres driver | `psycopg` 3 (async, pool) | LGPL-3.0 (used unmodified as a library) | Required by the LangGraph Postgres checkpointer; one driver for app and checkpoints |
| PDF text | `pdfplumber` (pdfminer.six) | MIT | Text with positions, so we can rebuild reading order |
| PDF page count / checks | `pypdf` | BSD | Encryption detection, page count of the generated PDF |
| DOCX read/write | `python-docx` | MIT | Read the uploaded DOCX, render the optimized CV |
| Complex-layout extraction (optional) | Docling | MIT | Enable with `USE_DOCLING=true` for multi-column CVs; off by default because it pulls large ML models and runs slowly on CPU-only laptops |
| OCR fallback | Gemini document input (PDF bytes) | — | No local OCR install; used only when there is no text layer |
| Job page → text | `httpx` (custom SSRF-safe transport) + `trafilatura` | BSD / Apache-2.0 | Main-content extraction from job pages |
| Language detection | `lingua-language-detector` | Apache-2.0 | Reliable on short text for en/ar/he |
| Fuzzy quote check | `rapidfuzz` | MIT | Verifies LLM evidence quotes against the CV |
| PDF export | LibreOffice headless (`soffice --convert-to pdf`) | MPL-2.0 | Faithful DOCX → PDF |
| Rate limiting | `slowapi` | MIT | Per-IP and per-session limits |
| Logging | `structlog` | MIT/Apache | JSON logs with request id |
| Tests | pytest, pytest-asyncio, httpx, respx, hypothesis, coverage | MIT/BSD | See 09 |
| Lint/type | ruff, mypy (strict on `services/`) | MIT | |
| Security scans | bandit, pip-audit | Apache/MIT | CI gate |

**Why not PyMuPDF:** it is AGPL-licensed, so a launched SaaS would have to publish its source or buy a commercial licence. pdfplumber + pypdf do the job under permissive licences.

## 2. Frontend (Node 22 LTS)

| Concern | Choice |
|---------|--------|
| Framework | Next.js (App Router, latest stable) + React + TypeScript (strict) |
| Styling | Tailwind CSS v4 |
| Forms / validation | react-hook-form + zod |
| API types | openapi-typescript (generated from backend OpenAPI) |
| Upload | Native drag & drop + `<input type=file accept=".pdf,.docx">` |
| Tests | Vitest + Testing Library (components), Playwright (E2E, incl. RTL screenshots), axe-core (a11y) |
| Lint | ESLint + Prettier |

## 3. Data

| Concern | Choice |
|---------|--------|
| Database | Supabase Postgres (free project) with `pgvector` enabled. Local: `pgvector/pgvector:pg16` image in Docker |
| Vector store | pgvector (HNSW, cosine) in the same database. Considered and rejected for the MVP: Pinecone/Qdrant/Chroma (extra service, extra deletion path, no benefit at ~80 vectors per CV) |
| Workflow checkpoints | LangGraph Postgres checkpointer tables in schema `langgraph` |
| Files | Supabase Storage, private bucket `cv-files`; local: filesystem dir `./.data` (git-ignored) |
| Access | Backend only (service role / DB URL). RLS enabled on every table with **no** policies for `anon` / `authenticated`, so the public API keys can read nothing |

## 4. AI models (Gemini, free tier)

| Use | Env var | Guidance |
|-----|---------|----------|
| CV structuring, job structuring, matching | `GEMINI_MODEL_FAST` | Current "Flash" model with free-tier access |
| Recruiter assessment, CV rewriting | `GEMINI_MODEL_QUALITY` | Strongest model available on your free tier; may be the same Flash model |
| Embeddings (CV-chunk retrieval, skill aliases, multilingual) | `GEMINI_EMBED_MODEL` | Current Gemini embedding model, `output_dimensionality=768` |

Calls per full flow: 4 (analysis) + 1–2 per generation (+ 2 embedding batches: CV chunks and requirements; cached). With 3 generations: ≈ 8–11 calls. Free-tier requests-per-minute and requests-per-day limits differ by model and change over time: read them in Google AI Studio and set `LLM_DAILY_CALL_BUDGET` below the daily limit.

**Privacy:** on the free tier, Google may use prompts and responses to improve its products. The consent text (07 §6) says so. Switch to a paid tier before handling real candidates' data in production.

## 5. Dev & CI

* VS Code, Docker Desktop (Postgres + LibreOffice image), GitHub.
* GitHub Actions: `backend` job (ruff, mypy, pytest with coverage ≥ 85 % on `services/`, bandit, pip-audit), `frontend` job (lint, tsc, vitest, build), `e2e` job (Playwright against docker-compose, FakeLLM mode).
* Branch protection on `main`: CI green and one review (self-review checklist when working alone).
