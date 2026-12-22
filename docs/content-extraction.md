# Wandera — Content Retrieval & Text Extraction

**Ticket:** WAN-016  
**Pipeline:** HTTPX + Trafilatura/BeautifulSoup (+ selective Playwright fallback)  
**Last updated:** 2026-12-22

---

## 1. Retrieval Architecture

```text
process_content_source(content_source_id)
  │
  ▼
PostgreSQL conditional claim (status: 'pending' → 'processing')
  │
  ▼
[1] HTTPX retrieval (primary path)
    • SSRF + DNS validation on every hop
    • Connect pinned to validated IP (DNS-rebinding mitigation)
    • Streaming size limit (2 MiB) & HTML content-type check
  │
  ▼
[2] Trafilatura + BeautifulSoup extraction
    • Strips nav, footer, ads, comments, scripts
    • Preserves paragraph structure & safe metadata
  │
  ├── Meaningful (≥120 chars & ≥20 words) ──▶ Persist ExtractionResult + ContentSource ('extracted')
  │
  └── Insufficient AND JS shell detected ──▶ [3] Selective Playwright fallback
                                                • Lazy shared Chromium instance
                                                • Route interceptor blocks unsafe IPs & heavy assets
                                                • Re-run Trafilatura extraction
```

Groq LLM calls, place mention extraction, and entity resolution are **not** part of this stage.

---

## 2. SSRF Protection (`app/modules/content/ssrf.py`)

Every destination URL (initial URL and every redirect hop) passes `validate_url_and_resolve()`:
- Allows **only** `http` and `https` schemes.
- Rejects URLs with embedded credentials (`user:pass@host`).
- Blocks known localhost and metadata hostnames (`localhost`, `*.localhost`, `metadata.google.internal`).
- Resolves DNS via `socket.getaddrinfo()` and **fails closed** on resolution failure.
- Validates **every** resolved IPv4/IPv6 address (including unwrapping IPv4-mapped IPv6 addresses like `::ffff:127.0.0.1`):
  - Blocks loopback, private, link-local, multicast, reserved, and unspecified ranges.
  - Explicitly blocks cloud metadata IPs (`169.254.169.254`, `169.254.170.2`, `fd00:ec2::254`).
- **DNS rebinding mitigation (HTTPX):** Connects directly to the validated IP with the original `Host` header and HTTPS `sni_hostname` extension so no second DNS resolution occurs between validation and connect.
- **Playwright protection:** Registers `page.route("**/*", ...)` to validate every navigation, redirect, and subresource request via `validate_url_and_resolve()` and aborts unsafe or heavy (`image`, `media`, `font`) requests.

### Known SSRF Limitations
- Playwright uses Chromium's internal DNS stack; while `page.route()` checks every request URL before allowing it, it cannot pin the resolved IP inside Chromium's socket layer to eliminate TOCTOU DNS rebinding completely.
- OS-level egress firewall rules are recommended in production as defense-in-depth.

---

## 3. Extraction & Quality Criteria (`app/modules/content/extractor.py`)

- **Main text:** Extracted with Trafilatura (`include_comments=False`, `include_tables=False`, `favor_precision=True`), whitespace normalized while preserving `\n\n` paragraph breaks.
- **Metadata:** Title, canonical URL (checked for safe scheme/host literal), author, publication date, and language — extracted via Trafilatura with BeautifulSoup fallbacks. Missing metadata stays `None` (never invented).
- **Minimum meaningful thresholds:** `>= 120` characters and `>= 20` words.
- **JS fallback trigger:** Triggered **only** when content is not meaningful **and** JS-shell indicators exist (e.g., `enable javascript`, `__next_data__`, `id="root"`, or 3+ `<script>` tags with tiny extracted text).

---

## 4. Retry Strategy & Status Transitions

Uses existing `content_sources.status` (`pending`, `processing`, `extracted`, `failed`) and `extraction_results` (no schema changes; raw HTML is **not** persisted):

| Outcome | Retry? | `content_sources.status` | `extraction_results.status` |
|---|---|---|---|
| Meaningful content extracted | No | `extracted` | `valid` |
| Duplicate/concurrent claim | No | unchanged | unchanged |
| Missing `content_source` | No | n/a | n/a |
| Permanent retrieval/SSRF/content-type/size error | No | `failed` | `failed` |
| Unusable/empty extracted content | No | `failed` | `invalid` |
| Transient network, HTTP 408/429/5xx, browser launch, DB error | Yes (max 3, exponential backoff + jitter) | reverted to `pending` | not overwritten |

Previously successful `extracted` sources and `valid` extraction results are never overwritten by failed retries.

---

## 5. Supported & Unsupported Content

- **Supported:** Public `text/html` and `application/xhtml+xml` pages (≤2 MiB), plain text submissions.
- **Unsupported / Rejected:** Non-HTML files (PDF, images, binaries), localhost/private/metadata URLs, login-protected pages, paywalls, CAPTCHAs, and file uploads (deferred).
