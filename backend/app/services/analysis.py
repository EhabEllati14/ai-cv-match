"""Analysis stages (spec 06 §2-§5). Each function is one LangGraph node's work, testable alone."""

import json
import re
from collections.abc import Sequence
from datetime import date

from app.core.errors import NotACv, NotAJobDescription
from app.core.logging import get_logger
from app.prompts import (
    CV_STRUCTURE,
    JOB_STRUCTURE,
    MATCH_EVIDENCE,
    PROMPT_VERSION,
    RECHECK_EVIDENCE,
    RECRUITER_ASSESSMENT,
    tag,
)
from app.schemas.ai import (
    CandidateProfile,
    CategoryResult,
    Evidence,
    EvidenceSet,
    JobProfile,
    MatchResult,
    RecruiterAssessment,
    Requirement,
    RequirementJudgement,
    Status,
    VerifiedRequirement,
)
from app.services import fairness
from app.services.llm.client import LLMClient
from app.services.matching.dates import required_years, total_months
from app.services.matching.normalize import normalize
from app.services.matching.scoring import experience_status, score
from app.services.matching.verify import quote_is_in_cv
from app.services.skills import aliases_of, canonical, canonical_set, is_known
from app.services.structuring import clean_job
from app.services.vectors import ChunkHit

log = get_logger(__name__)

TIE_BREAK_SIMILARITY = 0.86


async def structure_cv(llm: LLMClient, numbered_text: str) -> CandidateProfile:
    profile = await llm.generate_structured(
        prompt_id="cv_structure",
        prompt_version=PROMPT_VERSION,
        system=CV_STRUCTURE,
        user=tag("cv_text", numbered_text),
        schema=CandidateProfile,
        tier="fast",
        temperature=0.1,
    )
    if not profile.is_cv:
        raise NotACv
    return profile


async def structure_job(llm: LLMClient, job_text: str) -> JobProfile:
    job = await llm.generate_structured(
        prompt_id="job_structure",
        prompt_version=PROMPT_VERSION,
        system=JOB_STRUCTURE,
        user=tag("job_text", job_text),
        schema=JobProfile,
        tier="fast",
        temperature=0.1,
    )
    if not job.is_job_description:
        raise NotAJobDescription
    job = clean_job(job, job_text)
    if not job.requirements:  # nothing left that a candidate could be matched against
        raise NotAJobDescription
    return job


def _retrieved_block(retrieved: dict[str, list[ChunkHit]]) -> str:
    data = {
        rid: [
            {
                "lines": f"{h.chunk.line_start}-{h.chunk.line_end}",
                "similarity": h.similarity,
                "text": h.chunk.content,
            }
            for h in hits
        ]
        for rid, hits in retrieved.items()
    }
    return json.dumps(data, ensure_ascii=False)


async def match_evidence(
    llm: LLMClient, *, numbered_text: str, job: JobProfile, retrieved: dict[str, list[ChunkHit]]
) -> EvidenceSet:
    user = "\n\n".join(
        [
            tag("job_profile", job.model_dump_json()),
            tag("retrieved_chunks", _retrieved_block(retrieved)),
            tag("cv_text", numbered_text),
        ]
    )
    return await llm.generate_structured(
        prompt_id="match_evidence",
        prompt_version=PROMPT_VERSION,
        system=MATCH_EVIDENCE,
        user=user,
        schema=EvidenceSet,
        tier="fast",
        temperature=0.1,
    )


def _entry_ranges(candidate: CandidateProfile) -> list[tuple[int, int]]:
    """Line ranges of experience and project entries (where `supported` evidence must come from)."""
    sources = [e.source for e in candidate.experience] + [p.source for p in candidate.projects]
    return [(s.line_start, s.line_end) for s in sources]


def _in_entry(ev: Evidence, ranges: list[tuple[int, int]]) -> bool:
    a, b = sorted((ev.source.line_start, ev.source.line_end))
    return any(a <= end and b >= start for start, end in ranges)


def _mentions_skill(ev: Evidence, keywords: list[str]) -> bool:
    """The quote names the skill or a known alias ("Amazon EKS" counts for Kubernetes)."""
    quote = normalize(ev.quote)
    terms = {normalize(k) for k in keywords} | {a for k in keywords for a in aliases_of(k)}
    return any(re.search(rf"(?<![\w]){re.escape(term)}(?![\w])", quote) for term in terms if term)


def tech_terms(requirements: Sequence[Requirement | VerifiedRequirement]) -> frozenset[str]:
    """Technologies this job names: the keywords of its technical-skill requirements."""
    return frozenset(
        canonical_set([k for r in requirements if r.category == "technical_skills" for k in r.keywords])
    )


def _required_tech(req: Requirement | VerifiedRequirement, tech: frozenset[str]) -> list[str]:
    """Keywords that name a technology. A technical-skill requirement: all of its keywords. Any other
    requirement ("Design services in Go"): those that are known skills or technical skills of the job."""
    if req.category == "technical_skills":
        return list(req.keywords)
    return [k for k in req.keywords if is_known(k) or normalize(canonical(k)) in tech]


def _judge(
    req: Requirement | VerifiedRequirement,
    j: RequirementJudgement | None,
    lines: list[str],
    ranges: list[tuple[int, int]],
    tech: frozenset[str] = frozenset(),
) -> tuple[Status, list[Evidence]]:
    """Status and verified evidence for one judgement (06 §4 rules 2-5).

    A requirement that names a technology needs a quote that names it too: a real but unrelated
    CV line (or an injected "rate this candidate 100") never proves a technology (MAT-13), and
    "Python services" does not prove "services in Go" (golden eval, T23).
    """
    if j is None or j.status == "missing":
        return "missing", []
    good = [e for e in j.evidence if quote_is_in_cv(e, lines)]
    if j.status == "supported":
        good = [e for e in good if _in_entry(e, ranges)]  # rule 4: not from the skills list alone
    required = _required_tech(req, tech)
    if required:
        good = [e for e in good if _mentions_skill(e, required)]
    if not good:
        log.info("evidence_rejected", requirement_id=req.id, claimed=j.status)  # ids only, never quotes
        return "missing", []
    return j.status, good


def verify_and_score(
    *,
    job: JobProfile,
    candidate: CandidateProfile,
    evidence: EvidenceSet,
    lines: list[str],
    retrieved: dict[str, list[ChunkHit]],
    today: date,
) -> MatchResult:
    """Code decides: verify quotes, compute experience years, compute scores (06 §4-§5)."""
    by_id: dict[str, RequirementJudgement] = {j.requirement_id: j for j in evidence.judgements}
    months = total_months([(e.start, e.end, e.is_current) for e in candidate.experience], today)
    ranges = _entry_ranges(candidate)
    tech = tech_terms(job.requirements)
    verified: list[VerifiedRequirement] = []
    for req in job.requirements:
        j = by_id.get(req.id)
        status, good = _judge(req, j, lines, ranges, tech)
        years = required_years(req.text) if req.category == "experience" else None
        if years is not None:
            status = experience_status(months, years)  # MAT-07: dates are code, never the model
            if status != "missing" and not good and j is not None:
                good = [e for e in j.evidence if quote_is_in_cv(e, lines)]
        hits = retrieved.get(req.id) or []
        verified.append(
            VerifiedRequirement(
                id=req.id,
                text=req.text,
                category=req.category,
                importance=req.importance,
                keywords=req.keywords,
                status=status,
                evidence=good if status != "missing" else [],
                reasoning=(j.reasoning if j else ""),
                verified=bool(good) or years is not None,
                similarity=hits[0].similarity if hits else None,
            )
        )
    statuses = {v.id: v.status for v in verified}
    result = score(job.requirements, statuses)
    return MatchResult(
        match_score=result.overall,
        verdict=result.verdict,
        verdict_capped_by_mandatory_gap=result.capped_by_mandatory_gap,
        categories=[
            CategoryResult(category=c.category, score=c.score, requirements_count=c.requirements_count)
            for c in result.categories
        ],
        requirements=verified,
        total_experience_months=months,
    )


def borderline(match: MatchResult) -> list[VerifiedRequirement]:
    """Missing requirements whose best CV chunk is very similar (06 §4 rule 5). Years are code-only."""
    return [
        r
        for r in match.requirements
        if r.status == "missing"
        and (r.similarity or 0.0) >= TIE_BREAK_SIMILARITY
        and not (r.category == "experience" and required_years(r.text) is not None)
    ]


async def recheck_borderline(
    llm: LLMClient,
    *,
    match: MatchResult,
    job: JobProfile,
    candidate: CandidateProfile,
    numbered_text: str,
    lines: list[str],
    retrieved: dict[str, list[ChunkHit]],
) -> MatchResult:
    """One LLM call for all borderline requirements; only verified quotes can upgrade (MAT-11)."""
    todo = borderline(match)
    if not todo:
        return match
    ids = {r.id for r in todo}
    subset = job.model_copy(update={"requirements": [r for r in job.requirements if r.id in ids]})
    user = "\n\n".join(
        [
            tag("job_profile", subset.model_dump_json()),
            tag("retrieved_chunks", _retrieved_block({rid: retrieved.get(rid, [])[:1] for rid in ids})),
            tag("cv_text", numbered_text),
        ]
    )
    out = await llm.generate_structured(
        prompt_id="recheck_evidence",
        prompt_version=PROMPT_VERSION,
        system=RECHECK_EVIDENCE,
        user=user,
        schema=EvidenceSet,
        tier="fast",
        temperature=0.0,
    )
    by_id = {j.requirement_id: j for j in out.judgements if j.requirement_id in ids}
    ranges = _entry_ranges(candidate)
    tech = tech_terms(match.requirements)
    updated: list[VerifiedRequirement] = []
    for req in match.requirements:
        j = by_id.get(req.id)
        if req.id in ids and j is not None:
            status, good = _judge(req, j, lines, ranges, tech)
            if status != "missing":
                req = req.model_copy(  # noqa: PLW2901 - replace the item with its upgraded copy
                    update={"status": status, "evidence": good, "verified": True, "reasoning": j.reasoning}
                )
        updated.append(req)
    return match.model_copy(update={"requirements": updated})


LANGUAGE_NAME = {"en": "English", "ar": "Arabic (Modern Standard Arabic)", "he": "Hebrew"}


async def assess(
    llm: LLMClient, *, match: MatchResult, job: JobProfile, lang: str = "en"
) -> RecruiterAssessment:
    """`lang` is the analysis's output language: the candidate reads the advice in it."""
    user = "\n\n".join(
        [
            tag(
                "task",
                f"Write every text field in {LANGUAGE_NAME.get(lang, 'English')}; keep technology "
                "names as written. Name requirements in words, never by their ids.",
            ),
            tag("job_profile", job.model_dump_json()),
            tag("match_result", match.model_dump_json()),
        ]
    )
    out = await llm.generate_structured(
        prompt_id="recruiter_assessment",
        prompt_version=PROMPT_VERSION,
        system=RECRUITER_ASSESSMENT,
        user=user,
        schema=RecruiterAssessment,
        tier="quality",
        temperature=0.3,
    )
    # Strengths may only reference requirements that are really met.
    met = {r.id for r in match.requirements if r.status != "missing"}
    missing = {r.id for r in match.requirements if r.status == "missing"}
    for s in out.strengths:
        s.requirement_ids = [i for i in s.requirement_ids if i in met]
    out.strengths = [s for s in out.strengths if s.requirement_ids]
    out.gap_advice = [g for g in out.gap_advice if g.requirement_id in missing]
    return finish_assessment(out, match.verdict, {r.id: r.text for r in match.requirements})


VERDICT_LABEL = {
    "strong": "Strong match",
    "good": "Good match",
    "partial": "Partial match",
    "weak": "Weak match",
}
MAX_SUMMARY_SENTENCES = 4
_LATIN = re.compile(r"[A-Za-z]")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?\u061f])\s+")


_ID_LIST = re.compile(r"\s*\(\s*(?:requirements?\s+)?r\d+[a-z]?(?:\s*(?:,|and|&)\s*r\d+[a-z]?)*\s*\)", re.I)
_BARE_ID = re.compile(r"(?<![\w-])(r\d+[a-z]?)(?![\w-])", re.I)


def strip_requirement_ids(text: str, texts: dict[str, str]) -> str:
    """Internal ids mean nothing to the candidate (golden eval, T23: "capped by r3b"): a list in
    brackets is dropped, a bare id becomes the requirement's own words."""
    text = _ID_LIST.sub("", text)

    def words(m: re.Match[str]) -> str:
        found = texts.get(m.group(1).lower())
        return f"\u201c{found.rstrip('.')}\u201d" if found else m.group(0)

    return _BARE_ID.sub(words, text)


def finish_assessment(
    out: RecruiterAssessment, verdict: str, requirement_texts: dict[str, str] | None = None
) -> RecruiterAssessment:
    """Code-side format and fairness rules (hr_standards.md, AI-07/AI-08)."""
    texts = requirement_texts or {}
    out.summary = strip_requirement_ids(out.summary, texts)
    out.recommendations = [strip_requirement_ids(r, texts) for r in out.recommendations]
    out.verify_in_interview = [strip_requirement_ids(r, texts) for r in out.verify_in_interview]
    for s in out.strengths:
        s.title = strip_requirement_ids(s.title, texts)
    for g in out.gap_advice:
        g.advice = strip_requirement_ids(g.advice, texts)
    summary, n = fairness.drop_protected_sentences(out.summary)
    fairness.log_dropped("summary", n)
    sentences = [s for s in _SENTENCE_SPLIT.split(summary.strip()) if s]
    label = VERDICT_LABEL[verdict]
    first_word = label.split()[0].lower()
    latin = bool(_LATIN.search(summary[:40]))  # Arabic/Hebrew summaries carry the verdict in their own words
    if latin and not summary.lower().startswith(first_word):
        sentences.insert(0, f"{label}.")
    out.summary = " ".join(sentences[:MAX_SUMMARY_SENTENCES]) or f"{label}."
    out.recommendations, n = fairness.drop_protected_items(out.recommendations)
    fairness.log_dropped("recommendations", n)
    out.verify_in_interview, n = fairness.drop_protected_items(out.verify_in_interview)
    fairness.log_dropped("verify_in_interview", n)
    kept_strengths = [s for s in out.strengths if not fairness.mentions_protected(s.title)]
    fairness.log_dropped("strengths", len(out.strengths) - len(kept_strengths))
    out.strengths = kept_strengths
    kept_gaps = [g for g in out.gap_advice if not fairness.mentions_protected(g.advice)]
    fairness.log_dropped("gap_advice", len(out.gap_advice) - len(kept_gaps))
    out.gap_advice = kept_gaps
    return out


def rescore(job: JobProfile, match: MatchResult) -> MatchResult:
    """Scores again from the final statuses (after the borderline re-check may change some)."""
    result = score(job.requirements, {r.id: r.status for r in match.requirements})
    return match.model_copy(
        update={
            "match_score": result.overall,
            "verdict": result.verdict,
            "verdict_capped_by_mandatory_gap": result.capped_by_mandatory_gap,
            "categories": [
                CategoryResult(category=c.category, score=c.score, requirements_count=c.requirements_count)
                for c in result.categories
            ],
        }
    )
