from __future__ import annotations

import uuid
from collections.abc import Generator
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from app.api.deps import get_current_user
from app.db.models.content_source import ContentSource
from app.db.session import get_db
from app.main import app

client = TestClient(app)


class _ScalarResult:
    def __init__(self, values: list[Any]) -> None:
        self._values = values

    def all(self) -> list[Any]:
        return list(self._values)


class _FakeResult:
    def __init__(self, value: Any) -> None:
        self._value = value

    def scalar_one(self) -> Any:
        return self._value

    def scalar_one_or_none(self) -> Any:
        return self._value

    def scalars(self) -> _ScalarResult:
        return _ScalarResult(self._value if isinstance(self._value, list) else [])


class _FakeContentSourceDB:
    """In-memory session double simulating UNIQUE(user_id, idempotency_key)."""

    def __init__(self) -> None:
        self.rows: list[ContentSource] = []
        self._pending: ContentSource | None = None
        self._tick = 0

    def add(self, obj: ContentSource) -> None:
        self._pending = obj

    def commit(self) -> None:
        if self._pending is None:
            return
        obj = self._pending
        for existing in self.rows:
            if (
                existing.user_id == obj.user_id
                and existing.idempotency_key == obj.idempotency_key
            ):
                raise IntegrityError(
                    "INSERT INTO content_sources ...",
                    {},
                    Exception("duplicate key value violates unique constraint"),
                )
        self._tick += 1
        now = datetime(2026, 12, 21, 12, 0, self._tick, tzinfo=timezone.utc)
        obj.id = obj.id or uuid.uuid4()
        obj.created_at = now
        obj.updated_at = now
        self.rows.append(obj)
        self._pending = None

    def rollback(self) -> None:
        self._pending = None

    def refresh(self, obj: ContentSource) -> None:
        return None

    def execute(self, stmt: Any) -> _FakeResult:
        sql = str(stmt)
        params = stmt.compile().params

        if "count(" in sql.lower():
            user_id = next(iter(params.values()))
            return _FakeResult(sum(1 for r in self.rows if r.user_id == user_id))

        if "idempotency_key_1" in params:
            user_id = params["user_id_1"]
            key = params["idempotency_key_1"]
            match = next(
                (r for r in self.rows if r.user_id == user_id and r.idempotency_key == key),
                None,
            )
            return _FakeResult(match)

        if "id_1" in params:
            source_id = params["id_1"]
            user_id = params["user_id_1"]
            match = next(
                (r for r in self.rows if r.id == source_id and r.user_id == user_id),
                None,
            )
            return _FakeResult(match)

        # List query ordered newest-first with limit/offset
        user_id = params["user_id_1"]
        limit = params["param_1"]
        offset = params["param_2"]
        owned = sorted(
            (r for r in self.rows if r.user_id == user_id),
            key=lambda r: r.created_at,
            reverse=True,
        )
        return _FakeResult(owned[offset : offset + limit])


def _make_user(user_id: uuid.UUID | None = None) -> Any:
    return SimpleNamespace(id=user_id or uuid.uuid4())


def _override_deps(db: _FakeContentSourceDB, user: Any) -> None:
    def _get_db() -> Generator[_FakeContentSourceDB, None, None]:
        yield db

    app.dependency_overrides[get_db] = _get_db
    app.dependency_overrides[get_current_user] = lambda: user


def test_endpoints_fail_closed_with_401_without_auth() -> None:
    app.dependency_overrides.clear()
    try:
        r_post = client.post(
            "/api/v1/content-sources",
            json={"source_type": "text", "raw_text": "Visit Hampi"},
            headers={"Idempotency-Key": "k-1"},
        )
        r_list = client.get("/api/v1/content-sources")
        r_get = client.get(f"/api/v1/content-sources/{uuid.uuid4()}")
    finally:
        app.dependency_overrides.clear()

    assert r_post.status_code == 401
    assert r_list.status_code == 401
    assert r_get.status_code == 401


def test_create_valid_text_source() -> None:
    db = _FakeContentSourceDB()
    user = _make_user()
    _override_deps(db, user)
    try:
        response = client.post(
            "/api/v1/content-sources",
            json={
                "source_type": "text",
                "title": "  Goa notes  ",
                "raw_text": "  Try Cafe Bodega in Panjim.  ",
            },
            headers={"Idempotency-Key": "text-key-1"},
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 201
    body = response.json()
    assert body["source_type"] == "text"
    assert body["title"] == "Goa notes"
    assert body["raw_text"] == "Try Cafe Bodega in Panjim."
    assert body["source_url"] is None
    assert body["status"] == "pending"
    assert body["idempotency_key"] == "text-key-1"
    assert body["metadata"] == {}
    assert len(db.rows) == 1
    assert db.rows[0].user_id == user.id


def test_create_valid_url_source() -> None:
    db = _FakeContentSourceDB()
    user = _make_user()
    _override_deps(db, user)
    try:
        response = client.post(
            "/api/v1/content-sources",
            json={
                "source_type": "url",
                "source_url": "https://example.com/travel-guide",
            },
            headers={"Idempotency-Key": "url-key-1"},
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 201
    body = response.json()
    assert body["source_type"] == "url"
    assert body["source_url"] == "https://example.com/travel-guide"
    assert body["raw_text"] is None
    assert body["status"] == "pending"


def test_invalid_url_scheme_and_empty_text_rejected() -> None:
    db = _FakeContentSourceDB()
    user = _make_user()
    _override_deps(db, user)
    try:
        r_ftp = client.post(
            "/api/v1/content-sources",
            json={"source_type": "url", "source_url": "ftp://example.com/file"},
            headers={"Idempotency-Key": "k-ftp"},
        )
        r_js = client.post(
            "/api/v1/content-sources",
            json={"source_type": "url", "source_url": "javascript:alert(1)"},
            headers={"Idempotency-Key": "k-js"},
        )
        r_empty = client.post(
            "/api/v1/content-sources",
            json={"source_type": "text", "raw_text": "   "},
            headers={"Idempotency-Key": "k-empty"},
        )
        r_extra_user_id = client.post(
            "/api/v1/content-sources",
            json={
                "source_type": "text",
                "raw_text": "Valid text",
                "user_id": str(uuid.uuid4()),
            },
            headers={"Idempotency-Key": "k-extra"},
        )
    finally:
        app.dependency_overrides.clear()

    assert r_ftp.status_code == 422
    assert r_js.status_code == 422
    assert r_empty.status_code == 422
    assert r_extra_user_id.status_code == 422
    assert db.rows == []


def test_missing_or_blank_idempotency_key_rejected() -> None:
    db = _FakeContentSourceDB()
    user = _make_user()
    _override_deps(db, user)
    try:
        r_missing = client.post(
            "/api/v1/content-sources",
            json={"source_type": "text", "raw_text": "Valid text"},
        )
        r_blank = client.post(
            "/api/v1/content-sources",
            json={"source_type": "text", "raw_text": "Valid text"},
            headers={"Idempotency-Key": "   "},
        )
    finally:
        app.dependency_overrides.clear()

    assert r_missing.status_code == 422
    assert r_blank.status_code == 422
    assert db.rows == []


def test_duplicate_idempotency_key_returns_existing_and_allows_other_users() -> None:
    db = _FakeContentSourceDB()
    user_a = _make_user()
    user_b = _make_user()

    _override_deps(db, user_a)
    try:
        first = client.post(
            "/api/v1/content-sources",
            json={"source_type": "text", "raw_text": "First submission"},
            headers={"Idempotency-Key": "shared-key"},
        )
        duplicate = client.post(
            "/api/v1/content-sources",
            json={"source_type": "text", "raw_text": "Duplicate submission"},
            headers={"Idempotency-Key": "shared-key"},
        )
    finally:
        app.dependency_overrides.clear()

    _override_deps(db, user_b)
    try:
        other_user = client.post(
            "/api/v1/content-sources",
            json={"source_type": "text", "raw_text": "User B submission"},
            headers={"Idempotency-Key": "shared-key"},
        )
    finally:
        app.dependency_overrides.clear()

    assert first.status_code == 201
    assert duplicate.status_code == 200
    assert duplicate.json()["id"] == first.json()["id"]
    assert duplicate.json()["raw_text"] == "First submission"

    assert other_user.status_code == 201
    assert other_user.json()["id"] != first.json()["id"]
    assert len(db.rows) == 2


def test_list_sources_newest_first_paginated_and_scoped() -> None:
    db = _FakeContentSourceDB()
    user_a = _make_user()
    user_b = _make_user()

    _override_deps(db, user_a)
    try:
        for i in range(3):
            r = client.post(
                "/api/v1/content-sources",
                json={"source_type": "text", "raw_text": f"Note {i}"},
                headers={"Idempotency-Key": f"a-{i}"},
            )
            assert r.status_code == 201
    finally:
        app.dependency_overrides.clear()

    _override_deps(db, user_b)
    try:
        r_b = client.post(
            "/api/v1/content-sources",
            json={"source_type": "text", "raw_text": "Private B"},
            headers={"Idempotency-Key": "b-0"},
        )
        assert r_b.status_code == 201
    finally:
        app.dependency_overrides.clear()

    _override_deps(db, user_a)
    try:
        page = client.get("/api/v1/content-sources?limit=2&offset=0")
    finally:
        app.dependency_overrides.clear()

    assert page.status_code == 200
    body = page.json()
    assert body["total"] == 3
    assert body["limit"] == 2
    assert body["offset"] == 0
    assert [item["raw_text"] for item in body["items"]] == ["Note 2", "Note 1"]


def test_get_source_prevents_cross_user_access_and_handles_missing() -> None:
    db = _FakeContentSourceDB()
    user_a = _make_user()
    user_b = _make_user()

    _override_deps(db, user_a)
    try:
        created = client.post(
            "/api/v1/content-sources",
            json={"source_type": "text", "raw_text": "Secret A"},
            headers={"Idempotency-Key": "a-secret"},
        )
        assert created.status_code == 201
        source_id = created.json()["id"]

        own = client.get(f"/api/v1/content-sources/{source_id}")
        missing = client.get(f"/api/v1/content-sources/{uuid.uuid4()}")
    finally:
        app.dependency_overrides.clear()

    _override_deps(db, user_b)
    try:
        cross_user = client.get(f"/api/v1/content-sources/{source_id}")
    finally:
        app.dependency_overrides.clear()

    assert own.status_code == 200
    assert own.json()["id"] == source_id
    assert missing.status_code == 404
    assert cross_user.status_code == 404
    assert cross_user.json() == {"detail": "Content source not found"}
