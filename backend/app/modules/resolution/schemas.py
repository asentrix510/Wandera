from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict


class ConfirmResolutionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_id: uuid.UUID


class CandidateDetailResponse(BaseModel):
    id: uuid.UUID
    provider: str
    provider_place_id: str
    display_name: str
    formatted_address: str | None
    latitude: float | None
    longitude: float | None
    category: str | None
    osm_type: str | None
    match_score: float | None
    score_breakdown: dict[str, Any]
    is_selected: bool
    matched_place_id: uuid.UUID | None


class PlaceMentionReviewResponse(BaseModel):
    id: uuid.UUID
    raw_name: str
    category_hint: str | None
    city: str | None
    region: str | None
    country: str | None
    evidence_snippet: str | None
    content_source_id: uuid.UUID
    extraction_result_id: uuid.UUID
    validation_status: str | None
    resolution_status: str
    resolved_place_id: uuid.UUID | None
    candidates: list[CandidateDetailResponse]
    created_at: datetime
    updated_at: datetime


class PendingResolutionListResponse(BaseModel):
    items: list[PlaceMentionReviewResponse]
    total: int
    limit: int
    offset: int


class ResolutionActionResponse(BaseModel):
    mention_id: uuid.UUID
    resolution_status: str
    resolved_place_id: uuid.UUID | None
    selected_candidate_id: uuid.UUID | None
    resolution_source: str | None
