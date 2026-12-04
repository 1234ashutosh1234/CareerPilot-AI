"""Common API response and health schemas."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class HealthCheckResponse(BaseModel):
    """Response returned by health check endpoints."""

    status: Literal["ok", "degraded"]
    service: str
    environment: str
    database: Literal["connected", "disconnected"]
    timestamp: datetime


class MessageResponse(BaseModel):
    """Generic status message response."""

    message: str
