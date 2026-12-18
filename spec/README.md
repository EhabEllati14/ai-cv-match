# AI CV Match & Optimize — Specification Pack

> Upload once. Analyze the job. Optimize your CV. Download a professional, job-specific result.

This folder is the **single source of truth** for the MVP. No code is written for a feature that is not described here; a change to scope means a change to this folder first (see "Change control" below).

| # | Document | What it answers |
|---|----------|-----------------|
| 01 | [01-product-requirements.md](01-product-requirements.md) | What we build, for whom, functional and non-functional requirements, scope in/out |
| 02 | [02-architecture.md](02-architecture.md) | Components, data flow, job lifecycle, deployment |
| 03 | [03-tech-stack.md](03-tech-stack.md) | Every library, why it was chosen, its licence, free-tier limits |
| 04 | [04-database.md](04-database.md) + [db/001_init.sql](db/001_init.sql) | Data model, retention, row-level security |
| 05 | [05-api-contract.md](05-api-contract.md) | Every endpoint, request/response, error codes |
| 06 | [06-ai-pipeline-and-scoring.md](06-ai-pipeline-and-scoring.md) | LLM stages, Pydantic schemas, Job Match Score and ATS Readiness Score formulas, anti-fabrication guards |
| 07 | [07-security-and-privacy.md](07-security-and-privacy.md) | Threat model, SSRF, upload hardening, prompt injection, data retention |
| 08 | [08-tasks-and-schedule.md](08-tasks-and-schedule.md) | Work broken into tasks with acceptance criteria, ordered for a one-day build |
| 09 | [09-test-strategy.md](09-test-strategy.md) | Test levels, tooling, golden evaluation set, release gate |
| — | [hr-instructions/](hr-instructions/) | The version-controlled HR / recruiter rule set the AI follows |
| — | [AI-CV-Match-Full-Specification.pdf](AI-CV-Match-Full-Specification.pdf) | **Everything in one PDF**: all documents above, HR rules, DDL and every test case |
| — | [AI-CV-Match-Test-Cases.pdf](AI-CV-Match-Test-Cases.pdf) | Test cases only (happy path, negative, edge, security, AI quality) |
| — | [tools/test_cases.py](tools/test_cases.py) | Source of the test cases |
| — | [tools/build_pdfs.py](tools/build_pdfs.py) | Regenerates both PDFs from these Markdown sources (`pip install reportlab arabic-reshaper python-bidi`) |

The Markdown files are the source; the PDFs are generated. After editing any file, run `python spec/tools/build_pdfs.py`.

## Decisions already made

| Decision | Choice |
|----------|--------|
| AI provider | Free-tier first: Google Gemini API (model names in env, never hard-coded) |
| Environment | Local in VS Code, pushed to a new GitHub repository |
| API gateway | FastAPI is the single API entry point. No AWS API Gateway in the MVP |
| Orchestration | **LangGraph** `StateGraph`s (analysis + generation) with a Postgres checkpointer. One orchestrated workflow, not multi-agent |
| Vector DB / embeddings | **pgvector** in the same Supabase Postgres; Gemini embeddings (768-d) for CV-chunk retrieval and skill aliases |
| Input | One screen: CV file (PDF/DOCX) + job description (pasted text or URL) |
| Output | One analysis report, one CV workspace, max 3 generations per analysis |
| Languages | English, Arabic, Hebrew (RTL supported end to end) |
| Layout | One page by default; never shrink text below the minimum or drop facts to force it |
| Not in MVP | Accounts/login, payments, job discovery, auto-apply, multi-region infra |

## Non-negotiable product rules

1. **Never invent.** No employer, title, date, degree, skill, metric or achievement may appear in an output unless it is in the uploaded CV.
2. **Evidence before score.** A requirement counts as met only when a CV quote supports it, and the backend checks that the quote really exists in the CV text.
3. **Two separate scores.** *Job Match* (candidate vs job) and *ATS Readiness* (document quality). Neither is presented as a guarantee of a real employer's ATS outcome or a callback.
4. **The API key never leaves the server.**
5. **Candidate data is temporary.** Default retention is 24 hours, and the user can delete it at any time.

## Change control

* Every spec file carries a `Version` line. Bump it when you change the file.
* A pull request that changes behaviour must link the spec section it implements.
* The HR instruction files are versioned separately (`hr-instructions/VERSION`); each generation stores the instruction version it used, so results can be reproduced.
