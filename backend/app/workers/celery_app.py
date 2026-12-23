from __future__ import annotations

from celery import Celery

from app.core.config import settings

celery_app = Celery(
    "wandera",
    broker=settings.redis_url,
    include=[
        "app.workers.tasks.diagnostics",
        "app.workers.tasks.content",
        "app.workers.tasks.resolution",
    ],
)

celery_app.conf.update(
    task_default_queue="wandera.default",
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    ignore_result=True,
    timezone="UTC",
    enable_utc=True,
    task_time_limit=120,
    task_soft_time_limit=90,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
)
