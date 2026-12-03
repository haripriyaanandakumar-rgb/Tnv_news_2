"""Admin & Super Admin publication, category CRUD, featured curation, and dashboard KPIs."""

from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Body, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_admin
from app.db.session import get_db
from app.models.user import User
from app.schemas.admin import AdminDashboardStatsOut, FeatureArticleRequest
from app.schemas.article import ArticleArchiveResponse, ArticleDetailOut, ArticleListResponse
from app.schemas.common import ErrorResponse
from app.schemas.taxonomy import (
    AdminCategoryCreateRequest,
    AdminCategoryStatusRequest,
    AdminCategoryUpdateRequest,
    CategoryListResponse,
    CategoryOut,
)
from app.schemas.workflow import AdminPublishRequest, EditorialRejectRequest
from app.services import admin_curation_service, workflow_service

router = APIRouter(prefix="/admin", tags=["Admin - Publication & Curation"])


# --- Publication Queue & Decisions (static routes before dynamic) ---


@router.get(
    "/articles/approved",
    response_model=ArticleListResponse,
    summary="List editor-approved articles awaiting publication",
    responses={403: {"model": ErrorResponse, "description": "Admin role required"}},
)
async def list_approved_articles(
    district_id: int | None = Query(default=None, ge=1),
    category_id: int | None = Query(default=None, ge=1),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=12, ge=1, le=50),
    _: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> ArticleListResponse:
    """Return `editor_approved` articles across all 38 Tamil Nadu districts."""
    return await workflow_service.list_editor_approved_articles(
        db,
        district_id=district_id,
        category_id=category_id,
        page=page,
        limit=limit,
    )


@router.get(
    "/articles/featured",
    response_model=ArticleListResponse,
    summary="List featured published articles",
    responses={403: {"model": ErrorResponse, "description": "Admin role required"}},
)
async def list_featured_articles(
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=20, ge=1, le=50),
    _: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> ArticleListResponse:
    """List currently featured published articles ordered by `featured_order`."""
    return await admin_curation_service.list_featured_articles_admin(
        db, page=page, limit=limit
    )


@router.post(
    "/articles/{article_id}/publish",
    response_model=ArticleDetailOut,
    summary="Publish an approved article (or bypass editorial review with reason)",
    responses={
        403: {"model": ErrorResponse, "description": "Admin role required or self-publish forbidden"},
        404: {"model": ErrorResponse, "description": "Article not found"},
        409: {"model": ErrorResponse, "description": "Invalid workflow state or already published"},
    },
)
async def publish_article(
    article_id: UUID,
    background_tasks: BackgroundTasks,
    payload: AdminPublishRequest | None = Body(default=None),
    actor: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> ArticleDetailOut:
    """Give final publishing approval (`editor_approved` -> `published`, or explicit bypass)."""
    return await workflow_service.admin_publish_article(
        db,
        article_id=article_id,
        actor=actor,
        payload=payload,
        background_tasks=background_tasks,
    )


@router.post(
    "/articles/{article_id}/reject",
    response_model=ArticleDetailOut,
    summary="Reject a submitted or editor-approved article",
    responses={
        403: {"model": ErrorResponse, "description": "Admin role required"},
        404: {"model": ErrorResponse, "description": "Article not found"},
        409: {"model": ErrorResponse, "description": "Invalid workflow transition"},
    },
)
async def admin_reject_article(
    article_id: UUID,
    payload: EditorialRejectRequest,
    background_tasks: BackgroundTasks,
    actor: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> ArticleDetailOut:
    """Reject a `pending_review` or `editor_approved` article with a mandatory reason."""
    return await workflow_service.admin_reject_article(
        db,
        article_id=article_id,
        actor=actor,
        payload=payload,
        background_tasks=background_tasks,
    )


@router.post(
    "/articles/{article_id}/archive",
    response_model=ArticleArchiveResponse,
    summary="Unpublish / archive an article safely",
    responses={
        403: {"model": ErrorResponse, "description": "Admin role required"},
        404: {"model": ErrorResponse, "description": "Article not found"},
        409: {"model": ErrorResponse, "description": "Article already archived"},
    },
)
async def admin_archive_article(
    article_id: UUID,
    background_tasks: BackgroundTasks,
    reason: str | None = Body(default=None, embed=True),
    actor: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> ArticleArchiveResponse:
    """Safely unpublish/archive an article while preserving engagement and workflow audit logs."""
    return await workflow_service.admin_archive_article(
        db,
        article_id=article_id,
        actor=actor,
        reason=reason,
        background_tasks=background_tasks,
    )


# --- Featured News Management ---


@router.post(
    "/articles/{article_id}/feature",
    response_model=ArticleDetailOut,
    summary="Feature a published article on the homepage carousel",
    responses={
        403: {"model": ErrorResponse, "description": "Admin role required"},
        404: {"model": ErrorResponse, "description": "Article not found"},
        409: {"model": ErrorResponse, "description": "Only published articles can be featured"},
    },
)
async def feature_article(
    article_id: UUID,
    payload: FeatureArticleRequest | None = Body(default=None),
    actor: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> ArticleDetailOut:
    """Set `is_featured=True` and optional `featured_order` on a published article."""
    return await admin_curation_service.feature_article(
        db,
        article_id=article_id,
        actor=actor,
        payload=payload,
    )


@router.delete(
    "/articles/{article_id}/feature",
    response_model=ArticleDetailOut,
    summary="Remove featured status from an article",
    responses={
        403: {"model": ErrorResponse, "description": "Admin role required"},
        404: {"model": ErrorResponse, "description": "Article not found"},
    },
)
async def unfeature_article(
    article_id: UUID,
    actor: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> ArticleDetailOut:
    """Clear `is_featured` and `featured_order` on an article."""
    return await admin_curation_service.unfeature_article(
        db,
        article_id=article_id,
        actor=actor,
    )


# --- Admin Category Management ---


@router.get(
    "/categories",
    response_model=CategoryListResponse,
    summary="List all categories including inactive ones",
    responses={403: {"model": ErrorResponse, "description": "Admin role required"}},
)
async def list_categories_admin(
    include_inactive: bool = Query(default=True),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=50, ge=1, le=100),
    _: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> CategoryListResponse:
    """List categories for administrators."""
    return await admin_curation_service.list_all_categories_admin(
        db, include_inactive=include_inactive, page=page, limit=limit
    )


@router.post(
    "/categories",
    response_model=CategoryOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new news category",
    responses={
        403: {"model": ErrorResponse, "description": "Admin role required"},
        409: {"model": ErrorResponse, "description": "Category name or slug already exists"},
    },
)
async def create_category(
    payload: AdminCategoryCreateRequest,
    _: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> CategoryOut:
    """Create a new active news category."""
    return await admin_curation_service.create_category(db, payload=payload)


@router.patch(
    "/categories/{category_id}",
    response_model=CategoryOut,
    summary="Update category metadata",
    responses={
        403: {"model": ErrorResponse, "description": "Admin role required"},
        404: {"model": ErrorResponse, "description": "Category not found"},
        409: {"model": ErrorResponse, "description": "Duplicate category name or slug"},
    },
)
async def update_category(
    category_id: int,
    payload: AdminCategoryUpdateRequest,
    _: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> CategoryOut:
    """Update category name, slug, or description while preserving article references."""
    return await admin_curation_service.update_category(
        db, category_id=category_id, payload=payload
    )


@router.patch(
    "/categories/{category_id}/status",
    response_model=CategoryOut,
    summary="Activate or soft-deactivate a category",
    responses={
        403: {"model": ErrorResponse, "description": "Admin role required"},
        404: {"model": ErrorResponse, "description": "Category not found"},
    },
)
async def update_category_status(
    category_id: int,
    payload: AdminCategoryStatusRequest,
    _: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> CategoryOut:
    """Soft-deactivate or reactivate a category without deleting referenced articles."""
    return await admin_curation_service.update_category_status(
        db, category_id=category_id, payload=payload
    )


# --- Admin Dashboard Statistics ---


@router.get(
    "/dashboard/stats",
    response_model=AdminDashboardStatsOut,
    summary="Get aggregate admin dashboard statistics",
    responses={403: {"model": ErrorResponse, "description": "Admin role required"}},
)
async def get_dashboard_stats(
    _: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> AdminDashboardStatsOut:
    """Return aggregate user, article workflow, category, and district statistics."""
    return await admin_curation_service.get_admin_dashboard_stats(db)
