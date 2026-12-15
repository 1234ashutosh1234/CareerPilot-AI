"""Dedicated security tests for HttpOnly cookies, signed CSRF, and Origin protection."""

from datetime import timedelta
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError

from app.core.config import Settings, get_settings
from app.core.security import create_access_token, create_csrf_token, create_token
from app.main import create_app


def _find_set_cookie(headers: list[str], name: str) -> str:
    prefix = f"{name}="
    for header in headers:
        if header.startswith(prefix):
            return header
    raise AssertionError(f"Set-Cookie header for {name!r} not found in {headers!r}")


async def test_cookie_attributes_in_development_and_production(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await client.post(
        "/api/v1/auth/register",
        json={
            "email": "cookieattrs@example.com",
            "password": "StrongPassword123!",
            "full_name": "Cookie Attrs",
        },
    )

    # 1. Development HTTP defaults: HttpOnly on access/refresh, non-HttpOnly CSRF,
    # host-only (no Domain=), distinct Paths, SameSite=lax, Secure omitted in dev HTTP
    dev_login = await client.post(
        "/api/v1/auth/login",
        json={"email": "cookieattrs@example.com", "password": "StrongPassword123!"},
    )
    assert dev_login.status_code == 200
    body = dev_login.json()
    assert body["authenticated"] is True
    assert "access_token" not in body
    assert "refresh_token" not in body

    dev_cookies = dev_login.headers.get_list("set-cookie")
    dev_access = _find_set_cookie(dev_cookies, "cp_access")
    dev_refresh = _find_set_cookie(dev_cookies, "cp_refresh")
    dev_csrf = _find_set_cookie(dev_cookies, "cp_csrf")

    assert "HttpOnly" in dev_access
    assert "Path=/api/v1" in dev_access
    assert "samesite=lax" in dev_access.lower()
    assert "Domain=" not in dev_access
    assert "; Secure" not in dev_access

    assert "HttpOnly" in dev_refresh
    assert "Path=/api/v1/auth" in dev_refresh
    assert "samesite=lax" in dev_refresh.lower()
    assert "Domain=" not in dev_refresh
    assert "; Secure" not in dev_refresh

    assert "HttpOnly" not in dev_csrf
    assert "Path=/" in dev_csrf
    assert "samesite=lax" in dev_csrf.lower()
    assert "Domain=" not in dev_csrf
    assert "; Secure" not in dev_csrf

    # 2. Production cookie config validation: rejects AUTH_COOKIE_SECURE=false and enforces Secure
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            app_env="production",
            secret_key="9fK2mP7qW4zX8vL3nB6cR1tY5hJ0dG4sA9eU2iO7pM",
            auth_cookie_secure=False,
        )

    monkeypatch.setitem(Settings.model_config, "env_file", None)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("SECRET_KEY", "9fK2mP7qW4zX8vL3nB6cR1tY5hJ0dG4sA9eU2iO7pM")
    monkeypatch.setenv("CORS_ORIGINS", '["https://app.careerpilot.example"]')
    monkeypatch.setenv(
        "CORS_ALLOW_METHODS",
        '["GET","POST","PUT","PATCH","DELETE","OPTIONS"]',
    )
    monkeypatch.setenv(
        "CORS_ALLOW_HEADERS",
        '["Authorization","Content-Type","X-Request-ID","X-CSRF-Token"]',
    )
    monkeypatch.setenv("AUTH_COOKIE_SAMESITE", "lax")
    monkeypatch.delenv("AUTH_COOKIE_SECURE", raising=False)
    monkeypatch.delenv("ENABLE_API_DOCS", raising=False)
    get_settings.cache_clear()
    try:
        prod_settings = get_settings()
        assert prod_settings.cookie_secure is True
        assert prod_settings.auth_cookie_samesite == "lax"

        prod_app = create_app()
        # Reuse the active client's overridden DB dependency so login hits the test DB
        from app.database.session import get_db

        prod_app.dependency_overrides[get_db] = client._transport.app.dependency_overrides[get_db]  # type: ignore[attr-defined]
        async with AsyncClient(
            transport=ASGITransport(app=prod_app),
            base_url="https://app.careerpilot.example",
        ) as prod_client:
            prod_login = await prod_client.post(
                "/api/v1/auth/login",
                json={"email": "cookieattrs@example.com", "password": "StrongPassword123!"},
                headers={"Origin": "https://app.careerpilot.example"},
            )
            assert prod_login.status_code == 200
            prod_cookies = prod_login.headers.get_list("set-cookie")
            for cookie_name in ("cp_access", "cp_refresh", "cp_csrf"):
                hdr = _find_set_cookie(prod_cookies, cookie_name)
                assert "; Secure" in hdr
                assert "Domain=" not in hdr
                assert "samesite=lax" in hdr.lower()
    finally:
        get_settings.cache_clear()


async def test_csrf_and_origin_enforcement_on_all_state_changing_methods(
    client: AsyncClient,
) -> None:
    await client.post(
        "/api/v1/auth/register",
        json={
            "email": "csrfuser@example.com",
            "password": "StrongPassword123!",
            "full_name": "CSRF User",
        },
    )
    login_resp = await client.post(
        "/api/v1/auth/login",
        json={"email": "csrfuser@example.com", "password": "StrongPassword123!"},
    )
    assert login_resp.status_code == 200
    csrf_a = client.cookies.get("cp_csrf") or ""
    assert csrf_a

    # 1. Missing X-CSRF-Token rejected with 403 on POST, PUT, DELETE
    assert (
        await client.put("/api/v1/profile", json={"headline": "No CSRF"})
    ).status_code == 403
    assert (
        await client.post("/api/v1/resumes/search", json={"query": "python"})
    ).status_code == 403
    assert (
        await client.delete(f"/api/v1/resumes/{uuid4()}")
    ).status_code == 403
    assert (await client.post("/api/v1/auth/refresh")).status_code == 403
    assert (await client.post("/api/v1/auth/logout")).status_code == 403

    # 2. Mismatched X-CSRF-Token rejected with 403
    mismatch = await client.put(
        "/api/v1/profile",
        json={"headline": "Wrong CSRF"},
        headers={"X-CSRF-Token": f"{csrf_a}tampered"},
    )
    assert mismatch.status_code == 403

    # 3. Forged / attacker-planted cp_csrf matching header (fails session HMAC binding) -> 403
    forged_csrf = "forgednonce." + ("a" * 64)
    access_cookie = client.cookies.get("cp_access") or ""
    forged = await client.put(
        "/api/v1/profile",
        json={"headline": "Forged CSRF"},
        headers={
            "Cookie": f"cp_access={access_cookie}; cp_csrf={forged_csrf}",
            "X-CSRF-Token": forged_csrf,
        },
    )
    assert forged.status_code == 403

    # 4. Valid CSRF from another user's session rejected with 403
    other_reg = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "csrfother@example.com",
            "password": "StrongPassword123!",
            "full_name": "Other CSRF",
        },
    )
    assert other_reg.status_code == 201
    client.cookies.clear()
    await client.post(
        "/api/v1/auth/login",
        json={"email": "csrfother@example.com", "password": "StrongPassword123!"},
    )
    csrf_other = client.cookies.get("cp_csrf") or ""
    cross_session = await client.put(
        "/api/v1/profile",
        json={"headline": "Borrowed CSRF"},
        headers={
            "Cookie": f"cp_access={access_cookie}; cp_csrf={csrf_other}",
            "X-CSRF-Token": csrf_other,
        },
    )
    assert cross_session.status_code == 403

    # 5. Untrusted Origin, Origin: null, untrusted Referer, Sec-Fetch-Site: cross-site -> 403
    for bad_headers in (
        {"X-CSRF-Token": csrf_a, "Origin": "https://evil.example"},
        {"X-CSRF-Token": csrf_a, "Origin": "null"},
        {"X-CSRF-Token": csrf_a, "Referer": "https://evil.example/attack.html"},
        {"X-CSRF-Token": csrf_a, "Sec-Fetch-Site": "cross-site"},
    ):
        resp = await client.put(
            "/api/v1/profile",
            json={"headline": "Cross Origin"},
            headers={
                "Cookie": f"cp_access={access_cookie}; cp_csrf={csrf_a}",
                **bad_headers,
            },
        )
        assert resp.status_code == 403

    # 6. Trusted CORS origin + valid session-bound CSRF succeeds
    ok_resp = await client.put(
        "/api/v1/profile",
        json={"headline": "Legitimate Origin"},
        headers={
            "Cookie": f"cp_access={access_cookie}; cp_csrf={csrf_a}",
            "X-CSRF-Token": csrf_a,
            "Origin": "http://localhost:5173",
        },
    )
    assert ok_resp.status_code == 200
    assert ok_resp.json()["headline"] == "Legitimate Origin"


async def test_expired_access_cookie_with_valid_csrf_returns_401_and_legacy_tokens_fail_safely(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await client.post(
        "/api/v1/auth/register",
        json={
            "email": "migrationuser@example.com",
            "password": "StrongPassword123!",
            "full_name": "Migration User",
        },
    )
    login_resp = await client.post(
        "/api/v1/auth/login",
        json={"email": "migrationuser@example.com", "password": "StrongPassword123!"},
    )
    user_id = login_resp.json()["user"]["id"]
    client.cookies.clear()

    # 1. Expired cp_access cookie + valid CSRF must return 401 (triggers refresh), not 403
    fid = str(uuid4())
    expired_access = create_token(
        subject=user_id,
        token_type="access",
        expires_delta=timedelta(minutes=-5),
        extra_claims={"role": "candidate", "fid": fid},
    )
    bound_csrf = create_csrf_token(user_id=user_id, family_id=fid)
    expired_resp = await client.put(
        "/api/v1/profile",
        json={"headline": "Expired Session"},
        headers={
            "Cookie": f"cp_access={expired_access}; cp_csrf={bound_csrf}",
            "X-CSRF-Token": bound_csrf,
        },
    )
    assert expired_resp.status_code == 401

    # 2. Old legacy Bearer tokens rejected when AUTH_ALLOW_BEARER_FALLBACK=false (cookie-only)
    legacy_bearer = create_access_token(user_id, role="candidate")
    legacy_resp = await client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {legacy_bearer}"},
    )
    assert legacy_resp.status_code == 401

    # 3. Old cookie missing fid rejected cleanly with 401 so user can log in again
    legacy_cookie_resp = await client.get(
        "/api/v1/auth/me",
        headers={"Cookie": f"cp_access={legacy_bearer}"},
    )
    assert legacy_cookie_resp.status_code == 401

    # 4. User can log in again cleanly even if stale/corrupted cookies sit in browser
    relogin = await client.post(
        "/api/v1/auth/login",
        json={"email": "migrationuser@example.com", "password": "StrongPassword123!"},
        headers={"Cookie": "cp_access=corrupted; cp_refresh=corrupted; cp_csrf=corrupted"},
    )
    assert relogin.status_code == 200
    assert (await client.get("/api/v1/auth/me")).status_code == 200

    # 5. If AUTH_ALLOW_BEARER_FALLBACK=true is enabled during staggered deploy, Bearer-only works,
    # BUT sending auth cookies alongside Bearer NEVER bypasses CSRF enforcement!
    monkeypatch.setenv("AUTH_ALLOW_BEARER_FALLBACK", "true")
    get_settings.cache_clear()
    client.cookies.clear()
    bearer_ok = await client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {legacy_bearer}"},
    )
    assert bearer_ok.status_code == 200

    fresh_cookie = relogin.cookies.get("cp_access") or ""
    csrf_bypass_attempt = await client.put(
        "/api/v1/profile",
        json={"headline": "Bypass Attempt"},
        headers={
            "Authorization": f"Bearer {legacy_bearer}",
            "Cookie": f"cp_access={fresh_cookie}",
        },
    )
    assert csrf_bypass_attempt.status_code == 403
