"""Authentication endpoints under /api/v1/auth."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Request, status
from fastapi.security import HTTPAuthorizationCredentials

from app.api.deps import CurrentUser, DBSession, bearer_scheme
from app.core.exceptions import AuthenticationError, AuthorizationError
from app.core.rate_limit import (
    LoginRateLimit,
    RefreshRateLimit,
    RegisterRateLimit,
    get_client_ip,
)
from app.core.security import decode_token
from app.models.user import User
from app.repositories.user_repository import UserRepository
from app.schemas.auth import (
    LoginRequest,
    LogoutRequest,
    RefreshTokenRequest,
    RegisterRequest,
    TokenResponse,
    UserResponse,
)
from app.schemas.common import MessageResponse
from app.services.auth_service import AuthService

router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.post(
    "/register",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new candidate account",
)
async def register(
    payload: RegisterRequest,
    request: Request,
    db: DBSession,
    _: RegisterRateLimit,
) -> UserResponse:
    """Create a new user and initialize their empty candidate profile."""
    ip_address = get_client_ip(request)
    user = await AuthService(db).register(payload, ip_address=ip_address)
    return UserResponse.model_validate(user)


@router.post(
    "/login",
    response_model=TokenResponse,
    summary="Authenticate and issue JWT tokens",
)
async def login(
    payload: LoginRequest,
    request: Request,
    db: DBSession,
    _: LoginRateLimit,
) -> TokenResponse:
    """Verify credentials and return access + refresh JWT tokens."""
    ip_address = get_client_ip(request)
    return await AuthService(db).login(payload, ip_address=ip_address)


@router.post(
    "/refresh",
    response_model=TokenResponse,
    summary="Refresh JWT access token",
)
async def refresh(
    payload: RefreshTokenRequest,
    request: Request,
    db: DBSession,
    _: RefreshRateLimit,
) -> TokenResponse:
    """Issue a new access and refresh token pair from a valid refresh token."""
    ip_address = get_client_ip(request)
    return await AuthService(db).refresh_tokens(payload.refresh_token, ip_address=ip_address)


@router.post(
    "/logout",
    response_model=MessageResponse,
    summary="Revoke active refresh token session(s)",
)
async def logout(
    request: Request,
    db: DBSession,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)] = None,
    payload: Annotated[LogoutRequest | None, Body()] = None,
) -> MessageResponse:
    """Revoke the provided refresh token family or all active sessions for the caller."""
    current_user: User | None = None
    refresh_token = payload.refresh_token if payload else None
    revoke_all = payload.revoke_all if payload else False

    if credentials and credentials.credentials:
        try:
            token_payload = decode_token(credentials.credentials, expected_type="access")
            user_id = UUID(str(token_payload["sub"]))
            resolved = await UserRepository(db).get_by_id(user_id)
            if resolved is None:
                raise AuthenticationError("User no longer exists")
            if not resolved.is_active:
                raise AuthorizationError("User account is inactive")
            current_user = resolved
        except (AuthenticationError, ValueError):
            if not refresh_token:
                raise AuthenticationError("Invalid or expired authentication token") from None

    ip_address = get_client_ip(request)
    await AuthService(db).logout(
        current_user=current_user,
        refresh_token=refresh_token,
        revoke_all=revoke_all,
        ip_address=ip_address,
    )
    return MessageResponse(message="Logged out successfully")


@router.get(
    "/me",
    response_model=UserResponse,
    summary="Get current authenticated user",
)
async def get_me(current_user: CurrentUser) -> UserResponse:
    """Return the currently authenticated user profile."""
    return UserResponse.model_validate(current_user)
