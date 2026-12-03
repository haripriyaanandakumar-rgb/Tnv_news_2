"""In-app notification APIs, user notification preferences, and post-commit workflow triggers."""

from __future__ import annotations

import hashlib
import hmac
import math
from datetime import datetime, timezone
from typing import Any, Literal
from uuid import UUID

from fastapi import BackgroundTasks, status
from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import get_settings
from app.core.exceptions import AppException
from app.core.logging import get_logger
from app.core.security import hash_token
from app.models.article import Article
from app.models.curation import BreakingNews
from app.models.enums import EPaperStatus, UserRole
from app.models.epaper import EPaperEdition
from app.models.subscription import (
    DistrictSubscription,
    Notification,
    UserNotificationPreference,
)
from app.models.taxonomy import EditorDistrictAssignment
from app.models.user import User
from app.schemas.notification import (
    MarkAllReadResponse,
    NotificationDeleteResponse,
    NotificationListResponse,
    NotificationOut,
    NotificationPreferencesOut,
    NotificationPreferencesUpdateRequest,
    UnreadCountResponse,
)
from app.services.email_queue_service import enqueue_email_job, process_email_jobs_batch

logger = get_logger(__name__)

NotificationCategory = Literal["editorial", "district", "breaking", "security"]

ESSENTIAL_SECURITY_TYPES = frozenset(
    {
        "password_changed",
        "role_updated",
        "account_status_updated",
        "security_alert",
    }
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def derive_unsubscribe_raw_token(subscription_id: UUID, anchor_timestamp: datetime) -> str:
    """Derive an unguessable per-subscription unsubscribe token without storing raw tokens in DB."""
    settings = get_settings()
    secret = settings.JWT_SECRET_KEY.get_secret_value().encode("utf-8")
    msg = f"tnv-unsub:{subscription_id.hex}:{anchor_timestamp.isoformat()}".encode("utf-8")
    return hmac.new(secret, msg, hashlib.sha256).hexdigest()


def build_unsubscribe_url(raw_token: str) -> str:
    """Construct the public one-click unsubscribe URL."""
    settings = get_settings()
    base = settings.API_BASE_URL.rstrip("/")
    return f"{base}{settings.API_V1_PREFIX}/newsletter/unsubscribe?token={raw_token}"


def build_article_url(slug: str | None) -> str:
    """Construct a safe frontend article link when slug is available."""
    if not slug:
        return ""
    settings = get_settings()
    base = settings.PUBLIC_BASE_URL.rstrip("/")
    return f"{base}/article/{slug}"


def _schedule_email_jobs(
    background_tasks: BackgroundTasks | None,
    job_ids: list[UUID],
) -> None:
    """Register non-blocking background delivery when BackgroundTasks is attached."""
    if background_tasks is not None and job_ids:
        background_tasks.add_task(process_email_jobs_batch, job_ids)


# --- User Notification Preferences ---


async def _get_preferences_map(
    db: AsyncSession,
    user_ids: list[UUID],
) -> dict[UUID, UserNotificationPreference]:
    """Batch-load UserNotificationPreference rows without N+1 queries."""
    if not user_ids:
        return {}
    rows = (
        await db.execute(
            select(UserNotificationPreference).where(
                UserNotificationPreference.user_id.in_(user_ids)
            )
        )
    ).scalars().all()
    return {row.user_id: row for row in rows}


def _prefs_to_flags(pref: UserNotificationPreference | None) -> tuple[bool, bool, bool, bool, bool]:
    """Return (in_app, email, district_alerts, breaking_news, editorial_updates)."""
    if pref is None:
        return True, True, True, True, True
    return (
        pref.in_app_enabled,
        pref.email_enabled,
        pref.district_alerts_enabled,
        pref.breaking_news_enabled,
        pref.editorial_updates_enabled,
    )


def _allows_delivery(
    pref: UserNotificationPreference | None,
    *,
    category: NotificationCategory,
    is_essential: bool,
) -> tuple[bool, bool]:
    """Evaluate (allow_in_app, allow_email) while preserving essential security messages."""
    if is_essential or category == "security":
        return True, True

    in_app, email, district_ok, breaking_ok, editorial_ok = _prefs_to_flags(pref)
    category_ok = {
        "editorial": editorial_ok,
        "district": district_ok,
        "breaking": breaking_ok,
    }[category]
    return bool(in_app and category_ok), bool(email and category_ok)


async def get_user_preferences(
    db: AsyncSession,
    *,
    user: User,
) -> NotificationPreferencesOut:
    """Return the authenticated user's notification preferences (or sensible defaults)."""
    pref = await db.scalar(
        select(UserNotificationPreference).where(
            UserNotificationPreference.user_id == user.id
        )
    )
    if pref is None:
        return NotificationPreferencesOut()
    return NotificationPreferencesOut(
        in_app_enabled=pref.in_app_enabled,
        email_enabled=pref.email_enabled,
        district_alerts_enabled=pref.district_alerts_enabled,
        breaking_news_enabled=pref.breaking_news_enabled,
        editorial_updates_enabled=pref.editorial_updates_enabled,
        updated_at=pref.updated_at,
    )


async def update_user_preferences(
    db: AsyncSession,
    *,
    user: User,
    payload: NotificationPreferencesUpdateRequest,
) -> NotificationPreferencesOut:
    """Update only the authenticated user's notification preferences."""
    pref = await db.scalar(
        select(UserNotificationPreference).where(
            UserNotificationPreference.user_id == user.id
        )
    )
    if pref is None:
        pref = UserNotificationPreference(user_id=user.id)
        db.add(pref)

    fields_set = payload.model_fields_set
    for field_name in (
        "in_app_enabled",
        "email_enabled",
        "district_alerts_enabled",
        "breaking_news_enabled",
        "editorial_updates_enabled",
    ):
        if field_name in fields_set:
            val = getattr(payload, field_name)
            if val is not None:
                setattr(pref, field_name, val)

    await db.commit()
    await db.refresh(pref)
    return NotificationPreferencesOut(
        in_app_enabled=pref.in_app_enabled,
        email_enabled=pref.email_enabled,
        district_alerts_enabled=pref.district_alerts_enabled,
        breaking_news_enabled=pref.breaking_news_enabled,
        editorial_updates_enabled=pref.editorial_updates_enabled,
        updated_at=pref.updated_at,
    )


# --- In-App Notifications APIs ---


async def list_notifications(
    db: AsyncSession,
    *,
    user: User,
    is_read: bool | None = None,
    notif_type: str | None = None,
    page: int = 1,
    limit: int = 20,
) -> NotificationListResponse:
    """List the authenticated user's notifications, newest first, with unread count."""
    filters = [Notification.user_id == user.id]
    if is_read is not None:
        filters.append(Notification.is_read.is_(is_read))
    if notif_type:
        filters.append(Notification.type == notif_type.strip())

    total = (
        await db.scalar(
            select(func.count()).select_from(Notification).where(and_(*filters))
        )
    ) or 0
    unread_count = (
        await db.scalar(
            select(func.count())
            .select_from(Notification)
            .where(Notification.user_id == user.id, Notification.is_read.is_(False))
        )
    ) or 0

    rows = (
        (
            await db.execute(
                select(Notification)
                .where(and_(*filters))
                .order_by(Notification.created_at.desc(), Notification.id.desc())
                .offset((page - 1) * limit)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    pages = math.ceil(total / limit) if total > 0 else 0
    return NotificationListResponse(
        items=[NotificationOut.model_validate(item) for item in rows],
        total=int(total),
        unread_count=int(unread_count),
        page=page,
        limit=limit,
        pages=pages,
    )


async def get_unread_count(db: AsyncSession, *, user: User) -> UnreadCountResponse:
    """Return unread in-app notification count for the authenticated user."""
    unread = (
        await db.scalar(
            select(func.count())
            .select_from(Notification)
            .where(Notification.user_id == user.id, Notification.is_read.is_(False))
        )
    ) or 0
    return UnreadCountResponse(unread_count=int(unread))


async def mark_notification_read(
    db: AsyncSession,
    *,
    user: User,
    notification_id: UUID,
) -> NotificationOut:
    """Mark one notification owned by the current user as read (idempotent)."""
    notif = await db.scalar(select(Notification).where(Notification.id == notification_id))
    if notif is None:
        raise AppException(
            message="Notification not found.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="notification_not_found",
        )
    if notif.user_id != user.id:
        raise AppException(
            message="You do not have permission to access this notification.",
            status_code=status.HTTP_403_FORBIDDEN,
            error_code="notification_ownership_forbidden",
        )

    if not notif.is_read:
        notif.is_read = True
        await db.commit()
        await db.refresh(notif)

    return NotificationOut.model_validate(notif)


async def mark_all_notifications_read(
    db: AsyncSession,
    *,
    user: User,
) -> MarkAllReadResponse:
    """Mark all unread notifications belonging to the authenticated user as read."""
    result = await db.execute(
        update(Notification)
        .where(Notification.user_id == user.id, Notification.is_read.is_(False))
        .values(is_read=True)
    )
    await db.commit()
    marked = int(result.rowcount or 0)
    return MarkAllReadResponse(
        marked_count=marked,
        unread_count=0,
        message="All notifications marked as read.",
    )


async def delete_notification(
    db: AsyncSession,
    *,
    user: User,
    notification_id: UUID,
) -> NotificationDeleteResponse:
    """Delete an eligible notification owned by the current user."""
    notif = await db.scalar(select(Notification).where(Notification.id == notification_id))
    if notif is None:
        raise AppException(
            message="Notification not found.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="notification_not_found",
        )
    if notif.user_id != user.id:
        raise AppException(
            message="You do not have permission to delete this notification.",
            status_code=status.HTTP_403_FORBIDDEN,
            error_code="notification_ownership_forbidden",
        )

    await db.execute(delete(Notification).where(Notification.id == notification_id))
    await db.commit()
    return NotificationDeleteResponse(
        notification_id=notification_id,
        deleted=True,
        message="Notification deleted.",
    )


# --- Post-Commit Notification & Email Dispatch Helpers ---


async def _create_in_app_notification_dedup(
    db: AsyncSession,
    *,
    user_id: UUID,
    notif_type: str,
    title: str,
    message: str,
    article_id: UUID | None,
) -> Notification | None:
    """Insert a Notification row unless an identical one already exists."""
    conds = [
        Notification.user_id == user_id,
        Notification.type == notif_type,
        Notification.message == message,
    ]
    if article_id is not None:
        conds.append(Notification.article_id == article_id)
    else:
        conds.append(Notification.article_id.is_(None))

    existing = await db.scalar(select(Notification).where(and_(*conds)))
    if existing is not None:
        return None

    notif = Notification(
        user_id=user_id,
        type=notif_type,
        title=title[:180],
        message=message,
        article_id=article_id,
    )
    db.add(notif)
    await db.flush()
    return notif


async def _notify_single_user(
    db: AsyncSession,
    *,
    recipient: User | None,
    category: NotificationCategory,
    notif_type: str,
    title: str,
    message: str,
    article_id: UUID | None = None,
    email_template: str | None = None,
    email_context: dict[str, Any] | None = None,
    email_idempotency_key: str | None = None,
    background_tasks: BackgroundTasks | None = None,
) -> None:
    """Safely notify one active, non-anonymized user post-commit without disrupting workflows."""
    if recipient is None or not recipient.is_active or recipient.is_anonymized:
        return

    is_essential = notif_type in ESSENTIAL_SECURITY_TYPES
    try:
        prefs_map = await _get_preferences_map(db, [recipient.id])
        allow_in_app, allow_email = _allows_delivery(
            prefs_map.get(recipient.id),
            category=category,
            is_essential=is_essential,
        )

        created_notif: Notification | None = None
        if allow_in_app:
            created_notif = await _create_in_app_notification_dedup(
                db,
                user_id=recipient.id,
                notif_type=notif_type,
                title=title,
                message=message,
                article_id=article_id,
            )
            await db.commit()

        if allow_email and email_template and email_idempotency_key:
            job = await enqueue_email_job(
                db,
                recipient_email=recipient.email,
                template_name=email_template,
                context=email_context or {},
                idempotency_key=email_idempotency_key,
                notification_id=created_notif.id if created_notif else None,
            )
            if job is not None and job.status == "pending":
                _schedule_email_jobs(background_tasks, [job.id])
    except Exception as exc:  # pragma: no cover - defensive post-commit guard
        await db.rollback()
        logger.warning(
            "Post-commit notification error type=%s article_id=%s err=%s",
            notif_type,
            article_id,
            type(exc).__name__,
        )


async def notify_article_submitted(
    db: AsyncSession,
    *,
    article: Article,
    event_id: UUID,
    background_tasks: BackgroundTasks | None = None,
) -> None:
    """Notify active editors assigned to the article's district when an article is submitted."""
    try:
        editors = (
            (
                await db.execute(
                    select(User)
                    .join(EditorDistrictAssignment, EditorDistrictAssignment.user_id == User.id)
                    .where(
                        EditorDistrictAssignment.district_id == article.district_id,
                        User.role == UserRole.EDITOR,
                        User.is_active.is_(True),
                        User.is_anonymized.is_(False),
                        User.id != article.author_id,
                    )
                )
            )
            .scalars()
            .all()
        )
        if not editors:
            return

        prefs_map = await _get_preferences_map(db, [e.id for e in editors])
        district_name = article.district.name if article.district else f"District {article.district_id}"
        title = "New article awaiting editorial review"
        message = f"Article '{article.title}' in {district_name} was submitted for editorial review."

        for editor in editors:
            allow_in_app, _ = _allows_delivery(
                prefs_map.get(editor.id),
                category="editorial",
                is_essential=False,
            )
            if allow_in_app:
                await _create_in_app_notification_dedup(
                    db,
                    user_id=editor.id,
                    notif_type="article_submitted",
                    title=title,
                    message=message,
                    article_id=article.id,
                )
        await db.commit()
    except Exception as exc:  # pragma: no cover - defensive post-commit guard
        await db.rollback()
        logger.warning(
            "Submission notification error article_id=%s event_id=%s err=%s",
            article.id,
            event_id,
            type(exc).__name__,
        )


async def notify_article_approved(
    db: AsyncSession,
    *,
    article: Article,
    event_id: UUID,
    background_tasks: BackgroundTasks | None = None,
) -> None:
    """Notify article author when an editor approves their article."""
    district_name = article.district.name if article.district else ""
    await _notify_single_user(
        db,
        recipient=article.author,
        category="editorial",
        notif_type="article_editor_approved",
        title="Article passed editorial review",
        message=(
            f"Your article '{article.title}' passed editorial review "
            "and awaits final admin publication."
        ),
        article_id=article.id,
        email_template="article_approved",
        email_context={
            "article_title": article.title,
            "district_name": district_name,
        },
        email_idempotency_key=f"wf:{event_id}:approved:{article.author_id}",
        background_tasks=background_tasks,
    )


async def notify_article_rejected(
    db: AsyncSession,
    *,
    article: Article,
    reason: str,
    declined_by_admin: bool,
    event_id: UUID,
    background_tasks: BackgroundTasks | None = None,
) -> None:
    """Notify article author when an editor or admin rejects their article."""
    title = "Article declined by publisher" if declined_by_admin else "Article requires revision"
    message = (
        f"Your article '{article.title}' was declined: {reason}"
        if declined_by_admin
        else f"Your article '{article.title}' was rejected: {reason}"
    )
    await _notify_single_user(
        db,
        recipient=article.author,
        category="editorial",
        notif_type="article_rejected",
        title=title,
        message=message,
        article_id=article.id,
        email_template="article_rejected",
        email_context={
            "article_title": article.title,
            "reason": reason,
        },
        email_idempotency_key=f"wf:{event_id}:rejected:{article.author_id}",
        background_tasks=background_tasks,
    )


async def notify_article_archived(
    db: AsyncSession,
    *,
    article: Article,
    actor_id: UUID,
    reason: str | None,
    event_id: UUID,
    background_tasks: BackgroundTasks | None = None,
) -> None:
    """Notify article author when an admin archives/unpublishes their article."""
    if article.author_id == actor_id:
        return
    reason_text = f" Reason: {reason.strip()}" if reason and reason.strip() else ""
    await _notify_single_user(
        db,
        recipient=article.author,
        category="editorial",
        notif_type="article_archived",
        title="Article archived by administrator",
        message=f"Your article '{article.title}' was archived by an administrator.{reason_text}",
        article_id=article.id,
        background_tasks=background_tasks,
    )


async def notify_article_published(
    db: AsyncSession,
    *,
    article: Article,
    event_id: UUID,
    background_tasks: BackgroundTasks | None = None,
) -> None:
    """Notify the author AND eligible confirmed subscribers in the article's district."""
    district_name = article.district.name if article.district else f"District {article.district_id}"
    article_url = build_article_url(article.slug)

    # 1. Notify author
    await _notify_single_user(
        db,
        recipient=article.author,
        category="editorial",
        notif_type="article_published",
        title="Article published live",
        message=f"Your article '{article.title}' has been published on TNV News.",
        article_id=article.id,
        email_template="article_published",
        email_context={
            "article_title": article.title,
            "district_name": district_name,
            "article_url": article_url,
        },
        email_idempotency_key=f"wf:{event_id}:published:{article.author_id}",
        background_tasks=background_tasks,
    )

    # 2. Notify active, confirmed subscribers for this district
    try:
        subs = (
            (
                await db.execute(
                    select(DistrictSubscription)
                    .options(selectinload(DistrictSubscription.user))
                    .where(
                        DistrictSubscription.district_id == article.district_id,
                        DistrictSubscription.is_active.is_(True),
                        DistrictSubscription.consent_given.is_(True),
                        DistrictSubscription.confirmed_at.is_not(None),
                        DistrictSubscription.unsubscribed_at.is_(None),
                    )
                )
            )
            .scalars()
            .all()
        )
        if not subs:
            return

        user_ids = [s.user_id for s in subs if s.user_id is not None]
        prefs_map = await _get_preferences_map(db, user_ids)

        notified_user_ids: set[UUID] = set()
        emailed_addresses: set[str] = set()
        email_specs: list[tuple[str, dict[str, Any], str, UUID | None]] = []

        for sub in subs:
            sub_email = sub.email.strip().lower()
            user = sub.user
            if user is not None:
                if not user.is_active or user.is_anonymized or user.id == article.author_id:
                    continue
                allow_in_app, allow_email = _allows_delivery(
                    prefs_map.get(user.id),
                    category="district",
                    is_essential=False,
                )
                notif_obj: Notification | None = None
                if allow_in_app and user.id not in notified_user_ids:
                    notified_user_ids.add(user.id)
                    notif_obj = await _create_in_app_notification_dedup(
                        db,
                        user_id=user.id,
                        notif_type="district_article_published",
                        title=f"New story in {district_name}",
                        message=f"New article published in {district_name}: '{article.title}'.",
                        article_id=article.id,
                    )
                if allow_email and sub_email not in emailed_addresses:
                    emailed_addresses.add(sub_email)
                    anchor = sub.consented_at or sub.created_at
                    raw_unsub = derive_unsubscribe_raw_token(sub.id, anchor)
                    email_specs.append(
                        (
                            sub_email,
                            {
                                "article_title": article.title,
                                "description": article.description,
                                "district_name": district_name,
                                "article_url": article_url,
                                "unsubscribe_url": build_unsubscribe_url(raw_unsub),
                            },
                            f"pub:{article.id}:dist:{article.district_id}:email:{hash_token(sub_email)[:24]}",
                            notif_obj.id if notif_obj else None,
                        )
                    )
            else:
                # Anonymous confirmed district newsletter subscriber
                if article.author and article.author.email.strip().lower() == sub_email:
                    continue
                if sub_email not in emailed_addresses:
                    emailed_addresses.add(sub_email)
                    anchor = sub.consented_at or sub.created_at
                    raw_unsub = derive_unsubscribe_raw_token(sub.id, anchor)
                    email_specs.append(
                        (
                            sub_email,
                            {
                                "article_title": article.title,
                                "description": article.description,
                                "district_name": district_name,
                                "article_url": article_url,
                                "unsubscribe_url": build_unsubscribe_url(raw_unsub),
                            },
                            f"pub:{article.id}:dist:{article.district_id}:email:{hash_token(sub_email)[:24]}",
                            None,
                        )
                    )

        await db.commit()

        job_ids: list[UUID] = []
        for recipient_email, ctx, idem_key, notif_id in email_specs:
            job = await enqueue_email_job(
                db,
                recipient_email=recipient_email,
                template_name="district_digest",
                context=ctx,
                idempotency_key=idem_key,
                notification_id=notif_id,
            )
            if job is not None and job.status == "pending":
                job_ids.append(job.id)
        _schedule_email_jobs(background_tasks, job_ids)
    except Exception as exc:  # pragma: no cover - defensive post-commit guard
        await db.rollback()
        logger.warning(
            "District subscriber notification error article_id=%s err=%s",
            article.id,
            type(exc).__name__,
        )


async def notify_breaking_news(
    db: AsyncSession,
    *,
    breaking: BreakingNews,
    article: Article | None = None,
    background_tasks: BackgroundTasks | None = None,
) -> None:
    """Notify eligible subscribed users when breaking news is created active or activated."""
    now = _utc_now()
    if not breaking.is_active:
        return
    if breaking.expires_at is not None and breaking.expires_at <= now:
        return

    try:
        conds = [
            DistrictSubscription.is_active.is_(True),
            DistrictSubscription.consent_given.is_(True),
            DistrictSubscription.confirmed_at.is_not(None),
            DistrictSubscription.unsubscribed_at.is_(None),
        ]
        if breaking.district_id is not None:
            conds.append(
                or_(
                    DistrictSubscription.district_id == breaking.district_id,
                    DistrictSubscription.district_id.is_(None),
                )
            )

        subs = (
            (
                await db.execute(
                    select(DistrictSubscription)
                    .options(selectinload(DistrictSubscription.user))
                    .where(and_(*conds))
                )
            )
            .scalars()
            .all()
        )
        if not subs:
            return

        user_ids = list({s.user_id for s in subs if s.user_id is not None})
        prefs_map = await _get_preferences_map(db, user_ids)

        district_name = (
            breaking.district.name
            if getattr(breaking, "district", None) is not None
            else (article.district.name if article and article.district else "")
        )
        article_url = build_article_url(article.slug) if article else ""
        scope = district_name or "Tamil Nadu"

        notified_user_ids: set[UUID] = set()
        emailed_addresses: set[str] = set()
        email_specs: list[tuple[str, dict[str, Any], str, UUID | None]] = []

        for sub in subs:
            sub_email = sub.email.strip().lower()
            user = sub.user
            if user is not None:
                if not user.is_active or user.is_anonymized:
                    continue
                allow_in_app, allow_email = _allows_delivery(
                    prefs_map.get(user.id),
                    category="breaking",
                    is_essential=False,
                )
                notif_obj: Notification | None = None
                if allow_in_app and user.id not in notified_user_ids:
                    notified_user_ids.add(user.id)
                    notif_obj = await _create_in_app_notification_dedup(
                        db,
                        user_id=user.id,
                        notif_type="breaking_news",
                        title=f"Breaking News ({scope})",
                        message=breaking.headline,
                        article_id=breaking.article_id,
                    )
                if allow_email and sub_email not in emailed_addresses:
                    emailed_addresses.add(sub_email)
                    anchor = sub.consented_at or sub.created_at
                    raw_unsub = derive_unsubscribe_raw_token(sub.id, anchor)
                    email_specs.append(
                        (
                            sub_email,
                            {
                                "headline": breaking.headline,
                                "district_name": district_name,
                                "article_url": article_url,
                                "unsubscribe_url": build_unsubscribe_url(raw_unsub),
                            },
                            f"brk:{breaking.id}:email:{hash_token(sub_email)[:24]}",
                            notif_obj.id if notif_obj else None,
                        )
                    )
            else:
                if sub_email not in emailed_addresses:
                    emailed_addresses.add(sub_email)
                    anchor = sub.consented_at or sub.created_at
                    raw_unsub = derive_unsubscribe_raw_token(sub.id, anchor)
                    email_specs.append(
                        (
                            sub_email,
                            {
                                "headline": breaking.headline,
                                "district_name": district_name,
                                "article_url": article_url,
                                "unsubscribe_url": build_unsubscribe_url(raw_unsub),
                            },
                            f"brk:{breaking.id}:email:{hash_token(sub_email)[:24]}",
                            None,
                        )
                    )

        await db.commit()

        job_ids: list[UUID] = []
        for recipient_email, ctx, idem_key, notif_id in email_specs:
            job = await enqueue_email_job(
                db,
                recipient_email=recipient_email,
                template_name="breaking_news",
                context=ctx,
                idempotency_key=idem_key,
                notification_id=notif_id,
            )
            if job is not None and job.status == "pending":
                job_ids.append(job.id)
        _schedule_email_jobs(background_tasks, job_ids)
    except Exception as exc:  # pragma: no cover - defensive post-commit guard
        await db.rollback()
        logger.warning(
            "Breaking news notification error breaking_id=%s err=%s",
            breaking.id,
            type(exc).__name__,
        )


async def notify_epaper_published(
    db: AsyncSession,
    *,
    edition: EPaperEdition,
    actor_id: UUID,
    background_tasks: BackgroundTasks | None = None,
) -> None:
    """Notify relevant users and optional district subscribers when an E-Paper edition publishes."""
    if edition.status != EPaperStatus.PUBLISHED:
        return

    try:
        district_name = (
            edition.district.name
            if getattr(edition, "district", None) is not None
            else ""
        )
        scope = district_name or "Tamil Nadu"
        pub_date_str = edition.publication_date.isoformat()
        notif_title = f"New E-Paper Edition ({scope})"
        notif_message = (
            f"TNV News E-Paper '{edition.title}' ({pub_date_str}) is now available to read and download."
        )
        epaper_url = f"{get_settings().PUBLIC_BASE_URL.rstrip('/')}/epaper/{edition.id}"

        user_map: dict[UUID, User] = {}
        email_targets: dict[str, tuple[dict[str, Any], UUID | None]] = {}
        sub_anchor_by_email: dict[str, tuple[UUID, datetime]] = {}

        if edition.district_id is not None:
            # Edition explicitly associated with a district -> notify only confirmed district subscribers.
            subs = (
                (
                    await db.execute(
                        select(DistrictSubscription)
                        .options(selectinload(DistrictSubscription.user))
                        .where(
                            DistrictSubscription.district_id == edition.district_id,
                            DistrictSubscription.is_active.is_(True),
                            DistrictSubscription.consent_given.is_(True),
                            DistrictSubscription.confirmed_at.is_not(None),
                            DistrictSubscription.unsubscribed_at.is_(None),
                        )
                    )
                )
                .scalars()
                .all()
            )
            for sub in subs:
                sub_email = sub.email.strip().lower()
                sub_anchor_by_email[sub_email] = (sub.id, sub.consented_at or sub.created_at)
                if sub.user is not None:
                    if sub.user.is_active and not sub.user.is_anonymized and sub.user.id != actor_id:
                        user_map[sub.user.id] = sub.user
                else:
                    raw_unsub = derive_unsubscribe_raw_token(
                        sub.id, sub.consented_at or sub.created_at
                    )
                    email_targets[sub_email] = (
                        {
                            "edition_title": edition.title,
                            "publication_date": pub_date_str,
                            "district_name": district_name,
                            "epaper_url": epaper_url,
                            "unsubscribe_url": build_unsubscribe_url(raw_unsub),
                        },
                        None,
                    )
        else:
            # General (non-district) edition -> global subscribers + active opted-in platform users.
            global_subs = (
                (
                    await db.execute(
                        select(DistrictSubscription)
                        .options(selectinload(DistrictSubscription.user))
                        .where(
                            DistrictSubscription.district_id.is_(None),
                            DistrictSubscription.is_active.is_(True),
                            DistrictSubscription.consent_given.is_(True),
                            DistrictSubscription.confirmed_at.is_not(None),
                            DistrictSubscription.unsubscribed_at.is_(None),
                        )
                    )
                )
                .scalars()
                .all()
            )
            for sub in global_subs:
                sub_email = sub.email.strip().lower()
                sub_anchor_by_email[sub_email] = (sub.id, sub.consented_at or sub.created_at)
                if sub.user is None:
                    raw_unsub = derive_unsubscribe_raw_token(
                        sub.id, sub.consented_at or sub.created_at
                    )
                    email_targets[sub_email] = (
                        {
                            "edition_title": edition.title,
                            "publication_date": pub_date_str,
                            "district_name": "",
                            "epaper_url": epaper_url,
                            "unsubscribe_url": build_unsubscribe_url(raw_unsub),
                        },
                        None,
                    )

            active_users = (
                (
                    await db.execute(
                        select(User).where(
                            User.is_active.is_(True),
                            User.is_anonymized.is_(False),
                            User.id != actor_id,
                        )
                    )
                )
                .scalars()
                .all()
            )
            for usr in active_users:
                user_map[usr.id] = usr

        prefs_map = await _get_preferences_map(db, list(user_map.keys()))
        created_notifs_by_email: dict[str, UUID | None] = {}

        for uid, usr in user_map.items():
            allow_in_app, allow_email = _allows_delivery(
                prefs_map.get(uid),
                category="district",
                is_essential=False,
            )
            notif_obj: Notification | None = None
            if allow_in_app:
                notif_obj = await _create_in_app_notification_dedup(
                    db,
                    user_id=uid,
                    notif_type="epaper_published",
                    title=notif_title,
                    message=notif_message,
                    article_id=None,
                )
            u_email = usr.email.strip().lower()
            if allow_email and u_email not in email_targets:
                unsub_url = ""
                if u_email in sub_anchor_by_email:
                    sid, anchor = sub_anchor_by_email[u_email]
                    unsub_url = build_unsubscribe_url(
                        derive_unsubscribe_raw_token(sid, anchor)
                    )
                email_targets[u_email] = (
                    {
                        "edition_title": edition.title,
                        "publication_date": pub_date_str,
                        "district_name": district_name,
                        "epaper_url": epaper_url,
                        "unsubscribe_url": unsub_url,
                    },
                    notif_obj.id if notif_obj else None,
                )
                created_notifs_by_email[u_email] = notif_obj.id if notif_obj else None

        await db.commit()

        job_ids: list[UUID] = []
        for recipient_email, (ctx, notif_id) in email_targets.items():
            final_notif_id = notif_id or created_notifs_by_email.get(recipient_email)
            job = await enqueue_email_job(
                db,
                recipient_email=recipient_email,
                template_name="epaper_published",
                context=ctx,
                idempotency_key=f"epaper:{edition.id}:email:{hash_token(recipient_email)[:24]}",
                notification_id=final_notif_id,
            )
            if job is not None and job.status == "pending":
                job_ids.append(job.id)
        _schedule_email_jobs(background_tasks, job_ids)
    except Exception as exc:  # pragma: no cover - defensive post-commit guard
        await db.rollback()
        logger.warning(
            "E-Paper notification error edition_id=%s err=%s",
            edition.id,
            type(exc).__name__,
        )


async def notify_security_event(
    db: AsyncSession,
    *,
    recipient: User,
    notif_type: str,
    title: str,
    message: str,
    event_key: str,
    send_email: bool = False,
    background_tasks: BackgroundTasks | None = None,
) -> None:
    """Deliver essential account security messages regardless of non-essential user toggles."""
    await _notify_single_user(
        db,
        recipient=recipient,
        category="security",
        notif_type=notif_type if notif_type in ESSENTIAL_SECURITY_TYPES else "security_alert",
        title=title,
        message=message,
        article_id=None,
        email_template="security_alert" if send_email else None,
        email_context={
            "heading": title,
            "subject": f"TNV News Security Notice: {title}",
            "message": message,
        }
        if send_email
        else None,
        email_idempotency_key=f"sec:{event_key}:{recipient.id}" if send_email else None,
        background_tasks=background_tasks,
    )
