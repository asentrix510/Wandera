from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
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
    from app.db.models.extraction_result import ExtractionResult
    from app.db.models.user import User


class ContentSource(Base):
    __tablename__ = "content_sources"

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
    source_type: Mapped[str] = mapped_column(String(24), nullable=False)
    title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    raw_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    storage_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="pending",
        server_default=text("'pending'"),
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_: Mapped[dict[str, Any]] = mapped_column(
        "metadata",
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
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    user: Mapped[User] = relationship(
        "User",
        back_populates="content_sources",
    )
    extraction_results: Mapped[list[ExtractionResult]] = relationship(
        "ExtractionResult",
        back_populates="content_source",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "idempotency_key",
            name="uq_content_sources_user_id_idempotency_key",
        ),
        CheckConstraint(
            "source_type IN ('text', 'url', 'file')",
            name="ck_content_sources_source_type",
        ),
        CheckConstraint(
            "status IN ('pending', 'processing', 'extracted', 'failed')",
            name="ck_content_sources_status",
        ),
        CheckConstraint(
            "(source_type = 'text' AND raw_text IS NOT NULL AND btrim(raw_text) <> '' "
            "AND source_url IS NULL AND storage_key IS NULL) "
            "OR (source_type = 'url' AND source_url IS NOT NULL AND btrim(source_url) <> '' "
            "AND storage_key IS NULL) "
            "OR (source_type = 'file' AND storage_key IS NOT NULL AND btrim(storage_key) <> '' "
            "AND source_url IS NULL)",
            name="ck_content_sources_payload_integrity",
        ),
        Index(
            "ix_content_sources_user_id_created_at_desc",
            "user_id",
            desc("created_at"),
        ),
        Index("ix_content_sources_status", "status"),
    )
