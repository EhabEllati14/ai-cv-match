"""T06: upload validation and extraction (UPL-01…UPL-16)."""

import pytest

from app.core.errors import AppError
from app.services.ingest import MIN_CV_CHARS, extract_cv
from app.services.ingest.extract import clean_line, extract_docx, extract_pdf, numbered
from app.services.ingest.language import detect_language
from app.services.ingest.validate import ValidatedFile, sanitize_filename, validate_upload
from tests.fixtures import builders as b

MAX = 5 * 1024 * 1024


def _code(exc: pytest.ExceptionInfo[AppError]) -> tuple[int, str]:
    return exc.value.status, exc.value.code


def _validate(data: bytes) -> ValidatedFile:
    return validate_upload(data, max_bytes=MAX, max_pages=10)


async def test_upl_01_english_pdf() -> None:
    cv = await extract_cv(_validate(b.pdf_from_lines(b.EN_CV)))
    assert cv.language == "en"
    assert not cv.used_ocr
    assert cv.lines[0] == "ALEX MORGAN"
    assert "• Built REST APIs with FastAPI and PostgreSQL serving 1,200 daily users." in cv.lines
    assert cv.numbered_text.splitlines()[0] == "001| ALEX MORGAN"
    assert cv.lines.index("EXPERIENCE") < cv.lines.index("EDUCATION")  # reading order kept


async def test_upl_02_docx_with_header_lists_and_table() -> None:
    data = b.docx_from_lines(b.EN_CV[3:], header=b.EN_CV[:3], table=True)
    cv = await extract_cv(_validate(data))
    assert cv.lines[:3] == b.EN_CV[:3]  # header content first
    assert "• Built REST APIs with FastAPI and PostgreSQL serving 1,200 daily users." in cv.lines
    assert "Table skill: Kubernetes" in cv.lines and "Table skill: Terraform" in cv.lines


@pytest.mark.parametrize(("extra", "ok"), [(0, True), (1, False)])
def test_upl_03_size_boundary(extra: int, ok: bool) -> None:
    pdf = b.pdf_from_lines(b.EN_CV)
    data = pdf + b" " * (MAX - len(pdf) + extra)
    if ok:
        assert _validate(data).kind == "pdf"
    else:
        with pytest.raises(AppError) as exc:
            _validate(data)
        assert _code(exc) == (413, "FILE_TOO_LARGE")


@pytest.mark.parametrize(
    "data",
    [b.FAKE_EXE, b.LEGACY_DOC, b.PNG_BYTES, b"<html><script>x</script></html>", b"  %PDF-1.7 leading spaces"],
    ids=["upl_04_exe_renamed", "upl_05_legacy_doc", "png", "html", "pdf_not_at_start"],
)
def test_upl_04_05_unsupported_types(data: bytes) -> None:
    with pytest.raises(AppError) as exc:
        _validate(data)
    assert _code(exc) == (415, "UNSUPPORTED_FILE_TYPE")


def test_upl_06_macro_document_rejected() -> None:
    with pytest.raises(AppError) as exc:
        _validate(b.macro_docm())
    assert _code(exc) == (415, "UNSUPPORTED_FILE_TYPE")


def test_renamed_xlsx_rejected() -> None:
    with pytest.raises(AppError) as exc:
        _validate(b.renamed_xlsx())
    assert exc.value.code == "UNSUPPORTED_FILE_TYPE"


def test_upl_07_zip_bomb_rejected_without_inflating() -> None:
    import tracemalloc  # noqa: PLC0415

    data = b.zip_bomb_docx()
    assert len(data) < MAX
    tracemalloc.start()
    with pytest.raises(AppError) as exc:
        _validate(data)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert _code(exc) == (422, "FILE_CORRUPT")
    assert peak < 20 * 1024 * 1024  # never inflated the 60 MB entry


def test_upl_08_encrypted_pdf() -> None:
    with pytest.raises(AppError) as exc:
        _validate(b.encrypted_pdf())
    assert _code(exc) == (422, "FILE_ENCRYPTED")


@pytest.mark.parametrize(("pages", "ok"), [(10, True), (11, False)])
def test_upl_09_page_limit_boundary(pages: int, ok: bool) -> None:
    data = b.pdf_from_lines(b.EN_CV, pages=pages)
    if ok:
        assert _validate(data).page_count == 10
    else:
        with pytest.raises(AppError) as exc:
            _validate(data)
        assert _code(exc) == (422, "TOO_MANY_PAGES")


def test_upl_10_zero_byte_file() -> None:
    with pytest.raises(AppError) as exc:
        _validate(b"")
    assert exc.value.code == "CV_TEXT_EMPTY"


async def test_upl_10_pdf_without_text_and_no_ocr() -> None:
    with pytest.raises(AppError) as exc:
        await extract_cv(_validate(b.pdf_from_lines([])))
    assert _code(exc) == (422, "CV_TEXT_EMPTY")


async def test_upl_11_scanned_pdf_uses_ocr() -> None:
    calls: list[int] = []

    async def fake_ocr(data: bytes) -> str:
        calls.append(len(data))
        return "\n".join(b.EN_CV)

    cv = await extract_cv(_validate(b.scanned_pdf()), ocr=fake_ocr)
    assert cv.used_ocr and calls
    assert len("".join(cv.lines)) >= MIN_CV_CHARS


async def test_upl_11_ocr_returning_too_little_text() -> None:
    async def weak_ocr(_: bytes) -> str:
        return "blurry"

    with pytest.raises(AppError) as exc:
        await extract_cv(_validate(b.scanned_pdf()), ocr=weak_ocr)
    assert exc.value.code == "CV_TEXT_EMPTY"


async def test_ocr_not_used_for_text_pdfs() -> None:
    async def must_not_run(_: bytes) -> str:
        raise AssertionError

    cv = await extract_cv(_validate(b.pdf_from_lines(b.EN_CV)), ocr=must_not_run)
    assert not cv.used_ocr


def test_upl_12_two_column_reading_order() -> None:
    lines = extract_pdf(b.two_column_pdf())
    left = [i for i, line in enumerate(lines) if line.startswith("Left column")]
    right = [i for i, line in enumerate(lines) if line.startswith("Right column")]
    assert len(left) == len(right) == 25
    assert max(left) < min(right)  # whole left column first, never interleaved
    assert all("Right" not in line for line in lines if line.startswith("Left"))


def test_single_column_page_not_split() -> None:
    lines = extract_pdf(b.pdf_from_lines(b.EN_CV))
    assert lines[:2] == ["ALEX MORGAN", "AI Software Engineer"]


async def test_upl_13_arabic_docx() -> None:
    cv = await extract_cv(_validate(b.docx_from_lines(b.AR_CV + b.AR_CV)))
    assert cv.language == "ar"
    assert cv.lines[0] == "سارة أحمد"
    assert any("FastAPI" in line for line in cv.lines)


@pytest.mark.parametrize(("lang", "lines"), [("he", b.HE_CV), ("ar", b.AR_CV)])
async def test_upl_14_rtl_pdf_reads_in_logical_order(lang: str, lines: list[str]) -> None:
    # Drawn right to left like a real Word/LibreOffice PDF (Arabic shaped into presentation forms).
    cv = await extract_cv(_validate(b.pdf_from_lines(lines + lines, rtl=lang)))
    assert cv.language == lang
    assert cv.lines[: len(lines)] == [line.strip() for line in lines]  # every line exact, nothing reversed


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("../../etc/passwd<script>.pdf", "passwdscript.pdf"),
        ("C:\\Users\\x\\My CV.docx", "My CV.docx"),
        ("a\x00b\x07.pdf", "ab.pdf"),
        ("", None),
        (None, None),
        ("x" * 400 + ".pdf", "x" * 255),
    ],
)
def test_upl_16_filename_sanitised(name: str | None, expected: str | None) -> None:
    assert sanitize_filename(name) == expected


def test_clean_line_normalises_bullets_and_controls() -> None:
    assert clean_line("●  Built\u200b APIs\u00a0 fast") == "• Built APIs fast"
    assert clean_line("- Item") == "• Item"
    assert clean_line("-5% change") == "-5% change"
    assert clean_line("\u202eevil") == "evil"


def test_numbered_format_widths() -> None:
    assert numbered(["a", "b"]) == "001| a\n002| b"
    assert numbered(["x"] * 1200).splitlines()[-1] == "1200| x"


@pytest.mark.parametrize(
    ("text", "lang"),
    [
        ("\n".join(b.EN_CV), "en"),
        ("\n".join(b.AR_CV), "ar"),
        ("\n".join(b.HE_CV), "he"),
        (
            "Ingénieur logiciel avec cinq ans d'expérience en développement de services web et données.",
            "other",
        ),
        ("12345 67890", "other"),
        ("Инженер-программист с опытом разработки", "other"),
    ],
)
def test_language_detection(text: str, lang: str) -> None:
    assert detect_language(text) == lang


def test_corrupt_docx_and_pdf() -> None:
    with pytest.raises(AppError) as exc:
        extract_docx(b"PK\x03\x04garbage")
    assert exc.value.code == "FILE_CORRUPT"
    with pytest.raises(AppError) as exc2:
        _validate(b"%PDF-1.7\nthis is not really a pdf")
    assert exc2.value.code in ("FILE_CORRUPT", "CV_TEXT_EMPTY")


def test_title_and_dates_layout_is_not_split_into_columns() -> None:
    import io  # noqa: PLC0415

    from reportlab.lib.pagesizes import A4  # noqa: PLC0415
    from reportlab.pdfgen import canvas  # noqa: PLC0415

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    y = 780
    for i in range(30):
        c.drawString(50, y, f"Line {i} describing work done with Python services and APIs")
        if i % 6 == 0:
            c.drawRightString(545, y, "2020 - 2022")
        y -= 16
    c.save()
    lines = extract_pdf(buf.getvalue())
    assert lines[0].startswith("Line 0") and lines[0].endswith("2020 - 2022")
