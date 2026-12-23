from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from app.core.config import settings


class GroqError(Exception):
    """Base error for Groq provider failures."""


class GroqConfigurationError(GroqError):
    """Permanent error: GROQ_API_KEY or GROQ_MODEL is missing/invalid."""


class GroqAuthError(GroqError):
    """Permanent error: Groq API rejected authentication/authorization."""


class GroqPermanentError(GroqError):
    """Permanent error: non-retryable client or request error."""


class GroqRateLimitError(GroqError):
    """Transient error: Groq rate limit (HTTP 429) exceeded."""


class GroqTransientError(GroqError):
    """Transient error: timeout, connection error, or Groq 5xx response."""


@dataclass(frozen=True)
class GroqCompletion:
    content: str
    model: str
    latency_ms: int
    token_usage: dict[str, int]


class GroqExtractionClient:
    """Isolated wrapper around the official Groq Python SDK."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str | None = None,
        timeout_seconds: float | None = None,
        sdk_client: Any | None = None,
    ) -> None:
        self._api_key = (settings.groq_api_key if api_key is None else api_key).strip()
        self._model = (settings.groq_model if model is None else model).strip()
        self._timeout = (
            settings.groq_timeout_seconds
            if timeout_seconds is None
            else timeout_seconds
        )
        self._sdk_client = sdk_client

    @property
    def model(self) -> str:
        return self._model

    def _get_sdk_client(self) -> Any:
        if not self._api_key:
            raise GroqConfigurationError("GROQ_API_KEY is not configured")
        if not self._model:
            raise GroqConfigurationError("GROQ_MODEL is not configured")
        if self._sdk_client is not None:
            return self._sdk_client

        try:
            from groq import Groq
        except ImportError as exc:
            raise GroqConfigurationError("Groq SDK is not installed") from exc

        self._sdk_client = Groq(api_key=self._api_key, timeout=self._timeout)
        return self._sdk_client

    def complete_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
    ) -> GroqCompletion:
        """Send a JSON-mode chat completion request without logging secrets/prompts."""
        client = self._get_sdk_client()
        started = time.monotonic()

        try:
            response = client.chat.completions.create(
                model=self._model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=0.0,
                response_format={"type": "json_object"},
            )
        except Exception as exc:
            status_code = getattr(exc, "status_code", None)
            exc_name = type(exc).__name__

            if status_code in {401, 403} or "AuthenticationError" in exc_name:
                raise GroqAuthError("Groq authentication failed") from None
            if status_code == 429 or "RateLimitError" in exc_name:
                raise GroqRateLimitError("Groq rate limit exceeded") from None
            if (
                (isinstance(status_code, int) and status_code >= 500)
                or "Timeout" in exc_name
                or "Connection" in exc_name
            ):
                raise GroqTransientError("Transient Groq API error") from None
            if isinstance(status_code, int) and 400 <= status_code < 500:
                raise GroqPermanentError(f"Groq request rejected ({status_code})") from None
            raise GroqTransientError("Unexpected Groq provider error") from None

        latency_ms = int((time.monotonic() - started) * 1000)

        choices = getattr(response, "choices", None) or []
        if not choices or getattr(choices[0], "message", None) is None:
            raise GroqTransientError("Groq returned an empty choices payload")

        content = getattr(choices[0].message, "content", None) or ""
        usage = getattr(response, "usage", None)
        token_usage: dict[str, int] = {}
        if usage is not None:
            for field in ("prompt_tokens", "completion_tokens", "total_tokens"):
                value = getattr(usage, field, None)
                if isinstance(value, int):
                    token_usage[field] = value

        response_model = getattr(response, "model", None) or self._model
        return GroqCompletion(
            content=content,
            model=response_model,
            latency_ms=max(0, latency_ms),
            token_usage=token_usage,
        )
