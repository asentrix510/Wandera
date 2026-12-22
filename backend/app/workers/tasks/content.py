from __future__ import annotations

import logging
import uuid

from sqlalchemy import select, update
from sqlalchemy.exc import OperationalError

from app.db.models.content_source import ContentSource
from app.db.session import get_session_local
from app.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


class RetryableProcessingError(Exception):
    """Transient infrastructure error eligible for automatic Celery retry."""


class PermanentProcessingError(Exception):
    """Non-retryable processing error (invalid input or unrecoverable state)."""


@celery_app.task(
    name="wandera.content.process_content_source",
    bind=True,
    max_retries=3,
    default_retry_delay=10,
    autoretry_for=(RetryableProcessingError, OperationalError),
    retry_backoff=True,
    retry_backoff_max=300,
    retry_jitter=True,
)
def process_content_source(self, content_source_id: str) -> dict[str, str]:
    """Infrastructure foundation task for processing a persisted ContentSource.

    Accepts only a ``content_source`` UUID string (never raw content or user ID).
    Actual URL fetching, text extraction, and Groq calls are intentionally deferred
    to subsequent tickets; this task never marks a source as ``extracted``.
    """
    try:
        source_uuid = uuid.UUID(content_source_id)
    except (ValueError, TypeError):
        logger.warning("Ignoring invalid content_source_id format in task payload")
        return {
            "status": "permanent_error",
            "reason": "invalid_content_source_id",
        }

    session_factory = get_session_local()
    db = session_factory()
    try:
        source = db.execute(
            select(ContentSource).where(ContentSource.id == source_uuid)
        ).scalar_one_or_none()
        if source is None:
            logger.info("Content source %s not found; skipping task", source_uuid)
            return {
                "status": "not_found",
                "content_source_id": str(source_uuid),
            }

        # Atomic conditional claim prevents two concurrent workers from
        # processing the same pending content source simultaneously.
        claim_result = db.execute(
            update(ContentSource)
            .where(
                ContentSource.id == source_uuid,
                ContentSource.status == "pending",
            )
            .values(status="processing")
        )
        if claim_result.rowcount == 0:
            db.rollback()
            return {
                "status": "skipped",
                "reason": "already_claimed_or_not_pending",
                "content_source_id": str(source_uuid),
            }
        db.commit()

        # Processing pipeline (URL fetch / extraction / Groq) is not implemented yet.
        # Revert to 'pending' so we never falsely report a source as 'extracted'.
        db.execute(
            update(ContentSource)
            .where(
                ContentSource.id == source_uuid,
                ContentSource.status == "processing",
            )
            .values(status="pending")
        )
        db.commit()

        return {
            "status": "deferred",
            "reason": "processing_pipeline_not_implemented",
            "content_source_id": str(source_uuid),
        }
    except OperationalError:
        db.rollback()
        raise
    except RetryableProcessingError:
        db.rollback()
        raise
    finally:
        db.close()
