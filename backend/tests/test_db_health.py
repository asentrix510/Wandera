from collections.abc import Generator
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app.db.session import get_db
from app.main import app

client = TestClient(app)


class _HealthySession:
    def execute(self, statement: Any) -> int:
        return 1


class _FailingSession:
    def execute(self, statement: Any) -> Any:
        raise OperationalError(
            "SELECT 1",
            {},
            Exception("password authentication failed for secret_value"),
        )


def test_db_health_check_success() -> None:
    def override_get_db() -> Generator[_HealthySession, None, None]:
        yield _HealthySession()

    app.dependency_overrides[get_db] = override_get_db
    try:
        response = client.get("/api/v1/db/health")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json() == {
        "status": "healthy",
        "database": "connected",
    }


def test_db_health_check_unavailable_hides_details() -> None:
    def override_get_db() -> Generator[_FailingSession, None, None]:
        yield _FailingSession()

    app.dependency_overrides[get_db] = override_get_db
    try:
        response = client.get("/api/v1/db/health")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 503
    assert response.json() == {"detail": "Database is unavailable"}
    assert "secret_value" not in response.text
    assert "password" not in response.text
