"""Candidate profile read and update service."""

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.candidate_profile import CandidateProfile
from app.repositories.profile_repository import ProfileRepository
from app.repositories.user_repository import UserRepository
from app.schemas.profile import CandidateProfileUpdateRequest


class ProfileService:
    """Manages reading and user-verified editing of CandidateProfile."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._profiles = ProfileRepository(session)
        self._users = UserRepository(session)

    async def get_profile(self, user_id: UUID) -> CandidateProfile:
        """Fetch or initialize the authenticated user's CandidateProfile."""
        profile = await self._profiles.get_or_create_for_user(user_id)
        await self._session.commit()
        await self._session.refresh(profile)
        return profile

    async def update_profile(
        self, user_id: UUID, payload: CandidateProfileUpdateRequest
    ) -> CandidateProfile:
        """Persist user-edited profile fields without logging PII."""
        profile = await self._profiles.get_or_create_for_user(user_id)
        updates = payload.model_dump(exclude_unset=True, mode="json")

        for field_name, value in updates.items():
            setattr(profile, field_name, value)

        # Keep unified skills list synchronized when categorized skill arrays are edited.
        if (
            any(
                k in updates
                for k in ("programming_languages", "frameworks", "databases", "ai_ml_skills")
            )
            and "skills" not in updates
        ):
            profile.skills = list(
                dict.fromkeys(
                    [
                        *(profile.programming_languages or []),
                        *(profile.frameworks or []),
                        *(profile.databases or []),
                        *(profile.ai_ml_skills or []),
                    ]
                )
            )

        await self._users.log_activity(
            user_id=user_id,
            action="profile.update",
            entity_type="candidate_profile",
            entity_id=str(profile.id),
            details={"updated_fields": sorted(updates.keys())},
        )
        await self._session.commit()
        await self._session.refresh(profile)
        return profile
