from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, model_validator

MAX_TITLE_LENGTH = 255
MAX_TEXT_LENGTH = 50_000
MAX_URL_LENGTH = 2_048
MAX_IDEMPOTENCY_KEY_LENGTH = 128


class ContentSourceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_type: Literal["text", "url"]
    title: str | None = Field(default=None, max_length=MAX_TITLE_LENGTH)
    raw_text: str | None = Field(default=None, max_length=MAX_TEXT_LENGTH)
    source_url: str | None = Field(default=None, max_length=MAX_URL_LENGTH)

    @model_validator(mode="after")
    def validate_payload_for_source_type(self) -> ContentSourceCreate:
        if self.title is not None:
            stripped_title = self.title.strip()
            self.title = stripped_title or None

        if self.source_type == "text":
            if self.raw_text is None or not self.raw_text.strip():
                raise ValueError("raw_text is required and cannot be empty for text sources.")
            if self.source_url is not None:
                raise ValueError("source_url must be null for text sources.")
            self.raw_text = self.raw_text.strip()

        elif self.source_type == "url":
            if self.source_url is None or not self.source_url.strip():
                raise ValueError("source_url is required and cannot be empty for url sources.")
            if self.raw_text is not None:
                raise ValueError("raw_text must be null when submitting url sources.")
            cleaned_url = self.source_url.strip()
            parsed = urlparse(cleaned_url)
            if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                raise ValueError("source_url must be a valid HTTP or HTTPS URL.")
            self.source_url = cleaned_url

        return self


class ContentSourceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: uuid.UUID
    source_type: str
    title: str | None
    raw_text: str | None
    source_url: str | None
    idempotency_key: str
    status: str
    error_message: str | None
    metadata: dict[str, Any] = Field(validation_alias="metadata_")
    created_at: datetime
    updated_at: datetime


class ContentSourceListResponse(BaseModel):
    items: list[ContentSourceResponse]
    total: int
    limit: int
    offset: int
