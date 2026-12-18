"""Typed configuration (spec 02 §8). The only place that reads environment variables."""

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

MIN_SECRET_LENGTH = 32
SCHEMA_EMBED_DIM = 768
_ROOT_ENV = Path(__file__).resolve().parents[3] / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=_ROOT_ENV, env_file_encoding="utf-8", extra="ignore", case_sensitive=False
    )

    app_env: Literal["development", "test", "production"] = "development"
    # Comma-separated in the environment: ALLOWED_ORIGINS=https://a.example,https://b.example
    allowed_origins: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["http://localhost:3000"])

    # Database / storage
    database_url: str = "postgresql+psycopg://cvmatch:cvmatch@localhost:5432/cvmatch"
    supabase_url: str = ""
    supabase_service_role_key: SecretStr = SecretStr("")
    storage_bucket: str = "cv-files"
    storage_backend: Literal["local", "supabase"] = "local"
    local_storage_dir: Path = Path(__file__).resolve().parents[3] / ".data"

    # LLM
    llm_provider: Literal["gemini", "fake"] = "gemini"
    gemini_api_key: SecretStr = SecretStr("")
    gemini_model_fast: str = ""
    gemini_model_quality: str = ""
    gemini_embed_model: str = ""
    embed_dim: int = 768  # must equal SCHEMA_EMBED_DIM (vector(768) columns), VEC-09
    retrieval_top_k: int = Field(default=5, ge=1, le=20)
    llm_daily_call_budget: int = Field(default=200, ge=1)
    llm_timeout_s: float = Field(default=60.0, gt=0)

    # Limits
    max_upload_mb: int = Field(default=5, ge=1, le=20)
    max_pdf_pages: int = Field(default=10, ge=1, le=50)
    data_retention_hours: int = Field(default=24, ge=1, le=72)
    session_max_hours: int = Field(default=72, ge=1)
    worker_concurrency: int = Field(default=2, ge=1, le=16)
    graph_recursion_limit: int = Field(default=40, ge=10, le=200)

    # Security
    session_secret: SecretStr = SecretStr("")

    # Rendering
    libreoffice_path: str = "soffice"
    render_timeout_s: float = Field(default=60.0, gt=0)
    cv_font_ltr: str = "Calibri"
    cv_font_ar: str = "Noto Sans Arabic"
    cv_font_he: str = "Noto Sans Hebrew"

    @field_validator("allowed_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: Any) -> Any:
        if isinstance(value, str):
            return [o.strip().rstrip("/") for o in value.split(",") if o.strip()]
        return value

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    @property
    def max_body_bytes(self) -> int:
        # Multipart overhead + job text on top of the file limit (spec 07 §2: 6 MB at 5 MB files).
        return self.max_upload_bytes + 1024 * 1024

    @model_validator(mode="after")
    def _production_requirements(self) -> "Settings":
        if self.is_production:
            missing = [
                name
                for name, value in (
                    ("SESSION_SECRET", self.session_secret.get_secret_value()),
                    ("GEMINI_API_KEY", self.gemini_api_key.get_secret_value()),
                    ("GEMINI_MODEL_FAST", self.gemini_model_fast),
                    ("GEMINI_MODEL_QUALITY", self.gemini_model_quality),
                    ("GEMINI_EMBED_MODEL", self.gemini_embed_model),
                )
                if not value
            ]
            if missing:
                raise ValueError(f"Missing required production settings: {', '.join(missing)}")
            if self.llm_provider != "gemini":
                raise ValueError("LLM_PROVIDER must be 'gemini' in production")
            if any(not o.startswith("https://") for o in self.allowed_origins):
                raise ValueError("ALLOWED_ORIGINS must be https in production")
        if self.embed_dim != SCHEMA_EMBED_DIM:
            raise ValueError(f"EMBED_DIM must be {SCHEMA_EMBED_DIM} to match the vector columns")
        if (
            self.session_secret.get_secret_value()
            and len(self.session_secret.get_secret_value()) < MIN_SECRET_LENGTH
        ):
            raise ValueError("SESSION_SECRET must be at least 32 characters")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
