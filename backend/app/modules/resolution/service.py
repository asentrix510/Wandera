from __future__ import annotations

import uuid
from typing import Any

from geoalchemy2.elements import WKTElement
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models.extraction_result import ExtractionResult
from app.db.models.place_candidate import PlaceCandidate
from app.db.models.place_mention import PlaceMention
from app.modules.resolution.provider import CandidateProvider, NominatimProvider, RawCandidate
from app.modules.resolution.query_builder import build_search_query


def _extract_mention_validation_map(
    extraction_result: ExtractionResult,
) -> dict[str, dict[str, Any]]:
    """Map normalized mention name -> validation report entry if present."""
    raw = extraction_result.raw_response
    if not isinstance(raw, dict):
        return {}
    validation = raw.get("_validation")
    if not isinstance(validation, dict):
        return {}
    reports = validation.get("reports")
    if not isinstance(reports, list):
        return {}

    mapping: dict[str, dict[str, Any]] = {}
    for entry in reports:
        if isinstance(entry, dict) and isinstance(entry.get("normalized_name"), str):
            mapping.setdefault(entry["normalized_name"], entry)
    return mapping


def _extract_mention_context_map(
    extraction_result: ExtractionResult,
) -> dict[str, dict[str, str | None]]:
    """Map normalized mention name -> structured (city, region, country) clues."""
    raw = extraction_result.raw_response
    if not isinstance(raw, dict):
        return {}
    mentions = raw.get("mentions")
    if not isinstance(mentions, list):
        return {}

    mapping: dict[str, dict[str, str | None]] = {}
    for item in mentions:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            continue
        norm_name = " ".join(item["name"].split()).strip().lower()
        mapping.setdefault(
            norm_name,
            {
                "city": item.get("city") if isinstance(item.get("city"), str) else None,
                "region": item.get("region") if isinstance(item.get("region"), str) else None,
                "country": item.get("country") if isinstance(item.get("country"), str) else None,
            },
        )
    return mapping


def is_mention_eligible_for_candidates(
    mention: PlaceMention,
    validation_entry: dict[str, Any] | None,
) -> bool:
    """Only validated, geographically unresolved mentions are eligible."""
    if mention.resolution_status != "unresolved" or mention.resolved_place_id is not None:
        return False
    if validation_entry is not None and validation_entry.get("status") != "valid":
        return False
    return True


def search_candidates_for_mention(
    raw_name: str,
    *,
    city: str | None = None,
    region: str | None = None,
    country: str | None = None,
    provider: CandidateProvider | None = None,
    limit: int = 5,
) -> list[RawCandidate]:
    """Query the candidate provider with no open database transaction."""
    query = build_search_query(raw_name, city=city, region=region, country=country)
    if query is None:
        return []
    active_provider = provider or NominatimProvider()
    return active_provider.search(query, limit=limit)


def persist_candidates(
    db: Session,
    *,
    mention_id: uuid.UUID,
    candidates: list[RawCandidate],
) -> int:
    """Persist deduplicated candidates without ranking or resolving the mention.

    Returns the number of newly inserted ``place_candidates`` rows.
    Never creates canonical ``places`` records or sets ``match_score``.
    """
    if not candidates:
        return 0

    existing_keys = {
        (row[0], row[1])
        for row in db.execute(
            select(PlaceCandidate.provider, PlaceCandidate.provider_place_id).where(
                PlaceCandidate.place_mention_id == mention_id
            )
        ).all()
    }

    inserted = 0
    seen_in_batch: set[tuple[str, str]] = set()

    for candidate in candidates:
        key = (candidate.provider, candidate.provider_place_id)
        if key in existing_keys or key in seen_in_batch:
            continue
        seen_in_batch.add(key)

        location_value = (
            WKTElement(
                f"POINT({candidate.longitude} {candidate.latitude})",
                srid=4326,
            )
            if candidate.latitude is not None and candidate.longitude is not None
            else None
        )

        db.add(
            PlaceCandidate(
                place_mention_id=mention_id,
                matched_place_id=None,
                provider=candidate.provider[:32],
                provider_place_id=candidate.provider_place_id[:128],
                display_name=candidate.display_name[:500],
                formatted_address=candidate.formatted_address,
                location=location_value,
                match_score=None,
                score_breakdown={},
                is_selected=False,
                raw_payload=candidate.raw_payload,
            )
        )
        inserted += 1

    if inserted == 0:
        return 0

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return 0

    return inserted
