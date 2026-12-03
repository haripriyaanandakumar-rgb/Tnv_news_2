"""Lightweight persistent background email delivery queue with bounded exponential backoff retries."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.session import AsyncSessionLocal
from app.models.subscription import EmailJob, Notification
from app.services.email_service import (
    SMTPPermanentError,
    SMTPTransientError,
    SmtpEmailSender,
    ensure_no_header_injection,
    get_smtp_sender,
    mask_email,
    render_email_template,
)

logger = get_logger(__name__)

# Optional test hook so BackgroundTasks tests can reuse the isolated SQLite DB session factory.
_queue_session_factory_override: Callable[[], AsyncSession] | None = None
_smtp_sender_override: SmtpEmailSender | None = None


def set_email_queue_overrides(
    *,
    session_factory: Callable[[], AsyncSession] | None = None,
    sender: SmtpEmailSender | None = None,
) -> None:
    """Configure optional test overrides for background email delivery."""
    global _queue_session_factory_override, _smtp_sender_override
    _queue_session_factory_override = session_factory
    _smtp_sender_override = sender


def clear_email_queue_overrides() -> None:
    """Reset background email delivery overrides."""
    set_email_queue_overrides(session_factory=None, sender=None)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def compute_backoff_seconds(attempt_number: int) -> int:
    """Compute bounded exponential backoff delay in seconds for retry attempt N (1-based)."""
    settings = get_settings()
    base = max(1, settings.EMAIL_RETRY_BASE_DELAY_SECONDS)
    cap = max(base, settings.EMAIL_RETRY_MAX_DELAY_SECONDS)
    return min(base * (2 ** max(0, attempt_number - 1)), cap)


async def enqueue_email_job(
    db: AsyncSession,
    *,
    recipient_email: str,
    template_name: str,
    context: dict[str, Any],
    idempotency_key: str,
    notification_id: UUID | None = None,
    subject_override: str | None = None,
) -> EmailJob | None:
    """Persist an idempotent email delivery job without blocking API requests."""
    normalized_email = recipient_email.strip().lower()
    try:
        ensure_no_header_injection(normalized_email, "recipient_email")
    except SMTPPermanentError:
        logger.warning("Skipped enqueueing invalid recipient email=%s", mask_email(normalized_email))
        return None

    existing = await db.scalar(
        select(EmailJob).where(EmailJob.idempotency_key == idempotency_key)
    )
    if existing is not None:
        return existing

    rendered_subject, _, _ = render_email_template(template_name, context)
    final_subject = (subject_override or rendered_subject)[:240]
    try:
        ensure_no_header_injection(final_subject, "subject")
    except SMTPPermanentError:
        final_subject = f"TNV News Notification ({template_name})"[:240]

    settings = get_settings()
    job = EmailJob(
        notification_id=notification_id,
        recipient_email=normalized_email,
        template_name=template_name,
        subject=final_subject,
        context_json=context,
        idempotency_key=idempotency_key[:160],
        status="pending",
        attempt_count=0,
        max_attempts=max(1, settings.EMAIL_MAX_RETRIES),
    )
    try:
        db.add(job)
        await db.commit()
        await db.refresh(job)
        return job
    except IntegrityError:
        await db.rollback()
        return await db.scalar(
            select(EmailJob).where(EmailJob.idempotency_key == idempotency_key[:160])
        )


async def process_email_job(
    db: AsyncSession,
    job_id: UUID,
    *,
    sender: SmtpEmailSender | None = None,
    sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> EmailJob | None:
    """Execute an EmailJob with duplicate-send guards and bounded exponential backoff retries."""
    job = await db.scalar(select(EmailJob).where(EmailJob.id == job_id))
    if job is None:
        return None

    # Never resend already delivered or permanently rejected jobs.
    if job.status in ("sent", "permanent_failure"):
        return job

    settings = get_settings()
    if not settings.SMTP_ENABLED:
        job.status = "skipped"
        job.last_error = "SMTP delivery is disabled."
        await db.commit()
        await db.refresh(job)
        return job

    active_sender = sender or _smtp_sender_override or get_smtp_sender()

    while job.attempt_count < job.max_attempts:
        job.attempt_count += 1
        job.status = "processing"
        await db.commit()

        try:
            await active_sender.send_email(
                recipient_email=job.recipient_email,
                template_name=job.template_name,
                context=job.context_json or {},
                subject_override=job.subject,
            )
            now = _utc_now()
            job.status = "sent"
            job.sent_at = now
            job.last_error = None
            job.next_retry_at = None

            if job.notification_id is not None:
                notif = await db.scalar(
                    select(Notification).where(Notification.id == job.notification_id)
                )
                if notif is not None:
                    notif.email_sent = True

            await db.commit()
            await db.refresh(job)
            logger.info(
                "Email delivered job_id=%s template=%s to=%s attempts=%s",
                job.id,
                job.template_name,
                mask_email(job.recipient_email),
                job.attempt_count,
            )
            return job
        except SMTPPermanentError as exc:
            job.status = "permanent_failure"
            job.next_retry_at = None
            job.last_error = str(exc)[:500]
            await db.commit()
            await db.refresh(job)
            logger.warning(
                "Email permanently rejected job_id=%s template=%s to=%s err=%s",
                job.id,
                job.template_name,
                mask_email(job.recipient_email),
                type(exc).__name__,
            )
            return job
        except (SMTPTransientError, Exception) as exc:
            safe_err = f"{type(exc).__name__}: {exc}"[:500]
            job.last_error = safe_err
            if job.attempt_count < job.max_attempts:
                delay = compute_backoff_seconds(job.attempt_count)
                job.status = "retrying"
                job.next_retry_at = _utc_now() + timedelta(seconds=delay)
                await db.commit()
                logger.warning(
                    "Email delivery transient error job_id=%s attempt=%s/%s retry_in=%ss",
                    job.id,
                    job.attempt_count,
                    job.max_attempts,
                    delay,
                )
                await sleep_fn(delay)
            else:
                job.status = "failed"
                job.next_retry_at = None
                await db.commit()
                await db.refresh(job)
                logger.error(
                    "Email delivery exhausted retries job_id=%s template=%s to=%s err=%s",
                    job.id,
                    job.template_name,
                    mask_email(job.recipient_email),
                    type(exc).__name__,
                )
                return job

    return job


async def process_email_jobs_batch(
    job_ids: list[UUID],
    *,
    session_factory: Callable[[], AsyncSession] | None = None,
    sender: SmtpEmailSender | None = None,
    sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> None:
    """BackgroundTask runner executing each EmailJob in an isolated async DB session."""
    if not job_ids:
        return

    factory = session_factory or _queue_session_factory_override or AsyncSessionLocal
    session = factory()
    try:
        for job_id in job_ids:
            try:
                await process_email_job(
                    session,
                    job_id,
                    sender=sender,
                    sleep_fn=sleep_fn,
                )
            except Exception as exc:  # pragma: no cover - defensive background guard
                await session.rollback()
                logger.warning(
                    "Background email batch item failed job_id=%s err=%s",
                    job_id,
                    type(exc).__name__,
                )
    finally:
        await session.close()
