"""Article authoring, personal dashboard listing, retrieval, editing, and safe archival."""

from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_optional_current_user, require_volunteer
from app.db.session import get_db
from app.models.enums import ArticleStatus
from app.models.user import User
from app.schemas.article import (
    ArticleArchiveResponse,
    ArticleCreateRequest,
    ArticleDetailOut,
    ArticleListResponse,
    ArticleUpdateRequest,
)
from app.schemas.common import ErrorResponse
from app.schemas.workflow import ArticleWorkflowHistoryResponse
from app.services import article_service, workflow_service

router = APIRouter(prefix="/articles", tags=["Articles Management"])


@router.post(
    "",
    response_model=ArticleDetailOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new article (draft or pending review)",
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Volunteer role or higher required"},
        404: {"model": ErrorResponse, "description": "District, category, or media not found"},
    },
)
async def create_article(
    payload: ArticleCreateRequest,
    background_tasks: BackgroundTasks,
    author: User = Depends(require_volunteer),
    db: AsyncSession = Depends(get_db),
) -> ArticleDetailOut:
    """Create a new article owned by the authenticated volunteer/editor/admin."""
    return await article_service.create_article(
        db,
        author=author,
        payload=payload,
        background_tasks=background_tasks,
    )


# Static route MUST be registered before dynamic /{article_id}
@router.get(
    "/my",
    response_model=ArticleListResponse,
    summary="List articles authored by the current user",
    responses={401: {"model": ErrorResponse, "description": "Authentication required"}},
)
async def get_my_articles(
    status_filter: ArticleStatus | None = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=12, ge=1, le=50),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ArticleListResponse:
    """Return the authenticated user's own articles across workflow states."""
    return await article_service.list_my_articles(
        db,
        author=current_user,
        status_filter=status_filter,
        page=page,
        limit=limit,
    )


@router.get(
    "/{article_id}",
    response_model=ArticleDetailOut,
    summary="Retrieve an article by ID",
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required for unpublished items"},
        403: {"model": ErrorResponse, "description": "Access denied for this unpublished article"},
        404: {"model": ErrorResponse, "description": "Article not found"},
    },
)
async def get_article(
    article_id: UUID,
    current_user: User | None = Depends(get_optional_current_user),
    db: AsyncSession = Depends(get_db),
) -> ArticleDetailOut:
    """Retrieve a published article publicly, or an unpublished article if authorized."""
    return await article_service.get_article_by_id(
        db,
        article_id=article_id,
        current_user=current_user,
    )


@router.patch(
    "/{article_id}",
    response_model=ArticleDetailOut,
    summary="Update an article",
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Insufficient permissions or unassigned district"},
        404: {"model": ErrorResponse, "description": "Article, district, category, or media not found"},
        409: {"model": ErrorResponse, "description": "Article cannot be edited in its current status"},
    },
)
async def update_article(
    article_id: UUID,
    payload: ArticleUpdateRequest,
    actor: User = Depends(require_volunteer),
    db: AsyncSession = Depends(get_db),
) -> ArticleDetailOut:
    """Partially update permitted article fields respecting ownership, workflow status, and district scope."""
    return await article_service.update_article(
        db,
        article_id=article_id,
        actor=actor,
        payload=payload,
    )


@router.delete(
    "/{article_id}",
    response_model=ArticleArchiveResponse,
    summary="Archive an article (soft deletion)",
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Insufficient permissions"},
        404: {"model": ErrorResponse, "description": "Article not found"},
        409: {"model": ErrorResponse, "description": "Article already archived"},
    },
)
async def archive_article(
    article_id: UUID,
    actor: User = Depends(require_volunteer),
    db: AsyncSession = Depends(get_db),
) -> ArticleArchiveResponse:
    """Archive an article safely while preserving workflow logs and audit history."""
    return await article_service.archive_article(
        db,
        article_id=article_id,
        actor=actor,
    )


@router.post(
    "/{article_id}/submit",
    response_model=ArticleDetailOut,
    summary="Submit an eligible draft or rejected article for editorial review",
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Only the author may submit this article"},
        404: {"model": ErrorResponse, "description": "Article not found"},
        409: {"model": ErrorResponse, "description": "Invalid workflow status for submission"},
        422: {"model": ErrorResponse, "description": "Required article fields are incomplete"},
    },
)
async def submit_article(
    article_id: UUID,
    background_tasks: BackgroundTasks,
    actor: User = Depends(require_volunteer),
    db: AsyncSession = Depends(get_db),
) -> ArticleDetailOut:
    """Stage 1: Move author's own `draft` or `rejected` article to `pending_review`."""
    return await workflow_service.submit_article_for_review(
        db,
        article_id=article_id,
        actor=actor,
        background_tasks=background_tasks,
    )


@router.get(
    "/{article_id}/workflow",
    response_model=ArticleWorkflowHistoryResponse,
    summary="Get chronological workflow audit history for an article",
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Insufficient permissions or unassigned district"},
        404: {"model": ErrorResponse, "description": "Article not found"},
    },
)
async def get_article_workflow(
    article_id: UUID,
    actor: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ArticleWorkflowHistoryResponse:
    """Return chronological `article_workflow_logs` for authors, assigned editors, or admins."""
    return await workflow_service.get_article_workflow_history(
        db,
        article_id=article_id,
        actor=actor,
    )
