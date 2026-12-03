"""Public breaking-news ticker feed and RBAC/district-scoped breaking-news curation APIs."""

from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_optional_current_user, require_editor
from app.db.session import get_db
from app.models.user import User
from app.schemas.common import ErrorResponse
from app.schemas.notification import (
    BreakingNewsCreateRequest,
    BreakingNewsListResponse,
    BreakingNewsOut,
    BreakingNewsUpdateRequest,
)
from app.services import breaking_news_service

router = APIRouter(prefix="/breaking-news", tags=["Breaking News"])


@router.get(
    "",
    response_model=BreakingNewsListResponse,
    summary="List active breaking news items (or active & inactive for moderators)",
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required for inactive alerts"},
        403: {"model": ErrorResponse, "description": "Editor or Admin role required for inactive alerts"},
    },
)
async def list_breaking_news(
    district_id: int | None = Query(default=None, ge=1),
    include_inactive: bool = Query(
        default=False,
        description="Editors/Admins only: include inactive alerts for management.",
    ),
    is_active: bool | None = Query(
        default=None,
        description="Editors/Admins only when false: filter alerts by active state.",
    ),
    include_expired: bool = Query(
        default=False,
        description="Editors/Admins only: include expired alerts in management view.",
    ),
    current_user: User | None = Depends(get_optional_current_user),
    db: AsyncSession = Depends(get_db),
) -> BreakingNewsListResponse:
    """List active non-expired ticker items publicly, or active/inactive alerts for moderators."""
    return await breaking_news_service.list_active_breaking_news(
        db,
        current_user=current_user,
        district_id=district_id,
        include_inactive=include_inactive,
        is_active_filter=is_active,
        include_expired=include_expired,
    )


@router.post(
    "",
    response_model=BreakingNewsOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create a breaking news alert (district-scoped for editors, global for admins)",
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Insufficient permissions or unassigned district"},
        404: {"model": ErrorResponse, "description": "District or article not found"},
        409: {"model": ErrorResponse, "description": "Linked article must be published"},
    },
)
async def create_breaking_news(
    payload: BreakingNewsCreateRequest,
    background_tasks: BackgroundTasks,
    actor: User = Depends(require_editor),
    db: AsyncSession = Depends(get_db),
) -> BreakingNewsOut:
    """Create a breaking news ticker item and notify eligible subscribers if active."""
    return await breaking_news_service.create_breaking_news(
        db,
        actor=actor,
        payload=payload,
        background_tasks=background_tasks,
    )


@router.patch(
    "/{breaking_id}",
    response_model=BreakingNewsOut,
    summary="Update or activate/deactivate a breaking news alert",
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Insufficient permissions or unassigned district"},
        404: {"model": ErrorResponse, "description": "Breaking news item or district not found"},
    },
)
async def update_breaking_news(
    breaking_id: UUID,
    payload: BreakingNewsUpdateRequest,
    background_tasks: BackgroundTasks,
    actor: User = Depends(require_editor),
    db: AsyncSession = Depends(get_db),
) -> BreakingNewsOut:
    """Update or activate a breaking news item, triggering subscriber alerts on activation."""
    return await breaking_news_service.update_breaking_news(
        db,
        breaking_id=breaking_id,
        actor=actor,
        payload=payload,
        background_tasks=background_tasks,
    )
