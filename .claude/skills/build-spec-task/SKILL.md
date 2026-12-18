---
name: build-spec-task
description: Implement one task (T01–T24, incl. T10b) of the AI CV Match & Optimize project exactly as written in spec/, with tests for every listed test case, quality gates and a progress record. Use this whenever the user asks to start, continue, build, implement, fix or test a task of this project ("start task 1", "do T06", "next task", "continue the build", "test task 11"), or to build the project "from A to Z" / "step by step", even if no task number is given.
---

# Build one spec task, production quality

The `spec/` folder is the single source of truth. Your job is to turn one task from `spec/08-tasks-and-schedule.md` into working, tested, reviewed code, the way a senior engineer with 15 years of experience would: small verified steps, nothing invented, nothing skipped silently.

## 0. Pick the task

1. Read `PROGRESS.md` at the repo root (create it from the template at the end if missing).
2. The task is the one the user named; otherwise the first task whose status is not `done` and whose dependencies (section 2 of the tasks file) are all `done`.
3. If a dependency is not done, say so and do the dependency first, unless the user explicitly says otherwise.

## 1. Load exactly the context the task needs

* The task entry and its acceptance criteria in `spec/08-tasks-and-schedule.md`.
* Every spec section it points to (requirements FR-x in 01, architecture 02, API 05, AI pipeline 06, security 07, DDL in `spec/db/`).
* Its test cases: read their full text in `spec/tools/test_cases.py` (search by ID prefix, e.g. `"UPL-`). These are the behaviour you must prove.
* For AI tasks, the relevant file in `spec/hr-instructions/`.
* For frontend tasks, the version-matched Next.js docs in `frontend/node_modules/next/dist/docs/` (the project uses Next.js 16.5 / React 19.3 / Tailwind 4.3; APIs differ from older versions, so check there before using an API from memory).

Read the real files rather than relying on memory of earlier turns: the spec may have changed.

## 2. Plan before code (short, in the chat)

State in 5–10 lines: files to create/change, the public interfaces (function signatures, endpoints, schemas), the test files and which test IDs each covers, and anything in the spec that is ambiguous. If something is ambiguous or wrong in the spec, do not guess silently: propose the fix, and after the user agrees (or when it is an obvious correction), update the spec file first, bump its `Version` line, and rebuild the PDFs (section 6).

## 3. Implement

Engineering rules for this codebase (why: they keep the system testable, secure and honest):

* **Layering:** `api/` (FastAPI routers, thin) → `services/` (pure logic, no FastAPI imports) → `graph/` (LangGraph nodes call services) → `models/` (SQLAlchemy) and `schemas/` (Pydantic). Services must be unit-testable without a network or a database.
* **Types:** full type hints; `mypy --strict` on `services/` and `graph/`; TypeScript `strict`. No `Any` unless at an external boundary, with a comment.
* **Config:** only through `core/config.py` (pydantic-settings). No literals for limits that the spec puts in env (`MAX_UPLOAD_MB`, model names...).
* **Errors:** raise the domain error that maps to the documented error code in `spec/05-api-contract.md` §3. Never return a framework default error page.
* **Security by default:** validate at the boundary, size/time limits on every external input, no secrets or PII in logs, parametrised SQL only, session-scoped queries (foreign id → 404).
* **LLM:** only through `LLMClient`; every call has a Pydantic response model; the FakeLLMClient fixture for each new prompt id is added in the same task.
* **Deterministic first:** anything the spec says is computed in code (scores, dates, verdict, page fitting, QA) must never be delegated to the model.
* **Dependencies:** add with `uv add` / `npm install` so lock files update; pick the latest stable version; check the licence is permissive (no AGPL).
* Keep functions small, names explicit, comments for *why* only. No dead code, no TODOs without a task ID.

## 4. Test — every case, happy, bad and boundary

* Write a test for **every test ID** the task lists. Name it after the ID so it is traceable: `test_upl_04_renamed_executable_rejected`. One test may cover one ID; parametrise for variants.
* For each input rule also test the boundaries: exactly at the limit (passes), one over (fails), empty, wrong type, unicode/RTL, very large. Add these as extra tests even when no ID asks for them.
* Use the FakeLLMClient and local fixtures; tests never call real external services (the golden eval in T23 is the only exception).
* Run the full gate and paste the real result summary in your reply:
  * Backend: `uv run ruff check . && uv run ruff format --check . && uv run mypy app && uv run pytest -q --cov=app --cov-report=term-missing`
  * Frontend (when touched): `npm run lint && npx tsc --noEmit && npm test -- --run && npm run build`
* If anything fails, fix the cause and rerun. Never mark a test skipped/xfail to get green, never weaken an assertion to match buggy behaviour. If a test truly cannot run here (e.g. LibreOffice missing), say exactly which and why, and mark it `blocked` in PROGRESS.md.

## 5. Review your own diff like a strict reviewer

Before reporting, read the diff and check: spec conformance (every acceptance criterion), error codes, security rules above, no PII in logs, no secrets, no unused code, tests assert behaviour (not implementation details), coverage ≥ 85 % on `services/` for the touched modules. Fix what you find.

## 6. Record and report

1. Update `PROGRESS.md`: status, date, test IDs passed, notes, follow-ups (with task IDs).
2. If you edited the spec: `python spec/tools/build_pdfs.py` (needs `reportlab arabic-reshaper python-bidi`).
3. Commit only if the user has approved committing for this project: one commit per task, message `T0X: <summary>` with the body listing test IDs. Never push or create remote resources without the user's go-ahead.
4. Reply with: what was built (files), test results (real numbers), anything blocked or deviating from the spec and why, and the next task.

## PROGRESS.md template

```markdown
# Build progress

| Task | Status | Date | Tests passed | Notes |
|------|--------|------|--------------|-------|
| T01 | todo | | | |
```

Statuses: `todo`, `in progress`, `done`, `blocked (<reason>)`.
