"""Application configuration loaded via Pydantic Settings."""

import asyncio
import ipaddress
import sys
from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_WEAK_SECRET_SUBSTRINGS = (
    "dev-only-insecure",
    "replace-with",
    "changeme",
    "change-before-production",
    "example",
    "secret-key",
    "test-secret",
)


def normalize_async_database_url(database_url: str) -> str:
    """Normalize PostgreSQL connection URLs to use psycopg without altering explicit drivers."""
    if database_url.startswith("postgresql://"):
        return "postgresql+psycopg://" + database_url.removeprefix("postgresql://")
    if database_url.startswith("postgres://"):
        return "postgresql+psycopg://" + database_url.removeprefix("postgres://")
    return database_url


def configure_windows_event_loop_policy(database_url: str) -> None:
    """Use SelectorEventLoop on Windows when Psycopg async driver is configured."""
    if sys.platform == "win32" and "+psycopg" in database_url:
        policy_cls = getattr(asyncio, "WindowsSelectorEventLoopPolicy", None)
        if policy_cls is not None and not isinstance(
            asyncio.get_event_loop_policy(), policy_cls
        ):
            asyncio.set_event_loop_policy(policy_cls())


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
    enable_api_docs: bool | None = None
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
    auth_access_cookie_name: str = "cp_access"
    auth_refresh_cookie_name: str = "cp_refresh"
    auth_csrf_cookie_name: str = "cp_csrf"
    auth_cookie_secure: bool | None = None
    auth_cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    auth_allow_bearer_fallback: bool = False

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
    cors_allow_methods: list[str] = Field(
        default_factory=lambda: ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
    )
    cors_allow_headers: list[str] = Field(
        default_factory=lambda: ["Authorization", "Content-Type", "X-Request-ID", "X-CSRF-Token"]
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
        """Prevent placeholder, weak, or low-entropy secret keys in staging or production."""
        data = getattr(info, "data", {}) or {}
        app_env = data.get("app_env", "development")
        if app_env in {"staging", "production"}:
            lowered = value.lower()
            if any(marker in lowered for marker in _WEAK_SECRET_SUBSTRINGS):
                raise ValueError(
                    "SECRET_KEY must be set to a secure random value outside development"
                )
            if len(value.strip()) < 32 or len(set(value)) < 12:
                raise ValueError(
                    "SECRET_KEY must have sufficient length (>=32) and entropy (>=12 unique chars) "
                    "in staging or production"
                )
        return value

    @field_validator("trusted_proxy_ips")
    @classmethod
    def validate_trusted_proxy_ips(cls, entries: list[str]) -> list[str]:
        """Validate trusted proxy IPs and CIDR ranges at configuration load."""
        normalized: list[str] = []
        for raw in entries:
            candidate = raw.strip()
            if not candidate:
                continue
            try:
                net = ipaddress.ip_network(candidate, strict=False)
            except ValueError as exc:
                raise ValueError(f"Invalid TRUSTED_PROXY_IPS entry: {candidate!r}") from exc
            normalized.append(str(net))
        return normalized

    @model_validator(mode="after")
    def validate_production_cors(self) -> "Settings":
        """Disallow insecure wildcard CORS and weak cookie flags in staging/production."""
        if self.app_env in {"staging", "production"}:
            if "*" in self.cors_origins:
                raise ValueError("CORS_ORIGINS cannot contain '*' in staging or production")
            if "*" in self.cors_allow_methods or "*" in self.cors_allow_headers:
                raise ValueError(
                    "CORS methods and headers cannot use wildcard '*' in staging or production"
                )
            if self.auth_cookie_secure is False:
                raise ValueError(
                    "AUTH_COOKIE_SECURE cannot be false in staging or production"
                )
        if self.auth_cookie_samesite == "none" and not self.cookie_secure:
            raise ValueError("AUTH_COOKIE_SAMESITE='none' requires secure cookies")
        return self

    @property
    def cookie_secure(self) -> bool:
        """Set Secure cookie attribute in staging/production unless explicitly configured in dev."""
        if self.auth_cookie_secure is not None:
            return self.auth_cookie_secure
        return self.app_env in {"staging", "production"}

    @property
    def api_docs_enabled(self) -> bool:
        """Expose interactive OpenAPI docs in dev/test by default, disabled in staging/prod."""
        if self.enable_api_docs is not None:
            return self.enable_api_docs
        return self.app_env not in {"staging", "production"}

    @property
    def max_resume_size_bytes(self) -> int:
        """Maximum allowed resume upload size in bytes."""
        return self.max_resume_size_mb * 1024 * 1024

    @property
    def async_database_url(self) -> str:
        """Return an async-compatible SQLAlchemy URL, normalizing Render PostgreSQL URLs."""
        return normalize_async_database_url(self.database_url)

    @property
    def sync_database_url(self) -> str:
        """Return a synchronous SQLAlchemy URL compatible with Alembic if needed."""
        return self.async_database_url.replace("+asyncpg", "+psycopg")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
