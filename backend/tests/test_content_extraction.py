from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest

from app.modules.content import browser_fallback, retriever, ssrf
from app.modules.content.extractor import extract_article_content
from app.modules.content.retriever import (
    PermanentRetrievalError,
    RetryableRetrievalError,
    RetrievedPage,
    fetch_html,
)
from app.modules.content.ssrf import SSRFError, validate_url_and_resolve
from app.workers.tasks import content as content_task_module
from app.workers.tasks.content import process_content_source

PUBLIC_IP = "93.184.216.34"

LONG_ARTICLE_HTML = """
<!doctype html>
<html lang="en">
<head>
  <title>Exploring Hampi in Two Days</title>
  <link rel="canonical" href="https://example.com/hampi-guide" />
  <meta name="author" content="Asha Rao" />
</head>
<body>
  <nav>Home | Flights | Hotels | Login</nav>
  <article>
    <h1>Exploring Hampi in Two Days</h1>
    <p>Hampi sits along the Tungabhadra River in Karnataka and preserves remarkable stone temples from the Vijayanagara Empire. Start early at Virupaksha Temple before the afternoon heat arrives and explore the surrounding bazaar streets.</p>
    <p>After lunch near the river, visit the Vittala Temple complex to see the carved stone chariot and musical pillars. End the evening watching sunset from Hemakuta Hill overlooking the boulder landscape.</p>
  </article>
  <footer>Copyright 2026 Example Travel Blog. All rights reserved.</footer>
</body>
</html>
"""

JS_SHELL_HTML = """
<!doctype html>
<html>
<head><title>App</title></head>
<body>
  <div id="root">Please enable JavaScript to view this travel guide.</div>
  <script src="/a.js"></script>
  <script src="/b.js"></script>
  <script src="/c.js"></script>
</body>
</html>
"""


def _mock_dns(monkeypatch: pytest.MonkeyPatch, ip: str = PUBLIC_IP) -> None:
    def _fake_getaddrinfo(host: str, port: int, type: int = 0) -> list[tuple]:
        return [(2, 1, 6, "", (ip, port))]

    monkeypatch.setattr(ssrf.socket, "getaddrinfo", _fake_getaddrinfo)


# ---- SSRF tests ----

@pytest.mark.parametrize(
    "bad_url",
    [
        "http://localhost:8000/admin",
        "http://127.0.0.1/secret",
        "http://[::1]/secret",
        "http://10.0.0.1/internal",
        "http://192.168.1.10/router",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::ffff:127.0.0.1]/secret",
        "ftp://example.com/file",
        "https://user:pass@example.com/page",
    ],
)
def test_ssrf_blocks_unsafe_urls_and_ips(bad_url: str) -> None:
    with pytest.raises(SSRFError):
        validate_url_and_resolve(bad_url)


def test_ssrf_fails_closed_on_dns_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    def _fail_dns(host: str, port: int, type: int = 0) -> list[tuple]:
        raise OSError("DNS lookup failed")

    monkeypatch.setattr(ssrf.socket, "getaddrinfo", _fail_dns)
    with pytest.raises(SSRFError):
        validate_url_and_resolve("https://nonexistent.invalid/page")


def test_ssrf_rejects_hostname_resolving_to_private_ip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _mock_dns(monkeypatch, ip="10.20.30.40")
    with pytest.raises(SSRFError):
        validate_url_and_resolve("https://evil.example.com/")


# ---- HTTPX retrieval tests ----

def _make_httpx_client(handler: object) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_fetch_html_success(monkeypatch: pytest.MonkeyPatch) -> None:
    _mock_dns(monkeypatch)
    client = _make_httpx_client(
        lambda req: httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text=LONG_ARTICLE_HTML,
        )
    )
    page = fetch_html("https://example.com/hampi-guide", client=client)
    assert page.status_code == 200
    assert page.content_type == "text/html"
    assert page.method == "httpx"
    assert "Virupaksha Temple" in page.html


def test_fetch_html_errors_and_timeouts(monkeypatch: pytest.MonkeyPatch) -> None:
    _mock_dns(monkeypatch)

    c_404 = _make_httpx_client(lambda req: httpx.Response(404))
    with pytest.raises(PermanentRetrievalError):
        fetch_html("https://example.com/missing", client=c_404)

    c_503 = _make_httpx_client(lambda req: httpx.Response(503))
    with pytest.raises(RetryableRetrievalError):
        fetch_html("https://example.com/down", client=c_503)

    def _timeout(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=req)

    with pytest.raises(RetryableRetrievalError):
        fetch_html("https://example.com/slow", client=_make_httpx_client(_timeout))


def test_fetch_html_rejects_unsupported_content_type_and_oversize(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _mock_dns(monkeypatch)

    c_pdf = _make_httpx_client(
        lambda req: httpx.Response(
            200,
            headers={"content-type": "application/pdf"},
            content=b"%PDF-1.7",
        )
    )
    with pytest.raises(PermanentRetrievalError):
        fetch_html("https://example.com/doc.pdf", client=c_pdf)

    c_big = _make_httpx_client(
        lambda req: httpx.Response(
            200,
            headers={"content-type": "text/html"},
            content=b"a" * 2048,
        )
    )
    with pytest.raises(PermanentRetrievalError):
        fetch_html("https://example.com/big", client=c_big, max_bytes=1024)


def test_fetch_html_blocks_unsafe_redirect(monkeypatch: pytest.MonkeyPatch) -> None:
    _mock_dns(monkeypatch)

    c_redir = _make_httpx_client(
        lambda req: httpx.Response(
            302,
            headers={"location": "http://169.254.169.254/latest/meta-data/"},
        )
    )
    with pytest.raises(PermanentRetrievalError):
        fetch_html("https://example.com/redirect", client=c_redir)


# ---- HTML extraction tests ----

def test_extract_article_content_strips_noise_and_keeps_metadata() -> None:
    extracted = extract_article_content(
        LONG_ARTICLE_HTML,
        source_url="https://example.com/hampi-guide",
    )
    assert extracted.is_meaningful is True
    assert extracted.needs_js_fallback is False
    assert "Virupaksha Temple" in extracted.text
    assert "Vittala Temple" in extracted.text
    assert "Home | Flights | Hotels" not in extracted.text
    assert extracted.title == "Exploring Hampi in Two Days"
    assert extracted.canonical_url == "https://example.com/hampi-guide"
    assert extracted.author == "Asha Rao"
    assert extracted.language == "en"


def test_extract_article_detects_js_shell_and_handles_empty_or_malformed() -> None:
    js_extracted = extract_article_content(JS_SHELL_HTML, source_url="https://example.com/app")
    assert js_extracted.is_meaningful is False
    assert js_extracted.needs_js_fallback is True

    empty = extract_article_content("", source_url="https://example.com/empty")
    assert empty.is_meaningful is False
    assert empty.needs_js_fallback is False

    malformed = extract_article_content("<html><body><p>unclosed", source_url="https://example.com/bad")
    assert malformed.is_meaningful is False


# ---- Celery integration tests (with selective Playwright fallback) ----

def _fake_db_factory(
    source: SimpleNamespace | None,
    *,
    claim_rowcount: int = 1,
    has_valid_extraction: bool = False,
) -> tuple[object, MagicMock]:
    db = MagicMock()
    select_source_res = MagicMock()
    select_source_res.scalar_one_or_none.return_value = source

    claim_res = MagicMock()
    claim_res.rowcount = claim_rowcount

    valid_ext_res = MagicMock()
    valid_ext_res.scalar_one_or_none.return_value = uuid.uuid4() if has_valid_extraction else None

    update_res = MagicMock()
    update_res.rowcount = 1

    db.execute.side_effect = [select_source_res, claim_res, valid_ext_res, update_res]
    return (lambda: db), db


def test_celery_url_processing_primary_httpx_success(monkeypatch: pytest.MonkeyPatch) -> None:
    source_id = uuid.uuid4()
    source = SimpleNamespace(
        id=source_id,
        source_type="url",
        source_url="https://example.com/hampi-guide",
        title=None,
        raw_text=None,
        metadata_={},
        status="pending",
    )
    factory, db = _fake_db_factory(source)
    monkeypatch.setattr(content_task_module, "get_session_local", lambda: factory)
    monkeypatch.setattr(
        content_task_module,
        "fetch_html",
        lambda url: RetrievedPage(
            url=url,
            final_url=url,
            status_code=200,
            content_type="text/html",
            html=LONG_ARTICLE_HTML,
            encoding="utf-8",
            byte_length=len(LONG_ARTICLE_HTML),
            method="httpx",
        ),
    )

    fallback_called = False

    def _should_not_run(url: str) -> RetrievedPage:
        nonlocal fallback_called
        fallback_called = True
        raise AssertionError("Playwright fallback should not run for static HTML")

    monkeypatch.setattr(content_task_module, "fetch_rendered_html", _should_not_run)
    monkeypatch.setattr(
        content_task_module,
        "_run_groq_extraction_stage",
        lambda sid, text: {"status": "skipped", "content_source_id": str(sid)},
    )

    result = process_content_source.apply(args=[str(source_id)])
    assert result.result == {
        "status": "extracted",
        "retrieval_method": "httpx",
        "place_extraction_status": "skipped",
        "content_source_id": str(source_id),
    }
    assert fallback_called is False
    db.add.assert_called_once()
    db.close.assert_called_once()


def test_celery_url_processing_triggers_playwright_fallback_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source_id = uuid.uuid4()
    source = SimpleNamespace(
        id=source_id,
        source_type="url",
        source_url="https://example.com/spa-guide",
        title=None,
        raw_text=None,
        metadata_={},
        status="pending",
    )
    factory, db = _fake_db_factory(source)
    monkeypatch.setattr(content_task_module, "get_session_local", lambda: factory)
    monkeypatch.setattr(
        content_task_module,
        "fetch_html",
        lambda url: RetrievedPage(
            url=url,
            final_url=url,
            status_code=200,
            content_type="text/html",
            html=JS_SHELL_HTML,
            encoding="utf-8",
            byte_length=len(JS_SHELL_HTML),
            method="httpx",
        ),
    )
    monkeypatch.setattr(
        content_task_module,
        "fetch_rendered_html",
        lambda url: RetrievedPage(
            url=url,
            final_url=url,
            status_code=200,
            content_type="text/html",
            html=LONG_ARTICLE_HTML,
            encoding="utf-8",
            byte_length=len(LONG_ARTICLE_HTML),
            method="playwright",
        ),
    )
    monkeypatch.setattr(
        content_task_module,
        "_run_groq_extraction_stage",
        lambda sid, text: {"status": "skipped", "content_source_id": str(sid)},
    )

    result = process_content_source.apply(args=[str(source_id)])
    assert result.result == {
        "status": "extracted",
        "retrieval_method": "playwright",
        "place_extraction_status": "skipped",
        "content_source_id": str(source_id),
    }
    db.add.assert_called_once()
    assert db.add.call_args[0][0].provider == "playwright+trafilatura"


def test_celery_url_processing_permanent_failure_marks_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source_id = uuid.uuid4()
    source = SimpleNamespace(
        id=source_id,
        source_type="url",
        source_url="http://127.0.0.1/secret",
        title=None,
        raw_text=None,
        metadata_={},
        status="pending",
    )
    factory, db = _fake_db_factory(source)
    monkeypatch.setattr(content_task_module, "get_session_local", lambda: factory)
    monkeypatch.setattr(
        content_task_module,
        "fetch_html",
        lambda url: (_ for _ in ()).throw(PermanentRetrievalError("Blocked by SSRF")),
    )

    result = process_content_source.apply(args=[str(source_id)])
    assert result.result == {
        "status": "failed",
        "reason": "permanent_retrieval_error",
        "content_source_id": str(source_id),
    }
    db.add.assert_called_once()
    assert db.add.call_args[0][0].status == "failed"


def test_celery_url_processing_retryable_failure_reverts_to_pending(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source_id = uuid.uuid4()
    source = SimpleNamespace(
        id=source_id,
        source_type="url",
        source_url="https://example.com/flaky",
        title=None,
        raw_text=None,
        metadata_={},
        status="pending",
    )
    db = MagicMock()
    select_res = MagicMock()
    select_res.scalar_one_or_none.return_value = source
    claim_res = MagicMock()
    claim_res.rowcount = 1
    revert_res = MagicMock()
    revert_res.rowcount = 1

    # Return fresh results on each Celery autoretry attempt.
    def _execute(stmt: object) -> MagicMock:
        sql = str(stmt).lower()
        if sql.startswith("select"):
            return select_res
        if "status = :status" in sql:
            return claim_res
        return revert_res

    db.execute.side_effect = _execute

    monkeypatch.setattr(content_task_module, "get_session_local", lambda: (lambda: db))
    monkeypatch.setattr(
        content_task_module,
        "fetch_html",
        lambda url: (_ for _ in ()).throw(RetryableRetrievalError("timeout")),
    )

    result = process_content_source.apply(args=[str(source_id)], throw=False)
    assert isinstance(result.result, RetryableRetrievalError)
    # 1 initial attempt + 3 automatic retries = 4 rollbacks & closes
    assert db.rollback.call_count == 4
    assert db.close.call_count == 4


def test_browser_fallback_blocks_unsafe_url() -> None:
    with pytest.raises(browser_fallback.PermanentBrowserError):
        browser_fallback.fetch_rendered_html("http://127.0.0.1/secret")
