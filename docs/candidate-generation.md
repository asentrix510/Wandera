# Wandera — Geographic Candidate Generation (Nominatim / OSM)

**Ticket:** WAN-019  
**Provider:** OpenStreetMap Nominatim Search API (behind replaceable `CandidateProvider` protocol)  
**Attribution:** © OpenStreetMap contributors (`https://www.openstreetmap.org/copyright`)  
**Last updated:** 2026-12-23

---

## 1. Purpose & Boundary

WAN-019 finds **possible** real-world geographic matches for validated, unresolved `place_mentions` and persists them into `place_candidates`.

It explicitly does **not**:
- Rank candidates (`match_score` stays `NULL`).
- Mark any candidate selected (`is_selected` stays `false`).
- Resolve mentions (`resolution_status` stays `'unresolved'`, `resolved_place_id` stays `NULL`).
- Create canonical rows in `places`.

Ranking, user confirmation, and canonical place resolution belong to subsequent tickets (WAN-020+).

---

## 2. Configuration (`backend/.env`)

```env
NOMINATIM_BASE_URL=https://nominatim.openstreetmap.org
NOMINATIM_USER_AGENT=Wandera/0.1 (contact: your-email@example.com)
NOMINATIM_TIMEOUT_SECONDS=10
NOMINATIM_MIN_INTERVAL_SECONDS=1.1
```

### Public Nominatim Usage Policy
- Maximum **1 request per second** (enforced via serialized lock + `NOMINATIM_MIN_INTERVAL_SECONDS=1.1`).
- Must send an identifiable `User-Agent` with app name and contact information.
- No concurrent bulk scraping against the public endpoint.
- Repeated identical queries are cached in-process for the lifetime of the worker instance.
- User input can never override the provider URL.

---

## 3. Search Query Strategy (`app/modules/resolution/query_builder.py`)

Constructs queries from available extracted fields in order:
`raw_name`, `city`, `region`, `country` — deduplicated case-insensitively (e.g., `Jaipur` + `Jaipur` + `India` → `"Jaipur, India"`).
- Blank or punctuation-only names return `None` (no wasted API call).
- Missing location fields are never invented.
- Original `place_mentions.raw_name` is never mutated.

---

## 4. Persistence & Deduplication (`place_candidates`)

- Maps `osm_type`/`osm_id` to stable `provider_place_id` (e.g., `node/123456`).
- Validates latitude (`[-90, 90]`) and longitude (`[-180, 180]`); stores `location` as PostGIS `geography(Point, 4326)` only when both are valid, otherwise `NULL`.
- Deduplicates in-memory within the batch, against existing DB rows, and via `UNIQUE (place_mention_id, provider, provider_place_id)`.
- One mention's transient/permanent failure never blocks unrelated mentions in the same extraction result.
- No database session or transaction is kept open during HTTP calls to Nominatim.

---

## 5. Error Handling

- **Transient** (`httpx.TimeoutException`, `httpx.TransportError`, HTTP `408`/`429`/`5xx`): mapped to `ProviderTransientError` (eligible for bounded Celery autoretry with exponential backoff + jitter).
- **Permanent** (other HTTP `4xx`, invalid JSON, non-array payload): mapped to `ProviderPermanentError` (logged and skipped without retrying).

---

## 6. Running Tests

All tests use mocked Nominatim HTTP responses and require no live network calls:

```powershell
cd C:\Users\karsn\Wandera\backend
.\.venv\Scripts\pytest.exe -v tests/test_candidate_generation.py
```

---

## 7. OpenStreetMap Attribution

Geographic search results are powered by OpenStreetMap data via Nominatim.  
Data © **OpenStreetMap contributors**, available under the Open Database License (ODbL). See https://www.openstreetmap.org/copyright.
