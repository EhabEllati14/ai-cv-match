"""Builds every test document in code (synthetic people only; nothing binary is committed)."""

import io
import zipfile
from functools import lru_cache
from pathlib import Path

import arabic_reshaper  # type: ignore[import-untyped]
from bidi import get_display
from docx import Document
from PIL import Image, ImageDraw
from pypdf import PdfReader, PdfWriter
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

EN_CV = [
    "ALEX MORGAN",
    "AI Software Engineer",
    "alex.morgan@example.com · +1 555 0100 · Berlin, Germany · github.com/alexmorgan-demo",
    "PROFESSIONAL SUMMARY",
    "Software engineer with 4 years of experience building Python services and LLM applications.",
    "EXPERIENCE",
    "AI Software Engineer — Nimbus Analytics (Jan 2022 – Present)",
    "• Built REST APIs with FastAPI and PostgreSQL serving 1,200 daily users.",
    "• Designed retrieval-augmented generation pipelines with embeddings and pgvector.",
    "• Deployed services on Amazon EKS with Docker and GitHub Actions.",
    "Backend Developer — Orbit Labs (Jun 2020 – Dec 2021)",
    "• Developed Django services and reduced API latency by 30%.",
    "• Wrote integration tests with pytest and maintained CI pipelines.",
    "PROJECTS",
    "CV Matcher — semantic job matching with sentence embeddings and FastAPI.",
    "EDUCATION",
    "B.Sc. Computer Science — Riverside University (2016 – 2020), Minor in Business Administration",
    "SKILLS",
    "Python, FastAPI, Django, PostgreSQL, Docker, AWS, LLMs, RAG, Git",
    "LANGUAGES",
    "English (fluent), German (intermediate)",
]

HE_CV = [
    "נועה כהן",
    "מהנדסת תוכנה",
    "noa.cohen@example.com · 050-0000000 · תל אביב",
    "ניסיון מקצועי",
    "מהנדסת תוכנה בחברת דאטה פלוס (2021 – היום)",
    "• פיתחה שירותי Python ו-FastAPI עבור מערכת הזמנות.",
    "• בנתה תהליכי CI עם GitHub Actions ו-Docker.",
    "השכלה",
    "תואר ראשון במדעי המחשב, אוניברסיטת חיפה (2017 – 2021)",
    "כישורים",
    "Python, FastAPI, PostgreSQL, Docker, React",
]

AR_CV = [
    "سارة أحمد",
    "مهندسة برمجيات",
    "sara.ahmad@example.com · +970 59 000 0000 · رام الله",
    "الخبرة المهنية",
    "مهندسة برمجيات في شركة تقنية المستقبل (2020 – حتى الآن)",
    "• طورت واجهات برمجية باستخدام Python و FastAPI وقواعد بيانات PostgreSQL.",
    "• بنت خطوط معالجة بيانات وأتمتة الاختبارات باستخدام pytest.",
    "التعليم",
    "بكالوريوس علم الحاسوب، جامعة بيرزيت (2016 – 2020)",
    "المهارات",
    "Python, FastAPI, Docker, PostgreSQL, Git",
]

RECIPE = [
    "Grandma's Lemon Cake",
    "Ingredients: 200 g flour, 150 g sugar, 3 eggs, 1 lemon, 100 g butter.",
    "Preheat the oven to 180 degrees. Mix the butter and sugar until creamy.",
    "Add the eggs one at a time, then fold in the flour and lemon zest.",
    "Bake for 35 minutes. Let it cool before serving with tea.",
]

_FONT_CANDIDATES = [
    "C:/Windows/Fonts/arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
]
# One font must cover Latin as well as Hebrew/Arabic: a CV line mixes them ("Python", e-mail, digits).
# Noto Sans Hebrew/Arabic have no Latin glyphs, so on Linux DejaVu Sans is used.
_DEJAVU = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
_RTL_FONT_CANDIDATES = {
    "he": ["C:/Windows/Fonts/arial.ttf", _DEJAVU],
    "ar": ["C:/Windows/Fonts/arial.ttf", _DEJAVU],
}
# Real CVs spell "الله" with letters; DejaVu has no glyph for the one-glyph ligature U+FDF2.
_RESHAPER = arabic_reshaper.ArabicReshaper(configuration={"ARABIC LIGATURE ALLAH": False})


@lru_cache
def _font(kind: str = "latin") -> str:
    candidates = _FONT_CANDIDATES if kind == "latin" else _RTL_FONT_CANDIDATES[kind]
    for path in candidates:
        if Path(path).exists():
            name = f"F_{kind}"
            pdfmetrics.registerFont(TTFont(name, path))
            return name
    return "Helvetica"


def pdf_from_lines(
    lines: list[str], *, rtl: str | None = None, pages: int = 1, white: list[str] | None = None
) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    width, height = A4
    font = _font(rtl) if rtl else _font()
    for _ in range(pages):
        y = height - 60
        for line in lines:
            c.setFont(font, 10)
            if rtl:
                shaped = _RESHAPER.reshape(line) if rtl == "ar" else line
                c.drawRightString(width - 50, y, get_display(shaped, base_dir="R"))
            else:
                c.drawString(50, y, line)
            y -= 16
        for hidden in white or []:
            c.setFillColorRGB(1, 1, 1)
            c.setFont(font, 2)
            c.drawString(50, 40, hidden)
            c.setFillColorRGB(0, 0, 0)
        c.showPage()
    c.save()
    return buf.getvalue()


def two_column_pdf() -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    width, height = A4
    c.setFont(_font(), 10)
    left = [f"Left column line {i} about Python experience" for i in range(1, 26)]
    right = [f"Right column item {i} skills Docker" for i in range(1, 26)]
    for i, (lt, rt) in enumerate(zip(left, right, strict=True)):
        y = height - 60 - i * 16
        c.drawString(40, y, lt)
        c.drawString(width / 2 + 30, y, rt)
    c.showPage()
    c.save()
    return buf.getvalue()


def scanned_pdf() -> bytes:
    img = Image.new("RGB", (1240, 1754), "white")
    draw = ImageDraw.Draw(img)
    for i, line in enumerate(EN_CV[:8]):
        draw.text((80, 80 + i * 40), line, fill="black")
    buf = io.BytesIO()
    img.save(buf, format="PDF", resolution=150)
    return buf.getvalue()


def encrypted_pdf() -> bytes:
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(pdf_from_lines(EN_CV))))
    writer.encrypt("secret-password")
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def docx_from_lines(lines: list[str], *, header: list[str] | None = None, table: bool = False) -> bytes:
    doc = Document()
    for h in header or []:
        doc.sections[0].header.add_paragraph(h)
    for line in lines:
        if line.startswith("• "):
            doc.add_paragraph(line[2:], style="List Bullet")
        else:
            doc.add_paragraph(line)
    if table:
        t = doc.add_table(rows=1, cols=2)
        t.cell(0, 0).text = "Table skill: Kubernetes"
        t.cell(0, 1).text = "Table skill: Terraform"
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def macro_docm() -> bytes:
    src = zipfile.ZipFile(io.BytesIO(docx_from_lines(EN_CV)))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for item in src.infolist():
            zf.writestr(item, src.read(item.filename))
        zf.writestr("word/vbaProject.bin", b"\x00" * 512)
    return out.getvalue()


def zip_bomb_docx() -> bytes:
    src = zipfile.ZipFile(io.BytesIO(docx_from_lines(EN_CV)))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for item in src.infolist():
            zf.writestr(item, src.read(item.filename))
        zf.writestr("word/media/bomb.bin", b"\x00" * (60 * 1024 * 1024))
    return out.getvalue()


def renamed_xlsx() -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("xl/workbook.xml", "<workbook/>")
    return out.getvalue()


FAKE_EXE = b"MZ\x90\x00\x03\x00\x00\x00" + b"\x00" * 2000
LEGACY_DOC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 2000
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 100
