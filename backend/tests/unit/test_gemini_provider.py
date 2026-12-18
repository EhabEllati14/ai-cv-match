"""T09: Gemini provider mapping (LLM-04, LLM-06, LLM-08 at provider level) with a fake SDK client.

The real `google-genai` client is replaced after construction, so nothing reaches the network.
"""

import asyncio
import inspect
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from google.genai import errors as genai_errors
from pydantic import BaseModel

from app.core.errors import AppError
from app.schemas.ai import CandidateProfile, EvidenceSet, JobProfile, OptimizedCV, RecruiterAssessment
from app.services.llm.client import LLMClient, ProviderTimeoutError, TransientProviderError
from app.services.llm.gemini import GeminiProvider, _inline_refs
from tests.fixtures.fake_llm import job


@dataclass
class FakeModels:
    """Stands in for `client.aio.models`; each call pops the next scripted outcome."""

    outcomes: list[Callable[[], Any]] = field(default_factory=list)
    requests: list[dict[str, Any]] = field(default_factory=list)

    async def _next(self, **kw: Any) -> Any:
        self.requests.append(kw)
        result = self.outcomes.pop(0)()
        return await result if inspect.isawaitable(result) else result  # a slow model: a coroutine

    async def generate_content(self, **kw: Any) -> Any:
        return await self._next(**kw)

    async def embed_content(self, **kw: Any) -> Any:
        return await self._next(**kw)

    async def get(self, **kw: Any) -> Any:
        return await self._next(**kw)


def _provider(*outcomes: Callable[[], Any]) -> tuple[GeminiProvider, FakeModels]:
    provider = GeminiProvider("test-key-not-real", "fast-model", "quality-model", "embed-model", 768)
    models = FakeModels(list(outcomes))
    provider._client = SimpleNamespace(aio=SimpleNamespace(models=models))  # type: ignore[assignment]
    return provider, models


def _ok(text: str, tokens: tuple[int, int] | None = (10, 20)) -> Callable[[], Any]:
    usage = (
        SimpleNamespace(prompt_token_count=tokens[0], candidates_token_count=tokens[1]) if tokens else None
    )
    return lambda: SimpleNamespace(text=text, usage_metadata=usage)


def _api_error(code: int) -> Callable[[], Any]:
    def raise_it() -> Any:
        raise genai_errors.APIError(code, {"error": {"message": "echo of user text SECRET-CV-LINE"}})

    return raise_it


def _raise(exc: BaseException) -> Callable[[], Any]:
    def raise_it() -> Any:
        raise exc

    return raise_it


async def _generate(provider: GeminiProvider) -> Any:
    return await provider.generate_json(
        tier="fast", system="sys", user="user text", schema=JobProfile, temperature=0.1
    )


async def test_structured_request_and_usage() -> None:
    provider, models = _provider(_ok(job().model_dump_json()))
    raw = await _generate(provider)
    assert (raw.model, raw.input_tokens, raw.output_tokens) == ("fast-model", 10, 20)
    assert JobProfile.model_validate_json(raw.text).title == "AI Engineer"
    request = models.requests[0]
    assert request["model"] == "fast-model" and request["contents"] == "user text"
    config = request["config"]
    assert config.response_mime_type == "application/json" and config.system_instruction == "sys"
    assert "$defs" not in str(config.response_json_schema) and "$ref" not in str(config.response_json_schema)


def _required_are_declared(node: Any, path: str = "$") -> list[str]:
    """Every name in `required` must exist in `properties` (Gemini returns 400 otherwise)."""
    bad: list[str] = []
    if isinstance(node, dict):
        props = node.get("properties", {})
        bad += [f"{path}.{name}" for name in node.get("required", []) if name not in props]
        for key, value in node.items():
            bad += _required_are_declared(value, f"{path}.{key}")
    elif isinstance(node, list):
        for i, value in enumerate(node):
            bad += _required_are_declared(value, f"{path}[{i}]")
    return bad


@pytest.mark.parametrize(
    "schema", [CandidateProfile, JobProfile, EvidenceSet, RecruiterAssessment, OptimizedCV]
)
def test_schema_keeps_fields_named_title(schema: type[BaseModel]) -> None:
    """Regression (found by the golden eval, T23): fields named `title` (job and project titles)
    were stripped as if they were the `title` keyword, so the real API rejected every request."""
    sent = _inline_refs(schema.model_json_schema())
    assert _required_are_declared(sent) == []
    text = json.dumps(sent)
    assert "$ref" not in text and "$defs" not in text
    assert '"default"' not in text
    # array limits are enforced by Pydantic on the answer, not sent (Gemini: "too many states")
    assert '"maxItems"' not in text and '"minItems"' not in text
    assert schema.model_json_schema() != sent  # the Pydantic model itself keeps every limit


def test_title_keyword_dropped_but_title_field_kept() -> None:
    sent = _inline_refs(JobProfile.model_json_schema())
    assert "title" in sent["properties"] and "title" in sent["required"]
    assert all("title" not in prop for prop in sent["properties"].values() if isinstance(prop, dict))
    assert "title" not in {k for k in sent if k != "properties"}


async def test_missing_usage_and_empty_text() -> None:
    provider, _ = _provider(_ok("", tokens=None))
    raw = await _generate(provider)
    assert (raw.text, raw.input_tokens, raw.output_tokens) == ("", None, None)


@pytest.mark.parametrize("code", [408, 429, 500, 502, 503, 504])
async def test_retryable_status_is_transient(code: int) -> None:
    provider, _ = _provider(_api_error(code))
    with pytest.raises(TransientProviderError):
        await _generate(provider)


@pytest.mark.parametrize("code", [400, 401, 403, 404])
async def test_permanent_status_is_ai_unavailable(code: int, capsys: pytest.CaptureFixture[str]) -> None:
    provider, _ = _provider(_api_error(code))
    with pytest.raises(AppError) as exc:
        await _generate(provider)
    assert (exc.value.status, exc.value.code) == (503, "AI_UNAVAILABLE")
    assert "SECRET-CV-LINE" not in capsys.readouterr().out  # provider messages are never logged


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (TimeoutError(), ProviderTimeoutError),
        (httpx.ReadTimeout("slow"), ProviderTimeoutError),
        (httpx.ConnectError("down"), TransientProviderError),
    ],
)
async def test_network_failures_are_retryable(exc: BaseException, expected: type[Exception]) -> None:
    provider, _ = _provider(_raise(exc))
    with pytest.raises(expected):
        await _generate(provider)


async def test_llm_04_429_then_success_through_client() -> None:
    provider, models = _provider(_api_error(429), _ok(job().model_dump_json()))
    waits: list[float] = []

    async def sleep(s: float) -> None:
        waits.append(s)

    client = LLMClient(provider, sleep=sleep)
    out = await client.generate_structured(
        prompt_id="job_structure", prompt_version="p", system="s", user="u", schema=JobProfile
    )
    assert out.title == "AI Engineer" and len(models.requests) == 2
    assert len(waits) == 1 and 3.0 <= waits[0] <= 6.0  # backoff base 3 s with jitter, bounded


def _quota_error(quota_id: str, delay: str) -> Callable[[], Any]:
    body = {
        "error": {
            "code": 429,
            "status": "RESOURCE_EXHAUSTED",
            "message": "quota",
            "details": [
                {
                    "@type": "type.googleapis.com/google.rpc.QuotaFailure",
                    "violations": [{"quotaId": quota_id}],
                },
                {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": delay},
            ],
        }
    }

    def raise_it() -> Any:
        raise genai_errors.APIError(429, body)

    return raise_it


async def test_llm_04_per_minute_limit_waits_as_long_as_the_provider_asks() -> None:
    """Golden eval (T23): fast models hit the per-minute limit; a 1-3 s backoff gave up too early."""
    provider, models = _provider(
        _quota_error("GenerateRequestsPerMinutePerProjectPerModel-FreeTier", "23s"),
        _ok(job().model_dump_json()),
    )
    waits: list[float] = []

    async def sleep(s: float) -> None:
        waits.append(s)

    client = LLMClient(provider, sleep=sleep)
    out = await client.generate_structured(
        prompt_id="job_structure", prompt_version="p", system="s", user="u", schema=JobProfile
    )
    assert out.title == "AI Engineer" and len(models.requests) == 2
    assert waits == [23.0]


async def test_daily_quota_fails_fast_as_quota_exhausted() -> None:
    provider, models = _provider(_quota_error("GenerateRequestsPerDayPerProjectPerModel-FreeTier", "84000s"))
    waits: list[float] = []

    async def sleep(s: float) -> None:
        waits.append(s)

    client = LLMClient(provider, sleep=sleep)
    with pytest.raises(AppError) as info:
        await client.generate_structured(
            prompt_id="job_structure", prompt_version="p", system="s", user="u", schema=JobProfile
        )
    assert info.value.code == "QUOTA_EXHAUSTED" and waits == [] and len(models.requests) == 1


async def test_per_minute_and_per_day_listed_with_short_wait_is_retried() -> None:
    """One 429 can list both quotas; a short retry hint means the per-minute one (local smoke test)."""
    body = {
        "error": {
            "code": 429,
            "details": [
                {
                    "@type": "type.googleapis.com/google.rpc.QuotaFailure",
                    "violations": [
                        {"quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"},
                        {"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"},
                    ],
                },
                {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "12s"},
            ],
        }
    }

    def raise_it() -> Any:
        raise genai_errors.APIError(429, body)

    provider, models = _provider(raise_it, _ok(job().model_dump_json()))
    waits: list[float] = []

    async def sleep(s: float) -> None:
        waits.append(s)

    out = await LLMClient(provider, sleep=sleep).generate_structured(
        prompt_id="job_structure", prompt_version="p", system="s", user="u", schema=JobProfile
    )
    assert out.title == "AI Engineer" and waits == [12.0] and len(models.requests) == 2


async def test_retry_hint_longer_than_the_cap_gives_up() -> None:
    provider, models = _provider(_quota_error("SomeOtherQuota", "600s"))
    client = LLMClient(provider, sleep=lambda s: asyncio.sleep(0))
    with pytest.raises(AppError) as info:
        await client.generate_structured(
            prompt_id="job_structure", prompt_version="p", system="s", user="u", schema=JobProfile
        )
    assert info.value.code == "AI_UNAVAILABLE" and len(models.requests) == 1


async def test_embeddings_task_types_and_dimension() -> None:
    vectors = SimpleNamespace(embeddings=[SimpleNamespace(values=[0.1, 0.2]), SimpleNamespace(values=None)])
    provider, models = _provider(lambda: vectors, lambda: SimpleNamespace(embeddings=None))
    assert await provider.embed(["a", "b"], task="document") == [[0.1, 0.2], []]
    assert await provider.embed(["q"], task="query") == []
    doc_cfg, query_cfg = models.requests[0]["config"], models.requests[1]["config"]
    assert (doc_cfg.task_type, doc_cfg.output_dimensionality) == ("RETRIEVAL_DOCUMENT", 768)
    assert query_cfg.task_type == "RETRIEVAL_QUERY"
    assert models.requests[0]["model"] == "embed-model"


async def test_embed_errors_mapped() -> None:
    provider, _ = _provider(_api_error(503))
    with pytest.raises(TransientProviderError):
        await provider.embed(["a"], task="document")


async def test_ocr_sends_pdf_and_returns_text() -> None:
    provider, models = _provider(_ok("ALEX MORGAN\nAI Software Engineer"))
    assert await provider.ocr_pdf(b"%PDF-1.7 data") == "ALEX MORGAN\nAI Software Engineer"
    parts = models.requests[0]["contents"][0].parts
    assert (
        parts[0].inline_data.mime_type == "application/pdf" and parts[0].inline_data.data == b"%PDF-1.7 data"
    )
    assert models.requests[0]["config"].temperature == 0.0


async def test_ocr_permanent_error() -> None:
    provider, _ = _provider(_api_error(400))
    with pytest.raises(AppError):
        await provider.ocr_pdf(b"%PDF")


async def test_llm_08_check_models() -> None:
    ok, models = _provider(lambda: None, lambda: None, lambda: None)
    assert await ok.check_models() is True
    assert [r["model"] for r in models.requests] == ["fast-model", "quality-model", "embed-model"]
    missing, _ = _provider(lambda: None, _api_error(404))
    assert await missing.check_models() is False
    offline, _ = _provider(_raise(httpx.ConnectError("down")))
    assert await offline.check_models() is False


def test_model_names() -> None:
    provider, _ = _provider()
    assert (provider.model_name("fast"), provider.model_name("quality"), provider.model_name("embed")) == (
        "fast-model",
        "quality-model",
        "embed-model",
    )


# ---------------------------------------------------------------- model fallback chains (T23)


def _chain_provider(*outcomes: Callable[[], Any], now: list[float]) -> tuple[GeminiProvider, FakeModels]:
    provider = GeminiProvider(
        "test-key-not-real",
        "fast-a, fast-b",
        "quality-a,quality-b,quality-c",
        "embed-a,embed-b",
        768,
        clock=lambda: now[0],
    )
    models = FakeModels(list(outcomes))
    provider._client = SimpleNamespace(aio=SimpleNamespace(models=models))  # type: ignore[assignment]
    return provider, models


async def test_fallback_daily_quota_moves_to_next_model_and_remembers() -> None:
    now = [0.0]
    daily = _quota_error("GenerateRequestsPerDayPerProjectPerModel-FreeTier", "70000s")
    provider, models = _chain_provider(
        daily, _ok(job().model_dump_json()), _ok(job().model_dump_json()), now=now
    )
    first = await _generate(provider)
    assert first.model == "fast-b"  # recorded with the model that really answered
    assert [r["model"] for r in models.requests] == ["fast-a", "fast-b"]
    second = await _generate(provider)  # fast-a is skipped while its quota is out
    assert second.model == "fast-b" and models.requests[-1]["model"] == "fast-b"
    assert provider.model_name("fast") == "fast-b"
    now[0] = 70_001.0  # the quota reset: back to the preferred model
    assert provider.model_name("fast") == "fast-a"


async def test_fallback_busy_and_missing_models_skipped_in_order() -> None:
    provider, models = _chain_provider(
        _api_error(503), _api_error(404), _ok(job().model_dump_json()), now=[0.0]
    )
    raw = await provider.generate_json(tier="quality", system="s", user="u", schema=JobProfile, temperature=0)
    assert raw.model == "quality-c"
    assert [r["model"] for r in models.requests] == ["quality-a", "quality-b", "quality-c"]


async def test_fallback_all_busy_is_transient_for_the_client_backoff() -> None:
    provider, _ = _chain_provider(_api_error(503), _api_error(503), now=[0.0])
    with pytest.raises(TransientProviderError):
        await _generate(provider)


async def test_fallback_all_daily_quotas_is_quota_exhausted() -> None:
    daily = _quota_error("GenerateRequestsPerDayPerProjectPerModel-FreeTier", "70000s")
    provider, _ = _chain_provider(daily, daily, now=[0.0])
    with pytest.raises(AppError) as info:
        await _generate(provider)
    assert info.value.code == "QUOTA_EXHAUSTED"


async def test_fallback_slow_model_times_out_and_next_answers() -> None:
    async def hang() -> Any:
        await asyncio.sleep(5)

    provider, _ = _chain_provider(hang, _ok(job().model_dump_json()), now=[0.0])
    provider._attempt_timeout_s = 0.05
    assert (await _generate(provider)).model == "fast-b"


async def test_embeddings_never_switch_model_inside_a_call() -> None:
    """Vectors of different models are not comparable: a failing embed model is not replaced
    mid-call; it is cooled so the NEXT analysis uses the next model."""
    daily = _quota_error("EmbedContentRequestsPerDayPerUserPerProjectPerModel-FreeTier", "70000s")
    provider, models = _chain_provider(daily, now=[0.0])
    with pytest.raises(AppError):
        await provider.embed(["a"], task="document")
    assert [r["model"] for r in models.requests] == ["embed-a"]
    assert provider.model_name("embed") == "embed-b"


async def test_embed_uses_the_pinned_model() -> None:
    provider, models = _chain_provider(
        lambda: SimpleNamespace(embeddings=[SimpleNamespace(values=[0.1])]), now=[0.0]
    )
    await provider.embed(["a"], task="query", model="embed-b")
    assert models.requests[0]["model"] == "embed-b"


async def test_check_models_needs_one_existing_model_per_kind() -> None:
    provider, models = _chain_provider(_api_error(404), lambda: None, lambda: None, lambda: None, now=[0.0])
    assert await provider.check_models() is True  # fast-a gone, fast-b exists
    assert [r["model"] for r in models.requests] == ["fast-a", "fast-b", "quality-a", "embed-a"]
