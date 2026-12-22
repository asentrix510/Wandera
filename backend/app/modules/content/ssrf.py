from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse

BLOCKED_HOSTNAMES = {
    "localhost",
    "localhost.localdomain",
    "metadata.google.internal",
    "metadata.goog",
}

CLOUD_METADATA_IPS = {
    ipaddress.ip_address("169.254.169.254"),
    ipaddress.ip_address("169.254.170.2"),
    ipaddress.ip_address("fd00:ec2::254"),
}


class SSRFError(Exception):
    """Raised when a URL resolves to an unsafe or disallowed destination."""


def _check_ip_obj(
    addr: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> None:
    # Unwrap IPv4-mapped IPv6 addresses (e.g., ::ffff:127.0.0.1).
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        _check_ip_obj(addr.ipv4_mapped)
        return

    if addr in CLOUD_METADATA_IPS:
        raise SSRFError("Destination IP is a blocked cloud metadata endpoint")

    if (
        addr.is_loopback
        or addr.is_private
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    ):
        raise SSRFError("Destination IP address is not publicly routable")


def is_ip_safe(ip_str: str) -> bool:
    """Return True if the literal IP string is a safe, publicly routable address."""
    try:
        addr = ipaddress.ip_address(ip_str)
        _check_ip_obj(addr)
    except (ValueError, SSRFError):
        return False
    return True


def is_url_literal_safe(url: str) -> bool:
    """Lightweight check for metadata URLs (e.g., canonical_url) without DNS I/O."""
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    hostname = parsed.hostname.lower().rstrip(".")
    if hostname in BLOCKED_HOSTNAMES or hostname.endswith(".localhost"):
        return False
    try:
        addr = ipaddress.ip_address(hostname)
    except ValueError:
        return True
    try:
        _check_ip_obj(addr)
    except SSRFError:
        return False
    return True


def validate_url_and_resolve(url: str) -> tuple[str, list[str]]:
    """Validate URL scheme/host, resolve DNS, and reject unsafe IP destinations.

    Returns ``(normalized_url, validated_ip_strings)``. Fails closed on any
    DNS resolution error or unexpected address.
    """
    cleaned = url.strip()
    if not cleaned:
        raise SSRFError("URL cannot be empty")

    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"}:
        raise SSRFError("Only HTTP and HTTPS URLs are allowed")
    if parsed.username is not None or parsed.password is not None:
        raise SSRFError("URLs containing embedded credentials are not allowed")
    if not parsed.hostname:
        raise SSRFError("URL is missing a hostname")

    hostname = parsed.hostname.lower().rstrip(".")
    if hostname in BLOCKED_HOSTNAMES or hostname.endswith(".localhost"):
        raise SSRFError("Destination hostname is blocked")

    port = parsed.port or (443 if parsed.scheme == "https" else 80)

    # Literal IP address: validate directly without DNS lookup.
    try:
        literal_ip = ipaddress.ip_address(hostname)
    except ValueError:
        literal_ip = None

    if literal_ip is not None:
        _check_ip_obj(literal_ip)
        return cleaned, [str(literal_ip)]

    try:
        infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise SSRFError("DNS resolution failed for destination hostname") from exc

    resolved_ips: list[str] = []
    seen: set[str] = set()
    for info in infos:
        ip_str = info[4][0]
        addr = ipaddress.ip_address(ip_str)
        _check_ip_obj(addr)
        if ip_str not in seen:
            seen.add(ip_str)
            resolved_ips.append(ip_str)

    if not resolved_ips:
        raise SSRFError("Destination hostname resolved to no IP addresses")

    return cleaned, resolved_ips
