"""Engagement service: atomic likes, bookmarks, threaded comments, and deduplicated views."""

import hashlib
import math
from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import status
from sqlalchemy import and_, case, delete, exists, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload

from app.api.deps import ensure_district_access
from app.core.config import get_settings
from app.core.exceptions import AppException
from app.core.logging import get_logger
from app.models.article import Article
from app.models.engagement import ArticleLike, ArticleView, Bookmark, Comment
from app.models.enums import ArticleStatus, UserRole
from app.models.taxonomy import Category
from app.models.user import User
from app.schemas.engagement import (
    BookmarkItemOut,
    BookmarkListResponse,
    BookmarkStatusResponse,
    CommentAuthorOut,
    CommentCreateRequest,
    CommentDeleteResponse,
    CommentListResponse,
    CommentOut,
    CommentUpdateRequest,
    LikeStatusResponse,
    ViewTrackRequest,
    ViewTrackResponse,
)
from app.services.article_service import _fetch_user_engagement_flags, _to_summary_out

logger = get_logger(__name__)

REMOVED_COMMENT_PLACEHOLDER = "This comment has been removed"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


async def _ensure_published_article(db: AsyncSession, article_id: UUID) -> Article:
    """Fetch a published article in an active category or raise 404."""
    article = await db.scalar(
        select(Article)
        .options(selectinload(Article.category))
        .where(Article.id == article_id)
    )
    if (
        article is None
        or article.status != ArticleStatus.PUBLISHED
        or not article.category.is_active
    ):
        raise AppException(
            message="Published article not found.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="article_not_found",
        )
    return article


async def _insert_ignore(db: AsyncSession, model, values: dict) -> int:
    """Execute a dialect-safe INSERT ... ON CONFLICT DO NOTHING and return rowcount."""
    bind = db.get_bind()
    dialect_name = bind.dialect.name if bind is not None else "postgresql"
    if dialect_name == "sqlite":
        stmt = sqlite_insert(model).values(**values).on_conflict_do_nothing()
    else:
        stmt = pg_insert(model).values(**values).on_conflict_do_nothing()
    result = await db.execute(stmt)
    return result.rowcount or 0


# --- Likes ---


async def like_article(
    db: AsyncSession,
    *,
    article_id: UUID,
    user: User,
) -> LikeStatusResponse:
    """Atomically add a like for a published article (idempotent under concurrency)."""
    await _ensure_published_article(db, article_id)

    inserted = await _insert_ignore(
        db,
        ArticleLike,
        {"user_id": user.id, "article_id": article_id},
    )
    if inserted > 0:
        await db.execute(
            update(Article)
            .where(Article.id == article_id)
            .values(likes_count=Article.likes_count + 1)
        )
    await db.commit()

    likes_count = (
        await db.scalar(select(Article.likes_count).where(Article.id == article_id))
    ) or 0
    return LikeStatusResponse(
        article_id=article_id,
        liked=True,
        likes_count=likes_count,
    )


async def unlike_article(
    db: AsyncSession,
    *,
    article_id: UUID,
    user: User,
) -> LikeStatusResponse:
    """Remove the current user's like safely (safe on repeated calls)."""
    await _ensure_published_article(db, article_id)

    res = await db.execute(
        delete(ArticleLike).where(
            ArticleLike.user_id == user.id,
            ArticleLike.article_id == article_id,
        )
    )
    if (res.rowcount or 0) > 0:
        await db.execute(
            update(Article)
            .where(Article.id == article_id)
            .values(
                likes_count=case(
                    (Article.likes_count > 0, Article.likes_count - 1),
                    else_=0,
                )
            )
        )
    await db.commit()

    likes_count = (
        await db.scalar(select(Article.likes_count).where(Article.id == article_id))
    ) or 0
    return LikeStatusResponse(
        article_id=article_id,
        liked=False,
        likes_count=likes_count,
    )


# --- Bookmarks ---


async def bookmark_article(
    db: AsyncSession,
    *,
    article_id: UUID,
    user: User,
) -> BookmarkStatusResponse:
    """Bookmark a published article for the authenticated user."""
    await _ensure_published_article(db, article_id)

    await _insert_ignore(
        db,
        Bookmark,
        {"user_id": user.id, "article_id": article_id},
    )
    await db.commit()
    return BookmarkStatusResponse(article_id=article_id, bookmarked=True)


async def remove_bookmark(
    db: AsyncSession,
    *,
    article_id: UUID,
    user: User,
) -> BookmarkStatusResponse:
    """Remove the authenticated user's bookmark safely."""
    await db.execute(
        delete(Bookmark).where(
            Bookmark.user_id == user.id,
            Bookmark.article_id == article_id,
        )
    )
    await db.commit()
    return BookmarkStatusResponse(article_id=article_id, bookmarked=False)


async def list_user_bookmarks(
    db: AsyncSession,
    *,
    user: User,
    page: int = 1,
    limit: int = 12,
) -> BookmarkListResponse:
    """List the authenticated user's bookmarked publicly visible articles newest-first."""
    base_filters = [
        Bookmark.user_id == user.id,
        Article.status == ArticleStatus.PUBLISHED,
        Category.is_active.is_(True),
    ]

    total = (
        await db.scalar(
            select(func.count())
            .select_from(Bookmark)
            .join(Article, Article.id == Bookmark.article_id)
            .join(Category, Category.id == Article.category_id)
            .where(and_(*base_filters))
        )
    ) or 0

    stmt = (
        select(Bookmark, Article)
        .join(Article, Article.id == Bookmark.article_id)
        .join(Category, Category.id == Article.category_id)
        .options(
            selectinload(Article.district),
            selectinload(Article.category),
            selectinload(Article.author),
        )
        .where(and_(*base_filters))
        .order_by(Bookmark.created_at.desc())
        .offset((page - 1) * limit)
        .limit(limit)
    )
    rows = (await db.execute(stmt)).all()
    article_ids = [art.id for _, art in rows]
    liked_ids, bookmarked_ids = await _fetch_user_engagement_flags(db, user.id, article_ids)

    items = [
        BookmarkItemOut(
            bookmarked_at=bm.created_at,
            article=_to_summary_out(
                art,
                liked_ids=liked_ids,
                bookmarked_ids=bookmarked_ids,
            ),
        )
        for bm, art in rows
    ]
    pages = math.ceil(total / limit) if total > 0 else 0
    return BookmarkListResponse(
        items=items,
        total=total,
        page=page,
        limit=limit,
        pages=pages,
    )


# --- Threaded Comments ---


def _serialize_comment(comment: Comment) -> CommentOut:
    """Format comment safely; mask author and content when soft-deleted with replies."""
    if comment.is_deleted or comment.is_hidden:
        return CommentOut(
            id=comment.id,
            article_id=comment.article_id,
            parent_id=comment.parent_id,
            content=REMOVED_COMMENT_PLACEHOLDER,
            is_deleted=True,
            author=None,
            created_at=comment.created_at,
            updated_at=comment.updated_at,
        )
    return CommentOut(
        id=comment.id,
        article_id=comment.article_id,
        parent_id=comment.parent_id,
        content=comment.content,
        is_deleted=False,
        author=CommentAuthorOut.model_validate(comment.user),
        created_at=comment.created_at,
        updated_at=comment.updated_at,
    )


async def list_article_comments(
    db: AsyncSession,
    *,
    article_id: UUID,
    page: int = 1,
    limit: int = 20,
) -> CommentListResponse:
    """List chronological comments while preserving deleted parents that still have replies."""
    await _ensure_published_article(db, article_id)

    child_alias = aliased(Comment)
    has_active_child = exists(
        select(1).where(
            child_alias.parent_id == Comment.id,
            child_alias.is_hidden.is_(False),
            child_alias.is_deleted.is_(False),
        )
    )

    visibility_filter = and_(
        Comment.article_id == article_id,
        Comment.is_hidden.is_(False),
        or_(
            Comment.is_deleted.is_(False),
            and_(Comment.is_deleted.is_(True), has_active_child),
        ),
    )

    total = (
        await db.scalar(select(func.count()).select_from(Comment).where(visibility_filter))
    ) or 0

    stmt = (
        select(Comment)
        .options(selectinload(Comment.user))
        .where(visibility_filter)
        .order_by(Comment.created_at.asc(), Comment.id.asc())
        .offset((page - 1) * limit)
        .limit(limit)
    )
    comments = (await db.execute(stmt)).scalars().all()
    items = [_serialize_comment(c) for c in comments]
    pages = math.ceil(total / limit) if total > 0 else 0
    return CommentListResponse(
        items=items,
        total=total,
        page=page,
        limit=limit,
        pages=pages,
    )


async def create_comment(
    db: AsyncSession,
    *,
    article_id: UUID,
    user: User,
    payload: CommentCreateRequest,
) -> CommentOut:
    """Create a top-level comment or reply on a published article."""
    await _ensure_published_article(db, article_id)

    if payload.parent_id is not None:
        parent = await db.scalar(select(Comment).where(Comment.id == payload.parent_id))
        if parent is None:
            raise AppException(
                message="Parent comment not found.",
                status_code=status.HTTP_404_NOT_FOUND,
                error_code="parent_comment_not_found",
            )
        if parent.article_id != article_id:
            raise AppException(
                message="Parent comment belongs to a different article.",
                status_code=status.HTTP_400_BAD_REQUEST,
                error_code="parent_comment_article_mismatch",
            )
        if parent.is_deleted or parent.is_hidden:
            raise AppException(
                message="Cannot reply to a deleted or hidden comment.",
                status_code=status.HTTP_409_CONFLICT,
                error_code="cannot_reply_to_deleted_comment",
            )

    comment = Comment(
        article_id=article_id,
        user_id=user.id,
        parent_id=payload.parent_id,
        content=payload.content,
        is_hidden=False,
        is_deleted=False,
    )
    db.add(comment)
    await db.execute(
        update(Article)
        .where(Article.id == article_id)
        .values(comments_count=Article.comments_count + 1)
    )
    await db.commit()

    loaded = await db.scalar(
        select(Comment).options(selectinload(Comment.user)).where(Comment.id == comment.id)
    )
    assert loaded is not None
    return _serialize_comment(loaded)


async def update_comment(
    db: AsyncSession,
    *,
    comment_id: UUID,
    user: User,
    payload: CommentUpdateRequest,
) -> CommentOut:
    """Allow comment author to update their own non-deleted comment."""
    comment = await db.scalar(
        select(Comment).options(selectinload(Comment.user)).where(Comment.id == comment_id)
    )
    if comment is None:
        raise AppException(
            message="Comment not found.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="comment_not_found",
        )

    if comment.user_id != user.id:
        raise AppException(
            message="You can only edit your own comments.",
            status_code=status.HTTP_403_FORBIDDEN,
            error_code="comment_ownership_forbidden",
        )

    if comment.is_deleted or comment.is_hidden:
        raise AppException(
            message="Deleted or hidden comments cannot be edited.",
            status_code=status.HTTP_409_CONFLICT,
            error_code="cannot_edit_deleted_comment",
        )

    comment.content = payload.content
    await db.commit()
    await db.refresh(comment)
    return _serialize_comment(comment)


async def delete_comment(
    db: AsyncSession,
    *,
    comment_id: UUID,
    actor: User,
) -> CommentDeleteResponse:
    """Soft-delete a comment (author, district-assigned editor, or admin/super_admin)."""
    comment = await db.scalar(
        select(Comment)
        .options(selectinload(Comment.article))
        .where(Comment.id == comment_id)
    )
    if comment is None:
        raise AppException(
            message="Comment not found.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="comment_not_found",
        )

    is_owner = comment.user_id == actor.id
    is_admin = actor.role in (UserRole.ADMIN, UserRole.SUPER_ADMIN)

    if not is_owner and not is_admin:
        if actor.role == UserRole.EDITOR:
            await ensure_district_access(db, actor, comment.article.district_id)
        else:
            raise AppException(
                message="You do not have permission to delete this comment.",
                status_code=status.HTTP_403_FORBIDDEN,
                error_code="insufficient_permissions",
            )

    reply_count = (
        await db.scalar(
            select(func.count()).select_from(Comment).where(Comment.parent_id == comment.id)
        )
    ) or 0
    has_replies = reply_count > 0

    if not comment.is_deleted:
        comment.is_deleted = True
        comment.deleted_at = _utc_now()
        await db.execute(
            update(Article)
            .where(Article.id == comment.article_id)
            .values(
                comments_count=case(
                    (Article.comments_count > 0, Article.comments_count - 1),
                    else_=0,
                )
            )
        )
        await db.commit()

    return CommentDeleteResponse(
        comment_id=comment.id,
        deleted=True,
        has_replies=has_replies,
    )


# --- View Tracking & Deduplication ---


def _build_viewer_key(
    *,
    user: User | None,
    client_ip: str,
    user_agent: str,
    viewer_session_hint: str | None,
) -> str:
    """Build a privacy-conscious deduplication key without storing raw IP or UA."""
    if user is not None:
        return f"user:{user.id}"

    settings = get_settings()
    day_bucket = _utc_now().date().isoformat()
    raw_identifier = viewer_session_hint or f"{client_ip}:{user_agent[:120]}"
    secret = settings.JWT_SECRET_KEY.get_secret_value()
    digest = hashlib.sha256(
        f"{day_bucket}:{raw_identifier}:{secret}".encode("utf-8")
    ).hexdigest()[:32]
    return f"anon:{digest}"


async def track_article_view(
    db: AsyncSession,
    *,
    article_id: UUID,
    user: User | None,
    client_ip: str,
    user_agent: str,
    viewer_session_hint: str | None,
    payload: ViewTrackRequest | None = None,
) -> ViewTrackResponse:
    """Record a view event with 15-minute window deduplication and read-seconds capping."""
    settings = get_settings()
    article = await _ensure_published_article(db, article_id)

    req = payload or ViewTrackRequest()
    capped_seconds = min(req.read_seconds, settings.MAX_READ_SECONDS_PER_PING)
    viewer_key = _build_viewer_key(
        user=user,
        client_ip=client_ip,
        user_agent=user_agent,
        viewer_session_hint=viewer_session_hint,
    )

    bind = db.get_bind()
    dialect_name = bind.dialect.name if bind is not None else "postgresql"
    if dialect_name == "postgresql":
        await db.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
            {"lock_key": f"{article_id}:{viewer_key}"},
        )

    now = _utc_now()
    window_start = now - timedelta(minutes=settings.VIEW_DEDUP_WINDOW_MINUTES)

    recent_view = await db.scalar(
        select(ArticleView)
        .where(
            ArticleView.article_id == article_id,
            ArticleView.viewer_key == viewer_key,
            ArticleView.viewed_at >= window_start,
        )
        .order_by(ArticleView.viewed_at.desc())
        .limit(1)
    )

    if recent_view is not None:
        if capped_seconds > 0:
            recent_view.read_seconds = min(
                settings.MAX_READ_SECONDS_PER_PING,
                recent_view.read_seconds + capped_seconds,
            )
            await db.commit()
        return ViewTrackResponse(
            article_id=article_id,
            counted=False,
            views_count=article.views_count,
        )

    db.add(
        ArticleView(
            article_id=article_id,
            user_id=user.id if user else None,
            viewer_key=viewer_key,
            read_seconds=capped_seconds,
            viewed_at=now,
        )
    )
    await db.execute(
        update(Article)
        .where(Article.id == article_id)
        .values(views_count=Article.views_count + 1)
    )
    await db.commit()

    updated_views = (
        await db.scalar(select(Article.views_count).where(Article.id == article_id))
    ) or 0
    return ViewTrackResponse(
        article_id=article_id,
        counted=True,
        views_count=updated_views,
    )
