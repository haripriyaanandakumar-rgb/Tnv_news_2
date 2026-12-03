"""E-Paper PDF upload, edition lifecycle management, viewing, and download endpoints."""

from datetime import date
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Query, UploadFile, status
from fastapi.responses import RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_optional_current_user, require_admin
from app.db.session import get_db
from app.models.enums import EPaperStatus
from app.models.user import User
from app.schemas.common import ErrorResponse
from app.schemas.epaper import (
    EPaperDeleteResponse,
    EPaperEditionOut,
    EPaperFileAccessOut,
    EPaperListResponse,
    EPaperUpdateRequest,
)
from app.services import epaper_service
from app.services.storage_service import (
    SupabaseStorageService,
    get_epaper_storage_service,
)

router = APIRouter(prefix="/epaper", tags=["E-Paper PDF Editions"])


# Static routes MUST be registered before dynamic /{edition_id}


@router.get(
    "",
    response_model=EPaperListResponse,
    summary="List published E-Paper editions (or all statuses for admins)",
    responses={
        403: {"model": ErrorResponse, "description": "Non-admins cannot filter unpublished statuses"},
    },
)
async def list_epaper_editions(
    status_filter: EPaperStatus | None = Query(default=None, alias="status"),
    district_id: int | None = Query(default=None, ge=1),
    publication_date: date | None = Query(default=None),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    q: str | None = Query(default=None, min_length=1, max_length=120),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=12, ge=1, le=50),
    current_user: User | None = Depends(get_optional_current_user),
    db: AsyncSession = Depends(get_db),
) -> EPaperListResponse:
    """List published E-Paper editions publicly, newest first. Admins can query draft/archived."""
    return await epaper_service.list_epaper_editions(
        db,
        current_user=current_user,
        status_filter=status_filter,
        district_id=district_id,
        publication_date=publication_date,
        date_from=date_from,
        date_to=date_to,
        q=q,
        page=page,
        limit=limit,
    )


@router.get(
    "/latest",
    response_model=EPaperEditionOut,
    summary="Get latest published E-Paper edition",
    responses={404: {"model": ErrorResponse, "description": "No published E-Paper editions available"}},
)
async def get_latest_epaper(
    district_id: int | None = Query(default=None, ge=1),
    db: AsyncSession = Depends(get_db),
) -> EPaperEditionOut:
    """Publicly retrieve the most recent published E-Paper edition."""
    return await epaper_service.get_latest_epaper(db, district_id=district_id)


@router.post(
    "/upload",
    response_model=EPaperEditionOut,
    status_code=status.HTTP_201_CREATED,
    summary="Upload a validated E-Paper PDF edition (Admin / Super Admin only)",
    description=(
        "Accepts valid **PDF** files (`%PDF-` signature, `.pdf` extension, `application/pdf` MIME) "
        "up to **50 MB**. Stores files in the private E-Paper Supabase Storage bucket with UUID keys "
        "and safely extracts page count and basic document metadata."
    ),
    responses={
        400: {"model": ErrorResponse, "description": "Empty PDF or MIME/extension mismatch"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Admin or Super Admin role required"},
        404: {"model": ErrorResponse, "description": "Optional district not found"},
        409: {"model": ErrorResponse, "description": "Duplicate edition for date and identifier"},
        413: {"model": ErrorResponse, "description": "PDF exceeds 50 MB limit"},
        415: {"model": ErrorResponse, "description": "Invalid PDF signature"},
        502: {"model": ErrorResponse, "description": "Upstream storage failure"},
    },
)
async def upload_epaper(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    title: str = Form(..., min_length=3, max_length=200),
    publication_date: date = Form(...),
    newspaper_title: str = Form(default="TNV News", min_length=2, max_length=120),
    description: str | None = Form(default=None, max_length=2000),
    edition_number: str | None = Form(default=None, max_length=60),
    district_id: int | None = Form(default=None, ge=1),
    publish_immediately: bool = Form(default=False),
    uploader: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
    storage: SupabaseStorageService = Depends(get_epaper_storage_service),
) -> EPaperEditionOut:
    """Upload a validated E-Paper PDF to private Supabase Storage and create the edition record."""
    return await epaper_service.upload_epaper(
        db,
        storage,
        file=file,
        uploader=uploader,
        title=title,
        publication_date=publication_date,
        newspaper_title=newspaper_title,
        description=description,
        edition_number=edition_number,
        district_id=district_id,
        publish_immediately=publish_immediately,
        background_tasks=background_tasks,
    )


@router.get(
    "/{edition_id}",
    response_model=EPaperEditionOut,
    summary="Get E-Paper edition details",
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required for draft/archived editions"},
        403: {"model": ErrorResponse, "description": "Admin role required for unpublished editions"},
        404: {"model": ErrorResponse, "description": "E-Paper edition not found"},
    },
)
async def get_epaper_edition(
    edition_id: UUID,
    current_user: User | None = Depends(get_optional_current_user),
    db: AsyncSession = Depends(get_db),
) -> EPaperEditionOut:
    """Retrieve a published edition publicly, or a draft/archived edition for administrators."""
    return await epaper_service.get_epaper_edition(
        db,
        edition_id=edition_id,
        current_user=current_user,
    )


@router.patch(
    "/{edition_id}",
    response_model=EPaperEditionOut,
    summary="Update E-Paper edition metadata (Admin only)",
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Admin role required"},
        404: {"model": ErrorResponse, "description": "Edition or district not found"},
        409: {"model": ErrorResponse, "description": "Duplicate publication date and edition identifier"},
        422: {"model": ErrorResponse, "description": "Forbidden or invalid metadata field"},
    },
)
async def update_epaper_edition(
    edition_id: UUID,
    payload: EPaperUpdateRequest,
    _: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> EPaperEditionOut:
    """Update editable E-Paper metadata fields (status changes require /publish or /archive)."""
    return await epaper_service.update_epaper_metadata(
        db,
        edition_id=edition_id,
        payload=payload,
    )


@router.patch(
    "/{edition_id}/publish",
    response_model=EPaperEditionOut,
    summary="Publish an E-Paper edition (Admin only)",
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Admin role required"},
        404: {"model": ErrorResponse, "description": "Edition not found"},
        409: {"model": ErrorResponse, "description": "Edition archived or missing valid PDF"},
    },
)
async def publish_epaper_edition(
    edition_id: UUID,
    background_tasks: BackgroundTasks,
    actor: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> EPaperEditionOut:
    """Publish a draft edition and trigger post-commit in-app/email notifications safely."""
    return await epaper_service.publish_epaper_edition(
        db,
        edition_id=edition_id,
        actor=actor,
        background_tasks=background_tasks,
    )


@router.patch(
    "/{edition_id}/archive",
    response_model=EPaperEditionOut,
    summary="Archive an E-Paper edition (Admin only)",
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Admin role required"},
        404: {"model": ErrorResponse, "description": "Edition not found"},
        409: {"model": ErrorResponse, "description": "Edition already archived"},
    },
)
async def archive_epaper_edition(
    edition_id: UUID,
    _: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> EPaperEditionOut:
    """Safely archive a draft or published E-Paper edition."""
    return await epaper_service.archive_epaper_edition(db, edition_id=edition_id)


@router.delete(
    "/{edition_id}",
    response_model=EPaperDeleteResponse,
    summary="Delete an E-Paper edition safely (Admin only)",
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Admin role required"},
        404: {"model": ErrorResponse, "description": "Edition not found"},
        409: {"model": ErrorResponse, "description": "Published edition requires archive or force=true"},
        502: {"model": ErrorResponse, "description": "Upstream storage deletion failed"},
    },
)
async def delete_epaper_edition(
    edition_id: UUID,
    force: bool = Query(
        default=False,
        description="Explicit override required to delete a currently published edition.",
    ),
    _: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
    storage: SupabaseStorageService = Depends(get_epaper_storage_service),
) -> EPaperDeleteResponse:
    """Delete an E-Paper PDF from Supabase Storage and remove its database record."""
    return await epaper_service.delete_epaper_edition(
        db,
        storage,
        edition_id=edition_id,
        force=force,
    )


@router.get(
    "/{edition_id}/view",
    response_model=EPaperFileAccessOut,
    summary="Get a fresh short-lived signed URL for inline E-Paper PDF viewing",
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required for draft/archived editions"},
        403: {"model": ErrorResponse, "description": "Admin role required for unpublished editions"},
        404: {"model": ErrorResponse, "description": "Edition or PDF missing"},
        502: {"model": ErrorResponse, "description": "Failed to generate signed URL"},
    },
)
async def view_epaper_pdf(
    edition_id: UUID,
    redirect: bool = Query(default=False, description="When true, redirects directly to the signed PDF URL."),
    current_user: User | None = Depends(get_optional_current_user),
    db: AsyncSession = Depends(get_db),
    storage: SupabaseStorageService = Depends(get_epaper_storage_service),
):
    """Generate a short-lived signed URL for inline PDF reading (published=public; draft/archived=admin)."""
    access = await epaper_service.get_epaper_file_access(
        db,
        storage,
        edition_id=edition_id,
        current_user=current_user,
        as_download=False,
    )
    if redirect:
        return RedirectResponse(
            url=access.url,
            status_code=status.HTTP_307_TEMPORARY_REDIRECT,
            headers={"Cache-Control": "no-store"},
        )
    return access


@router.get(
    "/{edition_id}/download",
    response_model=EPaperFileAccessOut,
    summary="Get a fresh short-lived signed URL for downloading the E-Paper PDF",
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required for draft/archived editions"},
        403: {"model": ErrorResponse, "description": "Admin role required for unpublished editions"},
        404: {"model": ErrorResponse, "description": "Edition or PDF missing"},
        502: {"model": ErrorResponse, "description": "Failed to generate signed URL"},
    },
)
async def download_epaper_pdf(
    edition_id: UUID,
    redirect: bool = Query(default=False, description="When true, redirects directly to the signed download URL."),
    current_user: User | None = Depends(get_optional_current_user),
    db: AsyncSession = Depends(get_db),
    storage: SupabaseStorageService = Depends(get_epaper_storage_service),
):
    """Generate a short-lived signed URL with attachment download filename."""
    access = await epaper_service.get_epaper_file_access(
        db,
        storage,
        edition_id=edition_id,
        current_user=current_user,
        as_download=True,
    )
    if redirect:
        return RedirectResponse(
            url=access.url,
            status_code=status.HTTP_307_TEMPORARY_REDIRECT,
            headers={"Cache-Control": "no-store"},
        )
    return access
