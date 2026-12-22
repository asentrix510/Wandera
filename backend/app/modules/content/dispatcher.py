from __future__ import annotations

import logging
import uuid

from kombu.exceptions import KombuError

from app.workers.tasks.content import process_content_source

logger = logging.getLogger(__name__)


def enqueue_content_source_processing(source_id: uuid.UUID) -> bool:
    """Publish a background processing task for an already-committed source.

    Returns ``True`` when the broker accepts the task, or ``False`` if Redis is
    unavailable so the caller keeps the committed PostgreSQL row intact.
    """
    try:
        process_content_source.delay(str(source_id))
    except (KombuError, OSError):
        logger.warning(
            "Failed to enqueue process_content_source for %s; source remains pending",
            source_id,
        )
        return False
    return True
