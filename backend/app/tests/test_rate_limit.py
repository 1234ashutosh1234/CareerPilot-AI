"""Tests for Redis-backed rate limiting and trusted proxy IP extraction."""

import asyncio
import io
import os
import time
import uuid

import pytest
from docx import Document
from httpx import AsyncClient
from redis.asyncio import Redis
from redis.exceptions import ConnectionError as RedisConnectionError
from starlette.requests import Request

from app.core.config import get_settings
from app.core.exceptions import RateLimitExceededError, ServiceUnavailableError
from app.core.rate_limit import (
    enforce_rate_limit,
    get_client_ip,
    set_rate_limit_redis_for_tests,
)


class _InMemoryEvalRedis:
    """Minimal async Redis test double supporting the rate-limit Lua script."""

    def __init__(self) -> None:
        self._counts: dict[str, tuple[int, float]] = {}

    async def eval(self, script: str, numkeys: int, key: str, window_seconds: int) -> list[int]:
        assert numkeys == 1
        assert "INCR" in script
        now = time.monotonic()
        entry = self._counts.get(key)
        if entry is None or entry[1] <= now:
            count = 1
            expires_at = now + float(window_seconds)
        else:
            count = entry[0] + 1
            expires_at = entry[1]
        self._counts[key] = (count, expires_at)
        ttl = max(1, int(round(expires_at - now)))
        return [count, ttl]


class _BrokenRedis:
    """Async Redis test double that always fails with a Redis connection error."""

    async def eval(self, script: str, numkeys: int, key: str, window_seconds: int) -> list[int]:
        raise RedisConnectionError("redis connection refused")


def _make_request(
    *,
    peer_host: str = "198.51.100.10",
    headers: list[tuple[bytes, bytes]] | None = None,
) -> Request:
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/auth/login",
        "headers": headers or [],
        "client": (peer_host, 54321),
        "scheme": "http",
        "server": ("testserver", 80),
    }
    return Request(scope)


def test_get_client_ip_ignores_spoofed_headers_from_untrusted_peer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TRUSTED_PROXY_IPS", '["10.0.0.0/8"]')
    get_settings.cache_clear()

    request = _make_request(
        peer_host="203.0.113.99",
        headers=[
            (b"x-forwarded-for", b"198.51.100.1"),
            (b"x-real-ip", b"198.51.100.2"),
        ],
    )
    assert get_client_ip(request, get_settings()) == "203.0.113.99"


def test_get_client_ip_extracts_rightmost_untrusted_hop_from_trusted_proxy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TRUSTED_PROXY_IPS", '["10.0.0.0/8", "127.0.0.1"]')
    get_settings.cache_clear()

    # Client spoofs 192.0.2.50 on the left; edge proxy appended real client 198.51.100.42
    # and internal hop 10.1.2.3 sits to its right.
    request = _make_request(
        peer_host="10.0.0.5",
        headers=[
            (b"x-forwarded-for", b"192.0.2.50, 198.51.100.42, 10.1.2.3"),
        ],
    )
    assert get_client_ip(request, get_settings()) == "198.51.100.42"


async def test_enforce_rate_limit_redis_failure_respects_fail_open_setting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("RATE_LIMIT_FAIL_OPEN", "true")
    get_settings.cache_clear()
    broken = _BrokenRedis()

    await enforce_rate_limit(
        bucket="auth.login",
        identifier="ip:203.0.113.10",
        max_requests=5,
        window_seconds=60,
        redis_client=broken,
    )

    monkeypatch.setenv("RATE_LIMIT_FAIL_OPEN", "false")
    get_settings.cache_clear()
    with pytest.raises(ServiceUnavailableError) as exc_info:
        await enforce_rate_limit(
            bucket="auth.login",
            identifier="ip:203.0.113.10",
            max_requests=5,
            window_seconds=60,
            redis_client=broken,
        )
    assert exc_info.value.status_code == 503
    assert exc_info.value.code == "SERVICE_UNAVAILABLE"


async def test_auth_login_register_refresh_rate_limits_return_429_with_retry_after(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("RATE_LIMIT_REGISTER_REQUESTS", "2")
    monkeypatch.setenv("RATE_LIMIT_REGISTER_WINDOW_SECONDS", "60")
    monkeypatch.setenv("RATE_LIMIT_LOGIN_REQUESTS", "2")
    monkeypatch.setenv("RATE_LIMIT_LOGIN_WINDOW_SECONDS", "60")
    monkeypatch.setenv("RATE_LIMIT_REFRESH_REQUESTS", "2")
    monkeypatch.setenv("RATE_LIMIT_REFRESH_WINDOW_SECONDS", "60")
    get_settings.cache_clear()
    set_rate_limit_redis_for_tests(_InMemoryEvalRedis())

    # Register: 2 allowed, 3rd returns 429
    reg_payload = {
        "email": "ratelimit1@example.com",
        "password": "StrongPassword123!",
        "full_name": "Rate Limit One",
    }
    res1 = await client.post("/api/v1/auth/register", json=reg_payload)
    assert res1.status_code == 201
    res2 = await client.post(
        "/api/v1/auth/register",
        json={**reg_payload, "email": "ratelimit2@example.com"},
    )
    assert res2.status_code == 201
    res3 = await client.post(
        "/api/v1/auth/register",
        json={**reg_payload, "email": "ratelimit3@example.com"},
    )
    assert res3.status_code == 429
    assert int(res3.headers["Retry-After"]) >= 1
    assert res3.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"

    # Login: spoofed X-Forwarded-For from untrusted test peer cannot bypass IP bucket
    login_1 = await client.post(
        "/api/v1/auth/login",
        json={"email": "ratelimit1@example.com", "password": "wrong-password"},
        headers={"X-Forwarded-For": "1.1.1.1"},
    )
    assert login_1.status_code == 401
    login_2 = await client.post(
        "/api/v1/auth/login",
        json={"email": "ratelimit1@example.com", "password": "StrongPassword123!"},
        headers={"X-Forwarded-For": "2.2.2.2"},
    )
    assert login_2.status_code == 200
    assert "access_token" not in login_2.json()
    csrf_token = client.cookies.get("cp_csrf")
    assert csrf_token

    login_3 = await client.post(
        "/api/v1/auth/login",
        json={"email": "ratelimit1@example.com", "password": "StrongPassword123!"},
        headers={"X-Forwarded-For": "3.3.3.3"},
    )
    assert login_3.status_code == 429
    assert int(login_3.headers["Retry-After"]) >= 1

    # Refresh: 2 allowed, 3rd returns 429 (cookies rotate cleanly)
    ref_1 = await client.post(
        "/api/v1/auth/refresh",
        headers={"X-CSRF-Token": csrf_token},
    )
    assert ref_1.status_code == 200
    csrf_token = client.cookies.get("cp_csrf") or csrf_token
    ref_2 = await client.post(
        "/api/v1/auth/refresh",
        headers={"X-CSRF-Token": csrf_token},
    )
    assert ref_2.status_code == 200
    csrf_token = client.cookies.get("cp_csrf") or csrf_token
    ref_3 = await client.post(
        "/api/v1/auth/refresh",
        headers={"X-CSRF-Token": csrf_token},
    )
    assert ref_3.status_code == 429
    assert int(ref_3.headers["Retry-After"]) >= 1


async def test_resume_upload_rate_limit_returns_429_with_retry_after(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("RATE_LIMIT_RESUME_UPLOAD_REQUESTS", "1")
    monkeypatch.setenv("RATE_LIMIT_RESUME_UPLOAD_WINDOW_SECONDS", "120")
    get_settings.cache_clear()
    set_rate_limit_redis_for_tests(_InMemoryEvalRedis())

    reg = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "uploadlimit@example.com",
            "password": "StrongPassword123!",
            "full_name": "Upload User",
        },
    )
    assert reg.status_code == 201
    login = await client.post(
        "/api/v1/auth/login",
        json={
            "email": "uploadlimit@example.com",
            "password": "StrongPassword123!",
        },
    )
    assert login.status_code == 200
    csrf_token = client.cookies.get("cp_csrf")
    assert csrf_token
    headers = {"X-CSRF-Token": csrf_token}

    buf = io.BytesIO()
    doc = Document()
    doc.add_paragraph("Senior Python Backend Engineer with FastAPI and PostgreSQL experience")
    doc.save(buf)
    docx_bytes = buf.getvalue()

    up_1 = await client.post(
        "/api/v1/resumes/upload",
        headers=headers,
        files={
            "file": (
                "resume.docx",
                docx_bytes,
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert up_1.status_code == 201

    up_2 = await client.post(
        "/api/v1/resumes/upload",
        headers=headers,
        files={
            "file": (
                "resume2.docx",
                docx_bytes,
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert up_2.status_code == 429
    assert int(up_2.headers["Retry-After"]) >= 1
    assert up_2.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"


async def test_real_redis_atomic_rate_limit_integration(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    test_redis_url = os.getenv("TEST_REDIS_URL")
    if not test_redis_url:
        pytest.skip("TEST_REDIS_URL not set")

    redis_client = Redis.from_url(test_redis_url, encoding="utf-8", decode_responses=True)
    bucket = f"test.atomic.{uuid.uuid4().hex}"
    identifier = "ip:198.51.100.77"
    key = f"rl:{bucket}:{identifier}"
    login_key = "rl:auth.login:ip:127.0.0.1"

    try:
        monkeypatch.setenv("REDIS_URL", test_redis_url)
        monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
        monkeypatch.setenv("RATE_LIMIT_LOGIN_REQUESTS", "3")
        monkeypatch.setenv("RATE_LIMIT_LOGIN_WINDOW_SECONDS", "30")
        get_settings.cache_clear()
        set_rate_limit_redis_for_tests(redis_client)

        async def _attempt() -> bool:
            try:
                await enforce_rate_limit(
                    bucket=bucket,
                    identifier=identifier,
                    max_requests=5,
                    window_seconds=30,
                    redis_client=redis_client,
                )
                return True
            except RateLimitExceededError:
                return False

        outcomes = await asyncio.gather(*[_attempt() for _ in range(10)])
        assert outcomes.count(True) == 5
        assert outcomes.count(False) == 5
        ttl = await redis_client.ttl(key)
        assert 1 <= ttl <= 30

        # Also exercise the FastAPI /auth/login endpoint against real Redis
        await redis_client.delete(login_key)
        for _ in range(3):
            resp = await client.post(
                "/api/v1/auth/login",
                json={"email": "missing@example.com", "password": "wrong-password"},
            )
            assert resp.status_code == 401
        blocked = await client.post(
            "/api/v1/auth/login",
            json={"email": "missing@example.com", "password": "wrong-password"},
        )
        assert blocked.status_code == 429
        assert int(blocked.headers["Retry-After"]) >= 1
    finally:
        await redis_client.delete(key, login_key)
        await redis_client.aclose()
        set_rate_limit_redis_for_tests(None)
