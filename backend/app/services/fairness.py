"""Protected attributes never appear in assessments or generated CVs (hr_standards.md rule 2, AI-08).

The prompt already forbids them; this is the deterministic safety net. A sentence or list item
that mentions a protected attribute is removed, not rewritten, so nothing new is invented.
"""

import re

from app.core.logging import get_logger

log = get_logger(__name__)

# English, Arabic and Hebrew wording for age, gender, marital/family status, religion, ethnicity,
# nationality, disability/health, pregnancy and photos.
_TERMS = (
    # English. Deliberately absent: "race" (race conditions), "single" (single page), "picture".
    r"\d{2}\s*-?\s*years?\s*old|aged?\s+\d{2}|age|date of birth|born in \d{4}|gender|male|female"
    r"|married|divorced|widowed|marital status|marital|spouse|wife|husband|children"
    r"|pregnant|pregnancy|maternity"
    r"|religion|religious|muslim|christian|jewish|ethnicity|ethnic|racial|nationality|citizenship"
    r"|disability|disabled|health condition|illness|photo|headshot|appearance"
    # Arabic
    r"|العمر|عمره|عمرها|مواليد|متزوج|متزوجة|أعزب|عزباء|الحالة الاجتماعية"
    r"|الديانة|مسلم|مسيحي|الجنسية|صورة شخصية|إعاقة"
    # Hebrew
    r"|גיל|נשוי|נשואה|רווק|רווקה|מצב משפחתי|דת|לאום|אזרחות|תמונה|מוגבלות"
)
# Unicode-aware word boundaries: "age" never matches inside "usage", "דת" never inside "עבודת".
_PROTECTED = re.compile(rf"(?<!\w)(?:{_TERMS})(?!\w)", re.IGNORECASE)
_SENTENCES = re.compile(r"(?<=[.!?\u061f])\s+")


def mentions_protected(text: str) -> bool:
    return bool(_PROTECTED.search(text))


def drop_protected_sentences(text: str) -> tuple[str, int]:
    """Text without the sentences that mention a protected attribute, and how many were dropped."""
    sentences = _SENTENCES.split(text.strip())
    kept = [s for s in sentences if not mentions_protected(s)]
    return " ".join(kept), len(sentences) - len(kept)


def drop_protected_items(items: list[str]) -> tuple[list[str], int]:
    kept = [i for i in items if not mentions_protected(i)]
    return kept, len(items) - len(kept)


def log_dropped(where: str, count: int) -> None:
    if count:
        log.warning("protected_attribute_removed", where=where, count=count)  # counts only
