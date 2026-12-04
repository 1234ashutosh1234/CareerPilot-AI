"""FastAPI dependencies for database sessions and cookie/optional-Bearer user resolution."""

from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import AuthenticationError, AuthorizationError
from app.core.security import decode_token
from app.database.session import get_db
from app.models.user import User
from app.repositories.user_repository import UserRepository

bearer_scheme = HTTPBearer(auto_error=False)


async def resolve_user_from_access_token(
    db: AsyncSession,
    token: str,
    *,
    require_family_id: bool,
) -> User:
    """Validate an access JWT and return the active User ORM instance."""
    payload = decode_token(token, expected_type="access")
    if require_family_id and not payload.get("fid"):
        raise AuthenticationError("Session format outdated; please sign in again")
    try:
        user_id = UUID(str(payload["sub"]))
    except ValueError as exc:
        raise AuthenticationError("Invalid token subject") from exc

    user = await UserRepository(db).get_by_id(user_id)
    if user is None:
        raise AuthenticationError("User no longer exists")
    if not user.is_active:
        raise AuthorizationError("User account is inactive")
    return user


async def get_current_user(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> User:
    """Resolve authenticated user from HttpOnly access cookie (or optional Bearer fallback)."""
    settings = get_settings()
    cookie_token = request.cookies.get(settings.auth_access_cookie_name)
    if cookie_token:
        return await resolve_user_from_access_token(
            db, cookie_token, require_family_id=True
        )

    if settings.auth_allow_bearer_fallback and credentials and credentials.credentials:
        return await resolve_user_from_access_token(
            db, credentials.credentials, require_family_id=False
        )

    raise AuthenticationError("Missing authentication credentials")


CurrentUser = Annotated[User, Depends(get_current_user)]
DBSession = Annotated[AsyncSession, Depends(get_db)]
