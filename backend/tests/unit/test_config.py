import pytest
from pydantic import ValidationError

from app.core.config import Settings
from tests.conftest import make_settings


def test_defaults_are_safe() -> None:
    s = make_settings()
    assert s.max_upload_bytes == 5 * 1024 * 1024
    assert s.max_body_bytes == 6 * 1024 * 1024
    assert not s.is_production


def test_production_requires_secrets_and_https() -> None:
    with pytest.raises(ValidationError, match="GEMINI_API_KEY"):
        make_settings(app_env="production", llm_provider="gemini")
    with pytest.raises(ValidationError, match="https"):
        make_settings(
            app_env="production",
            llm_provider="gemini",
            gemini_api_key="k",
            gemini_model_fast="m",
            gemini_model_quality="m",
            gemini_embed_model="e",
            allowed_origins=["http://x"],
        )


def test_production_rejects_fake_llm() -> None:
    with pytest.raises(ValidationError, match="LLM_PROVIDER"):
        make_settings(
            app_env="production",
            gemini_api_key="k",
            gemini_model_fast="m",
            gemini_model_quality="m",
            gemini_embed_model="e",
            allowed_origins=["https://x"],
        )


def test_short_session_secret_rejected() -> None:
    with pytest.raises(ValidationError, match="32"):
        make_settings(session_secret="short")


def test_embed_dim_must_match_schema() -> None:  # VEC-09
    with pytest.raises(ValidationError):
        make_settings(embed_dim=3072)


def test_allowed_origins_from_comma_separated_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ALLOWED_ORIGINS", "https://a.example, https://b.example/")
    s = Settings(_env_file=None, session_secret="x" * 40)  # type: ignore[call-arg]
    assert s.allowed_origins == ["https://a.example", "https://b.example"]
