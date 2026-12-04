"""Origin validation and session-bound CSRF verification for cookie authentication."""

import hmac
from urllib.parse import urlparse

from fastapi import Request

from app.core.config import Settings, get_settings
from app.core.exceptions import AuthenticationError, AuthorizationError
from app.core.security import decode_token_ignore_exp, verify_csrf_token

_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def _extract_origin(raw_url: str) -> str | None:
    candidate = raw_url.strip()
    if not candidate or candidate.lower() == "null":
        return None
    parsed = urlparse(candidate)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return None
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"


def _is_trusted_origin(origin: str, request: Request, settings: Settings) -> bool:
    allowed_cors = {entry.strip().rstrip("/").lower() for entry in settings.cors_origins}
    if origin in allowed_cors:
        return True
    if settings.app_env in {"development", "test"} and request.url.netloc:
        self_origin = f"{request.url.scheme.lower()}://{request.url.netloc.lower()}"
        if origin == self_origin:
            return True
    return False


def _validate_request_origin(request: Request, settings: Settings) -> None:
    sec_fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()
    if sec_fetch_site == "cross-site":
        raise AuthorizationError("Cross-site state-changing request rejected")

    raw_origin = request.headers.get("origin")
    if raw_origin is not None:
        origin = _extract_origin(raw_origin)
        if origin is None or not _is_trusted_origin(origin, request, settings):
            raise AuthorizationError("Untrusted request origin")
        return

    raw_referer = request.headers.get("referer")
    if raw_referer is not None:
        referer_origin = _extract_origin(raw_referer)
        if referer_origin is None or not _is_trusted_origin(referer_origin, request, settings):
            raise AuthorizationError("Untrusted request referer")


def _resolve_cookie_session_binding(
    request: Request,
    *,
    access_cookie: str | None,
    refresh_cookie: str | None,
    settings: Settings,
) -> tuple[str, str] | None:
    path = request.url.path
    refresh_path = f"{settings.api_v1_prefix}/auth/refresh"
    logout_path = f"{settings.api_v1_prefix}/auth/logout"

    candidates: list[tuple[str, str]] = []
    if path == refresh_path:
        if refresh_cookie:
            candidates.append((refresh_cookie, "refresh"))
    elif path == logout_path:
        if access_cookie:
            candidates.append((access_cookie, "access"))
        if refresh_cookie:
            candidates.append((refresh_cookie, "refresh"))
    else:
        if access_cookie:
            candidates.append((access_cookie, "access"))

    for raw_token, expected_type in candidates:
        try:
            payload = decode_token_ignore_exp(raw_token, expected_type=expected_type)
        except AuthenticationError:
            continue
        sub = payload.get("sub")
        fid = payload.get("fid")
        if isinstance(sub, str) and sub and isinstance(fid, str) and fid:
            return sub, fid
    return None


async def verify_csrf_and_origin(request: Request) -> None:
    """Enforce Origin and session-bound signed CSRF validation on state-changing requests."""
    if request.method in _SAFE_METHODS:
        return

    settings = get_settings()
    _validate_request_origin(request, settings)

    path = request.url.path
    public_credential_paths = {
        f"{settings.api_v1_prefix}/auth/login",
        f"{settings.api_v1_prefix}/auth/register",
    }
    if path in public_credential_paths:
        return

    access_cookie = request.cookies.get(settings.auth_access_cookie_name)
    refresh_cookie = request.cookies.get(settings.auth_refresh_cookie_name)
    if not access_cookie and not refresh_cookie:
        # Non-cookie calls (or unauthenticated callers handled by 401 auth dependencies)
        return

    cookie_csrf = request.cookies.get(settings.auth_csrf_cookie_name)
    header_csrf = request.headers.get("X-CSRF-Token")
    if not cookie_csrf or not header_csrf or not hmac.compare_digest(cookie_csrf, header_csrf):
        raise AuthorizationError("Invalid or missing CSRF token")

    binding = _resolve_cookie_session_binding(
        request,
        access_cookie=access_cookie,
        refresh_cookie=refresh_cookie,
        settings=settings,
    )
    if binding is None:
        # Malformed/legacy/tampered session cookies cannot verify session-bound CSRF; reject
        # malformed CSRF structure first, otherwise allow downstream auth to fail with 401.
        if "." not in cookie_csrf:
            raise AuthorizationError("Invalid CSRF token format")
        return

    user_id, family_id = binding
    if not verify_csrf_token(cookie_csrf, user_id=user_id, family_id=family_id):
        raise AuthorizationError("CSRF token does not match authenticated session")
