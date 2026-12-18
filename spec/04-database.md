# 04 — Database Design

Version: 1.2 · Date: 2026-12-16 · Change: analyses.mode, output_language, job_url · DDL: [db/001_init.sql](db/001_init.sql), [db/002_analysis_options.sql](db/002_analysis_options.sql)

## 1. Entity overview

```
sessions 1───* cv_documents 1───* analyses *───1 job_postings
                                  │
                                  ├──* generations 1───* exports
                                  │
cv_documents 1───* cv_chunks (text + embedding vector(768))

skill_aliases (reference data + embeddings)   embedding_cache (keyed by text hash)
llm_calls (usage + audit, no content)         daily_usage (budget guard)
langgraph.* checkpoint tables (thread_id = analysis/generation id)
```

| Table | Purpose | Contains personal data? |
|-------|---------|-------------------------|
| `sessions` | Anonymous browser session (token **hash** only) | No (IP is hashed) |
| `cv_documents` | Uploaded file metadata, extracted text, CandidateProfile JSON | **Yes** |
| `job_postings` | Job source (text or URL), extracted text, JobProfile JSON | No |
| `analyses` | Status, match result JSON, scores | Yes (derived) |
| `generations` | Attempt 1–3, OptimizedCV JSON, QA + ATS results | **Yes** |
| `exports` | Storage keys of rendered DOCX/PDF | Yes (files) |
| `cv_chunks` | CV chunks (bullet/project/entry) with section, entry id, line range and 768-d embedding | **Yes** |
| `skill_aliases` | Canonical skill, aliases (en/ar/he), embedding | No |
| `embedding_cache` | Embedding by `sha256(model+dim+text)`; only for job requirements and skill terms, **never CV text** | No |
| `langgraph.checkpoints*` | Graph state per run (created by the LangGraph checkpointer) | **Yes** |
| `llm_calls` | Model, prompt id/version, tokens, latency, outcome; **no prompt text** | No |
| `daily_usage` | LLM call counter per UTC day | No |

## 2. Key rules enforced by the database

* `generations (analysis_id, attempt_no)` is unique and `attempt_no BETWEEN 1 AND 3` → a fourth attempt is impossible even with a race.
* Only one active generation per analysis: partial unique index on `analysis_id WHERE status IN ('queued','running')`.
* Every row with personal data has `expires_at`; all child rows cascade-delete from `sessions`, so one delete removes everything.
* Status columns use Postgres enums, so invalid states cannot be stored.
* Scores are `smallint CHECK (score BETWEEN 0 AND 100)`.

## 3. Retention

* `sessions.expires_at = created_at + DATA_RETENTION_HOURS` (default 24 h), extended on activity up to a hard maximum of 72 h.
* Hourly cleanup: delete storage objects for expired sessions, delete their LangGraph checkpoints (`adelete_thread` for each analysis/generation id), then `DELETE FROM sessions WHERE expires_at < now()` (cascades to `cv_chunks`).
* `llm_calls` and `daily_usage` contain no personal data and are kept for 90 days for cost and quality analysis.

## 4. Security

* `cv_chunks` similarity queries always include `WHERE cv_document_id = :id`: one session's vectors can never be returned for another.
* RLS enabled on every table (including `langgraph` schema tables), and no policies are granted to `anon`/`authenticated`. Supabase's public keys therefore read nothing; only the backend's DB role can.
* The backend scopes every query by `session_id`. A request for another session's id returns **404** (not 403), so ids are not revealed.
* Primary keys are UUIDv4 (not guessable). Session tokens are 32 random bytes; only the SHA-256 hash is stored.

## 5. JSON columns

The JSON columns (`profile`, `match_result`, `optimized_cv`, `qa_report`, `ats_report`) store the validated Pydantic models from 06, together with `schema_version`, so that old rows can still be read after a schema change.
