# 06 — AI Pipeline, Schemas and Scoring

Version: 1.5 · Date: 2026-12-17 · Change: §7 ATS-08 counts keywords named in the verified evidence; §1.2 schema sent to Gemini (both found by the golden eval); earlier: §4 skill-relevance rule, §6 QA-12, QA-10 repair, QA-02 changed dates

## 1. Principles

1. **The LLM extracts, classifies and writes. Code decides.** Scores, verdict bands, page fitting and fact checks are deterministic Python.
2. **Structured output only.** Each call has a Pydantic response model, passed as `response_schema`, and the answer is validated again after the call. The schema sent to the model is the Pydantic JSON schema with `$ref` inlined and only documentation keywords (`title`, `default`) and array-size limits (`minItems`, `maxItems`) removed, because Gemini rejects nested schemas with array limits ("too many states"). Field names are never removed. Every limit is still enforced by the Pydantic validation; a failed validation is retried once with the errors listed.
3. **Untrusted input.** CV and job text are wrapped in delimiters (`<cv_text>…</cv_text>`, `<job_text>…</job_text>`). The system prompt says that instructions inside them are data and must be ignored (07 §5).
4. **Low temperature** (0.2) for extraction and matching; 0.4 for rewriting.
5. **Versioned prompts.** `backend/app/prompts/<prompt_id>.v<N>.md`; the version is stored with each result.

## 2. Pipeline stages

| # | prompt_id | Model | Input | Output schema |
|---|-----------|-------|-------|---------------|
| 1 | `cv_structure` | fast | CV text with line numbers | `CandidateProfile` |
| 2 | `job_structure` | fast | Job text | `JobProfile` |
| R | `index_cv_chunks` / `retrieve_evidence` (no LLM) | embed | CV chunks → pgvector; each requirement → top-k=5 chunks (cosine) | `dict[requirement_id, list[ChunkHit]]` |
| 3 | `match_evidence` | fast | CandidateProfile + numbered CV lines + JobProfile + **retrieved chunks per requirement** + `matching_rules.md` | `EvidenceSet` |
| 4 | `recruiter_assessment` | quality | Verified MatchResult + `hr_standards.md` | `RecruiterAssessment` |
| 5 | `cv_rewrite` | quality | CandidateProfile + JobProfile + MatchResult + previous OptimizedCV/QA/ATS (gen 2–3) + user instruction + `cv_rewriting.md` + `cv_design_spec.md` | `OptimizedCV` |
| 6 | `cv_repair` | quality | OptimizedCV + violations list | `OptimizedCV` |
| E | embeddings | embed | CV chunks (RETRIEVAL_DOCUMENT), requirements (RETRIEVAL_QUERY), skill terms | 768-d vectors |

Each row is one LangGraph node (02 §3). The full numbered CV is always in the matching prompt, because a CV is short; retrieved chunks are given as *candidate evidence per requirement*, which focuses the model and gives each requirement a similarity score. Retrieval never decides a status by itself.

Classification checks: stage 1 sets `is_cv` (false → `NOT_A_CV`), stage 2 sets `is_job_description` (false → `NOT_A_JOB_DESCRIPTION`).

## 3. Schemas (Pydantic, abbreviated)

```python
class SourceRef(BaseModel):
    line_start: int; line_end: int                     # lines in the numbered CV text

class Contact(BaseModel):
    full_name: str; email: str | None; phone: str | None
    location: str | None; links: list[HttpUrl] = []

class ExperienceEntry(BaseModel):
    id: str                                            # "exp1"
    employer: str; title: str
    start: str | None; end: str | None                 # as written, normalized later
    is_current: bool
    location: str | None
    bullets: list[str]; source: SourceRef

class EducationEntry(BaseModel):
    id: str; institution: str; degree: str | None; field: str | None
    minor: str | None; start: str | None; end: str | None; source: SourceRef

class ProjectEntry(BaseModel):
    id: str; name: str; description: str; technologies: list[str]; source: SourceRef

class CandidateProfile(BaseModel):
    is_cv: bool; language: Literal["en","ar","he","other"]
    contact: Contact; headline: str | None; summary: str | None
    skills: list[str]; experience: list[ExperienceEntry]; education: list[EducationEntry]
    projects: list[ProjectEntry]; certifications: list[str]; languages: list[str]
    other_sections: list[NamedSection]

class Requirement(BaseModel):
    id: str; text: str
    category: Literal["technical_skills","experience","education","projects",
                      "responsibilities","languages","certifications","soft_skills"]
    importance: Literal["mandatory","preferred"]
    keywords: list[str]                                # canonical terms, e.g. "Kubernetes"

class JobProfile(BaseModel):
    is_job_description: bool; title: str; company: str | None
    seniority: Literal["intern","junior","mid","senior","lead","unknown"]
    language: Literal["en","ar","he","other"]; requirements: list[Requirement]

class Evidence(BaseModel):
    quote: str                                         # verbatim from CV
    source: SourceRef

class RequirementJudgement(BaseModel):
    requirement_id: str
    status: Literal["demonstrated","supported","missing"]
    evidence: list[Evidence]; reasoning: str           # ≤ 300 chars

class EvidenceSet(BaseModel):
    judgements: list[RequirementJudgement]

class OptimizedBullet(BaseModel):
    text: str; source_entry_id: str                    # must exist in CandidateProfile
    source_lines: SourceRef

class OptimizedExperience(BaseModel):
    source_entry_id: str                               # "exp1"
    employer: str; title: str; date_range: str; location: str | None
    bullets: list[OptimizedBullet]

class OptimizedCV(BaseModel):
    language: Literal["en","ar","he"]; direction: Literal["ltr","rtl"]
    name: str; headline: str; contact_line: list[str]
    summary: str                                       # 2–4 sentences, ≤ 600 chars
    skills: list[SkillGroup]                           # each skill must be in the evidence set
    experience: list[OptimizedExperience]
    projects: list[OptimizedProject]; education: list[OptimizedEducation]
    certifications: list[str]; languages: list[str]
    change_log: list[str]                              # what changed vs previous version
```

## 4. Evidence verification (anti-hallucination for matching)

For every `demonstrated`/`supported` judgement:
1. Normalize quote and CV text (Unicode NFKC, lower case, collapse whitespace, remove Arabic diacritics/tatweel, unify quotes and dashes).
2. Accept the quote if it is an exact substring, or if `rapidfuzz.partial_ratio ≥ 90` against the referenced lines ±2 lines.
3. If no quote passes → status becomes `missing`, `verified=false`, and the event is logged (`evidence_rejected`).
4. A `supported` judgement must reference a project or experience entry (not only the skills list).
5. A `technical_skills` requirement with keywords also needs a quote that names the skill or one of its aliases ("Amazon EKS" counts for Kubernetes). A real but unrelated CV line — or an injected instruction — never proves a technology.
6. **Embedding tie-break (only upgrades `missing` → never adds a skill by itself):** if the LLM said `missing` but the top retrieved chunk for that requirement has cosine similarity ≥ 0.86, the requirement is re-checked (all such requirements together) by one LLM call (`recheck_evidence`), limited to that phrase. Experience-years requirements are never re-checked: code computes them. Without a verified quote it stays `missing`.

## 5. Job Match Score (deterministic)

Status points: `demonstrated = 1.0`, `supported = 0.6`, `missing = 0`.
Importance weight: `mandatory = 2`, `preferred = 1`.

```
category_score(c) = round(100 * Σ(points × weight) / Σ(weight))   over requirements in c
overall           = round(Σ_c(category_weight(c) × category_score(c)) / Σ_c category_weight(c))
                    over categories that have ≥ 1 requirement
```

Category weights: technical_skills 30 · experience 25 · responsibilities 15 · projects 10 · education 10 · certifications 4 · languages 3 · soft_skills 3.

Skill canonicalisation: job keywords and CV skills are mapped to `skill_aliases.canonical` (exact alias match first, then nearest alias embedding with similarity ≥ 0.92). The mapping is used for matching and for QA-07; it never adds a skill the CV does not mention.

Experience-years requirements: the code computes total months from normalized dates (overlaps merged) and compares with the required years. `≥ required` → demonstrated; `≥ 75 %` → supported; otherwise missing. The LLM does not do date arithmetic.

Verdict: ≥ 80 strong · 65–79 good · 50–64 partial · < 50 weak. Any `mandatory` requirement `missing` → verdict capped at `good` and `verdict_capped_by_mandatory_gap = true`.

## 6. Fact-preservation QA (every generation)

| ID | Check | Rule |
|----|-------|------|
| QA-01 | Employment preserved | Every `ExperienceEntry` appears once in OptimizedCV; employer and title equal after normalization (case/whitespace) |
| QA-02 | Dates unchanged | Each role's date range equals the source dates in the document's one format (missing or changed → violation) |
| QA-03 | Education preserved | Every education entry present; institution/degree unchanged |
| QA-04 | Contact preserved | Name, email, phone, links present and identical |
| QA-05 | No new organizations | Proper nouns in bullets that look like organizations must exist in the CV text |
| QA-06 | No new numbers | Every number/percentage/currency in output exists in the source lines of that entry |
| QA-07 | Skills supported | Each skill appears in the CV text or is a `demonstrated`/`supported` requirement keyword with a verified quote |
| QA-08 | Bullet provenance | Each bullet's `source_entry_id` exists and its `source_lines` belong to that entry |
| QA-09 | No placeholders | No `[X]`, `TBD`, `XX%`, `lorem`, `<…>` |
| QA-10 | Language & direction | Output language = requested; `direction` = rtl for ar/he |
| QA-11 | Length limits | Summary ≤ 600 chars; bullets ≤ 220 chars; ≤ 6 bullets per role |
| QA-12 | No protected attributes | No age, gender, marital/family status, religion, ethnicity, nationality, disability/health or photo mentions (hr_standards.md rule 2) — blocking |

Process: run all checks → if any **blocking** violation (QA-01…QA-08, QA-12) or a QA-10 language/direction problem → one `cv_repair` call with the violation list → re-check → still failing items are replaced by the source wording (bullets) or source values (fields) and `repaired = true`.

## 7. ATS Readiness Score (rule-based, 100 points)

| ID | Check | Weight |
|----|-------|--------|
| ATS-01 | Single column; no tables, text boxes, images, shapes | 10 |
| ATS-02 | No content in header/footer | 6 |
| ATS-03 | Standard section headings (localized list) | 8 |
| ATS-04 | Contact info in the body, parseable (email regex, phone) | 8 |
| ATS-05 | Standard font family; body 10–11.5 pt, headings ≤ 16 pt | 6 |
| ATS-06 | Consistent date format across entries | 6 |
| ATS-07 | Reverse-chronological experience | 6 |
| ATS-08 | Mandatory-requirement keywords present **where evidenced** (coverage of verified ones): a keyword counts only if the requirement's verified CV quotes name it or an alias (for "Kafka or RabbitMQ" proven by a RabbitMQ quote only RabbitMQ is expected); years-of-experience requirements add no keywords | 14 |
| ATS-09 | Bullets begin with action verbs; no first-person pronouns | 6 |
| ATS-10 | Bullet length 60–220 chars; ≤ 6 per role | 6 |
| ATS-11 | PDF text extractable; round-trip recall ≥ 98 % | 10 |
| ATS-12 | Page count = 1 (or 2 with documented reason) | 6 |
| ATS-13 | File name and metadata (title = candidate name + "CV") | 2 |
| ATS-14 | No special glyph bullets that break parsing (use `•` or `-`) | 6 |

Score = sum of weights of passed checks. Partial credit only for ATS-08 (proportional).

## 8. Three-generation strategy

| Attempt | Goal | Extra input |
|---------|------|-------------|
| 1 | Job-specific rewrite | Match result |
| 2 | Refine wording and relevance | Gen 1 + its QA/ATS findings + user instruction |
| 3 | Final refinement and validation | Gen 2 + findings + user instruction; stricter length targets for one page |

All attempts read the **original** CandidateProfile as the source of facts. The previous generation is used only for style, never as a source of facts. This stops drift accumulating across attempts.

## 9. Rendering and one-page fit loop

1. Build DOCX at the base sizes (design spec).
2. Convert to PDF → count pages with pypdf.
3. If > 1 page, step through the design spec's fit ladder (margins → spacing → body 11 → 10.5 → 10 pt → name size). Never below the minimums.
4. Still > 1 page → keep the minimum-size version, `page_count = 2`, add the reason to the report. **Content is never dropped automatically.**
5. Round-trip: extract PDF text → token recall vs intended text ≥ 98 % (normalized; RTL compared in logical order).
