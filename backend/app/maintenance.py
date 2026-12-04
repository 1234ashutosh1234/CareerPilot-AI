"""Scheduled maintenance CLI commands (run via cron/Kubernetes CronJob)."""

import argparse
import asyncio
import sys
from collections.abc import Sequence

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.logging import configure_logging, get_logger
from app.database.base import utc_now
from app.database.session import async_session_factory, engine
from app.repositories.refresh_token_repository import RefreshTokenRepository

logger = get_logger(__name__)


async def cleanup_refresh_tokens(
    *,
    retention_days: int | None = None,
    batch_size: int = 1000,
    dry_run: bool = False,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> int:
    """Prune expired and revoked refresh tokens older than the configured retention policy."""
    settings = get_settings()
    effective_retention = (
        retention_days if retention_days is not None else settings.refresh_token_retention_days
    )
    factory = session_factory or async_session_factory
    now = utc_now()

    async with factory() as session:
        repo = RefreshTokenRepository(session)
        deleted_count = await repo.delete_expired_and_revoked(
            now=now,
            retention_days=effective_retention,
            batch_size=batch_size,
            dry_run=dry_run,
        )
        if dry_run:
            await session.rollback()
        else:
            await session.commit()

    logger.info(
        "refresh_token_cleanup_completed",
        deleted_count=deleted_count,
        retention_days=effective_retention,
        batch_size=batch_size,
        dry_run=dry_run,
    )
    return deleted_count


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.maintenance",
        description="CareerPilot AI scheduled maintenance commands.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    cleanup_parser = subparsers.add_parser(
        "cleanup-refresh-tokens",
        help="Delete expired and revoked refresh token rows outside retention window.",
    )
    cleanup_parser.add_argument(
        "--retention-days",
        type=int,
        default=None,
        help="Override REFRESH_TOKEN_RETENTION_DAYS from environment.",
    )
    cleanup_parser.add_argument(
        "--batch-size",
        type=int,
        default=1000,
        help="Maximum rows deleted per batch statement (default: 1000).",
    )
    cleanup_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Count eligible rows without deleting any records.",
    )
    return parser


async def _run_cli(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    settings = get_settings()
    configure_logging(
        log_level=settings.log_level,
        json_logs=settings.app_env in {"staging", "production"},
    )

    if args.command == "cleanup-refresh-tokens":
        count = await cleanup_refresh_tokens(
            retention_days=args.retention_days,
            batch_size=args.batch_size,
            dry_run=args.dry_run,
        )
        action = "would_delete" if args.dry_run else "deleted"
        print(f"refresh_token_cleanup {action}={count}")
        await engine.dispose()
        return 0
    return 1


def main(argv: Sequence[str] | None = None) -> int:
    """Synchronous CLI entrypoint with Windows Psycopg event-loop compatibility."""
    settings = get_settings()
    if sys.platform == "win32" and "+psycopg" in settings.database_url:
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    return asyncio.run(_run_cli(argv))


if __name__ == "__main__":
    raise SystemExit(main())
