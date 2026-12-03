"""Article, editorial workflow history, and media upload models."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Enum as SAEnum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, CreatedAtMixin, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import ArticleStatus, MediaType

if TYPE_CHECKING:
    from app.models.engagement import ArticleLike, ArticleView, Bookmark, Comment
    from app.models.taxonomy import Category, District
    from app.models.user import User


class Article(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """News article supporting two-stage moderation, full-text search, and curation."""

    __tablename__ = "articles"

    slug: Mapped[str] = mapped_column(String(220), unique=True, nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    cover_image_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    video_url: Mapped[str | None] = mapped_column(Text, nullable=True)

    district_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("districts.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    category_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("categories.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    author_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    status: Mapped[ArticleStatus] = mapped_column(
        SAEnum(
            ArticleStatus,
            name="article_status",
            values_callable=lambda enum_cls: [item.value for item in enum_cls],
        ),
        nullable=False,
        default=ArticleStatus.DRAFT,
        server_default=text("'draft'"),
        index=True,
    )

    editor_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    editor_reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    publisher_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        index=True,
    )
    rejection_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    rejected_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    is_featured: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
        index=True,
    )
    featured_order: Mapped[int | None] = mapped_column(Integer, nullable=True)

    views_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    likes_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    comments_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )

    __table_args__ = (
        Index("ix_articles_status_district_published", "status", "district_id", "published_at"),
        Index("ix_articles_status_category_published", "status", "category_id", "published_at"),
        Index(
            "ix_articles_search_gin",
            text(
                "to_tsvector('english', coalesce(title, '') || ' ' || "
                "coalesce(description, '') || ' ' || coalesce(content, ''))"
            ),
            postgresql_using="gin",
        ),
    )

    # Relationships
    district: Mapped[District] = relationship("District", back_populates="articles")
    category: Mapped[Category] = relationship("Category", back_populates="articles")
    author: Mapped[User] = relationship(
        "User",
        foreign_keys=[author_id],
        back_populates="authored_articles",
    )
    editor: Mapped[User | None] = relationship("User", foreign_keys=[editor_id])
    publisher: Mapped[User | None] = relationship("User", foreign_keys=[publisher_id])
    rejector: Mapped[User | None] = relationship("User", foreign_keys=[rejected_by])
    workflow_logs: Mapped[list[ArticleWorkflowLog]] = relationship(
        "ArticleWorkflowLog",
        back_populates="article",
    )
    media_items: Mapped[list[ArticleMedia]] = relationship(
        "ArticleMedia",
        back_populates="article",
    )
    likes: Mapped[list[ArticleLike]] = relationship(
        "ArticleLike",
        back_populates="article",
        cascade="all, delete-orphan",
    )
    bookmarks: Mapped[list[Bookmark]] = relationship(
        "Bookmark",
        back_populates="article",
        cascade="all, delete-orphan",
    )
    comments: Mapped[list[Comment]] = relationship(
        "Comment",
        back_populates="article",
        cascade="all, delete-orphan",
    )
    views: Mapped[list[ArticleView]] = relationship(
        "ArticleView",
        back_populates="article",
        cascade="all, delete-orphan",
    )


class ArticleWorkflowLog(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Immutable audit log of every article status transition."""

    __tablename__ = "article_workflow_logs"

    article_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("articles.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    actor_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    from_status: Mapped[ArticleStatus | None] = mapped_column(
        SAEnum(
            ArticleStatus,
            name="article_status",
            create_type=False,
            values_callable=lambda enum_cls: [item.value for item in enum_cls],
        ),
        nullable=True,
    )
    to_status: Mapped[ArticleStatus] = mapped_column(
        SAEnum(
            ArticleStatus,
            name="article_status",
            create_type=False,
            values_callable=lambda enum_cls: [item.value for item in enum_cls],
        ),
        nullable=False,
    )
    note: Mapped[str | None] = mapped_column(Text, nullable=True)

    article: Mapped[Article] = relationship("Article", back_populates="workflow_logs")
    actor: Mapped[User] = relationship(
        "User",
        foreign_keys=[actor_id],
        back_populates="workflow_actions",
    )


class ArticleMedia(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Tracks validated image/video files stored in Supabase Storage."""

    __tablename__ = "article_media"

    article_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("articles.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    uploaded_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    media_type: Mapped[MediaType] = mapped_column(
        SAEnum(
            MediaType,
            name="media_type",
            values_callable=lambda enum_cls: [item.value for item in enum_cls],
        ),
        nullable=False,
    )
    storage_bucket: Mapped[str] = mapped_column(String(80), nullable=False)
    storage_path: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    public_url: Mapped[str] = mapped_column(Text, nullable=False)
    mime_type: Mapped[str] = mapped_column(String(100), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)

    article: Mapped[Article | None] = relationship("Article", back_populates="media_items")
    uploader: Mapped[User] = relationship(
        "User",
        foreign_keys=[uploaded_by],
        back_populates="uploaded_media",
    )
