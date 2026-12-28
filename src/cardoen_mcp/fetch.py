"""Polite HTTP fetching with a cross-process rate limit and a disk cache.

* www.cardoen.be asks for ``Crawl-delay: 10`` in robots.txt. The delay is
  enforced across all running instances of this server via a lock file, so
  several MCP clients on one machine still share a single 10 s budget.
* Only parsed results (small JSON) are cached, never raw HTML.
"""

from __future__ import annotations

import asyncio
import fcntl
import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

import httpx

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)

# Seconds between requests per host.
HOST_DELAY = {
    "www.cardoen.be": 10.0,
    "showrooms.cardoen.be": 2.0,
}
ALLOWED_HOSTS = set(HOST_DELAY)

# Path patterns that robots.txt on www.cardoen.be disallows (subset that
# could ever be relevant to us). Checked before every request as a guard.
_DISALLOWED = re.compile(
    r"hasPromotion|optionsAndEquipments|pricesTotal|pricesMonthly|mileage|"
    r"fiscalPower|horsepower|fuelTypes|doorsNumber|colors|promotions|orderBy|"
    r"text=|years%5B|vehicleId|compare\?|offer_hash|offer_aid|/reservati|/rdv|"
    r"/appointment|/afspraak",
    re.I,
)

MAX_BYTES = 5_000_000


def cache_dir() -> Path:
    d = os.environ.get("CARDOEN_MCP_CACHE_DIR")
    p = Path(d) if d else Path.home() / ".cache" / "cardoen-mcp"
    p.mkdir(parents=True, exist_ok=True)
    return p


class FetchError(RuntimeError):
    pass


class NotFound(FetchError):
    pass


def check_allowed(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in ALLOWED_HOSTS:
        raise FetchError(f"refusing to fetch non-Cardoen URL: {url}")
    if parts.hostname == "www.cardoen.be" and _DISALLOWED.search(
        parts.path + ("?" + parts.query if parts.query else "")
    ):
        raise FetchError(f"URL is disallowed by robots.txt: {url}")


class Fetcher:
    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._client = client or httpx.AsyncClient(
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "text/html,application/xhtml+xml",
                "Accept-Language": "nl-BE,nl;q=0.9,en;q=0.8",
            },
            timeout=httpx.Timeout(30.0),
            follow_redirects=False,
        )
        self._lock = asyncio.Lock()

    # -- cache -------------------------------------------------------------
    @staticmethod
    def _cache_path(key: str) -> Path:
        return cache_dir() / (hashlib.sha256(key.encode()).hexdigest()[:32] + ".json")

    def cache_get(self, key: str, ttl: float) -> Any | None:
        p = self._cache_path(key)
        try:
            entry = json.loads(p.read_text())
        except (OSError, ValueError):
            return None
        if time.time() - entry.get("t", 0) > ttl:
            return None
        return entry.get("data")

    def cache_put(self, key: str, data: Any) -> None:
        p = self._cache_path(key)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps({"t": time.time(), "key": key, "data": data}))
        tmp.replace(p)

    # -- rate limit --------------------------------------------------------
    async def _wait_turn(self, host: str) -> None:
        delay = HOST_DELAY.get(host, 10.0)
        lock_path = cache_dir() / f"ratelimit-{host}.lock"
        while True:
            with open(lock_path, "a+") as fh:
                fcntl.flock(fh, fcntl.LOCK_EX)
                try:
                    fh.seek(0)
                    raw = fh.read().strip()
                    last = float(raw) if raw else 0.0
                    wait = last + delay - time.time()
                    if wait <= 0:
                        fh.seek(0)
                        fh.truncate()
                        fh.write(str(time.time()))
                        fh.flush()
                        return
                finally:
                    fcntl.flock(fh, fcntl.LOCK_UN)
            await asyncio.sleep(min(wait, delay) + 0.05)

    # -- fetch -------------------------------------------------------------
    async def get_html(self, url: str, max_redirects: int = 2) -> tuple[str, str]:
        """GET a page, following redirects manually (each one rate-limited).

        Returns (final_url, html).
        """
        async with self._lock:
            for _ in range(max_redirects + 1):
                check_allowed(url)
                await self._wait_turn(urlsplit(url).hostname or "")
                try:
                    r = await self._client.get(url)
                except httpx.HTTPError as e:
                    raise FetchError(f"request failed for {url}: {e}") from e
                if r.status_code in (301, 302, 303, 307, 308):
                    loc = r.headers.get("location")
                    if not loc:
                        raise FetchError(f"redirect without location from {url}")
                    url = str(httpx.URL(url).join(loc))
                    continue
                if r.status_code in (404, 410):
                    raise NotFound(f"{r.status_code} for {url}")
                if r.status_code == 429:
                    raise FetchError("cardoen.be answered 429 Too Many Requests; try later")
                if r.status_code != 200:
                    raise FetchError(f"HTTP {r.status_code} for {url}")
                if len(r.content) > MAX_BYTES:
                    raise FetchError(f"response too large from {url}")
                return url, r.text
            raise FetchError(f"too many redirects for {url}")

    async def cached(
        self,
        url: str,
        ttl: float,
        parse: Callable[[str, str], Any],
        force: bool = False,
    ) -> Any:
        """Return parse(final_url, html) from cache or by fetching.

        force=True skips the cache read (the result is still stored).
        """
        hit = None if force else self.cache_get(url, ttl)
        if hit is not None:
            return hit
        final_url, html = await self.get_html(url)
        data = parse(final_url, html)
        self.cache_put(url, data)
        return data

    async def aclose(self) -> None:
        await self._client.aclose()
