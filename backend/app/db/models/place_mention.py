from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.db.models.extraction_result import ExtractionResult
    from app.db.models.place import Place
    from app.db.models.place_candidate import PlaceCandidate
    from app.db.models.user_place import UserPlace


class PlaceMention(Base):
    __tablename__ = "place_mentions"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    extraction_result_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("extraction_results.id", ondelete="CASCADE"),
        nullable=False,
    )
    raw_name: Mapped[str] = mapped_column(String(255), nullable=False)
    normalized_name: Mapped[str] = mapped_column(String(255), nullable=False)
    category_hint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    location_context: Mapped[str | None] = mapped_column(String(255), nullable=True)
    evidence_snippet: Mapped[str | None] = mapped_column(Text, nullable=True)
    extraction_confidence: Mapped[Decimal | None] = mapped_column(
        Numeric(4, 3),
        nullable=True,
    )
    resolution_status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="unresolved",
        server_default=text("'unresolved'"),
    )
    resolved_place_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("places.id", ondelete="RESTRICT"),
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

    extraction_result: Mapped[ExtractionResult] = relationship(
        "ExtractionResult",
        back_populates="place_mentions",
    )
    resolved_place: Mapped[Place | None] = relationship(
        "Place",
        back_populates="resolved_mentions",
    )
    saved_user_places: Mapped[list[UserPlace]] = relationship(
        "UserPlace",
        back_populates="source_mention",
    )
    candidates: Mapped[list[PlaceCandidate]] = relationship(
        "PlaceCandidate",
        back_populates="mention",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    __table_args__ = (
        CheckConstraint(
            "extraction_confidence IS NULL OR "
            "(extraction_confidence >= 0 AND extraction_confidence <= 1)",
            name="ck_place_mentions_extraction_confidence",
        ),
        CheckConstraint(
            "resolution_status IN ('unresolved', 'needs_review', 'resolved', 'rejected')",
            name="ck_place_mentions_resolution_status",
        ),
        CheckConstraint(
            "(resolution_status = 'resolved' AND resolved_place_id IS NOT NULL) "
            "OR (resolution_status <> 'resolved' AND resolved_place_id IS NULL)",
            name="ck_place_mentions_resolution_invariant",
        ),
        Index("ix_place_mentions_extraction_result_id", "extraction_result_id"),
        Index("ix_place_mentions_resolution_status", "resolution_status"),
        Index("ix_place_mentions_resolved_place_id", "resolved_place_id"),
        Index("ix_place_mentions_normalized_name", "normalized_name"),
    )
