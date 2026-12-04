"""Candidate profile retrieval and editing endpoints."""

from fastapi import APIRouter

from app.api.deps import CurrentUser, DBSession
from app.schemas.profile import CandidateProfileResponse, CandidateProfileUpdateRequest
from app.services.profile_service import ProfileService

router = APIRouter(prefix="/profile", tags=["Profile"])


@router.get(
    "",
    response_model=CandidateProfileResponse,
    summary="Get current candidate profile",
)
async def get_profile(
    current_user: CurrentUser,
    db: DBSession,
) -> CandidateProfileResponse:
    """Return the authenticated user's structured candidate profile."""
    profile = await ProfileService(db).get_profile(current_user.id)
    return CandidateProfileResponse.model_validate(profile)


@router.put(
    "",
    response_model=CandidateProfileResponse,
    summary="Update structured candidate profile",
)
async def update_profile(
    payload: CandidateProfileUpdateRequest,
    current_user: CurrentUser,
    db: DBSession,
) -> CandidateProfileResponse:
    """Persist user edits to extracted profile, skills, education, experience, and projects."""
    profile = await ProfileService(db).update_profile(current_user.id, payload)
    return CandidateProfileResponse.model_validate(profile)
