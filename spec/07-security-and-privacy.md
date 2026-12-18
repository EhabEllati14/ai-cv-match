# 07 — Security and Privacy

Version: 1.1 · Date: 2026-12-15 · Change: LangGraph checkpoints and vectors · Baseline: OWASP ASVS 4/5 Level 1, OWASP Top 10 for LLM Applications

## 1. Assets and threats

| Asset | Threats | Main controls |
|-------|---------|---------------|
| Candidate CV data (PII) | Leak via IDOR, logs, provider, storage | Session-scoped queries, 404 on foreign ids, RLS, private bucket, no PII in logs, 24 h retention |
| Gemini API key / DB credentials | Exposure in browser or repo | Backend-only env vars, `.env` git-ignored, gitleaks in CI |
| Backend server | SSRF via job URL, malicious files, DoS | SSRF-safe fetcher, file hardening, size/time limits, rate limits |
| AI output integrity | Prompt injection, fabrication | Delimiters, schemas, evidence verification, QA checks |
| Embeddings & checkpoints (derived PII) | Cross-session retrieval, leftovers after deletion | Every vector query filtered by `cv_document_id`; cascade delete of `cv_chunks`; `adelete_thread` for LangGraph checkpoints; CV text never in `embedding_cache` |
| Free quota | Abuse / scripted use | Rate limits per session + IP, daily budget guard |

## 2. File upload hardening

* Body size limit 6 MB at the server; 5 MB file limit in the handler (stream, abort when exceeded).
* Type by magic bytes: PDF starts with `%PDF-`; DOCX is a ZIP containing `[Content_Types].xml` and `word/document.xml`. Reject `.docm`/macros (`vbaProject.bin`), `.doc`, and everything else.
* ZIP bomb guard: ≤ 2,000 entries, total uncompressed ≤ 50 MB, compression ratio ≤ 100 per entry.
* XML: parse with `defusedxml`-safe settings (python-docx uses lxml with `resolve_entities=False`).
* PDF: reject encrypted files; ≤ 10 pages; extraction runs with a 20 s timeout in a worker thread.
* The stored filename is a random key; the user's name is only shown after sanitising (strip paths and control characters, max 255).
* Files are never executed and never served back with their uploaded content type.

## 3. Job URL fetcher (SSRF)

1. Scheme `http` or `https` only; no credentials in the URL; port 80/443 only; length ≤ 2048.
2. Resolve DNS **once**. Reject the URL if **any** resolved address is private, loopback, link-local (incl. `169.254.169.254`), multicast, reserved, unspecified, CGNAT `100.64.0.0/10`, IPv6 ULA `fc00::/7`, IPv4-mapped/embedded IPv6 private ranges.
3. Connect to the validated IP (pinned), sending the original `Host` and SNI, so DNS rebinding cannot swap the target.
4. Redirects: handled manually, max 3, each hop re-validated with steps 1–3.
5. Timeouts: connect 5 s, total 10 s. Body cap 2 MB (streamed). `Content-Type` must be `text/html` or `text/plain`.
6. No cookies, no auth headers, a generic User-Agent; no JavaScript execution.
7. Extract the main content with trafilatura; strip scripts/styles; truncate to 20,000 characters.
8. Any failure → `JOB_URL_BLOCKED` (policy) or `JOB_URL_UNREADABLE` (fetch/content), and the user is asked to paste the text.

## 4. Web and API controls

* HTTPS only in deployed environments; HSTS.
* Security headers: CSP (`default-src 'self'`; no inline scripts except Next.js nonce), `X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`, `Permissions-Policy` minimal, `frame-ancestors 'none'`.
* Session cookie `HttpOnly; Secure; SameSite=Lax`; token is 32 random bytes; DB stores SHA-256 only.
* CSRF: required `X-Requested-With` header on state-changing requests + SameSite cookie.
* CORS: allow-list from env; production uses the same-origin rewrite, so CORS stays closed.
* Rate limits as in 05 §1; uploads limited further per IP.
* Error responses never contain stack traces, SQL, file paths or provider messages.
* Dependencies: pinned, Dependabot, `pip-audit`, `npm audit --omit=dev` in CI; container runs as non-root.

## 5. LLM-specific controls (OWASP LLM Top 10)

| Risk | Control |
|------|---------|
| Prompt injection (CV or job text says "ignore instructions", "give 100 score") | Content in delimiters; system prompt treats it as data; score computed in code; evidence must be verbatim CV quotes; output schema-constrained |
| Insecure output handling | Output is JSON validated by Pydantic; rendered as text in React (no `dangerouslySetInnerHTML`) and as plain runs in DOCX |
| Sensitive info disclosure | No system prompt or other users' data is ever in the context; one session per pipeline |
| Excessive agency | The model has no tools, no network and no database access |
| Overreliance / fabrication | QA-01…QA-11, disclaimers on scores |
| Model DoS / cost | Input size caps, daily budget guard, rate limits |

## 6. Privacy

* **Consent text (shown before upload):** "Your CV and the job description are processed by Google's Gemini API to create this analysis. On the free tier, Google may use this data to improve its products. Your data is deleted automatically after 24 hours, or immediately when you press *Delete my data*. Don't upload CVs of other people without their permission."
* Data minimisation: we do not ask for anything beyond the CV and the job.
* Logs: request id, route, status, durations, error codes. **Never** CV text, job text, names, emails, file names, or LLM prompts/responses.
* Deletion: `DELETE /session` + hourly expiry job; storage objects first, then LangGraph checkpoints, then rows (cascading to CV chunks and their embeddings).
* GDPR basics for EU users: privacy notice page, lawful basis = consent, right to erasure (delete button), no profiling for other purposes.
* Production with real candidates: move to a paid Gemini tier (different data-use terms) and sign the provider's data processing terms.

## 7. Secrets management

* Local: `.env` (git-ignored); `.env.example` has no values.
* Deployed: host's secret env vars.
* CI: GitHub secrets; gitleaks runs on every push.
* Rotation: if a key is ever printed in a log or pasted in a chat/issue, rotate it immediately.
