"""FastAPI application entry point."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from time import perf_counter
from uuid import uuid4

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import api_v1_router
from app.core.config import configure_windows_event_loop_policy, get_settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging, get_logger
from app.core.rate_limit import close_rate_limiter
from app.database.session import engine

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Manage application startup and graceful shutdown."""
    settings = get_settings()
    logger.info("application_starting", app_name=settings.app_name, env=settings.app_env)
    yield
    await close_rate_limiter()
    await engine.dispose()
    logger.info("application_stopped", app_name=settings.app_name)


def create_app() -> FastAPI:
    """Build and configure the FastAPI application instance."""
    settings = get_settings()
    configure_windows_event_loop_policy(settings.async_database_url)
    configure_logging(
        log_level=settings.log_level,
        json_logs=settings.app_env in {"staging", "production"},
    )

    docs_enabled = settings.api_docs_enabled
    app = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        description="AI-powered job search, grounded resume optimization, and career workflow API.",
        openapi_url=f"{settings.api_v1_prefix}/openapi.json" if docs_enabled else None,
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=settings.cors_allow_methods,
        allow_headers=settings.cors_allow_headers,
        expose_headers=["X-Request-ID", "Retry-After", "Content-Disposition"],
    )

    @app.middleware("http")
    async def request_logging_middleware(request: Request, call_next: object) -> Response:
        request_id = request.headers.get("X-Request-ID") or str(uuid4())
        request.state.request_id = request_id
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id)

        started = perf_counter()
        response: Response = await call_next(request)  # type: ignore[operator]
        duration_ms = round((perf_counter() - started) * 1000, 2)

        response.headers["X-Request-ID"] = request_id
        logger.info(
            "http_request",
            method=request.method,
            path=request.url.path,
            status_code=response.status_code,
            duration_ms=duration_ms,
        )
        return response

    register_exception_handlers(app)
    app.include_router(api_v1_router, prefix=settings.api_v1_prefix)

    @app.get("/", include_in_schema=False)
    async def root() -> dict[str, str]:
        payload: dict[str, str] = {
            "service": settings.app_name,
            "health": f"{settings.api_v1_prefix}/health",
        }
        if docs_enabled:
            payload["docs"] = "/docs"
        return payload

    return app


app = create_app()
