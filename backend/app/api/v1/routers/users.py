"""Authenticated user self-profile, saved bookmarks, and reading analytics endpoints."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.user import User
from app.schemas.common import ErrorResponse
from app.schemas.engagement import BookmarkListResponse
from app.schemas.user import (
    UserProfileOut,
    UserProfileUpdateRequest,
    UserReadingAnalyticsOut,
)
from app.services import engagement_service, user_service

router = APIRouter(prefix="/users/me", tags=["Users - Profile & Analytics"])


@router.get(
    "/profile",
    response_model=UserProfileOut,
    summary="Get authenticated user profile",
    responses={401: {"model": ErrorResponse, "description": "Authentication required"}},
)
async def get_my_profile(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> UserProfileOut:
    """Return the authenticated user's profile without sensitive security fields."""
    return await user_service.get_my_profile(db, current_user)


@router.patch(
    "/profile",
    response_model=UserProfileOut,
    summary="Update permitted self-profile fields",
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        404: {"model": ErrorResponse, "description": "Preferred district not found"},
    },
)
async def update_my_profile(
    payload: UserProfileUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> UserProfileOut:
    """Update `full_name`, `bio`, `avatar_url`, or `preferred_district_id` only."""
    return await user_service.update_my_profile(db, user=current_user, payload=payload)


@router.get(
    "/bookmarks",
    response_model=BookmarkListResponse,
    summary="List authenticated user's saved bookmarks",
    responses={401: {"model": ErrorResponse, "description": "Authentication required"}},
)
async def get_my_bookmarks(
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=12, ge=1, le=50),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> BookmarkListResponse:
    """List publicly visible articles bookmarked by the current user, newest first."""
    return await engagement_service.list_user_bookmarks(
        db, user=current_user, page=page, limit=limit
    )


@router.get(
    "/analytics",
    response_model=UserReadingAnalyticsOut,
    summary="Get authenticated user's personal reading analytics",
    responses={401: {"model": ErrorResponse, "description": "Authentication required"}},
)
async def get_my_analytics(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> UserReadingAnalyticsOut:
    """Return aggregated views, likes, bookmarks, comments, top districts/categories, and recent reads."""
    return await user_service.get_my_reading_analytics(db, user=current_user)
