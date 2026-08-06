"""
GET /health -- liveness/readiness check.

Single responsibility: expose a router with one endpoint that confirms
the process is alive and accepting requests. No business logic lives here.
"""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel


class HealthResponse(BaseModel):
    """Response body for the /health endpoint."""

    status: str


router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse, summary="Liveness check")
def get_health() -> HealthResponse:
    """Return a static ok status to confirm the service is running."""
    return HealthResponse(status="ok")
