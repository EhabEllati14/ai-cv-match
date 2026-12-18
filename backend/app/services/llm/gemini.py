"""Gemini provider (google-genai SDK). Structured output via JSON schema (spec 06 §1)."""

import asyncio
import re
import time
from collections.abc import Awaitable, Callable
from functools import partial
from typing import Any, Literal

import httpx
from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import BaseModel

from app.core.errors import AiUnavailable, QuotaExhausted
from app.core.logging import get_logger
from app.services.llm.client import ModelKind, ProviderTimeoutError, RawResult, Tier, TransientProviderError

log = get_logger(__name__)

_TRANSIENT_CODES = {408, 429, 500, 502, 503, 504}
_OCR_INSTRUCTION = (
    "Transcribe all text of this CV exactly, line by line, in reading order. "
    "Output plain text only. Do not add, fix or summarise anything."
)


_NAME_MAPS = ("properties", "patternProperties")  # keys are field names, not schema keywords
# `title`/`default` are documentation only. Array-size limits make Gemini's constrained decoder
# too large ("too many states for serving", 400) for our nested CV schemas, so they are not sent;
# Pydantic still enforces every limit on the answer and LLMClient asks once more on a violation.
_DROPPED_KEYWORDS = ("title", "default", "maxItems", "minItems")


def _inline_refs(schema: dict[str, Any]) -> dict[str, Any]:
    """Inline $defs/$ref and drop `_DROPPED_KEYWORDS`: keeps the schema within the subset every
    Gemini model serves. Field names inside `properties` are kept, even a field called `title`
    (a job title): dropping it while `required` still lists it is rejected with a 400."""
    defs = schema.pop("$defs", {})

    def walk(node: Any) -> Any:
        if isinstance(node, list):
            return [walk(n) for n in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            return walk(dict(defs[node["$ref"].split("/")[-1]]))
        out: dict[str, Any] = {}
        for key, value in node.items():
            if key in _DROPPED_KEYWORDS:
                continue
            if key in _NAME_MAPS and isinstance(value, dict):
                out[key] = {name: walk(sub) for name, sub in value.items()}
            else:
                out[key] = walk(value)
        return out

    return walk(schema)  # type: ignore[no-any-return]


_DELAY = re.compile(r"^(\d+(?:\.\d+)?)s$")


_MAX_SHORT_WAIT_S = 65.0  # a retry hint at most this long means a per-minute limit


def _quota_hints(exc: genai_errors.APIError) -> tuple[float | None, bool, list[str]]:
    """(retry delay in seconds, daily quota hit, quota ids) from a google.rpc error's details.

    One 429 can list several quotas (per minute and per day). It is "daily" only when a per-day
    quota is listed and the provider does not ask for a short wait; a short RetryInfo delay means
    the per-minute limit, which a retry outlasts (seen in the local smoke test, T23)."""
    body = exc.details if isinstance(exc.details, dict) else {}
    details = body.get("error", {}).get("details", []) if isinstance(body.get("error"), dict) else []
    delay: float | None = None
    quota_ids: list[str] = []
    for item in details if isinstance(details, list) else []:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("@type", ""))
        if kind.endswith("RetryInfo"):
            m = _DELAY.match(str(item.get("retryDelay", "")))
            delay = float(m.group(1)) if m else None
        elif kind.endswith("QuotaFailure"):
            quota_ids += [
                str(v.get("quotaId", "")) for v in item.get("violations", []) if isinstance(v, dict)
            ]
    per_day = any("PerDay" in q for q in quota_ids)
    short_wait = delay is not None and delay <= _MAX_SHORT_WAIT_S
    return delay, per_day and not short_wait, quota_ids


class ModelNotFound(AiUnavailable):  # type: ignore[misc,valid-type]
    """404: the model name is retired or not available to this key; try the next model."""


class DailyQuota(QuotaExhausted):  # type: ignore[misc,valid-type]
    """The provider's daily quota for one model; `retry_after_s` says when it resets."""

    def __init__(self, retry_after_s: float | None = None) -> None:
        super().__init__()
        self.retry_after_s = retry_after_s


async def _guarded[R](call: Callable[[], Awaitable[R]]) -> R:
    """Map SDK failures to our errors: retryable → TransientProviderError, the rest → AI_UNAVAILABLE."""
    try:
        return await call()
    except genai_errors.APIError as exc:
        delay, daily, quota_ids = _quota_hints(exc)
        if daily:  # the provider's daily quota: retrying today cannot help
            log.warning("llm_provider_quota", status=exc.code, quota_ids=quota_ids)
            raise DailyQuota(delay) from exc
        if exc.code in _TRANSIENT_CODES:  # never the message: it can echo the request
            log.info("llm_provider_transient", status=exc.code, retry_after_s=delay, quota_ids=quota_ids)
            raise TransientProviderError(str(exc.code), retry_after_s=delay) from exc
        log.warning("llm_provider_error", status=exc.code)  # never the message: it can echo the request
        if exc.code == _NOT_FOUND:
            raise ModelNotFound from exc
        raise AiUnavailable from exc
    except (TimeoutError, httpx.TimeoutException) as exc:
        raise ProviderTimeoutError from exc
    except httpx.TransportError as exc:
        raise TransientProviderError(type(exc).__name__) from exc


def model_chain(value: str) -> list[str]:
    """`GEMINI_MODEL_*` may list fallbacks: "gemini-4-hydrogen, gemini-3.5-flash-lite"."""
    return [m.strip() for m in value.split(",") if m.strip()]


_NOT_FOUND = 404
COOL_TRANSIENT_S = 30.0  # overload or a per-minute limit without a hint
COOL_DAILY_S = 3600.0  # daily quota without a reset hint: look again in an hour
COOL_GONE_S = 24 * 3600.0  # retired model


class GeminiProvider:
    """Each kind (fast / quality / embed) has an ordered model chain.

    Text calls fall back down the chain at once when a model is at its limit, overloaded, slow or
    gone, and the model is skipped ("cooled") until its limit resets. Embedding calls never switch
    model inside a call: vectors of different models are not comparable, so the caller pins the
    model (stored with the vectors) and a failing model only moves the NEXT analysis to the next one.
    """

    def __init__(
        self,
        api_key: str,
        fast: str,
        quality: str,
        embed: str,
        embed_dim: int,
        *,
        attempt_timeout_s: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._client = genai.Client(api_key=api_key)
        self._chains: dict[ModelKind, list[str]] = {
            "fast": model_chain(fast),
            "quality": model_chain(quality),
            "embed": model_chain(embed),
        }
        self._dim = embed_dim
        self._attempt_timeout_s = attempt_timeout_s
        self._clock = clock
        self._cool_until: dict[str, float] = {}

    @property
    def longest_chain(self) -> int:
        return max((len(c) for c in self._chains.values()), default=1) or 1

    def _order(self, kind: ModelKind) -> list[str]:
        """Ready models in the configured order; if all are cooling, the one that recovers first."""
        chain = self._chains[kind]
        now = self._clock()
        ready = [m for m in chain if self._cool_until.get(m, 0.0) <= now]
        return ready or sorted(chain, key=lambda m: self._cool_until.get(m, 0.0))[:1]

    def _cool(self, model: str, seconds: float, reason: str) -> None:
        self._cool_until[model] = self._clock() + seconds
        log.info("llm_model_cooling", model=model, seconds=round(seconds), reason=reason)

    def model_name(self, kind: ModelKind) -> str:
        order = self._order(kind)
        return order[0] if order else ""

    async def _first_ok[R](self, kind: ModelKind, call: Callable[[str], Awaitable[R]]) -> tuple[R, str]:
        failures: list[Exception] = []
        for model in self._order(kind):
            try:
                result = await asyncio.wait_for(_guarded(partial(call, model)), self._attempt_timeout_s)
            except DailyQuota as exc:
                self._cool(model, exc.retry_after_s or COOL_DAILY_S, "daily_quota")
                failures.append(exc)
            except TransientProviderError as exc:
                self._cool(model, max(exc.retry_after_s or 0.0, COOL_TRANSIENT_S), "busy")
                failures.append(exc)
            except TimeoutError:
                self._cool(model, COOL_TRANSIENT_S, "slow")
                failures.append(ProviderTimeoutError())
            except ModelNotFound as exc:
                self._cool(model, COOL_GONE_S, "not_found")
                failures.append(exc)
            else:
                if failures:
                    log.info("llm_fallback_used", kind=kind, model=model, skipped=len(failures))
                return result, model
        transient = [f for f in failures if isinstance(f, TransientProviderError)]
        if transient:  # the client backs off and tries the chain again
            hints = [t.retry_after_s for t in transient if t.retry_after_s is not None]
            last = transient[-1]  # keep its type (timeout vs busy); wait for the soonest model
            last.retry_after_s = min(hints) if hints else None
            raise last
        if failures and all(isinstance(f, QuotaExhausted) for f in failures):
            raise QuotaExhausted
        raise failures[-1] if failures else AiUnavailable()

    async def generate_json(
        self, *, tier: Tier, system: str, user: str, schema: type[BaseModel], temperature: float
    ) -> RawResult:
        config = types.GenerateContentConfig(
            system_instruction=system,
            temperature=temperature,
            response_mime_type="application/json",
            response_json_schema=_inline_refs(schema.model_json_schema()),
        )

        def call(model: str) -> Awaitable[Any]:
            return self._client.aio.models.generate_content(model=model, contents=user, config=config)

        resp, model = await self._first_ok(tier, call)
        usage = resp.usage_metadata
        return RawResult(
            text=resp.text or "",
            model=model,
            input_tokens=usage.prompt_token_count if usage else None,
            output_tokens=usage.candidates_token_count if usage else None,
        )

    async def embed(
        self, texts: list[str], *, task: Literal["document", "query"], model: str | None = None
    ) -> list[list[float]]:
        """One model for the whole call (`model`, or the current head of the embed chain)."""
        name = model or self.model_name("embed")
        try:
            resp = await asyncio.wait_for(
                _guarded(
                    lambda: self._client.aio.models.embed_content(
                        model=name,
                        contents=[types.Content(parts=[types.Part.from_text(text=t)]) for t in texts],
                        config=types.EmbedContentConfig(
                            task_type="RETRIEVAL_DOCUMENT" if task == "document" else "RETRIEVAL_QUERY",
                            output_dimensionality=self._dim,
                        ),
                    )
                ),
                self._attempt_timeout_s,
            )
        except DailyQuota as exc:
            self._cool(name, exc.retry_after_s or COOL_DAILY_S, "daily_quota")  # next analysis: next model
            raise
        except ModelNotFound:
            self._cool(name, COOL_GONE_S, "not_found")
            raise
        except TimeoutError as exc:
            raise ProviderTimeoutError from exc
        return [list(e.values or []) for e in (resp.embeddings or [])]

    async def ocr_pdf(self, data: bytes) -> str:
        def call(model: str) -> Awaitable[Any]:
            return self._client.aio.models.generate_content(
                model=model,
                contents=[
                    types.Content(
                        role="user",
                        parts=[
                            types.Part.from_bytes(data=data, mime_type="application/pdf"),
                            types.Part.from_text(text=_OCR_INSTRUCTION),
                        ],
                    )
                ],
                config=types.GenerateContentConfig(temperature=0.0),
            )

        resp, _ = await self._first_ok("fast", call)
        return resp.text or ""

    async def check_models(self) -> bool:
        """True when every kind has at least one model that exists for this key (LLM-08)."""
        for chain in self._chains.values():
            if not chain:
                return False
            found = False
            for name in chain:
                try:
                    await self._client.aio.models.get(model=name)
                    found = True
                    break
                except (genai_errors.APIError, httpx.HTTPError, TimeoutError):
                    continue
            if not found:
                return False
        return True
