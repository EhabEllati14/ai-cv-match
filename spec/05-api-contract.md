# 05 — API Contract (v1)

Version: 1.0 · Date: 2026-12-15 · Base path: `/api/v1` · Format: JSON (UTF-8) unless stated

## 1. Conventions

* **Session:** the first `POST /session` sets cookie `cvm_session` (`HttpOnly; Secure; SameSite=Lax; Path=/api`; 24 h). Every other endpoint needs it; without it → `401 SESSION_REQUIRED`.
* **CSRF:** state-changing requests need header `X-Requested-With: cvm-web`. A cross-site form cannot set a custom header, and `SameSite=Lax` blocks cross-site cookie POSTs.
* **Request id:** every response has `X-Request-Id`; errors include it.
* **Error envelope** (all 4xx/5xx):
  ```json
  { "error": { "code": "JOB_URL_UNREADABLE", "message": "We could not read that page. Please paste the job description.", "request_id": "…", "details": {} } }
  ```
* **Ownership:** a resource that belongs to another session returns `404 NOT_FOUND`.
* **Rate limits** (per session; per IP in brackets): `POST /analyses` 5/hour [10/hour]; `POST /generations` 10/hour; downloads 60/hour; everything else 120/min. Response `429 RATE_LIMITED` with `Retry-After`.

## 2. Endpoints

### `POST /session`
Creates or refreshes the anonymous session. Response `200 {"expires_at": "…"}`.

### `DELETE /session`
Deletes the session and **all** data (rows + files). Response `204`. Clears the cookie.

### `POST /analyses`  — `multipart/form-data`
| Field | Type | Rule |
|-------|------|------|
| `cv_file` | file | PDF or DOCX, ≤ 5 MB, magic bytes checked |
| `job_text` | string | 300–20,000 chars, or omitted |
| `job_url` | string | valid http(s) URL ≤ 2048 chars, or omitted |
| `consent` | `"true"` | required |
| `output_language` | `auto` \| `en` \| `ar` \| `he` | optional, default `auto` (= CV language) |
| `mode` | `full` \| `analysis_only` | optional, default `full` (FR-0). `analysis_only` does not start generation 1 |

Exactly one of `job_text` / `job_url`. Response `202`:
```json
{ "analysis_id": "uuid", "status": "queued", "poll_after_ms": 2000 }
```

### `GET /analyses/{id}`
```json
{
  "id": "uuid", "status": "running", "stage": "matching", "error": null,
  "result": null
}
```
When `status = completed`, `result`:
```json
{
  "match_score": 78, "verdict": "good", "verdict_capped_by_mandatory_gap": true,
  "categories": [ {"category": "technical_skills", "score": 92, "requirements_count": 9} ],
  "requirements": [
    {"id": "r1", "text": "3+ years Python", "category": "experience", "importance": "mandatory",
     "status": "demonstrated", "evidence": [{"quote": "Python developer since 2021", "section": "experience"}],
     "verified": true}
  ],
  "strengths": [ {"title": "Production RAG pipelines", "evidence_ref": ["r4", "r7"]} ],
  "gaps": [ {"requirement_id": "r9", "importance": "mandatory", "advice": "…"} ],
  "assessment": {"summary": "…", "recommendations": ["…"], "verify_in_interview": ["…"]},
  "job": {"title": "AI Engineer", "seniority": "mid", "language": "en"},
  "candidate": {"name": "…", "language": "en"},
  "generation_ids": ["uuid"]
}
```

### `POST /analyses/{id}/generations`
Body `{"instruction": "optional, ≤ 500 chars"}`. Response `202 {"generation_id", "attempt_no", "status": "queued"}`.
Errors: `409 GENERATION_IN_PROGRESS`, `409 ATTEMPTS_EXHAUSTED`, `409 ANALYSIS_NOT_READY`.

### `GET /generations/{id}`
```json
{
  "id": "uuid", "attempt_no": 2, "status": "completed", "stage": "done", "error": null,
  "repaired": false,
  "optimized_cv": { "...": "OptimizedCV, see 06 §3" },
  "qa": {"passed": true, "violations": []},
  "ats": {"score": 94, "checks": [{"id": "ATS-01", "label": "Single-column layout", "passed": true, "weight": 10}]},
  "page_count": 1, "is_selected": false,
  "downloads": {"pdf": "/api/v1/generations/{id}/download?format=pdf", "docx": "…"}
}
```

### `GET /analyses/{id}/generations`
List (attempt order) with summary fields: `id, attempt_no, status, ats_score, page_count, is_selected, created_at`, plus `attempts_used` and `attempts_left`.

### `POST /generations/{id}/select`
Marks the generation as the selected one (unselects others). `200`.

### `GET /generations/{id}/download?format=pdf|docx`
Streams the file. Headers: `Content-Disposition: attachment; filename="<Name>_CV_<JobTitle>.pdf"` (ASCII-safe + RFC 5987 `filename*` for Arabic/Hebrew), `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`. `409 EXPORT_NOT_READY` if rendering has not finished.

### `GET /health/live` · `GET /health/ready`
`live` → `200` always. `ready` → checks DB, storage, LibreOffice binary, LLM model availability (cached 5 min). No secrets in the output.

## 3. Error codes

| HTTP | Code | When |
|------|------|------|
| 400 | `VALIDATION_ERROR` | Field rules violated (details list the fields) |
| 400 | `JOB_INPUT_CONFLICT` | Both or neither of `job_text` / `job_url` |
| 400 | `CONSENT_REQUIRED` | `consent` missing/false |
| 401 | `SESSION_REQUIRED` | No/invalid/expired session cookie |
| 403 | `CSRF_HEADER_MISSING` | State-changing request without `X-Requested-With` |
| 404 | `NOT_FOUND` | Unknown id or another session's id |
| 409 | `ANALYSIS_NOT_READY`, `GENERATION_IN_PROGRESS`, `ATTEMPTS_EXHAUSTED`, `EXPORT_NOT_READY` | State conflicts |
| 413 | `FILE_TOO_LARGE` | > 5 MB (also enforced at the proxy/body limit) |
| 415 | `UNSUPPORTED_FILE_TYPE` | Not a real PDF/DOCX (incl. `.doc`, `.docm`, renamed files) |
| 422 | `FILE_ENCRYPTED`, `TOO_MANY_PAGES`, `CV_TEXT_EMPTY`, `FILE_CORRUPT`, `NOT_A_CV`, `NOT_A_JOB_DESCRIPTION` | File/content can be read but cannot be used |
| 422 | `JOB_URL_BLOCKED` | URL points to a private/forbidden address, port or scheme |
| 422 | `JOB_URL_UNREADABLE` | Fetch failed, login wall, non-HTML, too little text |
| 429 | `RATE_LIMITED` | Limits in §1 |
| 503 | `QUOTA_EXHAUSTED` | Daily LLM budget reached |
| 503 | `AI_UNAVAILABLE` | Provider errors after retries |
| 500 | `INTERNAL_ERROR` | Unexpected; message is generic, details only in logs |

Asynchronous failures are reported in `GET` responses as `status: "failed"` with `error.code` from this table, or `INTERRUPTED`, `RENDER_FAILED`, `ROUNDTRIP_CHECK_FAILED`.
