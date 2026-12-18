"""What the generation graph needs from rendering (T15) and ATS scoring (T16)."""

from typing import Protocol

from app.schemas.ai import AtsReport, MatchResult, OptimizedCV
from app.services.generation.fit import Layout


class Renderer(Protocol):
    async def render_docx(self, cv: OptimizedCV, layout: Layout) -> bytes: ...
    async def to_pdf(self, docx: bytes) -> bytes: ...
    def page_count(self, pdf: bytes) -> int: ...
    def roundtrip_recall(self, pdf: bytes, cv: OptimizedCV) -> float: ...


class AtsEvaluator(Protocol):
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
    ) -> AtsReport: ...
