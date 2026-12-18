"""Last QA fallback (spec 06 §6): whatever still fails after one repair is replaced by the source.

Bullets go back to their original wording, unsupported skills are removed, free text that
invents names or numbers falls back to the CV's own headline/summary. Nothing new is written.
"""

from datetime import date

from app.schemas.ai import CandidateProfile, OptimizedBullet, OptimizedCV, OutLang, SourceRef
from app.services import fairness
from app.services.generation import qa
from app.services.generation.source import enforce_source_facts, source_bullet
from app.services.matching.normalize import numbers_in


def _bullet_ok(b: OptimizedBullet, src: qa.Source) -> bool:
    rng = src.entry_range(b.source_entry_id)
    if rng is None:
        return False
    extra = numbers_in(b.text) - numbers_in(src.entry_text(b.source_entry_id))
    return (
        not extra
        and not qa.unknown_terms(b.text, src)
        and not qa.PLACEHOLDER.search(b.text)
        and not fairness.mentions_protected(b.text)
    )


def _restore_bullet(b: OptimizedBullet, src: qa.Source, profile: CandidateProfile) -> OptimizedBullet | None:
    rng = src.entry_range(b.source_entry_id)
    if rng is None:
        return None  # points to an entry the CV does not have: drop it
    lines = SourceRef(line_start=rng[0], line_end=rng[1])
    if _bullet_ok(b, src):
        lo, hi = rng[0] - qa.LINE_TOLERANCE, rng[1] + qa.LINE_TOLERANCE
        inside = lo <= b.source_lines.line_start <= hi and lo <= b.source_lines.line_end <= hi
        return b if inside else b.model_copy(update={"source_lines": lines})
    text = source_bullet(profile, b.source_entry_id, b.source_lines, b.text)
    if fairness.mentions_protected(text):
        return None  # even the original wording names a protected attribute: leave it out
    return OptimizedBullet(text=text, source_entry_id=b.source_entry_id, source_lines=lines)


def _free_text_ok(text: str, src: qa.Source) -> bool:
    allowed = numbers_in("\n".join(src.lines)) | {str(src.years_total)}
    return (
        not (numbers_in(text) - allowed)
        and not qa.unknown_terms(text, src)
        and not qa.PLACEHOLDER.search(text)
        and not fairness.mentions_protected(text)
    )


def restore_from_source(
    cv: OptimizedCV, src: qa.Source, profile: CandidateProfile, lang: OutLang, today: date
) -> OptimizedCV:
    out = cv.model_copy(deep=True)
    enforce_source_facts(out, profile, lang, today)  # QA-01…QA-04
    for exp in out.experience:
        exp.bullets = [r for b in exp.bullets if (r := _restore_bullet(b, src, profile)) is not None]
    for proj in out.projects:
        proj.bullets = [r for b in proj.bullets if (r := _restore_bullet(b, src, profile)) is not None]
        if not _free_text_ok(proj.description, src):
            original = next((p for p in profile.projects if p.id == proj.source_entry_id), None)
            proj.description = fairness.drop_protected_sentences(original.description if original else "")[0]
    if not _free_text_ok(out.summary, src):
        out.summary = fairness.drop_protected_sentences(profile.summary or "")[0]
    if not _free_text_ok(out.headline, src):
        fallback = profile.experience[0].title if profile.experience else out.name
        headline = profile.headline or fallback
        out.headline = fallback if fairness.mentions_protected(headline) else headline
    for group in out.skills:
        group.skills = [s for s in group.skills if src.skill_allowed(s)]
    out.skills = [g for g in out.skills if g.skills]
    out.change_log = [
        *out.change_log,
        "Some wording was restored from your original CV to keep every fact exact.",
    ][-8:]
    return out
