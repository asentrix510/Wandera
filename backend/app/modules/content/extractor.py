from __future__ import annotations

import re
from dataclasses import dataclass

import trafilatura
from bs4 import BeautifulSoup

from app.modules.content.ssrf import is_url_literal_safe

MIN_MEANINGFUL_CHARS = 120
MIN_MEANINGFUL_WORDS = 20

_JS_SHELL_MARKERS = (
    "enable javascript",
    "requires javascript",
    "javascript is required",
    "__next_data__",
    "window.__initial_state__",
    'id="root"',
    "id='root'",
    'id="app"',
    "id='app'",
)


@dataclass(frozen=True)
class ExtractedContent:
    text: str
    title: str | None
    canonical_url: str | None
    author: str | None
    published_date: str | None
    language: str | None
    word_count: int
    char_count: int
    is_meaningful: bool
    needs_js_fallback: bool


def normalize_text(raw_text: str) -> str:
    """Normalize whitespace while preserving paragraph breaks."""
    lines = [re.sub(r"[ \t\r\f\v]+", " ", line).strip() for line in raw_text.splitlines()]
    paragraphs: list[str] = []
    current: list[str] = []
    for line in lines:
        if not line:
            if current:
                paragraphs.append(" ".join(current))
                current = []
        else:
            current.append(line)
    if current:
        paragraphs.append(" ".join(current))
    return "\n\n".join(paragraphs)


def _detect_js_shell(html: str, extracted_char_count: int) -> bool:
    if extracted_char_count >= MIN_MEANINGFUL_CHARS:
        return False
    lowered = html.lower()
    if any(marker in lowered for marker in _JS_SHELL_MARKERS):
        return True
    # Heavy script tag presence with almost no extractable text.
    return lowered.count("<script") >= 3 and extracted_char_count < 60


def _clean_optional(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned or None


def extract_article_content(html: str, *, source_url: str) -> ExtractedContent:
    """Extract main article text and safe metadata using Trafilatura + BeautifulSoup."""
    if not html or not html.strip():
        return ExtractedContent(
            text="",
            title=None,
            canonical_url=None,
            author=None,
            published_date=None,
            language=None,
            word_count=0,
            char_count=0,
            is_meaningful=False,
            needs_js_fallback=False,
        )

    raw_extracted = trafilatura.extract(
        html,
        url=source_url,
        include_comments=False,
        include_tables=False,
        favor_precision=True,
        output_format="txt",
    )
    text = normalize_text(raw_extracted) if raw_extracted else ""

    meta = trafilatura.extract_metadata(html, default_url=source_url)
    soup = BeautifulSoup(html, "html.parser")

    title = _clean_optional(meta.title if meta else None)
    if title is None and soup.title and soup.title.string:
        title = _clean_optional(soup.title.string)

    canonical_url = _clean_optional(meta.url if meta else None)
    if canonical_url is None:
        canonical_tag = soup.find("link", rel=lambda v: v and "canonical" in v)
        if canonical_tag and canonical_tag.get("href"):
            canonical_url = _clean_optional(str(canonical_tag["href"]))
    if canonical_url is not None and not is_url_literal_safe(canonical_url):
        canonical_url = None

    author = _clean_optional(meta.author if meta else None)
    if author is None:
        author_tag = soup.find("meta", attrs={"name": "author"})
        if author_tag and author_tag.get("content"):
            author = _clean_optional(str(author_tag["content"]))

    published_date = _clean_optional(meta.date if meta else None)

    language = _clean_optional(meta.language if meta else None)
    if language is None and soup.html and soup.html.get("lang"):
        language = _clean_optional(str(soup.html["lang"]))

    char_count = len(text)
    word_count = len(text.split()) if text else 0
    is_meaningful = (
        char_count >= MIN_MEANINGFUL_CHARS and word_count >= MIN_MEANINGFUL_WORDS
    )
    needs_js_fallback = (not is_meaningful) and _detect_js_shell(html, char_count)

    return ExtractedContent(
        text=text,
        title=title,
        canonical_url=canonical_url,
        author=author,
        published_date=published_date,
        language=language,
        word_count=word_count,
        char_count=char_count,
        is_meaningful=is_meaningful,
        needs_js_fallback=needs_js_fallback,
    )
