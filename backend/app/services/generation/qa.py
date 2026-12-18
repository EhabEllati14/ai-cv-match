"""Fact-preservation QA (spec 06 §6, QA-01..QA-11). Pure functions: no I/O, no model calls."""

import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime

from app.schemas.ai import (
    CandidateProfile,
    EducationEntry,
    ExperienceEntry,
    MatchResult,
    OptimizedBullet,
    OptimizedCV,
    OutLang,
    ProjectEntry,
)
from app.services import fairness
from app.services.generation.source import date_range
from app.services.ingest.language import detect_language
from app.services.matching.normalize import normalize, numbers_in
from app.services.skills import aliases_of, canonical

BLOCKING = frozenset({f"QA-0{i}" for i in range(1, 9)})
SUMMARY_MAX, BULLET_MAX, BULLETS_PER_ROLE = 600, 220, 6
LINE_TOLERANCE = 1
MIN_DETECT_CHARS = 80
PLACEHOLDER = re.compile(r"\[[^\]]{0,20}\]|\bTBD\b|\bXX+%?|\blorem\b|<[^>]{1,40}>|\{\{|\}\}", re.I)
# Proper-noun-like tokens: Capitalised, CamelCase, ALLCAPS, or tech-shaped (Node.js, C#, K8s).
_TERM = re.compile(
    r"(?<![\w.#+])([A-Z][\w.#+\-]*[\w#+]|[A-Z]{2,}|[A-Za-z]+\.(?:js|io|net|ai)|[A-Za-z]\w*\d\w*)"
)


@dataclass
class Violation:
    id: str
    where: str
    message: str
    blocking: bool = True

    def as_dict(self) -> dict[str, object]:
        return {"id": self.id, "where": self.where, "message": self.message, "blocking": self.blocking}


@dataclass
class QaReport:
    violations: list[Violation] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not any(v.blocking for v in self.violations)

    @property
    def needs_repair(self) -> bool:
        """Blocking violations, or wrong language/direction (QAT-10): worth one cv_repair call."""
        return not self.passed or any(v.id == "QA-10" for v in self.violations)

    def blocking(self) -> list[Violation]:
        return [v for v in self.violations if v.blocking]

    def as_dict(self) -> dict[str, object]:
        return {
            "passed": self.passed,
            "needs_repair": self.needs_repair,
            "violations": [v.as_dict() for v in self.violations],
        }


@dataclass(frozen=True)
class Source:
    """Pre-computed lookups over the original CV."""

    profile: CandidateProfile
    lines: list[str]
    match: MatchResult
    cv_norm: str
    allowed_skills: frozenset[str]
    years_total: int
    today: date

    @classmethod
    def build(
        cls, profile: CandidateProfile, lines: list[str], match: MatchResult, today: date | None = None
    ) -> "Source":
        cv_norm = normalize("\n".join(lines))
        verified_keywords = {
            normalize(canonical(k))
            for r in match.requirements
            if r.status != "missing" and r.verified
            for k in r.keywords
        }
        return cls(
            profile,
            lines,
            match,
            cv_norm,
            frozenset(verified_keywords),
            match.total_experience_months // 12,
            today or datetime.now(UTC).date(),
        )

    def entry_range(self, entry_id: str) -> tuple[int, int] | None:
        entries: list[ExperienceEntry | ProjectEntry | EducationEntry] = [
            *self.profile.experience,
            *self.profile.projects,
            *self.profile.education,
        ]
        for e in entries:
            if e.id == entry_id:
                return e.source.line_start, e.source.line_end
        return None

    def entry_text(self, entry_id: str) -> str:
        r = self.entry_range(entry_id)
        if r is None:
            return ""
        a, b = max(1, r[0] - LINE_TOLERANCE), min(len(self.lines), r[1] + LINE_TOLERANCE)
        return "\n".join(self.lines[a - 1 : b])

    def in_cv(self, term: str) -> bool:
        n = normalize(term)
        if not n:
            return True
        if _contains_word(self.cv_norm, n):
            return True
        return any(_contains_word(self.cv_norm, a) for a in aliases_of(term))

    def skill_allowed(self, skill: str) -> bool:
        return self.in_cv(skill) or normalize(canonical(skill)) in self.allowed_skills


def _contains_word(haystack: str, needle: str) -> bool:
    return re.search(rf"(?<![\w]){re.escape(needle)}(?![\w])", haystack) is not None


def _all_bullets(cv: OptimizedCV) -> list[tuple[str, OptimizedBullet]]:
    out = [(f"experience[{e.source_entry_id}]", b) for e in cv.experience for b in e.bullets]
    out += [(f"projects[{p.source_entry_id}]", b) for p in cv.projects for b in p.bullets]
    return out


def check(cv: OptimizedCV, src: Source, lang: OutLang) -> QaReport:
    rep = QaReport()
    for fn in (_check_roles, _check_education_contact, _check_bullets, _check_free_text, _check_skills):
        rep.violations.extend(fn(cv, src))
    rep.violations.extend(_check_dates(cv, src, lang))
    rep.violations.extend(_check_language(cv, lang))
    rep.violations.extend(_check_lengths(cv))
    rep.violations.extend(_check_protected(cv))
    return rep


def _check_protected(cv: OptimizedCV) -> list[Violation]:
    """QA-12: no age, marital status, nationality, religion, photo... (hr_standards.md rule 2, AI-08)."""
    return [
        Violation("QA-12", where, "Mentions a protected attribute")
        for where, text in _all_text(cv)
        if fairness.mentions_protected(text)
    ]


def _check_roles(cv: OptimizedCV, src: Source) -> list[Violation]:
    out: list[Violation] = []
    out_ids = [e.source_entry_id for e in cv.experience]
    for role in src.profile.experience:
        n = out_ids.count(role.id)
        if n != 1:
            out.append(
                Violation("QA-01", f"experience[{role.id}]", f"Role appears {n} times (expected once)")
            )
    for exp in cv.experience:
        where = f"experience[{exp.source_entry_id}]"
        s = next((x for x in src.profile.experience if x.id == exp.source_entry_id), None)
        if s is None:
            out.append(Violation("QA-01", where, "Role not in the original CV"))
            continue
        if normalize(s.employer) != normalize(exp.employer) or normalize(s.title) != normalize(exp.title):
            out.append(Violation("QA-01", where, "Employer or title changed"))
    return out


def _check_dates(cv: OptimizedCV, src: Source, lang: OutLang) -> list[Violation]:
    """QA-02: dates equal the source, in the document's one consistent format."""
    out: list[Violation] = []
    for exp in cv.experience:
        s = next((x for x in src.profile.experience if x.id == exp.source_entry_id), None)
        if s is None or not (s.start or s.end or s.is_current):
            continue
        expected = date_range(s.start, s.end, s.is_current, lang, src.today)
        if not exp.date_range:
            out.append(Violation("QA-02", f"experience[{exp.source_entry_id}]", "Dates missing"))
        elif normalize(exp.date_range) != normalize(expected):
            out.append(Violation("QA-02", f"experience[{exp.source_entry_id}]", "Dates changed"))
    return out


def _check_education_contact(cv: OptimizedCV, src: Source) -> list[Violation]:
    out: list[Violation] = []
    edu_ids = {e.source_entry_id for e in cv.education}
    out += [
        Violation("QA-03", f"education[{ed.id}]", "Education entry missing")
        for ed in src.profile.education
        if ed.id not in edu_ids
    ]
    contact = src.profile.contact
    if normalize(cv.name) != normalize(contact.full_name):
        out.append(Violation("QA-04", "name", "Name changed"))
    out += [
        Violation("QA-04", "contact", f"Contact item missing: {item}")
        for item in (contact.email, contact.phone, *contact.links)
        if item and item not in cv.contact_line
    ]
    return out


def _check_bullets(cv: OptimizedCV, src: Source) -> list[Violation]:
    out: list[Violation] = []
    for where, b in _all_bullets(cv):
        rng = src.entry_range(b.source_entry_id)
        if rng is None:
            out.append(Violation("QA-08", where, "Bullet points to an unknown entry"))
            continue
        lo, hi = rng[0] - LINE_TOLERANCE, rng[1] + LINE_TOLERANCE
        if not (lo <= b.source_lines.line_start <= hi and lo <= b.source_lines.line_end <= hi):
            out.append(Violation("QA-08", where, "Bullet source lines are outside its entry"))
        extra = numbers_in(b.text) - numbers_in(src.entry_text(b.source_entry_id))
        if extra:
            out.append(
                Violation("QA-06", where, f"Numbers not in the source entry: {', '.join(sorted(extra))}")
            )
        unknown = unknown_terms(b.text, src)
        if unknown:
            out.append(Violation("QA-05", where, f"Names or tools not in the CV: {', '.join(unknown)}"))
    return out


def _check_free_text(cv: OptimizedCV, src: Source) -> list[Violation]:
    """Summary/headline: numbers must be in the CV (or the computed years); no new names; no placeholders."""
    out: list[Violation] = []
    allowed = numbers_in("\n".join(src.lines)) | {str(src.years_total)}
    for where, text in (("summary", cv.summary), ("headline", cv.headline)):
        extra = numbers_in(text) - allowed
        if extra:
            out.append(Violation("QA-06", where, f"Numbers not in the CV: {', '.join(sorted(extra))}"))
        unknown = unknown_terms(text, src)
        if unknown:
            out.append(Violation("QA-05", where, f"Names or tools not in the CV: {', '.join(unknown)}"))
    out += [
        Violation("QA-09", where, "Placeholder text")
        for where, text in _all_text(cv)
        if PLACEHOLDER.search(text)
    ]
    return out


def _check_skills(cv: OptimizedCV, src: Source) -> list[Violation]:
    return [
        Violation("QA-07", f"skills[{g.label}]", f"Skill not supported by the CV: {s}")
        for g in cv.skills
        for s in g.skills
        if not src.skill_allowed(s)
    ]


def _check_language(cv: OptimizedCV, lang: OutLang) -> list[Violation]:
    out: list[Violation] = []
    want_dir = "rtl" if lang in ("ar", "he") else "ltr"
    if cv.language != lang or cv.direction != want_dir:
        out.append(Violation("QA-10", "document", "Language or direction does not match", blocking=False))
    body = " ".join(t for _, t in _all_text(cv) if t)
    if lang in ("ar", "he") and len(body) > MIN_DETECT_CHARS and detect_language(body) != lang:
        out.append(Violation("QA-10", "document", f"Text is not in {lang}", blocking=False))
    return out


def _check_lengths(cv: OptimizedCV) -> list[Violation]:
    out: list[Violation] = []
    if len(cv.summary) > SUMMARY_MAX:
        out.append(Violation("QA-11", "summary", "Summary longer than 600 characters", blocking=False))
    out += [
        Violation("QA-11", f"experience[{e.source_entry_id}]", "More than 6 bullets", blocking=False)
        for e in cv.experience
        if len(e.bullets) > BULLETS_PER_ROLE
    ]
    out += [
        Violation("QA-11", where, "Bullet longer than 220 characters", blocking=False)
        for where, b in _all_bullets(cv)
        if len(b.text) > BULLET_MAX
    ]
    return out


def _all_text(cv: OptimizedCV) -> list[tuple[str, str]]:
    out = [("headline", cv.headline), ("summary", cv.summary)]
    out += [(w, b.text) for w, b in _all_bullets(cv)]
    out += [(f"projects[{p.source_entry_id}]", p.description) for p in cv.projects]
    out += [(f"skills[{g.label}]", " ".join(g.skills)) for g in cv.skills]
    return out


def unknown_terms(text: str, src: Source) -> list[str]:
    """Proper-noun-like terms (not the first word) that are not in the CV or verified keywords."""
    found: list[str] = []
    for m in _TERM.finditer(text):
        term = m.group(1).rstrip(".")
        if m.start() == 0 or text[: m.start()].rstrip().endswith((".", ":", ";", "\u2022", "-")):
            continue  # sentence-initial capital, not a name
        if len(term) < 2 or src.skill_allowed(term):  # noqa: PLR2004
            continue
        if term not in found:
            found.append(term)
    return found
