"""Content moderation service for creating, listing, reviewing, and resolving reports."""

from __future__ import annotations

import math
from datetime import datetime, timezone
from uuid import UUID

from fastapi import BackgroundTasks, status
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import ensure_district_access, get_editor_assigned_district_ids
from app.core.exceptions import AppException
from app.core.logging import get_logger
from app.models.article import Article
from app.models.engagement import Comment
from app.models.enums import ArticleStatus, ReportStatus, ReportTargetType, UserRole
from app.models.moderation import Report
from app.models.user import User
from app.schemas.moderation import (
    ReportCreateRequest,
    ReportListResponse,
    ReportModerationAction,
    ReportOut,
    ReportResolveRequest,
    ReportReviewRequest,
    ReportTargetSummaryOut,
    ReportUserBriefOut,
)
from app.services import engagement_service, workflow_service

logger = get_logger(__name__)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _get_target_district_id(report: Report) -> int | None:
    if report.target_type == ReportTargetType.ARTICLE and report.article is not None:
        return report.article.district_id
    if (
        report.target_type == ReportTargetType.COMMENT
        and report.comment is not None
        and report.comment.article is not None
    ):
        return report.comment.article.district_id
    return None


def _get_target_author_id(report: Report) -> UUID | None:
    if report.target_type == ReportTargetType.ARTICLE and report.article is not None:
        return report.article.author_id
    if report.target_type == ReportTargetType.COMMENT and report.comment is not None:
        return report.comment.user_id
    return None


def _to_report_out(report: Report) -> ReportOut:
    if report.target_type == ReportTargetType.ARTICLE and report.article is not None:
        art = report.article
        target_summary = ReportTargetSummaryOut(
            article_id=art.id,
            article_slug=art.slug,
            article_title=art.title,
            article_status=art.status,
            district_id=art.district.id if art.district else art.district_id,
            district_name=art.district.name if art.district else None,
            target_author_name=art.author.full_name if art.author else None,
        )
    elif report.target_type == ReportTargetType.COMMENT and report.comment is not None:
        cmt = report.comment
        art = cmt.article
        target_summary = ReportTargetSummaryOut(
            article_id=art.id if art else cmt.article_id,
            article_slug=art.slug if art else None,
            article_title=art.title if art else None,
            article_status=art.status if art else None,
            district_id=art.district.id if art and art.district else (art.district_id if art else None),
            district_name=art.district.name if art and art.district else None,
            comment_id=cmt.id,
            comment_content=(
                "[Removed comment]" if (cmt.is_deleted or cmt.is_hidden) else cmt.content
            ),
            comment_is_deleted=cmt.is_deleted or cmt.is_hidden,
            target_author_name=cmt.user.full_name if cmt.user else None,
        )
    else:
        target_summary = ReportTargetSummaryOut()

    return ReportOut(
        id=report.id,
        target_type=report.target_type,
        article_id=report.article_id,
        comment_id=report.comment_id,
        reason=report.reason,
        details=report.details,
        status=report.status,
        reporter=ReportUserBriefOut(
            id=report.reporter.id,
            full_name=report.reporter.full_name,
        ),
        resolver=(
            ReportUserBriefOut(
                id=report.resolver.id,
                full_name=report.resolver.full_name,
                role=report.resolver.role,
            )
            if report.resolver is not None
            else None
        ),
        resolution_note=report.resolution_note,
        resolved_at=report.resolved_at,
        target=target_summary,
        created_at=report.created_at,
        updated_at=report.updated_at,
    )


async def _load_report(db: AsyncSession, report_id: UUID) -> Report | None:
    return await db.scalar(
        select(Report)
        .options(
            selectinload(Report.reporter),
            selectinload(Report.resolver),
            selectinload(Report.article).selectinload(Article.district),
            selectinload(Report.article).selectinload(Article.author),
            selectinload(Report.comment).selectinload(Comment.user),
            selectinload(Report.comment)
            .selectinload(Comment.article)
            .selectinload(Article.district),
        )
        .where(Report.id == report_id)
    )


async def create_report(
    db: AsyncSession,
    *,
    reporter: User,
    payload: ReportCreateRequest,
) -> ReportOut:
    """Create an open moderation report for a published article or visible comment."""
    article_id: UUID | None = None
    comment_id: UUID | None = None

    if payload.target_type == ReportTargetType.ARTICLE:
        article = await db.scalar(select(Article).where(Article.id == payload.target_id))
        if article is None or article.status != ArticleStatus.PUBLISHED:
            raise AppException(
                message="Published article not found.",
                status_code=status.HTTP_404_NOT_FOUND,
                error_code="article_not_found",
            )
        if article.author_id == reporter.id:
            raise AppException(
                message="You cannot report your own article.",
                status_code=status.HTTP_400_BAD_REQUEST,
                error_code="cannot_report_own_content",
            )
        article_id = article.id
        existing = await db.scalar(
            select(Report).where(
                Report.reporter_id == reporter.id,
                Report.target_type == ReportTargetType.ARTICLE,
                Report.article_id == article_id,
                Report.status.in_([ReportStatus.OPEN, ReportStatus.UNDER_REVIEW]),
            )
        )
        if existing is not None:
            raise AppException(
                message="You already have an active report for this article.",
                status_code=status.HTTP_409_CONFLICT,
                error_code="duplicate_report",
            )
    else:
        comment = await db.scalar(
            select(Comment)
            .options(selectinload(Comment.article))
            .where(Comment.id == payload.target_id)
        )
        if (
            comment is None
            or comment.is_deleted
            or comment.is_hidden
            or comment.article is None
            or comment.article.status != ArticleStatus.PUBLISHED
        ):
            raise AppException(
                message="Comment not found.",
                status_code=status.HTTP_404_NOT_FOUND,
                error_code="comment_not_found",
            )
        if comment.user_id == reporter.id:
            raise AppException(
                message="You cannot report your own comment.",
                status_code=status.HTTP_400_BAD_REQUEST,
                error_code="cannot_report_own_content",
            )
        comment_id = comment.id
        existing = await db.scalar(
            select(Report).where(
                Report.reporter_id == reporter.id,
                Report.target_type == ReportTargetType.COMMENT,
                Report.comment_id == comment_id,
                Report.status.in_([ReportStatus.OPEN, ReportStatus.UNDER_REVIEW]),
            )
        )
        if existing is not None:
            raise AppException(
                message="You already have an active report for this comment.",
                status_code=status.HTTP_409_CONFLICT,
                error_code="duplicate_report",
            )

    report = Report(
        reporter_id=reporter.id,
        target_type=payload.target_type,
        article_id=article_id,
        comment_id=comment_id,
        reason=payload.reason,
        details=payload.details,
        status=ReportStatus.OPEN,
    )
    db.add(report)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise AppException(
            message="You already have an active report for this item.",
            status_code=status.HTTP_409_CONFLICT,
            error_code="duplicate_report",
        ) from exc

    loaded = await _load_report(db, report.id)
    assert loaded is not None
    logger.info(
        "Moderation report created report_id=%s target_type=%s reporter_id=%s",
        loaded.id,
        loaded.target_type.value,
        reporter.id,
    )
    return _to_report_out(loaded)


async def list_my_reports(
    db: AsyncSession,
    *,
    reporter: User,
    status_filter: ReportStatus | None = None,
    page: int = 1,
    limit: int = 20,
) -> ReportListResponse:
    """List reports submitted by the authenticated user."""
    filters = [Report.reporter_id == reporter.id]
    if status_filter is not None:
        filters.append(Report.status == status_filter)

    total = (
        await db.scalar(select(func.count()).select_from(Report).where(and_(*filters)))
    ) or 0

    rows = (
        (
            await db.execute(
                select(Report)
                .options(
                    selectinload(Report.reporter),
                    selectinload(Report.resolver),
                    selectinload(Report.article).selectinload(Article.district),
                    selectinload(Report.article).selectinload(Article.author),
                    selectinload(Report.comment).selectinload(Comment.user),
                    selectinload(Report.comment)
                    .selectinload(Comment.article)
                    .selectinload(Article.district),
                )
                .where(and_(*filters))
                .order_by(Report.created_at.desc())
                .offset((page - 1) * limit)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )

    items = [_to_report_out(r) for r in rows]
    pages = math.ceil(total / limit) if total > 0 else 0
    return ReportListResponse(items=items, total=total, page=page, limit=limit, pages=pages)


async def list_reports(
    db: AsyncSession,
    *,
    actor: User,
    status_filter: ReportStatus | None = None,
    target_type: ReportTargetType | None = None,
    district_id: int | None = None,
    page: int = 1,
    limit: int = 20,
) -> ReportListResponse:
    """List moderation reports (district-scoped for editors; statewide for admins)."""
    filters = []
    if status_filter is not None:
        filters.append(Report.status == status_filter)
    if target_type is not None:
        filters.append(Report.target_type == target_type)

    if actor.role == UserRole.EDITOR:
        assigned_ids = await get_editor_assigned_district_ids(db, actor.id)
        if district_id is not None:
            await ensure_district_access(db, actor, district_id)
            target_district_ids = [district_id]
        else:
            target_district_ids = list(assigned_ids)
        if not target_district_ids:
            return ReportListResponse(items=[], total=0, page=page, limit=limit, pages=0)
        filters.append(
            or_(
                Report.article.has(Article.district_id.in_(target_district_ids)),
                Report.comment.has(Comment.article.has(Article.district_id.in_(target_district_ids))),
            )
        )
    elif district_id is not None:
        filters.append(
            or_(
                Report.article.has(Article.district_id == district_id),
                Report.comment.has(Comment.article.has(Article.district_id == district_id)),
            )
        )

    where_clause = and_(*filters) if filters else True
    total = (
        await db.scalar(select(func.count()).select_from(Report).where(where_clause))
    ) or 0

    status_rank = case(
        (Report.status == ReportStatus.OPEN, 0),
        (Report.status == ReportStatus.UNDER_REVIEW, 1),
        (Report.status == ReportStatus.RESOLVED, 2),
        else_=3,
    )

    rows = (
        (
            await db.execute(
                select(Report)
                .options(
                    selectinload(Report.reporter),
                    selectinload(Report.resolver),
                    selectinload(Report.article).selectinload(Article.district),
                    selectinload(Report.article).selectinload(Article.author),
                    selectinload(Report.comment).selectinload(Comment.user),
                    selectinload(Report.comment)
                    .selectinload(Comment.article)
                    .selectinload(Article.district),
                )
                .where(where_clause)
                .order_by(status_rank.asc(), Report.created_at.desc())
                .offset((page - 1) * limit)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )

    items = [_to_report_out(r) for r in rows]
    pages = math.ceil(total / limit) if total > 0 else 0
    return ReportListResponse(items=items, total=total, page=page, limit=limit, pages=pages)


async def get_report_detail(
    db: AsyncSession,
    *,
    report_id: UUID,
    actor: User,
) -> ReportOut:
    """Retrieve a single report (allowed for its reporter, assigned editor, or admin+)."""
    report = await _load_report(db, report_id)
    if report is None:
        raise AppException(
            message="Moderation report not found.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="report_not_found",
        )

    if report.reporter_id == actor.id or actor.role in (UserRole.ADMIN, UserRole.SUPER_ADMIN):
        return _to_report_out(report)

    if actor.role == UserRole.EDITOR:
        district_id = _get_target_district_id(report)
        if district_id is None:
            raise AppException(
                message="You do not have permission to view this report.",
                status_code=status.HTTP_403_FORBIDDEN,
                error_code="insufficient_permissions",
            )
        await ensure_district_access(db, actor, district_id)
        return _to_report_out(report)

    raise AppException(
        message="You do not have permission to view this report.",
        status_code=status.HTTP_403_FORBIDDEN,
        error_code="insufficient_permissions",
    )


async def _authorize_moderator_action(
    db: AsyncSession,
    *,
    report: Report,
    actor: User,
) -> None:
    if actor.role == UserRole.EDITOR:
        district_id = _get_target_district_id(report)
        if district_id is None:
            raise AppException(
                message="Target district could not be verified for editorial review.",
                status_code=status.HTTP_403_FORBIDDEN,
                error_code="district_access_denied",
            )
        await ensure_district_access(db, actor, district_id)

    target_author_id = _get_target_author_id(report)
    if target_author_id is not None and target_author_id == actor.id:
        raise AppException(
            message="Moderators cannot review or resolve reports against their own content.",
            status_code=status.HTTP_403_FORBIDDEN,
            error_code="self_moderation_forbidden",
        )

    if report.reporter_id == actor.id and actor.role == UserRole.EDITOR:
        raise AppException(
            message="Editors cannot moderate reports they submitted.",
            status_code=status.HTTP_403_FORBIDDEN,
            error_code="self_review_forbidden",
        )


async def review_report(
    db: AsyncSession,
    *,
    report_id: UUID,
    actor: User,
    payload: ReportReviewRequest | None = None,
) -> ReportOut:
    """Move an open report into under_review status."""
    report = await _load_report(db, report_id)
    if report is None:
        raise AppException(
            message="Moderation report not found.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="report_not_found",
        )

    await _authorize_moderator_action(db, report=report, actor=actor)

    if report.status != ReportStatus.OPEN:
        raise AppException(
            message=f"Only 'open' reports can be moved to review (current: '{report.status.value}').",
            status_code=status.HTTP_409_CONFLICT,
            error_code="invalid_report_transition",
        )

    report.status = ReportStatus.UNDER_REVIEW
    if payload and payload.note:
        report.resolution_note = payload.note

    await db.commit()
    loaded = await _load_report(db, report.id)
    assert loaded is not None
    logger.info("Moderation report moved to review report_id=%s actor_id=%s", loaded.id, actor.id)
    return _to_report_out(loaded)


async def resolve_report(
    db: AsyncSession,
    *,
    report_id: UUID,
    actor: User,
    payload: ReportResolveRequest,
    background_tasks: BackgroundTasks | None = None,
) -> ReportOut:
    """Resolve or dismiss an active report with optional target moderation side-effect."""
    report = await _load_report(db, report_id)
    if report is None:
        raise AppException(
            message="Moderation report not found.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="report_not_found",
        )

    await _authorize_moderator_action(db, report=report, actor=actor)

    if report.status in (ReportStatus.RESOLVED, ReportStatus.DISMISSED):
        raise AppException(
            message=f"Report is already closed (status: '{report.status.value}').",
            status_code=status.HTTP_409_CONFLICT,
            error_code="report_already_closed",
        )

    if payload.decision == ReportStatus.DISMISSED and payload.action != ReportModerationAction.NONE:
        raise AppException(
            message="Moderation content removal actions can only be applied when resolving a report.",
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            error_code="invalid_moderation_action",
        )

    if payload.action == ReportModerationAction.DELETE_COMMENT:
        if report.target_type != ReportTargetType.COMMENT or report.comment_id is None:
            raise AppException(
                message="delete_comment action is only valid for comment reports.",
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                error_code="invalid_moderation_action",
            )
        if report.comment is not None and not report.comment.is_deleted:
            await engagement_service.delete_comment(db, comment_id=report.comment_id, actor=actor)

    elif payload.action == ReportModerationAction.ARCHIVE_ARTICLE:
        if actor.role not in (UserRole.ADMIN, UserRole.SUPER_ADMIN):
            raise AppException(
                message="Only Administrators can archive reported articles.",
                status_code=status.HTTP_403_FORBIDDEN,
                error_code="insufficient_permissions",
            )
        if report.target_type != ReportTargetType.ARTICLE or report.article_id is None:
            raise AppException(
                message="archive_article action is only valid for article reports.",
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                error_code="invalid_moderation_action",
            )
        if report.article is not None and report.article.status != ArticleStatus.ARCHIVED:
            await workflow_service.admin_archive_article(
                db,
                article_id=report.article_id,
                actor=actor,
                reason=payload.resolution_note,
                background_tasks=background_tasks,
            )

    report_to_update = await _load_report(db, report_id)
    assert report_to_update is not None
    report_to_update.status = payload.decision
    report_to_update.resolved_by = actor.id
    report_to_update.resolution_note = payload.resolution_note
    report_to_update.resolved_at = _utc_now()

    await db.commit()
    loaded = await _load_report(db, report_to_update.id)
    assert loaded is not None
    logger.info(
        "Moderation report closed report_id=%s decision=%s action=%s actor_id=%s",
        loaded.id,
        loaded.status.value,
        payload.action.value,
        actor.id,
    )
    return _to_report_out(loaded)
