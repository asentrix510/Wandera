from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models.content_source import ContentSource
from app.modules.content.schemas import ContentSourceCreate


def create_content_source(
    db: Session,
    *,
    user_id: uuid.UUID,
    idempotency_key: str,
    payload: ContentSourceCreate,
) -> tuple[ContentSource, bool]:
    """Create a pending content source safely under concurrent idempotency keys.

    Returns a tuple of ``(content_source, created)`` where ``created`` is False
    when an existing record for the same ``(user_id, idempotency_key)`` is returned.
    """
    source = ContentSource(
        user_id=user_id,
        source_type=payload.source_type,
        title=payload.title,
        raw_text=payload.raw_text,
        source_url=payload.source_url,
        idempotency_key=idempotency_key,
        status="pending",
        metadata_={},
    )
    db.add(source)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.execute(
            select(ContentSource).where(
                ContentSource.user_id == user_id,
                ContentSource.idempotency_key == idempotency_key,
            )
        ).scalar_one_or_none()
        if existing is not None:
            return existing, False
        raise

    db.refresh(source)
    return source, True


def list_content_sources(
    db: Session,
    *,
    user_id: uuid.UUID,
    limit: int,
    offset: int,
) -> tuple[list[ContentSource], int]:
    """Return a user's content sources ordered newest-first with total count."""
    total_stmt = (
        select(func.count())
        .select_from(ContentSource)
        .where(ContentSource.user_id == user_id)
    )
    total = int(db.execute(total_stmt).scalar_one())

    items_stmt = (
        select(ContentSource)
        .where(ContentSource.user_id == user_id)
        .order_by(ContentSource.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    items = list(db.execute(items_stmt).scalars().all())
    return items, total


def get_content_source(
    db: Session,
    *,
    user_id: uuid.UUID,
    source_id: uuid.UUID,
) -> ContentSource | None:
    """Return a single content source scoped strictly to the owning user."""
    stmt = select(ContentSource).where(
        ContentSource.id == source_id,
        ContentSource.user_id == user_id,
    )
    return db.execute(stmt).scalar_one_or_none()
