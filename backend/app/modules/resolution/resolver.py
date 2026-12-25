from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal

from geoalchemy2.elements import WKTElement
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.models.place import Place
from app.db.models.place_candidate import PlaceCandidate
from app.db.models.place_mention import PlaceMention
from app.modules.resolution.ranker import (
    CandidateRankingInput,
    MentionRankingInput,
    ResolutionDecision,
    decide_resolution,
    rank_candidates,
)


@dataclass(frozen=True)
class ResolutionOutcome:
    mention_id: uuid.UUID
    status: str  # "resolved" | "needs_review" | "unresolved" | "skipped"
    reason: str
    resolved_place_id: uuid.UUID | None
    top_score: float | None
    margin: float | None


def _get_or_create_canonical_place(
    db: Session,
    candidate: PlaceCandidate,
) -> Place:
    """Reuse an existing canonical Place by provider identity or create a new one."""
    existing = db.execute(
        select(Place).where(
            Place.provider == candidate.provider,
            Place.provider_place_id == candidate.provider_place_id,
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing

    payload = candidate.raw_payload if isinstance(candidate.raw_payload, dict) else {}
    address = payload.get("address") if isinstance(payload.get("address"), dict) else {}

    city = address.get("city") or address.get("town") or address.get("village")
    region = address.get("state") or address.get("region")
    country_code_raw = address.get("country_code")
    country_code = (
        country_code_raw.strip().upper()[:2]
        if isinstance(country_code_raw, str) and len(country_code_raw.strip()) >= 2
        else None
    )

    lat = payload.get("lat")
    lon = payload.get("lon")
    location = (
        WKTElement(f"POINT({lon} {lat})", srid=4326)
        if isinstance(lat, (int, float)) and isinstance(lon, (int, float))
        else candidate.location
    )

    place = Place(
        provider=candidate.provider,
        provider_place_id=candidate.provider_place_id,
        name=candidate.display_name.split(",", 1)[0].strip()[:255] or candidate.display_name[:255],
        category_id=None,
        location=location,
        formatted_address=candidate.formatted_address or candidate.display_name,
        city=str(city).strip()[:120] if isinstance(city, str) and city.strip() else None,
        region=str(region).strip()[:120] if isinstance(region, str) and region.strip() else None,
        country_code=country_code,
        opening_hours=None,
        external_metadata={
            "category": payload.get("category"),
            "type": payload.get("type"),
            "address": address,
        },
        verification_status="verified",
        verified_at=datetime.now(timezone.utc),
    )

    # Savepoint protects the outer transaction on concurrent provider-key inserts.
    try:
        with db.begin_nested():
            db.add(place)
            db.flush()
        return place
    except IntegrityError:
        existing_after_conflict = db.execute(
            select(Place).where(
                Place.provider == candidate.provider,
                Place.provider_place_id == candidate.provider_place_id,
            )
        ).scalar_one()
        return existing_after_conflict


def rank_and_resolve_mention(
    db: Session,
    *,
    mention_id: uuid.UUID,
    mention_input: MentionRankingInput,
    min_confidence: float | None = None,
    min_margin: float | None = None,
    weights: dict[str, float] | None = None,
) -> ResolutionOutcome:
    """Rank candidates and resolve or flag a single mention atomically."""
    threshold = (
        settings.resolution_min_confidence
        if min_confidence is None
        else min_confidence
    )
    margin_threshold = (
        settings.resolution_min_margin if min_margin is None else min_margin
    )

    mention = db.execute(
        select(PlaceMention).where(PlaceMention.id == mention_id)
    ).scalar_one_or_none()
    if mention is None:
        return ResolutionOutcome(
            mention_id=mention_id,
            status="skipped",
            reason="mention_not_found",
            resolved_place_id=None,
            top_score=None,
            margin=None,
        )

    if mention.resolution_status == "resolved" and mention.resolved_place_id is not None:
        return ResolutionOutcome(
            mention_id=mention_id,
            status="skipped",
            reason="already_resolved",
            resolved_place_id=mention.resolved_place_id,
            top_score=None,
            margin=None,
        )

    if mention.resolution_status == "rejected":
        return ResolutionOutcome(
            mention_id=mention_id,
            status="skipped",
            reason="mention_rejected",
            resolved_place_id=None,
            top_score=None,
            margin=None,
        )

    candidates = list(
        db.execute(
            select(PlaceCandidate).where(PlaceCandidate.place_mention_id == mention_id)
        ).scalars().all()
    )

    ranking_inputs = [
        CandidateRankingInput(
            candidate_id=c.id,
            display_name=c.display_name,
            raw_payload=c.raw_payload if isinstance(c.raw_payload, dict) else {},
            has_coordinates=c.location is not None,
        )
        for c in candidates
    ]

    ranked = rank_candidates(mention_input, ranking_inputs, weights=weights)
    ranked_by_id = {r.candidate_id: r for r in ranked}

    for candidate in candidates:
        r = ranked_by_id[candidate.id]
        candidate.match_score = Decimal(str(r.score))
        candidate.score_breakdown = r.score_breakdown
        candidate.is_selected = False

    decision: ResolutionDecision = decide_resolution(
        ranked,
        min_confidence=threshold,
        min_margin=margin_threshold,
    )

    resolved_place_id: uuid.UUID | None = None
    if decision.status == "resolved" and decision.selected_candidate_id is not None:
        selected = next(c for c in candidates if c.id == decision.selected_candidate_id)
        canonical_place = _get_or_create_canonical_place(db, selected)
        selected.matched_place_id = canonical_place.id
        selected.is_selected = True
        mention.resolved_place_id = canonical_place.id
        mention.resolution_status = "resolved"
        resolved_place_id = canonical_place.id
    elif decision.status == "needs_review":
        mention.resolved_place_id = None
        mention.resolution_status = "needs_review"
    else:
        mention.resolved_place_id = None
        mention.resolution_status = "unresolved"

    db.commit()
    return ResolutionOutcome(
        mention_id=mention_id,
        status=decision.status,
        reason=decision.reason,
        resolved_place_id=resolved_place_id,
        top_score=decision.top_score,
        margin=decision.margin,
    )
