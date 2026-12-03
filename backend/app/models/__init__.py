"""Central model registry so SQLAlchemy mappers and Alembic discover all 16 tables."""

from app.models.article import Article, ArticleMedia, ArticleWorkflowLog
from app.models.curation import BreakingNews
from app.models.engagement import ArticleLike, ArticleView, Bookmark, Comment
from app.models.enums import (
    ArticleStatus,
    EPaperStatus,
    MediaType,
    ReportStatus,
    ReportTargetType,
    UserRole,
)
from app.models.epaper import EPaperEdition
from app.models.moderation import Report
from app.models.subscription import (
    DistrictSubscription,
    EmailJob,
    Notification,
    UserNotificationPreference,
)
from app.models.taxonomy import Category, District, EditorDistrictAssignment
from app.models.user import RefreshToken, User

__all__ = [
    # Enums
    "UserRole",
    "ArticleStatus",
    "EPaperStatus",
    "MediaType",
    "ReportTargetType",
    "ReportStatus",
    # Models
    "User",
    "RefreshToken",
    "District",
    "Category",
    "EditorDistrictAssignment",
    "Article",
    "ArticleWorkflowLog",
    "ArticleMedia",
    "ArticleLike",
    "Bookmark",
    "Comment",
    "ArticleView",
    "Report",
    "DistrictSubscription",
    "Notification",
    "UserNotificationPreference",
    "EmailJob",
    "BreakingNews",
    "EPaperEdition",
]
