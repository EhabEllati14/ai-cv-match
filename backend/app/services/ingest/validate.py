"""Upload validation by content, not by name (spec FR-1, 07 §2).

Every check here runs before any parser sees the bytes, so a malicious file is rejected while
it is still just bytes in memory.
"""

import io
import zipfile
from dataclasses import dataclass
from typing import Literal

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from app.core.errors import (
    CvTextEmpty,
    FileCorrupt,
    FileEncrypted,
    FileTooLarge,
    TooManyPages,
    UnsupportedFileType,
)

FileKind = Literal["pdf", "docx"]

PDF_MAGIC = b"%PDF-"
ZIP_MAGIC = b"PK\x03\x04"
MAX_ZIP_ENTRIES = 2000
MAX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024
MAX_COMPRESSION_RATIO = 100
MACRO_MARKERS = ("vbaProject.bin", "vbaData.xml")
DOCX_MAIN_TYPE = b"application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"


@dataclass(frozen=True)
class ValidatedFile:
    kind: FileKind
    data: bytes
    page_count: int | None  # PDFs only; DOCX page count is not reliable before rendering


def sniff_kind(data: bytes) -> FileKind:
    # A PDF may have a few bytes of junk before the header (spec allows 1024); we accept the
    # header only at the very start to keep parsing strict.
    if data.startswith(PDF_MAGIC):
        return "pdf"
    if data.startswith(ZIP_MAGIC):
        return "docx"
    raise UnsupportedFileType


def _check_docx(data: bytes) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            infos = zf.infolist()
            if len(infos) > MAX_ZIP_ENTRIES:
                raise FileCorrupt
            total = 0
            names = set()
            for info in infos:
                names.add(info.filename)
                total += info.file_size
                if total > MAX_UNCOMPRESSED_BYTES:
                    raise FileCorrupt
                if info.compress_size and info.file_size / info.compress_size > MAX_COMPRESSION_RATIO:
                    raise FileCorrupt
                if info.flag_bits & 0x1:  # encrypted ZIP entry
                    raise FileEncrypted
            if any(n.endswith(MACRO_MARKERS) for n in names):
                raise UnsupportedFileType
            if "[Content_Types].xml" not in names or "word/document.xml" not in names:
                raise UnsupportedFileType  # an .xlsx/.pptx/.zip renamed to .docx
            content_types = zf.read("[Content_Types].xml")
            if b"macroEnabled" in content_types or DOCX_MAIN_TYPE not in content_types:
                raise UnsupportedFileType
    except zipfile.BadZipFile as exc:
        raise FileCorrupt from exc


def _check_pdf(data: bytes, max_pages: int) -> int:
    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted:
            raise FileEncrypted
        pages = len(reader.pages)
    except (PdfReadError, ValueError, KeyError, TypeError) as exc:
        raise FileCorrupt from exc
    if pages == 0:
        raise CvTextEmpty
    if pages > max_pages:
        raise TooManyPages
    return pages


def validate_upload(data: bytes, *, max_bytes: int, max_pages: int) -> ValidatedFile:
    if len(data) == 0:
        raise CvTextEmpty("The file is empty.")
    if len(data) > max_bytes:
        raise FileTooLarge
    kind = sniff_kind(data)
    if kind == "pdf":
        return ValidatedFile("pdf", data, _check_pdf(data, max_pages))
    _check_docx(data)
    return ValidatedFile("docx", data, None)


def sanitize_filename(name: str | None) -> str | None:
    """Display-only name: strip any path, control characters and markup characters."""
    if not name:
        return None
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    cleaned = "".join(ch for ch in base if ch.isprintable() and ch not in '<>:"|?*')
    return cleaned.strip()[:255] or None
