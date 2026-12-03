"""Authenticated user self-profile and personal reading analytics service."""

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.exceptions import AppException
from app.models.article import Article
from app.models.engagement import ArticleLike, ArticleView, Bookmark, Comment
from app.models.enums import ArticleStatus, UserRole
from app.models.taxonomy import Category, District, EditorDistrictAssignment
from app.models.user import User
from app.schemas.article import DistrictBriefOut
from app.schemas.user import (
    CategoryReadStatOut,
    DailyReadActivityOut,
    DistrictReadStatOut,
    RecentReadItemOut,
    UserProfileOut,
    UserProfileUpdateRequest,
    UserReadingAnalyticsOut,
)


async def get_my_profile(db: AsyncSession, user: User) -> UserProfileOut:
    """Return the authenticated user's safe profile details."""
    loaded_user = await db.scalar(
        select(User)
        .options(selectinload(User.preferred_district))
        .execution_options(populate_existing=True)
        .where(User.id == user.id)
    )
    assert loaded_user is not None

    assigned_ids: list[int] = []
    if loaded_user.role == UserRole.EDITOR:
        assigned_ids = list(
            (
                await db.execute(
                    select(EditorDistrictAssignment.district_id)
                    .where(EditorDistrictAssignment.user_id == loaded_user.id)
                    .order_by(EditorDistrictAssignment.district_id)
                )
            )
            .scalars()
            .all()
        )

    return UserProfileOut(
        id=loaded_user.id,
        full_name=loaded_user.full_name,
        email=loaded_user.email,
        role=loaded_user.role,
        avatar_url=loaded_user.avatar_url,
        bio=loaded_user.bio,
        preferred_district=(
            DistrictBriefOut.model_validate(loaded_user.preferred_district)
            if loaded_user.preferred_district
            else None
        ),
        is_active=loaded_user.is_active,
        assigned_district_ids=assigned_ids,
        created_at=loaded_user.created_at,
        updated_at=loaded_user.updated_at,
    )


async def update_my_profile(
    db: AsyncSession,
    *,
    user: User,
    payload: UserProfileUpdateRequest,
) -> UserProfileOut:
    """Update permitted self-profile fields while preserving omitted fields."""
    fields_set = payload.model_fields_set

    if "preferred_district_id" in fields_set and payload.preferred_district_id is not None:
        exists_id = await db.scalar(
            select(District.id).where(District.id == payload.preferred_district_id)
        )
        if exists_id is None:
            raise AppException(
                message="Selected preferred district does not exist.",
                status_code=status.HTTP_404_NOT_FOUND,
                error_code="district_not_found",
            )
        user.preferred_district_id = payload.preferred_district_id
    elif "preferred_district_id" in fields_set and payload.preferred_district_id is None:
        user.preferred_district_id = None

    if "full_name" in fields_set and payload.full_name is not None:
        user.full_name = payload.full_name
    if "bio" in fields_set:
        user.bio = payload.bio
    if "avatar_url" in fields_set:
        user.avatar_url = str(payload.avatar_url) if payload.avatar_url else None

    await db.commit()
    return await get_my_profile(db, user)


async def get_my_reading_analytics(
    db: AsyncSession,
    *,
    user: User,
) -> UserReadingAnalyticsOut:
    """Compute personal reading and engagement analytics using aggregate SQL queries."""
    view_agg = (
        await db.execute(
            select(
                func.count(func.distinct(ArticleView.article_id)).label("unique_articles"),
                func.count(ArticleView.id).label("total_events"),
                func.coalesce(func.sum(ArticleView.read_seconds), 0).label("read_seconds"),
            ).where(ArticleView.user_id == user.id)
        )
    ).one()

    total_likes = (
        await db.scalar(
            select(func.count()).select_from(ArticleLike).where(ArticleLike.user_id == user.id)
        )
    ) or 0
    total_bookmarks = (
        await db.scalar(
            select(func.count()).select_from(Bookmark).where(Bookmark.user_id == user.id)
        )
    ) or 0
    total_comments = (
        await db.scalar(
            select(func.count())
            .select_from(Comment)
            .where(Comment.user_id == user.id, Comment.is_deleted.is_(False))
        )
    ) or 0

    district_rows = (
        await db.execute(
            select(
                District.id,
                District.name,
                District.slug,
                func.count(ArticleView.id).label("views_count"),
            )
            .join(Article, Article.district_id == District.id)
            .join(ArticleView, ArticleView.article_id == Article.id)
            .where(
                ArticleView.user_id == user.id,
                Article.status == ArticleStatus.PUBLISHED,
            )
            .group_by(District.id, District.name, District.slug)
            .order_by(func.count(ArticleView.id).desc(), District.name.asc())
            .limit(5)
        )
    ).all()

    category_rows = (
        await db.execute(
            select(
                Category.id,
                Category.name,
                Category.slug,
                func.count(ArticleView.id).label("views_count"),
            )
            .join(Article, Article.category_id == Category.id)
            .join(ArticleView, ArticleView.article_id == Article.id)
            .where(
                ArticleView.user_id == user.id,
                Article.status == ArticleStatus.PUBLISHED,
                Category.is_active.is_(True),
            )
            .group_by(Category.id, Category.name, Category.slug)
            .order_by(func.count(ArticleView.id).desc(), Category.name.asc())
            .limit(5)
        )
    ).all()

    daily_rows = (
        await db.execute(
            select(
                func.date(ArticleView.viewed_at).label("read_date"),
                func.count(ArticleView.id).label("views_count"),
                func.coalesce(func.sum(ArticleView.read_seconds), 0).label("total_read_seconds"),
            )
            .where(ArticleView.user_id == user.id)
            .group_by(func.date(ArticleView.viewed_at))
            .order_by(func.date(ArticleView.viewed_at).desc())
            .limit(30)
        )
    ).all()

    recent_rows = (
        await db.execute(
            select(
                Article.id,
                Article.slug,
                Article.title,
                District.name.label("district_name"),
                Category.name.label("category_name"),
                ArticleView.read_seconds,
                ArticleView.viewed_at,
            )
            .join(Article, Article.id == ArticleView.article_id)
            .join(District, District.id == Article.district_id)
            .join(Category, Category.id == Article.category_id)
            .where(
                ArticleView.user_id == user.id,
                Article.status == ArticleStatus.PUBLISHED,
                Category.is_active.is_(True),
            )
            .order_by(ArticleView.viewed_at.desc())
            .limit(10)
        )
    ).all()

    return UserReadingAnalyticsOut(
        total_articles_viewed=int(view_agg.unique_articles or 0),
        total_view_events=int(view_agg.total_events or 0),
        total_read_seconds=int(view_agg.read_seconds or 0),
        total_articles_liked=int(total_likes),
        total_bookmarks=int(total_bookmarks),
        total_comments_posted=int(total_comments),
        most_read_districts=[
            DistrictReadStatOut(
                district_id=r.id,
                district_name=r.name,
                district_slug=r.slug,
                views_count=int(r.views_count),
            )
            for r in district_rows
        ],
        most_read_categories=[
            CategoryReadStatOut(
                category_id=r.id,
                category_name=r.name,
                category_slug=r.slug,
                views_count=int(r.views_count),
            )
            for r in category_rows
        ],
        daily_activity=[
            DailyReadActivityOut(
                date=str(r.read_date),
                views_count=int(r.views_count),
                total_read_seconds=int(r.total_read_seconds or 0),
            )
            for r in daily_rows
        ],
        recent_reading_activity=[
            RecentReadItemOut(
                article_id=r.id,
                slug=r.slug,
                title=r.title,
                district_name=r.district_name,
                category_name=r.category_name,
                read_seconds=int(r.read_seconds or 0),
                viewed_at=r.viewed_at,
            )
            for r in recent_rows
        ],
    )
