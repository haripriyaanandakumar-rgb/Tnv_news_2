"""Two-stage editorial workflow service with row locking, audit logging, and safe notifications."""

import math
from datetime import datetime, timezone
from uuid import UUID

from fastapi import BackgroundTasks, status
from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import ensure_district_access, get_editor_assigned_district_ids
from app.core.exceptions import AppException
from app.core.logging import get_logger
from app.models.article import Article, ArticleWorkflowLog
from app.models.enums import ArticleStatus, UserRole
from app.models.taxonomy import Category, District
from app.models.user import User
from app.schemas.article import ArticleArchiveResponse, ArticleDetailOut, ArticleListResponse
from app.schemas.workflow import (
    AdminPublishRequest,
    ArticleWorkflowHistoryResponse,
    EditorApproveRequest,
    EditorialRejectRequest,
    WorkflowActorOut,
    WorkflowLogOut,
)
from app.services.article_service import _to_detail_out, _to_summary_out
from app.services.notification_service import (
    notify_article_approved,
    notify_article_archived,
    notify_article_published,
    notify_article_rejected,
    notify_article_submitted,
)

logger = get_logger(__name__)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


async def _load_article_locked(db: AsyncSession, article_id: UUID) -> Article | None:
    """Load an article with relations, applying PostgreSQL FOR UPDATE row locking."""
    stmt = (
        select(Article)
        .options(
            selectinload(Article.district),
            selectinload(Article.category),
            selectinload(Article.author),
        )
        .execution_options(populate_existing=True)
        .where(Article.id == article_id)
    )
    bind = db.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        stmt = stmt.with_for_update()
    return await db.scalar(stmt)


def _derive_action_name(
    from_status: ArticleStatus | None,
    to_status: ArticleStatus,
    note: str | None,
) -> str:
    """Derive a clear workflow action label from transition state and audit note."""
    if from_status is None:
        return "created_submitted" if to_status == ArticleStatus.PENDING_REVIEW else "created_draft"
    if from_status == to_status:
        if note and "Featured" in note:
            return "featured"
        if note and "Removed from featured" in note:
            return "unfeatured"
        return "updated"
    if to_status == ArticleStatus.PENDING_REVIEW:
        return "resubmitted_for_review" if from_status == ArticleStatus.REJECTED else "submitted_for_review"
    if to_status == ArticleStatus.EDITOR_APPROVED:
        return "editor_approved"
    if to_status == ArticleStatus.PUBLISHED:
        if note and note.startswith("[ADMIN BYPASS"):
            return "admin_bypass_published"
        return "published"
    if to_status == ArticleStatus.REJECTED:
        return "rejected"
    if to_status == ArticleStatus.ARCHIVED:
        return "archived"
    return f"transition_{to_status.value}"


def _validate_article_ready_for_submission(article: Article) -> None:
    """Ensure required article fields and active taxonomy references are valid."""
    if len((article.title or "").strip()) < 12:
        raise AppException(
            message="Article title must be at least 12 characters before submission.",
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            error_code="incomplete_article",
        )
    if len((article.description or "").strip()) < 40:
        raise AppException(
            message="Article description must be at least 40 characters before submission.",
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            error_code="incomplete_article",
        )
    if len((article.content or "").strip()) < 100:
        raise AppException(
            message="Article content must be at least 100 characters before submission.",
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            error_code="incomplete_article",
        )
    if article.category is None or not article.category.is_active:
        raise AppException(
            message="Article category is missing or inactive.",
            status_code=status.HTTP_409_CONFLICT,
            error_code="inactive_category",
        )
    if article.district is None:
        raise AppException(
            message="Article district is missing.",
            status_code=status.HTTP_409_CONFLICT,
            error_code="missing_district",
        )


async def submit_article_for_review(
    db: AsyncSession,
    *,
    article_id: UUID,
    actor: User,
    background_tasks: BackgroundTasks | None = None,
) -> ArticleDetailOut:
    """Stage 1: Author submits own draft or rejected article to pending_review."""
    article = await _load_article_locked(db, article_id)
    if article is None:
        raise AppException(
            message="Article not found.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="article_not_found",
        )

    if article.author_id != actor.id:
        raise AppException(
            message="Only the article author can submit this article for review.",
            status_code=status.HTTP_403_FORBIDDEN,
            error_code="not_article_author",
        )

    if article.status not in (ArticleStatus.DRAFT, ArticleStatus.REJECTED):
        raise AppException(
            message=f"Cannot submit an article currently in '{article.status.value}' status.",
            status_code=status.HTTP_409_CONFLICT,
            error_code="invalid_workflow_transition",
        )

    _validate_article_ready_for_submission(article)

    previous_status = article.status
    article.status = ArticleStatus.PENDING_REVIEW
    article.rejection_reason = None

    wf_log = ArticleWorkflowLog(
        article_id=article.id,
        actor_id=actor.id,
        from_status=previous_status,
        to_status=ArticleStatus.PENDING_REVIEW,
        note="Submitted for editorial review.",
    )
    db.add(wf_log)
    await db.commit()

    updated = await _load_article_locked(db, article.id)
    assert updated is not None
    await notify_article_submitted(
        db,
        article=updated,
        event_id=wf_log.id,
        background_tasks=background_tasks,
    )
    logger.info(
        "Article submitted article_id=%s author_id=%s from=%s",
        updated.id,
        actor.id,
        previous_status.value,
    )
    return _to_detail_out(updated)


async def list_pending_articles_for_editor(
    db: AsyncSession,
    *,
    actor: User,
    district_id: int | None = None,
    category_id: int | None = None,
    page: int = 1,
    limit: int = 12,
) -> ArticleListResponse:
    """Stage 2 queue: Editors see assigned districts only; Admin/Super Admin see all."""
    filters = [Article.status == ArticleStatus.PENDING_REVIEW]

    if actor.role == UserRole.EDITOR:
        assigned_ids = await get_editor_assigned_district_ids(db, actor.id)
        if not assigned_ids:
            return ArticleListResponse(items=[], total=0, page=page, limit=limit, pages=0)
        if district_id is not None:
            if district_id not in assigned_ids:
                raise AppException(
                    message="You are not assigned to review content for this district.",
                    status_code=status.HTTP_403_FORBIDDEN,
                    error_code="district_access_denied",
                )
            filters.append(Article.district_id == district_id)
        else:
            filters.append(Article.district_id.in_(assigned_ids))
    elif district_id is not None:
        filters.append(Article.district_id == district_id)

    if category_id is not None:
        filters.append(Article.category_id == category_id)

    total = (
        await db.scalar(select(func.count()).select_from(Article).where(and_(*filters)))
    ) or 0

    stmt = (
        select(Article)
        .options(
            selectinload(Article.district),
            selectinload(Article.category),
            selectinload(Article.author),
        )
        .where(and_(*filters))
        .order_by(Article.updated_at.asc(), Article.created_at.asc())
        .offset((page - 1) * limit)
        .limit(limit)
    )
    articles = (await db.execute(stmt)).scalars().all()
    pages = math.ceil(total / limit) if total > 0 else 0
    return ArticleListResponse(
        items=[_to_summary_out(a) for a in articles],
        total=total,
        page=page,
        limit=limit,
        pages=pages,
    )


async def editor_approve_article(
    db: AsyncSession,
    *,
    article_id: UUID,
    actor: User,
    payload: EditorApproveRequest | None = None,
    background_tasks: BackgroundTasks | None = None,
) -> ArticleDetailOut:
    """Stage 2A: Assigned editor (or admin+) moves pending_review -> editor_approved."""
    article = await _load_article_locked(db, article_id)
    if article is None:
        raise AppException(
            message="Article not found.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="article_not_found",
        )

    if article.author_id == actor.id:
        raise AppException(
            message="Authors cannot approve their own articles.",
            status_code=status.HTTP_403_FORBIDDEN,
            error_code="self_review_forbidden",
        )

    await ensure_district_access(db, actor, article.district_id)

    if article.status != ArticleStatus.PENDING_REVIEW:
        raise AppException(
            message=f"Only 'pending_review' articles can be editor-approved (current: '{article.status.value}').",
            status_code=status.HTTP_409_CONFLICT,
            error_code="invalid_workflow_transition",
        )

    remarks = payload.remarks if payload else None
    now = _utc_now()
    article.status = ArticleStatus.EDITOR_APPROVED
    article.editor_id = actor.id
    article.editor_reviewed_at = now
    article.rejection_reason = None
    article.rejected_by = None

    wf_log = ArticleWorkflowLog(
        article_id=article.id,
        actor_id=actor.id,
        from_status=ArticleStatus.PENDING_REVIEW,
        to_status=ArticleStatus.EDITOR_APPROVED,
        note=remarks or "Approved during editorial review.",
    )
    db.add(wf_log)
    await db.commit()

    updated = await _load_article_locked(db, article.id)
    assert updated is not None

    await notify_article_approved(
        db,
        article=updated,
        event_id=wf_log.id,
        background_tasks=background_tasks,
    )
    logger.info("Article editor_approved article_id=%s actor_id=%s", updated.id, actor.id)
    return _to_detail_out(updated)


async def editor_reject_article(
    db: AsyncSession,
    *,
    article_id: UUID,
    actor: User,
    payload: EditorialRejectRequest,
    background_tasks: BackgroundTasks | None = None,
) -> ArticleDetailOut:
    """Stage 2B: Assigned editor (or admin+) rejects pending_review -> rejected with reason."""
    article = await _load_article_locked(db, article_id)
    if article is None:
        raise AppException(
            message="Article not found.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="article_not_found",
        )

    if article.author_id == actor.id:
        raise AppException(
            message="Authors cannot reject their own articles via editorial review.",
            status_code=status.HTTP_403_FORBIDDEN,
            error_code="self_review_forbidden",
        )

    await ensure_district_access(db, actor, article.district_id)

    if article.status != ArticleStatus.PENDING_REVIEW:
        raise AppException(
            message=f"Only 'pending_review' articles can be rejected here (current: '{article.status.value}').",
            status_code=status.HTTP_409_CONFLICT,
            error_code="invalid_workflow_transition",
        )

    now = _utc_now()
    article.status = ArticleStatus.REJECTED
    article.editor_id = actor.id
    article.editor_reviewed_at = now
    article.rejected_by = actor.id
    article.rejection_reason = payload.reason

    wf_log = ArticleWorkflowLog(
        article_id=article.id,
        actor_id=actor.id,
        from_status=ArticleStatus.PENDING_REVIEW,
        to_status=ArticleStatus.REJECTED,
        note=payload.reason,
    )
    db.add(wf_log)
    await db.commit()

    updated = await _load_article_locked(db, article.id)
    assert updated is not None

    await notify_article_rejected(
        db,
        article=updated,
        reason=payload.reason,
        declined_by_admin=False,
        event_id=wf_log.id,
        background_tasks=background_tasks,
    )
    logger.info("Article rejected at editor stage article_id=%s actor_id=%s", updated.id, actor.id)
    return _to_detail_out(updated)


async def list_editor_approved_articles(
    db: AsyncSession,
    *,
    district_id: int | None = None,
    category_id: int | None = None,
    page: int = 1,
    limit: int = 12,
) -> ArticleListResponse:
    """Admin publishing queue: list articles in editor_approved status."""
    filters = [Article.status == ArticleStatus.EDITOR_APPROVED]
    if district_id is not None:
        filters.append(Article.district_id == district_id)
    if category_id is not None:
        filters.append(Article.category_id == category_id)

    total = (
        await db.scalar(select(func.count()).select_from(Article).where(and_(*filters)))
    ) or 0

    stmt = (
        select(Article)
        .options(
            selectinload(Article.district),
            selectinload(Article.category),
            selectinload(Article.author),
        )
        .where(and_(*filters))
        .order_by(Article.editor_reviewed_at.asc(), Article.updated_at.asc())
        .offset((page - 1) * limit)
        .limit(limit)
    )
    articles = (await db.execute(stmt)).scalars().all()
    pages = math.ceil(total / limit) if total > 0 else 0
    return ArticleListResponse(
        items=[_to_summary_out(a) for a in articles],
        total=total,
        page=page,
        limit=limit,
        pages=pages,
    )


async def admin_publish_article(
    db: AsyncSession,
    *,
    article_id: UUID,
    actor: User,
    payload: AdminPublishRequest | None = None,
    background_tasks: BackgroundTasks | None = None,
) -> ArticleDetailOut:
    """Final publication decision: normally from editor_approved, or explicit admin bypass."""
    article = await _load_article_locked(db, article_id)
    if article is None:
        raise AppException(
            message="Article not found.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="article_not_found",
        )

    if article.author_id == actor.id:
        raise AppException(
            message="Authors cannot publish their own articles.",
            status_code=status.HTTP_403_FORBIDDEN,
            error_code="self_publish_forbidden",
        )

    if article.status == ArticleStatus.PUBLISHED:
        raise AppException(
            message="Article is already published.",
            status_code=status.HTTP_409_CONFLICT,
            error_code="already_published",
        )

    if article.status in (ArticleStatus.ARCHIVED, ArticleStatus.REJECTED):
        raise AppException(
            message=f"Cannot publish an article in '{article.status.value}' status.",
            status_code=status.HTTP_409_CONFLICT,
            error_code="invalid_workflow_transition",
        )

    req = payload or AdminPublishRequest()
    previous_status = article.status

    if req.bypass_editorial_review:
        if previous_status not in (ArticleStatus.DRAFT, ArticleStatus.PENDING_REVIEW):
            raise AppException(
                message=(
                    f"Admin bypass is only applicable to 'draft' or 'pending_review' articles "
                    f"(current: '{previous_status.value}')."
                ),
                status_code=status.HTTP_409_CONFLICT,
                error_code="invalid_workflow_transition",
            )
        audit_note = f"[ADMIN BYPASS from {previous_status.value}] {req.reason}"
    else:
        if previous_status != ArticleStatus.EDITOR_APPROVED:
            raise AppException(
                message=(
                    f"Article must be 'editor_approved' before normal publication "
                    f"(current: '{previous_status.value}'). Use explicit bypass with a reason if urgent."
                ),
                status_code=status.HTTP_409_CONFLICT,
                error_code="editorial_review_required",
            )
        audit_note = req.reason or "Published after editorial approval."

    _validate_article_ready_for_submission(article)

    now = _utc_now()
    article.status = ArticleStatus.PUBLISHED
    article.publisher_id = actor.id
    article.published_at = now
    article.rejection_reason = None
    article.rejected_by = None

    wf_log = ArticleWorkflowLog(
        article_id=article.id,
        actor_id=actor.id,
        from_status=previous_status,
        to_status=ArticleStatus.PUBLISHED,
        note=audit_note,
    )
    db.add(wf_log)
    await db.commit()

    updated = await _load_article_locked(db, article.id)
    assert updated is not None

    await notify_article_published(
        db,
        article=updated,
        event_id=wf_log.id,
        background_tasks=background_tasks,
    )
    logger.info(
        "Article published article_id=%s actor_id=%s from=%s bypass=%s",
        updated.id,
        actor.id,
        previous_status.value,
        req.bypass_editorial_review,
    )
    return _to_detail_out(updated)


async def admin_reject_article(
    db: AsyncSession,
    *,
    article_id: UUID,
    actor: User,
    payload: EditorialRejectRequest,
    background_tasks: BackgroundTasks | None = None,
) -> ArticleDetailOut:
    """Allow Admin/Super Admin to reject an editor_approved or pending_review article."""
    article = await _load_article_locked(db, article_id)
    if article is None:
        raise AppException(
            message="Article not found.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="article_not_found",
        )

    if article.author_id == actor.id:
        raise AppException(
            message="Authors cannot review their own articles.",
            status_code=status.HTTP_403_FORBIDDEN,
            error_code="self_review_forbidden",
        )

    if article.status not in (ArticleStatus.PENDING_REVIEW, ArticleStatus.EDITOR_APPROVED):
        raise AppException(
            message=f"Cannot reject an article in '{article.status.value}' status.",
            status_code=status.HTTP_409_CONFLICT,
            error_code="invalid_workflow_transition",
        )

    previous_status = article.status
    article.status = ArticleStatus.REJECTED
    article.rejected_by = actor.id
    article.rejection_reason = payload.reason

    wf_log = ArticleWorkflowLog(
        article_id=article.id,
        actor_id=actor.id,
        from_status=previous_status,
        to_status=ArticleStatus.REJECTED,
        note=payload.reason,
    )
    db.add(wf_log)
    await db.commit()

    updated = await _load_article_locked(db, article.id)
    assert updated is not None

    await notify_article_rejected(
        db,
        article=updated,
        reason=payload.reason,
        declined_by_admin=True,
        event_id=wf_log.id,
        background_tasks=background_tasks,
    )
    return _to_detail_out(updated)


async def admin_archive_article(
    db: AsyncSession,
    *,
    article_id: UUID,
    actor: User,
    reason: str | None = None,
    background_tasks: BackgroundTasks | None = None,
) -> ArticleArchiveResponse:
    """Safely unpublish/archive any non-archived article while preserving logs & metrics."""
    article = await _load_article_locked(db, article_id)
    if article is None:
        raise AppException(
            message="Article not found.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="article_not_found",
        )

    if article.status == ArticleStatus.ARCHIVED:
        raise AppException(
            message="Article is already archived.",
            status_code=status.HTTP_409_CONFLICT,
            error_code="article_already_archived",
        )

    previous_status = article.status
    article.status = ArticleStatus.ARCHIVED
    article.is_featured = False
    article.featured_order = None

    wf_log = ArticleWorkflowLog(
        article_id=article.id,
        actor_id=actor.id,
        from_status=previous_status,
        to_status=ArticleStatus.ARCHIVED,
        note=reason.strip() if reason and reason.strip() else "Archived by administrator.",
    )
    db.add(wf_log)
    await db.commit()

    await notify_article_archived(
        db,
        article=article,
        actor_id=actor.id,
        reason=reason,
        event_id=wf_log.id,
        background_tasks=background_tasks,
    )

    return ArticleArchiveResponse(
        message="Article archived successfully.",
        article_id=article.id,
        status=ArticleStatus.ARCHIVED,
    )


async def get_article_workflow_history(
    db: AsyncSession,
    *,
    article_id: UUID,
    actor: User,
) -> ArticleWorkflowHistoryResponse:
    """Return chronological workflow audit logs with strict author/editor/admin access checks."""
    article = await db.scalar(select(Article).where(Article.id == article_id))
    if article is None:
        raise AppException(
            message="Article not found.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="article_not_found",
        )

    is_author = article.author_id == actor.id
    is_admin = actor.role in (UserRole.ADMIN, UserRole.SUPER_ADMIN)

    if not is_author and not is_admin:
        if actor.role == UserRole.EDITOR:
            await ensure_district_access(db, actor, article.district_id)
        else:
            raise AppException(
                message="You do not have permission to view this article's workflow history.",
                status_code=status.HTTP_403_FORBIDDEN,
                error_code="insufficient_permissions",
            )

    logs = (
        (
            await db.execute(
                select(ArticleWorkflowLog)
                .options(selectinload(ArticleWorkflowLog.actor))
                .where(ArticleWorkflowLog.article_id == article.id)
                .order_by(ArticleWorkflowLog.created_at.asc(), ArticleWorkflowLog.id.asc())
            )
        )
        .scalars()
        .all()
    )

    items = [
        WorkflowLogOut(
            id=log.id,
            article_id=log.article_id,
            action=_derive_action_name(log.from_status, log.to_status, log.note),
            from_status=log.from_status,
            to_status=log.to_status,
            actor=WorkflowActorOut.model_validate(log.actor),
            note=log.note,
            created_at=log.created_at,
        )
        for log in logs
    ]
    return ArticleWorkflowHistoryResponse(
        article_id=article.id,
        current_status=article.status,
        logs=items,
    )
