"""User, profile, and dashboard query repository."""

from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.activity_log import ActivityLog
from app.models.application import Application
from app.models.candidate_profile import CandidateProfile
from app.models.email_draft import EmailDraft
from app.models.job_match import JobMatch
from app.models.resume import Resume
from app.models.user import User


class UserRepository:
    """Data-access operations scoped to users and their dashboard summary."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_email(self, email: str) -> User | None:
        """Fetch user by normalized lowercase email."""
        stmt = select(User).where(User.email == email.lower().strip())
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_id(self, user_id: UUID) -> User | None:
        """Fetch user by UUID primary key."""
        stmt = select(User).where(User.id == user_id)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def create_user_with_profile(
        self,
        *,
        email: str,
        hashed_password: str,
        full_name: str,
    ) -> User:
        """Create a new user along with an empty CandidateProfile."""
        user = User(
            email=email.lower().strip(),
            hashed_password=hashed_password,
            full_name=full_name.strip(),
        )
        self._session.add(user)
        await self._session.flush()

        profile = CandidateProfile(user_id=user.id)
        self._session.add(profile)
        await self._session.flush()
        return user

    async def log_activity(
        self,
        *,
        user_id: UUID | None,
        action: str,
        entity_type: str | None = None,
        entity_id: str | None = None,
        details: dict[str, Any] | None = None,
        ip_address: str | None = None,
    ) -> ActivityLog:
        """Persist an audit trail entry."""
        entry = ActivityLog(
            user_id=user_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            details=details or {},
            ip_address=ip_address,
        )
        self._session.add(entry)
        await self._session.flush()
        return entry

    async def get_dashboard_counts(self, user_id: UUID) -> dict[str, Any]:
        """Compute per-user entity counts and fetch recent activity."""
        profile_stmt = select(CandidateProfile).where(CandidateProfile.user_id == user_id)
        profile = (await self._session.execute(profile_stmt)).scalar_one_or_none()
        profile_completed = bool(
            profile and (profile.headline or profile.summary or profile.skills)
        )

        resumes_count = await self._count_for_user(Resume, user_id)
        matches_count = await self._count_for_user(JobMatch, user_id)
        applications_count = await self._count_for_user(Application, user_id)

        drafts_stmt = select(func.count(EmailDraft.id)).where(
            EmailDraft.user_id == user_id,
            EmailDraft.approval_status == "pending_approval",
        )
        pending_drafts_count = int((await self._session.execute(drafts_stmt)).scalar_one() or 0)

        activity_stmt = (
            select(ActivityLog)
            .where(ActivityLog.user_id == user_id)
            .order_by(ActivityLog.created_at.desc())
            .limit(5)
        )
        recent_activity = list((await self._session.execute(activity_stmt)).scalars().all())

        return {
            "profile_completed": profile_completed,
            "resumes_count": resumes_count,
            "job_matches_count": matches_count,
            "applications_count": applications_count,
            "pending_drafts_count": pending_drafts_count,
            "recent_activity": recent_activity,
        }

    async def _count_for_user(self, model: type[Any], user_id: UUID) -> int:
        stmt = select(func.count(model.id)).where(model.user_id == user_id)
        return int((await self._session.execute(stmt)).scalar_one() or 0)
