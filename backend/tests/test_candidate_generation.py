from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from sqlalchemy import CheckConstraint, ForeignKeyConstraint, UniqueConstraint
from sqlalchemy.orm import configure_mappers

from app.db.base import Base
from app.db.models import PlaceCandidate
from app.modules.resolution.provider import (
    NominatimProvider,
    ProviderPermanentError,
    ProviderTransientError,
    RawCandidate,
)
from app.modules.resolution.query_builder import build_search_query
from app.modules.resolution.service import (
    is_mention_eligible_for_candidates,
    persist_candidates,
)
from app.workers.celery_app import celery_app
from app.workers.tasks import resolution as resolution_task_module
from app.workers.tasks.resolution import generate_place_candidates

SAMPLE_NOMINATIM_RESPONSE = [
    {
        "place_id": 1001,
        "osm_type": "way",
        "osm_id": 55501,
        "display_name": "Hawa Mahal, Badi Choupad, Jaipur, Rajasthan, India",
        "lat": "26.9239",
        "lon": "75.8267",
        "category": "tourism",
        "type": "attraction",
        "address": {"city": "Jaipur", "state": "Rajasthan", "country": "India"},
    },
    {
        "place_id": 1002,
        "osm_type": "node",
        "osm_id": 55502,
        "display_name": "Hawa Mahal Viewpoint, Jaipur, India",
        "lat": "26.9241",
        "lon": "75.8269",
        "category": "tourism",
        "type": "viewpoint",
        # Missing address dict intentionally
    },
]


def test_place_candidate_model_metadata() -> None:
    assert "place_candidates" in Base.metadata.tables
    configure_mappers()
    table = Base.metadata.tables["place_candidates"]
    assert table.c.location.nullable is True
    assert table.c.match_score.nullable is True
    assert table.c.is_selected.nullable is False

    unique_sets = {
        tuple(col.name for col in c.columns)
        for c in table.constraints
        if isinstance(c, UniqueConstraint)
    }
    assert ("place_mention_id", "provider", "provider_place_id") in unique_sets

    checks = {
        c.name: str(c.sqltext)
        for c in table.constraints
        if isinstance(c, CheckConstraint)
    }
    assert "ck_place_candidates_match_score" in checks

    fks = {
        tuple(elem.target_fullname for elem in c.elements): c.ondelete
        for c in table.constraints
        if isinstance(c, ForeignKeyConstraint)
    }
    assert fks[("place_mentions.id",)] == "CASCADE"
    assert fks[("places.id",)] == "SET NULL"


def test_build_search_query_dedupes_and_rejects_blank() -> None:
    assert (
        build_search_query("Hawa Mahal", city="Jaipur", region="Rajasthan", country="India")
        == "Hawa Mahal, Jaipur, Rajasthan, India"
    )
    assert build_search_query("Jaipur", city="Jaipur", country="India") == "Jaipur, India"
    assert build_search_query("   ") is None
    assert build_search_query("!!!") is None


def test_nominatim_search_multiple_candidates_and_cache() -> None:
    calls = 0

    def _handler(req: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert req.headers.get("User-Agent")
        assert req.url.params["format"] == "jsonv2"
        return httpx.Response(200, json=SAMPLE_NOMINATIM_RESPONSE)

    provider = NominatimProvider(
        base_url="https://nominatim.test",
        user_agent="WanderaTest/0.1 (contact: test@example.com)",
        min_interval_seconds=0.0,
        client=httpx.Client(transport=httpx.MockTransport(_handler)),
    )

    first = provider.search("Hawa Mahal, Jaipur", limit=5)
    second = provider.search("Hawa Mahal, Jaipur", limit=5)

    assert len(first) == 2
    assert first[0].provider_place_id == "way/55501"
    assert first[0].latitude == pytest.approx(26.9239)
    assert first[0].longitude == pytest.approx(75.8267)
    assert first[1].address_components == {}
    assert len(second) == 2
    assert calls == 1  # Cached repeated identical query


def test_nominatim_handles_empty_invalid_coords_and_errors() -> None:
    # Empty response
    p_empty = NominatimProvider(
        base_url="https://nominatim.test",
        min_interval_seconds=0.0,
        client=httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, json=[]))),
    )
    assert p_empty.search("NoSuchPlace") == []

    # Invalid coordinates -> stored as None (never invented)
    bad_coords = [
        {
            "osm_type": "node",
            "osm_id": 99,
            "display_name": "Bad Coords Place",
            "lat": "999.0",
            "lon": "not-a-number",
        }
    ]
    p_bad_coord = NominatimProvider(
        base_url="https://nominatim.test",
        min_interval_seconds=0.0,
        client=httpx.Client(
            transport=httpx.MockTransport(lambda req: httpx.Response(200, json=bad_coords))
        ),
    )
    res = p_bad_coord.search("Bad Coords Place")
    assert len(res) == 1
    assert res[0].latitude is None
    assert res[0].longitude is None

    # Malformed JSON -> permanent error
    p_malformed = NominatimProvider(
        base_url="https://nominatim.test",
        min_interval_seconds=0.0,
        client=httpx.Client(
            transport=httpx.MockTransport(lambda req: httpx.Response(200, text="{oops"))
        ),
    )
    with pytest.raises(ProviderPermanentError):
        p_malformed.search("x")

    # Non-list JSON -> permanent error
    p_obj = NominatimProvider(
        base_url="https://nominatim.test",
        min_interval_seconds=0.0,
        client=httpx.Client(
            transport=httpx.MockTransport(lambda req: httpx.Response(200, json={"error": "bad"}))
        ),
    )
    with pytest.raises(ProviderPermanentError):
        p_obj.search("x")

    # Timeout & 429 -> transient error
    def _timeout(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout", request=req)

    p_timeout = NominatimProvider(
        base_url="https://nominatim.test",
        min_interval_seconds=0.0,
        client=httpx.Client(transport=httpx.MockTransport(_timeout)),
    )
    with pytest.raises(ProviderTransientError):
        p_timeout.search("x")

    p_429 = NominatimProvider(
        base_url="https://nominatim.test",
        min_interval_seconds=0.0,
        client=httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(429))),
    )
    with pytest.raises(ProviderTransientError):
        p_429.search("x")


def test_persist_candidates_deduplicates_and_does_not_rank_or_resolve() -> None:
    mention_id = uuid.uuid4()
    c1 = RawCandidate(
        provider="nominatim",
        provider_place_id="way/55501",
        display_name="Hawa Mahal, Jaipur",
        formatted_address="Hawa Mahal, Jaipur",
        latitude=26.9239,
        longitude=75.8267,
        address_components={"city": "Jaipur"},
        category="tourism",
        osm_type_class="tourism:attraction",
        raw_payload={"osm_id": 55501},
    )
    c1_dup = RawCandidate(
        provider="nominatim",
        provider_place_id="way/55501",
        display_name="Hawa Mahal, Jaipur",
        formatted_address="Hawa Mahal, Jaipur",
        latitude=26.9239,
        longitude=75.8267,
        address_components={"city": "Jaipur"},
        category="tourism",
        osm_type_class="tourism:attraction",
        raw_payload={"osm_id": 55501},
    )

    added: list[object] = []
    db = MagicMock()
    db.add.side_effect = added.append
    existing_res = MagicMock()
    existing_res.all.return_value = []
    db.execute.return_value = existing_res

    count = persist_candidates(db, mention_id=mention_id, candidates=[c1, c1_dup])
    assert count == 1
    assert len(added) == 1
    persisted = added[0]
    assert isinstance(persisted, PlaceCandidate)
    assert persisted.match_score is None
    assert persisted.is_selected is False
    assert persisted.matched_place_id is None

    # Repeat delivery with existing key in DB -> 0 new inserts
    added.clear()
    existing_res.all.return_value = [("nominatim", "way/55501")]
    repeat_count = persist_candidates(db, mention_id=mention_id, candidates=[c1])
    assert repeat_count == 0
    assert added == []


def test_only_validated_unresolved_mentions_are_eligible() -> None:
    unresolved = SimpleNamespace(resolution_status="unresolved", resolved_place_id=None)
    resolved = SimpleNamespace(resolution_status="resolved", resolved_place_id=uuid.uuid4())
    rejected = SimpleNamespace(resolution_status="rejected", resolved_place_id=None)

    assert is_mention_eligible_for_candidates(unresolved, {"status": "valid"}) is True
    assert is_mention_eligible_for_candidates(unresolved, {"status": "needs_review"}) is False
    assert is_mention_eligible_for_candidates(unresolved, {"status": "rejected"}) is False
    assert is_mention_eligible_for_candidates(resolved, {"status": "valid"}) is False
    assert is_mention_eligible_for_candidates(rejected, {"status": "valid"}) is False


def test_celery_candidate_task_registered_and_isolates_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert "wandera.resolution.generate_place_candidates" in celery_app.tasks

    ext_id = uuid.uuid4()
    m1 = resolution_task_module._EligibleMentionJob(
        mention_id=uuid.uuid4(), raw_name="Hawa Mahal", city="Jaipur", region=None, country="India"
    )
    m2 = resolution_task_module._EligibleMentionJob(
        mention_id=uuid.uuid4(), raw_name="Amber Fort", city="Jaipur", region=None, country="India"
    )

    monkeypatch.setattr(resolution_task_module, "_load_eligible_mentions", lambda eid: [m1, m2])

    calls: list[str] = []

    def _search(raw_name: str, **kwargs: object) -> list[RawCandidate]:
        calls.append(raw_name)
        if raw_name == "Hawa Mahal":
            raise ProviderPermanentError("bad response")
        return [
            RawCandidate(
                provider="nominatim",
                provider_place_id="way/777",
                display_name="Amber Fort, Jaipur",
                formatted_address="Amber Fort, Jaipur",
                latitude=26.9855,
                longitude=75.8513,
                address_components={},
                category="tourism",
                osm_type_class="tourism:attraction",
                raw_payload={},
            )
        ]

    monkeypatch.setattr(resolution_task_module, "search_candidates_for_mention", _search)
    fake_db = MagicMock()
    monkeypatch.setattr(resolution_task_module, "get_session_local", lambda: (lambda: fake_db))
    monkeypatch.setattr(resolution_task_module, "persist_candidates", lambda db, **kw: 1)

    res = generate_place_candidates.apply(args=[str(ext_id)])
    assert calls == ["Hawa Mahal", "Amber Fort"]
    assert res.result == {
        "status": "completed",
        "extraction_result_id": str(ext_id),
        "eligible_mentions": 2,
        "processed_mentions": 1,
        "candidates_inserted": 1,
        "transient_errors": 0,
        "permanent_errors": 1,
    }
