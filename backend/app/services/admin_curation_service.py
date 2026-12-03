"""Admin curation service: category management, featured news management, and dashboard KPIs."""

import math
import re
from uuid import UUID

from fastapi import status
from sqlalchemy import case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.exceptions import AppException
from app.core.logging import get_logger
from app.models.article import Article, ArticleWorkflowLog
from app.models.enums import ArticleStatus, UserRole
from app.models.taxonomy import Category, District
from app.models.user import User
from app.schemas.admin import AdminDashboardStatsOut, FeatureArticleRequest
from app.schemas.article import ArticleDetailOut, ArticleListResponse
from app.schemas.taxonomy import (
    AdminCategoryCreateRequest,
    AdminCategoryStatusRequest,
    AdminCategoryUpdateRequest,
    CategoryListResponse,
    CategoryOut,
)
from app.services.article_service import _to_detail_out, _to_summary_out
from app.services.workflow_service import _load_article_locked

logger = get_logger(__name__)


def _slugify_name(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    return slug or "category"


async def list_all_categories_admin(
    db: AsyncSession,
    *,
    include_inactive: bool = True,
    page: int = 1,
    limit: int = 50,
) -> CategoryListResponse:
    """List categories for Admin/Super Admin, optionally including deactivated categories."""
    count_expr = func.coalesce(
        func.sum(case((Article.status == ArticleStatus.PUBLISHED, 1), else_=0)),
        0,
    )
    filters = [] if include_inactive else [Category.is_active.is_(True)]

    count_stmt = select(func.count()).select_from(Category)
    if filters:
        count_stmt = count_stmt.where(*filters)
    total = (await db.scalar(count_stmt)) or 0

    stmt = (
        select(Category, count_expr.label("published_count"))
        .outerjoin(Article, Article.category_id == Category.id)
        .group_by(Category.id)
        .order_by(Category.id.asc())
        .offset((page - 1) * limit)
        .limit(limit)
    )
    if filters:
        stmt = stmt.where(*filters)

    rows = (await db.execute(stmt)).all()
    items = [
        CategoryOut(
            id=cat.id,
            name=cat.name,
            slug=cat.slug,
            description=cat.description,
            is_active=cat.is_active,
            published_articles_count=int(pub_count or 0),
            created_at=cat.created_at,
            updated_at=cat.updated_at,
        )
        for cat, pub_count in rows
    ]
    pages = math.ceil(total / limit) if total > 0 else 0
    return CategoryListResponse(items=items, total=total, page=page, limit=limit, pages=pages)


async def create_category(
    db: AsyncSession,
    *,
    payload: AdminCategoryCreateRequest,
) -> CategoryOut:
    """Create a new category with unique name and slug checks."""
    slug = (payload.slug or _slugify_name(payload.name)).strip().lower()

    conflict = await db.scalar(
        select(Category.id).where(
            or_(
                func.lower(Category.name) == payload.name.lower(),
                Category.slug == slug,
            )
        )
    )
    if conflict is not None:
        raise AppException(
            message="A category with this name or slug already exists.",
            status_code=status.HTTP_409_CONFLICT,
            error_code="category_already_exists",
        )

    category = Category(
        name=payload.name,
        slug=slug,
        description=payload.description.strip() if payload.description else None,
        is_active=True,
    )
    db.add(category)
    await db.commit()
    await db.refresh(category)

    return CategoryOut(
        id=category.id,
        name=category.name,
        slug=category.slug,
        description=category.description,
        is_active=category.is_active,
        published_articles_count=0,
        created_at=category.created_at,
        updated_at=category.updated_at,
    )


async def update_category(
    db: AsyncSession,
    *,
    category_id: int,
    payload: AdminCategoryUpdateRequest,
) -> CategoryOut:
    """Update category metadata while preserving ID and existing article references."""
    category = await db.scalar(select(Category).where(Category.id == category_id))
    if category is None:
        raise AppException(
            message="Category not found.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="category_not_found",
        )

    fields_set = payload.model_fields_set
    new_name = payload.name if ("name" in fields_set and payload.name is not None) else category.name
    new_slug = (
        payload.slug.strip().lower()
        if ("slug" in fields_set and payload.slug is not None)
        else category.slug
    )

    if new_name.lower() != category.name.lower() or new_slug != category.slug:
        conflict = await db.scalar(
            select(Category.id).where(
                Category.id != category.id,
                or_(
                    func.lower(Category.name) == new_name.lower(),
                    Category.slug == new_slug,
                ),
            )
        )
        if conflict is not None:
            raise AppException(
                message="Another category with this name or slug already exists.",
                status_code=status.HTTP_409_CONFLICT,
                error_code="category_already_exists",
            )

    category.name = new_name
    category.slug = new_slug
    if "description" in fields_set:
        category.description = payload.description.strip() if payload.description else None

    await db.commit()
    await db.refresh(category)

    pub_count = (
        await db.scalar(
            select(func.count())
            .select_from(Article)
            .where(Article.category_id == category.id, Article.status == ArticleStatus.PUBLISHED)
        )
    ) or 0

    return CategoryOut(
        id=category.id,
        name=category.name,
        slug=category.slug,
        description=category.description,
        is_active=category.is_active,
        published_articles_count=int(pub_count),
        created_at=category.created_at,
        updated_at=category.updated_at,
    )


async def update_category_status(
    db: AsyncSession,
    *,
    category_id: int,
    payload: AdminCategoryStatusRequest,
) -> CategoryOut:
    """Activate or soft-deactivate a category without breaking existing article FKs."""
    category = await db.scalar(select(Category).where(Category.id == category_id))
    if category is None:
        raise AppException(
            message="Category not found.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="category_not_found",
        )

    category.is_active = payload.is_active
    await db.commit()
    await db.refresh(category)

    pub_count = (
        await db.scalar(
            select(func.count())
            .select_from(Article)
            .where(Article.category_id == category.id, Article.status == ArticleStatus.PUBLISHED)
        )
    ) or 0

    return CategoryOut(
        id=category.id,
        name=category.name,
        slug=category.slug,
        description=category.description,
        is_active=category.is_active,
        published_articles_count=int(pub_count),
        created_at=category.created_at,
        updated_at=category.updated_at,
    )


async def list_featured_articles_admin(
    db: AsyncSession,
    *,
    page: int = 1,
    limit: int = 20,
) -> ArticleListResponse:
    """List featured published articles for admin curation."""
    filters = [
        Article.status == ArticleStatus.PUBLISHED,
        Article.is_featured.is_(True),
    ]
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
        .order_by(
            Article.featured_order.is_(None).asc(),
            Article.featured_order.asc(),
            Article.published_at.desc(),
        )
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


async def feature_article(
    db: AsyncSession,
    *,
    article_id: UUID,
    actor: User,
    payload: FeatureArticleRequest | None = None,
) -> ArticleDetailOut:
    """Mark a published article as featured and optionally set its featured_order."""
    article = await _load_article_locked(db, article_id)
    if article is None:
        raise AppException(
            message="Article not found.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="article_not_found",
        )

    if article.status != ArticleStatus.PUBLISHED:
        raise AppException(
            message="Only published articles can be featured.",
            status_code=status.HTTP_409_CONFLICT,
            error_code="only_published_can_be_featured",
        )

    if not article.category.is_active:
        raise AppException(
            message="Cannot feature an article belonging to an inactive category.",
            status_code=status.HTTP_409_CONFLICT,
            error_code="inactive_category",
        )

    req = payload or FeatureArticleRequest()
    article.is_featured = True
    if "featured_order" in req.model_fields_set:
        article.featured_order = req.featured_order

    order_desc = (
        f"order={article.featured_order}" if article.featured_order is not None else "default order"
    )
    db.add(
        ArticleWorkflowLog(
            article_id=article.id,
            actor_id=actor.id,
            from_status=ArticleStatus.PUBLISHED,
            to_status=ArticleStatus.PUBLISHED,
            note=f"Featured in homepage carousel ({order_desc}).",
        )
    )
    await db.commit()

    updated = await _load_article_locked(db, article.id)
    assert updated is not None
    return _to_detail_out(updated)


async def unfeature_article(
    db: AsyncSession,
    *,
    article_id: UUID,
    actor: User,
) -> ArticleDetailOut:
    """Remove featured status from an article and record the curation action."""
    article = await _load_article_locked(db, article_id)
    if article is None:
        raise AppException(
            message="Article not found.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="article_not_found",
        )

    if article.is_featured:
        article.is_featured = False
        article.featured_order = None
        db.add(
            ArticleWorkflowLog(
                article_id=article.id,
                actor_id=actor.id,
                from_status=article.status,
                to_status=article.status,
                note="Removed from featured homepage carousel.",
            )
        )
        await db.commit()

    updated = await _load_article_locked(db, article.id)
    assert updated is not None
    return _to_detail_out(updated)


async def get_admin_dashboard_stats(db: AsyncSession) -> AdminDashboardStatsOut:
    """Compute aggregate platform statistics via SQL aggregate queries."""
    user_row = (
        await db.execute(
            select(
                func.count(User.id).label("total_users"),
                func.coalesce(func.sum(case((User.role == UserRole.READER, 1), else_=0)), 0).label("readers"),
                func.coalesce(func.sum(case((User.role == UserRole.VOLUNTEER, 1), else_=0)), 0).label("volunteers"),
                func.coalesce(func.sum(case((User.role == UserRole.EDITOR, 1), else_=0)), 0).label("editors"),
                func.coalesce(func.sum(case((User.role == UserRole.ADMIN, 1), else_=0)), 0).label("admins"),
                func.coalesce(func.sum(case((User.role == UserRole.SUPER_ADMIN, 1), else_=0)), 0).label("super_admins"),
            )
        )
    ).one()

    article_row = (
        await db.execute(
            select(
                func.coalesce(func.sum(case((Article.status == ArticleStatus.PUBLISHED, 1), else_=0)), 0).label("published"),
                func.coalesce(func.sum(case((Article.status == ArticleStatus.PENDING_REVIEW, 1), else_=0)), 0).label("pending"),
                func.coalesce(func.sum(case((Article.status == ArticleStatus.EDITOR_APPROVED, 1), else_=0)), 0).label("editor_approved"),
                func.coalesce(func.sum(case((Article.status == ArticleStatus.REJECTED, 1), else_=0)), 0).label("rejected"),
                func.coalesce(func.sum(case((Article.status == ArticleStatus.DRAFT, 1), else_=0)), 0).label("draft"),
                func.coalesce(func.sum(case((Article.status == ArticleStatus.ARCHIVED, 1), else_=0)), 0).label("archived"),
                func.coalesce(
                    func.sum(
                        case(
                            (
                                (Article.status == ArticleStatus.PUBLISHED)
                                & (Article.is_featured.is_(True)),
                                1,
                            ),
                            else_=0,
                        )
                    ),
                    0,
                ).label("featured"),
            )
        )
    ).one()

    active_categories = (
        await db.scalar(
            select(func.count()).select_from(Category).where(Category.is_active.is_(True))
        )
    ) or 0
    total_districts = (await db.scalar(select(func.count()).select_from(District))) or 0

    return AdminDashboardStatsOut(
        total_users=int(user_row.total_users or 0),
        total_readers=int(user_row.readers or 0),
        total_volunteers=int(user_row.volunteers or 0),
        total_editors=int(user_row.editors or 0),
        total_admins=int(user_row.admins or 0),
        total_super_admins=int(user_row.super_admins or 0),
        total_published_articles=int(article_row.published or 0),
        total_pending_review_articles=int(article_row.pending or 0),
        total_editor_approved_articles=int(article_row.editor_approved or 0),
        total_rejected_articles=int(article_row.rejected or 0),
        total_draft_articles=int(article_row.draft or 0),
        total_archived_articles=int(article_row.archived or 0),
        total_featured_articles=int(article_row.featured or 0),
        total_active_categories=int(active_categories),
        total_districts=int(total_districts),
    )
