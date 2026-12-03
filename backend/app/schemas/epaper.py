"""Pydantic schemas for E-Paper PDF editions, management, viewing, and downloading."""

from datetime import date, datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.enums import EPaperStatus
from app.schemas.article import DistrictBriefOut


class EPaperEditionOut(BaseModel):
    """Public or admin E-Paper edition representation (never exposes storage credentials or signed URLs directly)."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    newspaper_title: str
    title: str
    description: str | None = None
    publication_date: date
    edition_number: str | None = None
    district: DistrictBriefOut | None = None
    mime_type: str
    file_size_bytes: int
    page_count: int | None = None
    pdf_metadata: dict[str, Any] | None = None
    status: EPaperStatus
    uploaded_by: UUID
    published_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class EPaperListResponse(BaseModel):
    """Paginated E-Paper editions list."""

    items: list[EPaperEditionOut]
    total: int
    page: int
    limit: int
    pages: int


class EPaperUpdateRequest(BaseModel):
    """Strict metadata update schema (forbids changing status or internal storage fields)."""

    model_config = ConfigDict(extra="forbid")

    newspaper_title: str | None = Field(default=None, min_length=2, max_length=120)
    title: str | None = Field(default=None, min_length=3, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    publication_date: date | None = None
    edition_number: str | None = Field(default=None, max_length=60)
    district_id: int | None = Field(default=None, ge=1)

    @field_validator("newspaper_title", "title")
    @classmethod
    def clean_required_strings(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field cannot be blank.")
        return cleaned

    @field_validator("description", "edition_number")
    @classmethod
    def clean_optional_strings(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip() or None


class EPaperFileAccessOut(BaseModel):
    """Short-lived signed PDF access payload for viewing or downloading an edition."""

    edition_id: UUID
    title: str
    publication_date: date
    filename: str
    content_type: str = "application/pdf"
    content_disposition: str
    is_public: bool
    url: str
    expires_in_seconds: int | None = None


class EPaperDeleteResponse(BaseModel):
    """Confirmation payload after safely deleting an E-Paper edition."""

    edition_id: UUID
    deleted: bool
    message: str
