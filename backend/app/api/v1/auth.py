"""Authentication endpoints under /api/v1/auth using HttpOnly cookies."""

from typing import Annotated

from fastapi import APIRouter, Body, Depends, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials

from app.api.deps import (
    CurrentUser,
    DBSession,
    bearer_scheme,
    resolve_user_from_access_token,
)
from app.core.config import get_settings
from app.core.cookies import clear_auth_cookies, set_auth_cookies
from app.core.exceptions import (
    AppException,
    AuthenticationError,
    build_app_exception_response,
)
from app.core.rate_limit import (
    LoginRateLimit,
    RefreshRateLimit,
    RegisterRateLimit,
    get_client_ip,
)
from app.models.user import User
from app.schemas.auth import (
    AuthSessionResponse,
    LoginRequest,
    LogoutRequest,
    RefreshTokenRequest,
    RegisterRequest,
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
    response_model=AuthSessionResponse,
    summary="Authenticate and issue HttpOnly session cookies",
)
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: DBSession,
    _: LoginRateLimit,
) -> AuthSessionResponse:
    """Verify credentials, issue HttpOnly access/refresh cookies, and set CSRF cookie."""
    settings = get_settings()
    ip_address = get_client_ip(request)
    issued = await AuthService(db).login(payload, ip_address=ip_address)
    set_auth_cookies(
        response,
        access_token=issued.access_token,
        refresh_token=issued.refresh_token,
        csrf_token=issued.csrf_token,
        settings=settings,
    )
    return issued.session


@router.post(
    "/refresh",
    response_model=AuthSessionResponse,
    summary="Rotate refresh token cookie and issue fresh session cookies",
)
async def refresh(
    request: Request,
    response: Response,
    db: DBSession,
    _: RefreshRateLimit,
    payload: Annotated[RefreshTokenRequest | None, Body()] = None,
) -> AuthSessionResponse | Response:
    """Rotate HttpOnly refresh cookie atomically; revoke family and clear cookies on reuse."""
    settings = get_settings()
    ip_address = get_client_ip(request)
    refresh_token = request.cookies.get(settings.auth_refresh_cookie_name)
    if not refresh_token and settings.auth_allow_bearer_fallback and payload:
        refresh_token = payload.refresh_token

    try:
        if not refresh_token:
            raise AuthenticationError("Missing refresh authentication cookie")
        issued = await AuthService(db).refresh_tokens(refresh_token, ip_address=ip_address)
    except AppException as exc:
        error_resp = build_app_exception_response(request, exc)
        clear_auth_cookies(error_resp, settings)
        return error_resp

    set_auth_cookies(
        response,
        access_token=issued.access_token,
        refresh_token=issued.refresh_token,
        csrf_token=issued.csrf_token,
        settings=settings,
    )
    return issued.session


@router.post(
    "/logout",
    response_model=MessageResponse,
    summary="Revoke active refresh token session(s) and clear auth cookies",
)
async def logout(
    request: Request,
    response: Response,
    db: DBSession,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)] = None,
    payload: Annotated[LogoutRequest | None, Body()] = None,
) -> MessageResponse | Response:
    """Revoke the caller's refresh token family (or all sessions) and clear browser cookies."""
    settings = get_settings()
    current_user: User | None = None
    revoke_all = payload.revoke_all if payload else False

    refresh_token = request.cookies.get(settings.auth_refresh_cookie_name)
    if not refresh_token and settings.auth_allow_bearer_fallback and payload:
        refresh_token = payload.refresh_token

    access_token = request.cookies.get(settings.auth_access_cookie_name)
    access_from_cookie = bool(access_token)
    if not access_token and settings.auth_allow_bearer_fallback and credentials:
        access_token = credentials.credentials

    if access_token:
        try:
            current_user = await resolve_user_from_access_token(
                db, access_token, require_family_id=access_from_cookie
            )
        except AuthenticationError:
            if not refresh_token:
                exc = AuthenticationError("Invalid or expired authentication token")
                error_resp = build_app_exception_response(request, exc)
                clear_auth_cookies(error_resp, settings)
                return error_resp

    ip_address = get_client_ip(request)
    try:
        await AuthService(db).logout(
            current_user=current_user,
            refresh_token=refresh_token,
            revoke_all=revoke_all,
            ip_address=ip_address,
        )
    except AppException as exc:
        error_resp = build_app_exception_response(request, exc)
        if exc.status_code == 401:
            clear_auth_cookies(error_resp, settings)
        return error_resp

    clear_auth_cookies(response, settings)
    return MessageResponse(message="Logged out successfully")


@router.get(
    "/me",
    response_model=UserResponse,
    summary="Get current authenticated user",
)
async def get_me(current_user: CurrentUser) -> UserResponse:
    """Return the currently authenticated user profile."""
    return UserResponse.model_validate(current_user)
