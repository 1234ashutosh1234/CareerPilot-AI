"""Authentication, user, and dashboard schemas."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class RegisterRequest(BaseModel):
    """Payload to register a new candidate account."""

    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    full_name: str = Field(min_length=2, max_length=200)


class LoginRequest(BaseModel):
    """Payload to authenticate an existing user."""

    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class RefreshTokenRequest(BaseModel):
    """Payload to exchange a refresh token for a new token pair."""

    refresh_token: str = Field(min_length=10)


class LogoutRequest(BaseModel):
    """Optional payload to revoke a specific refresh token family or all user sessions."""

    refresh_token: str | None = Field(default=None, min_length=10)
    revoke_all: bool = False


class TokenResponse(BaseModel):
    """Legacy JWT access and refresh token pair schema (unused in cookie-only responses)."""

    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int


class AuthSessionResponse(BaseModel):
    """Non-secret session confirmation returned when HttpOnly cookie auth is active."""

    authenticated: bool = True
    token_type: str = "cookie"
    expires_in: int
    user: "UserResponse"


class UserResponse(BaseModel):
    """Public representation of the authenticated user."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    email: EmailStr
    full_name: str
    role: str
    is_active: bool
    is_verified: bool
    created_at: datetime


class ActivityItemResponse(BaseModel):
    """Audit trail item surfaced on the dashboard."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    action: str
    entity_type: str | None
    created_at: datetime


class DashboardSummaryResponse(BaseModel):
    """Initial dashboard metrics for an authenticated candidate."""

    user: UserResponse
    profile_completed: bool
    resumes_count: int
    job_matches_count: int
    applications_count: int
    pending_drafts_count: int
    recent_activity: list[ActivityItemResponse]
