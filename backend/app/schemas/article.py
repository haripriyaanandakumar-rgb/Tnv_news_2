"""Pydantic schemas for article authoring, management, and public news endpoints."""

from datetime import datetime
from enum import Enum
from uuid import UUID

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, field_validator

from app.models.enums import ArticleStatus


class NewsSortOption(str, Enum):
    """Supported sorting options for public news feeds."""

    LATEST = "latest"
    OLDEST = "oldest"
    MOST_VIEWED = "most_viewed"
    MOST_LIKED = "most_liked"
    POPULAR = "popular"


class DistrictBriefOut(BaseModel):
    """Compact district summary embedded in article payloads."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    slug: str


class CategoryBriefOut(BaseModel):
    """Compact category summary embedded in article payloads."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    slug: str


class AuthorBriefOut(BaseModel):
    """Safe public author attribution (never exposes email, password, or role)."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    full_name: str
    avatar_url: str | None = None
    bio: str | None = None


class ArticleCreateRequest(BaseModel):
    """Payload to create an article in draft or pending_review state."""

    title: str = Field(..., min_length=12, max_length=200)
    description: str = Field(..., min_length=40, max_length=1000)
    content: str = Field(..., min_length=100, max_length=100000)
    district_id: int = Field(..., ge=1)
    category_id: int = Field(..., ge=1)
    cover_image_url: AnyHttpUrl | None = None
    video_url: AnyHttpUrl | None = None
    media_ids: list[UUID] = Field(default_factory=list)
    submit_for_review: bool = Field(
        default=False,
        description="False saves as 'draft'; True submits immediately to 'pending_review'.",
    )

    @field_validator("title", "description", "content")
    @classmethod
    def strip_text(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field cannot be blank.")
        return cleaned


class ArticleUpdateRequest(BaseModel):
    """Partial update payload preserving omitted fields and locking protected metadata."""

    title: str | None = Field(default=None, min_length=12, max_length=200)
    description: str | None = Field(default=None, min_length=40, max_length=1000)
    content: str | None = Field(default=None, min_length=100, max_length=100000)
    district_id: int | None = Field(default=None, ge=1)
    category_id: int | None = Field(default=None, ge=1)
    cover_image_url: AnyHttpUrl | None = None
    video_url: AnyHttpUrl | None = None
    media_ids: list[UUID] | None = None

    @field_validator("title", "description", "content")
    @classmethod
    def strip_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field cannot be blank.")
        return cleaned


class ArticleSummaryOut(BaseModel):
    """Card/list representation used for public news feeds and my-articles."""

    id: UUID
    slug: str
    title: str
    description: str
    cover_image_url: str | None = None
    video_url: str | None = None
    district: DistrictBriefOut
    category: CategoryBriefOut
    author: AuthorBriefOut
    status: ArticleStatus
    is_featured: bool
    featured_order: int | None = None
    reading_time_minutes: int
    views_count: int
    likes_count: int
    comments_count: int
    popularity_score: int
    is_liked_by_current_user: bool = False
    is_bookmarked_by_current_user: bool = False
    published_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class ArticleDetailOut(ArticleSummaryOut):
    """Full article payload including body content and editorial review metadata."""

    content: str
    rejection_reason: str | None = None
    editor_reviewed_at: datetime | None = None


class ArticleArchiveResponse(BaseModel):
    """Confirmation payload after safely archiving an article."""

    message: str
    article_id: UUID
    status: ArticleStatus


class ArticleListResponse(BaseModel):
    """Paginated article/news listing response."""

    items: list[ArticleSummaryOut]
    total: int
    page: int
    limit: int
    pages: int
