from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from geoalchemy2 import Geography
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    desc,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.db.models.place import Place
    from app.db.models.place_mention import PlaceMention


class PlaceCandidate(Base):
    __tablename__ = "place_candidates"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    place_mention_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("place_mentions.id", ondelete="CASCADE"),
        nullable=False,
    )
    matched_place_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("places.id", ondelete="SET NULL"),
        nullable=True,
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_place_id: Mapped[str] = mapped_column(String(128), nullable=False)
    display_name: Mapped[str] = mapped_column(String(500), nullable=False)
    formatted_address: Mapped[str | None] = mapped_column(Text, nullable=True)
    location: Mapped[Any | None] = mapped_column(
        Geography(geometry_type="POINT", srid=4326, spatial_index=False),
        nullable=True,
    )
    match_score: Mapped[Decimal | None] = mapped_column(Numeric(4, 3), nullable=True)
    score_breakdown: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    is_selected: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    raw_payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    mention: Mapped[PlaceMention] = relationship(
        "PlaceMention",
        back_populates="candidates",
    )
    matched_place: Mapped[Place | None] = relationship(
        "Place",
        back_populates="candidate_matches",
    )

    __table_args__ = (
        UniqueConstraint(
            "place_mention_id",
            "provider",
            "provider_place_id",
            name="uq_place_candidates_mention_provider_place_id",
        ),
        CheckConstraint(
            "match_score IS NULL OR (match_score >= 0 AND match_score <= 1)",
            name="ck_place_candidates_match_score",
        ),
        Index(
            "ix_place_candidates_place_mention_id_match_score_desc",
            "place_mention_id",
            desc("match_score"),
        ),
        Index(
            "ix_place_candidates_provider_provider_place_id",
            "provider",
            "provider_place_id",
        ),
        Index(
            "idx_place_candidates_location_gist",
            "location",
            postgresql_using="gist",
        ),
        Index(
            "uq_place_candidates_selected_per_mention",
            "place_mention_id",
            unique=True,
            postgresql_where=text("is_selected = true"),
        ),
    )
