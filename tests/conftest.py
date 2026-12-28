import asyncio

import httpx
import pytest

from cardoen_mcp import fetch, server


class FakeSite:
    """In-memory cardoen.be served through httpx.MockTransport."""

    def __init__(self):
        self.pages: dict[str, tuple[int, str, dict]] = {}
        self.requests: list[str] = []

    def add(self, url, body="", status=200, headers=None):
        self.pages[url] = (status, body, headers or {})

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.requests.append(url)
        status, body, headers = self.pages.get(url, (404, "not found", {}))
        return httpx.Response(status, text=body, headers=headers)


@pytest.fixture
def site(_isolate, monkeypatch, tmp_path):
    """A real Fetcher talking to a fake site, no delays, temp cache."""
    s = FakeSite()
    monkeypatch.setenv("CARDOEN_MCP_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(fetch, "HOST_DELAY", {h: 0.0 for h in fetch.HOST_DELAY})
    client = httpx.AsyncClient(transport=httpx.MockTransport(s.handler))
    monkeypatch.setattr(server, "_fetcher", fetch.Fetcher(client))
    return s


class Ctx:
    def __init__(self):
        self.progress = []

    async def report_progress(self, done, total, message=None):
        self.progress.append((done, total, message))


@pytest.fixture
def ctx():
    return Ctx()


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def _isolate(monkeypatch, tmp_path):
    """Never share a fetcher or cache between tests; never touch the network."""
    monkeypatch.setattr(server, "_fetcher", None)
    monkeypatch.setenv("CARDOEN_MCP_CACHE_DIR", str(tmp_path / "cache"))

    def no_network(request):
        raise AssertionError(f"unexpected network request: {request.url}")

    real_init = httpx.AsyncClient.__init__

    def guarded_init(self, *a, **kw):
        kw.setdefault("transport", httpx.MockTransport(no_network))
        real_init(self, *a, **kw)

    monkeypatch.setattr(httpx.AsyncClient, "__init__", guarded_init)
