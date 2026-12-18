"""T09: LLM client layer (LLM-01…LLM-08)."""

import asyncio

import pytest
from pydantic import BaseModel

from app.core.errors import AppError
from app.services.llm.client import CallRecord, LLMClient, RawResult, Tier, TransientProviderError
from app.services.llm.fake import FakeProvider, fake_vector
from app.services.llm.gemini import _inline_refs


class Item(BaseModel):
    name: str
    score: int


class Wrapper(BaseModel):
    items: list[Item]


SYSTEM = "<prompt_id>test_prompt</prompt_id> You are a test."


def client(provider: object, **kw: object) -> tuple[LLMClient, list[CallRecord]]:
    records: list[CallRecord] = []

    async def record(r: CallRecord) -> None:
        records.append(r)

    async def no_sleep(_: float) -> None:
        return None

    c = LLMClient(provider=provider, record=record, sleep=no_sleep, **kw)  # type: ignore[arg-type]
    return c, records


async def test_llm_01_structured_output_validated() -> None:
    fake = FakeProvider({"test_prompt": lambda s, u: '{"name": "x", "score": 3}'})
    c, records = client(fake)
    out = await c.generate_structured(
        prompt_id="test_prompt", prompt_version="1", system=SYSTEM, user="u", schema=Item
    )
    assert out == Item(name="x", score=3)
    assert [r.outcome for r in records] == ["ok"]
    assert records[0].model == "fake-fast" and records[0].prompt_version == "1"


async def test_code_fences_are_tolerated() -> None:
    fake = FakeProvider({"test_prompt": lambda s, u: '```json\n{"name": "x", "score": 1}\n```'})
    c, _ = client(fake)
    out = await c.generate_structured(
        prompt_id="test_prompt", prompt_version="1", system=SYSTEM, user="u", schema=Item
    )
    assert out.score == 1


async def test_llm_02_invalid_json_then_valid() -> None:
    answers = iter(['{"name": "x", "sco', '{"name": "x", "score": 2}'])
    seen_users: list[str] = []

    def handler(s: str, u: str) -> str:
        seen_users.append(u)
        return next(answers)

    c, records = client(FakeProvider({"test_prompt": handler}))
    out = await c.generate_structured(
        prompt_id="test_prompt", prompt_version="1", system=SYSTEM, user="u", schema=Item
    )
    assert out.score == 2
    assert [r.outcome for r in records] == ["ok", "validation_error", "ok"]
    assert "not valid" in seen_users[1]  # corrective feedback sent


async def test_llm_03_schema_violation_twice_fails() -> None:
    c, records = client(FakeProvider({"test_prompt": lambda s, u: '{"name": "x"}'}))
    with pytest.raises(AppError) as exc:
        await c.generate_structured(
            prompt_id="test_prompt", prompt_version="1", system=SYSTEM, user="u", schema=Item
        )
    assert exc.value.code == "AI_UNAVAILABLE"
    assert [r.outcome for r in records].count("validation_error") == 2


class FlakyProvider(FakeProvider):
    def __init__(self, failures: int, exc: Exception) -> None:
        super().__init__({"test_prompt": lambda s, u: '{"name": "x", "score": 1}'})
        self.failures = failures
        self.exc = exc

    async def generate_json(
        self, *, tier: Tier, system: str, user: str, schema: type[BaseModel], temperature: float
    ) -> RawResult:
        if self.failures:
            self.failures -= 1
            raise self.exc
        return await super().generate_json(
            tier=tier, system=system, user=user, schema=schema, temperature=temperature
        )


async def test_llm_04_429_then_success() -> None:
    sleeps: list[float] = []

    async def sleep(s: float) -> None:
        sleeps.append(s)

    c = LLMClient(provider=FlakyProvider(1, TransientProviderError("429")), sleep=sleep)
    out = await c.generate_structured(
        prompt_id="test_prompt", prompt_version="1", system=SYSTEM, user="u", schema=Item
    )
    assert out.name == "x"
    assert len(sleeps) == 1 and 3.0 <= sleeps[0] <= 6.0  # backoff base 3 s with jitter, bounded


async def test_wf_04_provider_failure_after_retries() -> None:
    c, records = client(FlakyProvider(10, TransientProviderError("503")))
    with pytest.raises(AppError) as exc:
        await c.generate_structured(
            prompt_id="test_prompt", prompt_version="1", system=SYSTEM, user="u", schema=Item
        )
    assert exc.value.code == "AI_UNAVAILABLE"
    assert [r.outcome for r in records] == ["provider_error"] * 3


async def test_llm_05_budget_exhausted() -> None:
    class Budget:
        def __init__(self) -> None:
            self.left = 1

        async def consume(self, n: int = 1) -> bool:
            self.left -= n
            return self.left >= 0

    fake = FakeProvider({"test_prompt": lambda s, u: '{"name": "x", "score": 1}'})
    c, records = client(fake, budget=Budget())
    await c.generate_structured(
        prompt_id="test_prompt", prompt_version="1", system=SYSTEM, user="u", schema=Item
    )
    with pytest.raises(AppError) as exc:
        await c.generate_structured(
            prompt_id="test_prompt", prompt_version="1", system=SYSTEM, user="u", schema=Item
        )
    assert (exc.value.status, exc.value.code) == (503, "QUOTA_EXHAUSTED")
    assert fake.calls == ["test_prompt"]  # no provider call after the budget ran out
    assert records[-1].outcome == "quota"


async def test_llm_06_timeout() -> None:
    class Hanging(FakeProvider):
        async def generate_json(self, **_: object) -> RawResult:  # type: ignore[override]
            await asyncio.sleep(10)
            raise AssertionError

    c, records = client(Hanging(), timeout_s=0.01)
    with pytest.raises(AppError) as exc:
        await c.generate_structured(
            prompt_id="test_prompt", prompt_version="1", system=SYSTEM, user="u", schema=Item
        )
    assert exc.value.code == "AI_UNAVAILABLE"
    assert [r.outcome for r in records] == ["timeout"] * 3


async def test_embeddings_batched_and_deterministic() -> None:
    fake = FakeProvider()
    c, _records = client(fake)
    texts = [f"text {i}" for i in range(250)]
    vectors = await c.embed(texts, task="document")
    assert len(vectors) == 250 and len(vectors[0]) == 768
    assert fake.calls.count("embed") == 3  # 100 + 100 + 50
    assert vectors[0] == fake_vector("text 0")
    assert await c.embed([], task="query") == []


def test_fake_vectors_reflect_similarity() -> None:
    def cos(a: list[float], b: list[float]) -> float:
        return sum(x * y for x, y in zip(a, b, strict=True))

    q = fake_vector("Kubernetes deployment")
    assert cos(q, fake_vector("deployed with Kubernetes deployment")) > cos(
        q, fake_vector("baked a lemon cake")
    )


def test_gemini_schema_inlines_refs() -> None:
    schema = _inline_refs(Wrapper.model_json_schema())
    text = str(schema)
    assert "$ref" not in text and "$defs" not in text
    assert schema["properties"]["items"]["items"]["properties"]["score"]["type"] == "integer"
