"""Structured AI inputs/outputs (spec 06 §3). Every LLM response is validated against these.

Limits (max lengths, list sizes) are part of the schema on purpose: they bound prompt-injection
damage and keep documents renderable.
"""

import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

Lang = Literal["en", "ar", "he", "other"]
OutLang = Literal["en", "ar", "he"]
Category = Literal[
    "technical_skills",
    "experience",
    "education",
    "projects",
    "responsibilities",
    "languages",
    "certifications",
    "soft_skills",
]
Status = Literal["demonstrated", "supported", "missing"]

Short = Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)]
Medium = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1200)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)


class SourceRef(Strict):
    line_start: int = Field(ge=1)
    line_end: int = Field(ge=1)


# ------------------------------------------------------------------ CV


class Contact(Strict):
    full_name: Short
    email: Short | None = None
    phone: Short | None = None
    location: Short | None = None
    links: list[Short] = Field(default_factory=list, max_length=8)


class ExperienceEntry(Strict):
    id: Short
    employer: Short
    title: Short
    start: Short | None = None
    end: Short | None = None
    is_current: bool = False
    location: Short | None = None
    bullets: list[Medium] = Field(default_factory=list, max_length=30)
    source: SourceRef


class EducationEntry(Strict):
    id: Short
    institution: Short
    degree: Short | None = None
    field: Short | None = None
    minor: Short | None = None
    start: Short | None = None
    end: Short | None = None
    source: SourceRef


class ProjectEntry(Strict):
    id: Short
    name: Short
    description: Medium = ""
    technologies: list[Short] = Field(default_factory=list, max_length=30)
    source: SourceRef


class NamedSection(Strict):
    title: Short
    items: list[Medium] = Field(default_factory=list, max_length=30)


class CandidateProfile(Strict):
    is_cv: bool
    language: Lang
    contact: Contact
    headline: Short | None = None
    summary: Medium | None = None
    skills: list[Short] = Field(default_factory=list, max_length=80)
    experience: list[ExperienceEntry] = Field(default_factory=list, max_length=25)
    education: list[EducationEntry] = Field(default_factory=list, max_length=10)
    projects: list[ProjectEntry] = Field(default_factory=list, max_length=15)
    certifications: list[Short] = Field(default_factory=list, max_length=20)
    languages: list[Short] = Field(default_factory=list, max_length=10)
    other_sections: list[NamedSection] = Field(default_factory=list, max_length=6)


# ------------------------------------------------------------------ Job


class Requirement(Strict):
    id: Short
    text: Medium
    category: Category
    importance: Literal["mandatory", "preferred"]
    keywords: list[Short] = Field(default_factory=list, max_length=3)


class JobProfile(Strict):
    is_job_description: bool
    title: Short
    company: Short | None = None
    seniority: Literal["intern", "junior", "mid", "senior", "lead", "unknown"] = "unknown"
    language: Lang
    requirements: list[Requirement] = Field(default_factory=list, max_length=40)


# ------------------------------------------------------------------ Matching


class Evidence(Strict):
    quote: Medium
    source: SourceRef


class RequirementJudgement(Strict):
    requirement_id: Short
    status: Status
    evidence: list[Evidence] = Field(default_factory=list, max_length=4)
    reasoning: Short = ""


class EvidenceSet(Strict):
    judgements: list[RequirementJudgement] = Field(max_length=40)


class Strength(Strict):
    title: Short
    requirement_ids: list[Short] = Field(default_factory=list, max_length=6)


class GapAdvice(Strict):
    requirement_id: Short
    advice: Short


_SENTENCE_END = re.compile(r"[.!?\u061f\u3002](?:\s|$)")


def sentence_count(text: str) -> int:
    """Sentences ending in . ! ? or the Arabic question mark; a trailing fragment counts as one."""
    stripped = text.strip()
    if not stripped:
        return 0
    ends = len(_SENTENCE_END.findall(stripped))
    return ends + (0 if _SENTENCE_END.search(stripped[-1] + " ") else 1)


class RecruiterAssessment(Strict):
    """hr_standards.md: summary 2-4 sentences, 3-6 recommendations, 2-5 interview checks (AI-07).
    Too few items are a schema violation, so the LLM client asks the model once more."""

    summary: Medium
    strengths: list[Strength] = Field(default_factory=list, max_length=6)
    gap_advice: list[GapAdvice] = Field(default_factory=list, max_length=40)
    recommendations: list[Short] = Field(min_length=3, max_length=6)
    verify_in_interview: list[Short] = Field(min_length=2, max_length=5)

    @field_validator("summary")
    @classmethod
    def _at_least_two_sentences(cls, value: str) -> str:
        if sentence_count(value) < 2:  # noqa: PLR2004 - hr_standards.md minimum
            raise ValueError("summary must have 2-4 sentences")
        return value


# ------------------------------------------------------------------ Stored match result


class VerifiedRequirement(Strict):
    id: str
    text: str
    category: Category
    importance: Literal["mandatory", "preferred"]
    keywords: list[str] = Field(default_factory=list)
    status: Status
    evidence: list[Evidence] = Field(default_factory=list)
    reasoning: str = ""
    verified: bool
    similarity: float | None = None


class CategoryResult(Strict):
    category: Category
    score: int = Field(ge=0, le=100)
    requirements_count: int


class MatchResult(Strict):
    match_score: int = Field(ge=0, le=100)
    verdict: Literal["strong", "good", "partial", "weak"]
    verdict_capped_by_mandatory_gap: bool
    categories: list[CategoryResult]
    requirements: list[VerifiedRequirement]
    total_experience_months: int = 0


# ------------------------------------------------------------------ Optimized CV


class OptimizedBullet(Strict):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]
    source_entry_id: Short
    source_lines: SourceRef


class OptimizedExperience(Strict):
    source_entry_id: Short
    employer: Short
    title: Short
    date_range: Short
    location: Short | None = None
    bullets: list[OptimizedBullet] = Field(default_factory=list, max_length=10)


class OptimizedProject(Strict):
    source_entry_id: Short
    name: Short
    description: Medium = ""
    bullets: list[OptimizedBullet] = Field(default_factory=list, max_length=4)


class OptimizedEducation(Strict):
    source_entry_id: Short
    institution: Short
    degree: Short
    date_range: Short = ""
    details: Short | None = None


class SkillGroup(Strict):
    label: Short
    skills: list[Short] = Field(max_length=30)


class OptimizedCV(Strict):
    language: OutLang
    direction: Literal["ltr", "rtl"]
    name: Short
    headline: Short
    contact_line: list[Short] = Field(max_length=8)
    summary: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)]
    skills: list[SkillGroup] = Field(default_factory=list, max_length=6)
    experience: list[OptimizedExperience] = Field(default_factory=list, max_length=25)
    projects: list[OptimizedProject] = Field(default_factory=list, max_length=8)
    education: list[OptimizedEducation] = Field(default_factory=list, max_length=10)
    certifications: list[Short] = Field(default_factory=list, max_length=20)
    languages: list[Short] = Field(default_factory=list, max_length=10)
    change_log: list[Short] = Field(default_factory=list, max_length=8)


# ------------------------------------------------------------------ ATS readiness (06 §7)


class AtsCheck(Strict):
    id: Short
    label: Short
    passed: bool
    weight: int = Field(ge=0, le=100)
    points: float = Field(ge=0, le=100)


class AtsReport(Strict):
    score: int = Field(ge=0, le=100)
    checks: list[AtsCheck] = Field(default_factory=list)
