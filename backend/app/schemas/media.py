"""Pydantic schemas for validated media uploads, retrieval, and safe deletion."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel

from app.models.enums import MediaType


class MediaOut(BaseModel):
    """Safe media metadata and access URL (never stores temporary signed URLs in DB)."""

    id: UUID
    article_id: UUID | None = None
    uploaded_by: UUID
    media_type: MediaType
    mime_type: str
    file_size_bytes: int
    is_public: bool
    url: str
    url_expires_in: int | None = None
    created_at: datetime


class MediaDeleteResponse(BaseModel):
    """Confirmation payload after coordinated storage and database media deletion."""

    media_id: UUID
    deleted: bool
    message: str
