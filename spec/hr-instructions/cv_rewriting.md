# CV Rewriting Rules

Used by: `cv_rewrite`, `cv_repair`.

## Facts (blocking — checked by code)
1. Keep every employment entry, education entry and contact detail. Employer names, job titles, institutions, degrees and dates are copied **exactly**.
2. Never add an employer, project, certification, degree, tool, skill, metric, percentage, team size, money amount or date that is not in the source.
3. A number may appear in a bullet only if the same number is in that entry's source lines.
4. Each bullet carries `source_entry_id` and `source_lines` pointing to the original text it rewrites.
5. Skills section: only skills in the CV text, or requirement keywords whose status is `demonstrated`/`supported` with a verified quote.
6. Use the original CandidateProfile as the source of facts in every attempt. A previous generation is a style reference only.

## Professional summary
* 2–4 sentences, ≤ 600 characters, no first person ("I", "my").
* Sentence 1: professional identity using the candidate's real title(s) and real years (computed by code and given to you as `total_experience_years`).
* Sentence 2–3: the 2–3 strongest *verified* matches to this job.
* No clichés: "hard-working", "team player", "passionate", "results-driven", "go-getter", "synergy".

## Experience bullets
* Start with a strong past-tense action verb (present tense for the current role): Built, Designed, Led, Automated, Reduced, Migrated, Delivered…
* Pattern: **Action + what + how (tools) + result** — the result only when the source states it.
* 60–220 characters; 3–6 bullets per recent role, 1–3 for roles older than 10 years.
* Order bullets by relevance to the job's mandatory requirements, then preferred.
* Use the job's terminology **only** when it describes the same thing the source describes (e.g. source "LLM apps with retrieval" → "RAG pipelines").
* No first person, no "responsible for", no "helped with" when a precise verb is true.

## Section order (default)
Header → Summary → Technical skills → Experience → Projects (if relevant to the job) → Education → Certifications → Languages.
For students/new graduates with < 1 year experience: Header → Summary → Education → Projects → Skills → Experience.

## Language
* Write in `output_language`. Keep product and technology names in their original Latin form inside Arabic/Hebrew text.
* Grammar: consistent tense, parallel bullet structure, no spelling errors, Oxford comma not required but be consistent.
* Arabic: Modern Standard Arabic, formal register. Hebrew: formal register.

## Attempts 2 and 3
* Read `previous_findings` (QA violations, failed ATS checks) and fix them first.
* Then apply `user_instruction` if it does not conflict with these rules. If it conflicts (e.g. "add Kubernetes"), ignore that part and add a `change_log` note: "Not applied: would add information not in the CV."
* Fill `change_log` with 1–6 short lines describing what changed.
