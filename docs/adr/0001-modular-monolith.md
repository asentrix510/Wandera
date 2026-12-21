# ADR 0001: Use a modular monolith initially

- **Status:** Accepted
- **Date:** 2026-12-21

## Context

Wandera has multiple domain areas (content ingestion, extraction, entity resolution, places, geospatial queries, itineraries, agents, and automation). Building each as a separate service immediately would add deployment, networking, observability, and distributed-data complexity before the domain boundaries are understood.

## Decision

Use one FastAPI backend application organized into explicit domain modules. Run background workers as separate processes from the same codebase only when asynchronous workflows are introduced.

## Consequences

### Positive
- Easier local development and debugging.
- Shared transactions for related domain operations.
- Lower infrastructure and deployment overhead.
- Clear module boundaries can still support later extraction.

### Negative
- Requires discipline to prevent modules from becoming tightly coupled.
- Scaling individual workloads independently is more limited until workers/services are split.

## Revisit when

A module has a demonstrated independent scaling, deployment, reliability, or ownership requirement that cannot be handled cleanly within the modular monolith.
