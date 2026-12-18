"""LLM access layer (spec 02 §4). The only code that talks to a model provider.

* `generate_structured` returns a validated Pydantic object or raises a domain error.
* One corrective retry on invalid/schema-violating output; transient provider errors retried
  with exponential backoff + jitter.
* Every call is counted against the daily budget and recorded in `llm_calls` (no content).
"""

import asyncio
import random
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Literal, Protocol, TypeVar

from pydantic import BaseModel, ValidationError

from app.core.errors import AiUnavailable, ProviderBusy, QuotaExhausted
from app.core.logging import get_logger

log = get_logger(__name__)
T = TypeVar("T", bound=BaseModel)
R = TypeVar("R")
Tier = Literal["fast", "quality"]
ModelKind = Literal["fast", "quality", "embed"]
Outcome = Literal["ok", "retry", "validation_error", "provider_error", "timeout", "quota"]


class TransientProviderError(Exception):
    """429 / 5xx / network problems: safe to retry. `retry_after_s` is the provider's own hint."""

    def __init__(self, *args: object, retry_after_s: float | None = None) -> None:
        super().__init__(*args)
        self.retry_after_s = retry_after_s


class ProviderTimeoutError(TransientProviderError):
    pass


@dataclass(frozen=True)
class RawResult:
    text: str
    model: str
    input_tokens: int | None = None
    output_tokens: int | None = None


@dataclass(frozen=True)
class CallRecord:
    prompt_id: str
    prompt_version: str
    model: str
    outcome: Outcome
    latency_ms: int
    input_tokens: int | None = None
    output_tokens: int | None = None


class Provider(Protocol):
    """Raw transport to a model. Implementations: GeminiProvider, FakeProvider."""

    async def generate_json(
        self, *, tier: Tier, system: str, user: str, schema: type[BaseModel], temperature: float
    ) -> RawResult: ...
    async def embed(
        self, texts: list[str], *, task: Literal["document", "query"], model: str | None = None
    ) -> list[list[float]]: ...
    async def ocr_pdf(self, data: bytes) -> str: ...
    def model_name(self, kind: ModelKind) -> str: ...
    async def check_models(self) -> bool: ...


# LLM calls one analysis can make in Mode A: cv_structure, job_structure, match_evidence,
# recheck_evidence, recruiter_assessment, two embedding batches, cv_rewrite and one repair. New
# analyses are refused up front when today's budget cannot cover this (LLM-05).
CALLS_PER_ANALYSIS = 9


class Budget(Protocol):
    async def consume(self, n: int = 1) -> bool: ...
    async def remaining(self) -> int: ...


class UnlimitedBudget:
    async def consume(self, n: int = 1) -> bool:
        return True

    async def remaining(self) -> int:
        return 1_000_000


Recorder = Callable[[CallRecord], Awaitable[None]]


async def _no_record(_: CallRecord) -> None:
    return None


@dataclass
class LLMClient:
    provider: Provider
    budget: Budget = field(default_factory=UnlimitedBudget)
    record: Recorder = _no_record
    timeout_s: float = 60.0
    max_transient_retries: int = 2
    # Provider overload (503 "high demand") comes in bursts of a few seconds: wait ~3-6 s, then
    # ~6-12 s (golden eval, T23; 1-2 s waits gave up inside the burst).
    backoff_base_s: float = 3.0
    max_retry_wait_s: float = 65.0  # a per-minute rate limit; longer hints are not worth waiting for
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep

    async def _call(self, fn: Callable[[], Awaitable[R]], prompt_id: str, version: str, model: str) -> R:
        attempt = 0
        while True:
            if not await self.budget.consume():
                await self.record(CallRecord(prompt_id, version, model, "quota", 0))
                raise QuotaExhausted
            started = time.perf_counter()
            try:
                result = await asyncio.wait_for(fn(), timeout=self.timeout_s)
            except (TimeoutError, TransientProviderError) as exc:
                outcome: Outcome = (
                    "timeout" if isinstance(exc, TimeoutError | ProviderTimeoutError) else "provider_error"
                )
                await self.record(CallRecord(prompt_id, version, model, outcome, _ms(started)))
                hint = getattr(exc, "retry_after_s", None)
                if attempt >= self.max_transient_retries or (hint or 0) > self.max_retry_wait_s:
                    log.warning("llm_unavailable", prompt_id=prompt_id, outcome=outcome)
                    raise ProviderBusy from exc
                attempt += 1
                backoff = self.backoff_base_s * (2 ** (attempt - 1)) * (1 + random.random())  # noqa: S311 - retry jitter  # nosec B311
                await self.sleep(max(backoff, hint or 0))  # honour the provider's Retry-After
                continue
            if isinstance(result, RawResult):
                rec = CallRecord(
                    prompt_id,
                    version,
                    result.model,
                    "ok",
                    _ms(started),
                    result.input_tokens,
                    result.output_tokens,
                )
            else:
                rec = CallRecord(prompt_id, version, model, "ok", _ms(started))
            await self.record(rec)
            return result

    async def generate_structured(
        self,
        *,
        prompt_id: str,
        prompt_version: str,
        system: str,
        user: str,
        schema: type[T],
        tier: Tier = "fast",
        temperature: float = 0.2,
    ) -> T:
        model = self.provider.model_name(tier)
        feedback = ""
        for attempt in range(2):
            prompt = user + feedback

            def request(u: str = prompt) -> Awaitable[RawResult]:
                return self.provider.generate_json(
                    tier=tier, system=system, user=u, schema=schema, temperature=temperature
                )

            raw = await self._call(
                request,
                prompt_id,
                prompt_version,
                model,
            )
            try:
                return schema.model_validate_json(_strip_fences(raw.text))
            except ValidationError as exc:
                await self.record(CallRecord(prompt_id, prompt_version, model, "validation_error", 0))
                log.warning(
                    "llm_invalid_output", prompt_id=prompt_id, attempt=attempt, errors=exc.error_count()
                )
                feedback = (
                    "\n\nYour previous answer was not valid for the required JSON schema. "
                    f"Problems: {_brief_errors(exc)}. Return only valid JSON matching the schema."
                )
        raise AiUnavailable

    async def embed(
        self, texts: list[str], *, task: Literal["document", "query"], model: str | None = None
    ) -> list[list[float]]:
        """All batches use ONE model (`model`, or the provider's current embed model)."""
        out: list[list[float]] = []
        model = model or self.provider.model_name("embed")
        for i in range(0, len(texts), 100):  # provider batch limit
            batch = texts[i : i + 100]

            def request(b: list[str] = batch) -> Awaitable[list[list[float]]]:
                return self.provider.embed(b, task=task, model=model)

            out.extend(await self._call(request, "embed", "1", model))
        return out

    async def ocr_pdf(self, data: bytes) -> str:
        model = self.provider.model_name("fast")
        return await self._call(lambda: self.provider.ocr_pdf(data), "ocr_pdf", "1", model)


def _ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


def _strip_fences(text: str) -> str:
    t = text.strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else ""
        t = t.rsplit("```", 1)[0]
    return t.strip()


def _brief_errors(exc: ValidationError) -> str:
    parts = [f"{'.'.join(str(p) for p in e['loc'])}: {e['type']}" for e in exc.errors()[:8]]
    return "; ".join(parts)
