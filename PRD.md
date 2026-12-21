# Wandera — Product Requirements Document (PRD)

**Version:** 1.0  
**Status:** Proposed  
**Project Type:** AI-powered Travel Intelligence & Automation Platform  
**Development Approach:** Learning-first, incremental implementation  
**Primary AI Provider:** Groq API  
**Architecture:** Modular Monolith

---

# 1. Product Overview

## 1.1 What is Wandera?

Wandera is an AI-powered travel intelligence and automation platform that transforms unstructured travel information into structured geographic knowledge and actionable travel plans.

People discover interesting places through Instagram, YouTube, blogs, articles, friends and other sources. However, this information is scattered, difficult to organize and rarely converted into a practical itinerary.

Wandera aims to solve this problem.

Users can submit travel-related content, extract mentioned locations, organize them into collections, discover additional destinations and generate optimized travel itineraries.

The platform will also incorporate an AI agent capable of executing multi-step travel-related workflows using application tools.

## 1.2 Core Product Philosophy

Wandera is not intended to be another LLM-powered chatbot.

Its intelligence comes from combining:

1. Natural language processing.
2. Information extraction.
3. Geographic entity resolution.
4. Geospatial databases.
5. Recommendation systems.
6. Graph algorithms.
7. AI agent orchestration.
8. Event-driven automation.

The LLM acts as an intelligent reasoning and orchestration component, not the entire application.

## 1.3 Problem Statement

Travel information is fragmented across multiple platforms.

Users frequently encounter these problems:

- Interesting destinations are scattered across social media.
- Place names are difficult to identify accurately.
- Similar locations are saved multiple times.
- Saved places lack organization.
- Planning an itinerary requires manually checking distances.
- Travel routes often involve unnecessary backtracking.
- Users have to repeatedly research opening hours and other information.
- Changes in travel circumstances require manually rebuilding plans.

Wandera aims to automate these repetitive activities.

---

# 2. Product Objectives

## 2.1 Primary Objectives

- Convert unstructured travel content into structured location records.
- Resolve extracted place names into real geographic entities.
- Maintain a persistent personal travel knowledge base.
- Provide intelligent geographic search and discovery.
- Generate travel itineraries using geographic and temporal constraints.
- Introduce an AI agent capable of executing multi-step workflows.
- Automate repetitive travel planning operations.

## 2.2 Secondary Objectives

- Learn user preferences through explicit feedback.
- Support collaborative travel planning.
- Provide intelligent travel recommendations.
- Monitor relevant changes to saved travel plans.
- Provide measurable automation performance.

## 2.3 Success Criteria

The project will be evaluated through measurable engineering metrics:

| Metric | Initial target |
|---|---:|
| Place extraction precision | 90%+ |
| Place extraction recall | 85%+ |
| Geographic entity resolution accuracy | 90%+ on curated test set |
| Duplicate detection precision | 95%+ |
| Valid itinerary generation | 90%+ on supported test cases |
| Agent tool execution success | 95%+ on deterministic test workflows |
| Invalid geographic records | Less than 2% |

These are engineering targets, not existing performance claims. We will establish test datasets and measurement methods before claiming them.

---

# 3. Target Users

### Primary User: Individual Travellers

People who frequently discover destinations through online content and want to organize them.

### Secondary User: Travel Enthusiasts

People who maintain collections of restaurants, tourist attractions, hidden places and experiences.

### Future User: Group Travellers

Friends and families who collaboratively organize trips.

---

# 4. Functional Requirements

## Module 1: User Authentication and Profile Management

Users must be able to create accounts and maintain their personal travel information.

### Features

- User registration.
- Login and logout.
- Password hashing.
- JWT-based authentication.
- User profile management.
- User preferences.
- Account deletion.

### Acceptance Criteria

- Users cannot access another user's private collections.
- Passwords are never stored in plaintext.
- Authenticated endpoints enforce authorization.

---

## Module 2: Content Ingestion Engine

This is the entry point of Wandera.

Users should be able to submit different forms of travel inspiration.

### Supported inputs

- Plain text.
- Website URLs.
- Blog articles.
- YouTube links with accessible transcripts.
- Images.
- User-uploaded media where permitted.

Social media content will only be processed through accessible, permitted sources or user-provided media. The application will not depend on unrestricted scraping of private or protected content.

### Processing Workflow

1. Receive submitted content.
2. Validate the input.
3. Identify the content type.
4. Retrieve accessible content.
5. Extract textual information.
6. Pass extracted information to the extraction engine.
7. Store the original submission and processing status.

### Technical Concepts to Learn

- HTTP requests.
- REST API design.
- Asynchronous programming.
- Background job processing.
- Content parsing.
- Error handling.
- File upload security.

### Acceptance Criteria

- Users can submit supported content types.
- Processing occurs asynchronously.
- Failed jobs can be retried safely.
- Duplicate submissions do not create duplicate processing records.

---

## Module 3: AI Place Extraction Engine

This module extracts geographic entities from unstructured content.

### Example Input

"I visited this beautiful café near Marine Drive in Mumbai. The sunset view was amazing."

### Expected Structured Output

- Place name: Café name, if identifiable.
- Nearby landmark: Marine Drive.
- City: Mumbai.
- Category: Restaurant/Café.
- Context: Sunset view.
- Confidence score.
- Evidence extracted from the source.

The system must distinguish between actual named places and generic geographic descriptions.

### Responsibilities

- Named entity recognition.
- Place extraction.
- Context extraction.
- Place categorization.
- Structured output generation.
- Confidence estimation.
- Ambiguity detection.

### Technologies

- Groq API.
- Pydantic.
- Python text-processing libraries.
- Structured model outputs where supported.

### Important Design Decision

The LLM must return structured data.

The application must validate this data before accepting it.

A model-generated place name must never automatically be treated as a verified geographic entity.

### Acceptance Criteria

- Extracted records conform to application schemas.
- Unsupported or ambiguous entities are flagged.
- Original source text is retained for traceability.
- Extraction results can be corrected by users.

---

## Module 4: Geographic Entity Resolution Engine

This is one of the most technically important modules.

Extracting the name of a place is not enough.

The system must determine which real-world geographic entity the extracted name represents.

### Example Problem

Input:

"Blue Tokai"

Potential matches:

- Blue Tokai outlet in Mumbai.
- Blue Tokai outlet in Pune.
- Blue Tokai outlet in Bengaluru.

The system must resolve the correct location using contextual information.

### Responsibilities

1. Search geographic databases.
2. Retrieve candidate places.
3. Compare names.
4. Compare geographic context.
5. Evaluate categories.
6. Rank candidate matches.
7. Assign confidence.
8. Request user confirmation when uncertain.

### Technologies

- OpenStreetMap.
- Nominatim.
- Overpass API.
- PostgreSQL.
- PostGIS.
- Python fuzzy-matching libraries.

### Important Concepts

- Entity resolution.
- Fuzzy string matching.
- Geographic coordinates.
- Spatial indexing.
- Candidate ranking.
- Data normalization.

### Acceptance Criteria

- The same geographic entity should not be stored repeatedly.
- Different branches of the same business must remain separate entities.
- Ambiguous matches must not be silently accepted.
- Every resolved place should retain its geographic source and confidence.

---

## Module 5: Personal Place Knowledge Base

This module maintains the user's saved geographic information.

### Features

- Save places.
- Remove places.
- Create collections.
- Categorize places.
- Add personal notes.
- Mark places as visited.
- Search saved places.
- Detect potential duplicates.
- Display places on an interactive map.

### Example Collections

- Mumbai Food Spots.
- Odisha Hidden Gems.
- Weekend Destinations.
- Historical Places.
- Places to Visit Later.

### Database Responsibilities

Maintain relationships between:

- Users.
- Places.
- Collections.
- Saved places.
- Content sources.
- Place categories.

### Acceptance Criteria

- Every saved place has a geographic identity or an explicit unresolved status.
- Users can organize places into multiple collections.
- Duplicate detection does not merge distinct branches incorrectly.
- Users retain control over their saved information.

---

## Module 6: Geospatial Intelligence Engine

This module provides geographic intelligence independently of the LLM.

### Features

- Nearby-place search.
- Distance calculations.
- Geographic clustering.
- Spatial filtering.
- Geographic boundary queries.
- Route-distance retrieval.
- Location-based recommendations.

### Example Queries

- Find restaurants within 2 km of a destination.
- Find all saved places in Mumbai.
- Group saved destinations by neighbourhood.
- Identify places that are geographically close to one another.

### Technologies

- PostgreSQL.
- PostGIS.
- GeoPandas.
- Shapely.
- MapLibre GL JS.

### Acceptance Criteria

- Spatial queries return correct geographic results.
- Geographic indexes are used for scalable spatial filtering.
- Distances use appropriate geographic calculations.
- The LLM does not independently calculate or invent coordinates.

---

## Module 7: Travel Itinerary Optimization Engine

This module generates practical itineraries.

### Input

- Destination.
- Travel dates.
- Saved places.
- Available time.
- Budget.
- Travel preferences.
- Starting location.
- Transportation mode.

### Processing

1. Retrieve relevant places.
2. Verify geographic information.
3. Retrieve available routing information.
4. Calculate travel distances and durations.
5. Group nearby destinations.
6. Determine possible visit sequences.
7. Apply time and budget constraints.
8. Generate an itinerary.
9. Validate the resulting schedule.

### Important Technical Concepts

- Graph theory.
- Shortest-path algorithms.
- Travelling Salesperson Problem.
- Constraint optimization.
- Heuristic algorithms.
- Route planning.

### Example

A user wants to visit five locations in Mumbai within one day.

The system should:

- Identify the five geographic entities.
- Calculate routes between them.
- Consider visit durations.
- Respect opening hours when verified.
- Avoid unnecessary backtracking.
- Generate a feasible sequence.

### Acceptance Criteria

- Every itinerary destination must reference a resolved place.
- Route distances must come from a routing engine.
- Time constraints must be checked.
- Infeasible itineraries must be reported rather than fabricated.
- Users can manually modify the generated itinerary.

---

## Module 8: AI Travel Agent

This module differentiates Wandera from a traditional travel planning application.

### Agent Responsibilities

The agent should:

- Understand natural-language requests.
- Determine which tools are required.
- Retrieve user-specific travel information.
- Execute multi-step workflows.
- Verify tool results.
- Handle failures.
- Request approval for consequential actions.

### Initial Agent Tools

1. search_saved_places
2. search_nearby_places
3. resolve_place_entity
4. get_place_details
5. get_route_information
6. create_collection
7. save_place
8. generate_itinerary
9. modify_itinerary
10. create_travel_reminder

### Example Workflow

User request:

"Plan a two-day trip to Pune using places I have saved."

Agent execution:

1. Understand the destination and duration.
2. Retrieve saved Pune locations.
3. Check which places have valid geographic identities.
4. Retrieve missing information.
5. Group locations geographically.
6. Calculate possible routes.
7. Generate a two-day itinerary.
8. Validate the itinerary.
9. Present the proposed plan.
10. Save it after user approval.

### Agent Architecture

The agent will use LangGraph to manage:

- Workflow state.
- Conditional execution.
- Tool invocation.
- Multi-step reasoning.
- Checkpointing.
- Human approval.
- Recovery from interrupted workflows.

### Important Restriction

The agent must not have unrestricted database or external API access.

All actions must go through explicitly defined application tools.

### Acceptance Criteria

- The agent can execute multi-step workflows.
- Tool arguments are validated.
- Failed operations are handled safely.
- Actions are logged.
- Important changes require user confirmation.
- The agent verifies execution results before claiming success.

---

## Module 9: Background Automation Engine

This module allows Wandera to perform useful work without waiting for a user prompt.

### Initial Automations

**Automation A: Content Processing**

Whenever a user submits content:

- Trigger a background job.
- Extract place information.
- Resolve geographic entities.
- Detect duplicates.
- Update the user's knowledge base.

**Automation B: Incomplete Travel Plans**

Periodically identify travel plans that lack required information.

For example:

- Unresolved places.
- Missing route information.
- Unverified opening hours.
- Conflicting itinerary constraints.

The system can prepare recommendations for fixing these issues.

**Automation C: Saved Destination Monitoring**

Periodically refresh selected destination information using permitted data sources.

When important changes are detected, notify the user.

**Automation D: Travel Reminders**

Execute scheduled reminders for upcoming trips and itinerary activities.

### Technologies

- Redis.
- Celery.
- Celery Beat.
- FastAPI.
- Notification services.

### Acceptance Criteria

- Background tasks execute independently of HTTP requests.
- Failed tasks can be retried.
- Tasks are idempotent wherever possible.
- Duplicate notifications are prevented.
- Users can inspect automation history.

---

# 5. Non-Functional Requirements

## Performance

- API responses should be efficient for ordinary CRUD operations.
- Long-running content processing must use background workers.
- Geographic queries should use appropriate indexes.
- External API calls must have timeouts.
- LLM calls must have token and request limits.

## Reliability

- Database transactions must protect important updates.
- Background tasks must support retry handling.
- Agent workflows must support checkpoints.
- External API failures must not corrupt application state.
- Processing jobs must be idempotent where possible.

## Security

- Passwords must be securely hashed.
- API credentials must remain server-side.
- User records must be isolated.
- Uploaded files must be validated.
- External content must be treated as untrusted input.
- Prompt injection must not grant unauthorized tool access.
- Sensitive actions must require explicit approval.

## Maintainability

- Modular backend architecture.
- Clearly defined API contracts.
- Database migrations.
- Automated testing.
- Structured logging.
- Environment-based configuration.

---

# 6. Technical Architecture

## 6.1 Architecture Style

Wandera will initially use a modular monolith.

The backend will be one deployable FastAPI application with independently organized modules.

Background workers will execute asynchronous jobs.

We will not introduce microservices until there is a measurable reason.

## 6.2 Technology Stack

### Frontend

- React 19.
- TypeScript.
- Vite.
- Tailwind CSS 4.
- TanStack Query.
- Zustand.
- MapLibre GL JS.
- Recharts.

### Backend

- Python 3.12+.
- FastAPI.
- Pydantic v2.
- SQLAlchemy 2.
- Alembic.
- HTTPX.
- Pytest.

### Database

- PostgreSQL.
- PostGIS.
- pgvector.
- Redis.

### AI

- Groq API.
- Groq Python SDK.
- LangGraph.
- Sentence Transformers.
- Langfuse.

### Background Processing

- Celery.
- Celery Beat.
- Redis.

### Geospatial Services

- OpenStreetMap.
- Nominatim.
- Overpass API.
- OSRM initially.

### Infrastructure

- Docker.
- Docker Compose.
- GitHub.
- GitHub Actions.
- Ruff.
- Mypy.
- Playwright.

## 6.3 High-Level Architecture

User Interface
↓
FastAPI Application
↓
Application Services
↓
Domain Modules

Domain modules:

- Content ingestion.
- AI extraction.
- Entity resolution.
- Place management.
- Geospatial intelligence.
- Itinerary optimization.
- Agent orchestration.
- Automation.

Infrastructure:

- PostgreSQL + PostGIS.
- Redis.
- Celery workers.
- Groq API.
- External geographic services.

---

# 7. Initial Database Design

The following are proposed logical entities. Exact columns, constraints and relationships will be finalized during database design.

### users
Stores user account information.

### user_preferences
Stores travel preferences, budget preferences and other settings.

### places
Stores geographic entities.

### place_categories
Stores place classifications.

### collections
Stores user-created travel collections.

### collection_places
Connects collections with places.

### content_sources
Stores submitted URLs, text and uploaded content references.

### extraction_results
Stores AI-generated extraction results and validation status.

### place_candidates
Stores possible geographic matches during entity resolution.

### itineraries
Stores travel plans.

### itinerary_stops
Stores individual destinations and visit order.

### agent_runs
Stores agent execution records and status.

### agent_checkpoints
Stores recoverable workflow state through the agent persistence layer.

### automation_jobs
Stores background automation status and metadata.

### user_notifications
Stores reminders and system notifications.

### audit_logs
Records important user and agent actions.

Important design rule: raw submitted content, extracted place candidates and verified geographic places must be separate concepts.

---

# 8. Development Roadmap

Development will be divided into learning-oriented phases.

Each phase must be completed and tested before proceeding.

## Phase 0 — Engineering Foundations

Learn:

- Git and GitHub.
- Python virtual environments.
- TypeScript fundamentals.
- HTTP and REST.
- JSON.
- Environment variables.
- Docker fundamentals.
- Relational database fundamentals.

Deliverables:

- Repository initialized.
- Project documentation created.
- Development environment configured.
- Docker Compose foundation prepared.

## Phase 1 — Backend Foundation

Learn:

- FastAPI.
- Request and response models.
- Pydantic validation.
- Dependency injection.
- SQLAlchemy.
- Database migrations.
- Authentication.

Build:

- Backend application.
- PostgreSQL connection.
- User authentication.
- Place CRUD APIs.
- Collection CRUD APIs.

Deliverable: A working backend with persistent user data.

## Phase 2 — Frontend Foundation

Learn:

- React component architecture.
- TypeScript interfaces.
- React hooks.
- API integration.
- Server-state management.
- Routing.
- MapLibre fundamentals.

Build:

- Authentication screens.
- Dashboard.
- Saved places.
- Collections.
- Interactive map.

Deliverable: Functional web application.

## Phase 3 — Content Ingestion and AI Extraction

Learn:

- LLM inference.
- Prompt engineering.
- Structured outputs.
- Pydantic schemas.
- Asynchronous APIs.
- Background processing.
- Retry handling.

Build:

- Content submission endpoint.
- Content processing pipeline.
- Groq integration.
- Place extraction.
- Validation.
- Extraction history.

Deliverable: Convert supported travel content into structured place candidates.

## Phase 4 — Geographic Entity Resolution

Learn:

- Latitude and longitude.
- Coordinate reference systems.
- Geocoding.
- Spatial indexes.
- PostGIS.
- Fuzzy matching.
- Entity resolution.

Build:

- Geographic candidate search.
- Candidate ranking.
- Duplicate detection.
- Confidence scoring.
- User confirmation workflow.

Deliverable: Reliable geographic place resolution.

## Phase 5 — Geospatial Intelligence

Learn:

- Spatial SQL.
- Distance calculations.
- Geographic clustering.
- GeoPandas.
- Spatial filtering.
- Map visualization.

Build:

- Nearby-place search.
- Geographic clusters.
- Map filters.
- Place discovery.

Deliverable: A functioning geospatial intelligence engine.

## Phase 6 — Itinerary Optimization

Learn:

- Graph theory.
- Dijkstra's algorithm.
- Shortest paths.
- Travelling Salesperson Problem.
- Heuristics.
- Constraint optimization.

Build:

- Route information retrieval.
- Destination grouping.
- Stop sequencing.
- Itinerary generation.
- Constraint validation.

Deliverable: A practical itinerary planning engine.

## Phase 7 — Agent Engineering

Learn:

- Function calling.
- Tool schemas.
- Agent state.
- LangGraph.
- Conditional workflows.
- Checkpointing.
- Human-in-the-loop.
- Agent evaluation.

Build:

- Travel agent.
- Tool registry.
- Multi-step workflows.
- Persistent execution state.
- Approval system.
- Execution verification.

Deliverable: An agent capable of completing supported travel-planning tasks.

## Phase 8 — Automation and Reliability

Learn:

- Event-driven architecture.
- Celery.
- Redis.
- Idempotency.
- Distributed task execution.
- Retry strategies.
- Observability.

Build:

- Automatic content processing.
- Destination monitoring.
- Scheduled reminders.
- Agent execution monitoring.
- Audit logs.

Deliverable: An automation-capable platform.

## Phase 9 — Testing and Deployment

Learn:

- Unit testing.
- Integration testing.
- End-to-end testing.
- CI/CD.
- Docker deployment.
- Monitoring.
- Performance testing.

Build:

- Automated test suite.
- CI pipeline.
- Production configuration.
- Documentation.
- Demonstration environment.

Deliverable: A polished, demonstrable portfolio project.

---

# 9. Learning-First Development Rules

This section is especially important.

Wandera is also a software engineering and AI engineering learning project.

The following rules will guide implementation.

## Rule 1: Understand Before Implementing

Before introducing a technology, understand:

- What problem does it solve?
- Why is it needed?
- How does it work internally?
- What are its alternatives?
- What trade-offs does it introduce?

## Rule 2: No Blind Code Copying

For every major implementation:

1. Understand the concept.
2. Examine the architecture.
3. Write a small example.
4. Implement the actual feature.
5. Test the implementation.
6. Explain it in your own words.

## Rule 3: Every Module Must Have Tests

We will write tests for:

- Expected behaviour.
- Invalid inputs.
- Boundary cases.
- External service failures.
- Database failures.
- AI output validation.
- Agent tool execution.

## Rule 4: Learn the Internals

For example, when implementing geographic entity resolution, you should understand:

- How geocoding works.
- Why names alone are insufficient.
- How fuzzy matching works.
- How spatial indexes improve queries.
- Why two branches of one business must remain separate.

## Rule 5: Interview Preparation Is Continuous

Every completed phase will include:

- Basic conceptual questions.
- Intermediate engineering questions.
- Difficult architectural questions.
- Practical debugging exercises.
- Project-specific interview questions.

## Rule 6: Document Decisions

Maintain:

- PRD.md.
- README.md.
- architecture.md.
- implementation-roadmap.md.
- API documentation.
- Database diagrams.
- Architecture Decision Records (ADRs).

## Rule 7: AI Must Not Hide Engineering

You may use AI coding assistants, but you must be able to explain the code they generate.

For major components, we will implement smaller versions ourselves before using higher-level abstractions.

---

# 10. Initial Scope Restrictions

To prevent scope creep, the following features are excluded from the initial release:

- Live GPS tracking.
- Social networking.
- Public user-generated travel feeds.
- Hotel and flight booking.
- Payment integration.
- Autonomous booking.
- Multiple cooperating AI agents.
- Native Android and iOS applications.
- Complex real-time collaboration.

These may be considered after the core platform works.

---

# 11. Final Definition of Done

Wandera's first complete version will be considered successful when a user can:

1. Register and log in.
2. Submit supported travel content.
3. Extract geographic entities.
4. Resolve those entities into actual locations.
5. Save places into collections.
6. Explore places on a map.
7. Search geographically.
8. Generate a multi-day itinerary.
9. Ask the AI agent to perform a multi-step travel-planning workflow.
10. Approve and save the resulting plan.
11. View automation and agent execution history.

The system must have automated tests for its critical workflows, proper error handling and documented architecture.

---

# 12. Long-Term Vision

Wandera should eventually evolve into a travel intelligence system that understands a user's travel interests, maintains a continuously improving geographic knowledge base and performs useful travel-related work autonomously.

Potential future directions:

- Collaborative AI travel agents.
- Personalized destination discovery.
- Travel history integration.
- Real-time itinerary adaptation.
- Location-aware recommendations.
- Intelligent travel expense analysis.
- Multimodal travel memory.

The long-term ambition is not to create another travel chatbot.

It is to build a system that understands travel information, reasons over geographic data and executes meaningful actions.

---

**Project principle: Build the engineering first. Add AI where reasoning and unstructured information actually require it. Measure everything. Never claim autonomy without verified execution.**