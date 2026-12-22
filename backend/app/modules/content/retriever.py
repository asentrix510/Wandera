from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urljoin, urlparse, urlunparse

import httpx

from app.modules.content.ssrf import SSRFError, validate_url_and_resolve

USER_AGENT = "WanderaBot/0.1 (+https://github.com/asentrix510/Wandera)"
ALLOWED_CONTENT_TYPES = {"text/html", "application/xhtml+xml"}
MAX_RESPONSE_BYTES = 2 * 1024 * 1024  # 2 MiB
MAX_REDIRECTS = 5
CONNECT_TIMEOUT_SECONDS = 5.0
READ_TIMEOUT_SECONDS = 15.0
TOTAL_TIMEOUT_SECONDS = 20.0
REDIRECT_STATUS_CODES = {301, 302, 303, 307, 308}
RETRYABLE_HTTP_STATUS_CODES = {408, 429, 500, 502, 503, 504}


class RetrievalError(Exception):
    """Base error for webpage retrieval failures."""


class PermanentRetrievalError(RetrievalError):
    """Non-retryable retrieval failure (SSRF, bad content type, oversize, 4xx)."""


class RetryableRetrievalError(RetrievalError):
    """Transient retrieval failure eligible for bounded retry."""


@dataclass(frozen=True)
class RetrievedPage:
    url: str
    final_url: str
    status_code: int
    content_type: str
    html: str
    encoding: str
    byte_length: int
    method: str = "httpx"


def _parse_media_type(content_type_header: str) -> str:
    return content_type_header.split(";", 1)[0].strip().lower()


def _build_pinned_request(url: str, pinned_ip: str) -> tuple[str, dict[str, str], dict[str, str]]:
    """Build URL/headers/extensions that connect to the validated IP directly.

    Mitigates DNS rebinding by preventing a second DNS lookup between
    validation and TCP connection.
    """
    parsed = urlparse(url)
    hostname = parsed.hostname or ""
    port = parsed.port

    formatted_ip = f"[{pinned_ip}]" if ":" in pinned_ip else pinned_ip
    netloc = f"{formatted_ip}:{port}" if port else formatted_ip
    pinned_url = urlunparse(parsed._replace(netloc=netloc))

    host_header = f"{hostname}:{port}" if port else hostname
    headers = {"User-Agent": USER_AGENT, "Host": host_header}
    extensions = {"sni_hostname": hostname} if parsed.scheme == "https" else {}
    return pinned_url, headers, extensions


def fetch_html(
    url: str,
    *,
    client: httpx.Client | None = None,
    max_bytes: int = MAX_RESPONSE_BYTES,
    max_redirects: int = MAX_REDIRECTS,
) -> RetrievedPage:
    """Retrieve an HTML webpage safely with SSRF checks on every redirect."""
    timeout = httpx.Timeout(
        TOTAL_TIMEOUT_SECONDS,
        connect=CONNECT_TIMEOUT_SECONDS,
        read=READ_TIMEOUT_SECONDS,
    )
    owns_client = client is None
    active_client = client or httpx.Client(timeout=timeout, follow_redirects=False)
    current_url = url

    try:
        for _ in range(max_redirects + 1):
            try:
                validated_url, resolved_ips = validate_url_and_resolve(current_url)
            except SSRFError as exc:
                raise PermanentRetrievalError(str(exc)) from exc

            if owns_client:
                request_url, headers, extensions = _build_pinned_request(
                    validated_url, resolved_ips[0]
                )
            else:
                request_url = validated_url
                headers = {"User-Agent": USER_AGENT}
                extensions = {}

            try:
                with active_client.stream(
                    "GET",
                    request_url,
                    headers=headers,
                    extensions=extensions,
                    follow_redirects=False,
                ) as response:
                    status_code = response.status_code

                    if status_code in REDIRECT_STATUS_CODES:
                        location = response.headers.get("location")
                        if not location:
                            raise PermanentRetrievalError(
                                "Redirect response missing Location header"
                            )
                        current_url = urljoin(validated_url, location)
                        continue

                    if status_code >= 400:
                        if status_code in RETRYABLE_HTTP_STATUS_CODES:
                            raise RetryableRetrievalError(
                                f"Transient HTTP error: {status_code}"
                            )
                        raise PermanentRetrievalError(
                            f"HTTP request failed with status {status_code}"
                        )

                    media_type = _parse_media_type(
                        response.headers.get("content-type", "")
                    )
                    if media_type not in ALLOWED_CONTENT_TYPES:
                        raise PermanentRetrievalError(
                            f"Unsupported content type: {media_type or 'unknown'}"
                        )

                    content_length = response.headers.get("content-length")
                    if content_length:
                        try:
                            declared = int(content_length)
                        except ValueError:
                            declared = 0
                        if declared > max_bytes:
                            raise PermanentRetrievalError(
                                "Response exceeds maximum allowed size"
                            )

                    chunks: list[bytes] = []
                    total_bytes = 0
                    for chunk in response.iter_bytes():
                        total_bytes += len(chunk)
                        if total_bytes > max_bytes:
                            raise PermanentRetrievalError(
                                "Response exceeds maximum allowed size"
                            )
                        chunks.append(chunk)

                    raw_bytes = b"".join(chunks)
                    encoding = response.encoding or "utf-8"
                    try:
                        html = raw_bytes.decode(encoding, errors="replace")
                    except LookupError:
                        encoding = "utf-8"
                        html = raw_bytes.decode("utf-8", errors="replace")

                    return RetrievedPage(
                        url=url,
                        final_url=validated_url,
                        status_code=status_code,
                        content_type=media_type,
                        html=html,
                        encoding=encoding,
                        byte_length=total_bytes,
                        method="httpx",
                    )
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                raise RetryableRetrievalError("Network error while retrieving URL") from exc

        raise PermanentRetrievalError("Exceeded maximum redirect count")
    finally:
        if owns_client:
            active_client.close()
