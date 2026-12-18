"""Deterministic checks after the structuring prompts (spec 06 §2, hr_instructions/job_analysis.md).

The model structures the text; code then enforces what can be checked without a model:
* CandidateProfile: source line refs inside the document; entries whose employer/institution is
  nowhere in the CV are dropped (never invent experience, AI-01).
* JobProfile: atomic technology requirements (AI-02), importance from the job's own section
  headings (AI-03), canonical keywords (AI-04), no benefits/EEO requirements (AI-05).
"""

import re
from dataclasses import dataclass
from typing import Literal

from rapidfuzz import fuzz

from app.core.logging import get_logger
from app.schemas.ai import CandidateProfile, JobProfile, Lang, OutLang, Requirement, SourceRef
from app.services.matching.normalize import normalize
from app.services.skills import canonical

log = get_logger(__name__)

MAX_REQUIREMENTS = 40
MAX_KEYWORDS = 3
SPLIT_MAX_CHARS = 60  # only short "X and Y" skill lists are split; longer text carries context
LINE_MATCH_MIN = 85
HEADING_MAX_CHARS = 48

Section = Literal["mandatory", "preferred", "ignore", "neutral"]

_HEADINGS: dict[Section, tuple[str, ...]] = {
    "mandatory": (
        "requirements",
        "qualifications",
        "minimum qualifications",
        "required qualifications",
        "what you bring",
        "what we are looking for",
        "what we're looking for",
        "who you are",
        "must have",
        "must haves",
        "you have",
        "required skills",
        "skills and experience",
        "المتطلبات",
        "المؤهلات",
        "المؤهلات المطلوبة",
        "متطلبات الوظيفة",
        "דרישות",
        "דרישות התפקיד",
        "דרישות חובה",
    ),
    "preferred": (
        "nice to have",
        "nice to haves",
        "bonus",
        "bonus points",
        "preferred",
        "preferred qualifications",
        "pluses",
        "advantages",
        "good to have",
        "يفضل",
        "ميزة إضافية",
        "مزايا إضافية",
        "יתרון",
        "יתרונות",
    ),
    "ignore": (
        "benefits",
        "what we offer",
        "perks",
        "perks and benefits",
        "compensation",
        "salary",
        "about us",
        "about the company",
        "who we are",
        "equal opportunity",
        "equal opportunity employer",
        "eeo statement",
        "diversity and inclusion",
        "how to apply",
        "interview process",
        "ما نقدمه",
        "المزايا",
        "عن الشركة",
        "מה אנחנו מציעים",
        "הטבות",
        "על החברה",
    ),
    "neutral": (
        "responsibilities",
        "what you will do",
        "what you'll do",
        "about the role",
        "the role",
        "your role",
        "duties",
        "how we work",
        "role overview",
        "job description",
        "المهام",
        "المسؤوليات",
        "عن الوظيفة",
        "תחומי אחריות",
        "תיאור התפקיד",
    ),
}
_HEADING_OF = {normalize(h): section for section, names in _HEADINGS.items() for h in names}
_HEADING_MARKS = re.compile(r"^[\s#*_\-\u2013\u2014\u2022:]+|[\s#*_:]+$")
_EEO = re.compile(
    r"equal opportunit|regardless of (race|gender|religion|age|sexual|national)|do not discriminate"
    r"|without regard to|\beeo\b|reasonable accommodation",
    re.IGNORECASE,
)
_BENEFIT = re.compile(
    r"\b(health insurance|paid time off|pto|stock options|equity|salary|bonus scheme|gym|vacation days"
    r"|learning budget|parental leave|pension|free lunch|remote stipend)\b",
    re.IGNORECASE,
)
_YEARS = re.compile(r"\d+\s*\+?\s*(years|yrs|سنوات|שנים)", re.IGNORECASE)


# ---------------------------------------------------------------- candidate


def _clamp(src: SourceRef, n: int) -> SourceRef:
    a, b = sorted((min(max(1, src.line_start), n), min(max(1, src.line_end), n)))
    return SourceRef(line_start=a, line_end=b)


def clean_candidate(profile: CandidateProfile, lines: list[str]) -> CandidateProfile:
    """Clamp source refs to the document and drop entries the CV does not contain."""
    n = max(1, len(lines))
    cv = normalize(" ".join(lines))

    def present(*names: str | None) -> bool:
        wanted = [normalize(x) for x in names if x and normalize(x)]
        return not wanted or any(w in cv or fuzz.partial_ratio(w, cv) >= LINE_MATCH_MIN for w in wanted)

    experience = [
        e.model_copy(update={"source": _clamp(e.source, n)})
        for e in profile.experience
        if present(e.employer)
    ]
    education = [
        e.model_copy(update={"source": _clamp(e.source, n)})
        for e in profile.education
        if present(e.institution)
    ]
    projects = [
        p.model_copy(update={"source": _clamp(p.source, n)}) for p in profile.projects if present(p.name)
    ]
    dropped = (
        len(profile.experience)
        - len(experience)
        + len(profile.education)
        - len(education)
        + len(profile.projects)
        - len(projects)
    )
    if dropped:
        log.warning("structure_cv_dropped_entries", count=dropped)  # counts only: no CV content in logs
    return profile.model_copy(update={"experience": experience, "education": education, "projects": projects})


# ---------------------------------------------------------------- job


@dataclass(frozen=True)
class JobLine:
    text: str
    section: Section


def job_sections(job_text: str) -> list[JobLine]:
    """Every non-heading line of the job text with the section it sits under."""
    section: Section = "neutral"
    out: list[JobLine] = []
    for raw in job_text.splitlines():
        line = raw.strip()
        if not line:
            continue
        key = normalize(_HEADING_MARKS.sub("", line))
        if len(line) <= HEADING_MAX_CHARS and key in _HEADING_OF:
            section = _HEADING_OF[key]
            continue
        out.append(JobLine(line, section))
    return out


def _section_of(req: Requirement, lines: list[JobLine]) -> Section | None:
    text = normalize(req.text)
    best, best_score = None, 0.0
    for line in lines:
        score = fuzz.partial_ratio(text, normalize(line.text))
        if score > best_score:
            best, best_score = line, score
    return best.section if best is not None and best_score >= LINE_MATCH_MIN else None


def _keywords(req: Requirement) -> list[str]:
    seen: dict[str, str] = {}
    for k in req.keywords:
        c = canonical(k)
        seen.setdefault(normalize(c), c)
    return list(seen.values())[:MAX_KEYWORDS]


def _split(req: Requirement) -> list[Requirement]:
    """'Python and FastAPI required' → Python, FastAPI (job_analysis.md rule 4)."""
    text = normalize(req.text)
    if (
        req.category != "technical_skills"
        or len(req.keywords) < 2  # noqa: PLR2004 - a split needs at least two technologies
        or len(req.text) > SPLIT_MAX_CHARS
        or " or " in f" {text} "
        or _YEARS.search(req.text)
    ):
        return [req]
    return [
        req.model_copy(update={"id": f"{req.id}{chr(ord('a') + i)}", "text": k, "keywords": [k]})
        for i, k in enumerate(req.keywords)
    ]


def clean_job(job: JobProfile, job_text: str) -> JobProfile:
    lines = job_sections(job_text)
    out: list[Requirement] = []
    seen: set[str] = set()
    dropped = 0
    for original in job.requirements:
        req = original.model_copy(update={"keywords": _keywords(original)})
        section = _section_of(req, lines)
        if section == "ignore" or _EEO.search(req.text) or _BENEFIT.search(req.text):
            dropped += 1  # AI-05
            continue
        if section in ("mandatory", "preferred"):
            req = req.model_copy(update={"importance": section})  # AI-03: the job's own headings win
        for part in _split(req):
            key = normalize(part.text)
            if key and key not in seen:
                seen.add(key)
                out.append(part)
    if dropped:
        log.info("structure_job_dropped_requirements", count=dropped)
    return job.model_copy(update={"requirements": out[:MAX_REQUIREMENTS]})


def resolve_output_language(requested: str, cv_language: Lang) -> OutLang:
    """`auto` = the CV's language (FR-5, AI-06); languages we cannot render fall back to English."""
    for lang in ("en", "ar", "he"):
        if requested == lang:
            return lang
    return "en" if cv_language == "other" else cv_language
