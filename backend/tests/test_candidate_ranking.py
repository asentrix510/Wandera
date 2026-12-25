from __future__ import annotations

import uuid
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy.exc import IntegrityError

from app.modules.resolution.ranker import (
    CandidateRankingInput,
    MentionRankingInput,
    decide_resolution,
    rank_candidates,
    score_candidate,
)
from app.modules.resolution.resolver import rank_and_resolve_mention
from app.workers.celery_app import celery_app
from app.workers.tasks import resolution as resolution_task_module
from app.workers.tasks.resolution import rank_and_resolve_mentions


def _candidate(
    display_name: str,
    *,
    city: str | None = None,
    state: str | None = None,
    country: str | None = None,
    category: str | None = None,
    osm_type: str | None = None,
    has_coordinates: bool = True,
    candidate_id: uuid.UUID | None = None,
) -> CandidateRankingInput:
    address: dict[str, str] = {}
    if city:
        address["city"] = city
    if state:
        address["state"] = state
    if country:
        address["country"] = country
    payload: dict[str, object] = {"address": address}
    if category:
        payload["category"] = category
    if osm_type:
        payload["type"] = osm_type
    return CandidateRankingInput(
        candidate_id=candidate_id or uuid.uuid4(),
        display_name=display_name,
        raw_payload=payload,
        has_coordinates=has_coordinates,
    )


def test_exact_match_and_missing_metadata_not_penalized() -> None:
    mention = MentionRankingInput(
        raw_name="Hawa Mahal",
        place_type="landmark",
        city="Jaipur",
        region="Rajasthan",
        country="India",
    )
    full = _candidate(
        "Hawa Mahal, Jaipur, Rajasthan, India",
        city="Jaipur",
        state="Rajasthan",
        country="India",
        category="tourism",
        osm_type="attraction",
    )
    sparse = _candidate("Hawa Mahal, Jaipur, India")

    r_full = score_candidate(mention, full)
    r_sparse = score_candidate(mention, sparse)

    assert r_full.score == 1.0
    assert r_sparse.score == 1.0
    assert r_sparse.score_breakdown["components"]["city"]["available"] is False
    assert r_sparse.score_breakdown["effective_weight_sum"] == pytest.approx(0.50)


def test_category_incompatibility_and_location_mismatch_lower_score() -> None:
    mention = MentionRankingInput(
        raw_name="Blue Tokai",
        place_type="restaurant",
        city="Mumbai",
        country="India",
    )
    good = _candidate(
        "Blue Tokai, Mumbai, India",
        city="Mumbai",
        country="India",
        category="amenity",
        osm_type="cafe",
    )
    wrong = _candidate(
        "Blue Tokai Warehouse, Delhi, India",
        city="Delhi",
        country="India",
        category="building",
        osm_type="warehouse",
    )

    ranked = rank_candidates(mention, [wrong, good])
    assert ranked[0].candidate_id == good.candidate_id
    assert ranked[0].score > ranked[1].score
    assert ranked[1].score_breakdown["components"]["category"]["reason"] == "incompatible"


def test_ranking_is_deterministic() -> None:
    mention = MentionRankingInput(raw_name="Amber Fort", city="Jaipur")
    c1 = _candidate("Amber Fort, Jaipur", city="Jaipur", candidate_id="a-1")
    c2 = _candidate("Amber Fort, Jaipur", city="Jaipur", candidate_id="b-2")
    r1 = rank_candidates(mention, [c2, c1])
    r2 = rank_candidates(mention, [c1, c2])
    assert [r.candidate_id for r in r1] == [r.candidate_id for r in r2] == ["a-1", "b-2"]


def test_resolution_thresholds_and_edge_cases() -> None:
    mention = MentionRankingInput(raw_name="Hawa Mahal", city="Jaipur")
    strong = score_candidate(
        mention,
        _candidate("Hawa Mahal, Jaipur", city="Jaipur", candidate_id="top"),
    )
    weak = score_candidate(
        mention,
        _candidate("Something Else, Delhi", city="Delhi", candidate_id="low"),
    )
    near_tie = score_candidate(
        mention,
        _candidate("Hawa Mahal, Jaipur", city="Jaipur", candidate_id="tie"),
    )
    no_coords = score_candidate(
        mention,
        _candidate("Hawa Mahal, Jaipur", city="Jaipur", has_coordinates=False, candidate_id="nc"),
    )

    # Zero candidates -> unresolved
    assert decide_resolution([], min_confidence=0.80, min_margin=0.10).status == "unresolved"

    # Single candidate above threshold -> resolved
    d_single_ok = decide_resolution([strong], min_confidence=0.80, min_margin=0.10)
    assert d_single_ok.status == "resolved"
    assert d_single_ok.selected_candidate_id == "top"

    # Single candidate below threshold -> needs_review
    d_single_low = decide_resolution([weak], min_confidence=0.80, min_margin=0.10)
    assert d_single_low.status == "needs_review"
    assert d_single_low.reason == "below_confidence_threshold"

    # Missing coordinates -> never auto-resolved
    d_no_coords = decide_resolution([no_coords], min_confidence=0.80, min_margin=0.10)
    assert d_no_coords.status == "needs_review"
    assert d_no_coords.reason == "missing_coordinates"

    # Multiple candidates with sufficient margin -> resolved
    d_margin_ok = decide_resolution([strong, weak], min_confidence=0.80, min_margin=0.10)
    assert d_margin_ok.status == "resolved"
    assert d_margin_ok.selected_candidate_id == "top"

    # Multiple candidates with insufficient margin -> needs_review (ambiguous)
    d_ambig = decide_resolution([strong, near_tie], min_confidence=0.80, min_margin=0.10)
    assert d_ambig.status == "needs_review"
    assert d_ambig.reason == "ambiguous_margin"
    assert d_ambig.selected_candidate_id is None


def test_resolver_reuses_existing_place_and_is_idempotent() -> None:
    mention_id = uuid.uuid4()
    existing_place_id = uuid.uuid4()
    mention = SimpleNamespace(
        id=mention_id,
        resolution_status="unresolved",
        resolved_place_id=None,
    )
    cand = SimpleNamespace(
        id=uuid.uuid4(),
        provider="nominatim",
        provider_place_id="way/55501",
        display_name="Hawa Mahal, Jaipur, India",
        formatted_address="Hawa Mahal, Jaipur, India",
        location="POINT(75.8267 26.9239)",
        raw_payload={"lat": 26.9239, "lon": 75.8267, "address": {"city": "Jaipur", "country": "India"}},
        match_score=None,
        score_breakdown={},
        is_selected=False,
        matched_place_id=None,
    )
    existing_place = SimpleNamespace(id=existing_place_id)

    db = MagicMock()
    r_mention = MagicMock()
    r_mention.scalar_one_or_none.return_value = mention
    r_cands = MagicMock()
    r_cands.scalars.return_value.all.return_value = [cand]
    r_place = MagicMock()
    r_place.scalar_one_or_none.return_value = existing_place
    db.execute.side_effect = [r_mention, r_cands, r_place]

    outcome = rank_and_resolve_mention(
        db,
        mention_id=mention_id,
        mention_input=MentionRankingInput(raw_name="Hawa Mahal", city="Jaipur", country="India"),
        min_confidence=0.80,
        min_margin=0.10,
    )
    assert outcome.status == "resolved"
    assert outcome.resolved_place_id == existing_place_id
    assert mention.resolution_status == "resolved"
    assert mention.resolved_place_id == existing_place_id
    assert cand.is_selected is True
    assert cand.matched_place_id == existing_place_id
    assert cand.match_score == Decimal("1.0")
    db.commit.assert_called_once()

    # Re-running on an already-resolved mention returns skipped.
    r_already = MagicMock()
    r_already.scalar_one_or_none.return_value = mention
    db.execute.side_effect = [r_already]
    repeat = rank_and_resolve_mention(
        db,
        mention_id=mention_id,
        mention_input=MentionRankingInput(raw_name="Hawa Mahal"),
    )
    assert repeat.status == "skipped"
    assert repeat.reason == "already_resolved"


def test_resolver_handles_concurrent_place_insert_conflict() -> None:
    mention_id = uuid.uuid4()
    winner_place_id = uuid.uuid4()
    mention = SimpleNamespace(id=mention_id, resolution_status="unresolved", resolved_place_id=None)
    cand = SimpleNamespace(
        id=uuid.uuid4(),
        provider="nominatim",
        provider_place_id="node/999",
        display_name="Amber Fort, Jaipur",
        formatted_address="Amber Fort, Jaipur",
        location="POINT(75.8513 26.9855)",
        raw_payload={"lat": 26.9855, "lon": 75.8513, "address": {"city": "Jaipur", "country_code": "in"}},
        match_score=None,
        score_breakdown={},
        is_selected=False,
        matched_place_id=None,
    )

    db = MagicMock()
    r_mention = MagicMock()
    r_mention.scalar_one_or_none.return_value = mention
    r_cands = MagicMock()
    r_cands.scalars.return_value.all.return_value = [cand]
    r_place_miss = MagicMock()
    r_place_miss.scalar_one_or_none.return_value = None
    r_place_winner = MagicMock()
    r_place_winner.scalar_one.return_value = SimpleNamespace(id=winner_place_id)
    db.execute.side_effect = [r_mention, r_cands, r_place_miss, r_place_winner]
    db.flush.side_effect = IntegrityError("dup", {}, Exception("unique violation"))

    outcome = rank_and_resolve_mention(
        db,
        mention_id=mention_id,
        mention_input=MentionRankingInput(raw_name="Amber Fort", city="Jaipur"),
    )
    assert outcome.status == "resolved"
    assert outcome.resolved_place_id == winner_place_id
    assert mention.resolved_place_id == winner_place_id


def test_celery_rank_and_resolve_task_registered_and_isolates_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert "wandera.resolution.rank_and_resolve_mentions" in celery_app.tasks

    ext_id = uuid.uuid4()
    j1 = resolution_task_module._EligibleMentionJob(
        mention_id=uuid.uuid4(), raw_name="Hawa Mahal", city="Jaipur", region=None, country="India"
    )
    j2 = resolution_task_module._EligibleMentionJob(
        mention_id=uuid.uuid4(), raw_name="Blue Tokai", city="Mumbai", region=None, country="India"
    )
    monkeypatch.setattr(resolution_task_module, "_load_eligible_mentions", lambda eid: [j1, j2])
    monkeypatch.setattr(resolution_task_module, "get_session_local", lambda: (lambda: MagicMock()))

    outcomes = [
        SimpleNamespace(status="resolved"),
        SimpleNamespace(status="needs_review"),
    ]
    monkeypatch.setattr(
        resolution_task_module,
        "rank_and_resolve_mention",
        lambda db, **kw: outcomes.pop(0),
    )

    res = rank_and_resolve_mentions.apply(args=[str(ext_id)])
    assert res.result == {
        "status": "completed",
        "extraction_result_id": str(ext_id),
        "resolved": 1,
        "needs_review": 1,
        "unresolved": 0,
        "skipped": 0,
        "errors": 0,
    }


def test_celery_ranking_passes_category_hint_and_affects_score(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ext_id = uuid.uuid4()
    mention_id = uuid.uuid4()
    mention = SimpleNamespace(
        id=mention_id,
        raw_name="Blue Tokai",
        normalized_name="blue tokai",
        category_hint="restaurant",
        resolution_status="unresolved",
        resolved_place_id=None,
    )
    compatible_cand = SimpleNamespace(
        id=uuid.uuid4(),
        provider="nominatim",
        provider_place_id="node/1",
        display_name="Blue Tokai, Mumbai, India",
        formatted_address="Blue Tokai, Mumbai, India",
        location="POINT(72.8777 19.0760)",
        raw_payload={
            "lat": 19.0760,
            "lon": 72.8777,
            "category": "amenity",
            "type": "cafe",
            "address": {"city": "Mumbai", "country": "India"},
        },
        match_score=None,
        score_breakdown={},
        is_selected=False,
        matched_place_id=None,
    )
    incompatible_cand = SimpleNamespace(
        id=uuid.uuid4(),
        provider="nominatim",
        provider_place_id="node/2",
        display_name="Blue Tokai, Mumbai, India",
        formatted_address="Blue Tokai, Mumbai, India",
        location="POINT(72.8800 19.0800)",
        raw_payload={
            "lat": 19.0800,
            "lon": 72.8800,
            "category": "building",
            "type": "warehouse",
            "address": {"city": "Mumbai", "country": "India"},
        },
        match_score=None,
        score_breakdown={},
        is_selected=False,
        matched_place_id=None,
    )

    ext_result = SimpleNamespace(
        id=ext_id,
        status="valid",
        raw_response={
            "mentions": [{"name": "Blue Tokai", "city": "Mumbai", "country": "India"}],
            "_validation": {"reports": [{"normalized_name": "blue tokai", "status": "valid"}]},
        },
    )

    def _make_session() -> MagicMock:
        db = MagicMock()
        r_ext = MagicMock()
        r_ext.scalar_one_or_none.return_value = ext_result
        r_mentions = MagicMock()
        r_mentions.scalars.return_value.all.return_value = [mention]
        r_mention_one = MagicMock()
        r_mention_one.scalar_one_or_none.return_value = mention
        r_cands = MagicMock()
        r_cands.scalars.return_value.all.return_value = [compatible_cand, incompatible_cand]
        r_place = MagicMock()
        r_place.scalar_one_or_none.return_value = SimpleNamespace(id=uuid.uuid4())

        # First session loads eligible mentions; second session ranks & resolves.
        if _make_session.count == 0:
            db.execute.side_effect = [r_ext, r_mentions]
        else:
            db.execute.side_effect = [r_mention_one, r_cands, r_place]
        _make_session.count += 1
        return db

    _make_session.count = 0
    monkeypatch.setattr(resolution_task_module, "get_session_local", lambda: _make_session)

    res = rank_and_resolve_mentions.apply(args=[str(ext_id)])
    assert res.result["resolved"] == 1
    assert compatible_cand.score_breakdown["components"]["category"]["available"] is True
    assert compatible_cand.score_breakdown["components"]["category"]["reason"] == "compatible"
    assert incompatible_cand.score_breakdown["components"]["category"]["reason"] == "incompatible"
    assert compatible_cand.match_score > incompatible_cand.match_score
    assert compatible_cand.is_selected is True


def test_celery_ranking_handles_missing_category_hint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ext_id = uuid.uuid4()
    mention_id = uuid.uuid4()
    mention = SimpleNamespace(
        id=mention_id,
        raw_name="Hawa Mahal",
        normalized_name="hawa mahal",
        category_hint=None,
        resolution_status="unresolved",
        resolved_place_id=None,
    )
    cand = SimpleNamespace(
        id=uuid.uuid4(),
        provider="nominatim",
        provider_place_id="way/55501",
        display_name="Hawa Mahal, Jaipur, India",
        formatted_address="Hawa Mahal, Jaipur, India",
        location="POINT(75.8267 26.9239)",
        raw_payload={
            "lat": 26.9239,
            "lon": 75.8267,
            "category": "tourism",
            "type": "attraction",
            "address": {"city": "Jaipur", "country": "India"},
        },
        match_score=None,
        score_breakdown={},
        is_selected=False,
        matched_place_id=None,
    )
    ext_result = SimpleNamespace(
        id=ext_id,
        status="valid",
        raw_response={
            "mentions": [{"name": "Hawa Mahal", "city": "Jaipur", "country": "India"}],
            "_validation": {"reports": [{"normalized_name": "hawa mahal", "status": "valid"}]},
        },
    )

    def _make_session() -> MagicMock:
        db = MagicMock()
        r_ext = MagicMock()
        r_ext.scalar_one_or_none.return_value = ext_result
        r_mentions = MagicMock()
        r_mentions.scalars.return_value.all.return_value = [mention]
        r_mention_one = MagicMock()
        r_mention_one.scalar_one_or_none.return_value = mention
        r_cands = MagicMock()
        r_cands.scalars.return_value.all.return_value = [cand]
        r_place = MagicMock()
        r_place.scalar_one_or_none.return_value = SimpleNamespace(id=uuid.uuid4())

        if _make_session.count == 0:
            db.execute.side_effect = [r_ext, r_mentions]
        else:
            db.execute.side_effect = [r_mention_one, r_cands, r_place]
        _make_session.count += 1
        return db

    _make_session.count = 0
    monkeypatch.setattr(resolution_task_module, "get_session_local", lambda: _make_session)

    res = rank_and_resolve_mentions.apply(args=[str(ext_id)])
    assert res.result["resolved"] == 1
    assert cand.score_breakdown["components"]["category"]["available"] is False
    assert cand.match_score == Decimal("1.0")
