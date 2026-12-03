"""E-Paper PDF validation, metadata extraction, storage coordination, lifecycle, and access service."""

from __future__ import annotations

import io
import math
import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import PurePosixPath
from typing import Any
from uuid import UUID

from fastapi import BackgroundTasks, UploadFile, status
from pypdf import PdfReader
from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import get_settings
from app.core.exceptions import AppException
from app.core.logging import get_logger
from app.models.enums import EPaperStatus, UserRole
from app.models.epaper import EPaperEdition
from app.models.taxonomy import District
from app.models.user import User
from app.schemas.epaper import (
    EPaperDeleteResponse,
    EPaperEditionOut,
    EPaperFileAccessOut,
    EPaperListResponse,
    EPaperUpdateRequest,
)
from app.services.notification_service import notify_epaper_published
from app.services.storage_service import (
    SupabaseStorageService,
    build_safe_epaper_storage_path,
)

logger = get_logger(__name__)

CHUNK_SIZE_BYTES = 64 * 1024  # 64 KB streaming chunk buffer


@dataclass(frozen=True)
class ValidatedPdfUpload:
    """Validated PDF payload and safely extracted non-authoritative metadata."""

    data: bytes
    file_size_bytes: int
    page_count: int | None
    pdf_metadata: dict[str, Any] | None


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _clean_optional_str(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


def _sanitize_meta_value(value: Any, *, max_len: int = 200) -> str | None:
    if value is None:
        return None
    raw = re.sub(r"[\x00-\x1f\x7f]+", " ", str(value)).strip()
    return raw[:max_len] if raw else None


def _extract_pdf_metadata_safely(data: bytes) -> tuple[int | None, dict[str, Any] | None]:
    """Read-only PDF page count & metadata extraction; never executes scripts or fails valid uploads."""
    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        page_count: int | None = None
        if not reader.is_encrypted:
            count = len(reader.pages)
            if count >= 1:
                page_count = count

        raw_meta = reader.metadata or {}
        meta_out: dict[str, Any] = {"is_encrypted": bool(reader.is_encrypted)}
        for src_key, dst_key in (
            ("/Title", "title"),
            ("/Author", "author"),
            ("/Subject", "subject"),
            ("/Creator", "creator"),
            ("/Producer", "producer"),
        ):
            cleaned = _sanitize_meta_value(raw_meta.get(src_key))
            if cleaned is not None:
                meta_out[dst_key] = cleaned

        return page_count, meta_out
    except Exception as exc:
        logger.info("PDF metadata extraction skipped err=%s", type(exc).__name__)
        return None, None


def _validate_pdf_signature_and_headers(header: bytes, file: UploadFile) -> None:
    """Verify PDF magic bytes and reject mismatched MIME types or non-.pdf extensions."""
    trimmed = header.lstrip(b"\xef\xbb\xbf\r\n\t ")
    if not (
        trimmed.startswith(b"%PDF-1.")
        or trimmed.startswith(b"%PDF-2.")
        or trimmed.startswith(b"%PDF-")
    ):
        raise AppException(
            message="Unsupported or invalid PDF signature. Only valid PDF files are accepted.",
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            error_code="invalid_pdf_signature",
        )

    claimed_mime = (file.content_type or "").split(";")[0].strip().lower()
    if claimed_mime and claimed_mime not in ("application/pdf", "application/octet-stream"):
        raise AppException(
            message="Uploaded Content-Type header must be application/pdf.",
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code="mime_signature_mismatch",
        )

    if file.filename:
        ext = PurePosixPath(file.filename.replace("\\", "/")).suffix.lower()
        if ext != ".pdf":
            raise AppException(
                message="Uploaded file extension must be .pdf.",
                status_code=status.HTTP_400_BAD_REQUEST,
                error_code="extension_signature_mismatch",
            )


async def read_and_validate_pdf(file: UploadFile) -> ValidatedPdfUpload:
    """Stream-read an uploaded PDF in chunks, verifying magic bytes and the 50 MB size limit."""
    settings = get_settings()
    max_bytes = settings.max_epaper_pdf_size_bytes
    buffer = bytearray()
    signature_checked = False

    while True:
        chunk = await file.read(CHUNK_SIZE_BYTES)
        if not chunk:
            break

        buffer.extend(chunk)

        if not signature_checked and len(buffer) >= 16:
            _validate_pdf_signature_and_headers(bytes(buffer[:64]), file)
            signature_checked = True

        if len(buffer) > max_bytes:
            raise AppException(
                message=f"Uploaded PDF exceeds maximum allowed size of {settings.MAX_EPAPER_PDF_SIZE_MB} MB.",
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                error_code="file_too_large",
            )

    if len(buffer) == 0:
        raise AppException(
            message="Uploaded PDF file is empty.",
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code="empty_file",
        )

    if not signature_checked:
        _validate_pdf_signature_and_headers(bytes(buffer[:64]), file)

    raw_bytes = bytes(buffer)
    page_count, pdf_metadata = _extract_pdf_metadata_safely(raw_bytes)
    return ValidatedPdfUpload(
        data=raw_bytes,
        file_size_bytes=len(raw_bytes),
        page_count=page_count,
        pdf_metadata=pdf_metadata,
    )


async def _validate_optional_district(
    db: AsyncSession,
    district_id: int | None,
) -> District | None:
    if district_id is None:
        return None
    district = await db.scalar(select(District).where(District.id == district_id))
    if district is None:
        raise AppException(
            message="District not found.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="district_not_found",
        )
    return district


async def _ensure_no_duplicate_edition(
    db: AsyncSession,
    *,
    publication_date: date,
    edition_number: str | None,
    exclude_edition_id: UUID | None = None,
) -> None:
    """Prevent duplicate editions for the same (publication_date, edition_number)."""
    filters = [EPaperEdition.publication_date == publication_date]
    if edition_number is None:
        filters.append(EPaperEdition.edition_number.is_(None))
    else:
        filters.append(EPaperEdition.edition_number == edition_number)

    if exclude_edition_id is not None:
        filters.append(EPaperEdition.id != exclude_edition_id)

    existing = await db.scalar(select(EPaperEdition.id).where(and_(*filters)))
    if existing is not None:
        label = f"edition '{edition_number}'" if edition_number else "primary edition"
        raise AppException(
            message=f"An E-Paper {label} already exists for {publication_date.isoformat()}.",
            status_code=status.HTTP_409_CONFLICT,
            error_code="duplicate_epaper_edition",
        )


def _to_edition_out(edition: EPaperEdition) -> EPaperEditionOut:
    return EPaperEditionOut.model_validate(edition)


async def _load_edition(
    db: AsyncSession,
    edition_id: UUID,
) -> EPaperEdition | None:
    return await db.scalar(
        select(EPaperEdition)
        .options(selectinload(EPaperEdition.district))
        .execution_options(populate_existing=True)
        .where(EPaperEdition.id == edition_id)
    )


def _is_admin(user: User | None) -> bool:
    return user is not None and user.role in (UserRole.ADMIN, UserRole.SUPER_ADMIN)


def _enforce_edition_visibility(
    edition: EPaperEdition,
    current_user: User | None,
) -> None:
    """Allow public readers for published editions; require admin+ for draft/archived."""
    if edition.status == EPaperStatus.PUBLISHED:
        return
    if current_user is None:
        raise AppException(
            message="Authentication required to access unpublished E-Paper editions.",
            status_code=status.HTTP_401_UNAUTHORIZED,
            error_code="not_authenticated",
        )
    if not _is_admin(current_user):
        raise AppException(
            message="Only administrators can access draft or archived E-Paper editions.",
            status_code=status.HTTP_403_FORBIDDEN,
            error_code="insufficient_permissions",
        )


def _build_safe_download_filename(edition: EPaperEdition) -> str:
    """Construct a sanitized ASCII download filename ending in .pdf."""
    slug_part = re.sub(r"[^a-z0-9]+", "-", edition.title.lower()).strip("-")[:60]
    if not slug_part:
        slug_part = "tnv-news-epaper"
    ed_part = ""
    if edition.edition_number:
        clean_ed = re.sub(r"[^a-z0-9]+", "-", edition.edition_number.lower()).strip("-")[:24]
        if clean_ed:
            ed_part = f"-{clean_ed}"
    return f"{slug_part}-{edition.publication_date.isoformat()}{ed_part}.pdf"


async def upload_epaper(
    db: AsyncSession,
    storage: SupabaseStorageService,
    *,
    file: UploadFile,
    uploader: User,
    title: str,
    publication_date: date,
    newspaper_title: str = "TNV News",
    description: str | None = None,
    edition_number: str | None = None,
    district_id: int | None = None,
    publish_immediately: bool = False,
    background_tasks: BackgroundTasks | None = None,
) -> EPaperEditionOut:
    """Validate and store a PDF edition in private Supabase Storage with compensating DB cleanup."""
    clean_title = title.strip()
    clean_paper = newspaper_title.strip() or "TNV News"
    if len(clean_title) < 3 or len(clean_title) > 200:
        raise AppException(
            message="Edition title must be between 3 and 200 characters.",
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            error_code="validation_error",
        )
    if len(clean_paper) < 2 or len(clean_paper) > 120:
        raise AppException(
            message="Newspaper title must be between 2 and 120 characters.",
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            error_code="validation_error",
        )

    clean_edition_number = _clean_optional_str(edition_number)
    if clean_edition_number and len(clean_edition_number) > 60:
        raise AppException(
            message="Edition number must not exceed 60 characters.",
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            error_code="validation_error",
        )

    await _validate_optional_district(db, district_id)
    await _ensure_no_duplicate_edition(
        db,
        publication_date=publication_date,
        edition_number=clean_edition_number,
    )

    validated = await read_and_validate_pdf(file)
    storage_path = build_safe_epaper_storage_path()

    await storage.upload_bytes(
        storage_path=storage_path,
        data=validated.data,
        content_type="application/pdf",
    )

    now = _utc_now()
    initial_status = (
        EPaperStatus.PUBLISHED if publish_immediately else EPaperStatus.DRAFT
    )
    edition = EPaperEdition(
        newspaper_title=clean_paper,
        title=clean_title,
        description=_clean_optional_str(description),
        publication_date=publication_date,
        edition_number=clean_edition_number,
        district_id=district_id,
        storage_bucket=storage.bucket_name,
        storage_path=storage_path,
        mime_type="application/pdf",
        file_size_bytes=validated.file_size_bytes,
        page_count=validated.page_count,
        pdf_metadata=validated.pdf_metadata,
        status=initial_status,
        uploaded_by=uploader.id,
        published_by=uploader.id if publish_immediately else None,
        published_at=now if publish_immediately else None,
    )

    try:
        db.add(edition)
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        await _cleanup_storage_safely(storage, storage_path)
        raise AppException(
            message="An edition with this publication date and identifier already exists.",
            status_code=status.HTTP_409_CONFLICT,
            error_code="duplicate_epaper_edition",
        ) from exc
    except Exception as exc:
        await db.rollback()
        logger.error(
            "Database insert failed after E-Paper upload path=%s err=%s; cleaning up storage.",
            storage_path,
            type(exc).__name__,
        )
        await _cleanup_storage_safely(storage, storage_path)
        raise AppException(
            message="Failed to save E-Paper edition record.",
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            error_code="database_error",
        ) from exc

    loaded = await _load_edition(db, edition.id)
    assert loaded is not None

    if loaded.status == EPaperStatus.PUBLISHED:
        await notify_epaper_published(
            db,
            edition=loaded,
            actor_id=uploader.id,
            background_tasks=background_tasks,
        )

    logger.info(
        "E-Paper uploaded edition_id=%s status=%s size=%s pages=%s",
        loaded.id,
        loaded.status.value,
        loaded.file_size_bytes,
        loaded.page_count,
    )
    return _to_edition_out(loaded)


async def _cleanup_storage_safely(
    storage: SupabaseStorageService,
    storage_path: str,
) -> None:
    try:
        await storage.delete_object(storage_path)
    except Exception as cleanup_exc:  # pragma: no cover - defensive cleanup log
        logger.error(
            "Compensating storage cleanup failed path=%s err=%s",
            storage_path,
            type(cleanup_exc).__name__,
        )


async def list_epaper_editions(
    db: AsyncSession,
    *,
    current_user: User | None,
    status_filter: EPaperStatus | None = None,
    district_id: int | None = None,
    publication_date: date | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    q: str | None = None,
    page: int = 1,
    limit: int = 12,
) -> EPaperListResponse:
    """List published E-Paper editions publicly, or allow admins to filter draft/archived."""
    filters = []
    if _is_admin(current_user):
        if status_filter is not None:
            filters.append(EPaperEdition.status == status_filter)
    else:
        if status_filter is not None and status_filter != EPaperStatus.PUBLISHED:
            raise AppException(
                message="Only administrators can list draft or archived E-Paper editions.",
                status_code=status.HTTP_403_FORBIDDEN,
                error_code="insufficient_permissions",
            )
        filters.append(EPaperEdition.status == EPaperStatus.PUBLISHED)

    if district_id is not None:
        filters.append(EPaperEdition.district_id == district_id)
    if publication_date is not None:
        filters.append(EPaperEdition.publication_date == publication_date)
    if date_from is not None:
        filters.append(EPaperEdition.publication_date >= date_from)
    if date_to is not None:
        filters.append(EPaperEdition.publication_date <= date_to)
    if q and q.strip():
        pattern = f"%{q.strip()}%"
        filters.append(
            or_(
                EPaperEdition.title.ilike(pattern),
                EPaperEdition.description.ilike(pattern),
                EPaperEdition.edition_number.ilike(pattern),
            )
        )

    total = (
        await db.scalar(
            select(func.count()).select_from(EPaperEdition).where(and_(*filters))
            if filters
            else select(func.count()).select_from(EPaperEdition)
        )
    ) or 0

    stmt = (
        select(EPaperEdition)
        .options(selectinload(EPaperEdition.district))
        .order_by(
            EPaperEdition.publication_date.desc(),
            EPaperEdition.published_at.desc(),
            EPaperEdition.created_at.desc(),
        )
        .offset((page - 1) * limit)
        .limit(limit)
    )
    if filters:
        stmt = stmt.where(and_(*filters))

    rows = (await db.execute(stmt)).scalars().all()
    pages = math.ceil(total / limit) if total > 0 else 0
    return EPaperListResponse(
        items=[_to_edition_out(item) for item in rows],
        total=int(total),
        page=page,
        limit=limit,
        pages=pages,
    )


async def get_latest_epaper(
    db: AsyncSession,
    *,
    district_id: int | None = None,
) -> EPaperEditionOut:
    """Return the newest published E-Paper edition."""
    filters = [EPaperEdition.status == EPaperStatus.PUBLISHED]
    if district_id is not None:
        filters.append(EPaperEdition.district_id == district_id)

    edition = await db.scalar(
        select(EPaperEdition)
        .options(selectinload(EPaperEdition.district))
        .where(and_(*filters))
        .order_by(
            EPaperEdition.publication_date.desc(),
            EPaperEdition.published_at.desc(),
            EPaperEdition.created_at.desc(),
        )
        .limit(1)
    )
    if edition is None:
        raise AppException(
            message="No published E-Paper editions are available.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="epaper_not_found",
        )
    return _to_edition_out(edition)


async def get_epaper_edition(
    db: AsyncSession,
    *,
    edition_id: UUID,
    current_user: User | None,
) -> EPaperEditionOut:
    """Retrieve a single E-Paper edition enforcing public vs admin visibility."""
    edition = await _load_edition(db, edition_id)
    if edition is None:
        raise AppException(
            message="E-Paper edition not found.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="epaper_not_found",
        )
    _enforce_edition_visibility(edition, current_user)
    return _to_edition_out(edition)


async def update_epaper_metadata(
    db: AsyncSession,
    *,
    edition_id: UUID,
    payload: EPaperUpdateRequest,
) -> EPaperEditionOut:
    """Update E-Paper metadata without altering publication status or storage keys."""
    edition = await _load_edition(db, edition_id)
    if edition is None:
        raise AppException(
            message="E-Paper edition not found.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="epaper_not_found",
        )

    fields_set = payload.model_fields_set
    new_pub_date = (
        payload.publication_date
        if ("publication_date" in fields_set and payload.publication_date is not None)
        else edition.publication_date
    )
    new_edition_number = (
        payload.edition_number
        if "edition_number" in fields_set
        else edition.edition_number
    )

    if new_pub_date != edition.publication_date or new_edition_number != edition.edition_number:
        await _ensure_no_duplicate_edition(
            db,
            publication_date=new_pub_date,
            edition_number=new_edition_number,
            exclude_edition_id=edition.id,
        )

    if "district_id" in fields_set:
        if payload.district_id is not None:
            await _validate_optional_district(db, payload.district_id)
        edition.district_id = payload.district_id

    if "newspaper_title" in fields_set and payload.newspaper_title is not None:
        edition.newspaper_title = payload.newspaper_title
    if "title" in fields_set and payload.title is not None:
        edition.title = payload.title
    if "description" in fields_set:
        edition.description = payload.description
    edition.publication_date = new_pub_date
    edition.edition_number = new_edition_number

    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise AppException(
            message="An edition with this publication date and identifier already exists.",
            status_code=status.HTTP_409_CONFLICT,
            error_code="duplicate_epaper_edition",
        ) from exc

    loaded = await _load_edition(db, edition.id)
    assert loaded is not None
    return _to_edition_out(loaded)


async def publish_epaper_edition(
    db: AsyncSession,
    *,
    edition_id: UUID,
    actor: User,
    background_tasks: BackgroundTasks | None = None,
) -> EPaperEditionOut:
    """Publish a draft E-Paper edition and trigger post-commit notifications idempotently."""
    edition = await _load_edition(db, edition_id)
    if edition is None:
        raise AppException(
            message="E-Paper edition not found.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="epaper_not_found",
        )

    if not edition.storage_path or edition.file_size_bytes <= 0:
        raise AppException(
            message="Cannot publish an edition without a valid uploaded PDF file.",
            status_code=status.HTTP_409_CONFLICT,
            error_code="missing_epaper_pdf",
        )

    if edition.status == EPaperStatus.ARCHIVED:
        raise AppException(
            message="Cannot publish an archived E-Paper edition.",
            status_code=status.HTTP_409_CONFLICT,
            error_code="cannot_publish_archived_epaper",
        )

    already_published = edition.status == EPaperStatus.PUBLISHED
    if not already_published:
        edition.status = EPaperStatus.PUBLISHED
        edition.published_by = actor.id
        edition.published_at = _utc_now()
        await db.commit()

    loaded = await _load_edition(db, edition.id)
    assert loaded is not None

    # Safe to call even on retry: Notification & EmailJob layers strictly deduplicate per edition.
    await notify_epaper_published(
        db,
        edition=loaded,
        actor_id=actor.id,
        background_tasks=background_tasks,
    )
    return _to_edition_out(loaded)


async def archive_epaper_edition(
    db: AsyncSession,
    *,
    edition_id: UUID,
) -> EPaperEditionOut:
    """Archive a draft or published E-Paper edition safely."""
    edition = await _load_edition(db, edition_id)
    if edition is None:
        raise AppException(
            message="E-Paper edition not found.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="epaper_not_found",
        )

    if edition.status == EPaperStatus.ARCHIVED:
        raise AppException(
            message="E-Paper edition is already archived.",
            status_code=status.HTTP_409_CONFLICT,
            error_code="epaper_already_archived",
        )

    edition.status = EPaperStatus.ARCHIVED
    await db.commit()

    loaded = await _load_edition(db, edition.id)
    assert loaded is not None
    return _to_edition_out(loaded)


async def delete_epaper_edition(
    db: AsyncSession,
    storage: SupabaseStorageService,
    *,
    edition_id: UUID,
    force: bool = False,
) -> EPaperDeleteResponse:
    """Safely delete an E-Paper edition from Supabase Storage first, then DB."""
    edition = await _load_edition(db, edition_id)
    if edition is None:
        raise AppException(
            message="E-Paper edition not found.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="epaper_not_found",
        )

    if edition.status == EPaperStatus.PUBLISHED and not force:
        raise AppException(
            message=(
                "Cannot delete a published E-Paper edition. "
                "Archive it first or explicitly set force=true."
            ),
            status_code=status.HTTP_409_CONFLICT,
            error_code="cannot_delete_published_epaper",
        )

    await storage.delete_object(edition.storage_path)
    await db.delete(edition)
    await db.commit()

    return EPaperDeleteResponse(
        edition_id=edition_id,
        deleted=True,
        message="E-Paper edition deleted successfully.",
    )


async def get_epaper_file_access(
    db: AsyncSession,
    storage: SupabaseStorageService,
    *,
    edition_id: UUID,
    current_user: User | None,
    as_download: bool,
) -> EPaperFileAccessOut:
    """Generate a fresh short-lived signed URL for viewing or downloading an E-Paper PDF."""
    edition = await _load_edition(db, edition_id)
    if edition is None:
        raise AppException(
            message="E-Paper edition not found.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="epaper_not_found",
        )

    _enforce_edition_visibility(edition, current_user)

    if not edition.storage_path:
        raise AppException(
            message="E-Paper edition PDF file is missing.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="missing_epaper_pdf",
        )

    filename = _build_safe_download_filename(edition)
    url, is_public, expires_in = await storage.resolve_access_url(
        edition.storage_path,
        download_filename=filename if as_download else None,
    )
    disposition = f'attachment; filename="{filename}"' if as_download else f'inline; filename="{filename}"'

    return EPaperFileAccessOut(
        edition_id=edition.id,
        title=edition.title,
        publication_date=edition.publication_date,
        filename=filename,
        content_type="application/pdf",
        content_disposition=disposition,
        is_public=is_public,
        url=url,
        expires_in_seconds=expires_in,
    )
