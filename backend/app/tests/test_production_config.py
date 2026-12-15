"""Tests for production configuration hardening, docs hiding, CORS, and Windows Psycopg loop."""

import asyncio
import sys

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError

from app.core.config import Settings, configure_windows_event_loop_policy, get_settings
from app.main import create_app

_STRONG_PROD_SECRET = "9fK2mP7qW4zX8vL3nB6cR1tY5hJ0dG4sA9eU2iO7pM"


def test_secret_key_validation_rejects_placeholders_and_low_entropy_in_production(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for env_var in (
        "SECRET_KEY",
        "AUTH_COOKIE_SECURE",
        "ENABLE_API_DOCS",
        "CORS_ORIGINS",
        "CORS_ALLOW_METHODS",
        "CORS_ALLOW_HEADERS",
    ):
        monkeypatch.delenv(env_var, raising=False)

    # Development allows default secret
    dev_settings = Settings(_env_file=None, app_env="development")
    assert "dev-only-insecure" in dev_settings.secret_key

    # Production rejects placeholders
    for bad_secret in (
        "dev-only-insecure-secret-key-change-before-production-0000",
        "replace-with-secure-random-64-char-secret-key",
        "changeme-please-this-is-at-least-32-characters-long",
        "my-example-secret-value-long-enough-to-pass-len",
        "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "abababababababababababababababababababab",
    ):
        with pytest.raises(ValidationError):
            Settings(_env_file=None, app_env="production", secret_key=bad_secret)
        with pytest.raises(ValidationError):
            Settings(_env_file=None, app_env="staging", secret_key=bad_secret)

    # Strong high-entropy secret succeeds
    prod_settings = Settings(_env_file=None, app_env="production", secret_key=_STRONG_PROD_SECRET)
    assert prod_settings.secret_key == _STRONG_PROD_SECRET
    assert prod_settings.api_docs_enabled is False


def test_trusted_proxy_validation_and_production_cors_restrictions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("AUTH_COOKIE_SECURE", raising=False)

    with pytest.raises(ValidationError):
        Settings(_env_file=None, trusted_proxy_ips=["not-an-ip-or-cidr"])

    parsed = Settings(_env_file=None, trusted_proxy_ips=["127.0.0.1", "10.0.0.5/8"])
    assert parsed.trusted_proxy_ips == ["127.0.0.1/32", "10.0.0.0/8"]

    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            app_env="production",
            secret_key=_STRONG_PROD_SECRET,
            cors_origins=["*"],
        )

    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            app_env="production",
            secret_key=_STRONG_PROD_SECRET,
            cors_allow_methods=["*"],
        )

    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            app_env="production",
            secret_key=_STRONG_PROD_SECRET,
            cors_allow_headers=["*"],
        )


async def test_swagger_redoc_and_openapi_disabled_in_production(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("SECRET_KEY", _STRONG_PROD_SECRET)
    monkeypatch.setenv("CORS_ORIGINS", '["https://app.careerpilot.example"]')
    monkeypatch.setenv(
        "CORS_ALLOW_METHODS",
        '["GET","POST","PUT","PATCH","DELETE","OPTIONS"]',
    )
    monkeypatch.setenv(
        "CORS_ALLOW_HEADERS",
        '["Authorization","Content-Type","X-Request-ID","X-CSRF-Token"]',
    )
    monkeypatch.delenv("AUTH_COOKIE_SECURE", raising=False)
    monkeypatch.delenv("ENABLE_API_DOCS", raising=False)
    get_settings.cache_clear()

    try:
        prod_app = create_app()
        async with AsyncClient(
            transport=ASGITransport(app=prod_app),
            base_url="http://testserver",
        ) as ac:
            assert (await ac.get("/docs")).status_code == 404
            assert (await ac.get("/redoc")).status_code == 404
            assert (await ac.get("/api/v1/openapi.json")).status_code == 404
            root = await ac.get("/")
            assert root.status_code == 200
            assert "docs" not in root.json()

            preflight = await ac.options(
                "/api/v1/auth/login",
                headers={
                    "Origin": "https://app.careerpilot.example",
                    "Access-Control-Request-Method": "POST",
                    "Access-Control-Request-Headers": "Authorization, Content-Type",
                },
            )
            assert preflight.status_code == 200
            assert (
                preflight.headers["access-control-allow-origin"]
                == "https://app.careerpilot.example"
            )
            assert "*" not in preflight.headers.get("access-control-allow-methods", "")
            assert "Authorization" in preflight.headers.get("access-control-allow-headers", "")
    finally:
        get_settings.cache_clear()


async def test_enable_api_docs_override_in_staging(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    monkeypatch.setenv("APP_ENV", "staging")
    monkeypatch.setenv("SECRET_KEY", _STRONG_PROD_SECRET)
    monkeypatch.setenv("ENABLE_API_DOCS", "true")
    monkeypatch.setenv("CORS_ORIGINS", '["https://staging.careerpilot.example"]')
    monkeypatch.setenv(
        "CORS_ALLOW_METHODS",
        '["GET","POST","PUT","PATCH","DELETE","OPTIONS"]',
    )
    monkeypatch.setenv(
        "CORS_ALLOW_HEADERS",
        '["Authorization","Content-Type","X-Request-ID","X-CSRF-Token"]',
    )
    monkeypatch.delenv("AUTH_COOKIE_SECURE", raising=False)
    get_settings.cache_clear()

    try:
        staging_app = create_app()
        async with AsyncClient(
            transport=ASGITransport(app=staging_app),
            base_url="http://testserver",
        ) as ac:
            assert (await ac.get("/docs")).status_code == 200
            assert (await ac.get("/api/v1/openapi.json")).status_code == 200
    finally:
        get_settings.cache_clear()


def test_configure_windows_event_loop_policy(monkeypatch: pytest.MonkeyPatch) -> None:
    class _FakeSelectorPolicy:
        pass

    recorded: list[object] = []
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(
        asyncio,
        "WindowsSelectorEventLoopPolicy",
        _FakeSelectorPolicy,
        raising=False,
    )
    monkeypatch.setattr(asyncio, "get_event_loop_policy", lambda: object())
    monkeypatch.setattr(asyncio, "set_event_loop_policy", lambda p: recorded.append(p))

    configure_windows_event_loop_policy("postgresql+psycopg://user:pass@localhost:5432/db")
    assert len(recorded) == 1
    assert isinstance(recorded[0], _FakeSelectorPolicy)

    # Non-psycopg URL does not alter policy
    recorded.clear()
    configure_windows_event_loop_policy("sqlite+aiosqlite:///:memory:")
    assert recorded == []


def test_async_database_url_normalization() -> None:
    assert (
        Settings(
            _env_file=None,
            database_url="postgresql://user:pass@dpg-123.singapore-postgres.render.com:5432/careerpilot",
        ).async_database_url
        == "postgresql+psycopg://user:pass@dpg-123.singapore-postgres.render.com:5432/careerpilot"
    )
    assert (
        Settings(
            _env_file=None,
            database_url="postgres://user:pass@host:5432/careerpilot?sslmode=require",
        ).async_database_url
        == "postgresql+psycopg://user:pass@host:5432/careerpilot?sslmode=require"
    )
    assert (
        Settings(
            _env_file=None,
            database_url="postgresql+psycopg://user:pass@localhost:5432/careerpilot",
        ).async_database_url
        == "postgresql+psycopg://user:pass@localhost:5432/careerpilot"
    )
    assert (
        Settings(
            _env_file=None,
            database_url="postgresql+asyncpg://user:pass@localhost:5432/careerpilot",
        ).async_database_url
        == "postgresql+asyncpg://user:pass@localhost:5432/careerpilot"
    )
    assert (
        Settings(_env_file=None, database_url="sqlite+aiosqlite:///:memory:").async_database_url
        == "sqlite+aiosqlite:///:memory:"
    )
    assert (
        Settings(_env_file=None, database_url="sqlite:///./local.db").async_database_url
        == "sqlite:///./local.db"
    )
    # Only the scheme prefix is normalized; credentials/query containing postgres:// stay intact.
    assert (
        Settings(
            _env_file=None,
            database_url="postgresql://user:postgres://pass@host:5432/db",
        ).async_database_url
        == "postgresql+psycopg://user:postgres://pass@host:5432/db"
    )
