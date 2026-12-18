"""Fit ladder (hr_instructions/cv_design_spec.md): applied in order until the PDF has one page.

Never below these minimums, never removing content: after the last step the CV is rendered on two
pages and the user is told why (`TWO_PAGE_REASON`).
"""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class Layout:
    margin_mm: float = 18.0
    spacing: Literal["normal", "min"] = "normal"
    body_pt: float = 11.0
    name_pt: float = 20.0


FIT_LADDER: tuple[Layout, ...] = (
    Layout(),
    Layout(margin_mm=15.0),
    Layout(margin_mm=12.7),
    Layout(margin_mm=12.7, spacing="min"),
    Layout(margin_mm=12.7, spacing="min", body_pt=10.5),
    Layout(margin_mm=12.7, spacing="min", body_pt=10.0),
    Layout(margin_mm=12.7, spacing="min", body_pt=10.0, name_pt=16.0),
)
LAST_STEP = len(FIT_LADDER) - 1
TWO_PAGE_REASON = (
    "Your CV content needs two pages at readable sizes. "
    "Consider removing older or less relevant items yourself."
)


def layout(step: int) -> Layout:
    return FIT_LADDER[min(max(step, 0), LAST_STEP)]
