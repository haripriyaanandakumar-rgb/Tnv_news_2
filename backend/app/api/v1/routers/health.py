"""Health check endpoint."""

from datetime import datetime, timezone

from fastapi import APIRouter
from pydantic import BaseModel

from app.core.config import get_settings

router = APIRouter(tags=["Health"])


class HealthResponse(BaseModel):
    """Response schema for the service health endpoint."""

    status: str
    service: str
    version: str
    environment: str
    database: str
    timestamp: str


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Service health check",
    description="Returns service status, active environment, and database readiness.",
)
async def health_check() -> HealthResponse:
    """Verify the FastAPI server is running and responsive."""
    settings = get_settings()
    db_status = "configured" if settings.DATABASE_URL else "not_configured"
    return HealthResponse(
        status="ok",
        service=settings.APP_NAME,
        version=settings.APP_VERSION,
        environment=settings.APP_ENV,
        database=db_status,
        timestamp=datetime.now(timezone.utc).isoformat(),
    )
