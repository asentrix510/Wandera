from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, ForeignKey, Index, String, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.db.models.place import Place


class PlaceCategory(Base):
    __tablename__ = "place_categories"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    slug: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    parent_category_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("place_categories.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    parent: Mapped[PlaceCategory | None] = relationship(
        "PlaceCategory",
        remote_side="PlaceCategory.id",
        back_populates="children",
    )
    children: Mapped[list[PlaceCategory]] = relationship(
        "PlaceCategory",
        back_populates="parent",
    )
    places: Mapped[list[Place]] = relationship(
        "Place",
        back_populates="category",
    )

    __table_args__ = (
        UniqueConstraint("slug", name="uq_place_categories_slug"),
        Index("ix_place_categories_parent_category_id", "parent_category_id"),
    )
