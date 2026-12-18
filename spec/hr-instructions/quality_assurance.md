# Quality Assurance Checklist

Run automatically after every generation (06 §6 and §7). A generation is shown to the user only when all blocking checks pass (or were repaired).

| # | Check | Blocking | Implemented as |
|---|-------|----------|----------------|
| 1 | No invented experience | yes | QA-01, QA-05, QA-08 |
| 2 | No fabricated achievements or metrics | yes | QA-06 |
| 3 | No missing original employment history | yes | QA-01 |
| 4 | No inconsistent or changed dates | yes | QA-02, ATS-06 |
| 5 | No unsupported skills | yes | QA-07 |
| 6 | Contact information complete and unchanged | yes | QA-04, ATS-04 |
| 7 | Education unchanged | yes | QA-03 |
| 8 | PDF text extractable and matches intended content | yes | ATS-11 (round-trip ≥ 98 %) |
| 9 | No unreadable font sizes | yes | Renderer minimums + ATS-05 |
| 10 | No accidental second page | no (reported) | ATS-12, fit ladder |
| 11 | Correct language and RTL direction | yes | QA-10 |
| 12 | No placeholders or template text | yes | QA-09 |
| 13 | Length limits | no (auto-trim forbidden; reported) | QA-11, ATS-10 |

Each run produces a `FactCheckReport { passed, violations[{check_id, item_ref, message}] , repaired }` stored with the generation.
