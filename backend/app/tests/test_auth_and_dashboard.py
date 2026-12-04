"""Authentication, validation, and dashboard endpoint tests."""

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_register_login_me_refresh_and_dashboard_flow(client: AsyncClient) -> None:
    # 1. Register user
    reg_resp = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "ada@example.com",
            "password": "StrongPassword123!",
            "full_name": "Ada Lovelace",
        },
    )
    assert reg_resp.status_code == 201
    user_data = reg_resp.json()
    assert user_data["email"] == "ada@example.com"
    assert user_data["full_name"] == "Ada Lovelace"
    assert "hashed_password" not in user_data

    # 2. Duplicate registration rejected with 409
    dup_resp = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "ada@example.com",
            "password": "StrongPassword123!",
            "full_name": "Ada Lovelace",
        },
    )
    assert dup_resp.status_code == 409
    assert dup_resp.json()["error"]["code"] == "CONFLICT"

    # 3. Login sets HttpOnly access/refresh cookies + CSRF cookie without exposing JWTs in JSON
    login_resp = await client.post(
        "/api/v1/auth/login",
        json={"email": "ada@example.com", "password": "StrongPassword123!"},
    )
    assert login_resp.status_code == 200
    session_body = login_resp.json()
    assert session_body["authenticated"] is True
    assert session_body["token_type"] == "cookie"
    assert session_body["user"]["email"] == "ada@example.com"
    assert "access_token" not in session_body
    assert "refresh_token" not in session_body

    access_cookie = client.cookies.get("cp_access")
    refresh_cookie = client.cookies.get("cp_refresh")
    csrf_cookie = client.cookies.get("cp_csrf")
    assert access_cookie and refresh_cookie and csrf_cookie

    # 4. Access protected /me endpoint via cookie jar
    me_resp = await client.get("/api/v1/auth/me")
    assert me_resp.status_code == 200
    assert me_resp.json()["email"] == "ada@example.com"

    # 5. Access /dashboard/summary and verify activity audit trail
    dash_resp = await client.get("/api/v1/dashboard/summary")
    assert dash_resp.status_code == 200
    summary = dash_resp.json()
    assert summary["resumes_count"] == 0
    assert summary["job_matches_count"] == 0
    assert summary["applications_count"] == 0
    assert summary["pending_drafts_count"] == 0
    actions = [item["action"] for item in summary["recent_activity"]]
    assert "auth.register" in actions
    assert "auth.login" in actions

    # 6. Refresh endpoint rotates cookies cleanly with X-CSRF-Token and hides JWTs from JSON
    refresh_resp = await client.post(
        "/api/v1/auth/refresh",
        headers={"X-CSRF-Token": csrf_cookie},
    )
    assert refresh_resp.status_code == 200
    refresh_body = refresh_resp.json()
    assert refresh_body["authenticated"] is True
    assert "access_token" not in refresh_body
    assert "refresh_token" not in refresh_body

    # 7. Refresh JWT cookie cannot be used as cp_access cookie
    bad_use = await client.get(
        "/api/v1/auth/me",
        headers={"Cookie": f"cp_access={refresh_cookie}"},
    )
    assert bad_use.status_code == 401


@pytest.mark.asyncio
async def test_auth_validation_and_invalid_credentials(client: AsyncClient) -> None:
    bad_reg = await client.post(
        "/api/v1/auth/register",
        json={"email": "not-an-email", "password": "123", "full_name": "A"},
    )
    assert bad_reg.status_code == 422
    assert bad_reg.json()["error"]["code"] == "VALIDATION_ERROR"

    unauth = await client.get("/api/v1/auth/me")
    assert unauth.status_code == 401

    bad_login = await client.post(
        "/api/v1/auth/login",
        json={"email": "nobody@example.com", "password": "wrongpassword"},
    )
    assert bad_login.status_code == 401


async def _register_and_login(
    client: AsyncClient, email: str, password: str = "StrongPassword123!"
) -> dict[str, str]:
    reg = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password, "full_name": "Auth Security User"},
    )
    assert reg.status_code == 201
    client.cookies.clear()
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    )
    assert login.status_code == 200
    body = login.json()
    assert body["authenticated"] is True
    assert "access_token" not in body
    assert "refresh_token" not in body
    session_cookies = {
        "access": client.cookies.get("cp_access") or "",
        "refresh": client.cookies.get("cp_refresh") or "",
        "csrf": client.cookies.get("cp_csrf") or "",
    }
    assert all(session_cookies.values())
    return session_cookies


def _cookie_headers(cookies: dict[str, str], *, include_csrf: bool = True) -> dict[str, str]:
    header = (
        f"cp_access={cookies['access']}; "
        f"cp_refresh={cookies['refresh']}; "
        f"cp_csrf={cookies['csrf']}"
    )
    result = {"Cookie": header}
    if include_csrf:
        result["X-CSRF-Token"] = cookies["csrf"]
    return result


@pytest.mark.asyncio
async def test_login_tracks_hashed_jti_and_rotates_refresh_token(
    client: AsyncClient, db_session: object
) -> None:
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.core.security import decode_token, hash_token_jti
    from app.models.refresh_token import RefreshToken

    session = db_session
    assert isinstance(session, AsyncSession)

    cookies_1 = await _register_and_login(client, "rotate@example.com")
    jti_1 = str(decode_token(cookies_1["refresh"], expected_type="refresh")["jti"])
    hash_1 = hash_token_jti(jti_1)

    rows = list((await session.execute(select(RefreshToken))).scalars().all())
    assert len(rows) == 1
    assert rows[0].jti_hash == hash_1
    assert rows[0].jti_hash != jti_1
    assert rows[0].revoked_at is None
    family_id = rows[0].family_id

    # Valid refresh rotates token atomically within the same family
    refresh_resp = await client.post(
        "/api/v1/auth/refresh",
        headers={"X-CSRF-Token": cookies_1["csrf"]},
    )
    assert refresh_resp.status_code == 200
    rotated_refresh = client.cookies.get("cp_refresh") or ""
    assert rotated_refresh != cookies_1["refresh"]

    jti_2 = str(decode_token(rotated_refresh, expected_type="refresh")["jti"])
    hash_2 = hash_token_jti(jti_2)

    old_row = (
        await session.execute(select(RefreshToken).where(RefreshToken.jti_hash == hash_1))
    ).scalar_one()
    new_row = (
        await session.execute(select(RefreshToken).where(RefreshToken.jti_hash == hash_2))
    ).scalar_one()

    assert old_row.revoked_at is not None
    assert old_row.revoked_reason == "rotated"
    assert old_row.replaced_by_jti_hash == hash_2
    assert new_row.family_id == family_id
    assert new_row.revoked_at is None


@pytest.mark.asyncio
async def test_refresh_token_reuse_revokes_entire_family(
    client: AsyncClient, db_session: object
) -> None:
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.models.activity_log import ActivityLog
    from app.models.refresh_token import RefreshToken

    session = db_session
    assert isinstance(session, AsyncSession)

    cookies_1 = await _register_and_login(client, "reuse@example.com")
    assert (
        await client.post("/api/v1/auth/refresh", headers={"X-CSRF-Token": cookies_1["csrf"]})
    ).status_code == 200
    cookies_2_csrf = client.cookies.get("cp_csrf") or ""
    assert (
        await client.post("/api/v1/auth/refresh", headers={"X-CSRF-Token": cookies_2_csrf})
    ).status_code == 200
    cookies_3 = {
        "access": client.cookies.get("cp_access") or "",
        "refresh": client.cookies.get("cp_refresh") or "",
        "csrf": client.cookies.get("cp_csrf") or "",
    }

    # Replaying old cookies_1 triggers reuse detection, revokes family, and clears cookies
    client.cookies.clear()
    replay_resp = await client.post(
        "/api/v1/auth/refresh",
        headers=_cookie_headers(cookies_1),
    )
    assert replay_resp.status_code == 401
    assert replay_resp.json()["error"]["code"] == "AUTHENTICATION_ERROR"
    set_cookie_headers = replay_resp.headers.get_list("set-cookie")
    assert any("cp_access=" in hdr and "Max-Age=0" in hdr for hdr in set_cookie_headers)
    assert any("cp_refresh=" in hdr and "Max-Age=0" in hdr for hdr in set_cookie_headers)
    assert any("cp_csrf=" in hdr and "Max-Age=0" in hdr for hdr in set_cookie_headers)

    # Active latest token in the same family is now also revoked
    revoked_latest = await client.post(
        "/api/v1/auth/refresh",
        headers=_cookie_headers(cookies_3),
    )
    assert revoked_latest.status_code == 401

    all_rows = list((await session.execute(select(RefreshToken))).scalars().all())
    assert len(all_rows) == 3
    assert all(row.revoked_at is not None for row in all_rows)
    assert any(row.revoked_reason == "reuse_detected" for row in all_rows)

    reuse_logs = list(
        (
            await session.execute(
                select(ActivityLog).where(ActivityLog.action == "auth.refresh_reuse_detected")
            )
        )
        .scalars()
        .all()
    )
    assert len(reuse_logs) == 1
    assert cookies_1["refresh"] not in str(reuse_logs[0].details)


@pytest.mark.asyncio
async def test_logout_revokes_session_and_rejects_unauthorized_logout(
    client: AsyncClient,
) -> None:
    from datetime import timedelta

    from app.core.security import create_csrf_token, create_token

    # Unauthenticated logout rejected
    unauth = await client.post("/api/v1/auth/logout")
    assert unauth.status_code == 401

    # 1. Logout with cookies + X-CSRF-Token revokes the session and deletes cookies
    cookies_1 = await _register_and_login(client, "logout@example.com")
    logout_resp = await client.post(
        "/api/v1/auth/logout",
        headers={"X-CSRF-Token": cookies_1["csrf"]},
    )
    assert logout_resp.status_code == 200
    assert client.cookies.get("cp_access") is None
    assert client.cookies.get("cp_refresh") is None
    assert client.cookies.get("cp_csrf") is None

    # Refresh with previously captured cookie fails 401
    assert (
        await client.post("/api/v1/auth/refresh", headers=_cookie_headers(cookies_1))
    ).status_code == 401

    # 2. Logout works even when access cookie is expired if valid refresh cookie + CSRF are sent
    client.cookies.clear()
    assert (
        await client.post(
            "/api/v1/auth/login",
            json={"email": "logout@example.com", "password": "StrongPassword123!"},
        )
    ).status_code == 200
    cookies_2 = {
        "access": client.cookies.get("cp_access") or "",
        "refresh": client.cookies.get("cp_refresh") or "",
        "csrf": client.cookies.get("cp_csrf") or "",
    }
    expired_access = create_token(
        subject="00000000-0000-0000-0000-000000000001",
        token_type="access",
        expires_delta=timedelta(minutes=-5),
    )
    client.cookies.clear()
    expired_logout = await client.post(
        "/api/v1/auth/logout",
        headers={
            "Cookie": (
                f"cp_access={expired_access}; "
                f"cp_refresh={cookies_2['refresh']}; "
                f"cp_csrf={cookies_2['csrf']}"
            ),
            "X-CSRF-Token": cookies_2["csrf"],
        },
    )
    assert expired_logout.status_code == 200
    assert (
        await client.post("/api/v1/auth/refresh", headers=_cookie_headers(cookies_2))
    ).status_code == 401

    # 3. Access-cookie-only logout revokes all active sessions for the user
    client.cookies.clear()
    assert (
        await client.post(
            "/api/v1/auth/login",
            json={"email": "logout@example.com", "password": "StrongPassword123!"},
        )
    ).status_code == 200
    cookies_3 = {
        "access": client.cookies.get("cp_access") or "",
        "refresh": client.cookies.get("cp_refresh") or "",
        "csrf": client.cookies.get("cp_csrf") or "",
    }
    client.cookies.clear()
    access_only_logout = await client.post(
        "/api/v1/auth/logout",
        headers={
            "Cookie": f"cp_access={cookies_3['access']}; cp_csrf={cookies_3['csrf']}",
            "X-CSRF-Token": cookies_3["csrf"],
        },
    )
    assert access_only_logout.status_code == 200
    assert (
        await client.post("/api/v1/auth/refresh", headers=_cookie_headers(cookies_3))
    ).status_code == 401

    # 4. Cross-user refresh cookie revocation attempt rejected with 403
    client.cookies.clear()
    other_cookies = await _register_and_login(client, "other-logout@example.com")
    client.cookies.clear()
    assert (
        await client.post(
            "/api/v1/auth/login",
            json={"email": "logout@example.com", "password": "StrongPassword123!"},
        )
    ).status_code == 200
    cookies_4_refresh = client.cookies.get("cp_refresh") or ""
    client.cookies.clear()
    cross_logout = await client.post(
        "/api/v1/auth/logout",
        headers={
            "Cookie": (
                f"cp_access={other_cookies['access']}; "
                f"cp_refresh={cookies_4_refresh}; "
                f"cp_csrf={other_cookies['csrf']}"
            ),
            "X-CSRF-Token": other_cookies["csrf"],
        },
    )
    assert cross_logout.status_code == 403

    # Sanity check unused create_csrf_token signature not needed here
    assert callable(create_csrf_token)


@pytest.mark.asyncio
async def test_expired_tampered_and_untracked_refresh_tokens_rejected(
    client: AsyncClient,
) -> None:
    from datetime import timedelta
    from uuid import uuid4

    from app.core.security import create_csrf_token, create_token, issue_refresh_token

    cookies = await _register_and_login(client, "invalid-tok@example.com")
    me_resp = await client.get("/api/v1/auth/me")
    user_id = me_resp.json()["id"]
    family_id = str(uuid4())
    client.cookies.clear()

    # Expired refresh token
    expired_refresh = create_token(
        subject=user_id,
        token_type="refresh",
        expires_delta=timedelta(minutes=-1),
        extra_claims={"fid": family_id},
    )
    expired_csrf = create_csrf_token(user_id=user_id, family_id=family_id)
    expired_resp = await client.post(
        "/api/v1/auth/refresh",
        headers={
            "Cookie": f"cp_refresh={expired_refresh}; cp_csrf={expired_csrf}",
            "X-CSRF-Token": expired_csrf,
        },
    )
    assert expired_resp.status_code == 401
    assert any(
        "cp_refresh=" in hdr and "Max-Age=0" in hdr
        for hdr in expired_resp.headers.get_list("set-cookie")
    )

    # Tampered refresh token
    tampered_resp = await client.post(
        "/api/v1/auth/refresh",
        headers={
            "Cookie": f"cp_refresh={cookies['refresh']}tampered; cp_csrf={cookies['csrf']}",
            "X-CSRF-Token": cookies["csrf"],
        },
    )
    assert tampered_resp.status_code == 401

    # Validly signed refresh token that was never persisted in refresh_tokens
    untracked_refresh = issue_refresh_token(user_id, family_id=family_id).token
    untracked_resp = await client.post(
        "/api/v1/auth/refresh",
        headers={
            "Cookie": f"cp_refresh={untracked_refresh}; cp_csrf={expired_csrf}",
            "X-CSRF-Token": expired_csrf,
        },
    )
    assert untracked_resp.status_code == 401


@pytest.mark.asyncio
async def test_concurrent_refresh_requests_handled_safely(tmp_path: object) -> None:
    import asyncio
    import os
    from collections.abc import AsyncGenerator
    from pathlib import Path

    from httpx import ASGITransport
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    import app.models  # noqa: F401
    from app.database.base import Base
    from app.database.session import get_db
    from app.main import create_app

    configured_url = os.getenv("TEST_DATABASE_URL", "sqlite+aiosqlite:///:memory:")
    if configured_url.startswith("postgresql"):
        db_url = configured_url
        connect_args: dict[str, object] = {}
    else:
        db_file = Path(str(tmp_path)) / "concurrent_refresh.db"
        db_url = f"sqlite+aiosqlite:///{db_file}"
        connect_args = {"timeout": 15}

    engine = create_async_engine(db_url, echo=False, connect_args=connect_args)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(
        bind=engine, class_=AsyncSession, expire_on_commit=False, autoflush=False
    )
    test_app = create_app()

    async def override_get_db() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as session:
            try:
                yield session
            except Exception:
                await session.rollback()
                raise

    test_app.dependency_overrides[get_db] = override_get_db

    async with AsyncClient(
        transport=ASGITransport(app=test_app), base_url="http://testserver"
    ) as ac:
        cookies = await _register_and_login(ac, "concurrent@example.com")
        ac.cookies.clear()
        req_headers = _cookie_headers(cookies)
        resp_a, resp_b = await asyncio.gather(
            ac.post("/api/v1/auth/refresh", headers=req_headers),
            ac.post("/api/v1/auth/refresh", headers=req_headers),
        )

        # Regardless of race order, never allow both concurrent refreshes to succeed,
        # and verify the winning refresh token is not left unrevoked if reuse occurred.
        statuses = sorted([resp_a.status_code, resp_b.status_code])
        assert statuses == [200, 401]
        winner = resp_a if resp_a.status_code == 200 else resp_b
        winner_cookies = {
            "access": winner.cookies.get("cp_access") or "",
            "refresh": winner.cookies.get("cp_refresh") or "",
            "csrf": winner.cookies.get("cp_csrf") or "",
        }
        follow_up = await ac.post(
            "/api/v1/auth/refresh", headers=_cookie_headers(winner_cookies)
        )
        assert follow_up.status_code == 401

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest.mark.asyncio
async def test_refresh_token_constraints_and_user_cascade(db_session: object) -> None:
    from datetime import timedelta
    from uuid import uuid4

    from sqlalchemy import delete, select, text
    from sqlalchemy.exc import IntegrityError
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.core.security import hash_password, hash_token_jti
    from app.models.refresh_token import RefreshToken
    from app.models.user import User
    from app.utils import utc_now

    session = db_session
    assert isinstance(session, AsyncSession)
    dialect_name = session.bind.dialect.name if session.bind else "sqlite"
    if dialect_name == "sqlite":
        await session.execute(text("PRAGMA foreign_keys=ON"))

    user = User(
        email="cascade@example.com",
        hashed_password=hash_password("StrongPassword123!"),
        full_name="Cascade Test",
    )
    session.add(user)
    await session.flush()
    user_id = user.id

    shared_jti_hash = hash_token_jti(str(uuid4()))
    family_id = uuid4()
    expires_at = utc_now() + timedelta(days=7)

    session.add(
        RefreshToken(
            user_id=user_id,
            family_id=family_id,
            jti_hash=shared_jti_hash,
            expires_at=expires_at,
        )
    )
    await session.commit()

    # Duplicate jti_hash must fail unique constraint
    session.add(
        RefreshToken(
            user_id=user_id,
            family_id=family_id,
            jti_hash=shared_jti_hash,
            expires_at=expires_at,
        )
    )
    with pytest.raises(IntegrityError):
        await session.commit()
    await session.rollback()

    if dialect_name == "sqlite":
        await session.execute(text("PRAGMA foreign_keys=ON"))

    # Deleting user must cascade delete refresh_tokens at DB level
    await session.execute(delete(User).where(User.id == user_id))
    await session.commit()

    remaining = list(
        (await session.execute(select(RefreshToken).where(RefreshToken.user_id == user_id)))
        .scalars()
        .all()
    )
    assert remaining == []


def test_alembic_upgrade_and_downgrade_refresh_tokens_migration(tmp_path: object) -> None:
    import contextlib
    import io
    import sqlite3
    from pathlib import Path

    from alembic.config import Config

    from alembic import command

    backend_dir = Path(__file__).resolve().parents[2]
    db_file = Path(str(tmp_path)) / "alembic_migration.db"

    # Bootstrap pre-0003 schema (users table) on SQLite, since 0002 uses Postgres-only
    # ALTER TABLE ADD CONSTRAINT without SQLite batch mode, then test 0003 upgrade/downgrade.
    with sqlite3.connect(db_file) as conn:
        conn.execute(
            """
            CREATE TABLE users (
                id CHAR(32) NOT NULL PRIMARY KEY,
                email VARCHAR(320) NOT NULL UNIQUE,
                hashed_password VARCHAR(255) NOT NULL,
                full_name VARCHAR(200) NOT NULL,
                role VARCHAR(50) NOT NULL,
                is_active BOOLEAN NOT NULL,
                is_verified BOOLEAN NOT NULL,
                created_at DATETIME NOT NULL,
                updated_at DATETIME NOT NULL
            )
            """
        )

    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite+aiosqlite:///{db_file}")

    command.stamp(cfg, "0002_phase2_resume_rag")
    command.upgrade(cfg, "head")
    with sqlite3.connect(db_file) as conn:
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        indexes = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()
        }
    assert "refresh_tokens" in tables
    assert "ix_refresh_tokens_jti_hash" in indexes
    assert "ix_refresh_tokens_user_id_revoked_at" in indexes
    assert "ix_refresh_tokens_family_id" in indexes
    assert "ix_refresh_tokens_expires_at" in indexes

    command.downgrade(cfg, "0002_phase2_resume_rag")
    with sqlite3.connect(db_file) as conn:
        tables_after_down = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
    assert "refresh_tokens" not in tables_after_down

    command.upgrade(cfg, "head")
    with sqlite3.connect(db_file) as conn:
        tables_after_reup = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
    assert "refresh_tokens" in tables_after_reup

    # Also verify PostgreSQL offline DDL for 0003 upgrade & downgrade
    pg_up_buf = io.StringIO()
    pg_down_buf = io.StringIO()
    pg_cfg_up = Config(str(backend_dir / "alembic.ini"), stdout=pg_up_buf)
    pg_cfg_up.set_main_option("script_location", str(backend_dir / "alembic"))
    pg_cfg_up.set_main_option(
        "sqlalchemy.url", "postgresql+psycopg://user:pass@localhost:5432/careerpilot"
    )
    with contextlib.redirect_stdout(pg_up_buf):
        command.upgrade(pg_cfg_up, "0002_phase2_resume_rag:head", sql=True)
    up_sql = pg_up_buf.getvalue()
    assert "CREATE TABLE refresh_tokens" in up_sql
    assert "CREATE UNIQUE INDEX ix_refresh_tokens_jti_hash" in up_sql

    pg_cfg_down = Config(str(backend_dir / "alembic.ini"), stdout=pg_down_buf)
    pg_cfg_down.set_main_option("script_location", str(backend_dir / "alembic"))
    pg_cfg_down.set_main_option(
        "sqlalchemy.url", "postgresql+psycopg://user:pass@localhost:5432/careerpilot"
    )
    with contextlib.redirect_stdout(pg_down_buf):
        command.downgrade(pg_cfg_down, "head:0002_phase2_resume_rag", sql=True)
    down_sql = pg_down_buf.getvalue()
    assert "DROP TABLE refresh_tokens" in down_sql
