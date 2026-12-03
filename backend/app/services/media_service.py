"""Media validation, upload coordination, retrieval, and safe deletion service."""

from dataclasses import dataclass
from pathlib import PurePosixPath
from uuid import UUID

from fastapi import UploadFile, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import ensure_district_access
from app.core.config import get_settings
from app.core.exceptions import AppException
from app.core.logging import get_logger
from app.models.article import Article, ArticleMedia
from app.models.enums import ArticleStatus, MediaType, UserRole
from app.models.user import User
from app.schemas.media import MediaDeleteResponse, MediaOut
from app.services.storage_service import SupabaseStorageService, build_safe_storage_path

logger = get_logger(__name__)

CHUNK_SIZE_BYTES = 64 * 1024  # 64 KB incremental read buffer

_MP4_BRANDS = {
    b"isom",
    b"iso2",
    b"iso3",
    b"iso4",
    b"iso5",
    b"iso6",
    b"mp41",
    b"mp42",
    b"avc1",
    b"M4V ",
    b"msnv",
    b"dash",
    b"f4v ",
}

_ALLOWED_EXT_BY_MIME: dict[str, set[str]] = {
    "image/jpeg": {".jpg", ".jpeg"},
    "image/png": {".png"},
    "image/webp": {".webp"},
    "video/mp4": {".mp4"},
    "video/webm": {".webm"},
}


@dataclass(frozen=True)
class ValidatedUpload:
    """Validated file payload and signature-derived metadata."""

    data: bytes
    media_type: MediaType
    mime_type: str
    canonical_ext: str


def _detect_signature(header: bytes) -> tuple[MediaType, str, str]:
    """Inspect magic bytes to identify exact allowed image/video format."""
    if len(header) >= 3 and header[:3] == b"\xff\xd8\xff":
        return MediaType.IMAGE, "image/jpeg", ".jpg"

    if len(header) >= 8 and header[:8] == b"\x89PNG\r\n\x1a\n":
        return MediaType.IMAGE, "image/png", ".png"

    if len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        return MediaType.IMAGE, "image/webp", ".webp"

    if len(header) >= 12 and header[4:8] == b"ftyp" and header[8:12] in _MP4_BRANDS:
        return MediaType.VIDEO, "video/mp4", ".mp4"

    if len(header) >= 4 and header[:4] == b"\x1a\x45\xdf\xa3":
        # Distinguish WebM from generic Matroska containers via EBML DocType
        if b"webm" in header[:64].lower():
            return MediaType.VIDEO, "video/webm", ".webm"

    raise AppException(
        message="Unsupported or invalid file signature. Allowed: JPEG, PNG, WebP, MP4, WebM.",
        status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
        error_code="unsupported_media_signature",
    )


def _validate_claimed_headers(
    file: UploadFile,
    *,
    detected_mime: str,
) -> None:
    """Reject uploads whose Content-Type or filename extension contradicts actual file bytes."""
    claimed_mime = (file.content_type or "").split(";")[0].strip().lower()
    if claimed_mime and claimed_mime != "application/octet-stream":
        normalized_claimed = "image/jpeg" if claimed_mime == "image/jpg" else claimed_mime
        if normalized_claimed != detected_mime:
            raise AppException(
                message="Uploaded Content-Type header does not match actual file signature.",
                status_code=status.HTTP_400_BAD_REQUEST,
                error_code="mime_signature_mismatch",
            )

    if file.filename:
        # Inspect basename only; never trust or reuse filename for storage
        ext = PurePosixPath(file.filename.replace("\\", "/")).suffix.lower()
        if ext and ext not in _ALLOWED_EXT_BY_MIME[detected_mime]:
            raise AppException(
                message="Uploaded file extension does not match actual file signature.",
                status_code=status.HTTP_400_BAD_REQUEST,
                error_code="extension_signature_mismatch",
            )


async def read_and_validate_upload(file: UploadFile) -> ValidatedUpload:
    """Stream-read an upload in chunks, validating magic bytes and size limits incrementally."""
    settings = get_settings()
    buffer = bytearray()
    detected: tuple[MediaType, str, str] | None = None
    max_allowed_bytes: int = settings.max_video_size_bytes

    while True:
        chunk = await file.read(CHUNK_SIZE_BYTES)
        if not chunk:
            break

        buffer.extend(chunk)

        if detected is None and len(buffer) >= 12:
            detected = _detect_signature(bytes(buffer[:64]))
            media_type, mime_type, _ = detected
            _validate_claimed_headers(file, detected_mime=mime_type)
            max_allowed_bytes = (
                settings.max_image_size_bytes
                if media_type == MediaType.IMAGE
                else settings.max_video_size_bytes
            )

        if len(buffer) > max_allowed_bytes:
            limit_mb = (
                settings.MAX_IMAGE_SIZE_MB
                if detected and detected[0] == MediaType.IMAGE
                else settings.MAX_VIDEO_SIZE_MB
            )
            raise AppException(
                message=f"Uploaded file exceeds maximum allowed size of {limit_mb} MB.",
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                error_code="file_too_large",
            )

    if len(buffer) == 0:
        raise AppException(
            message="Uploaded file is empty.",
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code="empty_file",
        )

    if detected is None:
        detected = _detect_signature(bytes(buffer[:64]))
        media_type, mime_type, _ = detected
        _validate_claimed_headers(file, detected_mime=mime_type)
        max_allowed_bytes = (
            settings.max_image_size_bytes
            if media_type == MediaType.IMAGE
            else settings.max_video_size_bytes
        )
        if len(buffer) > max_allowed_bytes:
            limit_mb = (
                settings.MAX_IMAGE_SIZE_MB
                if media_type == MediaType.IMAGE
                else settings.MAX_VIDEO_SIZE_MB
            )
            raise AppException(
                message=f"Uploaded file exceeds maximum allowed size of {limit_mb} MB.",
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                error_code="file_too_large",
            )

    media_type, mime_type, canonical_ext = detected
    return ValidatedUpload(
        data=bytes(buffer),
        media_type=media_type,
        mime_type=mime_type,
        canonical_ext=canonical_ext,
    )


async def _validate_optional_article_attachment(
    db: AsyncSession,
    *,
    article_id: UUID | None,
    uploader: User,
) -> Article | None:
    """Validate article existence, ownership, district scope, and workflow status."""
    if article_id is None:
        return None

    article = await db.scalar(select(Article).where(Article.id == article_id))
    if article is None:
        raise AppException(
            message="Target article not found.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="article_not_found",
        )

    if article.status == ArticleStatus.ARCHIVED:
        raise AppException(
            message="Cannot attach media to an archived article.",
            status_code=status.HTTP_409_CONFLICT,
            error_code="article_archived",
        )

    is_admin = uploader.role in (UserRole.ADMIN, UserRole.SUPER_ADMIN)
    is_owner = article.author_id == uploader.id

    if is_admin:
        return article

    if uploader.role == UserRole.EDITOR:
        await ensure_district_access(db, uploader, article.district_id)
        if not is_owner and article.status not in (
            ArticleStatus.PENDING_REVIEW,
            ArticleStatus.EDITOR_APPROVED,
        ):
            raise AppException(
                message="Editors can attach media only to articles in active editorial review.",
                status_code=status.HTTP_403_FORBIDDEN,
                error_code="article_media_forbidden",
            )
        if is_owner and article.status not in (
            ArticleStatus.DRAFT,
            ArticleStatus.REJECTED,
            ArticleStatus.PENDING_REVIEW,
        ):
            raise AppException(
                message="Cannot attach media in the article's current workflow status.",
                status_code=status.HTTP_409_CONFLICT,
                error_code="article_not_editable",
            )
        return article

    if not is_owner:
        raise AppException(
            message="You cannot attach media to another user's article.",
            status_code=status.HTTP_403_FORBIDDEN,
            error_code="article_ownership_forbidden",
        )

    if article.status not in (ArticleStatus.DRAFT, ArticleStatus.REJECTED):
        raise AppException(
            message="Authors can attach media only when an article is in 'draft' or 'rejected' status.",
            status_code=status.HTTP_409_CONFLICT,
            error_code="article_not_editable",
        )

    return article


async def upload_media(
    db: AsyncSession,
    storage: SupabaseStorageService,
    *,
    file: UploadFile,
    uploader: User,
    article_id: UUID | None = None,
) -> MediaOut:
    """Validate upload, store object in Supabase Storage, and persist ArticleMedia."""
    await _validate_optional_article_attachment(
        db, article_id=article_id, uploader=uploader
    )
    validated = await read_and_validate_upload(file)
    storage_path = build_safe_storage_path(validated.media_type, validated.canonical_ext)

    await storage.upload_bytes(
        storage_path=storage_path,
        data=validated.data,
        content_type=validated.mime_type,
    )

    stored_public_url = ""
    if storage.bucket_public:
        stored_public_url, _, _ = await storage.resolve_access_url(storage_path)

    media = ArticleMedia(
        article_id=article_id,
        uploaded_by=uploader.id,
        media_type=validated.media_type,
        storage_bucket=storage.bucket_name,
        storage_path=storage_path,
        public_url=stored_public_url,
        mime_type=validated.mime_type,
        file_size_bytes=len(validated.data),
    )

    try:
        db.add(media)
        await db.commit()
        await db.refresh(media)
    except Exception as exc:
        await db.rollback()
        logger.error(
            "Database insert failed after storage upload path=%s err=%s; attempting cleanup.",
            storage_path,
            type(exc).__name__,
        )
        try:
            await storage.delete_object(storage_path)
        except Exception as cleanup_exc:
            logger.error(
                "Storage cleanup failed path=%s err=%s",
                storage_path,
                type(cleanup_exc).__name__,
            )
        raise AppException(
            message="Failed to save media record.",
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            error_code="database_error",
        ) from exc

    access_url, is_public, expires_in = await storage.resolve_access_url(
        media.storage_path,
        stored_public_url=media.public_url or None,
    )
    logger.info(
        "Media uploaded media_id=%s uploader_id=%s type=%s size=%s",
        media.id,
        uploader.id,
        media.media_type.value,
        media.file_size_bytes,
    )
    return MediaOut(
        id=media.id,
        article_id=media.article_id,
        uploaded_by=media.uploaded_by,
        media_type=media.media_type,
        mime_type=media.mime_type,
        file_size_bytes=media.file_size_bytes,
        is_public=is_public,
        url=access_url,
        url_expires_in=expires_in,
        created_at=media.created_at,
    )


async def get_media_by_id(
    db: AsyncSession,
    storage: SupabaseStorageService,
    *,
    media_id: UUID,
    current_user: User | None,
) -> MediaOut:
    """Retrieve media metadata and a usable public or fresh signed URL."""
    media = await db.scalar(
        select(ArticleMedia)
        .options(
            selectinload(ArticleMedia.article).selectinload(Article.category)
        )
        .where(ArticleMedia.id == media_id)
    )
    if media is None:
        raise AppException(
            message="Media record not found.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="media_not_found",
        )

    is_published_public = (
        media.article is not None
        and media.article.status == ArticleStatus.PUBLISHED
        and media.article.category is not None
        and media.article.category.is_active
    )

    if not is_published_public:
        if current_user is None:
            raise AppException(
                message="Authentication required to access unpublished media.",
                status_code=status.HTTP_401_UNAUTHORIZED,
                error_code="not_authenticated",
            )
        is_owner = media.uploaded_by == current_user.id
        is_admin = current_user.role in (UserRole.ADMIN, UserRole.SUPER_ADMIN)
        if not is_owner and not is_admin:
            if current_user.role == UserRole.EDITOR and media.article is not None:
                await ensure_district_access(db, current_user, media.article.district_id)
            else:
                raise AppException(
                    message="You do not have permission to access this media record.",
                    status_code=status.HTTP_403_FORBIDDEN,
                    error_code="insufficient_permissions",
                )

    access_url, is_public, expires_in = await storage.resolve_access_url(
        media.storage_path,
        stored_public_url=media.public_url or None,
    )
    return MediaOut(
        id=media.id,
        article_id=media.article_id,
        uploaded_by=media.uploaded_by,
        media_type=media.media_type,
        mime_type=media.mime_type,
        file_size_bytes=media.file_size_bytes,
        is_public=is_public,
        url=access_url,
        url_expires_in=expires_in,
        created_at=media.created_at,
    )


async def delete_media(
    db: AsyncSession,
    storage: SupabaseStorageService,
    *,
    media_id: UUID,
    actor: User,
    force: bool = False,
) -> MediaDeleteResponse:
    """Safely delete media from Supabase Storage and DB while protecting published articles."""
    media = await db.scalar(
        select(ArticleMedia)
        .options(selectinload(ArticleMedia.article))
        .where(ArticleMedia.id == media_id)
    )
    if media is None:
        raise AppException(
            message="Media record not found.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="media_not_found",
        )

    is_admin = actor.role in (UserRole.ADMIN, UserRole.SUPER_ADMIN)
    is_owner = media.uploaded_by == actor.id
    if not is_admin and not is_owner:
        raise AppException(
            message="You do not have permission to delete this media record.",
            status_code=status.HTTP_403_FORBIDDEN,
            error_code="insufficient_permissions",
        )

    attached_article = media.article
    if attached_article is not None:
        if attached_article.status == ArticleStatus.PUBLISHED:
            if not (is_admin and force):
                raise AppException(
                    message=(
                        "Cannot delete media attached to a published article. "
                        "Administrators must explicitly set force=true to detach and delete."
                    ),
                    status_code=status.HTTP_409_CONFLICT,
                    error_code="media_in_published_article",
                )
        elif not is_admin and attached_article.status in (
            ArticleStatus.PENDING_REVIEW,
            ArticleStatus.EDITOR_APPROVED,
        ):
            raise AppException(
                message="Cannot delete media attached to an article currently under editorial review.",
                status_code=status.HTTP_409_CONFLICT,
                error_code="media_in_review_article",
            )

    # Delete remote object first so DB state never claims deletion when storage fails.
    await storage.delete_object(media.storage_path)

    if attached_article is not None and media.public_url:
        if attached_article.cover_image_url == media.public_url:
            attached_article.cover_image_url = None
        if attached_article.video_url == media.public_url:
            attached_article.video_url = None

    await db.delete(media)
    await db.commit()

    logger.info("Media deleted media_id=%s actor_id=%s", media_id, actor.id)
    return MediaDeleteResponse(
        media_id=media_id,
        deleted=True,
        message="Media deleted successfully.",
    )
