"""Content moderation report model for articles and comments."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum as SAEnum,
    ForeignKey,
    Index,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import ReportStatus, ReportTargetType

if TYPE_CHECKING:
    from app.models.article import Article
    from app.models.engagement import Comment
    from app.models.user import User


class Report(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Reader flag/report against a misleading, fake, inappropriate, or offensive item."""

    __tablename__ = "reports"

    reporter_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    target_type: Mapped[ReportTargetType] = mapped_column(
        SAEnum(
            ReportTargetType,
            name="report_target_type",
            values_callable=lambda enum_cls: [item.value for item in enum_cls],
        ),
        nullable=False,
    )
    article_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("articles.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    comment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("comments.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    reason: Mapped[str] = mapped_column(String(60), nullable=False)
    details: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[ReportStatus] = mapped_column(
        SAEnum(
            ReportStatus,
            name="report_status",
            values_callable=lambda enum_cls: [item.value for item in enum_cls],
        ),
        nullable=False,
        default=ReportStatus.OPEN,
        server_default=text("'open'"),
        index=True,
    )
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    __table_args__ = (
        CheckConstraint(
            "(target_type = 'article' AND article_id IS NOT NULL AND comment_id IS NULL) "
            "OR (target_type = 'comment' AND comment_id IS NOT NULL AND article_id IS NULL)",
            name="target_matches_fk",
        ),
        Index(
            "uq_reports_open_article",
            "reporter_id",
            "article_id",
            unique=True,
            postgresql_where=text("status = 'open' AND article_id IS NOT NULL"),
        ),
        Index(
            "uq_reports_open_comment",
            "reporter_id",
            "comment_id",
            unique=True,
            postgresql_where=text("status = 'open' AND comment_id IS NOT NULL"),
        ),
    )

    reporter: Mapped[User] = relationship(
        "User",
        foreign_keys=[reporter_id],
        back_populates="reports_submitted",
    )
    resolver: Mapped[User | None] = relationship("User", foreign_keys=[resolved_by])
    article: Mapped[Article | None] = relationship("Article")
    comment: Mapped[Comment | None] = relationship("Comment", back_populates="reports")
