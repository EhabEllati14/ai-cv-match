"""Run the real backend on this PC for manual testing: real API, Postgres, Gemini, DOCX and ATS.

PDF step: LibreOffice when it is installed (as in production); otherwise Microsoft Word converts the
DOCX to PDF (Windows only, local testing only, never used in production). The app code is unchanged:
this launcher only picks the PDF converter and fills in the tested Gemini model names when `.env`
has none.

Run from `backend/`:  PYTHONPATH=. uv run python scripts/run_local.py   (http://127.0.0.1:8000)
"""

import asyncio
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import uvicorn
from alembic import command

from app.core.config import Settings
from app.core.container import build_container
from app.graph.checkpoint import open_checkpoints
from app.graph.runtime import build_runtime
from app.main import create_app
from app.services.ats.evaluator import RuleBasedAts
from app.services.render.renderer import LibreOfficeRenderer
from tests.conftest import alembic_config

PORT = int(os.environ.get("PORT", "8000"))
# Tested on 2026-12-17 (golden evaluation, T23); used only when .env leaves them empty.
DEFAULT_MODELS = {  # ordered fallback chains: the next model is used when one is at its limit
    "GEMINI_MODEL_FAST": "gemini-3.5-flash-lite,gemini-3.1-flash-lite,gemini-4-hydrogen",
    "GEMINI_MODEL_QUALITY": (
        "gemini-4-hydrogen,gemini-3.8-flash,gemini-3.5-flash,gemini-3.5-flash-lite,gemini-3.1-flash-lite"
    ),
    "GEMINI_EMBED_MODEL": "gemini-embedding-2,gemini-embedding-001",
}
WORD_TO_PDF = r"""
param([string]$src, [string]$dst)
$ErrorActionPreference = 'Stop'
$word = New-Object -ComObject Word.Application
$word.Visible = $false
$word.DisplayAlerts = 0
try {
    $doc = $word.Documents.Open($src, $false, $true)
    $doc.ExportAsFixedFormat($dst, 17)  # 17 = wdExportFormatPDF (fonts embedded)
    $doc.Close(0)
} finally {
    $word.Quit()
    [void][Runtime.InteropServices.Marshal]::ReleaseComObject($word)
}
"""


class WordPdfRenderer(LibreOfficeRenderer):
    """Same DOCX, page count and round-trip checks as production; only DOCX -> PDF uses Word."""

    _lock = threading.Lock()  # one Word instance at a time

    def _convert(self, docx: bytes) -> bytes:
        with self._lock, tempfile.TemporaryDirectory(prefix="cvmatch-word-") as tmp:
            src, dst, script = Path(tmp, "cv.docx"), Path(tmp, "cv.pdf"), Path(tmp, "convert.ps1")
            src.write_bytes(docx)
            script.write_text(WORD_TO_PDF, encoding="utf-8")
            args = ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), str(src), str(dst)]
            subprocess.run(  # noqa: S603 - fixed program and arguments, paths we created
                ["powershell", *args],  # noqa: S607
                check=True,
                capture_output=True,
                timeout=self.timeout_s * 2,
            )
            return dst.read_bytes()

    async def to_pdf(self, docx: bytes) -> bytes:
        return await asyncio.to_thread(self._convert, docx)


def _word_available() -> bool:
    return sys.platform == "win32" and any(
        Path(p, "Microsoft Office", "root", "Office16", "WINWORD.EXE").exists()
        for p in (os.environ.get("PROGRAMFILES", ""), os.environ.get("PROGRAMFILES(X86)", ""))
    )


async def main() -> None:
    for name, value in DEFAULT_MODELS.items():
        if not os.environ.get(name) and not getattr(Settings(), name.lower()):
            os.environ[name] = value
            print(f"{name} not set in .env: using {value}")
    settings = Settings()
    command.upgrade(alembic_config(settings.database_url), "head")  # database schema up to date

    if shutil.which(settings.libreoffice_path):
        renderer: LibreOfficeRenderer = LibreOfficeRenderer(settings)
        print("PDF: LibreOffice (as in production)")
    elif _word_available():
        renderer = WordPdfRenderer(settings)
        print("PDF: Microsoft Word (local testing only; production uses LibreOffice)")
    else:
        raise SystemExit("No PDF converter: install LibreOffice or Microsoft Word.")

    container = build_container(settings)
    if container.llm is None:
        raise SystemExit("LLM client missing")
    checkpoints = await open_checkpoints(settings.database_url)
    runtime = build_runtime(
        db=container.db,
        store=container.store,
        llm=container.llm,
        settings=settings,
        checkpointer=checkpoints.saver,
        renderer=renderer,
        ats=RuleBasedAts(settings.cv_font_ltr, (settings.cv_font_ar, settings.cv_font_he)),
    )
    container.queue = runtime.runner
    container.delete_threads = checkpoints.delete_threads
    await runtime.resume_pending()
    app = create_app(settings, container)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="info", loop="none"))
    print(f"Backend ready on http://127.0.0.1:{PORT}  (Ctrl+C to stop)")
    try:
        await server.serve()
    finally:
        await runtime.runner.aclose()
        await checkpoints.aclose()
        await container.aclose()


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())  # type: ignore[attr-defined]
    asyncio.run(main())
