from __future__ import annotations

import uuid
from collections.abc import Generator
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from app.core import security
from app.core.security import (
    JWT_ALGORITHM,
    InvalidTokenError,
    create_access_token,
    decode_access_token,
    verify_password,
)
from app.db.models.content_source import ContentSource
from app.db.models.user import User
from app.db.session import get_db
from app.main import app

TEST_JWT_SECRET = "test-secret-key-with-at-least-32-characters-long"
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


class _FakeAuthDB:
    """In-memory session double for User and ContentSource auth integration tests."""

    def __init__(self) -> None:
        self.users: list[User] = []
        self.sources: list[ContentSource] = []
        self._pending: Any = None
        self._tick = 0

    def add(self, obj: Any) -> None:
        self._pending = obj

    def commit(self) -> None:
        if self._pending is None:
            return
        obj = self._pending
        self._tick += 1
        now = datetime(2026, 12, 22, 12, 0, self._tick, tzinfo=timezone.utc)

        if isinstance(obj, User):
            for existing in self.users:
                if existing.email.lower() == obj.email.lower():
                    raise IntegrityError(
                        "INSERT INTO users ...",
                        {},
                        Exception("duplicate key violates uq_users_email_lower"),
                    )
            obj.id = obj.id or uuid.uuid4()
            obj.created_at = now
            obj.updated_at = now
            self.users.append(obj)
        elif isinstance(obj, ContentSource):
            for existing in self.sources:
                if (
                    existing.user_id == obj.user_id
                    and existing.idempotency_key == obj.idempotency_key
                ):
                    raise IntegrityError(
                        "INSERT INTO content_sources ...",
                        {},
                        Exception("duplicate key violates unique constraint"),
                    )
            obj.id = obj.id or uuid.uuid4()
            obj.created_at = now
            obj.updated_at = now
            self.sources.append(obj)

        self._pending = None

    def rollback(self) -> None:
        self._pending = None

    def refresh(self, obj: Any) -> None:
        return None

    def execute(self, stmt: Any) -> _FakeResult:
        sql = str(stmt)
        params = stmt.compile().params

        if "FROM users" in sql:
            if "lower(" in sql.lower():
                email = next(iter(params.values()))
                match = next((u for u in self.users if u.email.lower() == email), None)
                return _FakeResult(match)
            user_id = next(iter(params.values()))
            match = next((u for u in self.users if u.id == user_id), None)
            return _FakeResult(match)

        if "count(" in sql.lower():
            user_id = next(iter(params.values()))
            return _FakeResult(sum(1 for r in self.sources if r.user_id == user_id))

        if "idempotency_key_1" in params:
            user_id = params["user_id_1"]
            key = params["idempotency_key_1"]
            match = next(
                (r for r in self.sources if r.user_id == user_id and r.idempotency_key == key),
                None,
            )
            return _FakeResult(match)

        if "id_1" in params:
            source_id = params["id_1"]
            user_id = params["user_id_1"]
            match = next(
                (r for r in self.sources if r.id == source_id and r.user_id == user_id),
                None,
            )
            return _FakeResult(match)

        user_id = params["user_id_1"]
        limit = params["param_1"]
        offset = params["param_2"]
        owned = sorted(
            (r for r in self.sources if r.user_id == user_id),
            key=lambda r: r.created_at,
            reverse=True,
        )
        return _FakeResult(owned[offset : offset + limit])


@pytest.fixture
def fake_secret(monkeypatch: pytest.MonkeyPatch) -> str:
    patched = replace(
        security.settings,
        jwt_secret_key=TEST_JWT_SECRET,
        jwt_access_token_expire_minutes=30,
    )
    monkeypatch.setattr(security, "settings", patched)
    return TEST_JWT_SECRET


def _override_db(db: _FakeAuthDB) -> None:
    def _get_db() -> Generator[_FakeAuthDB, None, None]:
        yield db

    app.dependency_overrides[get_db] = _get_db


def test_register_success_hashes_password_and_hides_hash(fake_secret: str) -> None:
    db = _FakeAuthDB()
    _override_db(db)
    try:
        response = client.post(
            "/api/v1/auth/register",
            json={
                "email": "  Alice@Example.COM  ",
                "password": "StrongPassword123!",
                "display_name": "  Alice  ",
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 201
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == 1800
    assert body["user"]["email"] == "alice@example.com"
    assert body["user"]["display_name"] == "Alice"
    assert body["user"]["is_active"] is True
    assert "password_hash" not in body["user"]
    assert "password" not in body["user"]

    stored = db.users[0]
    assert stored.password_hash != "StrongPassword123!"
    assert stored.password_hash.startswith("$argon2id$")
    assert verify_password("StrongPassword123!", stored.password_hash) is True


def test_register_duplicate_email_case_insensitive_returns_409(fake_secret: str) -> None:
    db = _FakeAuthDB()
    _override_db(db)
    try:
        first = client.post(
            "/api/v1/auth/register",
            json={
                "email": "alice@example.com",
                "password": "StrongPassword123!",
                "display_name": "Alice",
            },
        )
        dup = client.post(
            "/api/v1/auth/register",
            json={
                "email": "ALICE@EXAMPLE.COM",
                "password": "AnotherPassword123!",
                "display_name": "Alice Two",
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert first.status_code == 201
    assert dup.status_code == 409
    assert len(db.users) == 1


def test_register_invalid_email_and_weak_password(fake_secret: str) -> None:
    db = _FakeAuthDB()
    _override_db(db)
    try:
        bad_email = client.post(
            "/api/v1/auth/register",
            json={
                "email": "not-an-email",
                "password": "StrongPassword123!",
                "display_name": "Alice",
            },
        )
        short_pw = client.post(
            "/api/v1/auth/register",
            json={
                "email": "alice@example.com",
                "password": "short",
                "display_name": "Alice",
            },
        )
        blank_pw = client.post(
            "/api/v1/auth/register",
            json={
                "email": "alice@example.com",
                "password": "        ",
                "display_name": "Alice",
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert bad_email.status_code == 422
    assert short_pw.status_code == 422
    assert blank_pw.status_code == 422
    assert db.users == []


def test_login_success_wrong_password_unknown_email_and_inactive(fake_secret: str) -> None:
    db = _FakeAuthDB()
    _override_db(db)
    try:
        client.post(
            "/api/v1/auth/register",
            json={
                "email": "alice@example.com",
                "password": "StrongPassword123!",
                "display_name": "Alice",
            },
        )
        ok = client.post(
            "/api/v1/auth/login",
            json={"email": "ALICE@example.com", "password": "StrongPassword123!"},
        )
        wrong_pw = client.post(
            "/api/v1/auth/login",
            json={"email": "alice@example.com", "password": "WrongPassword!"},
        )
        unknown = client.post(
            "/api/v1/auth/login",
            json={"email": "nobody@example.com", "password": "StrongPassword123!"},
        )

        db.users[0].is_active = False
        inactive = client.post(
            "/api/v1/auth/login",
            json={"email": "alice@example.com", "password": "StrongPassword123!"},
        )
    finally:
        app.dependency_overrides.clear()

    assert ok.status_code == 200
    assert ok.json()["token_type"] == "bearer"
    assert ok.json()["expires_in"] == 1800

    assert wrong_pw.status_code == 401
    assert unknown.status_code == 401
    assert wrong_pw.json() == unknown.json() == {"detail": "Invalid email or password"}

    assert inactive.status_code == 403


def test_jwt_validation_edge_cases(fake_secret: str) -> None:
    uid = uuid.uuid4()
    token, expires_in = create_access_token(uid)
    assert expires_in == 1800
    assert decode_access_token(token) == uid

    # Expired token
    expired, _ = create_access_token(uid, expires_delta=timedelta(seconds=-10))
    with pytest.raises(InvalidTokenError):
        decode_access_token(expired)

    # Wrong signature
    wrong_sig = jwt.encode(
        {
            "sub": str(uid),
            "iat": int(datetime.now(timezone.utc).timestamp()),
            "exp": int((datetime.now(timezone.utc) + timedelta(minutes=5)).timestamp()),
        },
        "a-different-secret-key-that-is-also-long-enough",
        algorithm=JWT_ALGORITHM,
    )
    with pytest.raises(InvalidTokenError):
        decode_access_token(wrong_sig)

    # Malformed token
    with pytest.raises(InvalidTokenError):
        decode_access_token("not.a.jwt")

    # Non-UUID subject
    bad_sub = jwt.encode(
        {
            "sub": "not-a-uuid",
            "iat": int(datetime.now(timezone.utc).timestamp()),
            "exp": int((datetime.now(timezone.utc) + timedelta(minutes=5)).timestamp()),
        },
        fake_secret,
        algorithm=JWT_ALGORITHM,
    )
    with pytest.raises(InvalidTokenError):
        decode_access_token(bad_sub)


def test_missing_or_short_jwt_secret_fails_safely(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        security,
        "settings",
        replace(security.settings, jwt_secret_key="too-short"),
    )
    with pytest.raises(RuntimeError):
        create_access_token(uuid.uuid4())


def test_auth_me_and_content_source_isolation_with_real_jwt(fake_secret: str) -> None:
    db = _FakeAuthDB()
    _override_db(db)
    try:
        # Missing & invalid token rejected with 401 + Bearer challenge
        no_token = client.get("/api/v1/auth/me")
        bad_token = client.get(
            "/api/v1/auth/me",
            headers={"Authorization": "Bearer invalid-token"},
        )

        reg_a = client.post(
            "/api/v1/auth/register",
            json={
                "email": "a@example.com",
                "password": "PasswordA123!",
                "display_name": "User A",
            },
        )
        reg_b = client.post(
            "/api/v1/auth/register",
            json={
                "email": "b@example.com",
                "password": "PasswordB123!",
                "display_name": "User B",
            },
        )
        token_a = reg_a.json()["access_token"]
        token_b = reg_b.json()["access_token"]

        me_a = client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {token_a}"},
        )

        created_a = client.post(
            "/api/v1/content-sources",
            json={"source_type": "text", "raw_text": "User A secret notes"},
            headers={
                "Authorization": f"Bearer {token_a}",
                "Idempotency-Key": "src-a-1",
            },
        )
        source_a_id = created_a.json()["id"]

        own_a = client.get(
            f"/api/v1/content-sources/{source_a_id}",
            headers={"Authorization": f"Bearer {token_a}"},
        )
        cross_b = client.get(
            f"/api/v1/content-sources/{source_a_id}",
            headers={"Authorization": f"Bearer {token_b}"},
        )
        list_b = client.get(
            "/api/v1/content-sources",
            headers={"Authorization": f"Bearer {token_b}"},
        )
    finally:
        app.dependency_overrides.clear()

    assert no_token.status_code == 401
    assert no_token.headers.get("www-authenticate") == "Bearer"
    assert bad_token.status_code == 401
    assert bad_token.headers.get("www-authenticate") == "Bearer"

    assert me_a.status_code == 200
    assert me_a.json()["email"] == "a@example.com"
    assert "password_hash" not in me_a.json()

    assert created_a.status_code == 201
    assert own_a.status_code == 200
    assert cross_b.status_code == 404
    assert list_b.status_code == 200
    assert list_b.json()["items"] == []
