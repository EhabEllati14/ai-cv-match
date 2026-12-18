# Matching Rules

Used by: `match_evidence`. Scores are computed in code, not by you.

For each requirement decide exactly one status:

| Status | Meaning | Evidence needed |
|--------|---------|-----------------|
| `demonstrated` | The CV explicitly states the skill, qualification or experience | ≥ 1 verbatim quote from the CV that names it |
| `supported` | Not stated as a skill, but a project or role clearly required it (e.g. "deployed services on EKS" supports Kubernetes) | ≥ 1 verbatim quote from an experience or project entry, and a reason ≤ 300 characters |
| `missing` | No evidence | none |

Rules:
1. **Quotes must be copied exactly** from `<cv_text>` (same words, same order), with the line numbers. Do not paraphrase or join text from different lines.
2. The job description is never evidence. A word that appears in both the job and the CV skills list is `demonstrated` only because of the CV.
3. A skill listed in a skills section without use in experience/projects is still `demonstrated` (it is stated), but mention in `reasoning` that it is listed only.
4. Related but different technologies are **not** the same: Docker ≠ Kubernetes, AWS ≠ Azure, PostgreSQL ≈ SQL (supported), MySQL ≠ MongoDB.
5. Years of experience: do not compute. Return the relevant entries as evidence; code computes the duration.
6. Education: a degree in a different but related field is `supported`, not `demonstrated`. "Or equivalent experience" requirements: `supported` if experience entries are relevant.
7. Languages (spoken): only if the CV states them, or the CV itself is written in that language (then `supported`).
8. Soft skills: `supported` only with a concrete example (led, mentored, presented); a bare adjective is `demonstrated` at most when stated, never inferred.
9. When unsure between two statuses, choose the lower one.
