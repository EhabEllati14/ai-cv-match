"""OptimizedCV → DOCX (hr_instructions/cv_design_spec.md, ats_validation.md).

One column, no tables/text boxes/images, nothing in header/footer, `•` bullets, one date tab stop.
RTL (ar/he): paragraphs `w:bidi`, Arabic/Hebrew runs `w:rtl` in the script font, Latin terms as
separate LTR runs, dates on the "end" tab stop (left side in RTL).
"""

import io
import re
from dataclasses import dataclass

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor
from docx.text.paragraph import Paragraph

from app.schemas.ai import OptimizedCV, OutLang
from app.services.generation.fit import Layout

HEADINGS: dict[OutLang, dict[str, str]] = {
    "en": {
        "summary": "Professional Summary",
        "skills": "Technical Skills",
        "experience": "Professional Experience",
        "projects": "Projects",
        "education": "Education",
        "certifications": "Certifications",
        "languages": "Languages",
    },
    "ar": {
        "summary": "الملخص المهني",
        "skills": "المهارات التقنية",
        "experience": "الخبرة المهنية",
        "projects": "المشاريع",
        "education": "التعليم",
        "certifications": "الشهادات",
        "languages": "اللغات",
    },
    "he": {
        "summary": "תקציר מקצועי",
        "skills": "כישורים טכניים",
        "experience": "ניסיון מקצועי",
        "projects": "פרויקטים",
        "education": "השכלה",
        "certifications": "הסמכות",
        "languages": "שפות",
    },
}
DEFAULT_ORDER = ("summary", "skills", "experience", "projects", "education", "certifications", "languages")
GRADUATE_ORDER = ("summary", "education", "projects", "skills", "experience", "certifications", "languages")
GREY = RGBColor(0x33, 0x33, 0x33)
BULLET = "•"
CONTACT_SEP = " · "
BULLET_INDENT_MM = 4

# XML 1.0 forbids most control characters; emoji and pictographs break ATS parsers (REN-11).
_XML_INVALID = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]")
_EMOJI = re.compile("[\U0001f000-\U0001faff\U00002600-\U000027bf\U0001f900-\U0001f9ff️‍\U000e0000-\U000e007f]")
# Latin words, numbers and tech-shaped tokens inside RTL text keep LTR runs (C++, Node.js, 2021).
_RTL_LETTER = re.compile(r"[\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufeff]")
_LATIN_RUN = re.compile(r"[A-Za-z0-9][A-Za-z0-9#+.\-/_&@']*(?:\s+[A-Za-z0-9][A-Za-z0-9#+.\-/_&@']*)*")


def clean_run(text: str) -> str:
    """Remove XML-invalid characters and emoji; keep spaces and tabs (they carry layout)."""
    return _EMOJI.sub("", _XML_INVALID.sub("", text))


def clean_text(text: str) -> str:
    return clean_run(text).strip()


@dataclass(frozen=True)
class Fonts:
    ltr: str = "Calibri"
    ar: str = "Noto Sans Arabic"
    he: str = "Noto Sans Hebrew"

    def script(self, lang: OutLang) -> str:
        return {"ar": self.ar, "he": self.he}.get(lang, self.ltr)


def is_letter_size(cv: OptimizedCV) -> bool:
    """US Letter when the contact location is in the US or Canada (design spec), else A4."""
    location = next((c for c in cv.contact_line if "@" not in c and not c.startswith("http")), "")
    return bool(location and re.search(r"\b(usa|united states|canada|u\.s\.)\b", location, re.IGNORECASE))


class _Writer:
    def __init__(self, cv: OptimizedCV, layout: Layout, fonts: Fonts) -> None:
        self.cv = cv
        self.layout = layout
        self.fonts = fonts
        self.rtl = cv.direction == "rtl"
        self.doc = Document()
        self.text_width_mm = 0.0

    # ---------------------------------------------------------------- page and styles

    def setup(self) -> None:
        section = self.doc.sections[0]
        section.orientation = WD_ORIENT.PORTRAIT
        width, height = (Mm(215.9), Mm(279.4)) if is_letter_size(self.cv) else (Mm(210), Mm(297))
        section.page_width, section.page_height = width, height
        m = Mm(self.layout.margin_mm)
        section.left_margin = section.right_margin = section.top_margin = section.bottom_margin = m
        section.header_distance = section.footer_distance = Mm(0)
        self.text_width_mm = width.mm - 2 * self.layout.margin_mm
        normal = self.doc.styles["Normal"]
        normal.font.name = self.fonts.ltr
        normal.font.size = Pt(self.layout.body_pt)
        rpr = normal.element.get_or_add_rPr()
        fonts = rpr.find(qn("w:rFonts"))
        if fonts is None:
            fonts = OxmlElement("w:rFonts")
            rpr.insert(0, fonts)
        for attr in ("w:ascii", "w:hAnsi", "w:eastAsia"):
            fonts.set(qn(attr), self.fonts.ltr)
        fonts.set(qn("w:cs"), self.fonts.script(self.cv.language))
        pf = normal.paragraph_format
        pf.space_before, pf.space_after, pf.line_spacing = Pt(0), Pt(0), 1.0

        props = self.doc.core_properties
        props.title = f"{self.cv.name} — CV"
        props.author = self.cv.name
        props.last_modified_by = self.cv.name
        props.comments = props.keywords = props.subject = props.category = ""
        props.revision = 1

    # ---------------------------------------------------------------- paragraphs and runs

    def paragraph(self, *, before: float = 0, after: float = 0) -> Paragraph:
        p = self.doc.add_paragraph()
        pf = p.paragraph_format
        pf.space_before, pf.space_after, pf.line_spacing = Pt(before), Pt(after), 1.0
        if self.rtl:
            p.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            ppr = p._p.get_or_add_pPr()
            ppr.insert(0, OxmlElement("w:bidi"))
        return p

    def text(self, p: Paragraph, text: str, *, size: float, bold: bool = False, grey: bool = False) -> None:
        text = clean_run(text)
        if not text.strip():
            return
        parts = self._split(text) if self.rtl else [(text, False)]
        for chunk, rtl in parts:
            run = p.add_run(chunk)
            run.bold = bold
            run.font.size = Pt(size)
            if grey:
                run.font.color.rgb = GREY
            if not self.rtl:
                continue
            rpr = run._r.get_or_add_rPr()
            if rtl:
                rpr.append(OxmlElement("w:rtl"))
            else:
                # In an RTL paragraph LibreOffice gives digits and punctuation the complex-script
                # font; the Arabic/Hebrew fonts have no digits, so a fallback font (even an emoji
                # font) was used and a "/" was lost. Latin runs use the Latin font for both.
                run.font.name = self.fonts.ltr
                rpr.get_or_add_rFonts().set(qn("w:cs"), self.fonts.ltr)
            cs_size = OxmlElement("w:szCs")  # complex-script size, also used for digits in RTL text
            cs_size.set(qn("w:val"), str(int(size * 2)))
            rpr.append(cs_size)
            if bold:
                rpr.append(OxmlElement("w:bCs"))

    def _split(self, text: str) -> list[tuple[str, bool]]:
        out: list[tuple[str, bool]] = []
        pos = 0
        for m in _LATIN_RUN.finditer(text):
            if m.start() > pos:
                out.append((text[pos : m.start()], True))
            out.append((m.group(0), False))
            pos = m.end()
        if pos < len(text):
            out.append((text[pos:], True))
        # Only chunks with Arabic/Hebrew letters are RTL runs; a dash or comma between Latin terms is not.
        return [(chunk, rtl and bool(_RTL_LETTER.search(chunk))) for chunk, rtl in out]

    def end_tab(self, p: Paragraph) -> None:
        """One tab stop at the text edge: right in LTR, left in RTL ("end" follows direction)."""
        ppr = p._p.get_or_add_pPr()
        tabs = OxmlElement("w:tabs")
        tab = OxmlElement("w:tab")
        tab.set(qn("w:val"), "end")
        tab.set(qn("w:pos"), str(int(Mm(self.text_width_mm).twips)))
        tabs.append(tab)
        ppr.append(tabs)

    def bottom_border(self, p: Paragraph) -> None:
        ppr = p._p.get_or_add_pPr()
        border = OxmlElement("w:pBdr")
        bottom = OxmlElement("w:bottom")
        for k, v in (("w:val", "single"), ("w:sz", "4"), ("w:space", "1"), ("w:color", "333333")):
            bottom.set(qn(k), v)
        border.append(bottom)
        ppr.append(border)

    # ---------------------------------------------------------------- blocks

    @property
    def spacing(self) -> tuple[float, float, float]:
        """(before heading, after heading, between entries) in pt."""
        return (4.0, 2.0, 2.0) if self.layout.spacing == "min" else (8.0, 3.0, 4.0)

    def header(self) -> None:
        body = self.layout.body_pt
        self.text(self.paragraph(), self.cv.name, size=self.layout.name_pt, bold=True)
        if self.cv.headline:
            self.text(self.paragraph(after=1), self.cv.headline, size=max(10.0, min(11.0, body)), grey=True)
        if self.cv.contact_line:
            contact = CONTACT_SEP.join(clean_text(c) for c in self.cv.contact_line if clean_text(c))
            self.text(self.paragraph(), contact, size=max(9.0, body - 1), grey=True)

    def heading(self, key: str) -> None:
        before, after, _ = self.spacing
        label = HEADINGS[self.cv.language][key]
        p = self.paragraph(before=before, after=after)
        self.bottom_border(p)
        self.text(
            p, label.upper() if self.cv.language == "en" else label, size=self.layout.body_pt + 0.5, bold=True
        )

    def bullet(self, text: str) -> None:
        p = self.paragraph()
        ppr = p._p.get_or_add_pPr()
        ind = OxmlElement("w:ind")
        twips = str(int(Mm(BULLET_INDENT_MM).twips))
        ind.set(qn("w:start"), twips)
        ind.set(qn("w:hanging"), twips)
        ppr.append(ind)
        self.text(p, f"{BULLET}\t{text}", size=self.layout.body_pt)

    def entry_line(self, bold: str, regular: str, dates: str) -> None:
        _, _, between = self.spacing
        p = self.paragraph(before=between)
        self.end_tab(p)
        self.text(p, bold, size=self.layout.body_pt, bold=True)
        if regular:
            self.text(p, f" — {regular}", size=self.layout.body_pt)
        if dates:
            self.text(p, f"\t{dates}", size=self.layout.body_pt)

    def section(self, key: str) -> None:  # noqa: PLR0912 - one branch per section type
        cv = self.cv
        body = self.layout.body_pt
        if key == "summary" and cv.summary:
            self.heading(key)
            self.text(self.paragraph(), cv.summary, size=body)
        elif key == "skills" and cv.skills:
            self.heading(key)
            for group in cv.skills:
                p = self.paragraph()
                self.text(p, f"{group.label}: ", size=body, bold=True)
                self.text(p, ", ".join(group.skills), size=body)
        elif key == "experience" and cv.experience:
            self.heading(key)
            for exp in cv.experience:
                self.entry_line(
                    exp.title, ", ".join(filter(None, [exp.employer, exp.location])), exp.date_range
                )
                for b in exp.bullets:
                    self.bullet(b.text)
        elif key == "projects" and cv.projects:
            self.heading(key)
            for proj in cv.projects:
                self.entry_line(proj.name, "", "")
                if proj.description:
                    self.text(self.paragraph(), proj.description, size=body)
                for b in proj.bullets:
                    self.bullet(b.text)
        elif key == "education" and cv.education:
            self.heading(key)
            for edu in cv.education:
                self.entry_line(edu.degree, edu.institution, edu.date_range)
                if edu.details:
                    self.text(self.paragraph(), edu.details, size=body)
        elif key == "certifications" and cv.certifications:
            self.heading(key)
            self.text(self.paragraph(), CONTACT_SEP.join(cv.certifications), size=body)
        elif key == "languages" and cv.languages:
            self.heading(key)
            self.text(self.paragraph(), CONTACT_SEP.join(cv.languages), size=body)

    def build(self) -> bytes:
        self.setup()
        self.header()
        for key in GRADUATE_ORDER if not self.cv.experience else DEFAULT_ORDER:
            self.section(key)
        buf = io.BytesIO()
        self.doc.save(buf)
        return _strip_app_metadata(buf.getvalue())


def _strip_app_metadata(docx: bytes) -> bytes:
    """Remove template/company leftovers from docProps/app.xml (design spec: no company metadata)."""
    import zipfile  # noqa: PLC0415 - only needed here

    src = zipfile.ZipFile(io.BytesIO(docx))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for item in src.infolist():
            data = src.read(item.filename)
            if item.filename == "docProps/app.xml":
                text = data.decode("utf-8")
                for tag in ("Company", "Manager", "Template", "HyperlinkBase"):
                    text = re.sub(rf"<{tag}>.*?</{tag}>|<{tag}/>", "", text, flags=re.DOTALL)
                data = text.encode("utf-8")
            dst.writestr(item, data)
    return out.getvalue()


def build_docx(cv: OptimizedCV, layout: Layout, fonts: Fonts | None = None) -> bytes:
    return _Writer(cv, layout, fonts or Fonts()).build()
