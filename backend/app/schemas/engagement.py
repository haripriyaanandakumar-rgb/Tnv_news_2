"""Pydantic schemas for article likes, bookmarks, threaded comments, and view tracking."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.article import ArticleSummaryOut


class LikeStatusResponse(BaseModel):
    """Response after liking or unliking a published article."""

    article_id: UUID
    liked: bool
    likes_count: int


class BookmarkStatusResponse(BaseModel):
    """Response after adding or removing a bookmark."""

    article_id: UUID
    bookmarked: bool


class BookmarkItemOut(BaseModel):
    """Saved article item with bookmark timestamp."""

    bookmarked_at: datetime
    article: ArticleSummaryOut


class BookmarkListResponse(BaseModel):
    """Paginated list of the current user's bookmarked articles."""

    items: list[BookmarkItemOut]
    total: int
    page: int
    limit: int
    pages: int


class CommentAuthorOut(BaseModel):
    """Safe public comment author representation (never exposes email or role)."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    full_name: str
    avatar_url: str | None = None


class CommentCreateRequest(BaseModel):
    """Payload to post a top-level comment or reply on a published article."""

    content: str = Field(..., min_length=1, max_length=2000)
    parent_id: UUID | None = None

    @field_validator("content")
    @classmethod
    def clean_content(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Comment content cannot be blank.")
        return cleaned


class CommentUpdateRequest(BaseModel):
    """Payload for comment authors to edit their own comment text only."""

    model_config = ConfigDict(extra="forbid")

    content: str = Field(..., min_length=1, max_length=2000)

    @field_validator("content")
    @classmethod
    def clean_content(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Comment content cannot be blank.")
        return cleaned


class CommentOut(BaseModel):
    """Chronological comment representation preserving thread parent links."""

    id: UUID
    article_id: UUID
    parent_id: UUID | None = None
    content: str
    is_deleted: bool
    author: CommentAuthorOut | None = None
    created_at: datetime
    updated_at: datetime


class CommentListResponse(BaseModel):
    """Paginated list of comments for a published article."""

    items: list[CommentOut]
    total: int
    page: int
    limit: int
    pages: int


class CommentDeleteResponse(BaseModel):
    """Confirmation payload after soft-deleting a comment."""

    comment_id: UUID
    deleted: bool
    has_replies: bool


class ViewTrackRequest(BaseModel):
    """Optional reading-time payload when recording a view event."""

    model_config = ConfigDict(extra="forbid")

    read_seconds: int = Field(default=0, ge=0, le=86400)


class ViewTrackResponse(BaseModel):
    """Result of an article view tracking request."""

    article_id: UUID
    counted: bool
    views_count: int
