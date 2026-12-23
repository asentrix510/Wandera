# Wandera — Groq-Powered Place Extraction

**Ticket:** WAN-017  
**Provider:** Groq Python SDK (model configured via `GROQ_MODEL`)  
**Prompt version:** `v1` (`app/modules/extraction/prompts.py`)  
**Last updated:** 2026-12-23

---

## 1. Pipeline Integration

WAN-017 extends the existing Celery `process_content_source` task after WAN-016 text extraction commits:

```text
[Stage 1] Retrieve & extract article text (WAN-016)
          └─ Commits ContentSource (status='extracted') and closes DB session #1
                │
                ▼
[Stage 2] Short read session checks idempotency (valid provider='groq' exists?)
          └─ Closes DB session before external network call
                │
                ▼
[Stage 3] GroqExtractionClient (NO open DB transaction)
          • Versioned system prompt + <article_content> untrusted data delimiter
          • Strict JSON mode, temperature=0, bounded timeout
          • Bounded retry (1 retry) for malformed JSON / schema / evidence errors
                │
                ▼
[Stage 4] Pydantic v2 + verbatim evidence validation
                │
                ▼
[Stage 5] Short write session persists:
          • ExtractionResult (provider='groq', model_name, prompt_version, tokens, latency)
          • PlaceMention rows (resolution_status='unresolved', resolved_place_id=NULL)
```

No canonical `places` rows are created and no coordinates are generated. Geographic entity resolution belongs to a future ticket.

---

## 2. Configuration (`backend/.env`)

```env
GROQ_API_KEY=your-groq-api-key-here
GROQ_MODEL=llama-3.3-70b-versatile
GROQ_TIMEOUT_SECONDS=30
```

Never commit real API keys. API keys and full prompts are never logged.

---

## 3. Structured Contract & Schema Mapping

Pydantic models (`app/modules/extraction/schemas.py`):
- `PlaceExtractionResponse`: `{"mentions": [PlaceMentionCandidate, ...]}` (max 100 items).
- `PlaceMentionCandidate`: `name`, controlled `place_type` (`city`, `neighborhood`, `attraction`, `landmark`, `restaurant`, `hotel`, `natural_feature`, `religious_site`, `museum`, `other`), optional `city`, `region`, `country`, `activity`, `context`, verbatim `evidence`, and finite `confidence` (`0.0..1.0`).

Mapped onto existing `place_mentions` columns (no schema migration needed):
- `raw_name` ← `name`
- `normalized_name` ← whitespace-collapsed lowercase `name`
- `category_hint` ← `place_type`
- `location_context` ← compact summary of `city`, `region`, `country`, `activity`, and `context` (max 255 chars; full structured fields preserved in `extraction_results.raw_response`)
- `evidence_snippet` ← `evidence` (verified verbatim substring of source text)
- `extraction_confidence` ← `Decimal(round(confidence, 3))`
- `resolution_status` ← `'unresolved'`
- `resolved_place_id` ← `NULL`

---

## 4. Error Handling & Idempotency

| Error | Classification | Action |
|---|---|---|
| `GROQ_API_KEY` or `GROQ_MODEL` missing | Permanent (`GroqConfigurationError`) | Persists `ExtractionResult(status='failed')`, no retry |
| HTTP 401 / 403 | Permanent (`GroqAuthError`) | Persists `ExtractionResult(status='failed')`, no retry |
| Other HTTP 4xx | Permanent (`GroqPermanentError`) | Persists `ExtractionResult(status='failed')`, no retry |
| HTTP 429 / timeout / 5xx | Retryable (`GroqRateLimitError`, `GroqTransientError`) | Propagates to Celery autoretry (max 3, exponential backoff + jitter) |
| Invalid JSON / schema / non-verbatim evidence | Recoverable | 1 bounded retry; then persists `ExtractionResult(status='invalid')` with zero mentions |

Idempotency:
- If a `valid` `ExtractionResult` with `provider='groq'` already exists for a `content_source_id`, Stage 2 skips Groq and returns `skipped`.
- Failed or invalid attempts **never** overwrite an existing `valid` result or its `place_mentions`.

---

## 5. Testing Approach

All tests in `backend/tests/test_place_extraction.py` use mocked Groq clients and require no API key or live network calls. They cover multi-place extraction, empty responses, invalid JSON, wrong types, invalid confidence, unsupported categories, non-verbatim evidence, prompt-injection text, missing config, auth failure, rate limit / transient errors, persistence mapping, duplicate idempotency, and preserving previous valid extractions.
