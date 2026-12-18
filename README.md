# AI CV Match & Optimize

Upload once. Analyze the job. Optimize your CV. Download a professional, job-specific result.

* **Specification (source of truth):** [spec/](spec/) — the full spec as one PDF: [spec/AI-CV-Match-Full-Specification.pdf](spec/AI-CV-Match-Full-Specification.pdf)
* **Build progress:** [PROGRESS.md](PROGRESS.md)

## Stack

FastAPI + LangGraph + Pydantic (Python 3.12, uv) · Next.js + TypeScript + Tailwind · Supabase Postgres + pgvector · Gemini API · python-docx + LibreOffice.

## Prerequisites

| Tool | Version |
|------|---------|
| Python | 3.12 (managed by `uv`) |
| uv | ≥ 0.9 |
| Node.js | 22 LTS |
| Docker Desktop | any recent |
| LibreOffice | needed from task T15 (PDF export) |

## First-time setup

```bash
cp .env.example .env            # then fill in the empty values (never commit .env)

# Database (Postgres 16 + pgvector, localhost only)
docker compose up -d db

# Backend
cd backend
uv sync
uv run uvicorn app.asgi:app --reload --port 8000
# → http://localhost:8000/api/v1/health/live

# Frontend (second terminal)
cd frontend
npm ci
npm run dev
# → http://localhost:3000
```

## Quality gate (run before every commit)

```bash
# backend
cd backend
uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest --cov=app

# frontend
cd frontend
npm run lint && npx tsc --noEmit && npm run build
```

## Repository layout

```
spec/        specification, HR rules, DDL, test-case catalogue, PDF builder
backend/     FastAPI app (app/) and tests (tests/)
frontend/    Next.js app (src/)
.claude/     project skill `build-spec-task` used to implement each task
```
