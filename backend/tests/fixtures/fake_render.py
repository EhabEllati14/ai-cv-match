"""Renderer and ATS evaluator stand-ins for generation-graph tests (the real ones: T15, T16)."""

import json
from dataclasses import dataclass, field

from app.schemas.ai import AtsCheck, AtsReport, MatchResult, OptimizedCV
from app.services.generation.fit import Layout


@dataclass
class FakeRenderer:
    pages: int = 1  # page count reported for every render
    recall: float = 1.0
    layouts: list[Layout] = field(default_factory=list)

    async def render_docx(self, cv: OptimizedCV, layout: Layout) -> bytes:
        self.layouts.append(layout)
        return b"DOCX" + json.dumps({"name": cv.name, "body_pt": layout.body_pt}).encode()

    async def to_pdf(self, docx: bytes) -> bytes:
        return b"%PDF-1.7 " + docx

    def page_count(self, pdf: bytes) -> int:
        return self.pages

    def roundtrip_recall(self, pdf: bytes, cv: OptimizedCV) -> float:
        return self.recall


@dataclass
class FakeAts:
    calls: list[dict[str, object]] = field(default_factory=list)

    def evaluate(
        self,
        *,
        cv: OptimizedCV,
        docx: bytes,
        pdf: bytes,
        match: MatchResult,
        page_count: int,
        two_page_reason: str | None,
        recall: float,
    ) -> AtsReport:
        self.calls.append({"page_count": page_count, "two_page_reason": two_page_reason, "recall": recall})
        return AtsReport(
            score=92,
            checks=[
                AtsCheck(
                    id="ATS-12",
                    label="One page",
                    passed=page_count == 1,
                    weight=6,
                    points=6.0 if page_count == 1 else 0.0,
                )
            ],
        )
