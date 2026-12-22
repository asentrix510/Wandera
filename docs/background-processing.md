# Wandera — Background Processing (Celery + Redis)

**Ticket:** WAN-015 (Foundation Only)  
**Broker:** Redis 7 (`redis://localhost:6380/0` in local Docker Compose)  
**Source of truth:** PostgreSQL 17 + PostGIS 3.5  
**Last updated:** 2026-12-22

---

## 1. Architecture

FastAPI and Celery run as **separate processes**:

```text
Client
  │  POST /api/v1/content-sources
  ▼
FastAPI API Process ──commit──▶ PostgreSQL (authoritative state)
  │
  │  delay(content_source_id)  [best-effort after commit]
  ▼
Redis Broker (wandera.default queue)
  │
  ▼
Celery Worker Process ──read/update──▶ PostgreSQL
```

- **Redis broker role:** Carries lightweight JSON task messages (`content_source_id` UUID strings only). Redis is **not** used as authoritative storage for business results (`ignore_result=True`).
- **Task namespace:** All tasks live under the `wandera.*` namespace (e.g., `wandera.diagnostics.ping`, `wandera.content.process_content_source`).
- **Serialization:** Strict JSON only (`task_serializer="json"`, `accept_content=["json"]`, `result_serializer="json"`). Never pass raw user content, passwords, or JWTs in task payloads.
- **Timeouts & reliability:** `task_soft_time_limit=90s`, `task_time_limit=120s`, `task_acks_late=True`, `task_reject_on_worker_lost=True`, `worker_prefetch_multiplier=1`.

---

## 2. Starting the Worker (Windows CMD)

Ensure Redis is running (`docker compose -f infrastructure/docker-compose.yml up -d`), then open a **separate** Windows CMD window:

```cmd
cd /d C:\Users\karsn\Wandera\backend
.venv\Scripts\activate.bat
celery -A app.workers.celery_app:celery_app worker --loglevel=info --pool=solo
```

> **Note:** `--pool=solo` is required on Windows because Celery's default `prefork` pool is not supported natively on Windows.

To test the worker with the diagnostic task from another CMD window:

```cmd
cd /d C:\Users\karsn\Wandera\backend
.venv\Scripts\activate.bat
python -c "from app.workers.tasks.diagnostics import ping; print(ping.delay().id)"
```

---

## 3. Task Registration & Dispatch

Tasks are discovered via `include=[...]` in `backend/app/workers/celery_app.py`:
- `app.workers.tasks.diagnostics` → `wandera.diagnostics.ping`
- `app.workers.tasks.content` → `wandera.content.process_content_source`

When `POST /api/v1/content-sources` creates a **new** row (`created=True`):
1. `create_content_source(...)` persists and **commits** the row in PostgreSQL with `status='pending'`.
2. Only after commit succeeds does `enqueue_content_source_processing(source.id)` call `process_content_source.delay(str(source.id))`.
3. Duplicate idempotent submissions (`created=False`) return `200 OK` with the existing row and do **not** enqueue another job.

---

## 4. Retry & Idempotency Strategy

- **Task payload:** Only `content_source_id` (UUID string). The worker fetches the record directly from PostgreSQL and never trusts a client-supplied `user_id`.
- **Concurrent claim guard:** The task executes a conditional update (`WHERE id = :id AND status = 'pending'`). If `rowcount == 0`, another worker already claimed it (or it is not pending), so the duplicate task returns `skipped`.
- **Transient vs. permanent failures:**
  - Transient errors (`RetryableProcessingError`, `sqlalchemy.exc.OperationalError`) trigger automatic retry (`max_retries=3`, exponential backoff, jitter, max 300s).
  - Permanent errors (invalid UUID format, missing `content_source` row) do **not** retry.
- **No false success:** Actual URL fetching, extraction, and Groq calls are deferred to later tickets. The foundation task reverts `status` back to `'pending'` and returns `status="deferred"` instead of marking the source `'extracted'`.

---

## 5. Known Limitations & Commit/Publish Failure Window

Because PostgreSQL commit and Redis `delay()` are two separate network calls, **this design does not guarantee exactly-once or atomic delivery**:
- If the API process crashes or Redis is unreachable **after** PostgreSQL commits and **before** Redis accepts the task message, the `content_sources` row remains safely persisted in PostgreSQL with `status='pending'`, but no task is queued until retried or swept later.
- Conversely, if Redis delivers a message more than once (e.g., worker crash with `task_acks_late=True`), the conditional claim in PostgreSQL keeps execution idempotent.

**Future improvement:** When stronger delivery guarantees are required, introduce a **transactional outbox** table (write the outbox event in the same PostgreSQL transaction as `content_sources`, then publish from a separate poller/relay worker) and a periodic sweeper for stale `pending` rows.
