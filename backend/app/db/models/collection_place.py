from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, ForeignKeyConstraint, Index, Integer, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.db.models.collection import Collection
    from app.db.models.user_place import UserPlace


class CollectionPlace(Base):
    __tablename__ = "collection_places"

    collection_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
    )
    user_place_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    position: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    collection: Mapped[Collection] = relationship(
        "Collection",
        foreign_keys="[CollectionPlace.collection_id, CollectionPlace.user_id]",
        back_populates="collection_links",
        overlaps="user_place,collection_links",
    )
    user_place: Mapped[UserPlace] = relationship(
        "UserPlace",
        foreign_keys="[CollectionPlace.user_place_id, CollectionPlace.user_id]",
        back_populates="collection_links",
        overlaps="collection,collection_links",
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["collection_id", "user_id"],
            ["collections.id", "collections.user_id"],
            name="fk_collection_places_collection_owner",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["user_place_id", "user_id"],
            ["user_places.id", "user_places.user_id"],
            name="fk_collection_places_user_place_owner",
            ondelete="CASCADE",
        ),
        Index("ix_collection_places_user_place_id", "user_place_id"),
        Index("ix_collection_places_user_id", "user_id"),
    )
