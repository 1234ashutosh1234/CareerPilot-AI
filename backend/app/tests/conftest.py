"""Pytest fixtures for isolated API and database tests."""

import asyncio
import os
import sys
from collections.abc import AsyncGenerator, Iterator
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import app.models  # noqa: F401 - register all ORM tables
from app.core.config import get_settings
from app.core.rate_limit import set_rate_limit_redis_for_tests
from app.database.base import Base
from app.database.session import get_db
from app.main import create_app

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL", "sqlite+aiosqlite:///:memory:")

if sys.platform == "win32" and "+psycopg" in TEST_DATABASE_URL:
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


@pytest.fixture(autouse=True)
def isolated_test_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Use isolated resume storage and deterministic offline embeddings during tests."""
    monkeypatch.setenv("RESUME_STORAGE_DIR", str(tmp_path / "uploads"))
    monkeypatch.setenv("EMBEDDING_BACKEND", "hash_fallback")
    monkeypatch.setenv("LLM_PROVIDER", "heuristic")
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "false")
    set_rate_limit_redis_for_tests(None)
    get_settings.cache_clear()
    yield
    set_rate_limit_redis_for_tests(None)
    get_settings.cache_clear()


@pytest.fixture
async def db_session() -> AsyncGenerator[AsyncSession, None]:
    """Create a fresh isolated schema per test function."""
    engine = create_async_engine(TEST_DATABASE_URL, echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )

    async with session_factory() as session:
        yield session

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest.fixture
async def client(db_session: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    """Return an HTTPX AsyncClient wired to the FastAPI app with test DB override."""
    app = create_app()

    async def override_get_db() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_db] = override_get_db

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as async_client:
        yield async_client
