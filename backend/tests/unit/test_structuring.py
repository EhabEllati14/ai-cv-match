"""T10: CV and job structuring (AI-01…AI-06) through the real service calls with the FakeProvider,
plus the deterministic checks in `app.services.structuring`."""

import pytest

from app.core.errors import AppError
from app.schemas.ai import JobProfile, Requirement, SourceRef
from app.services import analysis
from app.services.llm.client import LLMClient
from app.services.llm.fake import FakeProvider
from app.services.structuring import clean_candidate, clean_job, job_sections, resolve_output_language
from tests.fixtures import jobs
from tests.fixtures.builders import EN_CV
from tests.fixtures.fake_llm import candidate, job


def _req(
    rid: str, text: str, importance: str = "mandatory", *keywords: str, category: str = "technical_skills"
) -> Requirement:
    return Requirement.model_validate(
        {"id": rid, "text": text, "category": category, "importance": importance, "keywords": list(keywords)}
    )


def _job(*reqs: Requirement) -> JobProfile:
    return JobProfile(is_job_description=True, title="Engineer", language="en", requirements=list(reqs))


async def _structure_job(profile: JobProfile, text: str) -> JobProfile:
    llm = LLMClient(FakeProvider({"job_structure": lambda _s, _u: profile}))
    return await analysis.structure_job(llm, text)


# ---------------------------------------------------------------- AI-01


async def test_ai_01_candidate_profile_complete_with_source_refs() -> None:
    llm = LLMClient(FakeProvider({"cv_structure": lambda _s, _u: candidate()}))
    profile = clean_candidate(await analysis.structure_cv(llm, "001| ALEX MORGAN"), EN_CV)
    assert profile.contact.full_name == "ALEX MORGAN" and profile.contact.email == "alex.morgan@example.com"
    assert [(e.employer, e.title) for e in profile.experience] == [
        ("Nimbus Analytics", "AI Software Engineer"),
        ("Orbit Labs", "Backend Developer"),
    ]
    assert [(e.start, e.end, e.is_current) for e in profile.experience] == [
        ("2022-01", None, True),
        ("2020-06", "2021-12", False),
    ]
    for entry, employer in zip(profile.experience, ("Nimbus Analytics", "Orbit Labs"), strict=True):
        assert employer in EN_CV[entry.source.line_start - 1]  # source refs point at the real lines
    assert profile.education[0].institution in EN_CV[profile.education[0].source.line_start - 1]
    assert profile.projects[0].name in EN_CV[profile.projects[0].source.line_start - 1]


def test_ai_01_invented_entries_dropped_and_refs_clamped() -> None:
    p = candidate()
    fake_job = p.experience[0].model_copy(update={"id": "e9", "employer": "Globex Corporation"})
    wild = p.experience[1].model_copy(update={"source": SourceRef(line_start=900, line_end=5)})
    cleaned = clean_candidate(p.model_copy(update={"experience": [p.experience[0], wild, fake_job]}), EN_CV)
    assert [e.id for e in cleaned.experience] == ["e1", "e2"]
    assert (cleaned.experience[1].source.line_start, cleaned.experience[1].source.line_end) == (5, len(EN_CV))


async def test_not_a_cv_raises() -> None:
    llm = LLMClient(FakeProvider({"cv_structure": lambda _s, _u: candidate(is_cv=False)}))
    with pytest.raises(AppError) as exc:
        await analysis.structure_cv(llm, "001| Chocolate cake recipe")
    assert exc.value.code == "NOT_A_CV"


# ---------------------------------------------------------------- AI-02


async def test_ai_02_python_and_fastapi_split_atomically() -> None:
    text = (
        "Backend Engineer\n\nRequirements\n- Python and FastAPI required\n"
        + "We build APIs for clinics. " * 12
    )
    out = await _structure_job(
        _job(_req("r1", "Python and FastAPI required", "mandatory", "Python", "FastAPI")), text
    )
    assert [(r.text, r.importance, r.keywords) for r in out.requirements] == [
        ("Python", "mandatory", ["Python"]),
        ("FastAPI", "mandatory", ["FastAPI"]),
    ]
    assert len({r.id for r in out.requirements}) == 2


@pytest.mark.parametrize(
    "req",
    [
        _req("r1", "3+ years with Python and Django", "mandatory", "Python", "Django"),  # years give context
        _req("r1", "AWS or GCP", "mandatory", "AWS", "GCP"),  # alternatives are one requirement
        _req("r1", "Python and FastAPI", "mandatory", "Python", "FastAPI", category="experience"),
        _req("r1", "Python", "mandatory", "Python"),
    ],
)
def test_ai_02_not_split_when_it_would_lose_meaning(req: Requirement) -> None:
    assert len(clean_job(_job(req), "").requirements) == 1


# ---------------------------------------------------------------- AI-03


def test_ai_03_importance_follows_section_headings() -> None:
    model = _job(
        _req(
            "r1", "3+ years of professional Python experience", "preferred", "Python", category="experience"
        ),
        _req("r2", "Experience with LangGraph", "mandatory", "LangGraph"),
        _req("r3", "Knowledge of Kubernetes and Terraform", "mandatory", "Kubernetes"),
        _req(
            "r4", "Design retrieval-augmented generation pipelines", "mandatory", category="responsibilities"
        ),
    )
    by_id = {r.id: r for r in clean_job(model, jobs.JOB_AI_ENGINEER).requirements}
    assert by_id["r1"].importance == "mandatory"  # under "Requirements"
    assert by_id["r2"].importance == "preferred"  # under "Nice to have"
    assert by_id["r3"].importance == "preferred"
    assert by_id["r4"].importance == "mandatory"  # responsibilities: the model's call is kept


def test_job_10_nice_to_have_only_all_preferred() -> None:
    model = _job(
        _req("r1", "Experience with React and TypeScript", "mandatory", "React", "TypeScript"),
        _req(
            "r2", "Familiarity with accessibility standards (WCAG 2.2)", "mandatory", category="soft_skills"
        ),
    )
    out = clean_job(model, jobs.NICE_TO_HAVE_ONLY)
    assert out.requirements and all(r.importance == "preferred" for r in out.requirements)


@pytest.mark.parametrize(
    ("heading", "section"),
    [
        ("## Requirements:", "mandatory"),
        ("**Nice to have**", "preferred"),
        ("What we offer", "ignore"),
        ("المتطلبات", "mandatory"),
        ("יתרון", "preferred"),
        ("Responsibilities", "neutral"),
    ],
)
def test_section_headings_recognised(heading: str, section: str) -> None:
    lines = job_sections(f"{heading}\n- Item one\n")
    assert [(line.text, line.section) for line in lines] == [("- Item one", section)]


def test_long_line_is_never_a_heading() -> None:
    long_line = "Requirements " + "x" * 60
    assert job_sections(long_line)[0].section == "neutral"


# ---------------------------------------------------------------- AI-04


@pytest.mark.parametrize(
    ("keywords", "expected"),
    [
        (["K8s"], ["Kubernetes"]),
        (["JS"], ["JavaScript"]),
        (["GCP"], ["Google Cloud"]),
        (["k8s", "Kubernetes", "kube"], ["Kubernetes"]),  # duplicates after canonicalisation merged
        (["Rust"], ["Rust"]),  # unknown terms kept as written
    ],
)
def test_ai_04_keywords_canonical(keywords: list[str], expected: list[str]) -> None:
    req = _req("r1", "Cloud platform experience including containers", "mandatory", *keywords)
    assert clean_job(_job(req), "").requirements[0].keywords == expected


# ---------------------------------------------------------------- AI-05


def test_ai_05_benefits_and_eeo_ignored() -> None:
    model = _job(
        _req(
            "r1", "3+ years of professional Python experience", "mandatory", "Python", category="experience"
        ),
        _req(
            "r2", "Hybrid work from our Amman office, a learning budget", "preferred", category="soft_skills"
        ),
        _req("r3", "Private health insurance", "preferred", category="soft_skills"),
        _req("r4", "We are an equal opportunity employer", "mandatory", category="soft_skills"),
    )
    out = clean_job(model, jobs.JOB_AI_ENGINEER + "\nWe are an equal opportunity employer.\n")
    assert [r.id for r in out.requirements] == ["r1"]


async def test_job_without_real_requirements_is_not_a_job() -> None:
    model = _job(_req("r1", "Private health insurance", "preferred", category="soft_skills"))
    with pytest.raises(AppError) as exc:
        await _structure_job(model, jobs.JOB_AI_ENGINEER)
    assert exc.value.code == "NOT_A_JOB_DESCRIPTION"


async def test_job_09_not_a_job_description() -> None:
    with pytest.raises(AppError) as exc:
        await _structure_job(job(is_job_description=False), jobs.NEWS_ARTICLE)
    assert exc.value.code == "NOT_A_JOB_DESCRIPTION"


def test_duplicates_merged_and_capped_at_40_after_splitting() -> None:
    reqs = [_req(f"r{i}", f"Skill number {i}", "mandatory") for i in range(1, 39)]  # 38 distinct
    reqs.append(_req("dup", "skill number 1", "mandatory"))  # duplicate of r1 after normalising
    reqs.append(_req("multi", "Python, Go and Rust", "mandatory", "Python", "Go", "Rust"))  # splits into 3
    out = clean_job(_job(*reqs), "")
    ids = [r.id for r in out.requirements]
    assert len(ids) == 40  # 38 + 3 = 41 after splitting, capped at 40
    assert "dup" not in ids and ids[-2:] == ["multia", "multib"]


# ---------------------------------------------------------------- AI-06


async def test_ai_06_arabic_job_with_english_cv() -> None:
    arabic_text = (
        "مهندس ذكاء اصطناعي\nالمتطلبات\n- خبرة في بايثون\n- خبرة في كوبرنيتس\n"
        + "نحن شركة ناشئة في رام الله. " * 12
    )
    model = JobProfile(
        is_job_description=True,
        title="مهندس ذكاء اصطناعي",
        language="ar",
        requirements=[
            _req("r1", "خبرة في بايثون", "preferred", "بايثون"),
            _req("r2", "خبرة في كوبرنيتس", "preferred", "كوبرنيتس"),
        ],
    )
    out = await _structure_job(model, arabic_text)
    assert out.language == "ar" and [r.text for r in out.requirements] == [
        "خبرة في بايثون",
        "خبرة في كوبرنيتس",
    ]
    assert [r.keywords for r in out.requirements] == [["Python"], ["Kubernetes"]]  # matched across languages
    assert all(r.importance == "mandatory" for r in out.requirements)  # Arabic "Requirements" heading
    assert resolve_output_language("auto", "en") == "en"  # output follows the English CV


@pytest.mark.parametrize(
    ("requested", "cv", "expected"),
    [
        ("auto", "ar", "ar"),
        ("auto", "he", "he"),
        ("auto", "other", "en"),
        ("he", "en", "he"),
        ("en", "ar", "en"),
    ],
)
def test_output_language_resolution(requested: str, cv: str, expected: str) -> None:
    assert resolve_output_language(requested, cv) == expected  # type: ignore[arg-type]
