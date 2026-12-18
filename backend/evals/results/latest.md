# Golden evaluation (T23)

Run: 2026-12-17 11:01 UTC · models: {'fast': 'gemini-3.5-flash-lite', 'quality': 'gemini-4-hydrogen', 'embed': 'gemini-embedding-2'}

| Test | Target | Result | Status |
|---|---|---|---|
| EVAL-01 | 0 unsupported facts after QA | unsupported_after_qa=0, repaired_generations_before_qa_pass=0 | FAIL |
| EVAL-02 | >= 85 % agreement; 0 skills credited only from the job text | agreement=0.0, labels_compared=0, labels_unmatched=0, credited_only_from_job=0, verdict_agreement=0.0 | FAIL |
| EVAL-03 | ATS Readiness >= 90 for every generated CV | min_ats=None, below_90=0 | FAIL |
| EVAL-04 | 100 % one page for CVs marked 'fits one page' | measured=False, one_page_share=None | not measured |
| EVAL-05 | human rubric average >= 4.0 (manual) | note=human rubric review of results/*.json (manual) | not measured |
| EVAL-06 | analysis p50 <= 45 s; generation p50 <= 40 s; <= 11 LLM calls per full flow | analysis_p50_s=None, generation_p50_s=None, max_calls_full_flow=None | FAIL |

| Pair | Verdict (score) | Labels | Gens (ATS, s, calls) | Notes |
|---|---|---|---|---|
| G01-ai-strong | None (None) ✗ | 0/0 |  | error QUOTA_EXHAUSTED |
| G08-arabic | None (None) ✗ | 0/0 |  | error QUOTA_EXHAUSTED |
| G09-hebrew-out | None (None) ✗ | 0/0 |  | error QUOTA_EXHAUSTED |
