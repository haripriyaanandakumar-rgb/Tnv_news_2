"""Authenticated user in-app notifications and notification preference endpoints."""

from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.user import User
from app.schemas.common import ErrorResponse
from app.schemas.notification import (
    MarkAllReadResponse,
    NotificationDeleteResponse,
    NotificationListResponse,
    NotificationOut,
    NotificationPreferencesOut,
    NotificationPreferencesUpdateRequest,
    UnreadCountResponse,
)
from app.services import notification_service

router = APIRouter(prefix="/notifications", tags=["Notifications & Preferences"])


# Static routes MUST be defined before dynamic /{notification_id} routes.


@router.get(
    "",
    response_model=NotificationListResponse,
    summary="List current user's notifications with pagination and filtering",
    responses={401: {"model": ErrorResponse, "description": "Authentication required"}},
)
async def list_notifications(
    is_read: bool | None = Query(default=None, description="Filter by read/unread state"),
    type: str | None = Query(default=None, max_length=50, description="Filter by notification type"),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=20, ge=1, le=50),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> NotificationListResponse:
    """Return newest-first notifications owned exclusively by the authenticated user."""
    return await notification_service.list_notifications(
        db,
        user=current_user,
        is_read=is_read,
        notif_type=type,
        page=page,
        limit=limit,
    )


@router.get(
    "/unread-count",
    response_model=UnreadCountResponse,
    summary="Get unread notification count",
    responses={401: {"model": ErrorResponse, "description": "Authentication required"}},
)
async def get_unread_count(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> UnreadCountResponse:
    """Return the authenticated user's total unread notification count."""
    return await notification_service.get_unread_count(db, user=current_user)


@router.get(
    "/preferences",
    response_model=NotificationPreferencesOut,
    summary="Get user notification preferences",
    responses={401: {"model": ErrorResponse, "description": "Authentication required"}},
)
async def get_notification_preferences(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> NotificationPreferencesOut:
    """Return the authenticated user's notification channel and category preferences."""
    return await notification_service.get_user_preferences(db, user=current_user)


@router.patch(
    "/preferences",
    response_model=NotificationPreferencesOut,
    summary="Update user notification preferences",
    responses={401: {"model": ErrorResponse, "description": "Authentication required"}},
)
async def update_notification_preferences(
    payload: NotificationPreferencesUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> NotificationPreferencesOut:
    """Update non-essential in-app/email notification toggles for the current user."""
    return await notification_service.update_user_preferences(
        db,
        user=current_user,
        payload=payload,
    )


@router.patch(
    "/read-all",
    response_model=MarkAllReadResponse,
    summary="Mark all user notifications as read",
    responses={401: {"model": ErrorResponse, "description": "Authentication required"}},
)
async def mark_all_notifications_read(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> MarkAllReadResponse:
    """Mark every unread notification belonging to the current user as read."""
    return await notification_service.mark_all_notifications_read(db, user=current_user)


@router.patch(
    "/{notification_id}/read",
    response_model=NotificationOut,
    summary="Mark one notification as read",
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Notification belongs to another user"},
        404: {"model": ErrorResponse, "description": "Notification not found"},
    },
)
async def mark_notification_read(
    notification_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> NotificationOut:
    """Mark a single notification owned by the current user as read."""
    return await notification_service.mark_notification_read(
        db,
        user=current_user,
        notification_id=notification_id,
    )


@router.delete(
    "/{notification_id}",
    response_model=NotificationDeleteResponse,
    summary="Delete a notification",
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Notification belongs to another user"},
        404: {"model": ErrorResponse, "description": "Notification not found"},
    },
)
async def delete_notification(
    notification_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> NotificationDeleteResponse:
    """Delete a notification owned by the authenticated user."""
    return await notification_service.delete_notification(
        db,
        user=current_user,
        notification_id=notification_id,
    )
