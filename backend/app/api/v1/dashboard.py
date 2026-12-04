"""Authenticated dashboard summary endpoints."""

from fastapi import APIRouter

from app.api.deps import CurrentUser, DBSession
from app.schemas.auth import DashboardSummaryResponse
from app.services.auth_service import AuthService

router = APIRouter(prefix="/dashboard", tags=["Dashboard"])


@router.get(
    "/summary",
    response_model=DashboardSummaryResponse,
    summary="Get dashboard metrics for the current user",
)
async def get_dashboard_summary(
    current_user: CurrentUser,
    db: DBSession,
) -> DashboardSummaryResponse:
    """Return user counts across profiles, resumes, matches, applications, and drafts."""
    return await AuthService(db).get_dashboard_summary(current_user)
