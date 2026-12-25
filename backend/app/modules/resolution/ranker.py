from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any

ALGORITHM_VERSION = "v1"

DEFAULT_WEIGHTS: dict[str, float] = {
    "name": 0.50,
    "city": 0.15,
    "region": 0.10,
    "country": 0.10,
    "category": 0.15,
}

# Mapping from Wandera controlled place_type -> compatible OSM category/type tokens.
_CATEGORY_COMPATIBILITY: dict[str, set[str]] = {
    "city": {"city", "town", "municipality", "administrative"},
    "neighborhood": {"suburb", "neighbourhood", "neighborhood", "quarter", "borough", "district"},
    "attraction": {"attraction", "viewpoint", "monument", "memorial", "fort", "castle", "palace", "ruins", "historic", "tourism", "theme_park", "zoo"},
    "landmark": {"monument", "memorial", "landmark", "attraction", "castle", "palace", "fort", "tower", "bridge", "historic", "tourism"},
    "restaurant": {"restaurant", "cafe", "bakery", "fast_food", "food_court", "ice_cream", "pub", "bar", "bistro"},
    "hotel": {"hotel", "guest_house", "hostel", "motel", "resort", "chalet", "apartment"},
    "natural_feature": {"natural", "peak", "volcano", "beach", "waterfall", "lake", "river", "forest", "park", "nature_reserve", "cliff", "cave_entrance", "spring"},
    "religious_site": {"place_of_worship", "temple", "church", "mosque", "shrine", "monastery", "cathedral", "synagogue", "gurudwara", "wayside_shrine"},
    "museum": {"museum", "gallery", "arts_centre", "exhibition_centre"},
}

_CITY_KEYS = ("city", "town", "village", "municipality", "county")
_REGION_KEYS = ("state", "region", "province", "state_district")
_COUNTRY_KEYS = ("country", "country_code")


@dataclass(frozen=True)
class MentionRankingInput:
    raw_name: str
    place_type: str | None = None
    city: str | None = None
    region: str | None = None
    country: str | None = None


@dataclass(frozen=True)
class CandidateRankingInput:
    candidate_id: Any
    display_name: str
    raw_payload: dict[str, Any]
    has_coordinates: bool


@dataclass(frozen=True)
class RankedCandidate:
    candidate_id: Any
    score: float
    score_breakdown: dict[str, Any]
    has_coordinates: bool


@dataclass(frozen=True)
class ResolutionDecision:
    status: str  # "resolved" | "needs_review" | "unresolved"
    reason: str
    selected_candidate_id: Any | None
    top_score: float | None
    second_score: float | None
    margin: float | None


def _normalize(value: str) -> str:
    text = unicodedata.normalize("NFC", value).lower()
    text = re.sub(r"[^\w\s]", " ", text, flags=re.UNICODE)
    return re.sub(r"\s+", " ", text).strip()


def _extract_primary_name(display_name: str) -> str:
    return display_name.split(",", 1)[0].strip()


def _name_similarity(mention_name: str, candidate_display_name: str) -> tuple[float, str]:
    norm_a = _normalize(mention_name)
    norm_b = _normalize(_extract_primary_name(candidate_display_name))
    if not norm_a or not norm_b:
        return 0.0, "empty_name"
    if norm_a == norm_b:
        return 1.0, "exact_match"

    seq_ratio = SequenceMatcher(None, norm_a, norm_b).ratio()
    tokens_a = set(norm_a.split())
    tokens_b = set(norm_b.split())
    jaccard = len(tokens_a & tokens_b) / len(tokens_a | tokens_b) if (tokens_a | tokens_b) else 0.0
    score = (0.60 * seq_ratio) + (0.40 * jaccard)
    return round(max(0.0, min(1.0, score)), 4), "sequence_and_token_similarity"


def _extract_address_value(raw_payload: dict[str, Any], keys: tuple[str, ...]) -> str | None:
    address = raw_payload.get("address")
    if not isinstance(address, dict):
        return None
    for key in keys:
        val = address.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _location_similarity(mention_val: str | None, candidate_val: str | None) -> tuple[float | None, bool, str]:
    if not mention_val or not mention_val.strip():
        return None, False, "missing_mention_context"
    if not candidate_val or not candidate_val.strip():
        return None, False, "missing_candidate_context"

    norm_a = _normalize(mention_val)
    norm_b = _normalize(candidate_val)
    if norm_a == norm_b:
        return 1.0, True, "exact_match"

    ratio = SequenceMatcher(None, norm_a, norm_b).ratio()
    return round(max(0.0, min(1.0, ratio)), 4), True, "fuzzy_match"


def _category_compatibility(
    place_type: str | None,
    raw_payload: dict[str, Any],
) -> tuple[float | None, bool, str]:
    if not place_type or place_type.strip().lower() in {"", "other"}:
        return None, False, "missing_or_generic_mention_type"

    cand_cat = raw_payload.get("category") or raw_payload.get("class")
    cand_type = raw_payload.get("type")
    tokens = {
        str(val).strip().lower()
        for val in (cand_cat, cand_type)
        if isinstance(val, str) and val.strip()
    }
    if not tokens:
        return None, False, "missing_candidate_category"

    expected = _CATEGORY_COMPATIBILITY.get(place_type.strip().lower(), set())
    if not expected:
        return None, False, "unmapped_mention_type"

    if tokens & expected:
        return 1.0, True, "compatible"
    return 0.2, True, "incompatible"


def score_candidate(
    mention: MentionRankingInput,
    candidate: CandidateRankingInput,
    *,
    weights: dict[str, float] | None = None,
) -> RankedCandidate:
    """Compute a deterministic, normalized [0, 1] score with full breakdown."""
    active_weights = weights or DEFAULT_WEIGHTS
    payload = candidate.raw_payload if isinstance(candidate.raw_payload, dict) else {}

    name_score, name_reason = _name_similarity(mention.raw_name, candidate.display_name)
    city_score, city_avail, city_reason = _location_similarity(
        mention.city,
        _extract_address_value(payload, _CITY_KEYS),
    )
    region_score, region_avail, region_reason = _location_similarity(
        mention.region,
        _extract_address_value(payload, _REGION_KEYS),
    )
    country_score, country_avail, country_reason = _location_similarity(
        mention.country,
        _extract_address_value(payload, _COUNTRY_KEYS),
    )
    cat_score, cat_avail, cat_reason = _category_compatibility(mention.place_type, payload)

    components: dict[str, dict[str, Any]] = {
        "name": {
            "score": name_score,
            "weight": active_weights.get("name", 0.0),
            "available": True,
            "reason": name_reason,
        },
        "city": {
            "score": city_score,
            "weight": active_weights.get("city", 0.0),
            "available": city_avail,
            "reason": city_reason,
        },
        "region": {
            "score": region_score,
            "weight": active_weights.get("region", 0.0),
            "available": region_avail,
            "reason": region_reason,
        },
        "country": {
            "score": country_score,
            "weight": active_weights.get("country", 0.0),
            "available": country_avail,
            "reason": country_reason,
        },
        "category": {
            "score": cat_score,
            "weight": active_weights.get("category", 0.0),
            "available": cat_avail,
            "reason": cat_reason,
        },
    }

    weighted_sum = 0.0
    effective_weight = 0.0
    for comp in components.values():
        if comp["available"] and comp["score"] is not None:
            w = float(comp["weight"])
            weighted_sum += float(comp["score"]) * w
            effective_weight += w

    raw_final = (weighted_sum / effective_weight) if effective_weight > 0 else 0.0
    final_score = round(max(0.0, min(1.0, raw_final)), 3)

    breakdown = {
        "algorithm_version": ALGORITHM_VERSION,
        "weights": dict(active_weights),
        "components": components,
        "effective_weight_sum": round(effective_weight, 4),
        "final_score": final_score,
        "has_coordinates": candidate.has_coordinates,
    }
    return RankedCandidate(
        candidate_id=candidate.candidate_id,
        score=final_score,
        score_breakdown=breakdown,
        has_coordinates=candidate.has_coordinates,
    )


def rank_candidates(
    mention: MentionRankingInput,
    candidates: list[CandidateRankingInput],
    *,
    weights: dict[str, float] | None = None,
) -> list[RankedCandidate]:
    """Deterministically score and sort candidates highest-score first."""
    scored = [score_candidate(mention, c, weights=weights) for c in candidates]
    # Deterministic tie-breaker: score DESC, has_coordinates DESC, candidate_id ASC.
    scored.sort(key=lambda r: (-r.score, not r.has_coordinates, str(r.candidate_id)))
    return scored


def decide_resolution(
    ranked: list[RankedCandidate],
    *,
    min_confidence: float,
    min_margin: float,
) -> ResolutionDecision:
    """Apply confidence and ambiguity thresholds to determine resolution action."""
    if not ranked:
        return ResolutionDecision(
            status="unresolved",
            reason="no_candidates",
            selected_candidate_id=None,
            top_score=None,
            second_score=None,
            margin=None,
        )

    top = ranked[0]
    second_score = ranked[1].score if len(ranked) >= 2 else None
    margin = round(top.score - second_score, 3) if second_score is not None else None

    if not top.has_coordinates:
        return ResolutionDecision(
            status="needs_review",
            reason="missing_coordinates",
            selected_candidate_id=None,
            top_score=top.score,
            second_score=second_score,
            margin=margin,
        )

    if top.score < min_confidence:
        return ResolutionDecision(
            status="needs_review",
            reason="below_confidence_threshold",
            selected_candidate_id=None,
            top_score=top.score,
            second_score=second_score,
            margin=margin,
        )

    if second_score is not None and margin is not None and margin < min_margin:
        return ResolutionDecision(
            status="needs_review",
            reason="ambiguous_margin",
            selected_candidate_id=None,
            top_score=top.score,
            second_score=second_score,
            margin=margin,
        )

    return ResolutionDecision(
        status="resolved",
        reason="passed_confidence_and_margin",
        selected_candidate_id=top.candidate_id,
        top_score=top.score,
        second_score=second_score,
        margin=margin,
    )
