"""E-Paper / digital newspaper PDF edition model."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    Date,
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

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import EPaperStatus

if TYPE_CHECKING:
    from app.models.taxonomy import District
    from app.models.user import User


class EPaperEdition(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Represents a downloadable digital E-Paper PDF edition stored in private Supabase Storage."""

    __tablename__ = "epaper_editions"

    newspaper_title: Mapped[str] = mapped_column(
        String(120),
        nullable=False,
        default="TNV News",
        server_default=text("'TNV News'"),
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    publication_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    edition_number: Mapped[str | None] = mapped_column(String(60), nullable=True)
    district_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("districts.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    storage_bucket: Mapped[str] = mapped_column(String(80), nullable=False)
    storage_path: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    mime_type: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        default="application/pdf",
        server_default=text("'application/pdf'"),
    )
    file_size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    page_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    pdf_metadata: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)

    status: Mapped[EPaperStatus] = mapped_column(
        SAEnum(
            EPaperStatus,
            name="epaper_status",
            values_callable=lambda enum_cls: [item.value for item in enum_cls],
        ),
        nullable=False,
        default=EPaperStatus.DRAFT,
        server_default=text("'draft'"),
        index=True,
    )
    uploaded_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    published_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        index=True,
    )

    __table_args__ = (
        CheckConstraint("file_size_bytes > 0", name="epaper_file_size_positive"),
        CheckConstraint(
            "page_count IS NULL OR page_count >= 1",
            name="epaper_page_count_positive",
        ),
        Index(
            "uq_epaper_date_edition_number",
            "publication_date",
            "edition_number",
            unique=True,
            postgresql_where=text("edition_number IS NOT NULL"),
            sqlite_where=text("edition_number IS NOT NULL"),
        ),
        Index(
            "uq_epaper_date_default",
            "publication_date",
            unique=True,
            postgresql_where=text("edition_number IS NULL"),
            sqlite_where=text("edition_number IS NULL"),
        ),
        Index(
            "ix_epaper_status_pub_date",
            "status",
            "publication_date",
            "published_at",
        ),
    )

    district: Mapped[District | None] = relationship("District")
    uploader: Mapped[User] = relationship("User", foreign_keys=[uploaded_by])
    publisher: Mapped[User | None] = relationship("User", foreign_keys=[published_by])
