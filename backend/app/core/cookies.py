"""HttpOnly authentication cookie and JS-readable CSRF cookie helpers."""

from fastapi import Response

from app.core.config import Settings, get_settings


def _access_cookie_path(settings: Settings) -> str:
    return settings.api_v1_prefix or "/api/v1"


def _refresh_cookie_path(settings: Settings) -> str:
    return f"{settings.api_v1_prefix}/auth"


def set_auth_cookies(
    response: Response,
    *,
    access_token: str,
    refresh_token: str,
    csrf_token: str,
    settings: Settings | None = None,
) -> None:
    """Set host-only HttpOnly access/refresh cookies and JS-readable CSRF cookie."""
    active = settings or get_settings()
    secure = active.cookie_secure
    samesite = active.auth_cookie_samesite

    # Omit domain so all cookies stay strictly host-only.
    response.set_cookie(
        key=active.auth_access_cookie_name,
        value=access_token,
        max_age=active.access_token_expire_minutes * 60,
        path=_access_cookie_path(active),
        secure=secure,
        httponly=True,
        samesite=samesite,
    )
    response.set_cookie(
        key=active.auth_refresh_cookie_name,
        value=refresh_token,
        max_age=active.refresh_token_expire_days * 86400,
        path=_refresh_cookie_path(active),
        secure=secure,
        httponly=True,
        samesite=samesite,
    )
    response.set_cookie(
        key=active.auth_csrf_cookie_name,
        value=csrf_token,
        max_age=active.refresh_token_expire_days * 86400,
        path="/",
        secure=secure,
        httponly=False,
        samesite=samesite,
    )


def clear_auth_cookies(
    response: Response,
    settings: Settings | None = None,
) -> None:
    """Delete access, refresh, and CSRF cookies using matching host-only attributes."""
    active = settings or get_settings()
    secure = active.cookie_secure
    samesite = active.auth_cookie_samesite

    response.delete_cookie(
        key=active.auth_access_cookie_name,
        path=_access_cookie_path(active),
        secure=secure,
        httponly=True,
        samesite=samesite,
    )
    response.delete_cookie(
        key=active.auth_refresh_cookie_name,
        path=_refresh_cookie_path(active),
        secure=secure,
        httponly=True,
        samesite=samesite,
    )
    response.delete_cookie(
        key=active.auth_csrf_cookie_name,
        path="/",
        secure=secure,
        httponly=False,
        samesite=samesite,
    )
