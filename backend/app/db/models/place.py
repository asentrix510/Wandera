from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from geoalchemy2 import Geography
from sqlalchemy import (
    CHAR,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.db.models.place_category import PlaceCategory
    from app.db.models.place_candidate import PlaceCandidate
    from app.db.models.place_mention import PlaceMention
    from app.db.models.user_place import UserPlace


class Place(Base):
    __tablename__ = "places"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_place_id: Mapped[str] = mapped_column(String(128), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    category_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("place_categories.id", ondelete="SET NULL"),
        nullable=True,
    )
    location: Mapped[Any] = mapped_column(
        Geography(geometry_type="POINT", srid=4326, spatial_index=False),
        nullable=False,
    )
    formatted_address: Mapped[str | None] = mapped_column(Text, nullable=True)
    city: Mapped[str | None] = mapped_column(String(120), nullable=True)
    region: Mapped[str | None] = mapped_column(String(120), nullable=True)
    country_code: Mapped[str | None] = mapped_column(CHAR(2), nullable=True)
    opening_hours: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    external_metadata: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    verification_status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="verified",
        server_default=text("'verified'"),
    )
    verified_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    last_refreshed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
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

    category: Mapped[PlaceCategory | None] = relationship(
        "PlaceCategory",
        back_populates="places",
    )
    saved_by: Mapped[list[UserPlace]] = relationship(
        "UserPlace",
        back_populates="place",
    )
    resolved_mentions: Mapped[list[PlaceMention]] = relationship(
        "PlaceMention",
        back_populates="resolved_place",
    )
    candidate_matches: Mapped[list[PlaceCandidate]] = relationship(
        "PlaceCandidate",
        back_populates="matched_place",
    )

    __table_args__ = (
        UniqueConstraint(
            "provider",
            "provider_place_id",
            name="uq_places_provider_provider_place_id",
        ),
        CheckConstraint(
            "verification_status IN ('verified', 'deprecated')",
            name="ck_places_verification_status",
        ),
        Index("idx_places_location_gist", "location", postgresql_using="gist"),
        Index("ix_places_country_code_city", "country_code", "city"),
        Index("ix_places_category_id", "category_id"),
    )
