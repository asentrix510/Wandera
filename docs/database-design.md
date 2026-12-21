# Wandera — Database Design

**Status:** Proposed (WAN-006 — Design Only)  
**Database Engine:** PostgreSQL 17 + PostGIS 3.5  
**ORM / Migrations:** SQLAlchemy 2.x + Alembic  
**Last updated:** 2026-12-21

> [!NOTE]
> This document defines the logical and physical database schema before any ORM models or Alembic migrations are created. No tables are created by this ticket.

---

## 1. Design Principles

1. **UUID primary keys:** Use `uuid` (`gen_random_uuid()` or application-generated UUIDv4) for all primary keys. UUIDs avoid exposing sequential record counts, work safely with offline/async workflows, and allow idempotent reference generation.
2. **Foreign key integrity:** Enforce all relationships with database-level foreign keys and explicit `ON DELETE` rules. Do not rely solely on application code to prevent orphaned rows.
3. **Explicit ownership and tenant isolation:** Every user-owned table carries a `user_id` foreign key (directly or via a strictly owned parent). All queries for user-scoped resources must filter by the authenticated `user_id`.
4. **Constraints and targeted indexes:** Use `UNIQUE`, `CHECK`, and `NOT NULL` constraints to protect invariants in the database. Add B-tree indexes for foreign keys and hot filters, and GiST indexes for PostGIS spatial columns.
5. **UTC timestamps:** Store all timestamps as `timestamptz` (UTC). Never store naive `timestamp` values. Include `created_at` on all entities and `updated_at` on mutable entities.
6. **Purposeful JSONB:** Use PostgreSQL `jsonb` only for genuinely flexible, semi-structured data (e.g., raw provider payloads, model extraction metadata, flexible travel preferences). Keep queryable, relational, and constrained fields in typed columns.
7. **PostGIS for geography:** Store verified geographic coordinates as `geography(Point, 4326)` in PostGIS. Use PostGIS functions for distance, radius, and boundary queries rather than hand-rolled math or LLM estimates.
8. **Avoid unnecessary duplication:** Normalize shared data (`places`, `place_categories`) and avoid duplicating derived columns such as separate `latitude`/`longitude` columns alongside `geography(Point, 4326)`.

---

## 2. Logical Entities and Proposed Fields

### 2.1 User Management

#### `users`
- **Purpose:** Stores user account credentials, identity, and lifecycle status.
- **Primary key:** `id`
- **Timestamps:** `created_at`, `updated_at`

| Column | Type | Null | Constraints / Notes |
|---|---|---|---|
| `id` | `uuid` | NO | PK |
| `email` | `varchar(320)` | NO | Stored normalized (lowercase/trimmed) |
| `password_hash` | `text` | NO | Argon2id or bcrypt hash; never plaintext |
| `display_name` | `varchar(120)` | NO | User-facing name |
| `is_active` | `boolean` | NO | Default `true` |
| `created_at` | `timestamptz` | NO | Default `now()` |
| `updated_at` | `timestamptz` | NO | Default `now()` |

- **Foreign keys:** None.
- **Unique constraints:** Case-insensitive uniqueness enforced via functional unique index (below), paired with write-time lowercase/trim normalization in the application.
- **Important indexes:** `CREATE UNIQUE INDEX uq_users_email_lower ON users (lower(email));`.

---

#### `user_preferences`
- **Purpose:** Stores per-user travel, planning, and unit preferences separately from authentication credentials.
- **Primary key:** `id`
- **Timestamps:** `created_at`, `updated_at`

| Column | Type | Null | Constraints / Notes |
|---|---|---|---|
| `id` | `uuid` | NO | PK |
| `user_id` | `uuid` | NO | FK → `users.id` (`ON DELETE CASCADE`) |
| `default_transport_mode` | `varchar(32)` | YES | e.g., `walking`, `driving`, `cycling`, `transit` |
| `budget_level` | `varchar(16)` | YES | e.g., `low`, `medium`, `high` |
| `distance_unit` | `varchar(8)` | NO | Default `'km'`; `CHECK (distance_unit IN ('km', 'mi'))` |
| `timezone` | `varchar(64)` | NO | Default `'UTC'` (IANA timezone name) |
| `preferred_categories` | `jsonb` | NO | Default `'[]'::jsonb` |
| `extra_settings` | `jsonb` | NO | Default `'{}'::jsonb` for non-relational UI/planner settings |
| `created_at` | `timestamptz` | NO | Default `now()` |
| `updated_at` | `timestamptz` | NO | Default `now()` |

- **Unique constraints:** `UNIQUE (user_id)` (enforces 1:1 with `users`).
- **Important indexes:** Unique index on `user_id`.

---

### 2.2 Content Ingestion and Extraction

#### `content_sources`
- **Purpose:** Records original user-submitted travel content (text, URL, or future media reference) and its ingestion lifecycle.
- **Primary key:** `id`
- **Timestamps:** `created_at`, `updated_at`

| Column | Type | Null | Constraints / Notes |
|---|---|---|---|
| `id` | `uuid` | NO | PK |
| `user_id` | `uuid` | NO | FK → `users.id` (`ON DELETE CASCADE`) |
| `source_type` | `varchar(24)` | NO | `CHECK (source_type IN ('text', 'url', 'file'))` |
| `title` | `varchar(255)` | YES | Optional user-supplied or parsed title |
| `raw_text` | `text` | YES | Submitted or fetched text content |
| `source_url` | `text` | YES | Original URL when `source_type = 'url'` |
| `storage_key` | `text` | YES | Object/file reference for future uploads |
| `idempotency_key` | `varchar(128)` | NO | Hash/key preventing duplicate ingestion per user |
| `status` | `varchar(24)` | NO | Default `'pending'`; `CHECK (status IN ('pending', 'processing', 'extracted', 'failed'))` |
| `error_message` | `text` | YES | Sanitized processing failure summary (never secrets) |
| `metadata` | `jsonb` | NO | Default `'{}'::jsonb` (e.g., content length, mime type) |
| `created_at` | `timestamptz` | NO | Default `now()` |
| `updated_at` | `timestamptz` | NO | Default `now()` |

- **Unique constraints:** `UNIQUE (user_id, idempotency_key)`.
- **Important indexes:** `(user_id, created_at DESC)`, `(status)` for worker polling/monitoring.
- **Payload integrity (`CHECK` constraint):**
  ```sql
  CHECK (
    (source_type = 'text' AND raw_text IS NOT NULL AND btrim(raw_text) <> '' AND source_url IS NULL AND storage_key IS NULL)
    OR (source_type = 'url' AND source_url IS NOT NULL AND btrim(source_url) <> '' AND storage_key IS NULL)
    OR (source_type = 'file' AND storage_key IS NOT NULL AND btrim(storage_key) <> '' AND source_url IS NULL)
  )
  ```
- **Secondary payload rules (enforced by the `CHECK` constraint above):**
  - `source_type = 'text'`: `raw_text` required; `source_url` and `storage_key` must be `NULL`.
  - `source_type = 'url'`: `source_url` required; `storage_key` must be `NULL`; `raw_text` **may** be populated after fetching page content.
  - `source_type = 'file'`: `storage_key` required; `source_url` must be `NULL`; `raw_text` **may** be populated after parsing/OCR/transcription.

---

#### `extraction_results`
- **Purpose:** Captures one execution of the extraction pipeline against a `content_source`, preserving model provenance, validation status, and token/latency metadata for re-runs and evaluation.
- **Primary key:** `id`
- **Timestamps:** `created_at`

| Column | Type | Null | Constraints / Notes |
|---|---|---|---|
| `id` | `uuid` | NO | PK |
| `content_source_id` | `uuid` | NO | FK → `content_sources.id` (`ON DELETE CASCADE`) |
| `provider` | `varchar(64)` | NO | e.g., `'groq'` |
| `model_name` | `varchar(128)` | NO | Exact model identifier used for extraction |
| `prompt_version` | `varchar(32)` | NO | Supports evaluation comparisons across prompt changes |
| `status` | `varchar(24)` | NO | `CHECK (status IN ('valid', 'partial', 'invalid', 'failed'))` |
| `raw_response` | `jsonb` | YES | Structured model output prior to downstream resolution |
| `validation_errors` | `jsonb` | NO | Default `'[]'::jsonb` (Pydantic validation issues, if any) |
| `latency_ms` | `integer` | YES | `CHECK (latency_ms >= 0)` |
| `token_usage` | `jsonb` | NO | Default `'{}'::jsonb` (prompt/completion/total tokens) |
| `created_at` | `timestamptz` | NO | Default `now()` |

- **Unique constraints:** None (multiple extraction attempts per source are allowed for retries or prompt upgrades).
- **Important indexes:** `(content_source_id, created_at DESC)`, `(status)`.

---

#### `place_mentions`
- **Purpose:** Represents an individual unverified location mention extracted from an `extraction_result`, along with textual evidence and resolution state.
- **Primary key:** `id`
- **Timestamps:** `created_at`, `updated_at`

| Column | Type | Null | Constraints / Notes |
|---|---|---|---|
| `id` | `uuid` | NO | PK |
| `extraction_result_id` | `uuid` | NO | FK → `extraction_results.id` (`ON DELETE CASCADE`) |
| `raw_name` | `varchar(255)` | NO | Place name exactly as extracted |
| `normalized_name` | `varchar(255)` | NO | Lowercased/normalized name for matching |
| `category_hint` | `varchar(64)` | YES | Model-suggested category (unverified) |
| `location_context` | `varchar(255)` | YES | Surrounding context (e.g., city/neighborhood from text) |
| `evidence_snippet` | `text` | YES | Exact excerpt from `content_sources` supporting the mention |
| `extraction_confidence` | `numeric(4,3)` | YES | `CHECK (extraction_confidence >= 0 AND extraction_confidence <= 1)` |
| `resolution_status` | `varchar(24)` | NO | Default `'unresolved'`; `CHECK (resolution_status IN ('unresolved', 'needs_review', 'resolved', 'rejected'))` |
| `resolved_place_id` | `uuid` | YES | FK → `places.id` (`ON DELETE RESTRICT`); set only after verification |
| `created_at` | `timestamptz` | NO | Default `now()` |
| `updated_at` | `timestamptz` | NO | Default `now()` |

- **Unique constraints:** None (the same name can legitimately appear multiple times in one source with different context or branches).
- **Important indexes:** `(extraction_result_id)`, `(resolution_status)`, `(resolved_place_id)`, `(normalized_name)`.
- **Invariant:** `CHECK ((resolution_status = 'resolved' AND resolved_place_id IS NOT NULL) OR (resolution_status <> 'resolved' AND resolved_place_id IS NULL))` ensures `resolution_status = 'resolved'` if and only if `resolved_place_id IS NOT NULL`. All other statuses (`unresolved`, `needs_review`, `rejected`) require `resolved_place_id` to be `NULL`.

---

#### `place_candidates`
- **Purpose:** Stores possible real-world geographic matches returned by external providers (e.g., OSM/Nominatim, Overpass) for a given `place_mention`, with deterministic ranking scores and provenance.
- **Primary key:** `id`
- **Timestamps:** `created_at`

| Column | Type | Null | Constraints / Notes |
|---|---|---|---|
| `id` | `uuid` | NO | PK |
| `place_mention_id` | `uuid` | NO | FK → `place_mentions.id` (`ON DELETE CASCADE`) |
| `matched_place_id` | `uuid` | YES | FK → `places.id` (`ON DELETE SET NULL`); set if this provider identity already exists in `places` |
| `provider` | `varchar(32)` | NO | e.g., `'nominatim'`, `'overpass'` |
| `provider_place_id` | `varchar(128)` | NO | Stable external identifier (e.g., OSM type + ID like `node/123456`) |
| `display_name` | `varchar(500)` | NO | Full label returned by provider |
| `formatted_address` | `text` | YES | Structured/formatted address |
| `location` | `geography(Point, 4326)` | YES | Provider-supplied coordinates (WGS 84); `NULL` when provider omits usable coordinates |
| `match_score` | `numeric(4,3)` | YES | Deterministic ranking score `CHECK (match_score >= 0 AND match_score <= 1)` |
| `score_breakdown` | `jsonb` | NO | Default `'{}'::jsonb` (name/context/category similarity components) |
| `is_selected` | `boolean` | NO | Default `false`; marks the accepted candidate |
| `raw_payload` | `jsonb` | NO | Default `'{}'::jsonb` (provider response snapshot for auditability) |
| `created_at` | `timestamptz` | NO | Default `now()` |

- **Unique constraints:** `UNIQUE (place_mention_id, provider, provider_place_id)` (prevents duplicate candidate entries for the same mention and external entity).
- **Important indexes:** `(place_mention_id, match_score DESC)`, `(provider, provider_place_id)`, GiST index on `location` (for non-null candidate coordinates when queried spatially).
- **Note:** A partial unique index `UNIQUE (place_mention_id) WHERE is_selected = true` enforces that at most one candidate can be selected per mention.
- **Coordinate nullability:** `place_candidates.location` is nullable because external providers may return partial matches without usable coordinates. Retaining those candidates preserves auditability and review context. By contrast, `places.location` is `NOT NULL`: a candidate without valid coordinates cannot be promoted into a verified canonical `places` row.

---

### 2.3 Geographic Knowledge

#### `place_categories`
- **Purpose:** Canonical taxonomy of place categories (e.g., restaurant, cafe, museum, viewpoint) used for filtering, preference matching, and candidate ranking.
- **Primary key:** `id`
- **Timestamps:** `created_at`, `updated_at`

| Column | Type | Null | Constraints / Notes |
|---|---|---|---|
| `id` | `uuid` | NO | PK |
| `slug` | `varchar(64)` | NO | Machine-readable key (e.g., `'cafe'`, `'historical_site'`) |
| `name` | `varchar(100)` | NO | Human-readable label |
| `parent_category_id` | `uuid` | YES | Self-FK → `place_categories.id` (`ON DELETE SET NULL`) for optional hierarchy |
| `created_at` | `timestamptz` | NO | Default `now()` |
| `updated_at` | `timestamptz` | NO | Default `now()` |

- **Unique constraints:** `UNIQUE (slug)`.
- **Important indexes:** Unique index on `slug`, B-tree index on `parent_category_id`.
- **Single-category initial scope:** Each `places` row currently references at most one `category_id`. This keeps early queries and filters simple. If multi-category tagging is required later (e.g., a venue that is both a cafe and a bakery), introduce a `place_category_assignments` many-to-many table in a future migration.

---

#### `places`
- **Purpose:** Global catalog of canonical, **verified** geographic entities backed by an external geographic provider identity. Shared across users so the same real-world branch is not duplicated, while keeping personal data in `user_places`.
- **Primary key:** `id`
- **Timestamps:** `created_at`, `updated_at`

| Column | Type | Null | Constraints / Notes |
|---|---|---|---|
| `id` | `uuid` | NO | PK |
| `provider` | `varchar(32)` | NO | e.g., `'nominatim'`, `'overpass'`, `'manual_verified'` |
| `provider_place_id` | `varchar(128)` | NO | Stable external identity (keeps distinct branches separate) |
| `name` | `varchar(255)` | NO | Canonical place name |
| `category_id` | `uuid` | YES | FK → `place_categories.id` (`ON DELETE SET NULL`) |
| `location` | `geography(Point, 4326)` | NO | Verified PostGIS coordinates (longitude, latitude in WGS 84) |
| `formatted_address` | `text` | YES | Full address |
| `city` | `varchar(120)` | YES | Indexed for fast city-level filtering |
| `region` | `varchar(120)` | YES | State/province |
| `country_code` | `char(2)` | YES | ISO 3166-1 alpha-2 code (e.g., `'IN'`) |
| `opening_hours` | `jsonb` | YES | Structured verified hours; `NULL` when unknown (never fabricated) |
| `external_metadata` | `jsonb` | NO | Default `'{}'::jsonb` (OSM tags, website, etc.) |
| `verification_status` | `varchar(24)` | NO | Default `'verified'`; `CHECK (verification_status IN ('verified', 'deprecated'))` |
| `verified_at` | `timestamptz` | NO | When geographic identity was verified |
| `last_refreshed_at` | `timestamptz` | YES | Last time provider data was refreshed |
| `created_at` | `timestamptz` | NO | Default `now()` |
| `updated_at` | `timestamptz` | NO | Default `now()` |

- **Unique constraints:** `UNIQUE (provider, provider_place_id)`.
- **Deletion policy:** Canonical places should generally be marked `verification_status = 'deprecated'` rather than physically deleted so historical mentions, saved places, and itineraries remain valid.
- **Important indexes:**
  - GiST index on `location` (for `ST_DWithin` / nearby queries).
  - `(country_code, city)` for geographic filtering.
  - `(category_id)`.
  - `(lower(name))` (optional trigram `pg_trgm` index later for fuzzy search).

---

#### `user_places`
- **Purpose:** Represents a user's personal relationship with a canonical verified place (notes, visited status, personal rating, provenance). Separates user-owned data from the global `places` catalog.
- **Primary key:** `id`
- **Timestamps:** `created_at`, `updated_at`

| Column | Type | Null | Constraints / Notes |
|---|---|---|---|
| `id` | `uuid` | NO | PK |
| `user_id` | `uuid` | NO | FK → `users.id` (`ON DELETE CASCADE`) |
| `place_id` | `uuid` | NO | FK → `places.id` (`ON DELETE RESTRICT`) |
| `source_mention_id` | `uuid` | YES | FK → `place_mentions.id` (`ON DELETE SET NULL`) for provenance *(added in Migration 4)* |
| `personal_notes` | `text` | YES | User's private notes |
| `is_visited` | `boolean` | NO | Default `false` |
| `visited_at` | `timestamptz` | YES | Optional visit date/time |
| `personal_rating` | `smallint` | YES | `CHECK (personal_rating BETWEEN 1 AND 5)` |
| `created_at` | `timestamptz` | NO | Default `now()` |
| `updated_at` | `timestamptz` | NO | Default `now()` |

- **Unique constraints:**
  - `UNIQUE (user_id, place_id)` (a user saves a given canonical place once, preventing duplicate entries in their personal knowledge base).
  - `UNIQUE (id, user_id)` (required parent key for the composite ownership FK in `collection_places`).
- **Important indexes:** `(user_id, created_at DESC)`, `(user_id, is_visited)`, `(place_id)`.

---

### 2.4 Organization

#### `collections`
- **Purpose:** User-created lists/groups for organizing saved places (e.g., "Mumbai Food Spots", "Weekend Destinations").
- **Primary key:** `id`
- **Timestamps:** `created_at`, `updated_at`

| Column | Type | Null | Constraints / Notes |
|---|---|---|---|
| `id` | `uuid` | NO | PK |
| `user_id` | `uuid` | NO | FK → `users.id` (`ON DELETE CASCADE`) |
| `name` | `varchar(120)` | NO | Collection display name |
| `description` | `text` | YES | Optional description |
| `created_at` | `timestamptz` | NO | Default `now()` |
| `updated_at` | `timestamptz` | NO | Default `now()` |

- **Unique constraints:**
  - `UNIQUE (user_id, name)` (optional case-insensitive unique index on `(user_id, lower(name))`).
  - `UNIQUE (id, user_id)` (required parent key for the composite ownership FK in `collection_places`).
- **Important indexes:** `(user_id, created_at DESC)`.

---

#### `collection_places`
- **Purpose:** Many-to-many association table connecting `collections` and `user_places`. Linking to `user_places` rather than directly to `places` ensures only places saved by the user are organized into collections.
- **Primary key:** Composite PK `(collection_id, user_place_id)` (or surrogate `id` — composite PK is cleaner and prevents duplicates directly).
- **Timestamps:** `created_at`

| Column | Type | Null | Constraints / Notes |
|---|---|---|---|
| `collection_id` | `uuid` | NO | PK; composite FK `(collection_id, user_id)` → `collections (id, user_id)` (`ON DELETE CASCADE`) |
| `user_place_id` | `uuid` | NO | PK; composite FK `(user_place_id, user_id)` → `user_places (id, user_id)` (`ON DELETE CASCADE`) |
| `user_id` | `uuid` | NO | Shared owner column enforcing cross-user isolation at the DB level |
| `position` | `integer` | YES | Optional manual ordering within the collection |
| `created_at` | `timestamptz` | NO | Default `now()` |

- **Unique constraints:** Primary key `(collection_id, user_place_id)`.
- **Important indexes:** `(user_place_id)` (reverse lookup: "which collections contain this saved place?"), `(user_id)`.
- **Database-enforced ownership:** Because both parent tables carry `UNIQUE (id, user_id)` and both FKs include the same `user_id` column, PostgreSQL rejects any insert where `collection.user_id != user_place.user_id`, even if application validation fails.

---

### 2.5 Travel Planning

#### `itineraries`
- **Purpose:** Represents a user's multi-day or single-day travel plan, destination metadata, constraints, and status.
- **Primary key:** `id`
- **Timestamps:** `created_at`, `updated_at`

| Column | Type | Null | Constraints / Notes |
|---|---|---|---|
| `id` | `uuid` | NO | PK |
| `user_id` | `uuid` | NO | FK → `users.id` (`ON DELETE CASCADE`) |
| `title` | `varchar(180)` | NO | Plan title (e.g., "Pune Weekend Trip") |
| `destination_label` | `varchar(120)` | YES | Display label (e.g., "Pune, India") |
| `start_date` | `date` | YES | First day of trip |
| `end_date` | `date` | YES | `CHECK (end_date IS NULL OR start_date IS NULL OR end_date >= start_date)` |
| `starting_place_id` | `uuid` | YES | FK → `places.id` (`ON DELETE SET NULL`) |
| `transport_mode` | `varchar(32)` | NO | Default `'driving'`; e.g., `walking`, `driving`, `cycling`, `transit` |
| `budget_amount` | `numeric(12,2)` | YES | `CHECK (budget_amount >= 0)` |
| `budget_currency` | `char(3)` | YES | ISO 4217 currency code (e.g., `'INR'`, `'USD'`) |
| `status` | `varchar(24)` | NO | Default `'draft'`; `CHECK (status IN ('draft', 'active', 'completed', 'archived'))` |
| `constraints` | `jsonb` | NO | Default `'{}'::jsonb` (e.g., daily start/end times, feasibility flags) |
| `created_at` | `timestamptz` | NO | Default `now()` |
| `updated_at` | `timestamptz` | NO | Default `now()` |

- **Unique constraints:** None (a user can create multiple itineraries for the same destination).
- **Important indexes:** `(user_id, created_at DESC)`, `(user_id, status)`.

---

#### `itinerary_stops`
- **Purpose:** Ordered stops inside an itinerary, including visit duration, optional time window, and route metrics from the previous stop.
- **Primary key:** `id`
- **Timestamps:** `created_at`, `updated_at`

| Column | Type | Null | Constraints / Notes |
|---|---|---|---|
| `id` | `uuid` | NO | PK |
| `itinerary_id` | `uuid` | NO | FK → `itineraries.id` (`ON DELETE CASCADE`) |
| `place_id` | `uuid` | NO | FK → `places.id` (`ON DELETE RESTRICT`) — **must be a verified place** |
| `day_number` | `integer` | NO | 1-indexed trip day; `CHECK (day_number >= 1)` |
| `stop_order` | `integer` | NO | 1-indexed sequence within the day; `CHECK (stop_order >= 1)` |
| `planned_start_time` | `timestamptz` | YES | Scheduled arrival/start time |
| `planned_end_time` | `timestamptz` | YES | `CHECK (planned_end_time IS NULL OR planned_start_time IS NULL OR planned_end_time >= planned_start_time)` |
| `visit_duration_minutes` | `integer` | YES | `CHECK (visit_duration_minutes > 0)` |
| `travel_distance_meters` | `integer` | YES | From previous stop via routing provider; `CHECK (travel_distance_meters >= 0)` |
| `travel_duration_seconds` | `integer` | YES | From previous stop via routing provider; `CHECK (travel_duration_seconds >= 0)` |
| `routing_provider` | `varchar(32)` | YES | e.g., `'osrm'` (provenance for route metrics) |
| `notes` | `text` | YES | User or planner notes for this stop |
| `created_at` | `timestamptz` | NO | Default `now()` |
| `updated_at` | `timestamptz` | NO | Default `now()` |

- **Unique constraints:** `UNIQUE (itinerary_id, day_number, stop_order)`. (Use deferrable constraints or swap via temp order in transactions when reordering stops.)
- **Important indexes:** `(itinerary_id, day_number, stop_order)`, `(place_id)`.

---

## 3. Relationships and Cardinality

| Parent Entity | Relationship | Child Entity | Cardinality | Ownership / Rule |
|---|---|---|---|---|
| `users` | has | `user_preferences` | `1 : 1` (optional) | User-owned; cascades on user delete |
| `users` | submits | `content_sources` | `1 : N` | User-owned; cascades on user delete |
| `content_sources` | processed by | `extraction_results` | `1 : N` | Inherited via `content_source_id`; cascades |
| `extraction_results` | produces | `place_mentions` | `1 : N` | Inherited via `extraction_result_id`; cascades |
| `place_mentions` | evaluated against | `place_candidates` | `1 : N` | Inherited via `place_mention_id`; cascades |
| `places` | referenced by | `place_mentions.resolved_place_id` | `1 : N` (optional) | Global place; `RESTRICT` delete (deprecate instead) |
| `places` | matched by | `place_candidates.matched_place_id` | `1 : N` (optional) | Global place; `SET NULL` if removed |
| `place_categories` | parent of | `place_categories` | `1 : N` (optional) | Optional taxonomy hierarchy |
| `place_categories` | classifies | `places` | `1 : N` (optional) | Shared taxonomy; `SET NULL` if removed |
| `users` ↔ `places` | saved via | `user_places` | `M : N` | Association table holding user-specific metadata |
| `users` | owns | `collections` | `1 : N` | User-owned; cascades on user delete |
| `collections` ↔ `user_places` | grouped via | `collection_places` | `M : N` | Association table with composite FKs including `user_id` to prevent cross-user links |
| `users` | owns | `itineraries` | `1 : N` | User-owned; cascades on user delete |
| `places` | starting point for | `itineraries.starting_place_id` | `1 : N` (optional) | Global place; `SET NULL` |
| `itineraries` | contains | `itinerary_stops` | `1 : N` | Inherited via `itinerary_id`; cascades |
| `places` | visited at | `itinerary_stops` | `1 : N` | Mandatory verified place; `RESTRICT` delete |

---

## 4. Critical Architectural Distinction

Wandera strictly separates **raw user input**, **LLM extractions**, **provider candidates**, and **verified geographic entities**:

```text
content_sources      →  Original user-submitted content (untrusted input)
        │
        ▼
extraction_results   →  One LLM extraction run + validation status
        │
        ▼
place_mentions       →  Unverified names + textual evidence extracted by the LLM
        │
        ▼
place_candidates     →  Possible real-world matches from OSM/Nominatim/Overpass
        │
        ▼  (deterministic ranking + threshold or user confirmation)
places               →  Canonical verified geographic entity (PostGIS point)
        │
        ├──▶ user_places ──▶ collection_places
        └──▶ itinerary_stops  (must reference verified places.id)
```

Key architectural invariants:
- A `place_mention` **never** automatically becomes a verified `places` row.
- An `itinerary_stop.place_id` is `NOT NULL` and references `places.id`, guaranteeing unverified mentions cannot enter an itinerary.
- LLMs are **never** authoritative sources of coordinates, opening hours, or route durations. Those values must come from geographic/routing providers (or remain `NULL` when unavailable).
- Distinct branches of the same business (e.g., multiple "Blue Tokai" outlets) have different `(provider, provider_place_id)` values and remain separate rows in `places`.

---

## 5. Geospatial Design

### Column type
Use PostGIS `geography(Point, 4326)` for `places.location` and `place_candidates.location`:
- **SRID 4326** matches standard GPS / WGS 84 coordinates (`longitude`, `latitude`).
- **`geography` vs `geometry`:** `geography` computes accurate ellipsoidal distances directly in **meters** (great for "within 2 km" radius queries across cities/countries without manual map projections).
- Note coordinate ordering in PostGIS WKT/functions: **`ST_MakePoint(longitude, latitude)`** (X = lon, Y = lat).

### Spatial indexing
Create a GiST index on `places.location`:
```sql
CREATE INDEX idx_places_location_gist ON places USING GIST (location);
```
This accelerates bounding-box pre-filtering for `ST_DWithin` and nearest-neighbor (`<->`) queries.

### Example distance / nearby query
```sql
SELECT p.id, p.name, ST_Distance(p.location, CAST(:origin AS geography)) AS distance_m
FROM places p
WHERE ST_DWithin(p.location, CAST(:origin AS geography), :radius_meters)
ORDER BY distance_m ASC;
```

### Avoiding duplicate coordinate columns
Do **not** store redundant `latitude` and `longitude` columns alongside `location`. When API responses need separate numeric coordinates, project them directly in SQLAlchemy/PostGIS via `ST_Y(location::geometry)` (latitude) and `ST_X(location::geometry)` (longitude) or extract them in the repository/service layer.

---

## 6. Data Integrity and Security

- **User ownership and isolation:** All user-scoped endpoints must derive `user_id` from the authenticated token (never from untrusted request payloads) and scope queries with `WHERE user_id = :current_user_id`.
- **Cascading deletion policy:**
  - `ON DELETE CASCADE` for strictly owned child/association records (`user_preferences`, `content_sources`, `extraction_results`, `place_mentions`, `place_candidates`, `collections`, `collection_places`, `user_places` on user delete, `itineraries`, `itinerary_stops`).
  - `ON DELETE RESTRICT` on `places.id` referenced by `place_mentions.resolved_place_id`, `user_places.place_id`, and `itinerary_stops.place_id`. Canonical places should generally be marked `verification_status = 'deprecated'` rather than physically deleted so invariants and historical references remain intact.
  - `ON DELETE SET NULL` for optional non-invariant references (`category_id`, `parent_category_id`, `source_mention_id`, `matched_place_id`, `starting_place_id`).
- **Referential integrity:** All relationships are enforced by PostgreSQL foreign keys, plus `CHECK` constraints for enums/ranges (`confidence`, `match_score`, `rating`, `day_number`, `stop_order`, date ranges).
- **Duplicate prevention:**
  - `users`: unique normalized email.
  - `content_sources`: unique `(user_id, idempotency_key)`.
  - `places`: unique `(provider, provider_place_id)`.
  - `place_candidates`: unique `(place_mention_id, provider, provider_place_id)` plus partial unique index on selected candidate.
  - `user_places`: unique `(user_id, place_id)`.
  - `collection_places`: composite PK `(collection_id, user_place_id)`.
  - `itinerary_stops`: unique `(itinerary_id, day_number, stop_order)`.
- **Extraction confidence and provenance:** Every `extraction_result` records `provider`, `model_name`, `prompt_version`, and validation errors; every `place_mention` retains `evidence_snippet` and `extraction_confidence`.
- **Candidate resolution status:** Explicit state machine on `place_mentions.resolution_status` (`unresolved` → `needs_review` / `resolved` / `rejected`). Low-confidence or ambiguous candidates remain in `needs_review` until the user selects one.
- **Transaction boundaries:** Keep multi-step writes atomic inside a single database transaction (e.g., accepting a `place_candidate`: upsert `places`, mark `place_candidates.is_selected = true`, update `place_mentions.resolved_place_id` + `resolution_status = 'resolved'`, and optionally create `user_places`).

---

## 7. Future Entities (Not Implemented Yet)

These entities align with Phases 7–8 of the PRD and will be added in later migrations once those modules begin:

- **`agent_runs`:** Tracks each LangGraph agent execution (`id`, `user_id`, `status`, `input_summary`, `final_output`, `error_message`, `started_at`, `completed_at`).
- **`agent_checkpoints`:** Persists recoverable LangGraph workflow state per run/thread (managed via the LangGraph Postgres checkpointer or dedicated checkpoint schema).
- **`automation_jobs`:** Records background Celery/Beat task executions (`id`, `user_id` nullable for system jobs, `job_type`, `idempotency_key`, `status`, `attempts`, `scheduled_for`, `last_error`, timestamps).
- **`user_notifications`:** Stores travel reminders and destination-change alerts (`id`, `user_id`, `notification_type`, `dedupe_key`, `payload`, `is_read`, `created_at`).
- **`audit_logs`:** Append-only record of consequential user and agent actions (`id`, `user_id`, `actor_type`, `agent_run_id` nullable, `action`, `resource_type`, `resource_id`, `details` JSONB, `created_at`).

---

## 8. Implementation Roadmap (Small, Reviewable Migrations)

1. **Migration 1 — Core user accounts:** `users` (with `uq_users_email_lower`), `user_preferences`.
2. **Migration 2 — PostGIS extension & geographic catalog:** `CREATE EXTENSION IF NOT EXISTS postgis;`, `place_categories`, `places` (with GiST spatial index on `location`).
3. **Migration 3 — Personal knowledge base & collections:** `user_places` (`UNIQUE (id, user_id)`, **without** `source_mention_id` yet), `collections` (`UNIQUE (id, user_id)`), `collection_places` (composite FKs `(collection_id, user_id)` and `(user_place_id, user_id)`).
4. **Migration 4 — Content ingestion & extraction pipeline:** `content_sources` (with explicit payload `CHECK`), `extraction_results`, `place_mentions` (`resolved_place_id` FK → `places.id ON DELETE RESTRICT`, valid because `places` exists from Migration 2), and `ALTER TABLE user_places ADD COLUMN source_mention_id uuid NULL REFERENCES place_mentions(id) ON DELETE SET NULL`.
5. **Migration 5 — Entity resolution candidates:** `place_candidates` (nullable `location`, `matched_place_id` FK → `places.id ON DELETE SET NULL`, partial unique index on `is_selected = true`).
6. **Migration 6 — Itineraries:** `itineraries`, `itinerary_stops` (`place_id` FK → `places.id ON DELETE RESTRICT`).
7. **Later phases (Phases 7–8):** `agent_runs`, `agent_checkpoints`, `automation_jobs`, `user_notifications`, `audit_logs`.

---

## 9. ER Diagram

```mermaid
erDiagram
    users ||--o| user_preferences : "has"
    users ||--o{ content_sources : "submits"
    users ||--o{ user_places : "saves"
    users ||--o{ collections : "owns"
    users ||--o{ itineraries : "owns"

    content_sources ||--o{ extraction_results : "processed_by"
    extraction_results ||--o{ place_mentions : "extracts"
    place_mentions ||--o{ place_candidates : "matches"

    place_categories ||--o{ place_categories : "parent_of"
    place_categories ||--o{ places : "classifies"

    places ||--o{ place_mentions : "resolves"
    places ||--o{ place_candidates : "links_to"
    places ||--o{ user_places : "saved_as"
    places ||--o{ itineraries : "starts_at"
    places ||--o{ itinerary_stops : "visited_at"

    place_mentions ||--o{ user_places : "origin_of"

    collections ||--o{ collection_places : "contains (collection_id, user_id)"
    user_places ||--o{ collection_places : "in_collection (user_place_id, user_id)"

    itineraries ||--o{ itinerary_stops : "includes"
```

---

## 10. Open / Unresolved Design Decisions

1. **Soft delete vs hard delete for users/itineraries:** Current design uses hard delete with `ON DELETE CASCADE` (simpler for privacy/account deletion). Canonical `places` use `verification_status = 'deprecated'` with `ON DELETE RESTRICT`. Revisit user soft-deletion only if regulatory retention or undo UX is required.
2. **Multi-category places:** Retaining a single `places.category_id` is an initial simplification. Revisit with a `place_category_assignments` M:N table if multi-category tagging is needed.
3. **Fuzzy text search index:** Decide whether to enable `pg_trgm` for `places.name` search in Phase 4 or rely on provider geocoding + simple `ILIKE` initially.
4. **Vector embeddings (`pgvector`):** Deferred until a concrete semantic similarity/recommendation use case is built (not part of the initial schema).

---

## 11. Revision Summary

**Review revision (2026-12-21):**
- Enforced cross-user collection isolation at the database level via `UNIQUE (id, user_id)` on `collections` and `user_places` plus composite FKs on `collection_places`.
- Changed `place_mentions.resolved_place_id` from `ON DELETE SET NULL` to `ON DELETE RESTRICT` to eliminate the contradiction with the `resolution_status = 'resolved'` `CHECK` constraint; documented deprecating canonical `places` instead of physical deletion.
- Added an explicit `CHECK` constraint on `content_sources` matching `source_type` to its required non-blank payload field, and documented secondary payload rules.
- Changed `place_candidates.location` to nullable while keeping `places.location` `NOT NULL`, documenting why.
- Standardized `users.email` uniqueness on write-time lowercase/trim normalization plus unique functional index `uq_users_email_lower` on `lower(email)`.
- Aligned the 6-step migration roadmap with all FK dependencies, explicitly placing `user_places.source_mention_id` in Migration 4 (`ALTER TABLE`).
- Documented single `places.category_id` as an initial limitation with `place_category_assignments` as the future extension.
- Updated the ER diagram to reflect composite ownership FKs on `collection_places`.
- Tightened `content_sources` payload `CHECK` constraint to enforce `NULL` on unrelated payload fields per `source_type`.
- Tightened `place_mentions` resolution `CHECK` constraint to an if-and-only-if invariant (`resolution_status = 'resolved'` ↔ `resolved_place_id IS NOT NULL`).
- Updated PostGIS query example to use SQL-standard `CAST(:origin AS geography)` for clean SQLAlchemy bind-parameter compatibility.
