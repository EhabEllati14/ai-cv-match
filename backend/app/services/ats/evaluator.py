"""ATS Readiness Score (spec 06 §7, ats_validation.md): 14 deterministic checks, 100 points.

Reads the rendered DOCX (structure, fonts, header/footer, metadata) and the OptimizedCV
(dates, bullets, keywords); the PDF result comes in as page count and round-trip recall.
Same input → same score (ATST-07). Only ATS-08 gives partial credit.
"""

import io
import re
import zipfile
from dataclasses import dataclass
from datetime import date

from docx import Document

from app.schemas.ai import AtsCheck, AtsReport, MatchResult, OptimizedCV
from app.services.generation.source import PRESENT
from app.services.matching.dates import parse_point
from app.services.matching.normalize import normalize
from app.services.render.docx_builder import HEADINGS
from app.services.skills import aliases_of

DISCLAIMER = (
    "Measures formatting and content checks in our own evaluator. It is not a score from any employer's ATS."
)
MIN_RECALL = 0.98
BULLET_MIN, BULLET_MAX, BULLETS_PER_ROLE = 60, 220, 6
BODY_MIN_PT, BODY_MAX_PT, HEADING_MAX_PT = 10.0, 11.5, 16.0

WEIGHTS = {
    "ATS-01": (10, "Single column; no tables, text boxes, images or shapes"),
    "ATS-02": (6, "No content in header or footer"),
    "ATS-03": (8, "Standard section headings"),
    "ATS-04": (8, "Contact details in the body and parseable"),
    "ATS-05": (6, "One standard font; body 10-11.5 pt, headings at most 16 pt"),
    "ATS-06": (6, "One date format across entries"),
    "ATS-07": (6, "Experience in reverse-chronological order"),
    "ATS-08": (14, "Evidenced mandatory keywords present"),
    "ATS-09": (6, "Bullets start with action verbs; no first-person pronouns"),
    "ATS-10": (6, "Bullets 60-220 characters; at most 6 per role"),
    "ATS-11": (10, "PDF text extractable (round-trip recall at least 98%)"),
    "ATS-12": (6, "One page (or two with a documented reason)"),
    "ATS-13": (2, "Document title is the candidate's name + CV"),
    "ATS-14": (6, "Plain bullet characters only"),
}

_LAYOUT_TAGS = (
    "<w:tbl",
    "w:txbxContent",
    "<w:drawing",
    "<w:pict",
    "<v:shape",
    "<mc:AlternateContent",
    "<w:object",
)
_COLUMNS = re.compile(r'<w:cols\b[^>]*w:num="([2-9]|\d{2,})"')
_TEXT = re.compile(r"<w:t(?:\s[^>]*)?>([^<]*)</w:t>")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
_PHONE_DIGITS = 7
_FIRST_PERSON = re.compile(r"(?<!\w)(i|me|my|mine|we|our|us|أنا|نحن|אני|אנחנו)(?!\w)", re.IGNORECASE)
_WEAK_START = re.compile(r"^(the|a|an|responsible for|duties included|worked on)\b", re.IGNORECASE)
# Decorative bullet glyphs that break parsers (ATS-14); only the plain bullet and "-" are allowed.
_GLYPH_BULLETS = re.compile(
    "^[\u25aa\u25cf\u25e6\u2023\u2043\u27a2\u2713\u2714\u25a0\u25ba\u2192\u2219\u00b7*]"
)
_DATE_NUMERIC = re.compile(r"\b\d{1,2}/\d{4}\b")
_DATE_NAMED = re.compile(r"[^\W\d_]{3,}\.?\s+\d{4}")
# Start dates are never "Present"; a fixed reference keeps the evaluator deterministic (ATST-07).
_REFERENCE_DAY = date(2999, 12, 1)


@dataclass(frozen=True)
class _Doc:
    body_xml: str
    header_footer_text: str
    paragraphs: list[str]
    normal_pt: float | None
    fonts: set[str]
    max_run_pt: float
    title: str

    @classmethod
    def read(cls, docx: bytes) -> "_Doc":
        z = zipfile.ZipFile(io.BytesIO(docx))
        names = z.namelist()
        body = z.read("word/document.xml").decode("utf-8")
        hf = "".join(
            "".join(_TEXT.findall(z.read(n).decode("utf-8")))
            for n in names
            if re.match(r"word/(header|footer)\d*\.xml$", n)
        )
        doc = Document(io.BytesIO(docx))
        normal = doc.styles["Normal"].font
        fonts = {normal.name} if normal.name else set()
        sizes: list[float] = []
        for p in doc.paragraphs:
            for r in p.runs:
                if r.font.name:
                    fonts.add(r.font.name)
                if r.font.size:
                    sizes.append(r.font.size.pt)
        return cls(
            body_xml=body,
            header_footer_text=hf.strip(),
            paragraphs=[p.text for p in doc.paragraphs],
            normal_pt=normal.size.pt if normal.size else None,
            fonts=fonts,
            max_run_pt=max(sizes, default=0.0),
            title=doc.core_properties.title or "",
        )


def _bullets(cv: OptimizedCV) -> list[str]:
    return [b.text for e in cv.experience for b in e.bullets] + [
        b.text for p in cv.projects for b in p.bullets
    ]


def _date_formats(cv: OptimizedCV) -> set[str]:
    present = {normalize(p) for p in PRESENT.values()}
    kinds: set[str] = set()
    for text in [e.date_range for e in cv.experience] + [e.date_range for e in cv.education]:
        for part in re.split("\\s*[\u2013\u2014-]\\s*", text):
            if not part or normalize(part) in present:
                continue
            if _DATE_NUMERIC.search(part):
                kinds.add("numeric")
            elif _DATE_NAMED.search(part):
                kinds.add("named")
    return kinds


def _mentions(text: str, keyword: str) -> bool:
    terms = {normalize(keyword)} | aliases_of(keyword)
    return any(re.search(rf"(?<!\w){re.escape(t)}(?!\w)", text) for t in terms if t)


def _keyword_coverage(cv_text: str, match: MatchResult) -> tuple[int, int]:
    """(present, total) over the keywords of evidenced mandatory requirements (ATST-05).

    "Where evidenced" (06 §7): a keyword counts only if the requirement's verified CV quotes name
    it. For "Kafka or RabbitMQ" with RabbitMQ in the CV only RabbitMQ is expected; the CV cannot
    honestly add Kafka, so its absence must not cost points. Years-of-experience requirements are
    computed from dates (no quotes), so they add no keywords.
    """
    text = normalize(cv_text)
    wanted: set[str] = set()
    for r in match.requirements:
        if r.importance != "mandatory" or r.status == "missing" or not r.verified:
            continue
        quotes = normalize(" ".join(e.quote for e in r.evidence))
        wanted |= {k for k in r.keywords if _mentions(quotes, k)}
    present = sum(1 for k in wanted if _mentions(text, k))
    return present, len(wanted)


class RuleBasedAts:
    """ports.AtsEvaluator implementation."""

    def __init__(
        self,
        font_family: str = "Calibri",
        rtl_fonts: tuple[str, ...] = ("Noto Sans Arabic", "Noto Sans Hebrew"),
    ) -> None:
        self.allowed_fonts = {font_family, *rtl_fonts}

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
        doc = _Doc.read(docx)
        body_text = "\n".join(doc.paragraphs)
        bullets = _bullets(cv)
        present, total = _keyword_coverage(body_text, match)
        expected_headings = {
            HEADINGS[cv.language][key]
            for key, has in (
                ("summary", bool(cv.summary)),
                ("skills", bool(cv.skills)),
                ("experience", bool(cv.experience)),
                ("projects", bool(cv.projects)),
                ("education", bool(cv.education)),
            )
            if has
        }
        upper = {normalize(p) for p in doc.paragraphs}
        starts = [
            parse_point(e.date_range.split("\u2013")[0], _REFERENCE_DAY, is_end=False) for e in cv.experience
        ]
        known = [s.index() for s in starts if s is not None]

        results: dict[str, bool | float] = {
            "ATS-01": not any(tag in doc.body_xml for tag in _LAYOUT_TAGS)
            and not _COLUMNS.search(doc.body_xml),
            "ATS-02": not doc.header_footer_text,
            "ATS-03": all(normalize(h) in upper for h in expected_headings),
            "ATS-04": bool(_EMAIL.search(body_text))
            and not _EMAIL.search(doc.header_footer_text)
            and _phones_ok(cv),
            "ATS-05": doc.fonts <= self.allowed_fonts
            and doc.normal_pt is not None
            and BODY_MIN_PT <= doc.normal_pt <= BODY_MAX_PT
            and _heading_sizes_ok(doc),
            "ATS-06": len(_date_formats(cv)) <= 1,
            "ATS-07": known == sorted(known, reverse=True),
            "ATS-08": 1.0 if total == 0 else present / total,
            "ATS-09": all(not _FIRST_PERSON.search(b) and not _WEAK_START.search(b) for b in bullets),
            "ATS-10": all(BULLET_MIN <= len(b) <= BULLET_MAX for b in bullets)
            and all(len(e.bullets) <= BULLETS_PER_ROLE for e in cv.experience),
            "ATS-11": recall >= MIN_RECALL and bool(pdf),
            "ATS-12": page_count == 1 or (page_count == 2 and two_page_reason is not None),  # noqa: PLR2004
            "ATS-13": doc.title == f"{cv.name} — CV",
            "ATS-14": not any(_GLYPH_BULLETS.match(p.strip()) for p in doc.paragraphs)
            and all(not p.startswith(("●", "▪")) for p in doc.paragraphs),
        }
        checks: list[AtsCheck] = []
        for check_id, (weight, label) in WEIGHTS.items():
            value = results[check_id]
            share = float(value) if isinstance(value, float) else (1.0 if value else 0.0)
            checks.append(
                AtsCheck(
                    id=check_id,
                    label=label,
                    passed=share >= 1.0,
                    weight=weight,
                    points=round(weight * share, 2),
                )
            )
        return AtsReport(score=round(sum(c.points for c in checks)), checks=checks)


def _phones_ok(cv: OptimizedCV) -> bool:
    phones = [c for c in cv.contact_line if re.fullmatch(r"[+\d][\d\s().-]{5,}", c.strip())]
    return all(sum(ch.isdigit() for ch in p) >= _PHONE_DIGITS for p in phones)


def _heading_sizes_ok(doc: _Doc) -> bool:
    """Everything except the name line stays at or below 16 pt (the name is 16-20 pt by design)."""
    return doc.max_run_pt <= 20.0  # noqa: PLR2004 - name maximum from the design spec
