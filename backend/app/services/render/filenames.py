"""Download file names (spec 05 §2, ats_validation.md rule 8): `<Name>_CV_<JobTitle>.<ext>`.

`ascii_name` goes into `filename=` (transliterated, safe everywhere); `utf8_name` into the
RFC 5987 `filename*=UTF-8''…` so Arabic and Hebrew names survive (REN-10).
"""

import re
import unicodedata
from urllib.parse import quote

_NOT_WORD = re.compile(r"[^\w]+", re.UNICODE)
_NOT_ASCII_WORD = re.compile(r"[^A-Za-z0-9]+")
MAX_PART = 40


def _ascii(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return _NOT_ASCII_WORD.sub("_", plain).strip("_")[:MAX_PART].strip("_")


def _unicode(text: str) -> str:
    return _NOT_WORD.sub("_", text).strip("_")[:MAX_PART].strip("_")


def download_names(name: str, job_title: str | None, ext: str) -> tuple[str, str]:
    def build(part: str, job: str) -> str:
        return "_".join(p for p in (part or "", "CV", job or "") if p) + f".{ext}"

    return build(_ascii(name), _ascii(job_title or "")), build(_unicode(name), _unicode(job_title or ""))


def content_disposition(name: str, job_title: str | None, ext: str) -> str:
    ascii_name, utf8_name = download_names(name, job_title, ext)
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(utf8_name)}"
