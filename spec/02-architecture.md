# 02 — Architecture

Version: 1.3 · Date: 2026-12-17 · Change: §3.4/§4 provider retries (golden eval): node retry also after the client's own retries; provider Retry-After and daily quota honoured

## 1. Overview

```
 Browser (Next.js app, same origin /api/* rewrite)
        │  HTTPS, httpOnly session cookie
        ▼
 ┌──────────────────────────── FastAPI (single API entry point) ───────────────────────────┐
 │  Middleware: request-id · security headers · CORS allow-list · body-size limit ·         │
 │              rate limiter · session resolver · error envelope                            │
 │                                                                                          │
 │  Routers:  /cv   /jobs   /analyses   /generations   /exports   /session   /health        │
 │                                                                                          │
 │  Services (pure Python, unit-testable):                                                  │
 │   ingest/      file validation · text extraction · OCR fallback · language detection     │
 │   jobs/        SSRF-safe fetcher · HTML → main text · job structuring                    │
 │   llm/         LLMClient protocol · GeminiClient · FakeLLMClient (tests) · budget guard  │
 │   vectors/     chunking · Gemini embeddings · pgvector store · retrieval · skill aliases  │
 │   matching/    evidence verification · embeddings similarity · deterministic scoring     │
 │   optimize/    rewriting · fact-preservation QA · repair loop                            │
 │   render/      DOCX builder · LibreOffice PDF · page count · round-trip text check       │
 │   ats/         rule-based ATS Readiness evaluator                                        │
 │   graph/       LangGraph StateGraphs (analysis, generation) · nodes · edges · checkpoints │
 └───────────────┬───────────────────────────────┬──────────────────────────┬──────────────┘
                 │ SQLAlchemy + psycopg 3         │ Storage API (private)     │ HTTPS
                 ▼                                ▼                           ▼
        Supabase Postgres + pgvector      Supabase Storage bucket        Gemini API
        (RLS on, no anon access;          `cv-files` (24 h TTL)          (generate + embed)
         app tables, vectors, LangGraph
         checkpoints)
```

**Single orchestrated workflow, not multi-agent (decision ADR-001), implemented with LangGraph (ADR-002, §3):** one orchestrator (`graph/`) runs specialised stages in a fixed order: CV parsing → job analysis → matching → gap analysis + recruiter assessment → CV rewriting → ATS & quality validation → document generation. Each stage is one LangGraph node with its own prompt and Pydantic schema. These stages are not autonomous agents: they have no tools, they do not hand work to each other, and the graph's edges (code) decide what runs next. A multi-agent setup would add cost, latency and debugging overhead without adding quality for one candidate + one job. Stages can later be split into separate services behind the same interfaces.

**Why one backend and no separate gateway:** one deployable service handles validation, auth/session, rate limiting and orchestration. A dedicated gateway brings value only when there are several services to route to. The module boundaries above let us split later without rewriting.

## 2. Request flow

### 2.1 Analysis (asynchronous)

```
POST /api/v1/analyses (multipart: cv_file, job_text | job_url, consent=true)
  → validate synchronously (size, magic bytes, exactly one job input, consent)
  → store file (private bucket), insert analysis(status=queued)
  → 202 {analysis_id}
LangGraph analysis graph (thread_id = analysis_id):
  1 extracting_cv     extract text → CandidateProfile (LLM #1, structured)
  2 reading_job       fetch URL if needed → JobProfile (LLM #2, structured)
  3 matching          embed CV chunks → pgvector → top-k chunks per requirement
                      → evidence per requirement (LLM #3) → verify quotes → embeddings tie-break
                      → deterministic scores
  4 writing_report    recruiter assessment (LLM #4) → status=completed
  then, if mode=full, start the generation graph for attempt 1
Client polls GET /api/v1/analyses/{id} every 2 s (exponential backoff after 30 s).
```

### 2.2 Generation (asynchronous, max 3)

```
POST /api/v1/analyses/{id}/generations {instruction?}
  → check attempts_used < 3 and no generation running (row lock) → insert generation(status=queued)
  → 202 {generation_id, attempt_no}
LangGraph generation graph (thread_id = generation_id):
  1 rewriting       OptimizedCV (LLM #5) using HR instructions + previous generation feedback
  2 validating      fact-preservation QA → (repair once via LLM #6 if needed)
  3 rendering       DOCX → PDF → page count → fit loop (design spec) → round-trip text check
  4 scoring         ATS Readiness evaluator → status=completed
```

A generation that ends `failed` because of an infrastructure/provider error is not counted (FR-4.8): `attempts_used` counts only `completed` generations, and the database enforces `attempt_no BETWEEN 1 AND 3`.

## 3. Orchestration with LangGraph (ADR-002)

**Decision:** the two pipelines are LangGraph `StateGraph`s with typed state. LangGraph is the orchestration layer only. Nodes call our own services (`ingest`, `vectors`, `matching`, `optimize`, `render`, `ats`) and our own `LLMClient`; we do not use LangChain model wrappers or LangGraph's prebuilt agents. Reasons:

* Explicit graph = the workflow is visible, testable node by node, and drawable (`graph.get_graph().draw_mermaid()` goes into the docs).
* Conditional edges model our loops cleanly: QA → repair → QA (max 1), render → fit step → render (fit ladder), Mode A/B routing.
* **Postgres checkpointer** (`langgraph-checkpoint-postgres`, `AsyncPostgresSaver`) saves state after every node, so an interrupted job **resumes** from the last finished node instead of starting again (fewer LLM calls, works with free hosts that restart).
* Streaming of node events gives the UI its progress stages.

### 3.1 State

```python
class AnalysisState(TypedDict, total=False):
    analysis_id: str; session_id: str; mode: Literal["full", "analysis_only"]
    output_language: str
    cv_text_numbered: str; candidate: CandidateProfile
    job_text: str; job: JobProfile
    retrieved: dict[str, list[ChunkHit]]          # requirement_id -> top-k CV chunks
    evidence: EvidenceSet; match: MatchResult; assessment: RecruiterAssessment
    error_code: str | None

class GenerationState(TypedDict, total=False):
    generation_id: str; analysis_id: str; attempt_no: int; instruction: str | None
    optimized: OptimizedCV; qa: FactCheckReport; repair_count: int
    fit_step: int; docx_key: str; pdf_key: str; page_count: int
    roundtrip_recall: float; ats: AtsReport; error_code: str | None
```

State stores ids and validated Pydantic models, never raw file bytes (files stay in storage).

### 3.2 Analysis graph

```
START → validate_cv_text ─(no readable text: CV_TEXT_EMPTY)─────────→ fail → END
          │
          ▼
       structure_cv ─(is_cv = false: NOT_A_CV)────────────────────→ fail → END
          │
          ▼
       load_job ─(URL unreadable/blocked)───────────────────────────→ fail → END
                         │
                         ▼
                    structure_job ─(not a job description)──────────→ fail → END
                         │
                         ▼
                    index_cv_chunks  (chunk → embed → upsert pgvector)
                         │
                         ▼
                    retrieve_evidence  (top-k=5 chunks per requirement, cosine, filtered by cv_document_id)
                         │
                         ▼
                    match_evidence (LLM) → verify_evidence → recheck_borderline (LLM, only if needed)
                         │
                         ▼
                    score (deterministic) → assess (LLM) → finalize
                         │
                         ├─(mode = full)──────────→ start_generation (queue attempt 1) → END
                         └─(mode = analysis_only)─→ END
```

### 3.3 Generation graph

```
START → load_context (CandidateProfile, JobProfile, MatchResult, previous generation + findings)
      → rewrite (LLM) → fact_check
            ├─(violations, repair_count = 0)→ repair (LLM) → fact_check
            ├─(violations, repair_count = 1)→ restore_from_source → render_docx
            └─(passed)──────────────────────→ render_docx
      → convert_pdf → count_pages
            ├─(pages > 1 and fit ladder not exhausted)→ apply_fit_step → render_docx
            └─(fits, or ladder exhausted → 2 pages + reason)→ roundtrip_check
      → roundtrip_check ─(recall < 0.98)→ fail(ROUNDTRIP_CHECK_FAILED) → END
      → ats_score → finalize → END
```

### 3.4 Execution, retries and recovery

* Graphs are compiled once at startup with the checkpointer; runs start with `graph.ainvoke(input, config={"configurable": {"thread_id": <id>}})` inside the in-process runner (concurrency limit `WORKER_CONCURRENCY=2`).
* Node retry policy: `RetryPolicy(max_attempts=3, backoff ~5 s, ~10 s)` only for transient errors (provider 429/5xx, timeouts), including the client's `ProviderBusy` (AI_UNAVAILABLE after its own retries), so a provider overload burst can be outlasted. Permanent provider errors and validation errors are not re-run (validation is handled inside the LLM client: one corrective retry).
* Every node updates `status`, `stage`, `updated_at` in the app tables, so polling works after a reload.
* **Resume on restart:** at startup, runs in `running` state are resumed from their last checkpoint (`ainvoke(None, config)`). A run is marked `failed` with `INTERRUPTED` only if resuming fails or it is older than 30 minutes.
* `recursion_limit = 40` guards against loop bugs; both loops have their own counters too.
* Checkpoints contain personal data: they are deleted with the session (`checkpointer.adelete_thread(thread_id)` for every analysis/generation id) and by the retention job.
* Interface `JobQueue` still allows a later move to a real queue (e.g. Redis/RQ or LangGraph Platform) without touching nodes.

### 3.5 Vector store (pgvector)

* `pgvector` extension in the same Supabase Postgres: no extra service, same backups, same RLS, and one cascade deletes everything.
* Embedding model: Gemini embedding model (env `GEMINI_EMBED_MODEL`), `output_dimensionality = 768`, task types `RETRIEVAL_DOCUMENT` (chunks) and `RETRIEVAL_QUERY` (requirements). Vectors are L2-normalised before storage.
* Chunking: one chunk per experience bullet, per project, per education entry, per skills line, and the summary. Each chunk keeps `section`, `entry_id`, `line_start`, `line_end`, so a retrieved chunk maps straight to a verifiable quote.
* Index: HNSW (`vector_cosine_ops`). Queries are always filtered by `cv_document_id` (one CV is ~20–80 chunks, so results are exact and fast).
* `skill_aliases` table (seeded, ~500 technical skills with aliases in en/ar/he and their embeddings) canonicalises job keywords and CV skills (e.g. "K8s" → Kubernetes). It is reference data, not personal data.
* An embedding cache keyed by `sha256(model + dim + text)` avoids paying twice for the same text (shared skills, retries).

## 4. LLM access layer

* `LLMClient` protocol: `generate_structured(prompt_id, inputs, schema) -> BaseModel` and `embed(texts) -> list[vector]`.
* `GeminiClient` uses the official `google-genai` SDK with `response_mime_type="application/json"` and `response_schema=<Pydantic model>`; the returned JSON is validated again with Pydantic.
* Retries: up to 2 on 429/5xx/timeouts with exponential backoff (~3–6 s, ~6–12 s) and jitter, never shorter than the provider's `RetryInfo` delay (up to 65 s; a longer hint gives up). A daily-quota 429 (`QuotaFailure` with a per-day quota) fails at once with `QUOTA_EXHAUSTED`. Validation failures retry once with the validation error appended.
* `BudgetGuard`: counts calls per UTC day in Postgres; refuses new analyses with `QUOTA_EXHAUSTED` before the provider's free limit is reached (`LLM_DAILY_CALL_BUDGET`).
* Model names come from env (`GEMINI_MODEL_FAST`, `GEMINI_MODEL_QUALITY`, `GEMINI_EMBED_MODEL`). `/health/ready` checks that the configured models exist (`models.get`), because model names and free-tier eligibility change over time.
* `FakeLLMClient` returns fixture JSON per prompt id, so every test except the golden evaluation runs offline.

## 5. Frontend structure

```
frontend/src/
  app/
    page.tsx                     input screen
    analysis/[id]/page.tsx       progress → report → CV workspace (tabs)
    privacy/page.tsx             privacy notice
    layout.tsx                   lang/dir, fonts (Noto Sans + Arabic + Hebrew)
  components/  UploadDropzone, JobInput (tabs: text/url), ProgressStepper, ScoreCard,
               CategoryBars, GapList, RecruiterAssessment, GenerationTimeline,
               CvPreview (renders OptimizedCV JSON), CompareView, AtsChecklist, ErrorBanner
  lib/         api.ts (typed fetch, error envelope), types.ts (generated from OpenAPI),
               poll.ts, i18n.ts
```

* Types are generated from FastAPI's OpenAPI schema (`openapi-typescript`) so the frontend and backend cannot drift apart.
* `next.config` rewrites `/api/:path*` to `BACKEND_URL`, so the browser only talks to its own origin: no CORS in production and a first-party cookie.
* The preview is rendered from the OptimizedCV JSON in HTML (fast, accessible); the downloaded PDF is the authoritative layout.

## 6. Repository layout

```
ai-cv-match/
  spec/                     this folder
  backend/
    app/{api,core,services,graph,models,schemas,prompts}/
    hr_instructions/        copy of spec/hr-instructions (synced by a test)
    tests/{unit,integration,security,fixtures}/
    pyproject.toml  uv.lock  Dockerfile
  frontend/
    src/  e2e/  package.json  package-lock.json
  db/migrations/            Alembic
  .github/workflows/ci.yml  lint, type-check, tests, build
  docker-compose.yml        local Postgres + backend (with LibreOffice) for dev
  .env.example
```

## 7. Deployment (free tier)

| Part | Host | Notes |
|------|------|-------|
| Frontend | Vercel Hobby | `BACKEND_URL` env; rewrites to backend |
| Backend | Render free web service, **Docker** | Image includes LibreOffice + Noto fonts; sleeps when idle (cold start ~1 min, shown in UI) |
| Database & storage | Supabase free project | Pauses after inactivity on the free plan; daily cleanup job keeps it active while in use |
| Cleanup | In-process scheduler (hourly) | Deletes rows/files past `expires_at` |

Hosts' free-plan limits change; check them on the day you deploy.

## 8. Configuration (`.env.example`)

```
APP_ENV=development
ALLOWED_ORIGINS=http://localhost:3000
DATABASE_URL=postgresql+asyncpg://...
SUPABASE_URL=...
SUPABASE_SERVICE_ROLE_KEY=...        # backend only
STORAGE_BUCKET=cv-files
GEMINI_API_KEY=...                   # backend only
GEMINI_MODEL_FAST=<flash model id>
GEMINI_MODEL_QUALITY=<pro or flash model id>
GEMINI_EMBED_MODEL=<embedding model id>
EMBED_DIM=768
RETRIEVAL_TOP_K=5
GRAPH_RECURSION_LIMIT=40
LLM_DAILY_CALL_BUDGET=200
MAX_UPLOAD_MB=5
MAX_PDF_PAGES=10
DATA_RETENTION_HOURS=24
WORKER_CONCURRENCY=2
SESSION_SECRET=<32+ random bytes>
LIBREOFFICE_PATH=soffice
```
