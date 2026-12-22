from __future__ import annotations

import uuid
from collections.abc import Generator
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
from kombu.exceptions import OperationalError as KombuOperationalError
from sqlalchemy.exc import IntegrityError

from app.api.deps import get_current_user
from app.db.models.content_source import ContentSource
from app.db.session import get_db
from app.main import app
from app.modules.content.dispatcher import enqueue_content_source_processing
from app.workers.celery_app import celery_app
from app.workers.tasks import content as content_task_module
from app.workers.tasks.content import RetryableProcessingError, process_content_source
from app.workers.tasks.diagnostics import ping

client = TestClient(app)


def test_celery_configuration_and_task_discovery() -> None:
    assert celery_app.conf.task_serializer == "json"
    assert celery_app.conf.accept_content == ["json"]
    assert celery_app.conf.result_serializer == "json"
    assert celery_app.conf.ignore_result is True
    assert celery_app.conf.task_default_queue == "wandera.default"
    assert celery_app.conf.task_time_limit == 120
    assert celery_app.conf.task_soft_time_limit == 90
    assert celery_app.conf.task_acks_late is True

    # Ensure both tasks are registered under the wandera namespace.
    assert "wandera.diagnostics.ping" in celery_app.tasks
    assert "wandera.content.process_content_source" in celery_app.tasks


def test_diagnostic_ping_task_executes() -> None:
    result = ping.apply()
    assert result.successful()
    assert result.result == {"status": "ok", "service": "wandera-worker"}


def test_process_content_source_retry_configuration() -> None:
    task = celery_app.tasks["wandera.content.process_content_source"]
    assert task.max_retries == 3
    assert task.retry_backoff is True
    assert task.retry_jitter is True
    assert RetryableProcessingError in task.autoretry_for


def test_process_content_source_invalid_uuid_is_permanent() -> None:
    result = process_content_source.apply(args=["not-a-uuid"])
    assert result.result == {
        "status": "permanent_error",
        "reason": "invalid_content_source_id",
    }


def _make_fake_session_factory(
    existing_source: Any | None,
    claim_rowcount: int = 1,
) -> tuple[Any, MagicMock]:
    db = MagicMock()
    select_result = MagicMock()
    select_result.scalar_one_or_none.return_value = existing_source

    claim_result = MagicMock()
    claim_result.rowcount = claim_rowcount

    revert_result = MagicMock()
    revert_result.rowcount = 1

    db.execute.side_effect = [select_result, claim_result, revert_result]
    return (lambda: db), db


def test_process_content_source_missing_source_skips_safely(monkeypatch: Any) -> None:
    source_id = uuid.uuid4()
    factory, db = _make_fake_session_factory(existing_source=None)
    monkeypatch.setattr(content_task_module, "get_session_local", lambda: factory)

    result = process_content_source.apply(args=[str(source_id)])
    assert result.result == {
        "status": "not_found",
        "content_source_id": str(source_id),
    }
    db.close.assert_called_once()


def test_process_content_source_duplicate_claim_is_skipped(monkeypatch: Any) -> None:
    source_id = uuid.uuid4()
    fake_source = SimpleNamespace(id=source_id, status="processing")
    factory, db = _make_fake_session_factory(existing_source=fake_source, claim_rowcount=0)
    monkeypatch.setattr(content_task_module, "get_session_local", lambda: factory)

    result = process_content_source.apply(args=[str(source_id)])
    assert result.result == {
        "status": "skipped",
        "reason": "already_claimed_or_not_pending",
        "content_source_id": str(source_id),
    }
    db.rollback.assert_called_once()
    db.close.assert_called_once()


def test_process_content_source_defers_without_marking_extracted(monkeypatch: Any) -> None:
    source_id = uuid.uuid4()
    fake_source = SimpleNamespace(id=source_id, source_type="file", status="pending")
    factory, db = _make_fake_session_factory(existing_source=fake_source, claim_rowcount=1)
    monkeypatch.setattr(content_task_module, "get_session_local", lambda: factory)

    result = process_content_source.apply(args=[str(source_id)])
    assert result.result == {
        "status": "deferred",
        "reason": "file_processing_not_implemented",
        "content_source_id": str(source_id),
    }
    assert db.commit.call_count == 2
    db.close.assert_called_once()


def test_enqueue_handles_redis_unavailable(monkeypatch: Any) -> None:
    def _fail_delay(source_id: str) -> None:
        raise KombuOperationalError("Redis connection refused")

    monkeypatch.setattr(process_content_source, "delay", _fail_delay)
    assert enqueue_content_source_processing(uuid.uuid4()) is False


def test_wan013_dispatches_once_and_survives_redis_outage(monkeypatch: Any) -> None:
    dispatched: list[str] = []

    def _record_delay(source_id: str) -> None:
        dispatched.append(source_id)

    monkeypatch.setattr(process_content_source, "delay", _record_delay)

    class _FakeDB:
        def __init__(self) -> None:
            self.rows: list[ContentSource] = []
            self._pending: ContentSource | None = None

        def add(self, obj: ContentSource) -> None:
            self._pending = obj

        def commit(self) -> None:
            obj = self._pending
            if obj is None:
                return
            for existing in self.rows:
                if (
                    existing.user_id == obj.user_id
                    and existing.idempotency_key == obj.idempotency_key
                ):
                    raise IntegrityError("dup", {}, Exception("unique violation"))
            now = datetime(2026, 12, 22, 12, 0, 0, tzinfo=timezone.utc)
            obj.id = uuid.uuid4()
            obj.created_at = now
            obj.updated_at = now
            self.rows.append(obj)
            self._pending = None

        def rollback(self) -> None:
            self._pending = None

        def refresh(self, obj: ContentSource) -> None:
            return None

        def execute(self, stmt: Any) -> Any:
            params = stmt.compile().params
            match = next(
                (
                    r
                    for r in self.rows
                    if r.user_id == params["user_id_1"]
                    and r.idempotency_key == params["idempotency_key_1"]
                ),
                None,
            )
            res = MagicMock()
            res.scalar_one_or_none.return_value = match
            return res

    db = _FakeDB()
    user = SimpleNamespace(id=uuid.uuid4())

    def _get_db() -> Generator[_FakeDB, None, None]:
        yield db

    app.dependency_overrides[get_db] = _get_db
    app.dependency_overrides[get_current_user] = lambda: user
    try:
        r1 = client.post(
            "/api/v1/content-sources",
            json={"source_type": "text", "raw_text": "Visit Pondicherry"},
            headers={"Idempotency-Key": "celery-key-1"},
        )
        r2 = client.post(
            "/api/v1/content-sources",
            json={"source_type": "text", "raw_text": "Visit Pondicherry"},
            headers={"Idempotency-Key": "celery-key-1"},
        )

        # Simulate Redis outage on a fresh submission: row persists cleanly.
        def _down_delay(source_id: str) -> None:
            raise KombuOperationalError("broker down")

        monkeypatch.setattr(process_content_source, "delay", _down_delay)
        r3 = client.post(
            "/api/v1/content-sources",
            json={"source_type": "text", "raw_text": "Visit Mysore"},
            headers={"Idempotency-Key": "celery-key-2"},
        )
    finally:
        app.dependency_overrides.clear()

    assert r1.status_code == 201
    assert r2.status_code == 200
    assert r1.json()["id"] == r2.json()["id"]
    # Duplicate idempotent submission did NOT enqueue a second task.
    assert dispatched == [r1.json()["id"]]

    # Even with Redis down, r3 is committed and remains 'pending'.
    assert r3.status_code == 201
    assert r3.json()["status"] == "pending"
    assert len(db.rows) == 2
