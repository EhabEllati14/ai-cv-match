# 01 — Product Requirements

Version: 1.0 · Status: Approved for MVP build · Date: 2026-12-15

## 1. Problem

Candidates send one generic CV to many jobs. Recruiters and ATS parsers screen in seconds, so a qualified candidate is often rejected because:
* the relevant evidence is buried or phrased differently from the job's language,
* the document is hard to parse (columns, tables, text in images, headers/footers),
* the candidate cannot tell which requirements they actually miss.

## 2. Users

| Persona | Need |
|---------|------|
| Job seeker (primary) | Understand fit for one job and receive an honest, tailored, well-formatted CV |
| Career coach (secondary) | Run the same flow for a client and compare versions |

## 3. User journey (one screen in, three result areas out)

1. **Input screen** — upload a CV (PDF or DOCX, ≤ 5 MB, ≤ 10 pages), and either paste the job description or give a job URL. Tick the consent box. Press **Analyze and optimize my CV**.
2. **Progress** — staged progress: *Reading CV → Reading job → Matching → Writing report*.
3. **Compatibility report** — overall Job Match Score, category breakdown, strengths, gaps (mandatory vs preferred), recruiter assessment.
4. **CV workspace** — Generation 1 is created automatically. The user can create Generation 2 and 3, each refining the previous one, optionally with a short instruction (≤ 500 characters). Each generation shows its ATS Readiness Score and QA results.
5. **Compare & download** — side by side comparison, select one, download DOCX and PDF.
6. **Delete my data** — one button removes all stored data for the session immediately.

## 4. Functional requirements

### FR-0 Workflow modes
* FR-0.1 **Mode A — Automatic (default, `mode=full`)**: all stages run, then Generation 1 starts automatically.
* FR-0.2 **Mode B — Custom**:
  * `mode=analysis_only`: CV parsing, job analysis, matching, gaps and recruiter assessment only. No generation starts. The user can start one later from the report with *Optimize my CV*, which reuses the stored, validated CandidateProfile, JobProfile and MatchResult and does not parse anything again.
  * *Refine an existing version*: Generations 2 and 3 (FR-4.2).
* FR-0.3 "Rewrite only" without matching is **not** offered: the rewrite rules allow skills and keywords only when matching has verified them (06 §6, QA-07). Skipping matching would remove the main anti-fabrication guard. In the UI, a rewrite always reuses the existing analysis.
* FR-0.4 Stages already completed for an analysis are never run again; their stored results are reused.

### FR-1 CV upload
* FR-1.1 Accept `.pdf` and `.docx` only. Validate by **magic bytes**, not only by extension or MIME type.
* FR-1.2 Reject: > 5 MB, > 10 pages, encrypted/password-protected PDF, `.doc`, `.docm`, empty file, file with < 200 extractable characters after OCR fallback.
* FR-1.3 Extract text with structure (headings, bullets, reading order). Scanned PDFs (no text layer) go to the OCR fallback (Gemini document understanding).
* FR-1.4 Convert extracted text into a structured **CandidateProfile** (see 06). Every field keeps a pointer to its source text span.
* FR-1.5 Detect document language (en / ar / he / other). "Other" is accepted for analysis but the UI warns that output quality is only guaranteed for en/ar/he.

### FR-2 Job input
* FR-2.1 Pasted text: 300 – 20,000 characters.
* FR-2.2 URL: `http`/`https` only, fetched through the SSRF-safe fetcher (07 §3). If the page needs login, is blocked, is not HTML, or yields < 300 characters of job text, return `JOB_URL_UNREADABLE` and ask the user to paste the text.
* FR-2.3 Exactly one of text or URL must be provided.
* FR-2.4 Produce a structured **JobProfile**: title, seniority, requirements list where each requirement is classified `mandatory` or `preferred` and given a category (`technical_skills`, `experience`, `education`, `projects`, `responsibilities`, `languages`, `certifications`, `soft_skills`).

### FR-3 Matching & compatibility report
* FR-3.1 For each job requirement, decide one status:
  * `demonstrated` — explicitly stated in the CV;
  * `supported` — indirectly supported (e.g. a project that clearly uses the skill);
  * `missing` — no evidence in the CV.
* FR-3.2 `demonstrated` and `supported` need at least one verbatim CV quote. The backend verifies each quote against the CV text (06 §4). A failed check downgrades the requirement to `missing`.
* FR-3.3 A skill is **never** credited because the job description mentions it.
* FR-3.4 Compute category scores and the overall Job Match Score deterministically in code (06 §5). The LLM never outputs the final number.
* FR-3.5 Report sections: Match analysis (per category %), Strengths (evidence-backed), Gaps (mandatory first), Recruiter assessment (verdict + recommendations + "verify in interview" items).
* FR-3.6 Verdict bands: ≥ 80 Strong match · 65–79 Good match · 50–64 Partial match · < 50 Weak match. If any mandatory requirement is missing, the verdict is capped at "Good match".

### FR-4 CV optimization (generations)
* FR-4.1 Maximum **3 generations per analysis**, enforced in the database.
* FR-4.2 Generation 1 rewrites the CV for the job. Generations 2 and 3 take as input the previous generation, its QA/ATS findings, and the optional user instruction.
* FR-4.3 Rewriting follows the HR instruction set in `hr-instructions/`.
* FR-4.4 Output is a structured **OptimizedCV** (06 §3), never free-form text.
* FR-4.5 The fact-preservation checks (06 §6) must pass before a generation is shown. On failure: one automatic repair attempt with the violations as feedback; if it still fails, the offending items are replaced by their original wording and the generation is flagged `repaired`.
* FR-4.6 All original employment entries, education entries and contact details are preserved. Ordering may change only inside the rules of `cv_design_spec.md`.
* FR-4.7 Quantified results appear only if the number exists in the original CV.
* FR-4.8 A failed generation (provider error, timeout) does **not** use up an attempt.

### FR-5 Rendering & export
* FR-5.1 Render DOCX with `python-docx` following `cv_design_spec.md`: single column, no tables, no text boxes, no images, no header/footer content, selectable text.
* FR-5.2 Convert to PDF with LibreOffice headless.
* FR-5.3 One page by default. If the content does not fit at the minimum sizes, render two pages and tell the user why; never go below 10 pt body text.
* FR-5.4 Arabic/Hebrew: right-to-left paragraphs, correct bidi for mixed Latin terms, a font that covers the script.
* FR-5.5 Round-trip check: extract text from the generated PDF and compare it with the intended content (≥ 98 % token recall). A failure blocks the download and is logged.

### FR-6 ATS Readiness Score
* FR-6.1 Computed by our own rule-based evaluator (06 §7), shown with each check's pass/fail.
* FR-6.2 Always shown with the disclaimer: "Measures formatting and content checks in our own evaluator. It is not a score from any employer's ATS."

### FR-7 Data control
* FR-7.1 Anonymous session (httpOnly cookie). No account in the MVP.
* FR-7.2 Default retention: 24 hours, after which a scheduled job hard-deletes rows and files.
* FR-7.3 `DELETE /api/v1/session` removes everything immediately.
* FR-7.4 Consent checkbox before upload, linking to the privacy notice that explains the AI provider's data terms (free-tier data may be used by the provider to improve products).

## 5. Non-functional requirements

| ID | Requirement | Target |
|----|-------------|--------|
| NFR-1 | Analysis latency (upload → report) | p50 ≤ 45 s, p95 ≤ 90 s |
| NFR-2 | Generation latency (one generation incl. render) | p50 ≤ 40 s, p95 ≤ 80 s |
| NFR-3 | Availability (MVP) | Best effort on free hosting; cold start is acceptable and shown in the UI |
| NFR-4 | Security | OWASP ASVS L1 controls in 07; zero secrets in the repo or the browser |
| NFR-5 | Accessibility | WCAG 2.2 AA for the web UI (keyboard, contrast, labels, `dir` handling) |
| NFR-6 | Cost | 0 USD within free quotas; a daily LLM call budget guard returns `QUOTA_EXHAUSTED` instead of failing silently |
| NFR-7 | Observability | Structured JSON logs with request id; no CV/job content in logs |
| NFR-8 | Reproducibility | Each analysis/generation stores model name, prompt version, HR instruction version |
| NFR-9 | Fabrication rate | 0 unsupported facts on the golden set (release gate, 09 §5) |
| NFR-10 | Browser support | Latest Chrome, Edge, Firefox, Safari; mobile layout ≥ 360 px |

## 6. Scope

**In:** everything in §4.
**Out (later versions):** accounts and saved history across devices, payments, cover letters, job search, auto-apply, LinkedIn import, team workspaces, paid-model switch UI.

## 7. Success metrics (for the demo and the first users)

* 100 % of golden-set cases pass the fabrication checks.
* Job Match category agreement with the human labels on the golden set ≥ 85 %.
* ATS Readiness ≥ 90 for every generated CV in the golden set.
* Every generated PDF is one page when the source CV fits in one page at the minimum sizes.
