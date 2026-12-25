from __future__ import annotations

import uuid
from collections.abc import Generator
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from app.api.deps import get_current_user
from app.db.session import get_db
from app.main import app
from app.modules.resolution import confirmation_service

client = TestClient(app)


def _now() -> datetime:
    return datetime(2026, 12, 25, 12, 0, 0, tzinfo=timezone.utc)


def _make_mention(
    *,
    mention_id: uuid.UUID | None = None,
    resolution_status: str = "needs_review",
    resolved_place_id: uuid.UUID | None = None,
    raw_name: str = "Blue Tokai",
) -> SimpleNamespace:
    return SimpleNamespace(
        id=mention_id or uuid.uuid4(),
        raw_name=raw_name,
        normalized_name=raw_name.lower(),
        category_hint="restaurant",
        evidence_snippet="grabbed coffee at Blue Tokai in Mumbai",
        resolution_status=resolution_status,
        resolved_place_id=resolved_place_id,
        created_at=_now(),
        updated_at=_now(),
    )


def _make_ext_result(source_id: uuid.UUID | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        content_source_id=source_id or uuid.uuid4(),
        raw_response={
            "mentions": [{"name": "Blue Tokai", "city": "Mumbai", "region": "Maharashtra", "country": "India"}],
            "_validation": {"reports": [{"normalized_name": "blue tokai", "status": "valid"}]},
        },
    )


def _make_candidate(
    mention_id: uuid.UUID,
    *,
    lat: float | None = 19.0760,
    lon: float | None = 72.8777,
    score: float = 0.82,
    is_selected: bool = False,
    matched_place_id: uuid.UUID | None = None,
    provider_place_id: str = "node/101",
    score_breakdown: dict | None = None,
) -> SimpleNamespace:
    payload = {"category": "amenity", "type": "cafe", "address": {"city": "Mumbai", "country_code": "in"}}
    if lat is not None and lon is not None:
        payload["lat"] = lat
        payload["lon"] = lon
    return SimpleNamespace(
        id=uuid.uuid4(),
        place_mention_id=mention_id,
        provider="nominatim",
        provider_place_id=provider_place_id,
        display_name="Blue Tokai, Mumbai, India",
        formatted_address="Blue Tokai, Mumbai, India",
        location=f"POINT({lon} {lat})" if (lat is not None and lon is not None) else None,
        raw_payload=payload,
        match_score=Decimal(str(score)),
        score_breakdown=dict(score_breakdown or {"final_score": score}),
        is_selected=is_selected,
        matched_place_id=matched_place_id,
    )


def _override_auth(user_id: uuid.UUID, db: MagicMock) -> None:
    def _get_db() -> Generator[MagicMock, None, None]:
        yield db

    app.dependency_overrides[get_db] = _get_db
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=user_id)


def test_place_resolution_requires_auth() -> None:
    app.dependency_overrides.clear()
    try:
        r1 = client.get("/api/v1/place-resolution/pending")
        r2 = client.get(f"/api/v1/place-resolution/{uuid.uuid4()}")
        r3 = client.post(
            f"/api/v1/place-resolution/{uuid.uuid4()}/confirm",
            json={"candidate_id": str(uuid.uuid4())},
        )
        r4 = client.post(f"/api/v1/place-resolution/{uuid.uuid4()}/reject")
    finally:
        app.dependency_overrides.clear()

    assert r1.status_code == 401
    assert r2.status_code == 401
    assert r3.status_code == 401
    assert r4.status_code == 401


def test_list_pending_mentions_returns_ranked_candidates() -> None:
    user_id = uuid.uuid4()
    mention = _make_mention()
    ext = _make_ext_result()
    c_low = _make_candidate(mention.id, score=0.70, provider_place_id="node/2")
    c_high = _make_candidate(mention.id, score=0.88, provider_place_id="node/1")

    db = MagicMock()
    r_count = MagicMock()
    r_count.scalar_one.return_value = 1
    r_rows = MagicMock()
    r_rows.all.return_value = [(mention, ext)]
    r_cands = MagicMock()
    r_cands.scalars.return_value.all.return_value = [c_low, c_high]
    db.execute.side_effect = [r_count, r_rows, r_cands]

    _override_auth(user_id, db)
    try:
        res = client.get("/api/v1/place-resolution/pending?limit=10&offset=0")
    finally:
        app.dependency_overrides.clear()

    assert res.status_code == 200
    body = res.json()
    assert body["total"] == 1
    item = body["items"][0]
    assert item["id"] == str(mention.id)
    assert item["city"] == "Mumbai"
    assert item["validation_status"] == "valid"
    assert [c["id"] for c in item["candidates"]] == [str(c_high.id), str(c_low.id)]
    assert item["candidates"][0]["latitude"] == 19.076


def test_get_mention_detail_and_cross_user_404() -> None:
    user_id = uuid.uuid4()
    mention = _make_mention()
    ext = _make_ext_result()
    cand = _make_candidate(mention.id)

    db = MagicMock()
    r_row = MagicMock()
    r_row.first.return_value = (mention, ext)
    r_cands = MagicMock()
    r_cands.scalars.return_value.all.return_value = [cand]
    db.execute.side_effect = [r_row, r_cands]

    _override_auth(user_id, db)
    try:
        ok = client.get(f"/api/v1/place-resolution/{mention.id}")
    finally:
        app.dependency_overrides.clear()

    assert ok.status_code == 200
    assert ok.json()["id"] == str(mention.id)

    # Cross-user or nonexistent mention -> 404
    db2 = MagicMock()
    r_miss = MagicMock()
    r_miss.first.return_value = None
    db2.execute.return_value = r_miss
    _override_auth(uuid.uuid4(), db2)
    try:
        denied = client.get(f"/api/v1/place-resolution/{mention.id}")
    finally:
        app.dependency_overrides.clear()

    assert denied.status_code == 404


def test_confirm_reuses_place_marks_user_confirmed_and_is_idempotent(monkeypatch) -> None:
    user_id = uuid.uuid4()
    place_id = uuid.uuid4()
    mention = _make_mention()
    cand = _make_candidate(mention.id)
    other = _make_candidate(mention.id, provider_place_id="node/202")

    monkeypatch.setattr(
        confirmation_service,
        "_get_or_create_canonical_place",
        lambda db, c: SimpleNamespace(id=place_id),
    )

    def _run_confirm(candidate_id: uuid.UUID):
        db = MagicMock()
        r_m = MagicMock()
        r_m.scalar_one_or_none.return_value = mention
        r_c = MagicMock()
        r_c.scalars.return_value.all.return_value = [cand, other]
        db.execute.side_effect = [r_m, r_c]
        _override_auth(user_id, db)
        try:
            return client.post(
                f"/api/v1/place-resolution/{mention.id}/confirm",
                json={"candidate_id": str(candidate_id)},
            )
        finally:
            app.dependency_overrides.clear()

    first = _run_confirm(cand.id)
    assert first.status_code == 200
    assert first.json()["resolution_status"] == "resolved"
    assert first.json()["resolved_place_id"] == str(place_id)
    assert first.json()["resolution_source"] == "user_confirmed"
    assert cand.is_selected is True
    assert other.is_selected is False
    assert cand.score_breakdown["resolution_source"] == "user_confirmed"

    # Repeating same confirmation -> idempotent 200 OK
    repeat = _run_confirm(cand.id)
    assert repeat.status_code == 200
    assert repeat.json()["resolved_place_id"] == str(place_id)

    # Confirming a DIFFERENT candidate after resolution -> 409 Conflict
    conflict = _run_confirm(other.id)
    assert conflict.status_code == 409


def test_confirm_rejects_foreign_candidate_and_missing_coordinates() -> None:
    user_id = uuid.uuid4()
    mention = _make_mention()
    no_coords = _make_candidate(mention.id, lat=None, lon=None)

    # Foreign/invalid candidate -> 404
    db1 = MagicMock()
    r_m1 = MagicMock()
    r_m1.scalar_one_or_none.return_value = mention
    r_c1 = MagicMock()
    r_c1.scalars.return_value.all.return_value = [no_coords]
    db1.execute.side_effect = [r_m1, r_c1]
    _override_auth(user_id, db1)
    try:
        foreign = client.post(
            f"/api/v1/place-resolution/{mention.id}/confirm",
            json={"candidate_id": str(uuid.uuid4())},
        )
    finally:
        app.dependency_overrides.clear()
    assert foreign.status_code == 404

    # Missing coordinates -> 422
    db2 = MagicMock()
    r_m2 = MagicMock()
    r_m2.scalar_one_or_none.return_value = mention
    r_c2 = MagicMock()
    r_c2.scalars.return_value.all.return_value = [no_coords]
    db2.execute.side_effect = [r_m2, r_c2]
    _override_auth(user_id, db2)
    try:
        bad_coords = client.post(
            f"/api/v1/place-resolution/{mention.id}/confirm",
            json={"candidate_id": str(no_coords.id)},
        )
    finally:
        app.dependency_overrides.clear()
    assert bad_coords.status_code == 422

    # Extra user_id field rejected -> 422
    _override_auth(user_id, MagicMock())
    try:
        extra_uid = client.post(
            f"/api/v1/place-resolution/{mention.id}/confirm",
            json={"candidate_id": str(no_coords.id), "user_id": str(uuid.uuid4())},
        )
    finally:
        app.dependency_overrides.clear()
    assert extra_uid.status_code == 422


def test_reject_mention_preserves_data_and_is_idempotent() -> None:
    user_id = uuid.uuid4()
    mention = _make_mention()
    cand = _make_candidate(mention.id)

    def _run_reject():
        db = MagicMock()
        r_m = MagicMock()
        r_m.scalar_one_or_none.return_value = mention
        r_c = MagicMock()
        r_c.scalars.return_value.all.return_value = [cand]
        db.execute.side_effect = [r_m, r_c]
        _override_auth(user_id, db)
        try:
            return client.post(f"/api/v1/place-resolution/{mention.id}/reject")
        finally:
            app.dependency_overrides.clear()

    first = _run_reject()
    assert first.status_code == 200
    assert first.json()["resolution_status"] == "rejected"
    assert mention.resolution_status == "rejected"
    assert mention.evidence_snippet == "grabbed coffee at Blue Tokai in Mumbai"
    assert cand.is_selected is False

    # Repeated rejection -> safe idempotent 200 OK
    repeat = _run_reject()
    assert repeat.status_code == 200
    assert repeat.json()["resolution_status"] == "rejected"

    # Cannot reject an already-resolved mention -> 409 Conflict
    resolved_mention = _make_mention(
        resolution_status="resolved",
        resolved_place_id=uuid.uuid4(),
    )
    db3 = MagicMock()
    r_m3 = MagicMock()
    r_m3.scalar_one_or_none.return_value = resolved_mention
    db3.execute.return_value = r_m3
    _override_auth(user_id, db3)
    try:
        conflict = client.post(f"/api/v1/place-resolution/{resolved_mention.id}/reject")
    finally:
        app.dependency_overrides.clear()
    assert conflict.status_code == 409
