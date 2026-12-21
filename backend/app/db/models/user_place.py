from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    SmallInteger,
    Text,
    UniqueConstraint,
    desc,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.db.models.collection_place import CollectionPlace
    from app.db.models.place import Place
    from app.db.models.place_mention import PlaceMention
    from app.db.models.user import User


class UserPlace(Base):
    __tablename__ = "user_places"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    place_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("places.id", ondelete="RESTRICT"),
        nullable=False,
    )
    source_mention_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("place_mentions.id", ondelete="SET NULL"),
        nullable=True,
    )
    personal_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_visited: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    visited_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    personal_rating: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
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

    user: Mapped[User] = relationship(
        "User",
        back_populates="saved_places",
    )
    place: Mapped[Place] = relationship(
        "Place",
        back_populates="saved_by",
    )
    source_mention: Mapped[PlaceMention | None] = relationship(
        "PlaceMention",
        back_populates="saved_user_places",
    )
    collection_links: Mapped[list[CollectionPlace]] = relationship(
        "CollectionPlace",
        back_populates="user_place",
        cascade="all, delete-orphan",
        passive_deletes=True,
        overlaps="collection,collection_links",
    )

    __table_args__ = (
        UniqueConstraint("user_id", "place_id", name="uq_user_places_user_id_place_id"),
        UniqueConstraint("id", "user_id", name="uq_user_places_id_user_id"),
        CheckConstraint(
            "personal_rating BETWEEN 1 AND 5",
            name="ck_user_places_personal_rating",
        ),
        Index("ix_user_places_user_id_created_at_desc", "user_id", desc("created_at")),
        Index("ix_user_places_user_id_is_visited", "user_id", "is_visited"),
        Index("ix_user_places_place_id", "place_id"),
    )
