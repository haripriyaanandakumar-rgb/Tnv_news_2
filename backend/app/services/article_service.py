"""Article authoring, retrieval, archival, and public news query/search service."""

import math
import re
from datetime import date, datetime, time, timezone
from uuid import UUID

from fastapi import BackgroundTasks, status
from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import ensure_district_access
from app.core.exceptions import AppException
from app.core.logging import get_logger
from app.models.article import Article, ArticleMedia, ArticleWorkflowLog
from app.models.engagement import ArticleLike, Bookmark
from app.models.enums import ArticleStatus, UserRole
from app.models.taxonomy import Category, District
from app.models.user import User
from app.schemas.article import (
    ArticleArchiveResponse,
    ArticleCreateRequest,
    ArticleDetailOut,
    ArticleListResponse,
    ArticleSummaryOut,
    ArticleUpdateRequest,
    AuthorBriefOut,
    CategoryBriefOut,
    DistrictBriefOut,
    NewsSortOption,
)

logger = get_logger(__name__)

WORDS_PER_MINUTE = 200


def estimate_reading_time_minutes(title: str, description: str, content: str) -> int:
    """Estimate reading time in whole minutes (minimum 1 minute)."""
    words = len(f"{title} {description} {content}".split())
    return max(1, math.ceil(words / WORDS_PER_MINUTE))


def _slugify_title(title: str) -> str:
    """Generate a URL-friendly base slug from an article title."""
    slug = re.sub(r"[^a-z0-9]+", "-", title.strip().lower()).strip("-")
    if not slug:
        slug = "tnv-story"
    return slug[:180].strip("-") or "tnv-story"


async def _generate_unique_slug(db: AsyncSession, title: str) -> str:
    """Generate a unique article slug by appending a numeric suffix if needed."""
    base_slug = _slugify_title(title)
    candidate = base_slug
    suffix = 2

    while True:
        existing = await db.scalar(select(Article.id).where(Article.slug == candidate))
        if existing is None:
            return candidate
        candidate = f"{base_slug}-{suffix}"
        suffix += 1


def _to_summary_out(
    article: Article,
    *,
    liked_ids: set[UUID] | None = None,
    bookmarked_ids: set[UUID] | None = None,
) -> ArticleSummaryOut:
    return ArticleSummaryOut(
        id=article.id,
        slug=article.slug,
        title=article.title,
        description=article.description,
        cover_image_url=article.cover_image_url,
        video_url=article.video_url,
        district=DistrictBriefOut.model_validate(article.district),
        category=CategoryBriefOut.model_validate(article.category),
        author=AuthorBriefOut.model_validate(article.author),
        status=article.status,
        is_featured=article.is_featured,
        featured_order=article.featured_order,
        reading_time_minutes=estimate_reading_time_minutes(
            article.title, article.description, article.content
        ),
        views_count=article.views_count,
        likes_count=article.likes_count,
        comments_count=article.comments_count,
        popularity_score=article.likes_count + article.comments_count,
        is_liked_by_current_user=article.id in (liked_ids or set()),
        is_bookmarked_by_current_user=article.id in (bookmarked_ids or set()),
        published_at=article.published_at,
        created_at=article.created_at,
        updated_at=article.updated_at,
    )


def _to_detail_out(
    article: Article,
    *,
    liked_ids: set[UUID] | None = None,
    bookmarked_ids: set[UUID] | None = None,
) -> ArticleDetailOut:
    summary = _to_summary_out(
        article,
        liked_ids=liked_ids,
        bookmarked_ids=bookmarked_ids,
    )
    return ArticleDetailOut(
        **summary.model_dump(),
        content=article.content,
        rejection_reason=article.rejection_reason,
        editor_reviewed_at=article.editor_reviewed_at,
    )


async def _fetch_user_engagement_flags(
    db: AsyncSession,
    user_id: UUID | None,
    article_ids: list[UUID],
) -> tuple[set[UUID], set[UUID]]:
    """Batch-fetch liked and bookmarked article IDs for a user without N+1 queries."""
    if user_id is None or not article_ids:
        return set(), set()

    liked = set(
        (
            await db.execute(
                select(ArticleLike.article_id).where(
                    ArticleLike.user_id == user_id,
                    ArticleLike.article_id.in_(article_ids),
                )
            )
        )
        .scalars()
        .all()
    )
    bookmarked = set(
        (
            await db.execute(
                select(Bookmark.article_id).where(
                    Bookmark.user_id == user_id,
                    Bookmark.article_id.in_(article_ids),
                )
            )
        )
        .scalars()
        .all()
    )
    return liked, bookmarked


async def _validate_district_and_category(
    db: AsyncSession,
    *,
    district_id: int | None,
    category_id: int | None,
) -> None:
    if district_id is not None:
        d_exists = await db.scalar(select(District.id).where(District.id == district_id))
        if d_exists is None:
            raise AppException(
                message="Selected district does not exist.",
                status_code=status.HTTP_404_NOT_FOUND,
                error_code="district_not_found",
            )
    if category_id is not None:
        cat = await db.scalar(select(Category).where(Category.id == category_id))
        if cat is None or not cat.is_active:
            raise AppException(
                message="Selected category does not exist or is inactive.",
                status_code=status.HTTP_404_NOT_FOUND,
                error_code="category_not_found",
            )


async def _attach_media_records(
    db: AsyncSession,
    *,
    article: Article,
    media_ids: list[UUID],
    actor: User,
) -> None:
    """Validate ownership of uploaded media records and link them to the article."""
    if not media_ids:
        return
    unique_ids = list(dict.fromkeys(media_ids))
    rows = (
        (await db.execute(select(ArticleMedia).where(ArticleMedia.id.in_(unique_ids))))
        .scalars()
        .all()
    )
    found_map = {row.id: row for row in rows}
    missing = [str(mid) for mid in unique_ids if mid not in found_map]
    if missing:
        raise AppException(
            message=f"Media item(s) not found: {', '.join(missing)}",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="media_not_found",
        )

    is_admin = actor.role in (UserRole.ADMIN, UserRole.SUPER_ADMIN)
    for media in rows:
        if not is_admin and media.uploaded_by != actor.id:
            raise AppException(
                message="You cannot attach media uploaded by another user.",
                status_code=status.HTTP_403_FORBIDDEN,
                error_code="media_ownership_forbidden",
            )
        if media.article_id is not None and media.article_id != article.id:
            raise AppException(
                message="Media item is already attached to another article.",
                status_code=status.HTTP_409_CONFLICT,
                error_code="media_already_attached",
            )
        media.article_id = article.id


async def _load_article_with_relations(
    db: AsyncSession,
    *,
    article_id: UUID | None = None,
    slug: str | None = None,
) -> Article | None:
    stmt = (
        select(Article)
        .options(
            selectinload(Article.district),
            selectinload(Article.category),
            selectinload(Article.author),
        )
        .execution_options(populate_existing=True)
    )
    if article_id is not None:
        stmt = stmt.where(Article.id == article_id)
    elif slug is not None:
        stmt = stmt.where(Article.slug == slug)
    else:
        return None
    return await db.scalar(stmt)


async def create_article(
    db: AsyncSession,
    *,
    author: User,
    payload: ArticleCreateRequest,
    background_tasks: BackgroundTasks | None = None,
) -> ArticleDetailOut:
    """Create a new article as draft or pending_review (never published automatically)."""
    await _validate_district_and_category(
        db,
        district_id=payload.district_id,
        category_id=payload.category_id,
    )

    slug = await _generate_unique_slug(db, payload.title)
    initial_status = (
        ArticleStatus.PENDING_REVIEW
        if payload.submit_for_review
        else ArticleStatus.DRAFT
    )

    article = Article(
        slug=slug,
        title=payload.title,
        description=payload.description,
        content=payload.content,
        cover_image_url=str(payload.cover_image_url) if payload.cover_image_url else None,
        video_url=str(payload.video_url) if payload.video_url else None,
        district_id=payload.district_id,
        category_id=payload.category_id,
        author_id=author.id,
        status=initial_status,
        is_featured=False,
    )
    db.add(article)
    await db.flush()

    await _attach_media_records(
        db,
        article=article,
        media_ids=payload.media_ids,
        actor=author,
    )

    wf_log = ArticleWorkflowLog(
        article_id=article.id,
        actor_id=author.id,
        from_status=None,
        to_status=initial_status,
        note=(
            "Article created and submitted for review."
            if payload.submit_for_review
            else "Article saved as draft."
        ),
    )
    db.add(wf_log)
    await db.commit()

    created = await _load_article_with_relations(db, article_id=article.id)
    assert created is not None
    if created.status == ArticleStatus.PENDING_REVIEW:
        from app.services.notification_service import notify_article_submitted

        await notify_article_submitted(
            db,
            article=created,
            event_id=wf_log.id,
            background_tasks=background_tasks,
        )
    logger.info(
        "Article created article_id=%s author_id=%s status=%s",
        created.id,
        author.id,
        created.status.value,
    )
    return _to_detail_out(created)


async def get_article_by_id(
    db: AsyncSession,
    *,
    article_id: UUID,
    current_user: User | None,
) -> ArticleDetailOut:
    """Retrieve an article by ID while enforcing privacy for unpublished states."""
    article = await _load_article_with_relations(db, article_id=article_id)
    if article is None:
        raise AppException(
            message="Article not found.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="article_not_found",
        )

    if article.status == ArticleStatus.PUBLISHED:
        liked_ids, bookmarked_ids = await _fetch_user_engagement_flags(
            db,
            current_user.id if current_user else None,
            [article.id],
        )
        return _to_detail_out(article, liked_ids=liked_ids, bookmarked_ids=bookmarked_ids)

    if current_user is None:
        raise AppException(
            message="Authentication is required to view unpublished articles.",
            status_code=status.HTTP_401_UNAUTHORIZED,
            error_code="not_authenticated",
        )

    if article.author_id == current_user.id:
        return _to_detail_out(article)

    if current_user.role in (UserRole.ADMIN, UserRole.SUPER_ADMIN):
        return _to_detail_out(article)

    if current_user.role == UserRole.EDITOR:
        await ensure_district_access(db, current_user, article.district_id)
        return _to_detail_out(article)

    raise AppException(
        message="You do not have permission to view this unpublished article.",
        status_code=status.HTTP_403_FORBIDDEN,
        error_code="insufficient_permissions",
    )


async def update_article(
    db: AsyncSession,
    *,
    article_id: UUID,
    actor: User,
    payload: ArticleUpdateRequest,
) -> ArticleDetailOut:
    """Update permitted article fields while enforcing workflow, ownership, and district rules."""
    article = await _load_article_with_relations(db, article_id=article_id)
    if article is None:
        raise AppException(
            message="Article not found.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="article_not_found",
        )

    if article.status == ArticleStatus.ARCHIVED:
        raise AppException(
            message="Archived articles cannot be edited.",
            status_code=status.HTTP_409_CONFLICT,
            error_code="article_archived",
        )

    is_admin = actor.role in (UserRole.ADMIN, UserRole.SUPER_ADMIN)
    is_owner = article.author_id == actor.id

    if is_admin:
        pass
    elif actor.role == UserRole.EDITOR:
        await ensure_district_access(db, actor, article.district_id)
        if not is_owner and article.status not in (
            ArticleStatus.PENDING_REVIEW,
            ArticleStatus.EDITOR_APPROVED,
        ):
            raise AppException(
                message="Editors can only edit articles under active editorial review in assigned districts.",
                status_code=status.HTTP_403_FORBIDDEN,
                error_code="article_edit_forbidden",
            )
        if is_owner and article.status not in (
            ArticleStatus.DRAFT,
            ArticleStatus.REJECTED,
            ArticleStatus.PENDING_REVIEW,
        ):
            raise AppException(
                message="This article cannot be edited in its current status.",
                status_code=status.HTTP_409_CONFLICT,
                error_code="article_not_editable",
            )
    elif is_owner:
        if article.status not in (ArticleStatus.DRAFT, ArticleStatus.REJECTED):
            raise AppException(
                message="Authors can only edit articles in 'draft' or 'rejected' status.",
                status_code=status.HTTP_409_CONFLICT,
                error_code="article_not_editable",
            )
    else:
        raise AppException(
            message="You do not have permission to edit this article.",
            status_code=status.HTTP_403_FORBIDDEN,
            error_code="insufficient_permissions",
        )

    fields_set = payload.model_fields_set

    if "district_id" in fields_set and payload.district_id is not None:
        if actor.role == UserRole.EDITOR and not is_admin:
            await ensure_district_access(db, actor, payload.district_id)
        await _validate_district_and_category(db, district_id=payload.district_id, category_id=None)
        article.district_id = payload.district_id

    if "category_id" in fields_set and payload.category_id is not None:
        await _validate_district_and_category(db, district_id=None, category_id=payload.category_id)
        article.category_id = payload.category_id

    if "title" in fields_set and payload.title is not None:
        article.title = payload.title
    if "description" in fields_set and payload.description is not None:
        article.description = payload.description
    if "content" in fields_set and payload.content is not None:
        article.content = payload.content
    if "cover_image_url" in fields_set:
        article.cover_image_url = str(payload.cover_image_url) if payload.cover_image_url else None
    if "video_url" in fields_set:
        article.video_url = str(payload.video_url) if payload.video_url else None

    if "media_ids" in fields_set and payload.media_ids is not None:
        await _attach_media_records(
            db,
            article=article,
            media_ids=payload.media_ids,
            actor=actor,
        )

    db.add(
        ArticleWorkflowLog(
            article_id=article.id,
            actor_id=actor.id,
            from_status=article.status,
            to_status=article.status,
            note="Article content updated.",
        )
    )
    await db.commit()

    updated = await _load_article_with_relations(db, article_id=article.id)
    assert updated is not None
    return _to_detail_out(updated)


async def archive_article(
    db: AsyncSession,
    *,
    article_id: UUID,
    actor: User,
) -> ArticleArchiveResponse:
    """Safely archive an article without hard-deleting records or audit history."""
    article = await db.scalar(select(Article).where(Article.id == article_id))
    if article is None:
        raise AppException(
            message="Article not found.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="article_not_found",
        )

    is_admin = actor.role in (UserRole.ADMIN, UserRole.SUPER_ADMIN)
    is_owner = article.author_id == actor.id

    if is_admin:
        pass
    elif is_owner:
        if article.status not in (ArticleStatus.DRAFT, ArticleStatus.REJECTED):
            raise AppException(
                message="Authors can only archive their own draft or rejected articles.",
                status_code=status.HTTP_403_FORBIDDEN,
                error_code="article_archive_forbidden",
            )
    else:
        raise AppException(
            message="You do not have permission to archive this article.",
            status_code=status.HTTP_403_FORBIDDEN,
            error_code="insufficient_permissions",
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

    db.add(
        ArticleWorkflowLog(
            article_id=article.id,
            actor_id=actor.id,
            from_status=previous_status,
            to_status=ArticleStatus.ARCHIVED,
            note="Article archived.",
        )
    )
    await db.commit()

    logger.info(
        "Article archived article_id=%s actor_id=%s from_status=%s",
        article.id,
        actor.id,
        previous_status.value,
    )
    return ArticleArchiveResponse(
        message="Article archived successfully.",
        article_id=article.id,
        status=ArticleStatus.ARCHIVED,
    )


async def list_my_articles(
    db: AsyncSession,
    *,
    author: User,
    status_filter: ArticleStatus | None = None,
    page: int = 1,
    limit: int = 12,
) -> ArticleListResponse:
    """Return paginated articles belonging to the authenticated user."""
    filters = [Article.author_id == author.id]
    if status_filter is not None:
        filters.append(Article.status == status_filter)

    total = (
        await db.scalar(select(func.count()).select_from(Article).where(*filters))
    ) or 0

    stmt = (
        select(Article)
        .options(
            selectinload(Article.district),
            selectinload(Article.category),
            selectinload(Article.author),
        )
        .where(*filters)
        .order_by(Article.updated_at.desc(), Article.created_at.desc())
        .offset((page - 1) * limit)
        .limit(limit)
    )
    articles = (await db.execute(stmt)).scalars().all()
    liked_ids, bookmarked_ids = await _fetch_user_engagement_flags(
        db, author.id, [a.id for a in articles]
    )
    items = [
        _to_summary_out(article, liked_ids=liked_ids, bookmarked_ids=bookmarked_ids)
        for article in articles
    ]
    pages = math.ceil(total / limit) if total > 0 else 0
    return ArticleListResponse(
        items=items,
        total=total,
        page=page,
        limit=limit,
        pages=pages,
    )


def _resolve_search_filter(db: AsyncSession, query_text: str):
    """Build parameterized search filter using PostgreSQL GIN tsvector or ILIKE fallback."""
    cleaned = query_text.strip()
    like_pattern = f"%{cleaned}%"
    ilike_clause = or_(
        Article.title.ilike(like_pattern),
        Article.description.ilike(like_pattern),
        Article.content.ilike(like_pattern),
    )

    bind = db.get_bind()
    dialect_name = bind.dialect.name if bind is not None else ""
    if dialect_name == "postgresql":
        fts_clause = text(
            "to_tsvector('english', coalesce(articles.title, '') || ' ' || "
            "coalesce(articles.description, '') || ' ' || coalesce(articles.content, '')) "
            "@@ plainto_tsquery('english', :fts_query)"
        ).bindparams(fts_query=cleaned)
        return or_(fts_clause, ilike_clause)

    return ilike_clause


async def _resolve_district_filter(db: AsyncSession, district_value: str) -> int | None:
    cleaned = district_value.strip()
    if cleaned.isdigit():
        return int(cleaned)
    return await db.scalar(
        select(District.id).where(
            or_(
                District.slug == cleaned.lower(),
                func.lower(District.name) == cleaned.lower(),
            )
        )
    )


async def _resolve_category_filter(db: AsyncSession, category_value: str) -> int | None:
    cleaned = category_value.strip()
    if cleaned.isdigit():
        return await db.scalar(
            select(Category.id).where(
                Category.id == int(cleaned),
                Category.is_active.is_(True),
            )
        )
    return await db.scalar(
        select(Category.id).where(
            Category.is_active.is_(True),
            or_(
                Category.slug == cleaned.lower(),
                func.lower(Category.name) == cleaned.lower(),
            ),
        )
    )


async def list_published_news(
    db: AsyncSession,
    *,
    district: str | None = None,
    category: str | None = None,
    q: str | None = None,
    author_id: UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    featured_only: bool = False,
    sort: NewsSortOption = NewsSortOption.LATEST,
    page: int = 1,
    limit: int = 12,
    current_user_id: UUID | None = None,
) -> ArticleListResponse:
    """Query published news with SQL filtering, search, pagination, and sorting."""
    filters = [Article.status == ArticleStatus.PUBLISHED]

    if featured_only:
        filters.append(Article.is_featured.is_(True))

    if district and district.strip() and district.strip().lower() != "all districts":
        resolved_district_id = await _resolve_district_filter(db, district)
        if resolved_district_id is None:
            return ArticleListResponse(items=[], total=0, page=page, limit=limit, pages=0)
        filters.append(Article.district_id == resolved_district_id)

    if category and category.strip():
        resolved_category_id = await _resolve_category_filter(db, category)
        if resolved_category_id is None:
            return ArticleListResponse(items=[], total=0, page=page, limit=limit, pages=0)
        filters.append(Article.category_id == resolved_category_id)
    else:
        # Ensure articles in deactivated categories do not surface in public listings.
        filters.append(
            Article.category_id.in_(
                select(Category.id).where(Category.is_active.is_(True))
            )
        )

    if author_id is not None:
        filters.append(Article.author_id == author_id)

    if date_from is not None:
        start_dt = datetime.combine(date_from, time.min, tzinfo=timezone.utc)
        filters.append(Article.published_at >= start_dt)

    if date_to is not None:
        end_dt = datetime.combine(date_to, time.max, tzinfo=timezone.utc)
        filters.append(Article.published_at <= end_dt)

    if q and q.strip():
        filters.append(_resolve_search_filter(db, q))

    total = (
        await db.scalar(
            select(func.count()).select_from(Article).where(and_(*filters))
        )
    ) or 0

    if featured_only:
        order_clauses = (
            Article.featured_order.is_(None).asc(),
            Article.featured_order.asc(),
            Article.published_at.desc(),
            Article.created_at.desc(),
        )
    elif sort == NewsSortOption.OLDEST:
        order_clauses = (
            Article.published_at.asc(),
            Article.created_at.asc(),
        )
    elif sort == NewsSortOption.MOST_VIEWED:
        order_clauses = (
            Article.views_count.desc(),
            Article.published_at.desc(),
            Article.created_at.desc(),
        )
    elif sort == NewsSortOption.MOST_LIKED:
        order_clauses = (
            Article.likes_count.desc(),
            Article.published_at.desc(),
            Article.created_at.desc(),
        )
    elif sort == NewsSortOption.POPULAR:
        # Official SRS & SDD formula: Popularity Score = Likes + Comments
        order_clauses = (
            (Article.likes_count + Article.comments_count).desc(),
            Article.published_at.desc(),
            Article.created_at.desc(),
        )
    else:  # NewsSortOption.LATEST
        order_clauses = (
            Article.published_at.desc(),
            Article.created_at.desc(),
        )

    stmt = (
        select(Article)
        .options(
            selectinload(Article.district),
            selectinload(Article.category),
            selectinload(Article.author),
        )
        .where(and_(*filters))
        .order_by(*order_clauses)
        .offset((page - 1) * limit)
        .limit(limit)
    )
    articles = (await db.execute(stmt)).scalars().all()
    liked_ids, bookmarked_ids = await _fetch_user_engagement_flags(
        db, current_user_id, [a.id for a in articles]
    )
    items = [
        _to_summary_out(article, liked_ids=liked_ids, bookmarked_ids=bookmarked_ids)
        for article in articles
    ]
    pages = math.ceil(total / limit) if total > 0 else 0
    return ArticleListResponse(
        items=items,
        total=total,
        page=page,
        limit=limit,
        pages=pages,
    )


async def get_published_news_by_slug(
    db: AsyncSession,
    slug: str,
    *,
    current_user_id: UUID | None = None,
) -> ArticleDetailOut:
    """Retrieve a single published article by its unique URL slug."""
    article = await _load_article_with_relations(db, slug=slug.strip().lower())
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
    liked_ids, bookmarked_ids = await _fetch_user_engagement_flags(
        db, current_user_id, [article.id]
    )
    return _to_detail_out(article, liked_ids=liked_ids, bookmarked_ids=bookmarked_ids)
