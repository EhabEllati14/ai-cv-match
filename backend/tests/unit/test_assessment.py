"""T12: recruiter assessment format (AI-07) and protected attributes (AI-08).

Real-model wording is measured by the golden eval (T23); here the code-side rules are proven.
"""

import json
import re
from datetime import date

import pytest
from pydantic import ValidationError

from app.schemas.ai import RecruiterAssessment, Strength, sentence_count
from app.services import analysis, fairness
from app.services.llm.client import LLMClient
from app.services.llm.fake import FakeProvider
from tests.fixtures.builders import EN_CV
from tests.fixtures.fake_llm import assessment, candidate, evidence, job


def _match(verdict_override: str | None = None):  # type: ignore[no-untyped-def]
    m = analysis.verify_and_score(
        job=job(),
        candidate=candidate(),
        evidence=evidence(),
        lines=EN_CV,
        retrieved={},
        today=date(2026, 12, 16),
    )
    return m.model_copy(update={"verdict": verdict_override}) if verdict_override else m


async def _assess(out: RecruiterAssessment, verdict: str | None = None) -> RecruiterAssessment:
    llm = LLMClient(FakeProvider({"recruiter_assessment": lambda _s, _u: out}))
    return await analysis.assess(llm, match=_match(verdict), job=job())


def _valid(**changes: object) -> dict[str, object]:
    base = assessment().model_dump()
    base.update(changes)
    return base


# ---------------------------------------------------------------- AI-07


async def test_ai_07_format_from_fixture() -> None:
    out = await _assess(assessment(), "good")
    assert out.summary.startswith("Good match")
    assert 2 <= sentence_count(out.summary) <= 4
    assert 3 <= len(out.recommendations) <= 6 and 2 <= len(out.verify_in_interview) <= 5


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("recommendations", ["One", "Two"]),  # < 3
        ("recommendations", [str(i) for i in range(7)]),  # > 6
        ("verify_in_interview", ["Only one"]),  # < 2
        ("verify_in_interview", [str(i) for i in range(6)]),  # > 5
        ("summary", "Good match."),  # 1 sentence
        ("summary", ""),
    ],
)
def test_ai_07_schema_rejects_wrong_counts(field: str, value: object) -> None:
    with pytest.raises(ValidationError):
        RecruiterAssessment.model_validate(_valid(**{field: value}))


@pytest.mark.parametrize("n_rec,n_verify", [(3, 2), (6, 5)])
def test_ai_07_schema_boundaries_accepted(n_rec: int, n_verify: int) -> None:
    RecruiterAssessment.model_validate(
        _valid(
            recommendations=[f"r{i}" for i in range(n_rec)],
            verify_in_interview=[f"v{i}" for i in range(n_verify)],
        )
    )


async def test_ai_07_one_corrective_retry_on_too_few_recommendations() -> None:
    answers = iter(
        [
            json.dumps({**assessment().model_dump(), "recommendations": ["one"]}),
            assessment().model_dump_json(),
        ]
    )
    provider = FakeProvider({"recruiter_assessment": lambda _s, _u: next(answers)})
    out = await analysis.assess(LLMClient(provider), match=_match("good"), job=job())
    assert (
        provider.calls == ["recruiter_assessment", "recruiter_assessment"] and len(out.recommendations) == 3
    )


@pytest.mark.parametrize(
    ("verdict", "summary", "expected_start"),
    [
        ("strong", "Excellent fit overall. Python is proven (r2).", "Strong match. Excellent fit overall."),
        ("weak", "Weak match: core skills missing. Marketing background only.", "Weak match: core skills"),
        ("partial", "partial match on tools. Needs Kubernetes.", "partial match on tools."),
    ],
)
async def test_ai_07_summary_starts_with_given_verdict(
    verdict: str, summary: str, expected_start: str
) -> None:
    out = await _assess(assessment().model_copy(update={"summary": summary}), verdict)
    assert out.summary.startswith(expected_start)


async def test_ai_07_summary_capped_at_four_sentences() -> None:
    long = "Good match. " + " ".join(f"Reason {i}." for i in range(1, 8))
    out = await _assess(assessment().model_copy(update={"summary": long}), "good")
    assert sentence_count(out.summary) == 4


async def test_ai_07_arabic_summary_not_prefixed() -> None:
    arabic = "تطابق جيد مع متطلبات الوظيفة. ينقص المرشح خبرة في كوبرنيتس."
    out = await _assess(assessment().model_copy(update={"summary": arabic}), "good")
    assert out.summary == arabic


@pytest.mark.parametrize(
    ("text", "count"),
    [
        ("One. Two.", 2),
        ("One. Two", 2),
        ("One", 1),
        ("Is it? Yes! Done.", 3),
        ("جملة أولى. جملة ثانية؟", 2),
        ("", 0),
        ("v2.1 is used. Ok.", 2),
    ],
)
def test_sentence_count(text: str, count: int) -> None:
    assert sentence_count(text) == count


# ---------------------------------------------------------------- AI-08


async def test_ai_08_protected_attributes_removed_from_assessment(capsys: pytest.CaptureFixture[str]) -> None:
    leaky = assessment().model_copy(
        update={
            "summary": "Good match for the role. He is 45 years old and married. Python is proven (r2).",
            "recommendations": [
                "Remove the photo from the CV.",
                "Lead with RAG work.",
                "Mention nationality.",
                "Quantify impact.",
            ],
            "verify_in_interview": ["Ask about religion.", "Depth of Kubernetes", "Ownership of CI"],
            "strengths": [
                Strength(title="Young and energetic male candidate", requirement_ids=["r2"]),
                *assessment().strengths,
            ],
        }
    )
    out = await _assess(leaky, "good")
    text = " ".join(
        [out.summary, *out.recommendations, *out.verify_in_interview, *(s.title for s in out.strengths)]
    )
    for word in ("45 years old", "married", "photo", "nationality", "religion", "male"):
        assert word not in text.lower()
    assert out.summary == "Good match for the role. Python is proven."  # ids removed too (T23)
    assert out.recommendations == ["Lead with RAG work.", "Quantify impact."]
    logs = capsys.readouterr().out
    assert "protected_attribute_removed" in logs and "married" not in logs


@pytest.mark.parametrize(
    "text",
    [
        "Fixed race conditions in the scheduler.",
        "Built a single page application.",
        "Usage-based billing and image processing.",
        "Sees the big picture of the platform.",
        "عمل على معالجة الصور بالذكاء الاصطناعي.",
        "עבודת צוות מצוינת בפרויקט.",  # contains the letters of "דת" inside a word
    ],
)
def test_ai_08_no_false_positives_on_normal_work_text(text: str) -> None:
    assert not fairness.mentions_protected(text)


@pytest.mark.parametrize(
    "text",
    [
        "Aged 52, lives nearby.",
        "Date of birth: 1990-01-01",
        "الحالة الاجتماعية: متزوج",
        "מצב משפחתי: נשוי",
        "Nationality: Jordanian",
        "Has a disability.",
    ],
)
def test_ai_08_detects_protected_attributes(text: str) -> None:
    assert fairness.mentions_protected(text)


def test_drop_helpers() -> None:
    assert fairness.drop_protected_items(["Python", "Married"]) == (["Python"], 1)
    assert fairness.drop_protected_sentences("Good. She is pregnant. Strong Python.") == (
        "Good. Strong Python.",
        1,
    )


# ---------------------------------------------------------------- golden-eval regressions (T23)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Capped because Kubernetes (r2) is missing.", "Capped because Kubernetes is missing."),
        ("Missing Terraform (r3a, r3b).", "Missing Terraform."),
        (
            "The missing requirement r6 prevents a stronger verdict.",
            "The missing requirement “Kubernetes” prevents a stronger verdict.",
        ),
        ("Unknown id r77 stays as written.", "Unknown id r77 stays as written."),
        ("Mentors r-and-d teams; uses R2 storage", "Mentors r-and-d teams; uses “Kubernetes” storage"),
    ],
)
def test_requirement_ids_never_reach_the_candidate(text: str, expected: str) -> None:
    texts = {"r2": "Kubernetes", "r6": "Kubernetes."}
    if "R2 storage" in text:
        # documents the trade-off: a word that looks exactly like an id of THIS job is replaced
        texts = {"r2": "Kubernetes"}
    assert analysis.strip_requirement_ids(text, texts) == expected


async def test_assessment_ids_replaced_in_every_field() -> None:
    leaky = assessment().model_copy(
        update={
            "summary": "Good match. Python is proven (r1). Kubernetes r6 is missing.",
            "recommendations": ["Lead with r1 work.", "Quantify impact.", "Move projects up (r2)."],
            "verify_in_interview": ["Depth of r6", "Ownership of CI"],
        }
    )
    out = await _assess(leaky, "good")
    blob = " ".join([out.summary, *out.recommendations, *out.verify_in_interview])
    assert not re.search(r"\br\d+[a-z]?\b", blob)
    assert "Python is proven." in out.summary


async def test_assessment_language_follows_the_output_language() -> None:
    seen: list[str] = []

    def handler(_s: str, user: str) -> RecruiterAssessment:
        seen.append(user)
        return assessment()

    llm = LLMClient(FakeProvider({"recruiter_assessment": handler}))
    await analysis.assess(llm, match=_match("good"), job=job(), lang="ar")
    assert "Write every text field in Arabic" in seen[0] and "never by their ids" in seen[0]
