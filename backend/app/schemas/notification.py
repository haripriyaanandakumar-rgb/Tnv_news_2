"""Pydantic schemas for district subscriptions, in-app notifications, preferences, breaking news, and newsletter."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.schemas.article import DistrictBriefOut


# --- District Subscriptions ---


class DistrictSubscriptionOut(BaseModel):
    """Represents a user's active district subscription."""

    id: UUID
    district_id: int
    district_name: str
    district_slug: str
    is_active: bool
    subscribed_at: datetime


class DistrictSubscriptionListResponse(BaseModel):
    """List of active district subscriptions for the authenticated user."""

    items: list[DistrictSubscriptionOut]
    total: int


class DistrictSubscriptionStatusResponse(BaseModel):
    """Subscription check status for a specific district."""

    district_id: int
    district_name: str
    district_slug: str
    is_subscribed: bool
    subscription: DistrictSubscriptionOut | None = None


class DistrictSubscriptionActionResponse(BaseModel):
    """Consistent response after subscribing or unsubscribing from a district."""

    message: str
    district_id: int
    district_name: str
    district_slug: str
    is_subscribed: bool
    subscription: DistrictSubscriptionOut | None = None


# --- In-App Notifications ---


class NotificationOut(BaseModel):
    """Safe user-facing in-app notification payload."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    type: str
    title: str
    message: str
    article_id: UUID | None = None
    is_read: bool
    email_sent: bool
    created_at: datetime


class NotificationListResponse(BaseModel):
    """Paginated notification list with live unread count."""

    items: list[NotificationOut]
    total: int
    unread_count: int
    page: int
    limit: int
    pages: int


class UnreadCountResponse(BaseModel):
    """Unread notification count response."""

    unread_count: int


class MarkAllReadResponse(BaseModel):
    """Result after marking all unread notifications as read."""

    marked_count: int
    unread_count: int
    message: str


class NotificationDeleteResponse(BaseModel):
    """Confirmation after deleting a user notification."""

    notification_id: UUID
    deleted: bool
    message: str


# --- Notification Preferences ---


class NotificationPreferencesOut(BaseModel):
    """Authenticated user's notification and alert settings."""

    in_app_enabled: bool = True
    email_enabled: bool = True
    district_alerts_enabled: bool = True
    breaking_news_enabled: bool = True
    editorial_updates_enabled: bool = True
    updated_at: datetime | None = None


class NotificationPreferencesUpdateRequest(BaseModel):
    """Partial update payload for user notification preferences (blocks extra/privilege fields)."""

    model_config = ConfigDict(extra="forbid")

    in_app_enabled: bool | None = None
    email_enabled: bool | None = None
    district_alerts_enabled: bool | None = None
    breaking_news_enabled: bool | None = None
    editorial_updates_enabled: bool | None = None


# --- Breaking News ---


class BreakingNewsCreateRequest(BaseModel):
    """Payload to create a breaking-news item and optionally link a published article."""

    model_config = ConfigDict(extra="forbid")

    headline: str = Field(..., min_length=8, max_length=240)
    article_id: UUID | None = None
    district_id: int | None = Field(default=None, ge=1)
    priority: int = Field(default=0, ge=0, le=100)
    is_active: bool = True
    expires_at: datetime | None = None

    @field_validator("headline")
    @classmethod
    def clean_headline(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 8:
            raise ValueError("Breaking news headline must be at least 8 characters.")
        return cleaned


class BreakingNewsUpdateRequest(BaseModel):
    """Payload to update or activate/deactivate a breaking-news item."""

    model_config = ConfigDict(extra="forbid")

    headline: str | None = Field(default=None, min_length=8, max_length=240)
    district_id: int | None = Field(default=None, ge=1)
    priority: int | None = Field(default=None, ge=0, le=100)
    is_active: bool | None = None
    expires_at: datetime | None = None

    @field_validator("headline")
    @classmethod
    def clean_optional_headline(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if len(cleaned) < 8:
            raise ValueError("Breaking news headline must be at least 8 characters.")
        return cleaned


class BreakingNewsOut(BaseModel):
    """Public and curation representation of a breaking-news ticker item."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    headline: str
    article_id: UUID | None = None
    district: DistrictBriefOut | None = None
    priority: int
    is_active: bool
    expires_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class BreakingNewsListResponse(BaseModel):
    """List of active breaking-news ticker items."""

    items: list[BreakingNewsOut]
    total: int


# --- Public Newsletter ---


class NewsletterSubscribeRequest(BaseModel):
    """Public newsletter opt-in payload requiring explicit consent."""

    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    district_id: int | None = Field(
        default=None,
        ge=1,
        description="Optional Tamil Nadu district ID; omit for global TNV News updates.",
    )
    consent: bool = Field(
        ...,
        description="Must be explicitly true to confirm email consent before subscription.",
    )

    @field_validator("consent")
    @classmethod
    def require_explicit_consent(cls, value: bool) -> bool:
        if value is not True:
            raise ValueError("Explicit consent is required to subscribe to the newsletter.")
        return value


class NewsletterSubscribeResponse(BaseModel):
    """Enumeration-safe response for public newsletter subscription requests."""

    status: str
    message: str


class NewsletterActionResponse(BaseModel):
    """Response for public confirmation and unsubscribe token actions."""

    status: str
    message: str
