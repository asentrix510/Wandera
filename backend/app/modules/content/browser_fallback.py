from __future__ import annotations

import atexit
import threading
from typing import Any

from app.modules.content.retriever import (
    MAX_RESPONSE_BYTES,
    USER_AGENT,
    RetrievedPage,
)
from app.modules.content.ssrf import SSRFError, validate_url_and_resolve

PLAYWRIGHT_TIMEOUT_MS = 15_000
BLOCKED_RESOURCE_TYPES = {"image", "media", "font"}

_browser_lock = threading.Lock()
_playwright_instance: Any | None = None
_browser_instance: Any | None = None


class BrowserFallbackError(Exception):
    """Base error for Playwright fallback failures."""


class RetryableBrowserError(BrowserFallbackError):
    """Transient browser rendering failure eligible for bounded retry."""


class PermanentBrowserError(BrowserFallbackError):
    """Non-retryable browser failure (SSRF block, oversize, unavailable runtime)."""


def _get_or_launch_browser() -> Any:
    """Lazily launch and reuse a single headless Chromium instance."""
    global _playwright_instance, _browser_instance
    if _browser_instance is not None:
        return _browser_instance

    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise PermanentBrowserError("Playwright is not installed") from exc

    try:
        _playwright_instance = sync_playwright().start()
        _browser_instance = _playwright_instance.chromium.launch(headless=True)
    except Exception as exc:
        close_browser()
        raise RetryableBrowserError("Failed to launch headless browser") from exc

    return _browser_instance


def close_browser() -> None:
    """Cleanly close the shared Playwright browser instance if running."""
    global _playwright_instance, _browser_instance
    if _browser_instance is not None:
        try:
            _browser_instance.close()
        except Exception:
            pass
        _browser_instance = None
    if _playwright_instance is not None:
        try:
            _playwright_instance.stop()
        except Exception:
            pass
        _playwright_instance = None


atexit.register(close_browser)


def fetch_rendered_html(
    url: str,
    *,
    timeout_ms: int = PLAYWRIGHT_TIMEOUT_MS,
    max_bytes: int = MAX_RESPONSE_BYTES,
) -> RetrievedPage:
    """Render a JS-dependent webpage using Playwright with SSRF interception."""
    try:
        validated_url, _ = validate_url_and_resolve(url)
    except SSRFError as exc:
        raise PermanentBrowserError(str(exc)) from exc

    with _browser_lock:
        browser = _get_or_launch_browser()
        context = None
        try:
            context = browser.new_context(
                user_agent=USER_AGENT,
                java_script_enabled=True,
                ignore_https_errors=False,
            )
            page = context.new_page()
            page.set_default_timeout(timeout_ms)

            def _route_guard(route: Any) -> None:
                request = route.request
                if request.resource_type in BLOCKED_RESOURCE_TYPES:
                    route.abort()
                    return
                try:
                    validate_url_and_resolve(request.url)
                except SSRFError:
                    route.abort()
                    return
                route.continue_()

            page.route("**/*", _route_guard)

            response = page.goto(
                validated_url,
                wait_until="domcontentloaded",
                timeout=timeout_ms,
            )
            status_code = response.status if response is not None else 200
            final_url = page.url or validated_url
            try:
                validate_url_and_resolve(final_url)
            except SSRFError as exc:
                raise PermanentBrowserError(str(exc)) from exc

            html = page.content()
            byte_length = len(html.encode("utf-8"))
            if byte_length > max_bytes:
                raise PermanentBrowserError(
                    "Rendered HTML exceeds maximum allowed size"
                )

            return RetrievedPage(
                url=url,
                final_url=final_url,
                status_code=status_code,
                content_type="text/html",
                html=html,
                encoding="utf-8",
                byte_length=byte_length,
                method="playwright",
            )
        except PermanentBrowserError:
            raise
        except Exception as exc:
            raise RetryableBrowserError(
                "Playwright failed to render target webpage"
            ) from exc
        finally:
            if context is not None:
                try:
                    context.close()
                except Exception:
                    pass
