"""Password hashing (Argon2), JWT token helpers, and session-bound CSRF tokens."""

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import jwt
from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher

from app.core.config import get_settings
from app.core.exceptions import AuthenticationError

password_hasher = PasswordHash((Argon2Hasher(),))


@dataclass(frozen=True)
class IssuedRefreshToken:
    """Signed refresh JWT together with its JTI and expiration timestamp."""

    token: str
    jti: str
    expires_at: datetime
    family_id: str | None = None


def hash_token_jti(jti: str) -> str:
    """Return the SHA-256 hex digest of a JWT ID (never store raw JTIs or tokens)."""
    return hashlib.sha256(jti.encode("utf-8")).hexdigest()


def hash_password(password: str) -> str:
    """Hash a plain-text password with Argon2."""
    return password_hasher.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a plain-text password against its Argon2 hash."""
    return password_hasher.verify(plain_password, hashed_password)


def create_token(
    *,
    subject: str,
    token_type: str,
    expires_delta: timedelta,
    jti: str | None = None,
    extra_claims: dict[str, Any] | None = None,
) -> str:
    """Create a signed JWT access or refresh token."""
    settings = get_settings()
    now = datetime.now(UTC)
    payload: dict[str, Any] = {
        "sub": subject,
        "type": token_type,
        "jti": jti or str(uuid4()),
        "iat": int(now.timestamp()),
        "exp": int((now + expires_delta).timestamp()),
    }
    if extra_claims:
        payload.update(extra_claims)
    return jwt.encode(payload, settings.secret_key, algorithm=settings.algorithm)


def create_access_token(
    subject: str,
    role: str = "candidate",
    *,
    family_id: str | None = None,
) -> str:
    """Create a short-lived JWT access token."""
    settings = get_settings()
    extra_claims: dict[str, Any] = {"role": role}
    if family_id is not None:
        extra_claims["fid"] = family_id
    return create_token(
        subject=subject,
        token_type="access",
        expires_delta=timedelta(minutes=settings.access_token_expire_minutes),
        extra_claims=extra_claims,
    )


def issue_refresh_token(
    subject: str,
    *,
    family_id: str | None = None,
) -> IssuedRefreshToken:
    """Create a longer-lived JWT refresh token and return its metadata for tracking."""
    settings = get_settings()
    now = datetime.now(UTC)
    expires_delta = timedelta(days=settings.refresh_token_expire_days)
    jti = str(uuid4())
    expires_at = now + expires_delta
    extra_claims: dict[str, Any] | None = {"fid": family_id} if family_id is not None else None
    token = create_token(
        subject=subject,
        token_type="refresh",
        expires_delta=expires_delta,
        jti=jti,
        extra_claims=extra_claims,
    )
    return IssuedRefreshToken(token=token, jti=jti, expires_at=expires_at, family_id=family_id)


def create_refresh_token(subject: str, *, family_id: str | None = None) -> str:
    """Create a longer-lived JWT refresh token."""
    return issue_refresh_token(subject, family_id=family_id).token


def _decode_jwt(
    token: str,
    *,
    expected_type: str | None = None,
    verify_exp: bool = True,
) -> dict[str, Any]:
    settings = get_settings()
    try:
        payload: dict[str, Any] = jwt.decode(
            token,
            settings.secret_key,
            algorithms=[settings.algorithm],
            options={"verify_exp": verify_exp},
        )
    except jwt.PyJWTError as exc:
        raise AuthenticationError("Invalid or expired token") from exc

    if expected_type is not None and payload.get("type") != expected_type:
        raise AuthenticationError(f"Expected {expected_type} token")
    if not payload.get("sub"):
        raise AuthenticationError("Token missing subject")
    if expected_type == "refresh" and not payload.get("jti"):
        raise AuthenticationError("Refresh token missing jti")
    return payload


def decode_token(token: str, expected_type: str | None = None) -> dict[str, Any]:
    """Decode and validate a JWT token, optionally enforcing its token type."""
    return _decode_jwt(token, expected_type=expected_type, verify_exp=True)


def decode_token_ignore_exp(token: str, expected_type: str | None = None) -> dict[str, Any]:
    """Verify JWT signature/type without enforcing exp (used solely for CSRF session binding)."""
    return _decode_jwt(token, expected_type=expected_type, verify_exp=False)


def _csrf_signing_key() -> bytes:
    settings = get_settings()
    return hashlib.sha256(f"careerpilot-csrf-v1:{settings.secret_key}".encode()).digest()


def _sign_csrf_nonce(*, user_id: str, family_id: str, nonce: str) -> str:
    message = f"{user_id}:{family_id}:{nonce}".encode()
    return hmac.new(_csrf_signing_key(), message, hashlib.sha256).hexdigest()


def create_csrf_token(*, user_id: str, family_id: str) -> str:
    """Issue a signed CSRF token cryptographically bound to the user session family."""
    nonce = secrets.token_urlsafe(24)
    signature = _sign_csrf_nonce(user_id=user_id, family_id=family_id, nonce=nonce)
    return f"{nonce}.{signature}"


def verify_csrf_token(token: str, *, user_id: str, family_id: str) -> bool:
    """Validate a CSRF token format and HMAC signature using constant-time comparison."""
    if "." not in token:
        return False
    nonce, provided_sig = token.split(".", 1)
    if not nonce or not provided_sig:
        return False
    expected_sig = _sign_csrf_nonce(user_id=user_id, family_id=family_id, nonce=nonce)
    return hmac.compare_digest(provided_sig, expected_sig)
