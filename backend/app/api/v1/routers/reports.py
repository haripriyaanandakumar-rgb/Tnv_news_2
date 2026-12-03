"""Content moderation report creation, listing, review, and resolution endpoints."""

from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Body, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, require_editor
from app.db.session import get_db
from app.models.enums import ReportStatus, ReportTargetType
from app.models.user import User
from app.schemas.common import ErrorResponse
from app.schemas.moderation import (
    ReportCreateRequest,
    ReportListResponse,
    ReportOut,
    ReportResolveRequest,
    ReportReviewRequest,
)
from app.services import moderation_service

router = APIRouter(prefix="/reports", tags=["Moderation Reports"])


@router.post(
    "",
    response_model=ReportOut,
    status_code=status.HTTP_201_CREATED,
    summary="Submit a moderation report for a published article or comment",
    responses={
        400: {"model": ErrorResponse, "description": "Cannot report own content"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        404: {"model": ErrorResponse, "description": "Published article or comment not found"},
        409: {"model": ErrorResponse, "description": "Duplicate active report by this user"},
    },
)
async def create_report(
    payload: ReportCreateRequest,
    reporter: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ReportOut:
    """Allow an authenticated user to flag a published article or comment for review."""
    return await moderation_service.create_report(db, reporter=reporter, payload=payload)


# Static route MUST come before /{report_id}
@router.get(
    "/my",
    response_model=ReportListResponse,
    summary="List reports submitted by the current user",
    responses={401: {"model": ErrorResponse, "description": "Authentication required"}},
)
async def list_my_reports(
    status_filter: ReportStatus | None = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=20, ge=1, le=50),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ReportListResponse:
    """Return reports created by the authenticated user."""
    return await moderation_service.list_my_reports(
        db,
        reporter=current_user,
        status_filter=status_filter,
        page=page,
        limit=limit,
    )


@router.get(
    "",
    response_model=ReportListResponse,
    summary="List moderation reports (district-scoped for editors; all for admins)",
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Editor, Admin, or Super Admin role required"},
    },
)
async def list_reports(
    status_filter: ReportStatus | None = Query(default=None, alias="status"),
    target_type: ReportTargetType | None = Query(default=None),
    district_id: int | None = Query(default=None, ge=1),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=20, ge=1, le=50),
    actor: User = Depends(require_editor),
    db: AsyncSession = Depends(get_db),
) -> ReportListResponse:
    """List reports awaiting moderation review or already resolved."""
    return await moderation_service.list_reports(
        db,
        actor=actor,
        status_filter=status_filter,
        target_type=target_type,
        district_id=district_id,
        page=page,
        limit=limit,
    )


@router.get(
    "/{report_id}",
    response_model=ReportOut,
    summary="Get moderation report details",
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Insufficient permissions or unassigned district"},
        404: {"model": ErrorResponse, "description": "Report not found"},
    },
)
async def get_report_detail(
    report_id: UUID,
    actor: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ReportOut:
    """Retrieve a single report if owned by reporter or accessible to moderator."""
    return await moderation_service.get_report_detail(db, report_id=report_id, actor=actor)


@router.post(
    "/{report_id}/review",
    response_model=ReportOut,
    summary="Move an open report into under_review status",
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Moderator permission or district access required"},
        404: {"model": ErrorResponse, "description": "Report not found"},
        409: {"model": ErrorResponse, "description": "Report is not open"},
    },
)
async def review_report(
    report_id: UUID,
    payload: ReportReviewRequest | None = Body(default=None),
    actor: User = Depends(require_editor),
    db: AsyncSession = Depends(get_db),
) -> ReportOut:
    """Transition an open report to `under_review`."""
    return await moderation_service.review_report(
        db, report_id=report_id, actor=actor, payload=payload
    )


@router.post(
    "/{report_id}/resolve",
    response_model=ReportOut,
    summary="Resolve or dismiss an active report",
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Moderator permission, district access, or admin archive permission required"},
        404: {"model": ErrorResponse, "description": "Report not found"},
        409: {"model": ErrorResponse, "description": "Report is already closed"},
        422: {"model": ErrorResponse, "description": "Invalid moderation action for decision/target"},
    },
)
async def resolve_report(
    report_id: UUID,
    payload: ReportResolveRequest,
    background_tasks: BackgroundTasks,
    actor: User = Depends(require_editor),
    db: AsyncSession = Depends(get_db),
) -> ReportOut:
    """Resolve or dismiss a report and optionally delete the comment or archive the article."""
    return await moderation_service.resolve_report(
        db,
        report_id=report_id,
        actor=actor,
        payload=payload,
        background_tasks=background_tasks,
    )
