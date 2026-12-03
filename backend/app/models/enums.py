"""Database enum definitions shared across models and schemas."""

from enum import Enum


class UserRole(str, Enum):
    """Approved user roles for TNV News RBAC."""

    READER = "reader"
    VOLUNTEER = "volunteer"
    EDITOR = "editor"
    ADMIN = "admin"
    SUPER_ADMIN = "super_admin"


class ArticleStatus(str, Enum):
    """Approved two-stage editorial and publishing lifecycle states."""

    DRAFT = "draft"
    PENDING_REVIEW = "pending_review"
    EDITOR_APPROVED = "editor_approved"
    PUBLISHED = "published"
    REJECTED = "rejected"
    ARCHIVED = "archived"


class MediaType(str, Enum):
    """Supported upload media types."""

    IMAGE = "image"
    VIDEO = "video"


class ReportTargetType(str, Enum):
    """Entities that readers can report for moderation."""

    ARTICLE = "article"
    COMMENT = "comment"


class ReportStatus(str, Enum):
    """Moderation workflow states for reader reports."""

    OPEN = "open"
    UNDER_REVIEW = "under_review"
    RESOLVED = "resolved"
    DISMISSED = "dismissed"


class EPaperStatus(str, Enum):
    """Publication lifecycle states for E-Paper PDF editions."""

    DRAFT = "draft"
    PUBLISHED = "published"
    ARCHIVED = "archived"
