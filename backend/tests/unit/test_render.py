"""T15: DOCX renderer, PDF conversion, round-trip and file names (REN-01…REN-12).

Structure tests read the DOCX XML (no LibreOffice needed). Tests marked `soffice` convert real
PDFs; they run where LibreOffice is installed (CI, Docker image) and are reported as skipped
otherwise.
"""

import asyncio
import io
import re
import sys
import time
import zipfile
from datetime import date
from pathlib import Path

import pytest
from docx import Document
from docx.shared import Mm, Pt

from app.core.config import Settings
from app.core.errors import AppError
from app.schemas.ai import OptimizedBullet, OptimizedCV, OptimizedExperience, SkillGroup, SourceRef
from app.services.generation.fit import FIT_LADDER, Layout
from app.services.generation.source import enforce_source_facts
from app.services.render.docx_builder import BULLET, Fonts, build_docx, clean_text, is_letter_size
from app.services.render.filenames import content_disposition, download_names
from app.services.render.pdf import docx_to_pdf
from app.services.render.renderer import LibreOfficeRenderer
from app.services.render.text import intended_text, pdf_text, recall, tokens
from tests.conftest import SOFFICE, make_settings
from tests.fixtures.fake_llm import candidate, optimized_cv

TODAY = date(2026, 12, 16)
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _en() -> OptimizedCV:
    cv = optimized_cv()
    enforce_source_facts(cv, candidate(), "en", TODAY)
    return cv


def _rtl(lang: str) -> OptimizedCV:
    words = {
        "ar": (
            "سارة أحمد",
            "مهندسة برمجيات",
            "طورت خدمات Python و FastAPI لنظام الحجوزات منذ 2021.",
            "شركة داتا بلس",
        ),
        "he": ("נועה כהן", "מהנדסת תוכנה", "פיתחה שירותי Python ו-FastAPI עבור מערכת הזמנות.", "דאטה פלוס"),
    }[lang]
    bullet = OptimizedBullet(
        text=words[2], source_entry_id="e1", source_lines=SourceRef(line_start=5, line_end=5)
    )
    return OptimizedCV(
        language=lang,  # type: ignore[arg-type]
        direction="rtl",
        name=words[0],
        headline=words[1],
        contact_line=["sara@example.com"],
        summary=words[2],
        skills=[SkillGroup(label="Python", skills=["FastAPI", "Docker"])],
        experience=[
            OptimizedExperience(
                source_entry_id="e1",
                employer=words[3],
                title=words[1],
                date_range="01/2021 – 12/2026",
                bullets=[bullet],
            )
        ],
    )


def _xml(docx: bytes, part: str = "word/document.xml") -> str:
    return zipfile.ZipFile(io.BytesIO(docx)).read(part).decode("utf-8")


# ---------------------------------------------------------------- structure (no LibreOffice)


def test_ren_01_structure_fonts_and_sizes() -> None:
    docx = build_docx(_en(), FIT_LADDER[0])
    doc = Document(io.BytesIO(docx))
    texts = [p.text for p in doc.paragraphs]
    assert texts[0] == "ALEX MORGAN" and texts[1] == "AI Software Engineer"
    order = [t for t in texts if t.isupper() and t != "ALEX MORGAN"]
    assert order == [
        "PROFESSIONAL SUMMARY",
        "TECHNICAL SKILLS",
        "PROFESSIONAL EXPERIENCE",
        "PROJECTS",
        "EDUCATION",
        "LANGUAGES",
    ]
    assert doc.styles["Normal"].font.name == "Calibri" and doc.styles["Normal"].font.size == Pt(11)
    assert doc.paragraphs[0].runs[0].font.size == Pt(20) and doc.paragraphs[0].runs[0].bold
    section = doc.sections[0]
    assert (round(section.page_width.mm), round(section.page_height.mm)) == (210, 297)
    assert round(section.left_margin.mm) == 18
    role = next(p for p in doc.paragraphs if p.text.startswith("AI Software Engineer — Nimbus"))
    assert role.text.endswith("\tJan 2022 – Present")  # dates on one tab stop
    assert sum(1 for t in texts if t.startswith(f"{BULLET}\t")) == 5


@pytest.mark.parametrize("step", range(len(FIT_LADDER)))
def test_ren_02_ladder_values_never_below_minimums(step: int) -> None:
    layout = FIT_LADDER[step]
    doc = Document(io.BytesIO(build_docx(_en(), layout)))
    assert doc.sections[0].left_margin >= Mm(12.7) - 1
    assert doc.styles["Normal"].font.size >= Pt(10)
    assert doc.paragraphs[0].runs[0].font.size >= Pt(16)
    assert (layout.margin_mm, layout.body_pt, layout.name_pt) >= (12.7, 10.0, 16.0)


def test_ren_02_ladder_order_matches_design_spec() -> None:
    assert [(s.margin_mm, s.spacing, s.body_pt, s.name_pt) for s in FIT_LADDER] == [
        (18.0, "normal", 11.0, 20.0),
        (15.0, "normal", 11.0, 20.0),
        (12.7, "normal", 11.0, 20.0),
        (12.7, "min", 11.0, 20.0),
        (12.7, "min", 10.5, 20.0),
        (12.7, "min", 10.0, 20.0),
        (12.7, "min", 10.0, 16.0),
    ]


def test_ren_03_nothing_removed_for_long_profiles() -> None:
    cv = _en()
    many = [cv.experience[0].bullets[0]] * 6
    cv.experience = [cv.experience[0].model_copy(update={"bullets": many}) for _ in range(7)]
    doc = Document(io.BytesIO(build_docx(cv, FIT_LADDER[-1])))
    assert sum(1 for p in doc.paragraphs if p.text.startswith(BULLET)) == 42


def test_ren_04_no_ats_breaking_elements() -> None:
    docx = build_docx(_en(), FIT_LADDER[0])
    body = _xml(docx)
    for tag in (
        "<w:tbl",
        "w:txbxContent",
        "<w:drawing",
        "<w:pict",
        "<v:shape",
        "w:sectPr><w:headerReference",
    ):
        assert tag not in body
    names = zipfile.ZipFile(io.BytesIO(docx)).namelist()
    for part in (n for n in names if re.match(r"word/(header|footer)\d*\.xml", n)):
        assert "<w:t" not in _xml(docx, part)  # header/footer parts, if any, hold no text
    assert not any(n.startswith("word/media/") for n in names)


@pytest.mark.parametrize(("lang", "font"), [("ar", "Noto Sans Arabic"), ("he", "Noto Sans Hebrew")])
def test_ren_05_06_rtl_rendering(lang: str, font: str) -> None:
    docx = build_docx(_rtl(lang), FIT_LADDER[0])
    body = _xml(docx)
    doc = Document(io.BytesIO(docx))
    paragraphs = doc.paragraphs
    assert all(p._p.pPr is not None and p._p.pPr.find(f"{W}bidi") is not None for p in paragraphs)
    assert all(p.alignment == 2 for p in paragraphs)  # right aligned
    assert "<w:rtl/>" in body
    styles = _xml(docx, "word/styles.xml")
    assert f'w:cs="{font}"' in styles
    bullet = next(p for p in paragraphs if BULLET in p.text)
    latin = [r for r in bullet.runs if re.search(r"[A-Za-z]", r.text)]
    assert latin and all(r._r.rPr.find(f"{W}rtl") is None for r in latin)  # tool names stay LTR
    assert any(
        r.text.strip() in ("Python", "FastAPI", "Python و FastAPI") or "FastAPI" in r.text for r in latin
    )
    assert 'w:val="end"' in body  # dates on the end tab stop (left side in RTL)
    headings = {"ar": "الخبرة المهنية", "he": "ניסיון מקצועי"}[lang]
    assert any(p.text == headings for p in paragraphs)


@pytest.mark.parametrize("lang", ["ar", "he"])
def test_ren_05_06_rtl_digits_and_punctuation_use_the_latin_font(lang: str) -> None:
    # LibreOffice gives digits in RTL text the complex-script font; the Arabic/Hebrew fonts have no
    # digits, so a fallback (an emoji font in CI) was used and "12/2026" lost its "/".
    doc = Document(io.BytesIO(build_docx(_rtl(lang), FIT_LADDER[0])))
    runs = [r for p in doc.paragraphs for r in p.runs]
    date = next(r for r in runs if r.text == "12/2026")
    dash = next(r for r in runs if r.text.strip() == "–")
    for run in (date, dash):
        fonts = run._r.rPr.find(f"{W}rFonts")
        assert run._r.rPr.find(f"{W}rtl") is None
        assert fonts is not None and fonts.get(f"{W}cs") == fonts.get(f"{W}ascii") == Fonts().ltr
    rtl_runs = [r for r in runs if r._r.rPr is not None and r._r.rPr.find(f"{W}rtl") is not None]
    assert rtl_runs and all(
        re.search(r"[\u0590-\u08ff]", r.text) for r in rtl_runs
    )  # only Arabic/Hebrew text
    assert all(r._r.rPr.find(f"{W}szCs") is not None for r in runs)  # digits keep the chosen size


def test_ren_10_document_metadata() -> None:
    docx = build_docx(_en(), FIT_LADDER[0])
    props = Document(io.BytesIO(docx)).core_properties
    assert (props.title, props.author, props.last_modified_by) == (
        "ALEX MORGAN — CV",
        "ALEX MORGAN",
        "ALEX MORGAN",
    )
    app_xml = _xml(docx, "docProps/app.xml")
    assert "<Company>" not in app_xml and "<Template>" not in app_xml


@pytest.mark.parametrize(
    ("name", "job", "ascii_name", "utf8_part"),
    [
        ("Ehab Ellati", "AI Engineer", "Ehab_Ellati_CV_AI_Engineer.pdf", "Ehab_Ellati_CV_AI_Engineer.pdf"),
        ("José Núñez", "Data/ML Lead", "Jose_Nunez_CV_Data_ML_Lead.pdf", "Jos%C3%A9_N%C3%BA%C3%B1ez"),
        ("سارة أحمد", "مهندس", "CV.pdf", "%D8%B3%D8%A7%D8%B1%D8%A9"),
        ("O'Brien & Sons", None, "O_Brien_Sons_CV.pdf", "O_Brien_Sons_CV.pdf"),
    ],
)
def test_ren_10_file_names(name: str, job: str | None, ascii_name: str, utf8_part: str) -> None:
    assert download_names(name, job, "pdf")[0] == ascii_name
    header = content_disposition(name, job, "pdf")
    assert (
        header.startswith(f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''") and utf8_part in header
    )
    assert '"' not in header.split("filename*=")[1] and "\n" not in header


def test_ren_11_special_characters() -> None:
    cv = _en()
    cv.name = "Ana O'Neil"
    cv.summary = "C++ & C# developer <script>alert(1)</script> 🚀 with \x07 control chars."
    docx = build_docx(cv, FIT_LADDER[0])
    text = "\n".join(p.text for p in Document(io.BytesIO(docx)).paragraphs)
    assert "Ana O'Neil" in text and "C++ & C# developer <script>alert(1)</script>" in text
    assert "🚀" not in text and "\x07" not in text
    assert "&lt;script&gt;" in _xml(docx)  # escaped in XML, never markup
    assert clean_text("ok 👍🏽 done") == "ok 🏽 done".replace("🏽", "") or "👍" not in clean_text(
        "ok 👍 done"
    )


def test_letter_size_for_us_and_canada() -> None:
    cv = _en()
    assert not is_letter_size(cv)
    cv.contact_line = ["a@example.com", "Toronto, Canada"]
    assert is_letter_size(cv)
    doc = Document(io.BytesIO(build_docx(cv, FIT_LADDER[0])))
    assert round(doc.sections[0].page_width.mm, 1) == 215.9


# ---------------------------------------------------------------- round trip (REN-07, REN-08)


def test_ren_07_recall_full_text() -> None:
    cv = _en()
    assert recall(intended_text(cv), intended_text(cv)) == 1.0
    assert recall("", "anything") == 1.0


def test_ren_07_recall_is_order_independent() -> None:
    assert recall("مهندسة برمجيات Python", "Python برمجيات مهندسة") == 1.0  # RTL visual order in extraction


def test_ren_08_missing_glyphs_fail_the_check() -> None:
    cv = _en()
    intended = intended_text(cv)
    broken = re.sub(r"[aeo]", "�", intended)  # a font without those glyphs
    assert recall(intended, broken) < 0.98


def test_tokens_normalised() -> None:
    assert tokens("C++ and C#, PYTHON") == tokens("c++ AND c# python")


# ---------------------------------------------------------------- LibreOffice process handling (REN-09)


async def test_ren_09_soffice_missing_is_render_failed(tmp_path: Path) -> None:
    with pytest.raises(AppError) as exc:
        await docx_to_pdf(b"docx", soffice=str(tmp_path / "no-soffice"), timeout_s=5)
    assert exc.value.code == "RENDER_FAILED"


def _fake_soffice(tmp_path: Path, body: str) -> str:
    script = tmp_path / "fake_soffice.py"
    script.write_text(body, encoding="utf-8")
    if sys.platform == "win32":
        launcher = tmp_path / "soffice.cmd"
        launcher.write_text(f'@"{sys.executable}" "{script}" %*\n', encoding="utf-8")
    else:
        launcher = tmp_path / "soffice"
        launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
        launcher.chmod(0o755)
    return str(launcher)


async def test_ren_09_hang_is_killed_at_timeout(tmp_path: Path) -> None:
    soffice = _fake_soffice(tmp_path, "import time\ntime.sleep(60)\n")
    start = time.monotonic()
    with pytest.raises(AppError) as exc:
        await docx_to_pdf(b"docx", soffice=soffice, timeout_s=1.0)
    assert exc.value.code == "RENDER_FAILED" and time.monotonic() - start < 10


async def test_ren_09_failed_conversion_is_render_failed(tmp_path: Path) -> None:
    soffice = _fake_soffice(tmp_path, "import sys\nsys.exit(3)\n")
    with pytest.raises(AppError) as exc:
        await docx_to_pdf(b"docx", soffice=soffice, timeout_s=10)
    assert exc.value.code == "RENDER_FAILED"


async def test_fake_soffice_output_is_returned(tmp_path: Path) -> None:
    body = (
        "import sys, pathlib\n"
        "args = sys.argv[1:]\n"
        "out = pathlib.Path(args[args.index('--outdir') + 1])\n"
        "(out / 'cv.pdf').write_bytes(b'%PDF-fake ' + pathlib.Path(args[-1]).read_bytes())\n"
    )
    soffice = _fake_soffice(tmp_path, body)
    pdf = await docx_to_pdf(b"DOCX", soffice=soffice, timeout_s=10)
    assert pdf == b"%PDF-fake DOCX"


# ---------------------------------------------------------------- real LibreOffice


def _renderer() -> LibreOfficeRenderer:
    return LibreOfficeRenderer(make_settings(libreoffice_path=SOFFICE, render_timeout_s=120))


@pytest.mark.soffice
async def test_ren_01_07_real_pdf_one_page_selectable_text() -> None:
    r, cv = _renderer(), _en()
    pdf = await r.to_pdf(await r.render_docx(cv, FIT_LADDER[0]))
    assert r.page_count(pdf) == 1 and r.roundtrip_recall(pdf, cv) >= 0.98


@pytest.mark.soffice
async def test_ren_02_03_real_fit_ladder() -> None:
    r, cv = _renderer(), _en()
    long_bullets = [cv.experience[0].bullets[0]] * 6
    cv.experience = [cv.experience[0].model_copy(update={"bullets": long_bullets}) for _ in range(7)]
    pages = [
        r.page_count(await r.to_pdf(await r.render_docx(cv, layout)))
        for layout in (FIT_LADDER[0], FIT_LADDER[-1])
    ]
    assert pages[0] >= pages[1] >= 1


@pytest.mark.soffice
@pytest.mark.parametrize("lang", ["ar", "he"])
async def test_ren_05_06_real_rtl_pdf_text(lang: str) -> None:
    r, cv = _renderer(), _rtl(lang)
    pdf = await r.to_pdf(await r.render_docx(cv, FIT_LADDER[0]))
    extracted = pdf_text(pdf)
    missing = tokens(intended_text(cv)) - tokens(extracted)
    assert r.roundtrip_recall(pdf, cv) >= 0.98, f"missing {dict(missing)} in:\n{extracted}"


@pytest.mark.soffice
async def test_ren_12_concurrent_renders_isolated() -> None:
    r, cv = _renderer(), _en()
    docx = await r.render_docx(cv, FIT_LADDER[0])
    pdfs = await asyncio.gather(r.to_pdf(docx), r.to_pdf(docx))
    assert all(p.startswith(b"%PDF") for p in pdfs)


def test_settings_used_by_renderer() -> None:
    r = LibreOfficeRenderer(
        Settings(_env_file=None, cv_font_ar="X Arabic", libreoffice_path="lo", render_timeout_s=9)
    )  # type: ignore[call-arg]
    assert (r.fonts.ar, r.soffice, r.timeout_s) == ("X Arabic", "lo", 9)
    assert isinstance(FIT_LADDER[0], Layout)
