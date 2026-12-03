"""Authenticated user district subscription APIs."""

from fastapi import APIRouter, Depends, Path
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.user import User
from app.schemas.common import ErrorResponse
from app.schemas.notification import (
    DistrictSubscriptionActionResponse,
    DistrictSubscriptionListResponse,
    DistrictSubscriptionStatusResponse,
)
from app.services import subscription_service

router = APIRouter(prefix="/subscriptions/districts", tags=["Subscriptions"])


@router.get(
    "",
    response_model=DistrictSubscriptionListResponse,
    summary="List current user's district subscriptions",
    responses={401: {"model": ErrorResponse, "description": "Authentication required"}},
)
async def list_my_district_subscriptions(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> DistrictSubscriptionListResponse:
    """List active Tamil Nadu district subscriptions owned by the authenticated user."""
    return await subscription_service.list_user_district_subscriptions(db, user=current_user)


@router.get(
    "/{district_id}",
    response_model=DistrictSubscriptionStatusResponse,
    summary="Check subscription status for a district",
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        404: {"model": ErrorResponse, "description": "District not found"},
    },
)
async def check_district_subscription_status(
    district_id: int = Path(..., ge=1),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> DistrictSubscriptionStatusResponse:
    """Return whether the current user is actively subscribed to the given district."""
    return await subscription_service.get_district_subscription_status(
        db,
        user=current_user,
        district_id=district_id,
    )


@router.post(
    "/{district_id}",
    response_model=DistrictSubscriptionActionResponse,
    summary="Subscribe to a Tamil Nadu district",
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        404: {"model": ErrorResponse, "description": "District not found"},
    },
)
async def subscribe_district(
    district_id: int = Path(..., ge=1),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> DistrictSubscriptionActionResponse:
    """Idempotently subscribe the authenticated user to alerts for a district."""
    return await subscription_service.subscribe_to_district(
        db,
        user=current_user,
        district_id=district_id,
    )


@router.delete(
    "/{district_id}",
    response_model=DistrictSubscriptionActionResponse,
    summary="Unsubscribe from a Tamil Nadu district",
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        404: {"model": ErrorResponse, "description": "District not found"},
    },
)
async def unsubscribe_district(
    district_id: int = Path(..., ge=1),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> DistrictSubscriptionActionResponse:
    """Idempotently unsubscribe the authenticated user from a district."""
    return await subscription_service.unsubscribe_from_district(
        db,
        user=current_user,
        district_id=district_id,
    )
