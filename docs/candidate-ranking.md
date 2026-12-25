# Wandera — Candidate Ranking & Geographic Resolution

**Ticket:** WAN-020  
**Engine:** Deterministic, explainable rule/similarity scoring (no LLM calls)  
**Last updated:** 2026-12-25

---

## 1. Stage Separation

| Stage | Ticket | Responsibility |
|---|---|---|
| Candidate Generation | WAN-019 | Calls Nominatim, persists unranked `place_candidates` |
| Candidate Ranking | WAN-020 | Computes deterministic `[0, 1]` score + `score_breakdown` |
| Geographic Resolution | WAN-020 | Promotes high-confidence unambiguous winner to `places`, or flags `needs_review` |

---

## 2. Scoring Formula & Default Weights (`v1`)

| Signal | Weight | Method |
|---|---:|---|
| `name` | `0.50` | Exact match → `1.0`; else `0.60 × SequenceMatcher + 0.40 × Token Jaccard` on primary display-name segment |
| `city` | `0.15` | Normalized similarity against OSM `city/town/village/municipality/county` |
| `region` | `0.10` | Normalized similarity against OSM `state/region/province/state_district` |
| `country` | `0.10` | Normalized similarity against OSM `country/country_code` |
| `category` | `0.15` | Compatible OSM tag → `1.0`; incompatible → `0.2` |

**Missing metadata:** If a signal is missing on either the mention or candidate, it is marked `available=false` and **excluded from the denominator** — weights re-normalize across available signals so missing data is never treated as a mismatch.

Every candidate stores its full explanation in `place_candidates.score_breakdown`.

---

## 3. Thresholds & Resolution Decision

Configurable via `backend/.env`:

```env
RESOLUTION_MIN_CONFIDENCE=0.80
RESOLUTION_MIN_MARGIN=0.10
```

| Case | Outcome | `resolution_status` | `resolved_place_id` |
|---|---|---|---|
| 0 candidates | Keep unresolved | `unresolved` | `NULL` |
| Top candidate missing coordinates | Flag for review | `needs_review` | `NULL` |
| Top score `< 0.80` | Flag for review | `needs_review` | `NULL` |
| 2+ candidates and `(top - second) < 0.10` | Ambiguous — flag for review | `needs_review` | `NULL` |
| Single candidate `>= 0.80` (with coords) | Auto-resolve | `resolved` | canonical `places.id` |
| 2+ candidates, top `>= 0.80` AND margin `>= 0.10` (with coords) | Auto-resolve | `resolved` | canonical `places.id` |

When auto-resolved:
- Reuses an existing `places` row matching `(provider, provider_place_id)`, or creates a new one using a savepoint to handle concurrent conflicts safely.
- Marks `place_candidates.is_selected = true` and `matched_place_id = place.id`.
- Updates `place_mentions.resolution_status = 'resolved'` and `resolved_place_id = place.id` atomically, respecting the DB invariant.
- For `needs_review`, **all candidates are preserved** and none is silently selected.
