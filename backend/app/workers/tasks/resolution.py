from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.exc import OperationalError, SQLAlchemyError

from app.db.models.extraction_result import ExtractionResult
from app.db.models.place_mention import PlaceMention
from app.db.session import get_session_local
from app.modules.resolution.provider import (
    CandidateProvider,
    NominatimProvider,
    ProviderPermanentError,
    ProviderTransientError,
)
from app.modules.resolution.ranker import MentionRankingInput
from app.modules.resolution.resolver import rank_and_resolve_mention
from app.modules.resolution.service import (
    _extract_mention_context_map,
    _extract_mention_validation_map,
    is_mention_eligible_for_candidates,
    persist_candidates,
    search_candidates_for_mention,
)
from app.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _EligibleMentionJob:
    mention_id: uuid.UUID
    raw_name: str
    city: str | None
    region: str | None
    country: str | None
    category_hint: str | None = None


def _load_eligible_mentions(
    extraction_result_id: uuid.UUID,
) -> list[_EligibleMentionJob] | None:
    session_factory = get_session_local()
    db = session_factory()
    try:
        ext_result = db.execute(
            select(ExtractionResult).where(ExtractionResult.id == extraction_result_id)
        ).scalar_one_or_none()
        if ext_result is None or ext_result.status != "valid":
            return None

        validation_map = _extract_mention_validation_map(ext_result)
        context_map = _extract_mention_context_map(ext_result)

        mentions = db.execute(
            select(PlaceMention).where(
                PlaceMention.extraction_result_id == extraction_result_id
            )
        ).scalars().all()

        jobs: list[_EligibleMentionJob] = []
        for mention in mentions:
            val_entry = validation_map.get(mention.normalized_name)
            if not is_mention_eligible_for_candidates(mention, val_entry):
                continue
            ctx = context_map.get(mention.normalized_name, {})
            jobs.append(
                _EligibleMentionJob(
                    mention_id=mention.id,
                    raw_name=mention.raw_name,
                    city=ctx.get("city"),
                    region=ctx.get("region"),
                    country=ctx.get("country"),
                    category_hint=mention.category_hint,
                )
            )
        return jobs
    finally:
        db.close()


@celery_app.task(
    name="wandera.resolution.generate_place_candidates",
    bind=True,
    max_retries=3,
    default_retry_delay=15,
    autoretry_for=(ProviderTransientError, OperationalError),
    retry_backoff=True,
    retry_backoff_max=300,
    retry_jitter=True,
)
def generate_place_candidates(
    self,
    extraction_result_id: str,
    limit_per_mention: int = 5,
) -> dict[str, int | str]:
    """Generate unranked OSM/Nominatim candidates for validated unresolved mentions.

    Never ranks candidates, never creates canonical ``places`` rows, and never
    changes ``place_mentions.resolution_status``.
    """
    try:
        ext_uuid = uuid.UUID(extraction_result_id)
    except (ValueError, TypeError):
        logger.warning("Ignoring invalid extraction_result_id in candidate task")
        return {"status": "permanent_error", "reason": "invalid_extraction_result_id"}

    jobs = _load_eligible_mentions(ext_uuid)
    if jobs is None:
        return {
            "status": "not_found_or_invalid",
            "extraction_result_id": str(ext_uuid),
        }

    provider: CandidateProvider = NominatimProvider()
    session_factory = get_session_local()

    inserted_total = 0
    processed_mentions = 0
    transient_errors = 0
    permanent_errors = 0

    for job in jobs:
        try:
            # Pure HTTP call — zero open DB sessions/transactions.
            candidates = search_candidates_for_mention(
                job.raw_name,
                city=job.city,
                region=job.region,
                country=job.country,
                provider=provider,
                limit=limit_per_mention,
            )
        except ProviderTransientError:
            transient_errors += 1
            logger.warning(
                "Transient provider failure while generating candidates for mention %s",
                job.mention_id,
            )
            continue
        except ProviderPermanentError:
            permanent_errors += 1
            logger.warning(
                "Permanent provider failure while generating candidates for mention %s",
                job.mention_id,
            )
            continue

        db = session_factory()
        try:
            inserted_total += persist_candidates(
                db,
                mention_id=job.mention_id,
                candidates=candidates,
            )
            processed_mentions += 1
        except SQLAlchemyError:
            db.rollback()
            transient_errors += 1
        finally:
            db.close()

    # Retry only when nothing succeeded and transient errors occurred.
    if processed_mentions == 0 and transient_errors > 0:
        raise ProviderTransientError("All candidate lookups failed transiently")

    return {
        "status": "completed",
        "extraction_result_id": str(ext_uuid),
        "eligible_mentions": len(jobs),
        "processed_mentions": processed_mentions,
        "candidates_inserted": inserted_total,
        "transient_errors": transient_errors,
        "permanent_errors": permanent_errors,
    }


@celery_app.task(
    name="wandera.resolution.rank_and_resolve_mentions",
    bind=True,
    max_retries=2,
    default_retry_delay=10,
    autoretry_for=(OperationalError,),
    retry_backoff=True,
    retry_jitter=True,
)
def rank_and_resolve_mentions(
    self,
    extraction_result_id: str,
) -> dict[str, int | str]:
    """Deterministically rank candidates and resolve or flag mentions.

    Never makes external Nominatim or Groq calls.
    """
    try:
        ext_uuid = uuid.UUID(extraction_result_id)
    except (ValueError, TypeError):
        logger.warning("Ignoring invalid extraction_result_id in ranking task")
        return {"status": "permanent_error", "reason": "invalid_extraction_result_id"}

    jobs = _load_eligible_mentions(ext_uuid)
    if jobs is None:
        return {
            "status": "not_found_or_invalid",
            "extraction_result_id": str(ext_uuid),
        }

    session_factory = get_session_local()
    resolved_count = 0
    needs_review_count = 0
    unresolved_count = 0
    skipped_count = 0
    error_count = 0

    for job in jobs:
        db = session_factory()
        try:
            outcome = rank_and_resolve_mention(
                db,
                mention_id=job.mention_id,
                mention_input=MentionRankingInput(
                    raw_name=job.raw_name,
                    place_type=job.category_hint,
                    city=job.city,
                    region=job.region,
                    country=job.country,
                ),
            )
            if outcome.status == "resolved":
                resolved_count += 1
            elif outcome.status == "needs_review":
                needs_review_count += 1
            elif outcome.status == "unresolved":
                unresolved_count += 1
            else:
                skipped_count += 1
        except SQLAlchemyError:
            db.rollback()
            error_count += 1
        finally:
            db.close()

    return {
        "status": "completed",
        "extraction_result_id": str(ext_uuid),
        "resolved": resolved_count,
        "needs_review": needs_review_count,
        "unresolved": unresolved_count,
        "skipped": skipped_count,
        "errors": error_count,
    }
