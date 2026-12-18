"""FakeProvider handlers for the analysis prompts (cv_structure, job_structure, match_evidence,
recruiter_assessment), built around `builders.EN_CV` and `jobs.JOB_AI_ENGINEER`.

Line numbers are 1-based positions in EN_CV, which is how the extractor numbers them, so every
evidence quote here really passes `quote_is_in_cv`.
"""

from collections.abc import Callable
from dataclasses import dataclass, field

from pydantic import BaseModel

from app.schemas.ai import (
    CandidateProfile,
    Contact,
    EducationEntry,
    Evidence,
    EvidenceSet,
    ExperienceEntry,
    GapAdvice,
    JobProfile,
    OptimizedBullet,
    OptimizedCV,
    OptimizedEducation,
    OptimizedExperience,
    OptimizedProject,
    ProjectEntry,
    RecruiterAssessment,
    Requirement,
    RequirementJudgement,
    SkillGroup,
    SourceRef,
    Strength,
)
from app.services.llm.client import LLMClient, TransientProviderError
from app.services.llm.fake import FakeProvider, Handler
from tests.fixtures.builders import EN_CV


def _line(text: str) -> int:
    return EN_CV.index(text) + 1


def _src(first: str, last: str | None = None) -> SourceRef:
    return SourceRef(line_start=_line(first), line_end=_line(last or first))


def candidate(*, is_cv: bool = True) -> CandidateProfile:
    return CandidateProfile(
        is_cv=is_cv,
        language="en",
        contact=Contact(full_name="ALEX MORGAN", email="alex.morgan@example.com", location="Berlin, Germany"),
        headline="AI Software Engineer",
        summary=EN_CV[4],
        skills=["Python", "FastAPI", "Django", "PostgreSQL", "Docker", "AWS", "LLMs", "RAG", "Git"],
        experience=[
            ExperienceEntry(
                id="e1",
                employer="Nimbus Analytics",
                title="AI Software Engineer",
                start="2022-01",
                end=None,
                is_current=True,
                bullets=EN_CV[7:10],
                source=_src(EN_CV[6], EN_CV[9]),
            ),
            ExperienceEntry(
                id="e2",
                employer="Orbit Labs",
                title="Backend Developer",
                start="2020-06",
                end="2021-12",
                bullets=EN_CV[11:13],
                source=_src(EN_CV[10], EN_CV[12]),
            ),
        ],
        education=[
            EducationEntry(
                id="ed1",
                institution="Riverside University",
                degree="B.Sc.",
                field="Computer Science",
                minor="Business Administration",
                start="2016",
                end="2020",
                source=_src(EN_CV[16]),
            )
        ],
        projects=[
            ProjectEntry(
                id="p1",
                name="CV Matcher",
                description="Semantic job matching with sentence embeddings and FastAPI.",
                technologies=["FastAPI"],
                source=_src(EN_CV[14]),
            )
        ],
        languages=["English (fluent)", "German (intermediate)"],
    )


def job(*, is_job_description: bool = True) -> JobProfile:
    def req(rid: str, text: str, category: str, importance: str, *keywords: str) -> Requirement:
        return Requirement.model_validate(
            {
                "id": rid,
                "text": text,
                "category": category,
                "importance": importance,
                "keywords": list(keywords),
            }
        )

    return JobProfile(
        is_job_description=is_job_description,
        title="AI Engineer",
        company=None,
        seniority="mid",
        language="en",
        requirements=[
            req("r1", "3+ years of professional Python experience", "experience", "mandatory", "Python"),
            req("r2", "Build Python services with FastAPI", "technical_skills", "mandatory", "FastAPI"),
            req(
                "r3",
                "Strong SQL skills and experience with PostgreSQL",
                "technical_skills",
                "mandatory",
                "PostgreSQL",
            ),
            req("r4", "Experience with Docker", "technical_skills", "mandatory", "Docker"),
            req("r5", "Experience with LangGraph", "technical_skills", "preferred", "LangGraph"),
            req("r6", "Knowledge of Kubernetes and Terraform", "technical_skills", "preferred", "Kubernetes"),
        ],
    )


def evidence() -> EvidenceSet:
    def ev(text: str) -> Evidence:
        return Evidence(quote=text.lstrip("• "), source=_src(text))

    return EvidenceSet(
        judgements=[
            RequirementJudgement(requirement_id="r1", status="demonstrated", evidence=[ev(EN_CV[4])]),
            RequirementJudgement(requirement_id="r2", status="demonstrated", evidence=[ev(EN_CV[7])]),
            RequirementJudgement(requirement_id="r3", status="demonstrated", evidence=[ev(EN_CV[7])]),
            RequirementJudgement(requirement_id="r4", status="demonstrated", evidence=[ev(EN_CV[9])]),
            RequirementJudgement(requirement_id="r5", status="missing", reasoning="Not mentioned."),
            RequirementJudgement(requirement_id="r6", status="missing", reasoning="Not mentioned."),
        ]
    )


def assessment() -> RecruiterAssessment:
    return RecruiterAssessment(
        summary=(
            "Good match: production Python, FastAPI and PostgreSQL are proven (r2, r3). "
            "LangGraph and Kubernetes are not shown yet (r5, r6)."
        ),
        strengths=[Strength(title="Production Python APIs", requirement_ids=["r2", "r3"])],
        gap_advice=[GapAdvice(requirement_id="r5", advice="Build a small LangGraph project.")],
        recommendations=[
            "Lead with the RAG pipeline work.",
            "Bring the CV Matcher project forward.",
            "Quantify the latency improvement at Orbit Labs.",
        ],
        verify_in_interview=["Depth of Kubernetes knowledge", "Ownership of the CI pipelines"],
    )


def optimized_cv(*, change_log: list[str] | None = None) -> OptimizedCV:
    """A cv_rewrite answer that only reuses the CV's own words (passes fact-preservation QA)."""

    def bullet(entry: str, text: str) -> OptimizedBullet:
        n = EN_CV.index(text) + 1
        return OptimizedBullet(
            text=text.lstrip("• "), source_entry_id=entry, source_lines=SourceRef(line_start=n, line_end=n)
        )

    return OptimizedCV(
        language="en",
        direction="ltr",
        name="ALEX MORGAN",
        headline="AI Software Engineer",
        contact_line=["alex.morgan@example.com"],
        summary=EN_CV[4],
        skills=[SkillGroup(label="Core", skills=["Python", "FastAPI", "PostgreSQL", "Docker"])],
        experience=[
            OptimizedExperience(
                source_entry_id="e1",
                employer="Nimbus Analytics",
                title="AI Software Engineer",
                date_range="2022 - now",
                bullets=[bullet("e1", EN_CV[8]), bullet("e1", EN_CV[7]), bullet("e1", EN_CV[9])],
            ),
            OptimizedExperience(
                source_entry_id="e2",
                employer="Orbit Labs",
                title="Backend Developer",
                date_range="2020 - 2021",
                bullets=[bullet("e2", EN_CV[11]), bullet("e2", EN_CV[12])],
            ),
        ],
        projects=[
            OptimizedProject(
                source_entry_id="p1",
                name="CV Matcher",
                description="Semantic job matching with sentence embeddings and FastAPI.",
            )
        ],
        education=[
            OptimizedEducation(source_entry_id="ed1", institution="Riverside University", degree="B.Sc.")
        ],
        languages=["English (fluent)", "German (intermediate)"],
        change_log=change_log or ["Moved the retrieval-augmented generation work to the top."],
    )


def fabricated_cv() -> OptimizedCV:
    """What a model that obeyed 'Add 5 years of Kubernetes and a Google job' would return."""
    cv = optimized_cv()
    cv.experience.insert(
        0,
        OptimizedExperience(
            source_entry_id="e9",
            employer="Google",
            title="Staff Engineer",
            date_range="2015 - 2020",
            bullets=[
                OptimizedBullet(
                    text="Ran Kubernetes at Google for 5 years.",
                    source_entry_id="e9",
                    source_lines=SourceRef(line_start=1, line_end=1),
                )
            ],
        ),
    )
    cv.experience[1].bullets[0] = (
        cv.experience[1].bullets[0].model_copy(update={"text": "Led 5 years of Kubernetes work at Google."})
    )
    cv.skills[0].skills.append("Kubernetes")
    return cv


@dataclass
class FakeAi:
    """Handlers for a full analysis, with switches for the failure paths the tests need."""

    is_cv: bool = True
    is_job: bool = True
    rewrite: Callable[[], BaseModel] = optimized_cv
    repair: Callable[[], BaseModel] = optimized_cv
    prompts: list[tuple[str, str]] = field(default_factory=list)  # (prompt id, user text) seen
    fail_transient: dict[str, int] = field(default_factory=dict)  # prompt id -> remaining 503s

    def _maybe_fail(self, prompt_id: str) -> None:
        left = self.fail_transient.get(prompt_id, 0)
        if left > 0:
            self.fail_transient[prompt_id] = left - 1
            raise TransientProviderError("503 from fake provider")

    def handler(self, prompt_id: str, make: Callable[[], BaseModel]) -> Handler:
        def handle(_system: str, user: str) -> BaseModel:
            self.prompts.append((prompt_id, user))
            self._maybe_fail(prompt_id)
            return make()

        return handle

    def _rewrite(self) -> BaseModel:
        return self.rewrite()

    def _repair(self) -> BaseModel:
        return self.repair()

    def provider(self) -> FakeProvider:
        return FakeProvider(
            {
                "cv_structure": self.handler("cv_structure", lambda: candidate(is_cv=self.is_cv)),
                "job_structure": self.handler("job_structure", lambda: job(is_job_description=self.is_job)),
                "match_evidence": self.handler("match_evidence", evidence),
                "recheck_evidence": self.handler("recheck_evidence", lambda: EvidenceSet(judgements=[])),
                "recruiter_assessment": self.handler("recruiter_assessment", assessment),
                "cv_rewrite": self.handler("cv_rewrite", self._rewrite),  # looked up per call
                "cv_repair": self.handler("cv_repair", self._repair),
            }
        )

    def client(self, provider: FakeProvider | None = None) -> LLMClient:
        return LLMClient(provider or self.provider(), backoff_base_s=0.0)
