"""LLM access layer: one `LLMClient` per process, built from settings (spec 02 §4)."""

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.services.llm.budget import DbBudget, db_recorder
from app.services.llm.client import LLMClient, Provider
from app.services.llm.fake import FakeProvider
from app.services.llm.gemini import GeminiProvider


def build_provider(settings: Settings) -> Provider:
    if settings.llm_provider == "fake":
        return FakeProvider()
    return GeminiProvider(
        settings.gemini_api_key.get_secret_value(),
        settings.gemini_model_fast,
        settings.gemini_model_quality,
        settings.gemini_embed_model,
        settings.embed_dim,
        attempt_timeout_s=settings.llm_timeout_s,
    )


def build_llm(settings: Settings, db: async_sessionmaker[AsyncSession]) -> LLMClient:
    provider = build_provider(settings)
    # One client call may try every model of a fallback chain, each with its own time limit.
    chain = provider.longest_chain if isinstance(provider, GeminiProvider) else 1
    return LLMClient(
        provider,
        budget=DbBudget(db, settings.llm_daily_call_budget),
        record=db_recorder(db),
        timeout_s=settings.llm_timeout_s * chain,
    )
