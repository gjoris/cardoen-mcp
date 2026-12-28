"""Paging, consistency and full-scan guard, with a fake fetcher (no network)."""

import pytest

from cardoen_mcp import server
from cardoen_mcp.fetch import NotFound

BASE = "https://www.cardoen.be/en/search-car/"


def car(i):
    return {
        "id": str(i), "make": "Volvo", "model": "EX30", "fuel": "electric",
        "availability": "available", "price_eur": 30000, "mileage_km": 1000,
        "year": 2024, "first_registration": "2024-01-01", "url": f"u/{i}",
    }


def listing(count, ids, t):
    return {"count": count, "vehicles": [car(i) for i in ids], "fetched_at": t}


class FakeFetcher:
    """Serves `cache` (possibly stale) and `live` (what a fresh fetch returns)."""

    def __init__(self, cache, live):
        self.cache, self.live, self.fetched, self.store = cache, live, [], {}

    async def cached(self, url, ttl, parse, force=False):
        if not force and url in self.cache:
            return self.cache[url]
        self.fetched.append(url)
        if url not in self.live:
            raise NotFound(url)
        self.cache[url] = self.live[url]
        return self.live[url]

    def cache_get(self, key, ttl):
        return self.cache.get(key)

    def cache_put(self, key, data):
        self.store[key] = data
        self.cache[key] = data


@pytest.fixture
def fake(monkeypatch):
    def install(cache, live):
        f = FakeFetcher(cache, live)
        monkeypatch.setattr(server, "fetcher", lambda: f)
        return f
    return install


URL = BASE + "electric/"


async def test_consistent_scan_uses_cache_only(fake):
    pages = {URL: listing(30, range(0, 24), 100), URL + "?page=2": listing(30, range(24, 30), 101)}
    f = fake(dict(pages), {})
    scan = await server.fetch_listing(URL, 10)
    assert len(scan.vehicles) == 30 and scan.total == 30
    assert scan.consistent and scan.refetched == [] and f.fetched == []


async def test_stale_page_is_refetched(fake):
    # Page 1 cached 50 min ago when stock was 30; page 2 is fresh and says 31.
    cache = {URL: listing(30, range(0, 24), 100), URL + "?page=2": listing(31, range(23, 31), 3100)}
    live = {URL: listing(31, [99] + list(range(0, 23)), 3200)}
    f = fake(cache, live)
    scan = await server.fetch_listing(URL, 10)
    assert scan.refetched == [1] and f.fetched == [URL]
    assert scan.consistent and scan.total == 31
    assert {v["id"] for v in scan.vehicles} == {str(i) for i in [99, *range(0, 31)]}


async def test_still_inconsistent_is_reported(fake):
    cache = {URL: listing(30, range(0, 24), 100), URL + "?page=2": listing(31, range(24, 31), 3100)}
    live = {URL: listing(29, range(0, 24), 3200)}  # changed again
    fake(cache, live)
    scan = await server.fetch_listing(URL, 10)
    assert not scan.consistent


async def test_missing_later_page_marks_inconsistent(fake):
    cache = {URL: listing(30, range(0, 24), 100)}
    fake(cache, {})  # page 2 404s: stock shrank meanwhile
    scan = await server.fetch_listing(URL, 10)
    assert not scan.consistent and len(scan.vehicles) == 24


class _Ctx:
    async def report_progress(self, *a, **k):
        pass


async def test_full_scan_needs_opt_in(fake):
    f = fake({}, {BASE: listing(800, range(24), 1)})
    r = await server.search_cars(_Ctx())
    assert f.fetched == []  # nothing fetched
    assert r["matches"] == 0 and r["complete"] is False
    assert "allow_full_scan" in r["note"] and r["estimated_seconds"] >= 300


async def test_short_full_scan_runs_without_opt_in(fake):
    cache = {BASE: listing(48, range(24), 1)}  # 2 pages, page 1 cached
    f = fake(cache, {BASE + "?page=2": listing(48, range(24, 48), 2)})
    assert server.full_scan_estimate(BASE) == (2, 10)
    r = await server.search_cars(_Ctx())
    assert f.fetched == [BASE + "?page=2"] and r["listing_scanned"] == 48


async def test_full_scan_with_opt_in_fetches_everything(fake):
    live = {BASE + ("" if p == 1 else f"?page={p}"): listing(24 * 12, range(24 * (p - 1), 24 * p), p) for p in range(1, 13)}
    f = fake({}, live)
    r = await server.search_cars(_Ctx(), allow_full_scan=True)
    assert len(f.fetched) == 12  # beyond the default max_pages of 10
    assert r["complete"] and r["listing_scanned"] == 288 and r["consistent"]


async def test_majority_count_is_reference_and_refetch_is_budgeted(fake):
    # 10 pages: pages 1-2 freshly refetched last time (count 239), pages 3-10
    # older but agreeing (count 240). The minority must be refetched, not the
    # majority, and never more than REFETCH_BUDGET pages.
    total = 240
    cache = {}
    for p in range(1, 11):
        cache[server.page_url(URL, p)] = listing(239 if p <= 2 else total, range(24 * (p - 1), 24 * p), 1000 if p <= 2 else 10)
    live = {server.page_url(URL, p): listing(total, range(24 * (p - 1), 24 * p), 2000) for p in range(1, 11)}
    f = fake(cache, live)
    scan = await server.fetch_listing(URL, 10)
    assert scan.refetched == [1, 2] and len(f.fetched) == 2
    assert scan.consistent and scan.total == total


async def test_refetch_budget_caps_requests(fake):
    cache = {server.page_url(URL, p): listing(240 if p % 2 else 241, range(24 * (p - 1), 24 * p), p) for p in range(1, 11)}
    live = {server.page_url(URL, p): listing(242, range(24 * (p - 1), 24 * p), 100) for p in range(1, 11)}
    f = fake(cache, live)
    scan = await server.fetch_listing(URL, 10)
    assert len(f.fetched) == server.REFETCH_BUDGET
    assert not scan.consistent


async def test_404_is_cached(fake):
    brand = BASE + "mercedes-benz/offers/electric/"
    f = fake({}, {})
    assert (await server.fetch_listing(brand, 10)).total == 0
    assert (await server.fetch_listing(brand, 10)).total == 0
    assert f.fetched == [brand]  # second call served from the negative cache


async def test_degraded_pages_are_reported(fake):
    p1 = dict(listing(24, range(24), 1), degraded=True)
    f = fake({URL: p1}, {})
    r = await server.search_cars(_Ctx(), fuel="electric")
    assert r["degraded"] is True and "degraded" in r["note"].lower()
