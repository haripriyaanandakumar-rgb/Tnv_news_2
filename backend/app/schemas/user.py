"""Admin user administration, role escalation, and editor district scoping schemas."""

from datetime import datetime
from uuid import UUID

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.models.enums import UserRole
from app.schemas.article import DistrictBriefOut


class AdminUserOut(BaseModel):
    """Administrative view of a user account (never exposes password hashes)."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    full_name: str
    email: EmailStr
    role: UserRole
    avatar_url: str | None = None
    bio: str | None = None
    preferred_district_id: int | None = None
    is_active: bool
    is_anonymized: bool
    deactivated_at: datetime | None = None
    assigned_district_ids: list[int] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class AdminUserListResponse(BaseModel):
    """Paginated list of user accounts for admin management."""

    items: list[AdminUserOut]
    total: int
    page: int
    limit: int


class AdminRoleUpdateRequest(BaseModel):
    """Payload to update a user's RBAC role."""

    role: UserRole
    reason: str | None = Field(default=None, max_length=300)


class AdminStatusUpdateRequest(BaseModel):
    """Payload to activate or deactivate a user account."""

    is_active: bool
    reason: str | None = Field(default=None, max_length=300)


class AdminDistrictAssignmentRequest(BaseModel):
    """Replaces the set of Tamil Nadu districts assigned to an editor."""

    district_ids: list[int] = Field(..., description="List of district IDs (1-38).")


class UserProfileOut(BaseModel):
    """Authenticated user's safe profile representation (no password/token hashes)."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    full_name: str
    email: EmailStr
    role: UserRole
    avatar_url: str | None = None
    bio: str | None = None
    preferred_district: DistrictBriefOut | None = None
    is_active: bool
    assigned_district_ids: list[int] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class UserProfileUpdateRequest(BaseModel):
    """Strict self-profile update schema (blocks role, email, and status escalation)."""

    model_config = ConfigDict(extra="forbid")

    full_name: str | None = Field(default=None, min_length=2, max_length=120)
    bio: str | None = Field(default=None, max_length=500)
    avatar_url: AnyHttpUrl | None = None
    preferred_district_id: int | None = Field(default=None, ge=1)

    @field_validator("full_name")
    @classmethod
    def clean_full_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Full name must contain at least 2 non-space characters.")
        return cleaned

    @field_validator("bio")
    @classmethod
    def clean_bio(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip() or None


class DistrictReadStatOut(BaseModel):
    """Most-read district aggregate entry."""

    district_id: int
    district_name: str
    district_slug: str
    views_count: int


class CategoryReadStatOut(BaseModel):
    """Most-read category aggregate entry."""

    category_id: int
    category_name: str
    category_slug: str
    views_count: int


class DailyReadActivityOut(BaseModel):
    """Date-grouped reading activity entry."""

    date: str
    views_count: int
    total_read_seconds: int


class RecentReadItemOut(BaseModel):
    """Recent published article read by the authenticated user."""

    article_id: UUID
    slug: str
    title: str
    district_name: str
    category_name: str
    read_seconds: int
    viewed_at: datetime


class UserReadingAnalyticsOut(BaseModel):
    """Personal reading and engagement analytics for the authenticated user."""

    total_articles_viewed: int = 0
    total_view_events: int = 0
    total_read_seconds: int = 0
    total_articles_liked: int = 0
    total_bookmarks: int = 0
    total_comments_posted: int = 0
    most_read_districts: list[DistrictReadStatOut] = Field(default_factory=list)
    most_read_categories: list[CategoryReadStatOut] = Field(default_factory=list)
    daily_activity: list[DailyReadActivityOut] = Field(default_factory=list)
    recent_reading_activity: list[RecentReadItemOut] = Field(default_factory=list)
