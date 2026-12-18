"""Document language detection for en / ar / he / other (FR-1.5).

Script counting decides Arabic vs Hebrew vs Latin reliably even for short texts; lingua then
separates English from other Latin-script languages.
"""

import re
from functools import lru_cache
from typing import Literal

from lingua import Language, LanguageDetector, LanguageDetectorBuilder

DocLanguage = Literal["en", "ar", "he", "other"]

_ARABIC = re.compile(r"[\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF]")
_HEBREW = re.compile(r"[\u0590-\u05FF\uFB1D-\uFB4F]")
_LATIN = re.compile(r"[A-Za-z\u00C0-\u024F]")
_RTL_SHARE = 0.25


@lru_cache(maxsize=1)
def _detector() -> LanguageDetector:
    return (
        LanguageDetectorBuilder.from_languages(
            Language.ENGLISH,
            Language.FRENCH,
            Language.GERMAN,
            Language.SPANISH,
            Language.ITALIAN,
            Language.PORTUGUESE,
            Language.DUTCH,
            Language.TURKISH,
            Language.POLISH,
            Language.RUSSIAN,
        )
        .with_preloaded_language_models()
        .build()
    )


def detect_language(text: str) -> DocLanguage:
    sample = text[:5000]
    arabic, hebrew, latin = (len(r.findall(sample)) for r in (_ARABIC, _HEBREW, _LATIN))
    letters = arabic + hebrew + latin
    if letters == 0:
        return "other"
    # CVs in Arabic/Hebrew contain many Latin tech terms, so RTL wins at a lower share.
    if (arabic + hebrew) / letters >= _RTL_SHARE:
        return "ar" if arabic >= hebrew else "he"
    if latin / letters < 0.5:  # noqa: PLR2004 - e.g. Cyrillic or CJK dominated
        return "other"
    lang = _detector().detect_language_of(sample)
    return "en" if lang in (Language.ENGLISH, None) else "other"
