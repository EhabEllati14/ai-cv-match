"""CV ingestion: validate → extract → (OCR fallback) → detect language."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from app.core.errors import CvTextEmpty
from app.services.ingest.extract import extract_docx, extract_pdf, finalize_lines, numbered, text_length
from app.services.ingest.language import DocLanguage, detect_language
from app.services.ingest.validate import ValidatedFile

MIN_CV_CHARS = 200

OcrFn = Callable[[bytes], Awaitable[str]]


@dataclass(frozen=True)
class ExtractedCv:
    lines: list[str]
    numbered_text: str
    language: DocLanguage
    used_ocr: bool


async def extract_cv(file: ValidatedFile, ocr: OcrFn | None = None) -> ExtractedCv:
    """Extract text; scanned PDFs (no text layer) go through `ocr` (UPL-11)."""
    lines = await asyncio.to_thread(extract_pdf if file.kind == "pdf" else extract_docx, file.data)
    used_ocr = False
    if text_length(lines) < MIN_CV_CHARS and file.kind == "pdf" and ocr is not None:
        lines = finalize_lines((await ocr(file.data)).splitlines())
        used_ocr = True
    if text_length(lines) < MIN_CV_CHARS:
        raise CvTextEmpty
    return ExtractedCv(lines, numbered(lines), detect_language("\n".join(lines)), used_ocr)
