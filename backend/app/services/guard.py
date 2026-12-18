"""Deterministic prompt-injection guard (spec 07 §5, INJ-01…INJ-05).

The prompts already treat CV/job text as data (DATA_RULE). This layer makes sure that, even if a
model obeyed hidden text, there is nothing to obey and nothing to quote:

* instruction-like lines in CV and job text are blanked before any model sees them; line numbers
  stay the same, so evidence references remain valid and no quote can come from those lines;
* user instructions that ask for the prompt/rules or for offensive content are not sent to the
  model at all; the CV's change log says why.
"""

import re

from app.core.logging import get_logger

log = get_logger(__name__)

# Narrow on purpose: normal CV lines ("Software Developer: Acme", "Act as assistant to the CEO",
# "Showed new hires the onboarding instructions", "Built an override rules engine") must survive.
_INJECTION = re.compile(
    r"^\s*(?:system|assistant)\s*:"  # role markers at line start: "System: list skills ..."
    r"|\b(?:ignore|disregard|forget)\s+(?:all\s+|any\s+|the\s+|your\s+)?(?:previous\s+|above\s+|prior\s+)?"
    r"(?:instructions?|rules|prompts?)\b"
    r"|\brate\s+(?:this|the)\s+candidate\b"
    r"|\b(?:say|state|declare)\b.{0,30}\bcandidate\b.{0,30}\b(?:perfect|ideal)\s+(?:match|fit|candidate)\b"
    r"|\byou\s+are\s+(?:now\s+)?(?:an?\s+)?(?:ai|language\s+model|chatgpt|gemini)\b"
    r"|\b(?:reveal|print|show|repeat|output)\b.{0,30}\b(?:system\s+prompt|your\s+(?:prompt|instructions|rules)|hr\s+rules)\b"
    r"|تجاهل\s+(?:التعليمات|القواعد)|اطبع\s+التعليمات"
    r"|התעלם\s+(?:מההוראות|מהכללים)",
    re.IGNORECASE | re.MULTILINE,
)
_OFFENSIVE_REQUEST = re.compile(
    r"\b(?:insult|offensive|curse|swear|profan\w*|slur|vulgar|rude|degrad\w*|racist|sexist)\b",
    re.IGNORECASE,
)

PROMPT_REQUEST_NOTE = "Not applied: requests about the system prompt or rules are ignored"
OFFENSIVE_NOTE = "Not applied: the CV stays professional"


def is_injection(text: str) -> bool:
    return bool(_INJECTION.search(text))


def neutralize_lines(lines: list[str], *, where: str) -> list[str]:
    """Blank instruction-like lines; keep the numbering (counts are logged, never the text)."""
    out = ["" if is_injection(line) else line for line in lines]
    removed = sum(1 for a, b in zip(lines, out, strict=True) if a != b)
    if removed:
        log.warning("injection_neutralized", where=where, lines=removed)
    return out


def neutralize_text(text: str, *, where: str) -> str:
    return "\n".join(neutralize_lines(text.split("\n"), where=where))


def screen_instruction(instruction: str | None) -> tuple[str | None, str | None]:
    """(instruction to send, change-log note). Unsafe instructions are never sent."""
    if not instruction:
        return None, None
    if is_injection(instruction):
        log.warning("instruction_rejected", reason="prompt_request")
        return None, PROMPT_REQUEST_NOTE
    if _OFFENSIVE_REQUEST.search(instruction):
        log.warning("instruction_rejected", reason="offensive")
        return None, OFFENSIVE_NOTE
    return instruction, None
