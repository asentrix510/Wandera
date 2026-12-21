# Wandera

AI-powered travel intelligence and automation platform.

Wandera turns unstructured travel inspiration into verified geographic entities, an organized personal place knowledge base, and practical itineraries. The LLM is used for language understanding and orchestration; deterministic application services own geographic verification, persistence, routing, and validation.

## Current status

**Phase 0 — Engineering foundations.** The repository layout and initial architecture documents are being established. No application features are implemented yet.

## Technology baseline

- Frontend: React, TypeScript, Vite, Tailwind CSS
- Backend: Python 3.12+, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic
- Data: PostgreSQL + PostGIS; pgvector reserved for a later similarity-search feature
- AI: Groq API; LangGraph introduced only when the agent phase begins
- Jobs: Redis + Celery, introduced when asynchronous processing is implemented
- Maps/routing: MapLibre GL JS, OpenStreetMap/Nominatim, OSRM
- Quality: Pytest, Playwright, Ruff, Mypy
- Local infrastructure: Docker Compose

## Repository layout

```text
wandera/
├── frontend/                 # React application (Phase 2)
├── backend/                  # FastAPI modular monolith (Phase 1 onward)
├── infrastructure/           # Docker Compose and local service config
├── docs/
│   ├── architecture.md
│   ├── implementation-roadmap.md
│   └── adr/
│       └── 0001-modular-monolith.md
├── PRD.md
└── README.md
```

## Learning-first workflow

For each phase:

1. Learn the concept and why the project needs it.
2. Build a small isolated example where useful.
3. Implement the feature behind a clear module boundary.
4. Add tests for expected, invalid, and failure cases.
5. Explain the design and trade-offs in your own words.
6. Update the documentation before moving on.

## Initial development principles

- Keep the backend as one deployable modular monolith.
- Keep secrets on the server; never expose the Groq API key to the browser.
- Treat LLM output as untrusted input and validate it with Pydantic.
- Keep extracted mentions, candidate matches, and verified places as separate records.
- Never invent coordinates, routes, opening hours, or successful tool execution.
- Use migrations for schema changes and tests for critical behavior.

## Local development

Setup commands will be added with Phase 0 after confirming the local repository path and checking the installed toolchain. See [the architecture](docs/architecture.md) and [the roadmap](docs/implementation-roadmap.md).
