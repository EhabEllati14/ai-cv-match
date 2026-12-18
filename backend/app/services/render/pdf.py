"""DOCX → PDF with headless LibreOffice (REN-09, REN-12).

* Every conversion gets its own temporary directory and LibreOffice profile, so parallel renders
  never share state (REN-12).
* `soffice` is a launcher that starts child processes; on timeout the whole process tree is
  killed (POSIX process group / Windows `taskkill /T`), so a hung renderer never lingers (REN-09).
* stderr goes to a file, not a pipe: a leftover child holding a pipe could otherwise block us.
"""

import asyncio
import contextlib
import os
import signal
import subprocess  # fixed argument lists, never a shell  # nosec B404
import sys
import tempfile
from pathlib import Path

from app.core.errors import RenderFailed
from app.core.logging import get_logger

log = get_logger(__name__)
_POSIX = os.name != "nt"


def _kill_tree(proc: subprocess.Popen[bytes]) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
        if sys.platform != "win32":
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            subprocess.run(  # noqa: S603 - fixed arguments, pid is ours  # nosec B603 B607
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],  # noqa: S607 - Windows system tool
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
    with contextlib.suppress(ProcessLookupError, OSError):
        proc.kill()


def _convert(docx: bytes, soffice: str, timeout_s: float) -> bytes:
    with tempfile.TemporaryDirectory(prefix="cvrender-") as tmp:
        work = Path(tmp)
        source = work / "cv.docx"
        source.write_bytes(docx)
        cmd = [
            soffice,
            "--headless",
            "--norestore",
            "--nologo",
            "--nolockcheck",
            f"-env:UserInstallation={(work / 'profile').as_uri()}",
            "--convert-to",
            "pdf:writer_pdf_Export",
            "--outdir",
            str(work),
            str(source),
        ]
        errors = work / "stderr.log"
        with errors.open("wb") as err:
            try:
                proc = subprocess.Popen(  # noqa: S603 - argument list, no shell  # nosec B603
                    cmd, stdout=subprocess.DEVNULL, stderr=err, start_new_session=_POSIX
                )
            except (FileNotFoundError, PermissionError, OSError) as exc:
                log.warning("render_failed", reason="soffice_missing")
                raise RenderFailed from exc
            try:
                code = proc.wait(timeout=timeout_s)
            except subprocess.TimeoutExpired:
                _kill_tree(proc)
                proc.wait()
                log.warning("render_failed", reason="timeout", timeout_s=timeout_s)
                raise RenderFailed from None
        pdf = work / "cv.pdf"
        if code != 0 or not pdf.exists():
            tail = errors.read_bytes()[-300:].decode(errors="replace")
            log.warning("render_failed", reason="soffice_error", code=code, stderr=tail)
            raise RenderFailed
        return pdf.read_bytes()


async def docx_to_pdf(docx: bytes, *, soffice: str, timeout_s: float) -> bytes:
    return await asyncio.to_thread(_convert, docx, soffice, timeout_s)
