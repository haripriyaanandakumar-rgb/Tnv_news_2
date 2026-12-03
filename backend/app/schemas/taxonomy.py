"""Pydantic schemas for Tamil Nadu districts and news categories."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator


class DistrictOut(BaseModel):
    """Public representation of a Tamil Nadu district with published article count."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    slug: str
    published_articles_count: int = 0


class DistrictListResponse(BaseModel):
    """Paginated list of Tamil Nadu districts."""

    items: list[DistrictOut]
    total: int
    page: int
    limit: int
    pages: int


class CategoryOut(BaseModel):
    """Public representation of an active news category."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    slug: str
    description: str | None = None
    is_active: bool
    published_articles_count: int = 0
    created_at: datetime
    updated_at: datetime


class CategoryListResponse(BaseModel):
    """Paginated list of active news categories."""

    items: list[CategoryOut]
    total: int
    page: int
    limit: int
    pages: int


class AdminCategoryCreateRequest(BaseModel):
    """Payload for Admin/Super Admin to create a new category."""

    name: str = Field(..., min_length=2, max_length=80)
    slug: str | None = Field(default=None, min_length=2, max_length=80, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    description: str | None = Field(default=None, max_length=500)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Category name must be at least 2 characters.")
        return cleaned


class AdminCategoryUpdateRequest(BaseModel):
    """Partial update payload for category name, slug, or description."""

    name: str | None = Field(default=None, min_length=2, max_length=80)
    slug: str | None = Field(default=None, min_length=2, max_length=80, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    description: str | None = Field(default=None, max_length=500)

    @field_validator("name")
    @classmethod
    def clean_optional_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Category name must be at least 2 characters.")
        return cleaned


class AdminCategoryStatusRequest(BaseModel):
    """Payload to activate or soft-deactivate a category."""

    is_active: bool
