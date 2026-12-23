from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from app.core.config import settings


class ProviderError(Exception):
    """Base error for geographic candidate provider failures."""


class ProviderTransientError(ProviderError):
    """Transient provider error (timeout, network, HTTP 429/5xx)."""


class ProviderPermanentError(ProviderError):
    """Permanent provider error (HTTP 4xx, malformed JSON, invalid config)."""


@dataclass(frozen=True)
class RawCandidate:
    provider: str
    provider_place_id: str
    display_name: str
    formatted_address: str | None
    latitude: float | None
    longitude: float | None
    address_components: dict[str, str]
    category: str | None
    osm_type_class: str | None
    raw_payload: dict[str, Any]


class CandidateProvider(Protocol):
    provider_name: str

    def search(self, query: str, *, limit: int = 5) -> list[RawCandidate]: ...


def _parse_coordinate(value: object, *, min_val: float, max_val: float) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (ValueError, TypeError):
        return None
    if math.isnan(parsed) or math.isinf(parsed):
        return None
    if not (min_val <= parsed <= max_val):
        return None
    return parsed


def _parse_nominatim_item(item: object) -> RawCandidate | None:
    if not isinstance(item, dict):
        return None

    osm_type = item.get("osm_type")
    osm_id = item.get("osm_id")
    place_id = item.get("place_id")

    if isinstance(osm_type, str) and osm_type.strip() and osm_id is not None:
        provider_place_id = f"{osm_type.strip().lower()}/{osm_id}"
    elif place_id is not None:
        provider_place_id = f"place/{place_id}"
    else:
        return None

    display_name_raw = item.get("display_name")
    if not isinstance(display_name_raw, str) or not display_name_raw.strip():
        return None
    display_name = display_name_raw.strip()[:500]

    lat = _parse_coordinate(item.get("lat"), min_val=-90.0, max_val=90.0)
    lon = _parse_coordinate(item.get("lon"), min_val=-180.0, max_val=180.0)
    # Require both coordinates together; never store a half-coordinate.
    if lat is None or lon is None:
        lat = None
        lon = None

    address_raw = item.get("address")
    address_components: dict[str, str] = {}
    if isinstance(address_raw, dict):
        for k, v in address_raw.items():
            if isinstance(k, str) and isinstance(v, str) and v.strip():
                address_components[k] = v.strip()

    category_raw = item.get("category") or item.get("class")
    category = str(category_raw).strip() if category_raw else None
    type_raw = item.get("type")
    osm_type_class = f"{category}:{type_raw}" if category and type_raw else (str(type_raw).strip() if type_raw else None)

    safe_payload = {
        "place_id": place_id,
        "osm_type": osm_type,
        "osm_id": osm_id,
        "display_name": display_name,
        "category": category,
        "type": type_raw if isinstance(type_raw, str) else None,
        "address": address_components,
        "lat": lat,
        "lon": lon,
    }

    return RawCandidate(
        provider="nominatim",
        provider_place_id=provider_place_id[:128],
        display_name=display_name,
        formatted_address=display_name,
        latitude=lat,
        longitude=lon,
        address_components=address_components,
        category=category,
        osm_type_class=osm_type_class,
        raw_payload=safe_payload,
    )


class NominatimProvider:
    """OpenStreetMap Nominatim Search API client with rate limiting and caching."""

    provider_name = "nominatim"

    def __init__(
        self,
        *,
        base_url: str | None = None,
        user_agent: str | None = None,
        timeout_seconds: float | None = None,
        min_interval_seconds: float | None = None,
        client: httpx.Client | None = None,
    ) -> None:
        self._base_url = (
            settings.nominatim_base_url if base_url is None else base_url
        ).rstrip("/")
        self._user_agent = (
            settings.nominatim_user_agent if user_agent is None else user_agent
        ).strip()
        self._timeout = (
            settings.nominatim_timeout_seconds
            if timeout_seconds is None
            else timeout_seconds
        )
        self._min_interval = (
            settings.nominatim_min_interval_seconds
            if min_interval_seconds is None
            else min_interval_seconds
        )
        self._client = client
        self._rate_lock = threading.Lock()
        self._last_request_at = 0.0
        self._cache: dict[tuple[str, int], list[RawCandidate]] = {}

    def _respect_rate_limit(self) -> None:
        if self._min_interval <= 0:
            return
        with self._rate_lock:
            elapsed = time.monotonic() - self._last_request_at
            if self._last_request_at > 0 and elapsed < self._min_interval:
                time.sleep(self._min_interval - elapsed)
            self._last_request_at = time.monotonic()

    def search(self, query: str, *, limit: int = 5) -> list[RawCandidate]:
        cleaned_query = query.strip()
        if not cleaned_query:
            return []

        bounded_limit = max(1, min(limit, 10))
        cache_key = (cleaned_query.lower(), bounded_limit)
        if cache_key in self._cache:
            return list(self._cache[cache_key])

        self._respect_rate_limit()

        url = f"{self._base_url}/search"
        params = {
            "q": cleaned_query,
            "format": "jsonv2",
            "addressdetails": "1",
            "limit": str(bounded_limit),
        }
        headers = {
            "User-Agent": self._user_agent,
            "Accept": "application/json",
        }

        owns_client = self._client is None
        active_client = self._client or httpx.Client(timeout=self._timeout)
        try:
            response = active_client.get(url, params=params, headers=headers)
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise ProviderTransientError("Nominatim network or timeout error") from exc
        finally:
            if owns_client:
                active_client.close()

        if response.status_code in {408, 429} or response.status_code >= 500:
            raise ProviderTransientError(
                f"Transient Nominatim HTTP error: {response.status_code}"
            )
        if response.status_code >= 400:
            raise ProviderPermanentError(
                f"Nominatim request rejected with status {response.status_code}"
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise ProviderPermanentError("Nominatim returned invalid JSON") from exc

        if not isinstance(payload, list):
            raise ProviderPermanentError("Nominatim response must be a JSON array")

        candidates: list[RawCandidate] = []
        seen_ids: set[str] = set()
        for item in payload:
            parsed = _parse_nominatim_item(item)
            if parsed is None or parsed.provider_place_id in seen_ids:
                continue
            seen_ids.add(parsed.provider_place_id)
            candidates.append(parsed)

        self._cache[cache_key] = list(candidates)
        return candidates
