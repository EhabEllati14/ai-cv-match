"""Deterministic Job Match Score (06 §5). The model never outputs the final number."""

from collections import defaultdict
from dataclasses import dataclass
from typing import Literal

from app.schemas.ai import Category, Requirement, Status

POINTS: dict[Status, float] = {"demonstrated": 1.0, "supported": 0.6, "missing": 0.0}
IMPORTANCE_WEIGHT = {"mandatory": 2, "preferred": 1}
CATEGORY_WEIGHT: dict[Category, int] = {
    "technical_skills": 30,
    "experience": 25,
    "responsibilities": 15,
    "projects": 10,
    "education": 10,
    "certifications": 4,
    "languages": 3,
    "soft_skills": 3,
}
Verdict = Literal["strong", "good", "partial", "weak"]
STRONG, GOOD, PARTIAL = 80, 65, 50


@dataclass(frozen=True)
class CategoryScore:
    category: Category
    score: int
    requirements_count: int


@dataclass(frozen=True)
class ScoreResult:
    overall: int
    categories: list[CategoryScore]
    verdict: Verdict
    capped_by_mandatory_gap: bool


def _round(x: float) -> int:
    return int(x + 0.5)  # half-up, deterministic (Python's round() is banker's rounding)


def score(requirements: list[Requirement], statuses: dict[str, Status]) -> ScoreResult:
    num: dict[Category, float] = defaultdict(float)
    den: dict[Category, int] = defaultdict(int)
    count: dict[Category, int] = defaultdict(int)
    mandatory_missing = False
    for req in requirements:
        status = statuses.get(req.id, "missing")
        w = IMPORTANCE_WEIGHT[req.importance]
        num[req.category] += POINTS[status] * w
        den[req.category] += w
        count[req.category] += 1
        mandatory_missing |= req.importance == "mandatory" and status == "missing"
    categories = [
        CategoryScore(c, _round(100 * num[c] / den[c]), count[c]) for c in CATEGORY_WEIGHT if den.get(c)
    ]
    if not categories:
        return ScoreResult(0, [], "weak", False)
    exact = {c: 100 * num[c] / d for c, d in den.items() if d}
    total_w = sum(CATEGORY_WEIGHT[c] for c in exact)
    overall = _round(sum(CATEGORY_WEIGHT[c] * v for c, v in exact.items()) / total_w)
    verdict: Verdict = (
        "strong"
        if overall >= STRONG
        else "good"
        if overall >= GOOD
        else "partial"
        if overall >= PARTIAL
        else "weak"
    )
    capped = mandatory_missing and verdict == "strong"
    return ScoreResult(overall, categories, "good" if capped else verdict, capped)


def experience_status(months: int, required_years: int) -> Status:
    if months >= required_years * 12:
        return "demonstrated"
    if months >= required_years * 12 * 0.75:
        return "supported"
    return "missing"
