"""Repository for reading and updating canonical candidate profiles."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.candidate_profile import CandidateProfile


class ProfileRepository:
    """User-scoped data access for CandidateProfile."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_or_create_for_user(self, user_id: UUID) -> CandidateProfile:
        """Fetch a user's CandidateProfile or create an empty one if missing."""
        stmt = select(CandidateProfile).where(CandidateProfile.user_id == user_id)
        profile = (await self._session.execute(stmt)).scalar_one_or_none()
        if profile is None:
            profile = CandidateProfile(user_id=user_id)
            self._session.add(profile)
            await self._session.flush()
        return profile
