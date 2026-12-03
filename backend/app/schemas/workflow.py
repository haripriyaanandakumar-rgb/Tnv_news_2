"""Pydantic schemas for two-stage editorial workflow, publication, and audit history."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.enums import ArticleStatus, UserRole


class EditorApproveRequest(BaseModel):
    """Optional editorial remarks when approving an article for final publication."""

    remarks: str | None = Field(default=None, max_length=1000)

    @field_validator("remarks")
    @classmethod
    def clean_remarks(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class EditorialRejectRequest(BaseModel):
    """Mandatory reason when an editor or admin rejects a submitted article."""

    reason: str = Field(..., min_length=10, max_length=1000)

    @field_validator("reason")
    @classmethod
    def clean_reason(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 10:
            raise ValueError("Rejection reason must contain at least 10 non-space characters.")
        return cleaned


class AdminPublishRequest(BaseModel):
    """Final publishing decision payload with explicit bypass support."""

    bypass_editorial_review: bool = Field(
        default=False,
        description="Must be explicitly true (with a mandatory reason) to publish directly from draft/pending_review.",
    )
    reason: str | None = Field(default=None, max_length=1000)

    @field_validator("reason")
    @classmethod
    def clean_reason(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @model_validator(mode="after")
    def validate_bypass_reason(self) -> "AdminPublishRequest":
        if self.bypass_editorial_review:
            if not self.reason or len(self.reason) < 10:
                raise ValueError(
                    "An explicit reason (at least 10 characters) is required when using admin bypass."
                )
        return self


class WorkflowActorOut(BaseModel):
    """Safe actor attribution inside workflow audit entries (no email or secrets)."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    full_name: str
    role: UserRole


class WorkflowLogOut(BaseModel):
    """Single chronological workflow audit entry."""

    id: UUID
    article_id: UUID
    action: str
    from_status: ArticleStatus | None = None
    to_status: ArticleStatus
    actor: WorkflowActorOut
    note: str | None = None
    created_at: datetime


class ArticleWorkflowHistoryResponse(BaseModel):
    """Chronological workflow history for an article."""

    article_id: UUID
    current_status: ArticleStatus
    logs: list[WorkflowLogOut]
