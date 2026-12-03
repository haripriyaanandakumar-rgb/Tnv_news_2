"""District, category, and editor-district scoping models."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, ForeignKey, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, CreatedAtMixin, TimestampMixin

if TYPE_CHECKING:
    from app.models.article import Article
    from app.models.subscription import DistrictSubscription
    from app.models.user import User


class District(Base):
    """Represents one of the 38 Tamil Nadu districts."""

    __tablename__ = "districts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    slug: Mapped[str] = mapped_column(String(80), unique=True, nullable=False, index=True)

    articles: Mapped[list[Article]] = relationship("Article", back_populates="district")
    assigned_editors: Mapped[list[EditorDistrictAssignment]] = relationship(
        "EditorDistrictAssignment",
        back_populates="district",
        cascade="all, delete-orphan",
    )
    subscriptions: Mapped[list[DistrictSubscription]] = relationship(
        "DistrictSubscription",
        back_populates="district",
    )


class Category(TimestampMixin, Base):
    """News category (deactivated rather than hard-deleted when referenced by articles)."""

    __tablename__ = "categories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    slug: Mapped[str] = mapped_column(String(80), unique=True, nullable=False, index=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )

    articles: Mapped[list[Article]] = relationship("Article", back_populates="category")


class EditorDistrictAssignment(CreatedAtMixin, Base):
    """Maps editors to the specific Tamil Nadu districts they are authorized to review."""

    __tablename__ = "editor_district_assignments"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    district_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("districts.id", ondelete="CASCADE"),
        primary_key=True,
    )
    assigned_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    editor: Mapped[User] = relationship(
        "User",
        foreign_keys=[user_id],
        back_populates="assigned_districts",
    )
    assigner: Mapped[User | None] = relationship(
        "User",
        foreign_keys=[assigned_by],
    )
    district: Mapped[District] = relationship(
        "District",
        back_populates="assigned_editors",
    )
