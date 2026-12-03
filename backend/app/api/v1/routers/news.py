"""Public news feed, latest, featured, popular, search, and slug detail endpoints."""

from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_optional_current_user
from app.db.session import get_db
from app.models.user import User
from app.schemas.article import ArticleDetailOut, ArticleListResponse, NewsSortOption
from app.schemas.common import ErrorResponse
from app.services import article_service

router = APIRouter(prefix="/news", tags=["Public News"])


@router.get(
    "",
    response_model=ArticleListResponse,
    summary="List and search published news articles",
)
async def list_news(
    district: str | None = Query(default=None, description="District ID, slug, or name"),
    category: str | None = Query(default=None, description="Category ID, slug, or name"),
    q: str | None = Query(default=None, min_length=1, max_length=200, description="Search title and content"),
    author_id: UUID | None = Query(default=None),
    date_from: date | None = Query(default=None, description="Filter published_at >= YYYY-MM-DD"),
    date_to: date | None = Query(default=None, description="Filter published_at <= YYYY-MM-DD"),
    sort: NewsSortOption = Query(default=NewsSortOption.LATEST),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=12, ge=1, le=50),
    current_user: User | None = Depends(get_optional_current_user),
    db: AsyncSession = Depends(get_db),
) -> ArticleListResponse:
    """Publicly list published news with district, category, search, author, date, and sort options."""
    return await article_service.list_published_news(
        db,
        district=district,
        category=category,
        q=q,
        author_id=author_id,
        date_from=date_from,
        date_to=date_to,
        sort=sort,
        page=page,
        limit=limit,
        current_user_id=current_user.id if current_user else None,
    )


# Static routes MUST be registered before dynamic /{slug}
@router.get(
    "/latest",
    response_model=ArticleListResponse,
    summary="Get latest published news",
)
async def list_latest_news(
    district: str | None = Query(default=None),
    category: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=12, ge=1, le=50),
    current_user: User | None = Depends(get_optional_current_user),
    db: AsyncSession = Depends(get_db),
) -> ArticleListResponse:
    """Return recently published articles ordered newest-first."""
    return await article_service.list_published_news(
        db,
        district=district,
        category=category,
        sort=NewsSortOption.LATEST,
        page=page,
        limit=limit,
        current_user_id=current_user.id if current_user else None,
    )


@router.get(
    "/featured",
    response_model=ArticleListResponse,
    summary="Get published featured news",
)
async def list_featured_news(
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=5, ge=1, le=20),
    current_user: User | None = Depends(get_optional_current_user),
    db: AsyncSession = Depends(get_db),
) -> ArticleListResponse:
    """Return published articles flagged as featured for the homepage carousel."""
    return await article_service.list_published_news(
        db,
        featured_only=True,
        page=page,
        limit=limit,
        current_user_id=current_user.id if current_user else None,
    )


@router.get(
    "/popular",
    response_model=ArticleListResponse,
    summary="Get popular news ranked by likes + comments",
)
async def list_popular_news(
    district: str | None = Query(default=None),
    category: str | None = Query(default=None),
    sort: NewsSortOption = Query(
        default=NewsSortOption.POPULAR,
        description="Defaults to SRS/SDD formula (likes + comments); supports views or likes.",
    ),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=10, ge=1, le=50),
    current_user: User | None = Depends(get_optional_current_user),
    db: AsyncSession = Depends(get_db),
) -> ArticleListResponse:
    """Return published articles ranked by popularity score (likes + comments by default)."""
    return await article_service.list_published_news(
        db,
        district=district,
        category=category,
        sort=sort,
        page=page,
        limit=limit,
        current_user_id=current_user.id if current_user else None,
    )


@router.get(
    "/{slug}",
    response_model=ArticleDetailOut,
    summary="Get published article detail by slug",
    responses={404: {"model": ErrorResponse, "description": "Published article not found"}},
)
async def get_news_by_slug(
    slug: str,
    current_user: User | None = Depends(get_optional_current_user),
    db: AsyncSession = Depends(get_db),
) -> ArticleDetailOut:
    """Publicly retrieve a single published article using its URL slug."""
    return await article_service.get_published_news_by_slug(
        db,
        slug,
        current_user_id=current_user.id if current_user else None,
    )
