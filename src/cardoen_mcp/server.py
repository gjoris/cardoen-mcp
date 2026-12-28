"""Read-only MCP server (stdio) for the used-car stock of Cardoen."""

from __future__ import annotations

import logging
import math
import re
import time
from importlib.metadata import version
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Literal

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import parse
from .fetch import Fetcher, FetchError, NotFound

BASE = "https://www.cardoen.be"
LIST_TTL = 3600  # 1 hour
DETAIL_TTL = 86400  # 1 day
# Bump the version when the shape of get_car output changes.
DETAIL_KEY = "detail:v2:"
SHOWROOM_TTL = 7 * 86400
SITEMAP_TTL = 7 * 86400
SITEMAP_URL = "https://www.cardoen.be/sitemap-search.xml"
PAGE_SIZE = 24
# Max pages fetched again when pages disagree on the stock count (10 s each).
REFETCH_BUDGET = 5

Fuel = Literal[
    "electric",
    "petrol",
    "diesel",
    "plug-in-hybrid",
    "full-hybrid",
    "mild-hybrid",
    "mild-hybrid-petrol",
    "mild-hybrid-diesel",
]

# Fuel path segment -> energyType ids found in the data.
FUEL_IDS: dict[str, set[str]] = {
    "electric": {"electric"},
    "petrol": {"gasoline"},
    "diesel": {"diesel"},
    "plug-in-hybrid": {"plugin-hybrid-gasoline", "plugin-hybrid-diesel"},
    "full-hybrid": {"full-hybrid-gasoline", "full-hybrid-diesel"},
    "mild-hybrid": {"mild-hybrid-gasoline", "mild-hybrid-diesel"},
    "mild-hybrid-petrol": {"mild-hybrid-gasoline"},
    "mild-hybrid-diesel": {"mild-hybrid-diesel"},
}

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")

mcp = MCPServer(
    name="cardoen",
    version=version("cardoen-mcp"),
    instructions=(
        "Read-only access to the used and nearly-new car stock of Cardoen "
        "(cardoen.be, Belgium). Cardoen sells centrally: cars have no fixed "
        "showroom and are delivered to a showroom of choice. The site asks for "
        "10 s between requests, so a first search can take ~10 s per 24 cars; "
        "results are cached for an hour. Narrow searches with `fuel` and/or "
        "`make` to keep them fast."
    ),
)
_fetcher: Fetcher | None = None


def fetcher() -> Fetcher:
    global _fetcher
    if _fetcher is None:
        _fetcher = Fetcher()
    return _fetcher


def list_url(make: str | None, fuel: str | None) -> str:
    """Build a robots-allowed search URL (path segments only, no filters)."""
    if make:
        return f"{BASE}/en/search-car/{make}/offers/" + (f"{fuel}/" if fuel else "")
    if fuel:
        return f"{BASE}/en/search-car/{fuel}/"
    return f"{BASE}/en/search-car/"


def _parse_list(_final: str, html: str) -> dict[str, Any]:
    count, cars, degraded = parse.parse_search_page_any(html)
    return {"count": count, "vehicles": cars, "fetched_at": time.time(), "degraded": degraded}


def page_url(url: str, p: int) -> str:
    return url if p == 1 else f"{url}?page={p}"


def pages_for(count: int) -> int:
    return max(1, math.ceil(count / PAGE_SIZE))


@dataclass
class Scan:
    vehicles: list[dict[str, Any]] = field(default_factory=list)
    total: int = 0  # count reported by the freshest page
    pages_total: int = 0
    pages_fetched: int = 0
    consistent: bool = True  # all pages agreed on the stock count
    refetched: list[int] = field(default_factory=list)
    degraded: bool = False  # some pages only had the JSON-LD fallback


async def fetch_listing(url: str, max_pages: int, ctx: Context | None = None) -> Scan:
    """Fetch up to max_pages pages of a listing and check they belong together.

    Every page reports the total stock count. Pages taken from the cache at
    different ages, or stock that changes while paging (10 s per page), make
    those counts disagree, which means a car may be skipped at a page
    boundary. The most common count is taken as the reference; up to
    REFETCH_BUDGET pages that differ (oldest first) are fetched again once.
    If pages still disagree the scan is marked inconsistent.
    """
    f = fetcher()
    if f.cache_get(f"404:{url}", LIST_TTL):
        return Scan()
    try:
        first = await f.cached(url, LIST_TTL, _parse_list)
    except NotFound:
        # Remember the miss so repeated searches don't spend 10 s on it.
        f.cache_put(f"404:{url}", True)
        return Scan()
    n = min(pages_for(first["count"]), max_pages)
    results: dict[int, dict[str, Any]] = {1: first}
    truncated = False
    for p in range(2, n + 1):
        if ctx is not None:
            await ctx.report_progress(p - 1, n, f"page {p}/{n} (10 s between requests)")
        try:
            results[p] = await f.cached(page_url(url, p), LIST_TTL, _parse_list)
        except NotFound:
            truncated = True  # stock shrank since page 1
            break

    def reference() -> int:
        counts = Counter(r["count"] for r in results.values())
        best = max(counts.values())
        tied = {c for c, k in counts.items() if k == best}
        # On a tie, trust the most recently fetched page.
        newest = max(
            (r for r in results.values() if r["count"] in tied),
            key=lambda r: r.get("fetched_at") or 0,
        )
        return newest["count"]

    refetched: list[int] = []
    if len({r["count"] for r in results.values()}) > 1:
        ref = reference()
        stale = sorted(
            (p for p, r in results.items() if r["count"] != ref),
            key=lambda p: results[p].get("fetched_at") or 0,
        )[:REFETCH_BUDGET]
        for p in sorted(stale):
            try:
                results[p] = await f.cached(page_url(url, p), LIST_TTL, _parse_list, force=True)
            except NotFound:
                del results[p]
                truncated = True
            refetched.append(p)
    consistent = not truncated and len({r["count"] for r in results.values()}) <= 1

    seen: set[str] = set()
    unique = []
    for p in sorted(results):
        for v in results[p]["vehicles"]:
            if v["id"] not in seen:
                seen.add(v["id"])
                unique.append(v)
                # Remember the canonical detail URL so get_car avoids a redirect.
                f.cache_put(f"idx:{v['id']}", v["url"])
    total = reference() if results else 0
    degraded = any(r.get("degraded") for r in results.values())
    return Scan(unique, total, pages_for(total), len(results), consistent, refetched, degraded)


def full_scan_estimate(url: str) -> tuple[int, int]:
    """(pages, seconds) a full scan of url would take with the current cache."""
    f = fetcher()
    first = f.cache_get(url, LIST_TTL) or f.cache_get(url, float("inf"))
    pages = pages_for(first["count"]) if first else 35
    cold = sum(1 for p in range(1, pages + 1) if f.cache_get(page_url(url, p), LIST_TTL) is None)
    return pages, cold * 10


def _norm(s: str | None) -> str:
    return parse.slugify(s).replace("-", "")


async def brand_index() -> list[str] | None:
    """Brand slugs Cardoen has in stock, from sitemap-search.xml (cached).

    Returns None when the sitemap cannot be fetched or parsed, so callers can
    fall back to guessing the slug.
    """
    try:
        slugs = await fetcher().cached(
            SITEMAP_URL, SITEMAP_TTL, lambda _u, xml: parse.brand_slugs(xml)
        )
    except FetchError:
        return None
    return slugs or None


def apply_filters(
    vehicles: list[dict[str, Any]],
    *,
    make: str | None,
    model: str | None,
    fuel: str | None,
    price_min: int | None,
    price_max: int | None,
    year_min: int | None,
    km_max: int | None,
    include_sold: bool = False,
    include_reserved: bool = False,
) -> list[dict[str, Any]]:
    out = []
    for v in vehicles:
        if not include_sold and v["availability"] == "sold":
            continue
        if not include_reserved and v["availability"] == "reserved":
            continue
        if make and _norm(v["make"]) != _norm(make):
            continue
        if model and _norm(model) not in _norm(v["model"]):
            continue
        # fuel None only happens in degraded mode, where the listing URL
        # already selected the fuel.
        if fuel and v["fuel"] is not None and v["fuel"] not in FUEL_IDS[fuel]:
            continue
        price = v["price_eur"]
        if price_min is not None and (price is None or price < price_min):
            continue
        if price_max is not None and (price is None or price > price_max):
            continue
        if year_min is not None and (v["year"] is None or v["year"] < year_min):
            continue
        km = v["mileage_km"]
        if km_max is not None and (km is None or km > km_max):
            continue
        out.append(v)
    return out


@mcp.tool(title="Search Cardoen cars")
async def search_cars(
    ctx: Context,
    make: str | None = None,
    model: str | None = None,
    fuel: Fuel | None = None,
    price_min: int | None = None,
    price_max: int | None = None,
    year_min: int | None = None,
    km_max: int | None = None,
    sort: Literal["price", "km", "year_desc"] = "price",
    include_sold: bool = False,
    include_reserved: bool = False,
    max_pages: int = 10,
    allow_full_scan: bool = False,
) -> dict[str, Any]:
    """Search the Cardoen stock. Filters are applied locally.

    make: brand, e.g. "volvo", "Citroën", "mercedes", "VW" (matched against
    the brands in Cardoen's sitemap; fetches only that brand's listing; an
    unknown make returns no cars plus suggestions). model: substring of the model name, e.g. "ex30",
    "ioniq 5". fuel: fetches only that fuel's listing. price in EUR incl. VAT;
    year_min = first-registration year. Cars marked sold or reserved are
    skipped unless include_sold / include_reserved is true; every car keeps
    its availability field. max_pages caps how many 24-car pages
    are fetched (10 s each on a cold cache). Without make or fuel the whole
    stock (~35 pages, ~6 min cold) is needed: that only runs with
    allow_full_scan=true (max_pages is then ignored); otherwise you get an
    estimate. Pages are cached, so an interrupted scan resumes where it
    stopped. consistent=false means the stock changed while paging and a car
    may be missing; retry later.
    """
    if not 1 <= max_pages <= 50:
        raise ToolError("max_pages must be between 1 and 50")
    make_slug = parse.slugify(make) if make else None
    if make_slug and not _SLUG_RE.match(make_slug):
        raise ToolError(f"invalid make: {make!r}")
    if make:
        slugs = await brand_index()
        if slugs:
            resolved = parse.resolve_make(make, slugs)
            if resolved is None:
                hint = parse.suggest_makes(make, slugs)
                return {
                    "source": SITEMAP_URL,
                    "listing_total": 0,
                    "listing_scanned": 0,
                    "complete": True,
                    "note": (
                        f"Cardoen has no make matching {make!r} in stock."
                        + (f" Did you mean: {', '.join(hint)}?" if hint else "")
                    ),
                    "makes_in_stock": slugs,
                    "matches": 0,
                    "cars": [],
                }
            make_slug = resolved
    url = list_url(make_slug, fuel)
    note = None
    if not make_slug and not fuel:
        pages, seconds = full_scan_estimate(url)
        if not allow_full_scan and seconds > 60:
            return {
                "source": url,
                "listing_total": None,
                "listing_scanned": 0,
                "complete": False,
                "consistent": True,
                "estimated_seconds": seconds,
                "note": (
                    f"Searching the whole stock needs ~{pages} pages, about "
                    f"{round(seconds / 60)} min with the current cache (10 s per "
                    "page). Give make and/or fuel, or set allow_full_scan=true."
                ),
                "matches": 0,
                "cars": [],
            }
        max_pages = 60
    try:
        scan = await fetch_listing(url, max_pages, ctx)
        if scan.total == 0 and make_slug and fuel:
            # Unknown brand slug (404): fall back to the fuel listing and
            # filter the make locally.
            url = list_url(None, fuel)
            note = f"No {fuel} listing for {make_slug}; searched the {fuel} listing instead."
            scan = await fetch_listing(url, max_pages, ctx)
    except (FetchError, parse.ParseError) as e:
        raise ToolError(str(e)) from e
    hits = apply_filters(
        scan.vehicles,
        make=make_slug,
        model=model,
        fuel=fuel,
        price_min=price_min,
        price_max=price_max,
        year_min=year_min,
        km_max=km_max,
        include_sold=include_sold,
        include_reserved=include_reserved,
    )
    if sort == "year_desc":
        hits.sort(key=lambda v: v["first_registration"] or "", reverse=True)
    else:
        field = "price_eur" if sort == "price" else "mileage_km"
        hits.sort(key=lambda v: (v[field] is None, v[field] or 0))
    complete = scan.pages_fetched >= scan.pages_total
    if not complete:
        note = (
            f"Only {scan.pages_fetched} of {scan.pages_total} page(s) scanned; "
            "raise max_pages or narrow with make/fuel."
        )
    elif scan.degraded:
        note = (
            "Degraded: cardoen.be page layout changed, only name, price and URL "
            "are available; year and km filters drop these cars. Please report."
        )
    elif not scan.consistent:
        note = (
            "Stock changed while paging; a car may be missing. Retry later."
            + (f" {note}" if note else "")
        )
    return {
        "source": url,
        "listing_total": scan.total,
        "listing_scanned": len(scan.vehicles),
        "complete": complete,
        "consistent": scan.consistent,
        "refetched_pages": scan.refetched,
        "degraded": scan.degraded,
        "note": note,
        "matches": len(hits),
        "cars": hits,
    }


@mcp.tool(title="Get Cardoen car details")
async def get_car(car_id: str) -> dict[str, Any]:
    """Full details for one car: battery capacity and state of health (SoH),
    complete equipment list and flags for heat pump, tow hitch and 360° camera.

    car_id is the numeric id from search_cars (also the last URL segment).
    Flags are tri-state keyword matches on the equipment list: true = listed,
    false = explicitly excluded, null = not listed (unknown; Cardoen rarely
    lists heat pumps or 360° cameras). flag_evidence shows the matching line.
    """
    if not re.fullmatch(r"\d{1,10}", car_id.strip()):
        raise ToolError("car_id must be numeric, e.g. '340593'")
    car_id = car_id.strip()
    f = fetcher()
    # Build the canonical URL from cached list data when we have it, to avoid
    # an extra redirect (and thus an extra 10 s request).
    url = f"{BASE}/nl/auto/-/-/-/{car_id}"
    known = f.cache_get(f"idx:{car_id}", DETAIL_TTL * 30)
    if known:
        url = known

    def _p(_final: str, html: str) -> dict[str, Any]:
        return parse.detail(parse.parse_detail_page(html))

    try:
        data = f.cache_get(f"{DETAIL_KEY}{car_id}", DETAIL_TTL)
        if data is None:
            final, html = await f.get_html(url)
            data = _p(final, html)
            f.cache_put(f"{DETAIL_KEY}{car_id}", data)
    except NotFound as e:
        raise ToolError(f"car {car_id} not found (sold or removed)") from e
    except (FetchError, parse.ParseError) as e:
        raise ToolError(str(e)) from e
    return data


def _parse_links(_final: str, html: str) -> list[str]:
    return parse.showroom_links(html)


def _haversine(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


@mcp.tool(title="List Cardoen showrooms")
async def list_showrooms(
    ctx: Context, lat: float | None = None, lon: float | None = None
) -> dict[str, Any]:
    """The Cardoen showrooms with address and coordinates.

    Cars are not tied to a showroom: Cardoen sells centrally and delivers to
    the showroom you choose. Pass lat/lon (e.g. Berlaar: 51.117, 4.659) to
    get distance_km (straight line) and sort by distance.
    """
    f = fetcher()
    try:
        links = await f.cached(f"{BASE}/nl/", SHOWROOM_TTL, _parse_links)
        rooms = []
        for i, link in enumerate(links, 1):
            await ctx.report_progress(i, len(links), "showroom pages")
            room = await f.cached(link, SHOWROOM_TTL, lambda u, h, link=link: parse.parse_showroom_page(h, link))
            if room:
                rooms.append(room)
    except (FetchError, parse.ParseError) as e:
        raise ToolError(str(e)) from e
    if lat is not None and lon is not None:
        for r in rooms:
            if r["lat"] is not None and r["lon"] is not None:
                r["distance_km"] = round(_haversine(lat, lon, r["lat"], r["lon"]), 1)
        rooms.sort(key=lambda r: r.get("distance_km", 1e9))
    return {"count": len(rooms), "showrooms": rooms}


def main() -> None:
    # httpx logs every request at INFO; keep stderr quiet.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    mcp.run("stdio")


if __name__ == "__main__":
    main()
