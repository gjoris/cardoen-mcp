"""Fetcher: cache, cross-process rate limit and HTTP edge cases (no network)."""

import json
import time

import httpx
import pytest

from cardoen_mcp import fetch
from cardoen_mcp.fetch import Fetcher, FetchError, NotFound

URL = "https://www.cardoen.be/en/search-car/electric/"


def make(handler, monkeypatch, delay=0.0):
    monkeypatch.setattr(fetch, "HOST_DELAY", {h: delay for h in fetch.HOST_DELAY})
    return Fetcher(httpx.AsyncClient(transport=httpx.MockTransport(handler)))


def respond(status=200, text="ok", headers=None):
    return lambda request: httpx.Response(status, text=text, headers=headers or {})


async def test_ok_and_cache_roundtrip(monkeypatch):
    calls = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(200, text="<p>hi</p>")

    f = make(handler, monkeypatch)
    parse = lambda u, h: {"url": u, "len": len(h)}  # noqa: E731
    assert await f.cached(URL, 60, parse) == {"url": URL, "len": 9}
    assert await f.cached(URL, 60, parse) == {"url": URL, "len": 9}
    assert calls == [URL]  # second call from cache
    await f.cached(URL, 60, parse, force=True)
    assert len(calls) == 2
    await f.aclose()


async def test_cache_expiry_and_corrupt_entries(monkeypatch):
    f = make(respond(), monkeypatch)
    f.cache_put("k", {"a": 1})
    assert f.cache_get("k", 60) == {"a": 1}
    assert f.cache_get("k", -1) is None  # expired
    f._cache_path("bad").write_text("{not json")
    assert f.cache_get("bad", 60) is None
    assert f.cache_get("missing", 60) is None


def test_cache_dir_default(monkeypatch, tmp_path):
    monkeypatch.delenv("CARDOEN_MCP_CACHE_DIR", raising=False)
    monkeypatch.setattr(fetch.Path, "home", lambda: tmp_path)
    assert fetch.cache_dir() == tmp_path / ".cache" / "cardoen-mcp"


async def test_redirect_is_followed(monkeypatch):
    target = "https://www.cardoen.be/nl/auto/volvo/ex30/x/1"

    def handler(request):
        if str(request.url) == target:
            return httpx.Response(200, text="detail")
        return httpx.Response(301, headers={"location": "/nl/auto/volvo/ex30/x/1"})

    f = make(handler, monkeypatch)
    assert await f.get_html("https://www.cardoen.be/nl/auto/-/-/-/1") == (target, "detail")


@pytest.mark.parametrize(
    "handler, error, text",
    [
        (respond(404), NotFound, "404"),
        (respond(410), NotFound, "410"),
        (respond(429), FetchError, "429"),
        (respond(503), FetchError, "HTTP 503"),
        (respond(301), FetchError, "without location"),
        (respond(302, headers={"location": URL}), FetchError, "too many redirects"),
        (respond(text="x" * (fetch.MAX_BYTES + 1)), FetchError, "too large"),
    ],
)
async def test_http_errors(monkeypatch, handler, error, text):
    f = make(handler, monkeypatch)
    with pytest.raises(error, match=text):
        await f.get_html(URL)


async def test_transport_error(monkeypatch):
    def handler(request):
        raise httpx.ConnectError("boom", request=request)

    f = make(handler, monkeypatch)
    with pytest.raises(FetchError, match="request failed"):
        await f.get_html(URL)


async def test_refuses_disallowed_urls_before_any_request(monkeypatch):
    def handler(request):
        raise AssertionError("must not be called")

    f = make(handler, monkeypatch)
    with pytest.raises(FetchError, match="robots"):
        await f.get_html(URL + "?orderBy=price")
    with pytest.raises(FetchError, match="non-Cardoen"):
        await f.get_html("https://evil.example/")


async def test_rate_limit_waits_between_requests(monkeypatch):
    f = make(respond(), monkeypatch, delay=0.3)
    start = time.monotonic()
    await f.get_html(URL)
    await f.get_html(URL)
    assert time.monotonic() - start >= 0.3


async def test_rate_limit_is_shared_through_the_lock_file(monkeypatch):
    f = make(respond(), monkeypatch, delay=0.3)
    # Another process just made a request.
    lock = fetch.cache_dir() / "ratelimit-www.cardoen.be.lock"
    lock.write_text(str(time.time()))
    start = time.monotonic()
    await f.get_html(URL)
    assert time.monotonic() - start >= 0.25
    assert float(lock.read_text()) > 0


def test_default_client_has_generic_user_agent():
    f = Fetcher()
    ua = f._client.headers["User-Agent"]
    assert ua.startswith("Mozilla/5.0") and "@" not in ua
    assert json.dumps(ua)  # plain string
