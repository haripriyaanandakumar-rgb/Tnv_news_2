"""Pydantic schemas for admin curation (featured news) and dashboard statistics."""

from pydantic import BaseModel, Field


class FeatureArticleRequest(BaseModel):
    """Payload to mark a published article as featured with an optional display order."""

    featured_order: int | None = Field(
        default=None,
        ge=1,
        le=1000,
        description="Optional positive display priority (lower appears earlier).",
    )


class AdminDashboardStatsOut(BaseModel):
    """Aggregate platform KPIs for Admin and Super Admin dashboards."""

    # Users
    total_users: int = 0
    total_readers: int = 0
    total_volunteers: int = 0
    total_editors: int = 0
    total_admins: int = 0
    total_super_admins: int = 0

    # Articles by workflow status & curation
    total_published_articles: int = 0
    total_pending_review_articles: int = 0
    total_editor_approved_articles: int = 0
    total_rejected_articles: int = 0
    total_draft_articles: int = 0
    total_archived_articles: int = 0
    total_featured_articles: int = 0

    # Taxonomy
    total_active_categories: int = 0
    total_districts: int = 0
