"""Authenticated district subscriptions and public double-opt-in newsletter workflows."""

from __future__ import annotations

import secrets
from datetime import datetime, timezone

from fastapi import BackgroundTasks, status
from sqlalchemy import and_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import get_settings
from app.core.exceptions import AppException
from app.core.logging import get_logger
from app.core.rate_limit import newsletter_rate_limiter
from app.core.security import hash_token
from app.models.subscription import DistrictSubscription
from app.models.taxonomy import District
from app.models.user import User
from app.schemas.notification import (
    DistrictSubscriptionActionResponse,
    DistrictSubscriptionListResponse,
    DistrictSubscriptionOut,
    DistrictSubscriptionStatusResponse,
    NewsletterActionResponse,
    NewsletterSubscribeRequest,
    NewsletterSubscribeResponse,
)
from app.services.email_queue_service import enqueue_email_job, process_email_jobs_batch
from app.services.email_service import mask_email
from app.services.notification_service import (
    build_unsubscribe_url,
    derive_unsubscribe_raw_token,
)

logger = get_logger(__name__)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _build_confirm_url(raw_token: str) -> str:
    settings = get_settings()
    base = settings.API_BASE_URL.rstrip("/")
    return f"{base}{settings.API_V1_PREFIX}/newsletter/confirm?token={raw_token}"


async def _require_active_district(db: AsyncSession, district_id: int) -> District:
    """Verify the target district exists (active Tamil Nadu district) or raise 404."""
    district = await db.scalar(select(District).where(District.id == district_id))
    if district is None:
        raise AppException(
            message="District not found.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="district_not_found",
        )
    return district


def _to_district_sub_out(
    sub: DistrictSubscription,
    district: District,
) -> DistrictSubscriptionOut:
    return DistrictSubscriptionOut(
        id=sub.id,
        district_id=district.id,
        district_name=district.name,
        district_slug=district.slug,
        is_active=sub.is_active,
        subscribed_at=sub.consented_at or sub.created_at,
    )


async def _find_user_district_subscription(
    db: AsyncSession,
    *,
    user: User,
    district_id: int,
) -> DistrictSubscription | None:
    """Locate the current user's subscription row for a district without exposing others' rows."""
    sub = await db.scalar(
        select(DistrictSubscription).where(
            DistrictSubscription.user_id == user.id,
            DistrictSubscription.district_id == district_id,
        )
    )
    if sub is not None:
        return sub

    # Also match an orphan/anonymous row for the user's exact email if user_id was NULL.
    return await db.scalar(
        select(DistrictSubscription).where(
            DistrictSubscription.email == user.email.strip().lower(),
            DistrictSubscription.district_id == district_id,
            DistrictSubscription.user_id.is_(None),
        )
    )


async def subscribe_to_district(
    db: AsyncSession,
    *,
    user: User,
    district_id: int,
) -> DistrictSubscriptionActionResponse:
    """Idempotently subscribe the authenticated user to a Tamil Nadu district."""
    district = await _require_active_district(db, district_id)
    now = _utc_now()
    normalized_email = user.email.strip().lower()

    existing = await _find_user_district_subscription(
        db,
        user=user,
        district_id=district_id,
    )
    if existing is not None:
        if existing.is_active and existing.confirmed_at is not None:
            return DistrictSubscriptionActionResponse(
                message=f"Already subscribed to {district.name}.",
                district_id=district.id,
                district_name=district.name,
                district_slug=district.slug,
                is_subscribed=True,
                subscription=_to_district_sub_out(existing, district),
            )

        existing.user_id = user.id
        existing.email = normalized_email
        existing.is_active = True
        existing.consent_given = True
        existing.consented_at = now
        existing.confirmed_at = now
        existing.unsubscribed_at = None
        existing.confirmation_token_hash = None
        raw_unsub = derive_unsubscribe_raw_token(existing.id, now)
        existing.unsubscribe_token = hash_token(raw_unsub)
        await db.commit()
        await db.refresh(existing)
        return DistrictSubscriptionActionResponse(
            message=f"Subscribed to {district.name} successfully.",
            district_id=district.id,
            district_name=district.name,
            district_slug=district.slug,
            is_subscribed=True,
            subscription=_to_district_sub_out(existing, district),
        )

    # Guard against email collision if another account somehow owns that email (shouldn't happen).
    import uuid as _uuid

    new_id = _uuid.uuid4()
    raw_unsub = derive_unsubscribe_raw_token(new_id, now)
    sub = DistrictSubscription(
        id=new_id,
        user_id=user.id,
        email=normalized_email,
        district_id=district.id,
        is_active=True,
        consent_given=True,
        consented_at=now,
        confirmed_at=now,
        unsubscribe_token=hash_token(raw_unsub),
        unsubscribed_at=None,
    )
    db.add(sub)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        existing = await _find_user_district_subscription(
            db,
            user=user,
            district_id=district_id,
        )
        if existing is None:
            raise AppException(
                message="Could not subscribe to this district right now.",
                status_code=status.HTTP_409_CONFLICT,
                error_code="subscription_conflict",
            )
        return DistrictSubscriptionActionResponse(
            message=f"Already subscribed to {district.name}.",
            district_id=district.id,
            district_name=district.name,
            district_slug=district.slug,
            is_subscribed=existing.is_active,
            subscription=_to_district_sub_out(existing, district) if existing.is_active else None,
        )

    await db.refresh(sub)
    return DistrictSubscriptionActionResponse(
        message=f"Subscribed to {district.name} successfully.",
        district_id=district.id,
        district_name=district.name,
        district_slug=district.slug,
        is_subscribed=True,
        subscription=_to_district_sub_out(sub, district),
    )


async def unsubscribe_from_district(
    db: AsyncSession,
    *,
    user: User,
    district_id: int,
) -> DistrictSubscriptionActionResponse:
    """Idempotently unsubscribe the authenticated user from a district."""
    district = await _require_active_district(db, district_id)
    existing = await _find_user_district_subscription(
        db,
        user=user,
        district_id=district_id,
    )
    if existing is not None and existing.is_active:
        existing.is_active = False
        existing.unsubscribed_at = _utc_now()
        existing.confirmation_token_hash = None
        await db.commit()

    return DistrictSubscriptionActionResponse(
        message=f"Unsubscribed from {district.name}.",
        district_id=district.id,
        district_name=district.name,
        district_slug=district.slug,
        is_subscribed=False,
        subscription=None,
    )


async def list_user_district_subscriptions(
    db: AsyncSession,
    *,
    user: User,
) -> DistrictSubscriptionListResponse:
    """Return active district subscriptions owned by the authenticated user."""
    rows = (
        (
            await db.execute(
                select(DistrictSubscription)
                .options(selectinload(DistrictSubscription.district))
                .where(
                    DistrictSubscription.user_id == user.id,
                    DistrictSubscription.district_id.is_not(None),
                    DistrictSubscription.is_active.is_(True),
                    DistrictSubscription.unsubscribed_at.is_(None),
                )
                .order_by(DistrictSubscription.district_id.asc())
            )
        )
        .scalars()
        .all()
    )

    items = [
        _to_district_sub_out(sub, sub.district)
        for sub in rows
        if sub.district is not None
    ]
    return DistrictSubscriptionListResponse(items=items, total=len(items))


async def get_district_subscription_status(
    db: AsyncSession,
    *,
    user: User,
    district_id: int,
) -> DistrictSubscriptionStatusResponse:
    """Check whether the authenticated user has an active subscription to a district."""
    district = await _require_active_district(db, district_id)
    sub = await db.scalar(
        select(DistrictSubscription).where(
            DistrictSubscription.user_id == user.id,
            DistrictSubscription.district_id == district_id,
            DistrictSubscription.is_active.is_(True),
            DistrictSubscription.unsubscribed_at.is_(None),
        )
    )
    return DistrictSubscriptionStatusResponse(
        district_id=district.id,
        district_name=district.name,
        district_slug=district.slug,
        is_subscribed=sub is not None,
        subscription=_to_district_sub_out(sub, district) if sub is not None else None,
    )


# --- Public Newsletter Double-Opt-In & Secure Unsubscribe ---


async def newsletter_subscribe(
    db: AsyncSession,
    *,
    payload: NewsletterSubscribeRequest,
    client_ip: str,
    background_tasks: BackgroundTasks | None = None,
) -> NewsletterSubscribeResponse:
    """Handle public newsletter opt-in with consent, rate limiting, and hashed tokens."""
    newsletter_rate_limiter.check_and_record_ip(client_ip)

    district_name = ""
    if payload.district_id is not None:
        district = await _require_active_district(db, payload.district_id)
        district_name = district.name

    normalized_email = payload.email.strip().lower()
    if payload.district_id is None:
        existing = await db.scalar(
            select(DistrictSubscription).where(
                DistrictSubscription.email == normalized_email,
                DistrictSubscription.district_id.is_(None),
            )
        )
    else:
        existing = await db.scalar(
            select(DistrictSubscription).where(
                DistrictSubscription.email == normalized_email,
                DistrictSubscription.district_id == payload.district_id,
            )
        )

    settings = get_settings()
    uniform_response = (
        NewsletterSubscribeResponse(
            status="pending_confirmation",
            message="If this email address is eligible, a confirmation link has been sent.",
        )
        if settings.SMTP_ENABLED
        else NewsletterSubscribeResponse(
            status="email_delivery_disabled",
            message=(
                "Newsletter request recorded, but email delivery is currently disabled "
                "on this server so no confirmation email was sent."
            ),
        )
    )

    # Prevent duplicate active subscriptions AND avoid user/subscription enumeration.
    if (
        existing is not None
        and existing.is_active
        and existing.confirmed_at is not None
        and existing.unsubscribed_at is None
    ):
        logger.info(
            "Newsletter subscribe no-op for active subscription email=%s",
            mask_email(normalized_email),
        )
        return uniform_response

    now = _utc_now()
    raw_confirm_token = secrets.token_urlsafe(32)
    confirm_token_hash = hash_token(raw_confirm_token)

    if existing is None:
        import uuid as _uuid

        sub_id = _uuid.uuid4()
        raw_unsub_token = derive_unsubscribe_raw_token(sub_id, now)
        sub = DistrictSubscription(
            id=sub_id,
            user_id=None,
            email=normalized_email,
            district_id=payload.district_id,
            is_active=False,
            consent_given=True,
            consented_at=now,
            confirmed_at=None,
            confirmation_token_hash=confirm_token_hash,
            unsubscribe_token=hash_token(raw_unsub_token),
            unsubscribed_at=None,
        )
        db.add(sub)
    else:
        raw_unsub_token = derive_unsubscribe_raw_token(existing.id, now)
        existing.is_active = False
        existing.consent_given = True
        existing.consented_at = now
        existing.confirmed_at = None
        existing.unsubscribed_at = None
        existing.confirmation_token_hash = confirm_token_hash
        existing.unsubscribe_token = hash_token(raw_unsub_token)
        sub = existing

    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        return uniform_response

    await db.refresh(sub)

    try:
        job = await enqueue_email_job(
            db,
            recipient_email=normalized_email,
            template_name="newsletter_confirmation",
            context={
                "district_name": district_name,
                "confirm_url": _build_confirm_url(raw_confirm_token),
                "unsubscribe_url": build_unsubscribe_url(raw_unsub_token),
            },
            idempotency_key=f"nl-confirm:{sub.id}:{confirm_token_hash[:24]}",
            notification_id=None,
        )
        if job is not None and job.status == "pending" and background_tasks is not None:
            background_tasks.add_task(process_email_jobs_batch, [job.id])
    except Exception as exc:  # pragma: no cover - defensive safeguard
        await db.rollback()
        logger.warning("Failed to queue newsletter confirmation err=%s", type(exc).__name__)

    return uniform_response


async def newsletter_confirm(
    db: AsyncSession,
    *,
    token: str,
) -> NewsletterActionResponse:
    """Confirm a public newsletter subscription using a single-purpose hashed token."""
    cleaned_token = token.strip()
    if len(cleaned_token) < 16:
        raise AppException(
            message="Invalid or expired confirmation token.",
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code="invalid_confirmation_token",
        )

    token_hash = hash_token(cleaned_token)
    sub = await db.scalar(
        select(DistrictSubscription).where(
            DistrictSubscription.confirmation_token_hash == token_hash,
            DistrictSubscription.unsubscribed_at.is_(None),
        )
    )
    if sub is None:
        raise AppException(
            message="Invalid or expired confirmation token.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="invalid_confirmation_token",
        )

    if sub.confirmed_at is not None and sub.is_active:
        return NewsletterActionResponse(
            status="confirmed",
            message="Your newsletter subscription is already confirmed.",
        )

    sub.confirmed_at = _utc_now()
    sub.is_active = True
    await db.commit()

    return NewsletterActionResponse(
        status="confirmed",
        message="Your newsletter subscription has been confirmed.",
    )


async def newsletter_unsubscribe(
    db: AsyncSession,
    *,
    token: str,
) -> NewsletterActionResponse:
    """Idempotently unsubscribe an email without requiring login via hashed token lookup."""
    cleaned_token = token.strip()
    if len(cleaned_token) < 16:
        raise AppException(
            message="Invalid unsubscribe token.",
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code="invalid_unsubscribe_token",
        )

    token_hash = hash_token(cleaned_token)
    sub = await db.scalar(
        select(DistrictSubscription).where(
            DistrictSubscription.unsubscribe_token == token_hash
        )
    )
    if sub is None:
        raise AppException(
            message="Invalid or unknown unsubscribe token.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="invalid_unsubscribe_token",
        )

    if not sub.is_active and sub.unsubscribed_at is not None:
        return NewsletterActionResponse(
            status="unsubscribed",
            message="You have already been unsubscribed.",
        )

    sub.is_active = False
    sub.unsubscribed_at = _utc_now()
    sub.confirmation_token_hash = None
    await db.commit()

    return NewsletterActionResponse(
        status="unsubscribed",
        message="You have been unsubscribed from TNV News email updates.",
    )
