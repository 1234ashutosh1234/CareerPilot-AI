"""Health check endpoints for liveness and database readiness."""

from fastapi import APIRouter, status
from fastapi.responses import JSONResponse

from app.core.config import get_settings
from app.database.session import check_database_health
from app.schemas.common import HealthCheckResponse
from app.utils import utc_now

router = APIRouter(prefix="/health", tags=["Health"])


@router.get(
    "",
    response_model=HealthCheckResponse,
    summary="Overall service and database health",
)
async def health_check() -> HealthCheckResponse:
    """Return service status along with PostgreSQL connectivity status."""
    settings = get_settings()
    db_ok = await check_database_health()
    return HealthCheckResponse(
        status="ok" if db_ok else "degraded",
        service=settings.app_name,
        environment=settings.app_env,
        database="connected" if db_ok else "disconnected",
        timestamp=utc_now(),
    )


@router.get("/live", summary="Liveness probe")
async def liveness_probe() -> dict[str, str]:
    """Verify the FastAPI process is alive."""
    return {"status": "alive"}


@router.get(
    "/ready",
    response_model=HealthCheckResponse,
    summary="Readiness probe",
)
async def readiness_probe() -> JSONResponse:
    """Return 200 only when the database connection succeeds."""
    settings = get_settings()
    db_ok = await check_database_health()
    payload = HealthCheckResponse(
        status="ok" if db_ok else "degraded",
        service=settings.app_name,
        environment=settings.app_env,
        database="connected" if db_ok else "disconnected",
        timestamp=utc_now(),
    )
    http_status = status.HTTP_200_OK if db_ok else status.HTTP_503_SERVICE_UNAVAILABLE
    return JSONResponse(status_code=http_status, content=payload.model_dump(mode="json"))
