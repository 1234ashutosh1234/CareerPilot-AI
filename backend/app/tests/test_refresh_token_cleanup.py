"""Tests for safe refresh token retention cleanup and maintenance CLI."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import maintenance
from app.core.security import hash_password, hash_token_jti
from app.models.refresh_token import RefreshToken
from app.models.user import User
from app.repositories.refresh_token_repository import RefreshTokenRepository


async def _create_test_user(session: AsyncSession, email: str = "cleanup@example.com") -> User:
    user = User(
        email=email,
        hashed_password=hash_password("StrongPassword123!"),
        full_name="Cleanup User",
    )
    session.add(user)
    await session.flush()
    return user


async def _insert_token(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    family_id: uuid.UUID,
    expires_at: datetime,
    revoked_at: datetime | None = None,
    revoked_reason: str | None = None,
) -> RefreshToken:
    token = RefreshToken(
        user_id=user_id,
        family_id=family_id,
        jti_hash=hash_token_jti(str(uuid.uuid4())),
        expires_at=expires_at,
        revoked_at=revoked_at,
        revoked_reason=revoked_reason,
        created_at=expires_at - timedelta(days=7),
    )
    session.add(token)
    await session.flush()
    return token


async def test_cleanup_preserves_active_tokens_recent_records_and_active_family_history(
    db_session: AsyncSession,
) -> None:
    now = datetime.now(UTC)
    user = await _create_test_user(db_session)
    repo = RefreshTokenRepository(db_session)

    # 1. Active family with an old rotated ancestor (45d old) + current active token (+5d):
    # MUST keep BOTH so reuse detection still knows the entire family!
    active_family = uuid.uuid4()
    active_family_old_rotated = await _insert_token(
        db_session,
        user_id=user.id,
        family_id=active_family,
        expires_at=now - timedelta(days=45),
        revoked_at=now - timedelta(days=50),
        revoked_reason="rotated",
    )
    active_family_current = await _insert_token(
        db_session,
        user_id=user.id,
        family_id=active_family,
        expires_at=now + timedelta(days=5),
    )

    # 2. Inactive family inside retention window (expired 10d ago, revoked 12d ago, retention=30d):
    # MUST keep for forensic / reuse grace window.
    recent_family = uuid.uuid4()
    recent_revoked = await _insert_token(
        db_session,
        user_id=user.id,
        family_id=recent_family,
        expires_at=now - timedelta(days=10),
        revoked_at=now - timedelta(days=12),
        revoked_reason="logout",
    )

    # 3. Inactive family expired 45d ago, never revoked: MUST delete.
    stale_expired_family = uuid.uuid4()
    stale_expired = await _insert_token(
        db_session,
        user_id=user.id,
        family_id=stale_expired_family,
        expires_at=now - timedelta(days=45),
    )

    # 4. Inactive family revoked 40d ago and expired 35d ago: MUST delete.
    stale_revoked_family = uuid.uuid4()
    stale_revoked_1 = await _insert_token(
        db_session,
        user_id=user.id,
        family_id=stale_revoked_family,
        expires_at=now - timedelta(days=40),
        revoked_at=now - timedelta(days=44),
        revoked_reason="rotated",
    )
    stale_revoked_2 = await _insert_token(
        db_session,
        user_id=user.id,
        family_id=stale_revoked_family,
        expires_at=now - timedelta(days=35),
        revoked_at=now - timedelta(days=36),
        revoked_reason="reuse_detected",
    )

    # 5. Recently revoked token whose expires_at is older than retention cutoff:
    # MUST keep until revoked_at < cutoff as well.
    recently_revoked_family = uuid.uuid4()
    recently_revoked = await _insert_token(
        db_session,
        user_id=user.id,
        family_id=recently_revoked_family,
        expires_at=now - timedelta(days=40),
        revoked_at=now - timedelta(days=5),
        revoked_reason="logout",
    )
    await db_session.commit()

    dry_count = await repo.delete_expired_and_revoked(
        now=now,
        retention_days=30,
        batch_size=2,
        dry_run=True,
    )
    assert dry_count == 3

    # Test batch_size=2 deletes all 3 across two batches safely
    deleted = await repo.delete_expired_and_revoked(
        now=now,
        retention_days=30,
        batch_size=2,
        dry_run=False,
    )
    assert deleted == 3
    await db_session.commit()

    remaining_ids = set(
        (await db_session.execute(select(RefreshToken.id))).scalars().all()
    )
    assert remaining_ids == {
        active_family_old_rotated.id,
        active_family_current.id,
        recent_revoked.id,
        recently_revoked.id,
    }
    assert stale_expired.id not in remaining_ids
    assert stale_revoked_1.id not in remaining_ids
    assert stale_revoked_2.id not in remaining_ids


async def test_maintenance_cli_cleanup_respects_dry_run_and_retention_override(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    now = datetime.now(UTC)
    user = await _create_test_user(db_session, email="cli-cleanup@example.com")
    stale_family = uuid.uuid4()
    await _insert_token(
        db_session,
        user_id=user.id,
        family_id=stale_family,
        expires_at=now - timedelta(days=20),
        revoked_at=now - timedelta(days=20),
        revoked_reason="logout",
    )
    await db_session.commit()

    # Reuse the test session's engine for the maintenance helper & CLI
    test_factory = async_sessionmaker(
        bind=db_session.bind,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )
    monkeypatch.setattr(maintenance, "async_session_factory", test_factory)

    class _DummyEngine:
        async def dispose(self) -> None:
            return None

    monkeypatch.setattr(maintenance, "engine", _DummyEngine())

    dry_deleted = await maintenance.cleanup_refresh_tokens(
        retention_days=14,
        batch_size=50,
        dry_run=True,
    )
    assert dry_deleted == 1

    # Verify CLI subcommand performs actual cleanup when --dry-run is omitted
    exit_code = await maintenance._run_cli(
        ["cleanup-refresh-tokens", "--retention-days", "14", "--batch-size", "50"]
    )
    assert exit_code == 0
    captured = capsys.readouterr()
    assert "refresh_token_cleanup deleted=1" in captured.out

    remaining = (await db_session.execute(select(RefreshToken))).scalars().all()
    assert remaining == []
