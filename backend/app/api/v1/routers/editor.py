"""Stage 2 editorial review endpoints (district-scoped for editors, global for admins)."""

from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Body, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_editor
from app.db.session import get_db
from app.models.user import User
from app.schemas.article import ArticleDetailOut, ArticleListResponse
from app.schemas.common import ErrorResponse
from app.schemas.workflow import EditorApproveRequest, EditorialRejectRequest
from app.services import workflow_service

router = APIRouter(prefix="/editor", tags=["Editorial Review"])


@router.get(
    "/articles/pending",
    response_model=ArticleListResponse,
    summary="List pending articles for editorial review",
    responses={
        403: {"model": ErrorResponse, "description": "Editor role or district access required"},
    },
)
async def list_pending_articles(
    district_id: int | None = Query(default=None, ge=1),
    category_id: int | None = Query(default=None, ge=1),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=12, ge=1, le=50),
    actor: User = Depends(require_editor),
    db: AsyncSession = Depends(get_db),
) -> ArticleListResponse:
    """List `pending_review` articles (editors see assigned districts only; admins see all)."""
    return await workflow_service.list_pending_articles_for_editor(
        db,
        actor=actor,
        district_id=district_id,
        category_id=category_id,
        page=page,
        limit=limit,
    )


@router.post(
    "/articles/{article_id}/approve",
    response_model=ArticleDetailOut,
    summary="Approve an article during editorial review",
    responses={
        403: {"model": ErrorResponse, "description": "Self-review forbidden or unassigned district"},
        404: {"model": ErrorResponse, "description": "Article not found"},
        409: {"model": ErrorResponse, "description": "Article is not in pending_review status"},
    },
)
async def approve_article(
    article_id: UUID,
    background_tasks: BackgroundTasks,
    payload: EditorApproveRequest | None = Body(default=None),
    actor: User = Depends(require_editor),
    db: AsyncSession = Depends(get_db),
) -> ArticleDetailOut:
    """Move a `pending_review` article to `editor_approved` (awaiting admin publication)."""
    return await workflow_service.editor_approve_article(
        db,
        article_id=article_id,
        actor=actor,
        payload=payload,
        background_tasks=background_tasks,
    )


@router.post(
    "/articles/{article_id}/reject",
    response_model=ArticleDetailOut,
    summary="Reject an article during editorial review",
    responses={
        403: {"model": ErrorResponse, "description": "Self-review forbidden or unassigned district"},
        404: {"model": ErrorResponse, "description": "Article not found"},
        409: {"model": ErrorResponse, "description": "Article is not in pending_review status"},
    },
)
async def reject_article(
    article_id: UUID,
    payload: EditorialRejectRequest,
    background_tasks: BackgroundTasks,
    actor: User = Depends(require_editor),
    db: AsyncSession = Depends(get_db),
) -> ArticleDetailOut:
    """Reject a `pending_review` article with a mandatory reason and notify the author."""
    return await workflow_service.editor_reject_article(
        db,
        article_id=article_id,
        actor=actor,
        payload=payload,
        background_tasks=background_tasks,
    )
