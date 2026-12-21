# Wandera — Implementation Roadmap

**Approach:** one tested vertical slice at a time. Do not start later phases until the current phase's exit criteria pass.

## Phase 0 — Engineering foundations (current)

### Step 0.1: Repository and documentation
- [x] Preserve the PRD in `PRD.md`.
- [x] Create repository layout at the Git root.
- [x] Write initial architecture baseline.
- [x] Write phased implementation roadmap.
- [x] Record the modular-monolith decision.
- [x] Initialize Git.
- [ ] Make the documentation baseline commit.
- [ ] Verify local toolchain and Docker availability.

### Step 0.2: Local infrastructure
- [ ] Create Docker Compose for PostgreSQL/PostGIS and Redis (Redis can remain disabled until needed).
- [ ] Add `.env.example`; never commit `.env`.
- [ ] Verify database readiness and persistence.
- [ ] Document start/stop/reset commands.

**Exit criteria:** clean repository, reproducible local database startup, documented environment, and a successful Git baseline commit.

## Phase 1 — Backend foundation

1. Learn HTTP, REST, Python environments, FastAPI, Pydantic, SQLAlchemy sessions, and migrations.
2. Create a minimal FastAPI app with `/api/v1/health`.
3. Add PostgreSQL connection and Alembic.
4. Design and migrate users, places, collections, and collection-place membership.
5. Add registration/login, password hashing, JWT validation, and ownership tests.
6. Implement place and collection CRUD with integration tests.

**Exit criteria:** backend runs locally; migrations work from an empty database; auth and CRUD tests pass; user A cannot access user B's data.

## Phase 2 — Frontend foundation

1. Create React + TypeScript + Vite app.
2. Add Tailwind, routing, API client, and TanStack Query.
3. Build auth, dashboard, saved places, and collections.
4. Add MapLibre and display verified place coordinates.
5. Cover core flows with Playwright.

**Exit criteria:** a user can log in, create/manage collections and places, and view saved places on a map.

## Phase 3 — Content ingestion and extraction

1. Define content-source lifecycle and idempotency key.
2. Support plain text first; add URL ingestion only after SSRF protections and safe fetching.
3. Add background processing when long-running work appears.
4. Integrate Groq behind an `LLMProvider` interface.
5. Define Pydantic extraction schema and validate model responses.
6. Store evidence and unverified place mentions.
7. Build a labeled fixture set and calculate precision/recall.

**Exit criteria:** supported text input produces validated, traceable place mentions; invalid and ambiguous model outputs are safely handled.

## Phase 4 — Geographic entity resolution

1. Learn geocoding, OSM/Nominatim policy, coordinates, and fuzzy matching.
2. Build provider adapter and candidate schema.
3. Retrieve candidates and rank using name, category, and geographic context.
4. Persist candidates with provenance and confidence.
5. Add user confirmation for uncertain matches.
6. Test duplicate branches and ambiguous names.

**Exit criteria:** verified places have provider identity and provenance; uncertain candidates are not silently accepted.

## Phase 5 — Geospatial intelligence

1. Enable PostGIS and learn geography vs geometry.
2. Add spatial indexes and radius queries.
3. Implement nearby search and geographic filters.
4. Add clustering and map filters.
5. Test distance and boundary edge cases.

**Exit criteria:** indexed spatial queries return correct results on a curated test dataset.

## Phase 6 — Itinerary optimization

1. Model stops, visit durations, time windows, and transport mode.
2. Retrieve route matrices through a provider adapter.
3. Implement a simple nearest-neighbour baseline.
4. Compare against improved heuristics / local search.
5. Validate schedules and report infeasibility.
6. Add manual itinerary editing.

**Exit criteria:** supported cases produce feasible, route-grounded itineraries; impossible constraints are reported honestly.

## Phase 7 — Agent engineering

1. Learn tool/function calling and typed tool schemas.
2. Implement application tools before introducing an agent.
3. Add LangGraph state, nodes, conditional edges, and checkpoints.
4. Add user-scoped authorization to every tool.
5. Add approval gates for writes and itinerary saves.
6. Verify each tool result before reporting completion.
7. Evaluate deterministic workflows and failure recovery.

**Exit criteria:** agent completes supported multi-step workflows with auditable tool calls and approval gates.

## Phase 8 — Automation and reliability

1. Add Celery/Redis workers and scheduled tasks.
2. Implement retry/backoff and idempotency.
3. Add incomplete-plan checks and reminders.
4. Add destination monitoring only for reliable, permitted data sources.
5. Expose automation history and notification deduplication.

**Exit criteria:** jobs execute independently, retry safely, and do not create duplicate side effects.

## Phase 9 — Testing and deployment

1. Expand unit, integration, and end-to-end coverage.
2. Add Ruff, Mypy, and CI.
3. Add structured logs, metrics, and tracing.
4. Build a reproducible deployment configuration.
5. Document architecture, API, database, evaluation, and demo workflows.

**Exit criteria:** a fresh environment can deploy the app and pass critical workflow tests.

## Working agreement

For every implementation step, the learning sequence is: concept → small example → design → implementation → tests → explain-back → documentation. Keep scope narrow and do not install a technology before the phase needs it.
