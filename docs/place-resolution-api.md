# Wandera — Place Resolution API (Human Confirmation)

**Ticket:** WAN-021  
**Prefix:** `/api/v1/place-resolution`  
**Auth:** Bearer JWT required (`get_current_user`)  
**Last updated:** 2026-12-25

---

## 1. Endpoints

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/v1/place-resolution/pending?limit=20&offset=0` | List authenticated user's `needs_review` mentions with ranked candidates |
| `GET` | `/api/v1/place-resolution/{mention_id}` | Get one user-owned mention and its candidates (`404` if missing or cross-user) |
| `POST` | `/api/v1/place-resolution/{mention_id}/confirm` | Confirm a candidate, reuse/create canonical `places` row, resolve atomically |
| `POST` | `/api/v1/place-resolution/{mention_id}/reject` | Reject a mention while preserving mention, candidates, and source evidence |

### Confirm Request
```json
{
  "candidate_id": "2c8d3b9e-..."
}
```

### Confirm / Reject Response
```json
{
  "mention_id": "9a1f2c3d-...",
  "resolution_status": "resolved",
  "resolved_place_id": "5f4e3d2c-...",
  "selected_candidate_id": "2c8d3b9e-...",
  "resolution_source": "user_confirmed"
}
```

---

## 2. Security & Ownership

- Every query joins `place_mentions → extraction_results → content_sources` and filters strictly by `content_sources.user_id == current_user.id`.
- `user_id` is never accepted from request bodies or query parameters (`extra="forbid"`).
- Cross-user and nonexistent mention IDs both return `404 Not Found` (prevents IDOR and existence probing).
- Candidate IDs are validated to belong to the specified `mention_id` (`404` otherwise).

---

## 3. Idempotency & Concurrency

- `POST /{mention_id}/confirm` and `POST /{mention_id}/reject` lock the `place_mentions` row via `SELECT ... FOR UPDATE`.
- Repeating `confirm` with the **same** `candidate_id` returns `200 OK` with the existing resolution.
- Calling `confirm` with a **different** `candidate_id` after resolution returns `409 Conflict` (never silently overwrites).
- Reuses WAN-020's savepoint-guarded `_get_or_create_canonical_place()` so concurrent confirmations never create duplicate canonical `places`.
- `resolution_source: "user_confirmed"` is recorded inside `place_candidates.score_breakdown` (no schema migration required).
- Repeating `reject` on an already-rejected mention returns `200 OK` without modifying source evidence or deleting candidates. Rejecting an already-resolved mention returns `409 Conflict`.
