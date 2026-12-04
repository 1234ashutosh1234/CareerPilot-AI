"""Redis-backed atomic rate limiting and trusted client IP extraction."""

import ipaddress
from collections.abc import Awaitable, Callable
from typing import Annotated, Any

from fastapi import Depends, Request
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.api.deps import CurrentUser
from app.core.config import Settings, get_settings
from app.core.exceptions import RateLimitExceededError, ServiceUnavailableError
from app.core.logging import get_logger

logger = get_logger(__name__)

_RATE_LIMIT_LUA = """
local current = redis.call("INCR", KEYS[1])
if current == 1 then
    redis.call("EXPIRE", KEYS[1], tonumber(ARGV[1]))
end
local ttl = redis.call("TTL", KEYS[1])
if ttl < 0 then
    redis.call("EXPIRE", KEYS[1], tonumber(ARGV[1]))
    ttl = tonumber(ARGV[1])
end
return {current, ttl}
"""

_redis_client: Redis | None = None
_redis_url_configured: str | None = None


def _parse_trusted_networks(
    entries: list[str],
) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for raw in entries:
        candidate = raw.strip()
        if not candidate:
            continue
        try:
            networks.append(ipaddress.ip_network(candidate, strict=False))
        except ValueError:
            logger.warning("invalid_trusted_proxy_entry", entry=candidate)
    return networks


def _is_valid_ip(value: str) -> str | None:
    try:
        return str(ipaddress.ip_address(value.strip()))
    except ValueError:
        return None


def _is_ip_in_networks(
    ip_str: str,
    networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network],
) -> bool:
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    return any(addr in net for net in networks)


def get_client_ip(request: Request, settings: Settings | None = None) -> str:
    """Resolve client IP without trusting spoofed headers from untrusted peers."""
    active_settings = settings or get_settings()
    peer_ip = request.client.host if request.client else None
    if not peer_ip:
        return "unknown"

    trusted_nets = _parse_trusted_networks(active_settings.trusted_proxy_ips)
    if not trusted_nets or not _is_ip_in_networks(peer_ip, trusted_nets):
        return peer_ip

    forwarded_for = request.headers.get("X-Forwarded-For")
    if forwarded_for:
        hops = [part.strip() for part in forwarded_for.split(",") if part.strip()]
        # Walk right-to-left, picking the first valid hop not operated by a trusted proxy.
        valid_hops: list[str] = []
        for hop in reversed(hops):
            normalized = _is_valid_ip(hop)
            if normalized is None:
                continue
            valid_hops.append(normalized)
            if not _is_ip_in_networks(normalized, trusted_nets):
                return normalized
        if valid_hops:
            return valid_hops[-1]

    real_ip = request.headers.get("X-Real-IP")
    if real_ip:
        normalized_real = _is_valid_ip(real_ip)
        if normalized_real is not None:
            return normalized_real

    return peer_ip


async def get_rate_limit_redis(settings: Settings | None = None) -> Any:
    """Return a shared async Redis client for rate limiting."""
    global _redis_client, _redis_url_configured
    if _redis_url_configured == "__override__" and _redis_client is not None:
        return _redis_client
    active_settings = settings or get_settings()
    if _redis_client is None or _redis_url_configured != active_settings.redis_url:
        if _redis_client is not None:
            await _redis_client.aclose()
        _redis_client = Redis.from_url(
            active_settings.redis_url,
            encoding="utf-8",
            decode_responses=True,
            socket_connect_timeout=1.0,
            socket_timeout=1.0,
        )
        _redis_url_configured = active_settings.redis_url
    return _redis_client


def set_rate_limit_redis_for_tests(client: Any | None) -> None:
    """Override the Redis client in tests (pass None to reset)."""
    global _redis_client, _redis_url_configured
    _redis_client = client
    _redis_url_configured = None if client is None else "__override__"


async def close_rate_limiter() -> None:
    """Gracefully close the shared Redis rate-limit client."""
    global _redis_client, _redis_url_configured
    if _redis_client is not None:
        if _redis_url_configured != "__override__":
            await _redis_client.aclose()
        _redis_client = None
        _redis_url_configured = None


async def enforce_rate_limit(
    *,
    bucket: str,
    identifier: str,
    max_requests: int,
    window_seconds: int,
    settings: Settings | None = None,
    redis_client: Any | None = None,
) -> None:
    """Atomically increment and enforce a fixed-window Redis rate limit."""
    active_settings = settings or get_settings()
    if not active_settings.rate_limit_enabled or max_requests <= 0 or window_seconds <= 0:
        return

    key = f"rl:{bucket}:{identifier}"
    try:
        client = redis_client if redis_client is not None else await get_rate_limit_redis(
            active_settings
        )
        raw_result = await client.eval(_RATE_LIMIT_LUA, 1, key, window_seconds)
        count = int(raw_result[0])
        ttl = int(raw_result[1])
    except (RedisError, OSError, TimeoutError, ValueError, TypeError, IndexError) as exc:
        logger.warning(
            "rate_limit_redis_unavailable",
            bucket=bucket,
            fail_open=active_settings.rate_limit_fail_open,
            error_type=type(exc).__name__,
        )
        if active_settings.rate_limit_fail_open:
            return
        raise ServiceUnavailableError("Rate limiting backend temporarily unavailable") from exc

    if count > max_requests:
        retry_after = ttl if ttl > 0 else window_seconds
        raise RateLimitExceededError(retry_after=retry_after)


def make_ip_rate_limit(
    bucket: str,
    *,
    limit_attr: str,
    window_attr: str,
) -> Callable[[Request], Awaitable[None]]:
    """Build a FastAPI dependency enforcing a per-IP Redis rate limit."""

    async def _dependency(request: Request) -> None:
        settings = get_settings()
        if not settings.rate_limit_enabled:
            return
        client_ip = get_client_ip(request, settings)
        await enforce_rate_limit(
            bucket=bucket,
            identifier=f"ip:{client_ip}",
            max_requests=int(getattr(settings, limit_attr)),
            window_seconds=int(getattr(settings, window_attr)),
            settings=settings,
        )

    return _dependency


async def enforce_upload_rate_limit(
    request: Request,
    current_user: CurrentUser,
) -> None:
    """Enforce per-user rate limit on resume uploads before buffering file bytes."""
    settings = get_settings()
    if not settings.rate_limit_enabled:
        return
    client_ip = get_client_ip(request, settings)
    await enforce_rate_limit(
        bucket="resumes.upload",
        identifier=f"user:{current_user.id}:ip:{client_ip}",
        max_requests=settings.rate_limit_resume_upload_requests,
        window_seconds=settings.rate_limit_resume_upload_window_seconds,
        settings=settings,
    )


LoginRateLimit = Annotated[
    None,
    Depends(
        make_ip_rate_limit(
            "auth.login",
            limit_attr="rate_limit_login_requests",
            window_attr="rate_limit_login_window_seconds",
        )
    ),
]
RegisterRateLimit = Annotated[
    None,
    Depends(
        make_ip_rate_limit(
            "auth.register",
            limit_attr="rate_limit_register_requests",
            window_attr="rate_limit_register_window_seconds",
        )
    ),
]
RefreshRateLimit = Annotated[
    None,
    Depends(
        make_ip_rate_limit(
            "auth.refresh",
            limit_attr="rate_limit_refresh_requests",
            window_attr="rate_limit_refresh_window_seconds",
        )
    ),
]
ResumeUploadRateLimit = Annotated[None, Depends(enforce_upload_rate_limit)]
