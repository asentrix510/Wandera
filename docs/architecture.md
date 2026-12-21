# Wandera — Architecture

**Status:** Initial baseline  
**Architecture style:** Modular monolith  
**Last updated:** 2026-12-21

## 1. Architectural goals

1. Convert unstructured travel content into traceable place mentions.
2. Resolve mentions into real geographic entities without silently guessing.
3. Store a user's personal places and collections safely.
4. Provide geographic and itinerary computations independently of an LLM.
5. Add an agent that composes application capabilities through restricted tools.
6. Make asynchronous workflows retryable, observable, and idempotent.

## 2. System context

```text
                 ┌──────────────────────────────┐
                 │       React + TypeScript     │
                 │  Dashboard / Places / Map    │
                 └──────────────┬───────────────┘
                                │ HTTPS / JSON
                 ┌──────────────▼───────────────┐
                 │       FastAPI application    │
                 │ Auth · API · validation      │
                 └──────────────┬───────────────┘
                                │
          ┌─────────────────────┼──────────────────────┐
          │                     │                      │
┌─────────▼────────┐  ┌─────────▼─────────┐  ┌────────▼─────────┐
│ Domain services  │  │ Workflow services │  │ External adapters│
│ places, sources, │  │ extraction, agent,│  │ Groq, OSM, OSRM  │
│ collections, geo │  │ itinerary, jobs   │  │                  │
└─────────┬────────┘  └─────────┬─────────┘  └──────────────────┘
          │                     │
          └──────────┬──────────┘
                     │
          ┌──────────▼──────────┐       ┌─────────────────────┐
          │ PostgreSQL+PostGIS │◄─────►│ Redis / Celery       │
          │ source of truth    │       │ async task broker    │
          └─────────────────────┘       └─────────────────────┘
```

The diagram is logical, not a commitment to separate deployable services. The API and domain modules initially ship together. Worker processes may run the same backend package with a different entry point.

## 3. Backend module boundaries

Proposed package layout:

```text
backend/
├── app/
│   ├── main.py
│   ├── core/                 # settings, security, logging
│   ├── api/                  # versioned routers and dependencies
│   ├── db/                   # engine, sessions, base metadata
│   ├── modules/
│   │   ├── auth/
│   │   ├── users/
│   │   ├── places/
│   │   ├── collections/
│   │   ├── content/
│   │   ├── extraction/
│   │   ├── resolution/
│   │   ├── geospatial/
│   │   ├── itineraries/
│   │   ├── agent/
│   │   └── automations/
│   └── workers/              # Celery app/tasks (later phase)
├── migrations/
├── tests/
└── pyproject.toml
```

A module owns its schemas, service logic, persistence operations, and tests. Routers should be thin: parse/validate HTTP input, call an application service, and translate the result into an HTTP response. Modules should not reach into another module's private internals; expose service-level interfaces instead.

## 4. Data model principles

The PRD's initial logical entities remain the starting point. The key separation is:

- **Content source:** what the user submitted (text, URL, or media reference), plus processing state.
- **Extraction result / place mention:** what the model identified in that source, with evidence, confidence, and validation status.
- **Place candidate:** a possible match returned by a geographic provider.
- **Verified place:** a selected geographic entity with provider identity, coordinates, category, and provenance.
- **Saved place / collection membership:** the user's relationship with a verified place, kept separate from the global place record.

This separation preserves traceability and prevents model-generated names from becoming trusted geographic records automatically.

## 5. AI boundary

Groq is an inference provider, not the system of record and not the authority on geography.

The extraction flow will be:

1. Build a bounded prompt from user-submitted content.
2. Ask Groq for schema-shaped place mentions and supporting evidence.
3. Parse the response into Pydantic models.
4. Reject malformed or unsupported fields.
5. Store mentions as unverified candidates.
6. Resolve candidates through geographic providers and deterministic ranking.
7. Ask the user to choose when confidence is below a tested threshold.

Never let an LLM directly write arbitrary database rows or call unrestricted external APIs. Agent tools will be narrow application functions with typed arguments, authorization checks, audit records, and explicit approval for consequential changes.

## 6. Geospatial boundary

PostGIS is responsible for spatial storage and queries. The LLM must not invent coordinates or calculate authoritative routes.

- Nominatim / OSM: geocoding and candidate discovery, subject to usage policies and rate limits.
- PostGIS: spatial persistence, indexing, radius and boundary queries.
- OSRM: route-distance and duration retrieval for supported routing profiles.
- Application code: candidate ranking, itinerary feasibility checks, and optimization.

Provider adapters isolate external APIs so they can be replaced without changing domain logic.

## 7. Asynchronous processing

Short CRUD requests remain synchronous. Long-running URL extraction, media processing, and monitoring will move to Celery workers backed by Redis when Phase 3/8 requires them.

Every job should have:
- a stable job/source identifier;
- explicit states and timestamps;
- bounded retries with backoff;
- idempotency protection;
- structured error details;
- observable execution history.

Do not add Redis/Celery to the first backend skeleton just to make the architecture look sophisticated. Introduce them with the first genuinely asynchronous workflow.

## 8. Security and trust

- Hash passwords using a modern password-hashing scheme.
- Enforce ownership checks on every user-scoped query.
- Keep Groq and other provider credentials server-side.
- Treat fetched pages, uploaded files, and model output as untrusted.
- Apply URL validation and network protections to URL ingestion.
- Limit file size/type and store uploads outside executable paths.
- Use explicit allow-listed agent tools; never expose raw SQL or unrestricted shell access.
- Require user approval before saving generated plans or performing consequential actions.

## 9. Observability and evaluation

Record request IDs, job IDs, provider latency, retry count, model identifier, token usage where available, extraction outcomes, resolution decisions, and agent tool results. Avoid logging secrets or unnecessary personal content.

Build curated evaluation fixtures before claiming the PRD's extraction/resolution targets. Track precision/recall and resolution accuracy against labeled examples; track itinerary validity and agent tool success against deterministic test workflows.

## 10. Initial decisions and deferred choices

- Start with a modular monolith, not microservices.
- Use PostgreSQL + PostGIS as the primary database.
- Reserve pgvector until a concrete semantic retrieval use case exists.
- Use Groq for hosted inference; no local LLM dependency.
- Add LangGraph only in the agent phase, not in the first CRUD release.
- Add Celery/Redis only when asynchronous workflows are implemented.
- Start with OSRM for route retrieval; keep the routing provider behind an adapter.
- Prefer simple, testable algorithms before adding optimization libraries.
