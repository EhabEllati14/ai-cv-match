"""The production Renderer (ports.Renderer): python-docx + headless LibreOffice."""

import asyncio

from app.core.config import Settings
from app.schemas.ai import OptimizedCV
from app.services.generation.fit import Layout
from app.services.render.docx_builder import Fonts, build_docx
from app.services.render.pdf import docx_to_pdf
from app.services.render.text import intended_text, page_count, pdf_text, recall


class LibreOfficeRenderer:
    def __init__(self, settings: Settings) -> None:
        self.soffice = settings.libreoffice_path
        self.timeout_s = settings.render_timeout_s
        self.fonts = Fonts(ltr=settings.cv_font_ltr, ar=settings.cv_font_ar, he=settings.cv_font_he)

    async def render_docx(self, cv: OptimizedCV, layout: Layout) -> bytes:
        return await asyncio.to_thread(build_docx, cv, layout, self.fonts)

    async def to_pdf(self, docx: bytes) -> bytes:
        return await docx_to_pdf(docx, soffice=self.soffice, timeout_s=self.timeout_s)

    def page_count(self, pdf: bytes) -> int:
        return page_count(pdf)

    def roundtrip_recall(self, pdf: bytes, cv: OptimizedCV) -> float:
        return recall(intended_text(cv), pdf_text(pdf))
