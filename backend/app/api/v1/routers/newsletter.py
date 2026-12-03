"""Public newsletter opt-in, double-opt-in confirmation, and unauthenticated unsubscribe APIs."""

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_client_ip
from app.db.session import get_db
from app.schemas.common import ErrorResponse
from app.schemas.notification import (
    NewsletterActionResponse,
    NewsletterSubscribeRequest,
    NewsletterSubscribeResponse,
)
from app.services import subscription_service

router = APIRouter(prefix="/newsletter", tags=["Newsletter"])


@router.post(
    "/subscribe",
    response_model=NewsletterSubscribeResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Request newsletter subscription with explicit consent",
    responses={
        404: {"model": ErrorResponse, "description": "District not found"},
        422: {"model": ErrorResponse, "description": "Validation error or consent missing"},
        429: {"model": ErrorResponse, "description": "Rate limit exceeded"},
    },
)
async def subscribe_newsletter(
    payload: NewsletterSubscribeRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
) -> NewsletterSubscribeResponse:
    """Register newsletter opt-in request (requires explicit consent and email confirmation)."""
    return await subscription_service.newsletter_subscribe(
        db,
        payload=payload,
        client_ip=get_client_ip(request),
        background_tasks=background_tasks,
    )


@router.get(
    "/confirm",
    response_model=NewsletterActionResponse,
    summary="Confirm newsletter subscription token",
    responses={
        400: {"model": ErrorResponse, "description": "Malformed confirmation token"},
        404: {"model": ErrorResponse, "description": "Invalid or expired confirmation token"},
    },
)
async def confirm_newsletter(
    token: str = Query(..., min_length=1, max_length=256),
    db: AsyncSession = Depends(get_db),
) -> NewsletterActionResponse:
    """Confirm a pending newsletter subscription using its single-purpose confirmation token."""
    return await subscription_service.newsletter_confirm(db, token=token)


@router.get(
    "/unsubscribe",
    response_model=NewsletterActionResponse,
    summary="Unsubscribe from newsletter and district email alerts",
    responses={
        400: {"model": ErrorResponse, "description": "Malformed unsubscribe token"},
        404: {"model": ErrorResponse, "description": "Invalid unsubscribe token"},
    },
)
async def unsubscribe_newsletter(
    token: str = Query(..., min_length=1, max_length=256),
    db: AsyncSession = Depends(get_db),
) -> NewsletterActionResponse:
    """Idempotently unsubscribe using the hashed email unsubscribe token (no login required)."""
    return await subscription_service.newsletter_unsubscribe(db, token=token)
