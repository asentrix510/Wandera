from __future__ import annotations

from app.workers.celery_app import celery_app


@celery_app.task(name="wandera.diagnostics.ping")
def ping() -> dict[str, str]:
    """Simple diagnostic task to verify Celery worker connectivity."""
    return {
        "status": "ok",
        "service": "wandera-worker",
    }
