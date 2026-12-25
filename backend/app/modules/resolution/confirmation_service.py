from __future__ import annotations

import math
import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models.content_source import ContentSource
from app.db.models.extraction_result import ExtractionResult
from app.db.models.place_candidate import PlaceCandidate
from app.db.models.place_mention import PlaceMention
from app.modules.resolution.resolver import _get_or_create_canonical_place
from app.modules.resolution.schemas import (
    CandidateDetailResponse,
    PlaceMentionReviewResponse,
    ResolutionActionResponse,
)
from app.modules.resolution.service import (
    _extract_mention_context_map,
    _extract_mention_validation_map,
)


class MentionNotFoundError(Exception):
    """Raised when a mention does not exist or is not owned by the caller."""


class CandidateNotFoundError(Exception):
    """Raised when a candidate does not exist or does not belong to the mention."""


class InvalidCandidateDataError(Exception):
    """Raised when a candidate lacks valid coordinates required for canonical place."""


class ResolutionConflictError(Exception):
    """Raised when a confirmation/rejection conflicts with an existing decision."""


def _parse_lat_lon(candidate: PlaceCandidate) -> tuple[float | None, float | None]:
    payload = candidate.raw_payload if isinstance(candidate.raw_payload, dict) else {}
    lat_raw = payload.get("lat")
    lon_raw = payload.get("lon")
    try:
        lat = float(lat_raw) if lat_raw is not None and not isinstance(lat_raw, bool) else None
        lon = float(lon_raw) if lon_raw is not None and not isinstance(lon_raw, bool) else None
    except (ValueError, TypeError):
        return None, None

    if lat is None or lon is None:
        return None, None
    if math.isnan(lat) or math.isnan(lon) or math.isinf(lat) or math.isinf(lon):
        return None, None
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return None, None
    return lat, lon


def _serialize_candidate(candidate: PlaceCandidate) -> CandidateDetailResponse:
    payload = candidate.raw_payload if isinstance(candidate.raw_payload, dict) else {}
    lat, lon = _parse_lat_lon(candidate)
    category = payload.get("category")
    osm_type = payload.get("type")
    return CandidateDetailResponse(
        id=candidate.id,
        provider=candidate.provider,
        provider_place_id=candidate.provider_place_id,
        display_name=candidate.display_name,
        formatted_address=candidate.formatted_address,
        latitude=lat,
        longitude=lon,
        category=str(category) if isinstance(category, str) else None,
        osm_type=str(osm_type) if isinstance(osm_type, str) else None,
        match_score=float(candidate.match_score) if candidate.match_score is not None else None,
        score_breakdown=candidate.score_breakdown if isinstance(candidate.score_breakdown, dict) else {},
        is_selected=candidate.is_selected,
        matched_place_id=candidate.matched_place_id,
    )


def _serialize_mention(
    mention: PlaceMention,
    ext_result: ExtractionResult,
    candidates: list[PlaceCandidate],
) -> PlaceMentionReviewResponse:
    context_map = _extract_mention_context_map(ext_result)
    validation_map = _extract_mention_validation_map(ext_result)
    ctx: dict[str, Any] = context_map.get(mention.normalized_name, {})
    val_entry = validation_map.get(mention.normalized_name)

    sorted_candidates = sorted(
        candidates,
        key=lambda c: (
            c.match_score is None,
            -(float(c.match_score) if c.match_score is not None else 0.0),
            str(c.id),
        ),
    )

    return PlaceMentionReviewResponse(
        id=mention.id,
        raw_name=mention.raw_name,
        category_hint=mention.category_hint,
        city=ctx.get("city"),
        region=ctx.get("region"),
        country=ctx.get("country"),
        evidence_snippet=mention.evidence_snippet,
        content_source_id=ext_result.content_source_id,
        extraction_result_id=ext_result.id,
        validation_status=val_entry.get("status") if isinstance(val_entry, dict) else None,
        resolution_status=mention.resolution_status,
        resolved_place_id=mention.resolved_place_id,
        candidates=[_serialize_candidate(c) for c in sorted_candidates],
        created_at=mention.created_at,
        updated_at=mention.updated_at,
    )


def list_pending_mentions(
    db: Session,
    *,
    user_id: uuid.UUID,
    limit: int,
    offset: int,
) -> tuple[list[PlaceMentionReviewResponse], int]:
    """Return user-scoped mentions in ``needs_review`` status with ranked candidates."""
    total_stmt = (
        select(func.count())
        .select_from(PlaceMention)
        .join(ExtractionResult, PlaceMention.extraction_result_id == ExtractionResult.id)
        .join(ContentSource, ExtractionResult.content_source_id == ContentSource.id)
        .where(
            ContentSource.user_id == user_id,
            PlaceMention.resolution_status == "needs_review",
        )
    )
    total = int(db.execute(total_stmt).scalar_one())

    rows_stmt = (
        select(PlaceMention, ExtractionResult)
        .join(ExtractionResult, PlaceMention.extraction_result_id == ExtractionResult.id)
        .join(ContentSource, ExtractionResult.content_source_id == ContentSource.id)
        .where(
            ContentSource.user_id == user_id,
            PlaceMention.resolution_status == "needs_review",
        )
        .order_by(PlaceMention.created_at.desc(), PlaceMention.id.asc())
        .limit(limit)
        .offset(offset)
    )
    rows = list(db.execute(rows_stmt).all())
    if not rows:
        return [], total

    mention_ids = [mention.id for mention, _ in rows]
    candidates = list(
        db.execute(
            select(PlaceCandidate).where(PlaceCandidate.place_mention_id.in_(mention_ids))
        ).scalars().all()
    )
    cands_by_mention: dict[uuid.UUID, list[PlaceCandidate]] = {}
    for c in candidates:
        cands_by_mention.setdefault(c.place_mention_id, []).append(c)

    items = [
        _serialize_mention(mention, ext_result, cands_by_mention.get(mention.id, []))
        for mention, ext_result in rows
    ]
    return items, total


def get_mention_detail(
    db: Session,
    *,
    user_id: uuid.UUID,
    mention_id: uuid.UUID,
) -> PlaceMentionReviewResponse | None:
    """Return a single user-owned mention and its candidates, or None."""
    stmt = (
        select(PlaceMention, ExtractionResult)
        .join(ExtractionResult, PlaceMention.extraction_result_id == ExtractionResult.id)
        .join(ContentSource, ExtractionResult.content_source_id == ContentSource.id)
        .where(
            ContentSource.user_id == user_id,
            PlaceMention.id == mention_id,
        )
    )
    row = db.execute(stmt).first()
    if row is None:
        return None
    mention, ext_result = row
    candidates = list(
        db.execute(
            select(PlaceCandidate).where(PlaceCandidate.place_mention_id == mention.id)
        ).scalars().all()
    )
    return _serialize_mention(mention, ext_result, candidates)


def _get_owned_mention_for_update(
    db: Session,
    *,
    user_id: uuid.UUID,
    mention_id: uuid.UUID,
) -> PlaceMention | None:
    stmt = (
        select(PlaceMention)
        .join(ExtractionResult, PlaceMention.extraction_result_id == ExtractionResult.id)
        .join(ContentSource, ExtractionResult.content_source_id == ContentSource.id)
        .where(
            ContentSource.user_id == user_id,
            PlaceMention.id == mention_id,
        )
        .with_for_update()
    )
    return db.execute(stmt).scalar_one_or_none()


def confirm_mention_candidate(
    db: Session,
    *,
    user_id: uuid.UUID,
    mention_id: uuid.UUID,
    candidate_id: uuid.UUID,
) -> ResolutionActionResponse:
    """Confirm a candidate for a user-owned mention atomically and idempotently."""
    mention = _get_owned_mention_for_update(db, user_id=user_id, mention_id=mention_id)
    if mention is None:
        raise MentionNotFoundError("Place mention not found")

    candidates = list(
        db.execute(
            select(PlaceCandidate).where(PlaceCandidate.place_mention_id == mention.id)
        ).scalars().all()
    )

    if mention.resolution_status == "resolved":
        selected = next((c for c in candidates if c.is_selected), None)
        if selected is not None and selected.id == candidate_id:
            source_flag = (
                selected.score_breakdown.get("resolution_source")
                if isinstance(selected.score_breakdown, dict)
                else None
            )
            return ResolutionActionResponse(
                mention_id=mention.id,
                resolution_status="resolved",
                resolved_place_id=mention.resolved_place_id,
                selected_candidate_id=selected.id,
                resolution_source=source_flag or "automatic",
            )
        raise ResolutionConflictError(
            "Mention is already resolved to a different candidate"
        )

    if mention.resolution_status == "rejected":
        raise ResolutionConflictError("Mention has already been rejected")

    target = next((c for c in candidates if c.id == candidate_id), None)
    if target is None:
        raise CandidateNotFoundError("Candidate not found for this mention")

    lat, lon = _parse_lat_lon(target)
    if target.location is None and (lat is None or lon is None):
        raise InvalidCandidateDataError(
            "Candidate does not contain valid geographic coordinates"
        )

    canonical_place = _get_or_create_canonical_place(db, target)

    for cand in candidates:
        cand.is_selected = cand.id == target.id

    target.matched_place_id = canonical_place.id
    breakdown = dict(target.score_breakdown) if isinstance(target.score_breakdown, dict) else {}
    breakdown["resolution_source"] = "user_confirmed"
    target.score_breakdown = breakdown

    mention.resolved_place_id = canonical_place.id
    mention.resolution_status = "resolved"

    db.commit()
    return ResolutionActionResponse(
        mention_id=mention.id,
        resolution_status="resolved",
        resolved_place_id=canonical_place.id,
        selected_candidate_id=target.id,
        resolution_source="user_confirmed",
    )


def reject_mention(
    db: Session,
    *,
    user_id: uuid.UUID,
    mention_id: uuid.UUID,
) -> ResolutionActionResponse:
    """Reject a user-owned mention while preserving mention, candidates, and source."""
    mention = _get_owned_mention_for_update(db, user_id=user_id, mention_id=mention_id)
    if mention is None:
        raise MentionNotFoundError("Place mention not found")

    if mention.resolution_status == "resolved":
        raise ResolutionConflictError(
            "Mention is already resolved and cannot be rejected"
        )

    if mention.resolution_status == "rejected":
        return ResolutionActionResponse(
            mention_id=mention.id,
            resolution_status="rejected",
            resolved_place_id=None,
            selected_candidate_id=None,
            resolution_source=None,
        )

    candidates = list(
        db.execute(
            select(PlaceCandidate).where(PlaceCandidate.place_mention_id == mention.id)
        ).scalars().all()
    )
    for cand in candidates:
        cand.is_selected = False

    mention.resolution_status = "rejected"
    mention.resolved_place_id = None
    db.commit()

    return ResolutionActionResponse(
        mention_id=mention.id,
        resolution_status="rejected",
        resolved_place_id=None,
        selected_candidate_id=None,
        resolution_source=None,
    )
