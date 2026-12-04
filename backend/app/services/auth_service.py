"""Authentication and dashboard business services."""

from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import AuthenticationError, AuthorizationError, ConflictError
from app.core.security import (
    create_access_token,
    create_csrf_token,
    decode_token,
    hash_password,
    hash_token_jti,
    issue_refresh_token,
    verify_password,
)
from app.models.user import User
from app.repositories.refresh_token_repository import RefreshTokenRepository
from app.repositories.user_repository import UserRepository
from app.schemas.auth import (
    ActivityItemResponse,
    AuthSessionResponse,
    DashboardSummaryResponse,
    LoginRequest,
    RegisterRequest,
    UserResponse,
)
from app.utils import utc_now


@dataclass(frozen=True)
class IssuedAuthSession:
    """Internal issued session credentials bound to cookies by the HTTP layer."""

    access_token: str
    refresh_token: str
    csrf_token: str
    session: AuthSessionResponse


class AuthService:
    """Handles user registration, login, token refresh, logout, and dashboard summary."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._repo = UserRepository(session)
        self._refresh_tokens = RefreshTokenRepository(session)

    async def register(self, payload: RegisterRequest, *, ip_address: str | None = None) -> User:
        """Register a new candidate account and initialize their profile."""
        existing = await self._repo.get_by_email(payload.email)
        if existing is not None:
            raise ConflictError("An account with this email already exists")

        user = await self._repo.create_user_with_profile(
            email=payload.email,
            hashed_password=hash_password(payload.password),
            full_name=payload.full_name,
        )
        await self._repo.log_activity(
            user_id=user.id,
            action="auth.register",
            entity_type="user",
            entity_id=str(user.id),
            ip_address=ip_address,
        )
        await self._session.commit()
        await self._session.refresh(user)
        return user

    async def login(
        self, payload: LoginRequest, *, ip_address: str | None = None
    ) -> IssuedAuthSession:
        """Authenticate a user by email and password and issue tracked JWT cookies."""
        user = await self._repo.get_by_email(payload.email)
        if user is None or not verify_password(payload.password, user.hashed_password):
            raise AuthenticationError("Incorrect email or password")
        if not user.is_active:
            raise AuthorizationError("User account is inactive")

        family_id = uuid4()
        issued_refresh = issue_refresh_token(str(user.id), family_id=str(family_id))
        await self._refresh_tokens.create(
            user_id=user.id,
            family_id=family_id,
            jti_hash=hash_token_jti(issued_refresh.jti),
            expires_at=issued_refresh.expires_at,
            ip_address=ip_address,
        )
        await self._repo.log_activity(
            user_id=user.id,
            action="auth.login",
            entity_type="user",
            entity_id=str(user.id),
            ip_address=ip_address,
        )
        await self._session.commit()
        return self._build_issued_session(
            user,
            refresh_token=issued_refresh.token,
            family_id=str(family_id),
        )

    async def refresh_tokens(
        self, refresh_token: str, *, ip_address: str | None = None
    ) -> IssuedAuthSession:
        """Atomically rotate a tracked refresh token and revoke the family on reuse."""
        payload = decode_token(refresh_token, expected_type="refresh")
        try:
            user_id = UUID(str(payload["sub"]))
        except ValueError as exc:
            raise AuthenticationError("Invalid token subject") from exc

        jti = str(payload.get("jti") or "")
        if not jti:
            raise AuthenticationError("Refresh token missing jti")

        user = await self._repo.get_by_id(user_id)
        if user is None:
            raise AuthenticationError("User not found")
        if not user.is_active:
            raise AuthorizationError("User account is inactive")

        now = utc_now()
        old_jti_hash = hash_token_jti(jti)
        family_id_str = str(payload.get("fid") or "")
        if not family_id_str:
            precheck = await self._refresh_tokens.get_by_jti_hash(old_jti_hash)
            if precheck is None:
                raise AuthenticationError("Refresh token is not recognized")
            family_id_str = str(precheck.family_id)

        next_refresh = issue_refresh_token(str(user.id), family_id=family_id_str)
        next_jti_hash = hash_token_jti(next_refresh.jti)

        rotated = await self._refresh_tokens.mark_rotated_if_active(
            jti_hash=old_jti_hash,
            replaced_by_jti_hash=next_jti_hash,
            now=now,
        )
        if rotated is not None:
            await self._refresh_tokens.create(
                user_id=user.id,
                family_id=rotated.family_id,
                jti_hash=next_jti_hash,
                expires_at=next_refresh.expires_at,
                ip_address=ip_address,
            )
            await self._repo.log_activity(
                user_id=user.id,
                action="auth.refresh",
                entity_type="refresh_token_family",
                entity_id=str(rotated.family_id),
                ip_address=ip_address,
            )
            await self._session.commit()
            return self._build_issued_session(
                user,
                refresh_token=next_refresh.token,
                family_id=str(rotated.family_id),
            )

        existing = await self._refresh_tokens.get_by_jti_hash(old_jti_hash)
        if existing is None:
            raise AuthenticationError("Refresh token is not recognized")

        if existing.revoked_at is not None:
            if existing.revoked_reason == "rotated":
                await self._refresh_tokens.revoke_family(
                    family_id=existing.family_id,
                    reason="reuse_detected",
                    now=now,
                )
                await self._repo.log_activity(
                    user_id=user.id,
                    action="auth.refresh_reuse_detected",
                    entity_type="refresh_token_family",
                    entity_id=str(existing.family_id),
                    ip_address=ip_address,
                )
                # Commit revocation before raising 401 so get_db rollback does not revert it.
                await self._session.commit()
                raise AuthenticationError("Refresh token reuse detected; session revoked")
            raise AuthenticationError("Refresh token has been revoked")

        raise AuthenticationError("Refresh token has expired")

    async def logout(
        self,
        *,
        current_user: User | None,
        refresh_token: str | None = None,
        revoke_all: bool = False,
        ip_address: str | None = None,
    ) -> None:
        """Revoke the caller's refresh token family (or all active sessions)."""
        now = utc_now()
        if refresh_token:
            payload = decode_token(refresh_token, expected_type="refresh")
            try:
                token_user_id = UUID(str(payload["sub"]))
            except ValueError as exc:
                raise AuthenticationError("Invalid token subject") from exc

            if current_user is not None and token_user_id != current_user.id:
                raise AuthorizationError("Cannot revoke a refresh token belonging to another user")

            jti = str(payload.get("jti") or "")
            if revoke_all:
                await self._refresh_tokens.revoke_all_for_user(
                    user_id=token_user_id,
                    reason="logout_all",
                    now=now,
                )
            else:
                existing = await self._refresh_tokens.get_by_jti_hash(hash_token_jti(jti))
                if existing is not None:
                    await self._refresh_tokens.revoke_family(
                        family_id=existing.family_id,
                        reason="logout",
                        now=now,
                    )

            await self._repo.log_activity(
                user_id=token_user_id,
                action="auth.logout",
                entity_type="user",
                entity_id=str(token_user_id),
                ip_address=ip_address,
            )
            await self._session.commit()
            return

        if current_user is None:
            raise AuthenticationError("Missing authentication credentials or refresh token")

        await self._refresh_tokens.revoke_all_for_user(
            user_id=current_user.id,
            reason="logout",
            now=now,
        )
        await self._repo.log_activity(
            user_id=current_user.id,
            action="auth.logout",
            entity_type="user",
            entity_id=str(current_user.id),
            ip_address=ip_address,
        )
        await self._session.commit()

    async def get_dashboard_summary(self, user: User) -> DashboardSummaryResponse:
        """Build the authenticated dashboard summary payload."""
        counts = await self._repo.get_dashboard_counts(user.id)
        return DashboardSummaryResponse(
            user=UserResponse.model_validate(user),
            profile_completed=counts["profile_completed"],
            resumes_count=counts["resumes_count"],
            job_matches_count=counts["job_matches_count"],
            applications_count=counts["applications_count"],
            pending_drafts_count=counts["pending_drafts_count"],
            recent_activity=[
                ActivityItemResponse.model_validate(item) for item in counts["recent_activity"]
            ],
        )

    @staticmethod
    def _build_issued_session(
        user: User,
        *,
        refresh_token: str,
        family_id: str,
    ) -> IssuedAuthSession:
        settings = get_settings()
        access_token = create_access_token(
            str(user.id),
            role=user.role,
            family_id=family_id,
        )
        csrf_token = create_csrf_token(user_id=str(user.id), family_id=family_id)
        return IssuedAuthSession(
            access_token=access_token,
            refresh_token=refresh_token,
            csrf_token=csrf_token,
            session=AuthSessionResponse(
                authenticated=True,
                token_type="cookie",
                expires_in=settings.access_token_expire_minutes * 60,
                user=UserResponse.model_validate(user),
            ),
        )
