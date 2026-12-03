"""Media upload, retrieval, and deletion endpoints backed by Supabase Storage."""

from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_optional_current_user, require_volunteer
from app.db.session import get_db
from app.models.user import User
from app.schemas.common import ErrorResponse
from app.schemas.media import MediaDeleteResponse, MediaOut
from app.services import media_service
from app.services.storage_service import SupabaseStorageService, get_storage_service

router = APIRouter(prefix="/media", tags=["Media Uploads"])


@router.post(
    "/upload",
    response_model=MediaOut,
    status_code=status.HTTP_201_CREATED,
    summary="Upload a validated image or video to Supabase Storage",
    description=(
        "Accepts **JPEG, PNG, WebP** images up to **5 MB** and **MP4, WebM** videos up to **50 MB**. "
        "Validates actual file magic bytes and enforces size limits incrementally."
    ),
    responses={
        400: {"model": ErrorResponse, "description": "Empty file or MIME/extension mismatch"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Volunteer+ role or article ownership required"},
        404: {"model": ErrorResponse, "description": "Target article not found"},
        409: {"model": ErrorResponse, "description": "Article workflow status prevents attachment"},
        413: {"model": ErrorResponse, "description": "File exceeds 5 MB (image) or 50 MB (video) limit"},
        415: {"model": ErrorResponse, "description": "Unsupported file signature"},
        502: {"model": ErrorResponse, "description": "Upstream storage failure"},
    },
)
async def upload_media(
    file: UploadFile = File(...),
    article_id: UUID | None = Form(default=None),
    uploader: User = Depends(require_volunteer),
    db: AsyncSession = Depends(get_db),
    storage: SupabaseStorageService = Depends(get_storage_service),
) -> MediaOut:
    """Upload validated image/video bytes to Supabase Storage and record metadata."""
    return await media_service.upload_media(
        db,
        storage,
        file=file,
        uploader=uploader,
        article_id=article_id,
    )


@router.get(
    "/{media_id}",
    response_model=MediaOut,
    summary="Get media metadata and usable access URL",
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required for unpublished media"},
        403: {"model": ErrorResponse, "description": "Insufficient permissions"},
        404: {"model": ErrorResponse, "description": "Media record not found"},
    },
)
async def get_media(
    media_id: UUID,
    current_user: User | None = Depends(get_optional_current_user),
    db: AsyncSession = Depends(get_db),
    storage: SupabaseStorageService = Depends(get_storage_service),
) -> MediaOut:
    """Return media metadata and a public URL or freshly signed short-lived URL."""
    return await media_service.get_media_by_id(
        db,
        storage,
        media_id=media_id,
        current_user=current_user,
    )


@router.delete(
    "/{media_id}",
    response_model=MediaDeleteResponse,
    summary="Delete a media file from Supabase Storage and database",
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Insufficient permissions"},
        404: {"model": ErrorResponse, "description": "Media record not found"},
        409: {"model": ErrorResponse, "description": "Media is referenced by published or under-review article"},
        502: {"model": ErrorResponse, "description": "Storage deletion failed"},
    },
)
async def delete_media(
    media_id: UUID,
    force: bool = Query(
        default=False,
        description="Admin-only flag to detach from published articles and delete.",
    ),
    actor: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    storage: SupabaseStorageService = Depends(get_storage_service),
) -> MediaDeleteResponse:
    """Delete an uploaded media object and DB record safely."""
    return await media_service.delete_media(
        db,
        storage,
        media_id=media_id,
        actor=actor,
        force=force,
    )
