"""Engagement endpoints: likes, bookmarks, threaded comments, and deduplicated view tracking."""

from uuid import UUID

from fastapi import APIRouter, Body, Depends, Header, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_client_ip, get_current_user, get_optional_current_user
from app.db.session import get_db
from app.models.user import User
from app.schemas.common import ErrorResponse
from app.schemas.engagement import (
    BookmarkStatusResponse,
    CommentCreateRequest,
    CommentDeleteResponse,
    CommentListResponse,
    CommentOut,
    CommentUpdateRequest,
    LikeStatusResponse,
    ViewTrackRequest,
    ViewTrackResponse,
)
from app.services import engagement_service

router = APIRouter(tags=["Engagement & Comments"])


# --- Likes ---


@router.post(
    "/articles/{article_id}/like",
    response_model=LikeStatusResponse,
    summary="Like a published article",
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        404: {"model": ErrorResponse, "description": "Published article not found"},
    },
)
async def like_article(
    article_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> LikeStatusResponse:
    """Record one like for the current user on a published article."""
    return await engagement_service.like_article(db, article_id=article_id, user=current_user)


@router.delete(
    "/articles/{article_id}/like",
    response_model=LikeStatusResponse,
    summary="Remove like from a published article",
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        404: {"model": ErrorResponse, "description": "Published article not found"},
    },
)
async def unlike_article(
    article_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> LikeStatusResponse:
    """Remove the current user's like if present (safe on repeated calls)."""
    return await engagement_service.unlike_article(db, article_id=article_id, user=current_user)


# --- Bookmarks ---


@router.post(
    "/articles/{article_id}/bookmark",
    response_model=BookmarkStatusResponse,
    summary="Bookmark a published article",
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        404: {"model": ErrorResponse, "description": "Published article not found"},
    },
)
async def bookmark_article(
    article_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> BookmarkStatusResponse:
    """Save a published article to the current user's bookmarks."""
    return await engagement_service.bookmark_article(db, article_id=article_id, user=current_user)


@router.delete(
    "/articles/{article_id}/bookmark",
    response_model=BookmarkStatusResponse,
    summary="Remove article bookmark",
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
    },
)
async def remove_bookmark(
    article_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> BookmarkStatusResponse:
    """Remove a bookmark belonging to the current user."""
    return await engagement_service.remove_bookmark(db, article_id=article_id, user=current_user)


# --- Threaded Comments ---


@router.get(
    "/articles/{article_id}/comments",
    response_model=CommentListResponse,
    summary="List comments on a published article",
    responses={404: {"model": ErrorResponse, "description": "Published article not found"}},
)
async def list_comments(
    article_id: UUID,
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
) -> CommentListResponse:
    """List chronological comments preserving soft-deleted parent placeholders that have replies."""
    return await engagement_service.list_article_comments(
        db, article_id=article_id, page=page, limit=limit
    )


@router.post(
    "/articles/{article_id}/comments",
    response_model=CommentOut,
    status_code=status.HTTP_201_CREATED,
    summary="Post a comment or reply on a published article",
    responses={
        400: {"model": ErrorResponse, "description": "Parent comment belongs to another article"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        404: {"model": ErrorResponse, "description": "Published article or parent comment not found"},
        409: {"model": ErrorResponse, "description": "Cannot reply to deleted/hidden comment"},
    },
)
async def create_comment(
    article_id: UUID,
    payload: CommentCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CommentOut:
    """Create a top-level comment or threaded reply (`parent_id`) on a published article."""
    return await engagement_service.create_comment(
        db, article_id=article_id, user=current_user, payload=payload
    )


@router.patch(
    "/comments/{comment_id}",
    response_model=CommentOut,
    summary="Edit own comment",
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Only the comment author can edit"},
        404: {"model": ErrorResponse, "description": "Comment not found"},
        409: {"model": ErrorResponse, "description": "Deleted comment cannot be edited"},
    },
)
async def update_comment(
    comment_id: UUID,
    payload: CommentUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CommentOut:
    """Update content of the authenticated user's own non-deleted comment."""
    return await engagement_service.update_comment(
        db, comment_id=comment_id, user=current_user, payload=payload
    )


@router.delete(
    "/comments/{comment_id}",
    response_model=CommentDeleteResponse,
    summary="Soft-delete a comment",
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Insufficient permissions or unassigned district"},
        404: {"model": ErrorResponse, "description": "Comment not found"},
    },
)
async def delete_comment(
    comment_id: UUID,
    actor: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CommentDeleteResponse:
    """Soft-delete a comment (author, assigned editor, admin, or super_admin) while preserving replies."""
    return await engagement_service.delete_comment(db, comment_id=comment_id, actor=actor)


# --- Article View Tracking ---


@router.post(
    "/articles/{article_id}/view",
    response_model=ViewTrackResponse,
    summary="Track an article read/view event with deduplication",
    responses={404: {"model": ErrorResponse, "description": "Published article not found"}},
)
async def track_article_view(
    article_id: UUID,
    request: Request,
    payload: ViewTrackRequest | None = Body(default=None),
    x_viewer_session: str | None = Header(default=None, alias="X-Viewer-Session", max_length=128),
    current_user: User | None = Depends(get_optional_current_user),
    db: AsyncSession = Depends(get_db),
) -> ViewTrackResponse:
    """Record a view for authenticated or anonymous readers with 15-minute deduplication."""
    client_ip = get_client_ip(request)
    user_agent = request.headers.get("user-agent", "")
    return await engagement_service.track_article_view(
        db,
        article_id=article_id,
        user=current_user,
        client_ip=client_ip,
        user_agent=user_agent,
        viewer_session_hint=x_viewer_session,
        payload=payload,
    )
