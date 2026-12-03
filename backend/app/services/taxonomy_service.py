"""Reference data service for Tamil Nadu districts and active news categories."""

import math

from fastapi import status
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.models.article import Article
from app.models.enums import ArticleStatus
from app.models.taxonomy import Category, District
from app.schemas.taxonomy import (
    CategoryListResponse,
    CategoryOut,
    DistrictListResponse,
    DistrictOut,
)


async def list_districts(
    db: AsyncSession,
    *,
    q: str | None = None,
    page: int = 1,
    limit: int = 50,
) -> DistrictListResponse:
    """Return Tamil Nadu districts with published article counts and optional search."""
    count_expr = func.coalesce(
        func.sum(case((Article.status == ArticleStatus.PUBLISHED, 1), else_=0)),
        0,
    )

    filters = []
    if q and q.strip():
        filters.append(District.name.ilike(f"%{q.strip()}%"))

    count_stmt = select(func.count()).select_from(District)
    if filters:
        count_stmt = count_stmt.where(*filters)
    total = (await db.scalar(count_stmt)) or 0

    stmt = (
        select(District, count_expr.label("published_count"))
        .outerjoin(Article, Article.district_id == District.id)
        .group_by(District.id)
        .order_by(District.name.asc())
        .offset((page - 1) * limit)
        .limit(limit)
    )
    if filters:
        stmt = stmt.where(*filters)

    rows = (await db.execute(stmt)).all()
    items = [
        DistrictOut(
            id=district.id,
            name=district.name,
            slug=district.slug,
            published_articles_count=int(pub_count or 0),
        )
        for district, pub_count in rows
    ]
    pages = math.ceil(total / limit) if total > 0 else 0
    return DistrictListResponse(
        items=items,
        total=total,
        page=page,
        limit=limit,
        pages=pages,
    )


async def get_district_by_id(db: AsyncSession, district_id: int) -> DistrictOut:
    """Retrieve a single Tamil Nadu district by ID."""
    count_expr = func.coalesce(
        func.sum(case((Article.status == ArticleStatus.PUBLISHED, 1), else_=0)),
        0,
    )
    row = (
        await db.execute(
            select(District, count_expr.label("published_count"))
            .outerjoin(Article, Article.district_id == District.id)
            .where(District.id == district_id)
            .group_by(District.id)
        )
    ).first()

    if row is None:
        raise AppException(
            message="District not found.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="district_not_found",
        )

    district, pub_count = row
    return DistrictOut(
        id=district.id,
        name=district.name,
        slug=district.slug,
        published_articles_count=int(pub_count or 0),
    )


async def list_categories(
    db: AsyncSession,
    *,
    q: str | None = None,
    page: int = 1,
    limit: int = 50,
) -> CategoryListResponse:
    """Return active news categories with published article counts."""
    count_expr = func.coalesce(
        func.sum(case((Article.status == ArticleStatus.PUBLISHED, 1), else_=0)),
        0,
    )

    filters = [Category.is_active.is_(True)]
    if q and q.strip():
        filters.append(Category.name.ilike(f"%{q.strip()}%"))

    total = (
        await db.scalar(select(func.count()).select_from(Category).where(*filters))
    ) or 0

    stmt = (
        select(Category, count_expr.label("published_count"))
        .outerjoin(Article, Article.category_id == Category.id)
        .where(*filters)
        .group_by(Category.id)
        .order_by(Category.id.asc())
        .offset((page - 1) * limit)
        .limit(limit)
    )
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
    return CategoryListResponse(
        items=items,
        total=total,
        page=page,
        limit=limit,
        pages=pages,
    )


async def get_category_by_id(db: AsyncSession, category_id: int) -> CategoryOut:
    """Retrieve a single active news category by ID."""
    count_expr = func.coalesce(
        func.sum(case((Article.status == ArticleStatus.PUBLISHED, 1), else_=0)),
        0,
    )
    row = (
        await db.execute(
            select(Category, count_expr.label("published_count"))
            .outerjoin(Article, Article.category_id == Category.id)
            .where(Category.id == category_id, Category.is_active.is_(True))
            .group_by(Category.id)
        )
    ).first()

    if row is None:
        raise AppException(
            message="Category not found.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="category_not_found",
        )

    cat, pub_count = row
    return CategoryOut(
        id=cat.id,
        name=cat.name,
        slug=cat.slug,
        description=cat.description,
        is_active=cat.is_active,
        published_articles_count=int(pub_count or 0),
        created_at=cat.created_at,
        updated_at=cat.updated_at,
    )
