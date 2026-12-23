from __future__ import annotations

import uuid
from unittest.mock import MagicMock

from app.db.models.extraction_result import ExtractionResult
from app.db.models.place_mention import PlaceMention
from app.modules.extraction.schemas import PlaceExtractionResponse, PlaceMentionCandidate
from app.modules.extraction.service import ExtractionOutcome, persist_groq_extraction
from app.modules.extraction.validator import validate_extraction_mentions

PARIS_TEXT = (
    "We arrived in Paris, France and visited the Louvre Museum in the afternoon. "
    "Later we enjoyed croissants at Cafe de Flore near Saint-Germain."
)


def _mention(**overrides: object) -> PlaceMentionCandidate:
    base: dict[str, object] = {
        "name": "Louvre Museum",
        "place_type": "museum",
        "city": "Paris",
        "region": None,
        "country": "France",
        "activity": "visited",
        "context": "Afternoon stop",
        "evidence": "visited the Louvre Museum in the afternoon.",
        "confidence": 0.95,
    }
    base.update(overrides)
    return PlaceMentionCandidate(**base)


def test_exact_evidence_match_is_valid() -> None:
    report = validate_extraction_mentions([_mention()], PARIS_TEXT)
    assert report.overall_status == "valid"
    assert report.valid_count == 1
    assert report.needs_review_count == 0
    assert report.rejected_count == 0
    assert report.reports[0].evidence_match == "exact"
    assert report.reports[0].issues == []


def test_whitespace_and_unicode_normalization_preserves_original_evidence() -> None:
    src = "We enjoyed coffee at\nCafe  de\u00a0Flore in Paris."
    original_evidence = "Cafe de Flore in Paris."
    mention = _mention(
        name="Cafe de Flore",
        place_type="restaurant",
        city="Paris",
        country=None,
        activity="coffee",
        evidence=original_evidence,
    )
    report = validate_extraction_mentions([mention], src)
    assert report.overall_status == "needs_review"
    assert report.reports[0].evidence_match == "normalized"
    # Original evidence string must never be rewritten.
    assert mention.evidence == original_evidence


def test_missing_or_unsupported_evidence_rejected_regardless_of_confidence() -> None:
    mention = _mention(
        evidence="This sentence is nowhere in the article.",
        confidence=1.0,
    )
    report = validate_extraction_mentions([mention], PARIS_TEXT)
    assert report.overall_status == "rejected"
    assert report.rejected_count == 1
    assert report.reports[0].evidence_match == "missing"
    assert any(i.code == "unsupported_evidence" for i in report.reports[0].issues)


def test_incorrect_city_country_and_activity_flagged_needs_review() -> None:
    mention = _mention(
        city="London",
        country="Spain",
        activity="scuba diving",
        confidence=0.99,
    )
    report = validate_extraction_mentions([mention], PARIS_TEXT)
    assert report.overall_status == "needs_review"
    codes = {i.code for i in report.reports[0].issues}
    assert "unsupported_city" in codes
    assert "unsupported_country" in codes
    assert "unsupported_activity" in codes


def test_duplicate_detection_flags_repeats_without_merging_distinct_places() -> None:
    multi_city_text = (
        "We visited Blue Tokai in Mumbai and later visited another Blue Tokai in Pune. "
        "We also went back to Blue Tokai in Mumbai the next morning."
    )
    m_mumbai_1 = _mention(
        name="Blue Tokai",
        place_type="restaurant",
        city="Mumbai",
        country=None,
        activity="visited",
        evidence="visited Blue Tokai in Mumbai",
    )
    m_pune = _mention(
        name="Blue Tokai",
        place_type="restaurant",
        city="Pune",
        country=None,
        activity="visited",
        evidence="visited another Blue Tokai in Pune.",
    )
    m_mumbai_2 = _mention(
        name="blue  tokai",
        place_type="restaurant",
        city="Mumbai",
        country=None,
        activity="went back",
        evidence="went back to Blue Tokai in Mumbai",
    )

    report = validate_extraction_mentions([m_mumbai_1, m_pune, m_mumbai_2], multi_city_text)
    assert report.duplicate_count == 1
    assert report.reports[0].duplicate_of_index is None
    assert report.reports[1].duplicate_of_index is None  # Distinct branch in Pune!
    assert report.reports[2].duplicate_of_index == 0  # Repeat of Mumbai branch!
    assert report.reports[1].status == "valid"
    assert report.reports[2].status == "needs_review"


def test_validation_is_repeatable_and_preserves_original_mentions() -> None:
    mentions = [_mention(), _mention(city="London", confidence=1.0)]
    r1 = validate_extraction_mentions(mentions, PARIS_TEXT)
    r2 = validate_extraction_mentions(mentions, PARIS_TEXT)
    assert r1.to_dict() == r2.to_dict()

    # Persisting a validation outcome preserves unresolved resolution_status
    # and stores validation metadata without erasing mentions.
    source_id = uuid.uuid4()
    outcome = ExtractionOutcome(
        status="valid",
        model_name="test-model",
        prompt_version="v1",
        response=PlaceExtractionResponse(mentions=mentions),
        validation_errors=r1.to_error_messages(),
        latency_ms=15,
        token_usage={"total_tokens": 40},
        validation_report=r1,
    )

    added: list[object] = []
    db = MagicMock()
    db.add.side_effect = added.append
    no_existing = MagicMock()
    no_existing.scalar_one_or_none.return_value = None
    db.execute.return_value = no_existing

    ext = persist_groq_extraction(db, source_id=source_id, outcome=outcome)
    assert isinstance(ext, ExtractionResult)
    assert ext.raw_response is not None
    assert ext.raw_response["_validation"]["overall_status"] == "needs_review"
    saved_mentions = [o for o in added if isinstance(o, PlaceMention)]
    assert len(saved_mentions) == 2
    assert all(m.resolution_status == "unresolved" for m in saved_mentions)
    assert all(m.resolved_place_id is None for m in saved_mentions)
