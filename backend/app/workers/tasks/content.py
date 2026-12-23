from __future__ import annotations

import logging
import time
import uuid

from sqlalchemy import select, update
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.db.models.content_source import ContentSource
from app.db.models.extraction_result import ExtractionResult
from app.db.session import get_session_local
from app.modules.content.browser_fallback import (
    PermanentBrowserError,
    RetryableBrowserError,
    fetch_rendered_html,
)
from app.modules.content.extractor import (
    ExtractedContent,
    extract_article_content,
    normalize_text,
)
from app.modules.content.retriever import (
    PermanentRetrievalError,
    RetryableRetrievalError,
    fetch_html,
)
from app.modules.extraction.groq_client import GroqRateLimitError, GroqTransientError
from app.modules.extraction.service import (
    extract_places_from_text,
    has_valid_groq_extraction,
    persist_groq_extraction,
)
from app.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


class RetryableProcessingError(Exception):
    """Transient infrastructure error eligible for automatic Celery retry."""


class PermanentProcessingError(Exception):
    """Non-retryable processing error (invalid input or unrecoverable state)."""


def _has_valid_extraction(db: Session, source_id: uuid.UUID) -> bool:
    existing = db.execute(
        select(ExtractionResult.id).where(
            ExtractionResult.content_source_id == source_id,
            ExtractionResult.status == "valid",
        )
    ).scalar_one_or_none()
    return existing is not None


def _record_extraction_failure(
    db: Session,
    *,
    source_id: uuid.UUID,
    provider: str,
    status: str,
    error_message: str,
    latency_ms: int,
) -> None:
    """Persist a permanent extraction/retrieval failure without overwriting success."""
    if _has_valid_extraction(db, source_id):
        db.rollback()
        return

    db.add(
        ExtractionResult(
            content_source_id=source_id,
            provider=provider,
            model_name="html-extractor-v1",
            prompt_version="n/a",
            status=status,
            raw_response=None,
            validation_errors=[error_message],
            latency_ms=max(0, latency_ms),
            token_usage={},
        )
    )
    db.execute(
        update(ContentSource)
        .where(
            ContentSource.id == source_id,
            ContentSource.status == "processing",
        )
        .values(status="failed", error_message=error_message[:500])
    )
    db.commit()


def _persist_extracted_success(
    db: Session,
    *,
    source: ContentSource,
    extracted: ExtractedContent,
    provider: str,
    retrieval_method: str,
    final_url: str | None,
    latency_ms: int,
) -> None:
    """Persist extracted text + safe metadata (no raw HTML) and mark extracted."""
    metadata_snapshot = {
        **(source.metadata_ or {}),
        "retrieval_method": retrieval_method,
        "final_url": final_url,
        "canonical_url": extracted.canonical_url,
        "author": extracted.author,
        "published_date": extracted.published_date,
        "language": extracted.language,
        "word_count": extracted.word_count,
        "char_count": extracted.char_count,
    }

    if not _has_valid_extraction(db, source.id):
        db.add(
            ExtractionResult(
                content_source_id=source.id,
                provider=provider,
                model_name="html-extractor-v1",
                prompt_version="n/a",
                status="valid",
                raw_response={
                    "title": extracted.title,
                    "canonical_url": extracted.canonical_url,
                    "author": extracted.author,
                    "published_date": extracted.published_date,
                    "language": extracted.language,
                    "word_count": extracted.word_count,
                    "char_count": extracted.char_count,
                    "retrieval_method": retrieval_method,
                },
                validation_errors=[],
                latency_ms=max(0, latency_ms),
                token_usage={},
            )
        )

    values: dict[str, object] = {
        "raw_text": extracted.text,
        "metadata_": metadata_snapshot,
        "status": "extracted",
        "error_message": None,
    }
    if not source.title and extracted.title:
        values["title"] = extracted.title[:255]

    db.execute(
        update(ContentSource)
        .where(
            ContentSource.id == source.id,
            ContentSource.status == "processing",
        )
        .values(**values)
    )
    db.commit()


def _revert_to_pending(db: Session, source_id: uuid.UUID) -> None:
    db.rollback()
    db.execute(
        update(ContentSource)
        .where(
            ContentSource.id == source_id,
            ContentSource.status == "processing",
        )
        .values(status="pending")
    )
    db.commit()


def _run_groq_extraction_stage(
    source_uuid: uuid.UUID,
    extracted_text: str,
) -> dict[str, str]:
    """Run Groq place extraction outside any open DB transaction and persist."""
    session_factory = get_session_local()

    # Check idempotency in a short read session, then close before calling Groq.
    db_check = session_factory()
    try:
        if has_valid_groq_extraction(db_check, source_uuid):
            return {
                "status": "skipped",
                "reason": "already_extracted_by_groq",
                "content_source_id": str(source_uuid),
            }
    finally:
        db_check.close()

    # External LLM call runs with NO open database session or transaction.
    outcome = extract_places_from_text(extracted_text)

    # Persist outcome in a fresh short-lived session.
    db_write = session_factory()
    try:
        persist_groq_extraction(db_write, source_id=source_uuid, outcome=outcome)
    except SQLAlchemyError:
        db_write.rollback()
        raise RetryableProcessingError("Failed to persist place extraction") from None
    finally:
        db_write.close()

    mention_count = len(outcome.response.mentions) if outcome.response else 0
    return {
        "status": outcome.status,
        "mention_count": str(mention_count),
        "content_source_id": str(source_uuid),
    }


@celery_app.task(
    name="wandera.content.process_content_source",
    bind=True,
    max_retries=3,
    default_retry_delay=10,
    autoretry_for=(
        RetryableProcessingError,
        RetryableRetrievalError,
        RetryableBrowserError,
        GroqRateLimitError,
        GroqTransientError,
        OperationalError,
    ),
    retry_backoff=True,
    retry_backoff_max=300,
    retry_jitter=True,
)
def process_content_source(self, content_source_id: str) -> dict[str, str]:
    """Retrieve, extract text, and run Groq place extraction for a ContentSource.

    Accepts only a ``content_source`` UUID string (never raw content or user ID).
    Closes database sessions before calling Groq so no transaction stays open
    during external LLM inference.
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
    started = time.monotonic()
    extracted_text: str | None = None
    retrieval_method = "direct_text"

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

        # Atomic conditional claim prevents concurrent duplicate processing
        # and never overwrites an already-extracted source.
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

        if source.source_type == "file":
            _revert_to_pending(db, source_uuid)
            return {
                "status": "deferred",
                "reason": "file_processing_not_implemented",
                "content_source_id": str(source_uuid),
            }

        if source.source_type == "text":
            cleaned = normalize_text(source.raw_text or "")
            if not cleaned:
                _record_extraction_failure(
                    db,
                    source_id=source_uuid,
                    provider="local-text",
                    status="invalid",
                    error_message="Submitted text content is empty after normalization",
                    latency_ms=int((time.monotonic() - started) * 1000),
                )
                return {
                    "status": "failed",
                    "reason": "empty_text",
                    "content_source_id": str(source_uuid),
                }

            extracted = ExtractedContent(
                text=cleaned,
                title=source.title,
                canonical_url=None,
                author=None,
                published_date=None,
                language=None,
                word_count=len(cleaned.split()),
                char_count=len(cleaned),
                is_meaningful=True,
                needs_js_fallback=False,
            )
            _persist_extracted_success(
                db,
                source=source,
                extracted=extracted,
                provider="local-text",
                retrieval_method="direct_text",
                final_url=None,
                latency_ms=int((time.monotonic() - started) * 1000),
            )
            extracted_text = cleaned
            retrieval_method = "direct_text"

        else:
            # source_type == "url": HTTPX + Trafilatura primary path
            if not source.source_url:
                _record_extraction_failure(
                    db,
                    source_id=source_uuid,
                    provider="httpx+trafilatura",
                    status="failed",
                    error_message="Content source is missing source_url",
                    latency_ms=int((time.monotonic() - started) * 1000),
                )
                return {
                    "status": "failed",
                    "reason": "missing_url",
                    "content_source_id": str(source_uuid),
                }

            page = fetch_html(source.source_url)
            extracted = extract_article_content(page.html, source_url=page.final_url)
            provider = "trafilatura"
            retrieval_method = "httpx"
            final_url = page.final_url

            # Selective Playwright fallback only when content is insufficient AND JS is indicated.
            if not extracted.is_meaningful and extracted.needs_js_fallback:
                rendered_page = fetch_rendered_html(page.final_url)
                extracted = extract_article_content(
                    rendered_page.html,
                    source_url=rendered_page.final_url,
                )
                provider = "playwright+trafilatura"
                retrieval_method = "playwright"
                final_url = rendered_page.final_url

            latency_ms = int((time.monotonic() - started) * 1000)

            if not extracted.is_meaningful:
                _record_extraction_failure(
                    db,
                    source_id=source_uuid,
                    provider=provider,
                    status="invalid",
                    error_message="Extracted article content is empty or too short",
                    latency_ms=latency_ms,
                )
                return {
                    "status": "failed",
                    "reason": "unusable_content",
                    "content_source_id": str(source_uuid),
                }

            _persist_extracted_success(
                db,
                source=source,
                extracted=extracted,
                provider=provider,
                retrieval_method=retrieval_method,
                final_url=final_url,
                latency_ms=latency_ms,
            )
            extracted_text = extracted.text

    except (PermanentRetrievalError, PermanentBrowserError) as exc:
        _record_extraction_failure(
            db,
            source_id=source_uuid,
            provider="httpx" if isinstance(exc, PermanentRetrievalError) else "playwright",
            status="failed",
            error_message=str(exc),
            latency_ms=int((time.monotonic() - started) * 1000),
        )
        return {
            "status": "failed",
            "reason": "permanent_retrieval_error",
            "content_source_id": str(source_uuid),
        }
    except (
        RetryableProcessingError,
        RetryableRetrievalError,
        RetryableBrowserError,
        OperationalError,
    ):
        _revert_to_pending(db, source_uuid)
        raise
    except SQLAlchemyError:
        _revert_to_pending(db, source_uuid)
        raise RetryableProcessingError("Database persistence error") from None
    finally:
        db.close()

    # Stage 2: Groq place extraction runs only after text extraction committed
    # and session #1 is closed.
    if extracted_text:
        groq_result = _run_groq_extraction_stage(source_uuid, extracted_text)
        return {
            "status": "extracted",
            "retrieval_method": retrieval_method,
            "place_extraction_status": groq_result["status"],
            "content_source_id": str(source_uuid),
        }

    return {
        "status": "extracted",
        "retrieval_method": retrieval_method,
        "content_source_id": str(source_uuid),
    }
