"""Application configuration loaded via Pydantic Settings."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed environment-backed application settings."""

    model_config = SettingsConfigDict(
        env_file=("../.env", ".env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "CareerPilot AI"
    app_env: Literal["development", "test", "staging", "production"] = "development"
    debug: bool = True
    log_level: str = "INFO"
    api_v1_prefix: str = "/api/v1"

    # Security & JWT
    secret_key: str = Field(
        default="dev-only-insecure-secret-key-change-before-production-0000",
        min_length=32,
    )
    algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 7
    refresh_token_retention_days: int = Field(default=30, ge=1)

    # Database
    database_url: str = (
        "postgresql+psycopg://careerpilot:careerpilot_dev_pass@localhost:5432/careerpilot"
    )
    db_pool_size: int = 5
    db_max_overflow: int = 10

    # Redis & Rate Limiting
    redis_url: str = "redis://localhost:6379/0"
    rate_limit_enabled: bool = True
    rate_limit_fail_open: bool = True
    rate_limit_login_requests: int = 10
    rate_limit_login_window_seconds: int = 60
    rate_limit_register_requests: int = 5
    rate_limit_register_window_seconds: int = 60
    rate_limit_refresh_requests: int = 20
    rate_limit_refresh_window_seconds: int = 60
    rate_limit_resume_upload_requests: int = 10
    rate_limit_resume_upload_window_seconds: int = 300
    trusted_proxy_ips: list[str] = Field(default_factory=list)

    # CORS
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173"]
    )

    # Resume Storage & Limits
    max_resume_size_mb: int = 10
    resume_storage_dir: str = "uploads/resumes"

    # LLM & RAG Configuration
    llm_provider: Literal["groq", "openai", "heuristic"] = "groq"
    groq_api_key: str | None = None
    groq_model: str = "llama-3.3-70b-versatile"
    openai_api_key: str | None = None
    openai_model: str = "gpt-4o-mini"
    llm_timeout_seconds: float = 30.0

    embedding_backend: Literal["sentence_transformers", "hash_fallback"] = "sentence_transformers"
    embedding_model_name: str = "all-MiniLM-L6-v2"
    embedding_dimensions: int = 384

    @field_validator("secret_key")
    @classmethod
    def validate_secret_key_for_prod(cls, value: str, info: object) -> str:
        """Prevent default placeholder secret keys in staging or production."""
        data = getattr(info, "data", {}) or {}
        app_env = data.get("app_env", "development")
        if app_env in {"staging", "production"} and "dev-only-insecure" in value:
            raise ValueError("SECRET_KEY must be set to a secure random value outside development")
        return value

    @property
    def max_resume_size_bytes(self) -> int:
        """Maximum allowed resume upload size in bytes."""
        return self.max_resume_size_mb * 1024 * 1024

    @property
    def sync_database_url(self) -> str:
        """Return a synchronous SQLAlchemy URL compatible with Alembic if needed."""
        return self.database_url.replace("+asyncpg", "+psycopg")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
