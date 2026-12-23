from __future__ import annotations

import json
import math
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

PlaceType = Literal[
    "city",
    "neighborhood",
    "attraction",
    "landmark",
    "restaurant",
    "hotel",
    "natural_feature",
    "religious_site",
    "museum",
    "other",
]


class ExtractionValidationError(Exception):
    """Raised when raw LLM output fails JSON, schema, or evidence validation."""

    def __init__(self, message: str, errors: list[str] | None = None) -> None:
        super().__init__(message)
        self.errors = errors or [message]


def normalize_place_name(name: str) -> str:
    """Normalize a place mention name for matching/deduplication."""
    return re.sub(r"\s+", " ", name).strip().lower()


def _clean_optional_str(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


class PlaceMentionCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)
    place_type: PlaceType
    city: str | None = Field(default=None, max_length=120)
    region: str | None = Field(default=None, max_length=120)
    country: str | None = Field(default=None, max_length=120)
    activity: str | None = Field(default=None, max_length=255)
    context: str | None = Field(default=None, max_length=500)
    evidence: str = Field(min_length=1, max_length=1000)
    confidence: float = Field(ge=0.0, le=1.0)

    @field_validator("name", "evidence")
    @classmethod
    def _validate_non_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field cannot be blank.")
        return cleaned

    @field_validator("city", "region", "country", "activity", "context")
    @classmethod
    def _strip_optional(cls, value: str | None) -> str | None:
        return _clean_optional_str(value)

    @field_validator("confidence")
    @classmethod
    def _validate_finite_confidence(cls, value: float) -> float:
        if math.isnan(value) or math.isinf(value):
            raise ValueError("Confidence must be a finite number between 0 and 1.")
        return value


class PlaceExtractionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mentions: list[PlaceMentionCandidate] = Field(default_factory=list, max_length=100)


def validate_extraction_against_source(
    raw_content: str,
    source_text: str,
) -> PlaceExtractionResponse:
    """Parse JSON, validate schema, verify verbatim evidence, and deduplicate."""
    if not raw_content or not raw_content.strip():
        raise ExtractionValidationError("LLM returned an empty response")

    try:
        parsed_json = json.loads(raw_content)
    except json.JSONDecodeError as exc:
        raise ExtractionValidationError(
            "LLM response is not valid JSON",
            [f"json_decode_error: {exc.msg}"],
        ) from exc

    if not isinstance(parsed_json, dict):
        raise ExtractionValidationError(
            "LLM response root must be a JSON object",
            ["root_must_be_object"],
        )

    try:
        validated = PlaceExtractionResponse.model_validate(parsed_json)
    except ValidationError as exc:
        issue_messages = [
            f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}"
            for err in exc.errors()
        ]
        raise ExtractionValidationError(
            "LLM response failed schema validation",
            issue_messages,
        ) from exc

    errors: list[str] = []
    deduped: list[PlaceMentionCandidate] = []
    seen_keys: set[tuple[str, str]] = set()

    for idx, mention in enumerate(validated.mentions):
        if mention.evidence not in source_text:
            errors.append(
                f"mentions.{idx}.evidence: evidence text does not appear verbatim in source"
            )
            continue

        dedupe_key = (normalize_place_name(mention.name), mention.evidence)
        if dedupe_key in seen_keys:
            continue
        seen_keys.add(dedupe_key)
        deduped.append(mention)

    if errors:
        raise ExtractionValidationError(
            "One or more extracted mentions failed evidence verification",
            errors,
        )

    return PlaceExtractionResponse(mentions=deduped)
