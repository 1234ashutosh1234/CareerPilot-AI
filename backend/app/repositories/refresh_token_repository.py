"""Repository for server-side refresh token tracking, rotation, and revocation."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.refresh_token import RefreshToken


class RefreshTokenRepository:
    """Database persistence for hashed-JTI refresh tokens and token families."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(
        self,
        *,
        user_id: UUID,
        family_id: UUID,
        jti_hash: str,
        expires_at: datetime,
        ip_address: str | None = None,
    ) -> RefreshToken:
        """Persist a newly issued refresh token record."""
        record = RefreshToken(
            user_id=user_id,
            family_id=family_id,
            jti_hash=jti_hash,
            expires_at=expires_at,
            ip_address=ip_address,
        )
        self._session.add(record)
        await self._session.flush()
        return record

    async def get_by_jti_hash(self, jti_hash: str) -> RefreshToken | None:
        """Fetch a tracked refresh token record by its hashed JTI."""
        stmt = (
            select(RefreshToken)
            .where(RefreshToken.jti_hash == jti_hash)
            .execution_options(populate_existing=True)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def mark_rotated_if_active(
        self,
        *,
        jti_hash: str,
        replaced_by_jti_hash: str,
        now: datetime,
    ) -> RefreshToken | None:
        """Atomically mark an active, unexpired refresh token as rotated."""
        stmt = (
            update(RefreshToken)
            .where(
                RefreshToken.jti_hash == jti_hash,
                RefreshToken.revoked_at.is_(None),
                RefreshToken.expires_at > now,
            )
            .values(
                revoked_at=now,
                revoked_reason="rotated",
                replaced_by_jti_hash=replaced_by_jti_hash,
            )
            .returning(RefreshToken)
            .execution_options(synchronize_session=False, populate_existing=True)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def revoke_family(
        self,
        *,
        family_id: UUID,
        reason: str,
        now: datetime,
    ) -> int:
        """Revoke all active tokens belonging to a token family."""
        stmt = (
            update(RefreshToken)
            .where(
                RefreshToken.family_id == family_id,
                RefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=now, revoked_reason=reason)
            .execution_options(synchronize_session=False)
        )
        result = await self._session.execute(stmt)
        return int(getattr(result, "rowcount", 0) or 0)

    async def revoke_all_for_user(
        self,
        *,
        user_id: UUID,
        reason: str,
        now: datetime,
    ) -> int:
        """Revoke all active refresh tokens owned by a user."""
        stmt = (
            update(RefreshToken)
            .where(
                RefreshToken.user_id == user_id,
                RefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=now, revoked_reason=reason)
            .execution_options(synchronize_session=False)
        )
        result = await self._session.execute(stmt)
        return int(getattr(result, "rowcount", 0) or 0)
