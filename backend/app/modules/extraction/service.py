from __future__ import annotations

import uuid
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models.extraction_result import ExtractionResult
from app.db.models.place_mention import PlaceMention
from app.modules.extraction.groq_client import (
    GroqAuthError,
    GroqConfigurationError,
    GroqExtractionClient,
    GroqPermanentError,
)
from app.modules.extraction.prompts import (
    PLACE_EXTRACTION_PROMPT_VERSION,
    SYSTEM_PROMPT,
    build_user_prompt,
)
from app.modules.extraction.schemas import (
    ExtractionValidationError,
    PlaceExtractionResponse,
    PlaceMentionCandidate,
    normalize_place_name,
    validate_extraction_against_source,
)
from app.modules.extraction.validator import (
    ExtractionValidationReport,
    validate_extraction_mentions,
)

GROQ_PROVIDER_NAME = "groq"


@dataclass(frozen=True)
class ExtractionOutcome:
    status: str  # "valid" | "invalid" | "failed"
    model_name: str
    prompt_version: str
    response: PlaceExtractionResponse | None
    validation_errors: list[str]
    latency_ms: int
    token_usage: dict[str, int]
    validation_report: ExtractionValidationReport | None = None


def format_location_context(mention: PlaceMentionCandidate) -> str | None:
    """Compact contextual clues into the existing location_context column."""
    geo_parts = [p for p in (mention.city, mention.region, mention.country) if p]
    detail_parts = [p for p in (mention.activity, mention.context) if p]

    segments: list[str] = []
    if geo_parts:
        segments.append(", ".join(geo_parts))
    if detail_parts:
        segments.append("; ".join(detail_parts))

    if not segments:
        return None
    return " — ".join(segments)[:255]


def extract_places_from_text(
    source_text: str,
    *,
    client: GroqExtractionClient | None = None,
    max_validation_retries: int = 1,
) -> ExtractionOutcome:
    """Run Groq place extraction with bounded retries on malformed responses.

    Must be called outside any open database transaction.
    Transient provider errors (rate limit, timeout, 5xx) propagate for Celery
    autoretry. Permanent configuration/auth/request errors return ``failed``.
    """
    groq_client = client or GroqExtractionClient()
    user_prompt = build_user_prompt(source_text)

    total_latency_ms = 0
    total_tokens: dict[str, int] = {}
    last_errors: list[str] = []
    last_model = groq_client.model or "unconfigured"

    for attempt in range(max_validation_retries + 1):
        try:
            completion = groq_client.complete_json(
                system_prompt=SYSTEM_PROMPT,
                user_prompt=user_prompt,
            )
        except (GroqConfigurationError, GroqAuthError, GroqPermanentError) as exc:
            return ExtractionOutcome(
                status="failed",
                model_name=last_model,
                prompt_version=PLACE_EXTRACTION_PROMPT_VERSION,
                response=None,
                validation_errors=[str(exc)],
                latency_ms=total_latency_ms,
                token_usage=total_tokens,
            )

        last_model = completion.model
        total_latency_ms += completion.latency_ms
        for key, value in completion.token_usage.items():
            total_tokens[key] = total_tokens.get(key, 0) + value

        try:
            validated = validate_extraction_against_source(
                completion.content,
                source_text,
            )
            quality_report = validate_extraction_mentions(
                validated.mentions,
                source_text,
            )
            return ExtractionOutcome(
                status="valid",
                model_name=last_model,
                prompt_version=PLACE_EXTRACTION_PROMPT_VERSION,
                response=validated,
                validation_errors=quality_report.to_error_messages(),
                latency_ms=total_latency_ms,
                token_usage=total_tokens,
                validation_report=quality_report,
            )
        except ExtractionValidationError as exc:
            last_errors = exc.errors
            if attempt >= max_validation_retries:
                break

    return ExtractionOutcome(
        status="invalid",
        model_name=last_model,
        prompt_version=PLACE_EXTRACTION_PROMPT_VERSION,
        response=None,
        validation_errors=last_errors,
        latency_ms=total_latency_ms,
        token_usage=total_tokens,
    )


def has_valid_groq_extraction(db: Session, source_id: uuid.UUID) -> bool:
    """Return True if a valid Groq ExtractionResult already exists for the source."""
    existing = db.execute(
        select(ExtractionResult.id).where(
            ExtractionResult.content_source_id == source_id,
            ExtractionResult.provider == GROQ_PROVIDER_NAME,
            ExtractionResult.status == "valid",
        )
    ).scalar_one_or_none()
    return existing is not None


def persist_groq_extraction(
    db: Session,
    *,
    source_id: uuid.UUID,
    outcome: ExtractionOutcome,
) -> ExtractionResult | None:
    """Persist a Groq extraction result and its unverified PlaceMention rows.

    Idempotent: if a valid Groq ExtractionResult already exists for this source,
    it is preserved and no duplicate result or mentions are inserted.
    """
    existing_valid = db.execute(
        select(ExtractionResult).where(
            ExtractionResult.content_source_id == source_id,
            ExtractionResult.provider == GROQ_PROVIDER_NAME,
            ExtractionResult.status == "valid",
        )
    ).scalar_one_or_none()
    if existing_valid is not None:
        return existing_valid

    raw_response = (
        outcome.response.model_dump(mode="json")
        if outcome.response is not None
        else None
    )
    if raw_response is not None and outcome.validation_report is not None:
        raw_response["_validation"] = outcome.validation_report.to_dict()

    extraction_result = ExtractionResult(
        content_source_id=source_id,
        provider=GROQ_PROVIDER_NAME,
        model_name=outcome.model_name[:128],
        prompt_version=outcome.prompt_version[:32],
        status=outcome.status,
        raw_response=raw_response,
        validation_errors=outcome.validation_errors,
        latency_ms=max(0, outcome.latency_ms),
        token_usage=outcome.token_usage,
    )
    db.add(extraction_result)
    db.flush()

    if outcome.status == "valid" and outcome.response is not None:
        for mention in outcome.response.mentions:
            db.add(
                PlaceMention(
                    extraction_result_id=extraction_result.id,
                    raw_name=mention.name[:255],
                    normalized_name=normalize_place_name(mention.name)[:255],
                    category_hint=mention.place_type,
                    location_context=format_location_context(mention),
                    evidence_snippet=mention.evidence,
                    extraction_confidence=Decimal(str(round(mention.confidence, 3))),
                    resolution_status="unresolved",
                    resolved_place_id=None,
                )
            )

    db.commit()
    return extraction_result
