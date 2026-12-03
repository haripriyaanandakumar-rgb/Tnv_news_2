"""Breaking news ticker curation service with RBAC, district scoping, and alert triggers."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from fastapi import BackgroundTasks, status
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import ensure_district_access, get_editor_assigned_district_ids
from app.core.exceptions import AppException
from app.models.article import Article
from app.models.curation import BreakingNews
from app.models.enums import ArticleStatus, UserRole
from app.models.taxonomy import District
from app.models.user import User
from app.schemas.article import DistrictBriefOut
from app.schemas.notification import (
    BreakingNewsCreateRequest,
    BreakingNewsListResponse,
    BreakingNewsOut,
    BreakingNewsUpdateRequest,
)
from app.services.notification_service import notify_breaking_news


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def _to_breaking_out(item: BreakingNews) -> BreakingNewsOut:
    return BreakingNewsOut(
        id=item.id,
        headline=item.headline,
        article_id=item.article_id,
        district=(
            DistrictBriefOut.model_validate(item.district)
            if item.district is not None
            else None
        ),
        priority=item.priority,
        is_active=item.is_active,
        expires_at=item.expires_at,
        created_at=item.created_at,
        updated_at=item.updated_at,
    )


async def list_active_breaking_news(
    db: AsyncSession,
    *,
    current_user: User | None = None,
    district_id: int | None = None,
    include_inactive: bool = False,
    is_active_filter: bool | None = None,
    include_expired: bool = False,
) -> BreakingNewsListResponse:
    """List active public alerts, or active/inactive alerts for authorised moderators."""
    wants_privileged_view = (
        include_inactive or include_expired or (is_active_filter is False)
    )
    if wants_privileged_view:
        if current_user is None:
            raise AppException(
                message="Authentication credentials were not provided.",
                status_code=status.HTTP_401_UNAUTHORIZED,
                error_code="not_authenticated",
            )
        if current_user.role not in (
            UserRole.EDITOR,
            UserRole.ADMIN,
            UserRole.SUPER_ADMIN,
        ):
            raise AppException(
                message="Only editors and administrators can view inactive breaking news alerts.",
                status_code=status.HTTP_403_FORBIDDEN,
                error_code="insufficient_permissions",
            )

    now = _utc_now()
    filters = []

    if wants_privileged_view:
        if is_active_filter is not None:
            filters.append(BreakingNews.is_active.is_(is_active_filter))
        if not include_expired:
            filters.append(
                or_(BreakingNews.expires_at.is_(None), BreakingNews.expires_at > now)
            )
        if current_user is not None and current_user.role == UserRole.EDITOR:
            assigned_ids = await get_editor_assigned_district_ids(db, current_user.id)
            if district_id is not None:
                await ensure_district_access(db, current_user, district_id)
                filters.append(BreakingNews.district_id == district_id)
            elif assigned_ids:
                filters.append(BreakingNews.district_id.in_(list(assigned_ids)))
            else:
                return BreakingNewsListResponse(items=[], total=0)
        elif district_id is not None:
            filters.append(BreakingNews.district_id == district_id)
    else:
        filters.extend(
            [
                BreakingNews.is_active.is_(True),
                or_(BreakingNews.expires_at.is_(None), BreakingNews.expires_at > now),
            ]
        )
        if district_id is not None:
            filters.append(
                or_(
                    BreakingNews.district_id == district_id,
                    BreakingNews.district_id.is_(None),
                )
            )

    order_clauses = (
        [
            BreakingNews.is_active.desc(),
            BreakingNews.priority.desc(),
            BreakingNews.created_at.desc(),
        ]
        if wants_privileged_view
        else [BreakingNews.priority.desc(), BreakingNews.created_at.desc()]
    )

    stmt = (
        select(BreakingNews)
        .options(selectinload(BreakingNews.district))
        .where(and_(*filters) if filters else True)
        .order_by(*order_clauses)
        .limit(50 if wants_privileged_view else 20)
    )
    rows = (await db.execute(stmt)).scalars().all()
    items = [_to_breaking_out(r) for r in rows]
    return BreakingNewsListResponse(items=items, total=len(items))


async def create_breaking_news(
    db: AsyncSession,
    *,
    actor: User,
    payload: BreakingNewsCreateRequest,
    background_tasks: BackgroundTasks | None = None,
) -> BreakingNewsOut:
    """Create a breaking news alert (editors restricted to assigned districts)."""
    target_district_id = payload.district_id
    linked_article: Article | None = None

    if payload.article_id is not None:
        linked_article = await db.scalar(
            select(Article)
            .options(selectinload(Article.district))
            .where(Article.id == payload.article_id)
        )
        if linked_article is None:
            raise AppException(
                message="Referenced article not found.",
                status_code=status.HTTP_404_NOT_FOUND,
                error_code="article_not_found",
            )
        if linked_article.status != ArticleStatus.PUBLISHED:
            raise AppException(
                message="Only published articles can be linked as breaking news.",
                status_code=status.HTTP_409_CONFLICT,
                error_code="only_published_can_be_breaking",
            )
        if target_district_id is None:
            target_district_id = linked_article.district_id

    if actor.role == UserRole.EDITOR:
        if target_district_id is None:
            raise AppException(
                message="Editors must scope breaking news to an assigned district.",
                status_code=status.HTTP_403_FORBIDDEN,
                error_code="global_breaking_news_admin_only",
            )
        await ensure_district_access(db, actor, target_district_id)

    if target_district_id is not None:
        dist = await db.scalar(select(District).where(District.id == target_district_id))
        if dist is None:
            raise AppException(
                message="District not found.",
                status_code=status.HTTP_404_NOT_FOUND,
                error_code="district_not_found",
            )

    item = BreakingNews(
        headline=payload.headline,
        article_id=payload.article_id,
        district_id=target_district_id,
        priority=payload.priority,
        is_active=payload.is_active,
        expires_at=payload.expires_at,
        created_by=actor.id,
    )
    db.add(item)
    await db.commit()

    loaded = await db.scalar(
        select(BreakingNews)
        .options(selectinload(BreakingNews.district))
        .where(BreakingNews.id == item.id)
    )
    assert loaded is not None

    if loaded.is_active:
        await notify_breaking_news(
            db,
            breaking=loaded,
            article=linked_article,
            background_tasks=background_tasks,
        )

    return _to_breaking_out(loaded)


async def update_breaking_news(
    db: AsyncSession,
    *,
    breaking_id: UUID,
    actor: User,
    payload: BreakingNewsUpdateRequest,
    background_tasks: BackgroundTasks | None = None,
) -> BreakingNewsOut:
    """Update or activate/deactivate a breaking news item with RBAC & district scoping."""
    item = await db.scalar(
        select(BreakingNews)
        .options(selectinload(BreakingNews.district))
        .where(BreakingNews.id == breaking_id)
    )
    if item is None:
        raise AppException(
            message="Breaking news item not found.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="breaking_news_not_found",
        )

    if actor.role == UserRole.EDITOR:
        if item.district_id is None:
            raise AppException(
                message="Only administrators can modify statewide breaking news.",
                status_code=status.HTTP_403_FORBIDDEN,
                error_code="global_breaking_news_admin_only",
            )
        await ensure_district_access(db, actor, item.district_id)

    was_active = item.is_active
    fields_set = payload.model_fields_set

    if "district_id" in fields_set:
        if payload.district_id is None:
            if actor.role == UserRole.EDITOR:
                raise AppException(
                    message="Editors cannot convert district breaking news to statewide.",
                    status_code=status.HTTP_403_FORBIDDEN,
                    error_code="global_breaking_news_admin_only",
                )
            item.district_id = None
        else:
            if actor.role == UserRole.EDITOR:
                await ensure_district_access(db, actor, payload.district_id)
            dist = await db.scalar(select(District).where(District.id == payload.district_id))
            if dist is None:
                raise AppException(
                    message="District not found.",
                    status_code=status.HTTP_404_NOT_FOUND,
                    error_code="district_not_found",
                )
            item.district_id = payload.district_id

    if "headline" in fields_set and payload.headline is not None:
        item.headline = payload.headline
    if "priority" in fields_set and payload.priority is not None:
        item.priority = payload.priority
    if "expires_at" in fields_set:
        item.expires_at = payload.expires_at
    if "is_active" in fields_set and payload.is_active is not None:
        if payload.is_active and item.expires_at is not None and _as_utc(item.expires_at) <= _utc_now():
            raise AppException(
                message="Cannot reactivate an expired breaking news alert without extending or clearing expires_at.",
                status_code=status.HTTP_409_CONFLICT,
                error_code="breaking_news_expired",
            )
        item.is_active = payload.is_active

    await db.commit()

    loaded = await db.scalar(
        select(BreakingNews)
        .options(selectinload(BreakingNews.district))
        .where(BreakingNews.id == item.id)
    )
    assert loaded is not None

    if not was_active and loaded.is_active:
        linked_article = None
        if loaded.article_id is not None:
            linked_article = await db.scalar(
                select(Article)
                .options(selectinload(Article.district))
                .where(Article.id == loaded.article_id)
            )
        await notify_breaking_news(
            db,
            breaking=loaded,
            article=linked_article,
            background_tasks=background_tasks,
        )

    return _to_breaking_out(loaded)
