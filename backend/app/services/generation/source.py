"""Facts that always come from the source CV, never from the model (06 §6, QA-01..QA-04).

The model writes wording (headline, summary, bullets, skill grouping). Names, employers, titles,
institutions, degrees, dates and contact details are copied from the CandidateProfile by code.
"""

from datetime import date

from rapidfuzz import fuzz, process

from app.schemas.ai import (
    CandidateProfile,
    OptimizedBullet,
    OptimizedCV,
    OptimizedEducation,
    OptimizedExperience,
    OutLang,
    SourceRef,
)
from app.services.matching.dates import has_month, parse_point
from app.services.matching.normalize import normalize

PRESENT: dict[str, str] = {"en": "Present", "ar": "حتى الآن", "he": "היום"}
# hr_instructions/ats_validation.md rule 4: `MMM YYYY` in English, localized month names in Arabic
# (Modern Standard Arabic) and Hebrew, digits 0-9.
MONTH_NAMES: dict[str, tuple[str, ...]] = {
    "en": ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"),
    "ar": (
        "يناير",
        "فبراير",
        "مارس",
        "أبريل",
        "مايو",
        "يونيو",
        "يوليو",
        "أغسطس",
        "سبتمبر",
        "أكتوبر",
        "نوفمبر",
        "ديسمبر",
    ),
    "he": (
        "ינואר",
        "פברואר",
        "מרץ",
        "אפריל",
        "מאי",
        "יוני",
        "יולי",
        "אוגוסט",
        "ספטמבר",
        "אוקטובר",
        "נובמבר",
        "דצמבר",
    ),
}
DASH = " \u2013 "


def _point(text: str | None, lang: OutLang, today: date, *, is_end: bool) -> str:
    if not text:
        return ""
    p = parse_point(text, today, is_end=is_end)
    if p is None:
        return text.strip()
    month = has_month(text)
    return f"{MONTH_NAMES[lang][p.month - 1]} {p.year}" if month else str(p.year)


def degree_text(degree: str | None, field: str | None) -> str:
    """ "BSc" + "Computer Science" -> "BSc, Computer Science"; the field is not repeated when the
    degree already names it ("BSc Computer Science, Computer Science", local smoke test T23)."""
    d, f = (degree or "").strip(), (field or "").strip()
    if f and normalize(f) in normalize(d):
        return d
    return ", ".join(x for x in (d, f) if x)


def date_range(start: str | None, end: str | None, is_current: bool, lang: OutLang, today: date) -> str:
    """One consistent date format for the whole document (QA-02, ATS-06)."""
    s = _point(start, lang, today, is_end=False)
    e = PRESENT[lang] if is_current else _point(end, lang, today, is_end=True)
    if s and e and s != e:
        return f"{s}{DASH}{e}"
    return s or e


def contact_line(profile: CandidateProfile) -> list[str]:
    c = profile.contact
    return [v for v in (c.email, c.phone, c.location, *c.links) if v][:8]


def enforce_source_facts(cv: OptimizedCV, profile: CandidateProfile, lang: OutLang, today: date) -> list[str]:
    """Overwrite factual fields from the source; restore missing entries. Returns repair notes."""
    notes: list[str] = []
    cv.language = lang
    cv.direction = "rtl" if lang in ("ar", "he") else "ltr"
    cv.name = profile.contact.full_name
    cv.contact_line = contact_line(profile)

    by_id = {e.source_entry_id: e for e in cv.experience}
    rebuilt: list[OptimizedExperience] = []
    for src in profile.experience:
        out = by_id.get(src.id)
        if out is None:
            notes.append(f"Restored missing role: {src.title}, {src.employer}")
            out = OptimizedExperience(
                source_entry_id=src.id,
                employer=src.employer,
                title=src.title,
                date_range="",
                bullets=[
                    OptimizedBullet(text=b, source_entry_id=src.id, source_lines=src.source)
                    for b in src.bullets[:6]
                ],
            )
        out.employer, out.title, out.location = src.employer, src.title, src.location
        out.date_range = date_range(src.start, src.end, src.is_current, lang, today)
        rebuilt.append(out)
    # Order: reverse-chronological by start date, stable for unparseable dates (ATS-07).
    order = {e.id: i for i, e in enumerate(profile.experience)}

    def start_key(e: OptimizedExperience) -> tuple[int, int]:
        src = next(s for s in profile.experience if s.id == e.source_entry_id)
        p = parse_point(src.start, today, is_end=False)
        return (-(p.index() if p else -1), order[src.id])

    cv.experience = sorted(rebuilt, key=start_key)

    edu_by_id = {e.source_entry_id: e for e in cv.education}
    edu: list[OptimizedEducation] = []
    for src_e in profile.education:
        out_e = edu_by_id.get(src_e.id)
        if out_e is None:
            notes.append(f"Restored missing education: {src_e.institution}")
            out_e = OptimizedEducation(source_entry_id=src_e.id, institution=src_e.institution, degree="")
        out_e.institution = src_e.institution
        out_e.degree = degree_text(src_e.degree, src_e.field) or src_e.institution
        out_e.date_range = date_range(src_e.start, src_e.end, False, lang, today)
        if src_e.minor and not out_e.details:
            out_e.details = src_e.minor
        edu.append(out_e)
    cv.education = edu

    known_projects = {p.id for p in profile.projects}
    cv.projects = [p for p in cv.projects if p.source_entry_id in known_projects]
    for p in cv.projects:
        src_p = next(x for x in profile.projects if x.id == p.source_entry_id)
        p.name = src_p.name
    cv.certifications = [c for c in cv.certifications if c in profile.certifications] or list(
        profile.certifications
    )
    cv.languages = list(profile.languages)
    return notes


def source_bullet(profile: CandidateProfile, entry_id: str, ref: SourceRef, fallback: str) -> str:
    """The original wording for a bullet, used when a rewritten bullet fails QA."""
    entry = next((e for e in profile.experience if e.id == entry_id), None)
    pool: list[str] = list(entry.bullets) if entry else []
    if not pool:
        proj = next((p for p in profile.projects if p.id == entry_id), None)
        pool = [proj.description] if proj and proj.description else []
    if not pool:
        return fallback
    best = process.extractOne(fallback, pool, scorer=fuzz.token_set_ratio)
    return best[0] if best else pool[0]
