from __future__ import annotations

import re


def build_search_query(
    raw_name: str,
    *,
    city: str | None = None,
    region: str | None = None,
    country: str | None = None,
) -> str | None:
    """Build a specific geocoding query without inventing missing context.

    Returns ``None`` if ``raw_name`` is empty or meaningless.
    """
    cleaned_name = re.sub(r"\s+", " ", raw_name).strip()
    if len(cleaned_name) < 2 or not any(ch.isalnum() for ch in cleaned_name):
        return None

    parts: list[str] = []
    seen: set[str] = set()
    for part in (cleaned_name, city, region, country):
        if not part:
            continue
        cleaned = re.sub(r"\s+", " ", part).strip()
        key = cleaned.lower()
        if cleaned and key not in seen:
            seen.add(key)
            parts.append(cleaned)

    return ", ".join(parts)
