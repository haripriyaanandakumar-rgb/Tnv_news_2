"""Dedicated Supabase Storage integration service (backend-only service role key)."""

import asyncio
import uuid
from datetime import datetime, timezone
from functools import lru_cache

from fastapi import status
from supabase import Client, ClientOptions, create_client

from app.core.config import get_settings
from app.core.exceptions import AppException
from app.core.logging import get_logger
from app.models.enums import MediaType

logger = get_logger(__name__)


def build_safe_storage_path(media_type: MediaType, canonical_ext: str) -> str:
    """Generate an unpredictable, traversal-proof storage object key."""
    now = datetime.now(timezone.utc)
    clean_ext = canonical_ext if canonical_ext.startswith(".") else f".{canonical_ext}"
    return f"{media_type.value}s/{now:%Y/%m}/{uuid.uuid4().hex}{clean_ext}"


def build_safe_epaper_storage_path() -> str:
    """Generate an unpredictable, traversal-proof PDF storage key for E-Paper editions."""
    now = datetime.now(timezone.utc)
    return f"epaper/{now:%Y/%m}/{uuid.uuid4().hex}.pdf"


class SupabaseStorageService:
    """Wraps Supabase Storage SDK operations for asynchronous FastAPI usage."""

    def __init__(
        self,
        *,
        supabase_url: str | None,
        service_role_key: str | None,
        bucket_name: str,
        bucket_public: bool,
        signed_url_expires_seconds: int = 3600,
    ) -> None:
        self._url = (supabase_url or "").strip()
        self._key = (service_role_key or "").strip()
        self.bucket_name = bucket_name.strip() or "tnv-media"
        self.bucket_public = bucket_public
        self.signed_url_expires_seconds = signed_url_expires_seconds
        self._client: Client | None = None

    def _get_client(self) -> Client:
        """Lazily create the Supabase SDK client using backend-only credentials."""
        if not self._url or not self._key or "YOUR_PROJECT_REF" in self._url or "keep-secret" in self._key:
            raise AppException(
                message="Media storage service is not configured.",
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                error_code="storage_not_configured",
            )
        if self._client is None:
            self._client = create_client(
                self._url,
                self._key,
                options=ClientOptions(
                    auto_refresh_token=False,
                    persist_session=False,
                ),
            )
        return self._client

    def _upload_sync(self, storage_path: str, data: bytes, content_type: str) -> None:
        client = self._get_client()
        client.storage.from_(self.bucket_name).upload(
            path=storage_path,
            file=data,
            file_options={"content-type": content_type, "upsert": "false"},
        )

    def _delete_sync(self, storage_path: str) -> None:
        client = self._get_client()
        client.storage.from_(self.bucket_name).remove([storage_path])

    def _get_public_url_sync(self, storage_path: str) -> str:
        client = self._get_client()
        result = client.storage.from_(self.bucket_name).get_public_url(storage_path)
        if isinstance(result, dict):
            return str(result.get("publicUrl") or result.get("public_url") or "")
        return str(result)

    def _create_signed_url_sync(self, storage_path: str, expires_in: int) -> str:
        client = self._get_client()
        result = client.storage.from_(self.bucket_name).create_signed_url(
            storage_path, expires_in
        )
        if isinstance(result, dict):
            signed = result.get("signedURL") or result.get("signedUrl") or result.get("signed_url")
            if not signed:
                raise RuntimeError("Missing signed URL in Supabase response.")
            return str(signed)
        return str(result)

    def _create_signed_download_url_sync(
        self,
        storage_path: str,
        expires_in: int,
        download_filename: str,
    ) -> str:
        """Create a signed URL requesting Content-Disposition attachment filename if supported."""
        client = self._get_client()
        try:
            result = client.storage.from_(self.bucket_name).create_signed_url(
                storage_path,
                expires_in,
                options={"download": download_filename},
            )
        except TypeError:
            return self._create_signed_url_sync(storage_path, expires_in)
        if isinstance(result, dict):
            signed = result.get("signedURL") or result.get("signedUrl") or result.get("signed_url")
            if not signed:
                raise RuntimeError("Missing signed download URL in Supabase response.")
            return str(signed)
        return str(result)

    async def upload_bytes(
        self,
        *,
        storage_path: str,
        data: bytes,
        content_type: str,
    ) -> None:
        """Upload validated bytes to Supabase Storage."""
        try:
            await asyncio.to_thread(self._upload_sync, storage_path, data, content_type)
        except AppException:
            raise
        except Exception as exc:
            logger.error(
                "Supabase storage upload failed path=%s err=%s",
                storage_path,
                type(exc).__name__,
            )
            raise AppException(
                message="Failed to upload media file to storage.",
                status_code=status.HTTP_502_BAD_GATEWAY,
                error_code="storage_upload_failed",
            ) from exc

    async def delete_object(self, storage_path: str) -> None:
        """Delete an object from Supabase Storage."""
        try:
            await asyncio.to_thread(self._delete_sync, storage_path)
        except AppException:
            raise
        except Exception as exc:
            logger.error(
                "Supabase storage deletion failed path=%s err=%s",
                storage_path,
                type(exc).__name__,
            )
            raise AppException(
                message="Failed to delete media file from storage.",
                status_code=status.HTTP_502_BAD_GATEWAY,
                error_code="storage_delete_failed",
            ) from exc

    async def resolve_access_url(
        self,
        storage_path: str,
        *,
        stored_public_url: str | None = None,
        download_filename: str | None = None,
    ) -> tuple[str, bool, int | None]:
        """Return (url, is_public, expires_in_seconds) respecting bucket visibility."""
        if self.bucket_public:
            if stored_public_url:
                return stored_public_url, True, None
            try:
                url = await asyncio.to_thread(self._get_public_url_sync, storage_path)
                return url, True, None
            except AppException:
                raise
            except Exception as exc:
                logger.error(
                    "Failed to build public URL path=%s err=%s",
                    storage_path,
                    type(exc).__name__,
                )
                raise AppException(
                    message="Failed to generate media access URL.",
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    error_code="storage_url_failed",
                ) from exc

        try:
            if download_filename is not None:
                signed_url = await asyncio.to_thread(
                    self._create_signed_download_url_sync,
                    storage_path,
                    self.signed_url_expires_seconds,
                    download_filename,
                )
            else:
                signed_url = await asyncio.to_thread(
                    self._create_signed_url_sync,
                    storage_path,
                    self.signed_url_expires_seconds,
                )
            return signed_url, False, self.signed_url_expires_seconds
        except AppException:
            raise
        except Exception as exc:
            logger.error(
                "Failed to create signed URL path=%s err=%s",
                storage_path,
                type(exc).__name__,
            )
            raise AppException(
                message="Failed to generate signed media access URL.",
                status_code=status.HTTP_502_BAD_GATEWAY,
                error_code="storage_signed_url_failed",
            ) from exc


@lru_cache
def _cached_storage_service() -> SupabaseStorageService:
    settings = get_settings()
    key = (
        settings.SUPABASE_SERVICE_ROLE_KEY.get_secret_value()
        if settings.SUPABASE_SERVICE_ROLE_KEY
        else None
    )
    return SupabaseStorageService(
        supabase_url=settings.SUPABASE_URL,
        service_role_key=key,
        bucket_name=settings.SUPABASE_MEDIA_BUCKET,
        bucket_public=settings.SUPABASE_MEDIA_BUCKET_PUBLIC,
        signed_url_expires_seconds=settings.SUPABASE_SIGNED_URL_EXPIRES_SECONDS,
    )


def get_storage_service() -> SupabaseStorageService:
    """FastAPI dependency returning the configured SupabaseStorageService."""
    return _cached_storage_service()


@lru_cache
def _cached_epaper_storage_service() -> SupabaseStorageService:
    settings = get_settings()
    key = (
        settings.SUPABASE_SERVICE_ROLE_KEY.get_secret_value()
        if settings.SUPABASE_SERVICE_ROLE_KEY
        else None
    )
    return SupabaseStorageService(
        supabase_url=settings.SUPABASE_URL,
        service_role_key=key,
        bucket_name=settings.SUPABASE_EPAPER_BUCKET,
        bucket_public=settings.SUPABASE_EPAPER_BUCKET_PUBLIC,
        signed_url_expires_seconds=settings.SUPABASE_SIGNED_URL_EXPIRES_SECONDS,
    )


def get_epaper_storage_service() -> SupabaseStorageService:
    """FastAPI dependency returning the private E-Paper SupabaseStorageService."""
    return _cached_epaper_storage_service()
