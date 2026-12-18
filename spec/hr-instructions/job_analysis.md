# Job Analysis Rules

Used by: `job_structure`.

1. Decide `is_job_description`. A job description names a role and at least two duties or requirements. Marketing pages, company "about" pages, login pages and listings of many jobs are **not** job descriptions.
2. Extract the job title as written; do not upgrade or translate it.
3. Seniority: from explicit words (junior, senior, lead, intern, "X+ years"); otherwise `unknown`.
4. Split requirements into **atomic** items: "Python and FastAPI" becomes two requirements.
5. Importance:
   * `mandatory`: "must", "required", "minimum", "you have", items under a *Requirements / Qualifications / What you bring* heading.
   * `preferred`: "nice to have", "bonus", "plus", "preferred", "ideally", items under *Nice to have*.
   * If unclear, use `mandatory` for items under the main requirements list and `preferred` otherwise.
6. Category: choose exactly one of the 8 categories. Duties ("you will build…") are `responsibilities`. Years of experience are `experience`. Degrees are `education`.
7. `keywords`: canonical names (e.g. "K8s" → "Kubernetes", "JS" → "JavaScript"), max 3 per requirement.
8. Ignore benefits, salary, company boilerplate, and EEO statements.
9. At most 40 requirements; merge near-duplicates.
10. Language: report the job's language; do not translate requirement text.
