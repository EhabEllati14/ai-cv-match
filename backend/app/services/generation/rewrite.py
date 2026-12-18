"""`cv_rewrite` and `cv_repair` calls (spec 06 §3, §6, §8). Facts are re-imposed by code afterwards.

Every attempt reads the ORIGINAL CandidateProfile as the source of facts; the previous attempt
is given only as style input with its findings, so drift cannot accumulate (GEN-09).
"""

import json
from dataclasses import dataclass

from app.prompts import CV_REPAIR, CV_REWRITE, PROMPT_VERSION, tag
from app.schemas.ai import AtsReport, CandidateProfile, JobProfile, MatchResult, OptimizedCV, OutLang
from app.services.llm.client import LLMClient

ATTEMPT_GOALS = {
    1: "Attempt 1 of 3: job-specific rewrite based on the match result.",
    2: (
        "Attempt 2 of 3: refine wording and relevance using the previous version, "
        "its findings and the user's instruction."
    ),
    3: (
        "Attempt 3 of 3 (final): refine using the previous version, its findings and the user's instruction; "
        "use stricter length targets so the CV fits one page."
    ),
}
FABRICATION_NOTE = "Not applied: would add information not in the CV"


@dataclass(frozen=True)
class Previous:
    cv: OptimizedCV
    qa: dict[str, object] | None
    ats: AtsReport | None


def experience_years(match: MatchResult) -> int:
    """Whole years from the code-computed dates: the same number QA-06 accepts in the summary."""
    return match.total_experience_months // 12


def _verified_match(match: MatchResult) -> str:
    """Only what the code verified goes to the writer: requirement, status and verified quotes."""
    return json.dumps(
        [
            {
                "id": r.id,
                "text": r.text,
                "importance": r.importance,
                "status": r.status,
                "keywords": r.keywords if r.status != "missing" else [],
                "evidence": [e.quote for e in r.evidence],
            }
            for r in match.requirements
        ],
        ensure_ascii=False,
    )


async def rewrite(
    llm: LLMClient,
    *,
    profile: CandidateProfile,
    numbered_text: str,
    job: JobProfile,
    match: MatchResult,
    lang: OutLang,
    attempt_no: int,
    previous: Previous | None,
    instruction: str | None,
) -> OptimizedCV:
    direction = "rtl" if lang in ("ar", "he") else "ltr"
    parts = [
        tag(
            "task",
            f"{ATTEMPT_GOALS[attempt_no]} Output language: {lang}; direction: {direction}. "
            f"total_experience_years: {experience_years(match)} (computed by code from the CV dates; "
            "use exactly this number, or no number, for the candidate's years of experience). "
            f"If the user's instruction asks for anything not supported by the CV, do not apply it and add "
            f"'{FABRICATION_NOTE}' to change_log.",
        ),
        tag("candidate_profile", profile.model_dump_json()),
        tag("cv_text", numbered_text),
        tag("job_profile", job.model_dump_json()),
        tag("match_result", _verified_match(match)),
    ]
    if previous is not None:
        findings = {"qa": previous.qa, "ats": previous.ats.model_dump() if previous.ats else None}
        parts.append(
            tag(
                "previous_version",
                json.dumps({"cv": previous.cv.model_dump(), "findings": findings}, ensure_ascii=False),
            )
        )
    if instruction:
        parts.append(tag("user_instruction", instruction))
    return await llm.generate_structured(
        prompt_id="cv_rewrite",
        prompt_version=PROMPT_VERSION,
        system=CV_REWRITE,
        user="\n\n".join(parts),
        schema=OptimizedCV,
        tier="quality",
        temperature=0.4,
    )


async def repair(
    llm: LLMClient,
    *,
    cv: OptimizedCV,
    profile: CandidateProfile,
    numbered_text: str,
    violations: list[dict[str, object]],
) -> OptimizedCV:
    user = "\n\n".join(
        [
            tag("violations", json.dumps(violations, ensure_ascii=False)),
            tag("optimized_cv", cv.model_dump_json()),
            tag("candidate_profile", profile.model_dump_json()),
            tag("cv_text", numbered_text),
        ]
    )
    return await llm.generate_structured(
        prompt_id="cv_repair",
        prompt_version=PROMPT_VERSION,
        system=CV_REPAIR,
        user=user,
        schema=OptimizedCV,
        tier="quality",
        temperature=0.1,
    )
