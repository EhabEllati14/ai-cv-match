"""Deterministic provider for tests and offline demos (LLM_PROVIDER=fake).

Responses come from handlers keyed by prompt id. Embeddings are deterministic bag-of-words
vectors, so similar texts really are similar (retrieval tests are meaningful offline).
"""

import hashlib
import math
import re
from collections.abc import Callable
from typing import Literal

from pydantic import BaseModel

from app.services.llm.client import ModelKind, RawResult, Tier

Handler = Callable[[str, str], str | BaseModel]  # (system, user) -> JSON text or model
_PROMPT_ID = re.compile(r"<prompt_id>([a-z_]+)</prompt_id>")
_WORD = re.compile(r"[\w\-\+#\.]+", re.UNICODE)


def fake_vector(text: str, dim: int = 768) -> list[float]:
    vec = [0.0] * dim
    for word in _WORD.findall(text.lower()):
        h = int(hashlib.sha256(word.encode()).hexdigest(), 16)
        vec[h % dim] += 1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


class FakeProvider:
    def __init__(self, handlers: dict[str, Handler] | None = None, ocr_text: str = "") -> None:
        self.handlers = handlers or {}
        self.ocr_text = ocr_text
        self.calls: list[str] = []

    def model_name(self, kind: ModelKind) -> str:
        return f"fake-{kind}"

    async def generate_json(
        self, *, tier: Tier, system: str, user: str, schema: type[BaseModel], temperature: float
    ) -> RawResult:
        match = _PROMPT_ID.search(system)
        prompt_id = match.group(1) if match else "unknown"
        self.calls.append(prompt_id)
        handler = self.handlers.get(prompt_id)
        if handler is None:
            raise LookupError(f"FakeProvider has no handler for prompt '{prompt_id}'")
        out = handler(system, user)
        text = out.model_dump_json() if isinstance(out, BaseModel) else out
        return RawResult(
            text=text, model=self.model_name(tier), input_tokens=len(user) // 4, output_tokens=len(text) // 4
        )

    async def embed(
        self, texts: list[str], *, task: Literal["document", "query"], model: str | None = None
    ) -> list[list[float]]:
        self.calls.append("embed")
        return [fake_vector(t) for t in texts]

    async def ocr_pdf(self, data: bytes) -> str:
        self.calls.append("ocr_pdf")
        return self.ocr_text

    async def check_models(self) -> bool:
        return True
