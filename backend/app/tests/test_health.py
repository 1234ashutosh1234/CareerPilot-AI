"""Health check and OpenAPI documentation tests."""

import pytest
from httpx import AsyncClient

from app.api.v1 import health as health_module


@pytest.mark.asyncio
async def test_health_live(client: AsyncClient) -> None:
    response = await client.get("/api/v1/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "alive"}
    assert "X-Request-ID" in response.headers


@pytest.mark.asyncio
async def test_health_and_ready_when_db_connected(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def mock_db_ok() -> bool:
        return True

    monkeypatch.setattr(health_module, "check_database_health", mock_db_ok)

    health_resp = await client.get("/api/v1/health")
    assert health_resp.status_code == 200
    body = health_resp.json()
    assert body["status"] == "ok"
    assert body["database"] == "connected"

    ready_resp = await client.get("/api/v1/health/ready")
    assert ready_resp.status_code == 200
    assert ready_resp.json()["database"] == "connected"


@pytest.mark.asyncio
async def test_health_ready_returns_503_when_db_down(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def mock_db_down() -> bool:
        return False

    monkeypatch.setattr(health_module, "check_database_health", mock_db_down)

    ready_resp = await client.get("/api/v1/health/ready")
    assert ready_resp.status_code == 503
    assert ready_resp.json()["status"] == "degraded"
    assert ready_resp.json()["database"] == "disconnected"


@pytest.mark.asyncio
async def test_swagger_and_openapi_available(client: AsyncClient) -> None:
    docs_resp = await client.get("/docs")
    assert docs_resp.status_code == 200
    assert "Swagger UI" in docs_resp.text

    schema_resp = await client.get("/api/v1/openapi.json")
    assert schema_resp.status_code == 200
    schema = schema_resp.json()
    assert schema["info"]["title"] == "CareerPilot AI"
    assert "/api/v1/auth/register" in schema["paths"]
    assert "/api/v1/health" in schema["paths"]
