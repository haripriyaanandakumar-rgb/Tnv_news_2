"""User authentication, RBAC, and refresh token models."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, DateTime, Enum as SAEnum, ForeignKey, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, CreatedAtMixin, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import UserRole

if TYPE_CHECKING:
    from app.models.article import Article, ArticleMedia, ArticleWorkflowLog
    from app.models.engagement import ArticleLike, Bookmark, Comment
    from app.models.moderation import Report
    from app.models.subscription import (
        DistrictSubscription,
        Notification,
        UserNotificationPreference,
    )
    from app.models.taxonomy import District, EditorDistrictAssignment


class User(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Registered platform user with RBAC role and deactivation/anonymization support."""

    __tablename__ = "users"

    full_name: Mapped[str] = mapped_column(String(120), nullable=False)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[UserRole] = mapped_column(
        SAEnum(
            UserRole,
            name="user_role",
            values_callable=lambda enum_cls: [item.value for item in enum_cls],
        ),
        nullable=False,
        default=UserRole.READER,
        server_default=text("'reader'"),
    )
    avatar_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    bio: Mapped[str | None] = mapped_column(Text, nullable=True)
    preferred_district_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("districts.id", ondelete="SET NULL"),
        nullable=True,
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
    is_anonymized: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    deactivated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # Relationships
    preferred_district: Mapped[District | None] = relationship(
        "District",
        foreign_keys=[preferred_district_id],
    )
    refresh_tokens: Mapped[list[RefreshToken]] = relationship(
        "RefreshToken",
        back_populates="user",
        cascade="all, delete-orphan",
    )
    assigned_districts: Mapped[list[EditorDistrictAssignment]] = relationship(
        "EditorDistrictAssignment",
        foreign_keys="EditorDistrictAssignment.user_id",
        back_populates="editor",
        cascade="all, delete-orphan",
    )
    authored_articles: Mapped[list[Article]] = relationship(
        "Article",
        foreign_keys="Article.author_id",
        back_populates="author",
    )
    workflow_actions: Mapped[list[ArticleWorkflowLog]] = relationship(
        "ArticleWorkflowLog",
        foreign_keys="ArticleWorkflowLog.actor_id",
        back_populates="actor",
    )
    uploaded_media: Mapped[list[ArticleMedia]] = relationship(
        "ArticleMedia",
        foreign_keys="ArticleMedia.uploaded_by",
        back_populates="uploader",
    )
    likes: Mapped[list[ArticleLike]] = relationship(
        "ArticleLike",
        back_populates="user",
        cascade="all, delete-orphan",
    )
    bookmarks: Mapped[list[Bookmark]] = relationship(
        "Bookmark",
        back_populates="user",
        cascade="all, delete-orphan",
    )
    comments: Mapped[list[Comment]] = relationship(
        "Comment",
        back_populates="user",
    )
    reports_submitted: Mapped[list[Report]] = relationship(
        "Report",
        foreign_keys="Report.reporter_id",
        back_populates="reporter",
    )
    district_subscriptions: Mapped[list[DistrictSubscription]] = relationship(
        "DistrictSubscription",
        back_populates="user",
    )
    notifications: Mapped[list[Notification]] = relationship(
        "Notification",
        back_populates="user",
        cascade="all, delete-orphan",
    )
    notification_preferences: Mapped[UserNotificationPreference | None] = relationship(
        "UserNotificationPreference",
        back_populates="user",
        uselist=False,
        cascade="all, delete-orphan",
    )


class RefreshToken(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Hashed refresh token record supporting rotation and explicit revocation."""

    __tablename__ = "refresh_tokens"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    jti: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    replaced_by_token_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("refresh_tokens.id", ondelete="SET NULL"),
        nullable=True,
    )

    user: Mapped[User] = relationship("User", back_populates="refresh_tokens")
    replaced_by: Mapped[RefreshToken | None] = relationship(
        "RefreshToken",
        remote_side="RefreshToken.id",
        foreign_keys=[replaced_by_token_id],
    )
