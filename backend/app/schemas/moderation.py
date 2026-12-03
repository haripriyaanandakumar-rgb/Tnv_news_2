"""Pydantic schemas for content moderation reports on published articles and comments."""

from datetime import datetime
from enum import Enum
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.enums import ArticleStatus, ReportStatus, ReportTargetType, UserRole


class ReportModerationAction(str, Enum):
    """Optional content moderation side-effect when resolving a valid report."""

    NONE = "none"
    DELETE_COMMENT = "delete_comment"
    ARCHIVE_ARTICLE = "archive_article"


class ReportCreateRequest(BaseModel):
    """Authenticated reader/user payload to flag a published article or comment."""

    model_config = ConfigDict(extra="forbid")

    target_type: ReportTargetType
    target_id: UUID
    reason: str = Field(..., min_length=3, max_length=60)
    details: str | None = Field(default=None, max_length=2000)

    @field_validator("reason")
    @classmethod
    def clean_reason(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 3:
            raise ValueError("Report reason must be at least 3 non-whitespace characters.")
        return cleaned

    @field_validator("details")
    @classmethod
    def clean_details(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class ReportReviewRequest(BaseModel):
    """Optional payload when transitioning an open report to under_review."""

    model_config = ConfigDict(extra="forbid")

    note: str | None = Field(default=None, max_length=1000)

    @field_validator("note")
    @classmethod
    def clean_note(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class ReportResolveRequest(BaseModel):
    """Moderator decision payload to resolve or dismiss a report."""

    model_config = ConfigDict(extra="forbid")

    decision: Literal[ReportStatus.RESOLVED, ReportStatus.DISMISSED]
    resolution_note: str = Field(..., min_length=5, max_length=2000)
    action: ReportModerationAction = ReportModerationAction.NONE

    @field_validator("resolution_note")
    @classmethod
    def clean_resolution_note(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 5:
            raise ValueError("Resolution note must be at least 5 non-whitespace characters.")
        return cleaned


class ReportUserBriefOut(BaseModel):
    """Safe user attribution for report reporter and resolver."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    full_name: str
    role: UserRole | None = None


class ReportTargetSummaryOut(BaseModel):
    """Summary of the reported article or comment shown in moderation queues."""

    article_id: UUID | None = None
    article_slug: str | None = None
    article_title: str | None = None
    article_status: ArticleStatus | None = None
    district_id: int | None = None
    district_name: str | None = None
    comment_id: UUID | None = None
    comment_content: str | None = None
    comment_is_deleted: bool | None = None
    target_author_name: str | None = None


class ReportOut(BaseModel):
    """Full moderation report representation including target summary and resolution."""

    id: UUID
    target_type: ReportTargetType
    article_id: UUID | None = None
    comment_id: UUID | None = None
    reason: str
    details: str | None = None
    status: ReportStatus
    reporter: ReportUserBriefOut
    resolver: ReportUserBriefOut | None = None
    resolution_note: str | None = None
    resolved_at: datetime | None = None
    target: ReportTargetSummaryOut
    created_at: datetime
    updated_at: datetime


class ReportListResponse(BaseModel):
    """Paginated moderation report listing response."""

    items: list[ReportOut]
    total: int
    page: int
    limit: int
    pages: int
