"""Edge cases of the parser and server helpers, for full branch coverage."""

import json
import runpy

import pytest
from conftest import Ctx
from helpers import detail_page, page, search_page, sitemap, vehicle
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from cardoen_mcp import parse, server
from cardoen_mcp.fetch import FetchError

# -- devalue / Nuxt payload --------------------------------------------------


def test_devalue_tagged_types_and_shared_refs():
    payload = [
        {"d": 1, "s": 2, "m": 3, "b": 4, "neg": -1, "a": 5, "a2": 5, "e": 6},
        ["Date", "2024-06-10T00:00:00Z"],
        ["Set", 7, 7],
        ["Map", 7, 8],
        ["BigInt", "1"],
        [7, 8],
        ["EmptyRef"],
        "x",
        42,
    ]
    out = parse.decode_devalue(payload)
    assert out == {
        "d": "2024-06-10T00:00:00Z", "s": ["x", "x"], "m": {"x": 42}, "b": None,
        "neg": None, "a": ["x", 42], "a2": ["x", 42], "e": None,
    }
    assert out["a"] is out["a2"]  # memoised, not decoded twice


def test_devalue_rejects_empty_and_non_int_refs():
    with pytest.raises(parse.ParseError):
        parse.decode_devalue([])
    assert parse.decode_devalue([{"k": "notanindex", "t": True}]) == {"k": None, "t": None}


def test_nuxt_payload_errors():
    bad_json = '<script id="__NUXT_DATA__" type="application/json">{oops</script>'
    with pytest.raises(parse.ParseError, match="invalid"):
        parse.nuxt_data(bad_json)
    no_data = '<script id="__NUXT_DATA__" type="application/json">["x"]</script>'
    with pytest.raises(parse.ParseError, match="no data"):
        parse.nuxt_data(no_data)


def test_search_page_skips_unrelated_and_malformed_keys():
    html = page({
        "other": {"result": {}},
        "srp-search:a": "not a dict",
        "srp-search:b": {"result": {"vehicles": "nope"}},
        "srp-search:c": {"result": {"vehicles": [vehicle(1), "junk"]}},
    })
    count, vehicles = parse.parse_search_page(html)
    assert count == 1 and len(vehicles) == 1  # count missing -> len(vehicles)
    with pytest.raises(parse.ParseError, match="srp-search"):
        parse.parse_search_page(page({"srp-search:x": {"result": None}}))


def test_detail_page_errors():
    with pytest.raises(parse.ParseError, match="vdp-vehicle"):
        parse.parse_detail_page(page({"x": 1, "vdp-vehicle:a": "s", "vdp-vehicle:b": {"vehicle": None}}))


# -- JSON-LD ------------------------------------------------------------------


def _ld(obj):
    return f'<script type="application/ld+json">{json.dumps(obj)}</script>'


def test_jsonld_cars_skip_bad_entries():
    good = {"item": {"url": "https://www.cardoen.be/en/auto/a/b/c/1", "offers": {"price": "n/a"}}}
    html = (
        _ld(["not", "a", "dict"])
        + _ld({"@type": "Other"})
        + _ld({"@type": "ItemList", "itemListElement": ["junk", {"item": "x"}, {"item": {"url": "https://x"}}, good]})
        + '<script type="application/ld+json">{broken</script>'
    )
    count, cars, degraded = parse.parse_search_page_any(html)
    assert degraded and count == 24 and [c["id"] for c in cars] == ["1"]
    assert cars[0]["price_eur"] is None


def test_showroom_page_edge_cases():
    url = "https://showrooms.cardoen.be/cardoen/nl/branch/x/1"
    html = (
        _ld(["list"])
        + _ld({"@graph": ["junk", {"@type": "Place"}, {"@type": "LocalBusiness", "@id": "other", "url": "other"}]})
        + _ld({"@type": "LocalBusiness", "url": url, "name": "Cardoen X", "geo": {"latitude": "n/a"}})
    )
    room = parse.parse_showroom_page(html, url)
    assert room["name"] == "Cardoen X" and room["lat"] is None and room["street"] is None
    assert parse.parse_showroom_page(_ld({"@type": "Place"}), url) is None


# -- make resolution, flags, details -----------------------------------------


def test_resolve_make_without_hyphens():
    assert parse.resolve_make("mercedesbenz", ["mercedes-benz", "volvo"]) == "mercedes-benz"


def test_suggest_makes_falls_back_to_prefix():
    assert parse.suggest_makes("volxxxxxxxx", ["volvo", "volkswagen"]) == ["volvo", "volkswagen"]


def test_two_negations_keep_first_evidence():
    flags, evidence = parse.equipment_flags(["zonder trekhaak", "geen trekhaak"])
    assert flags["tow_hitch"] is False and evidence["tow_hitch"] == "zonder trekhaak"


def test_detail_skips_malformed_equipment_and_media():
    v = vehicle(1, equipments=["junk", {"genericDescription": ""}, {"manufacturerDescription": "Warmtepomp"}],
                highlights=["junk"], media=["junk", {"type": "video", "url": "v"}, {"type": "photo", "url": "p"}])
    d = parse.detail(v)
    assert [e["name"] for e in d["equipment"]] == ["Warmtepomp"]
    assert d["flags"]["heat_pump"] is True and d["photos"] == ["p"]


def test_summarize_handles_missing_registration_and_promotions():
    s = parse.summarize({"id": 1, "firstRegistrationDate": None, "promotions": ["junk", {"label": "x"}]})
    assert s["year"] is None and s["promotions"] == ["x"]
    assert parse._s(None) is None and parse._s("   ") is None


# -- server -------------------------------------------------------------------


async def test_search_validation():
    with pytest.raises(ToolError, match="max_pages"):
        await server.search_cars(Ctx(), fuel="electric", max_pages=0)
    with pytest.raises(ToolError, match="invalid make"):
        await server.search_cars(Ctx(), make="x" * 60)


async def test_search_turns_fetch_errors_into_tool_errors(site):
    site.add(server.SITEMAP_URL, sitemap(["volvo"]))
    site.add("https://www.cardoen.be/en/search-car/volvo/offers/", "down", status=503)
    with pytest.raises(ToolError, match="HTTP 503"):
        await server.search_cars(Ctx(), make="volvo")


async def test_brand_index_handles_errors_and_empty_sitemaps(site):
    site.add(server.SITEMAP_URL, "down", status=500)
    assert await server.brand_index() is None
    server.fetcher()._cache_path(server.SITEMAP_URL).unlink(missing_ok=True)
    site.add(server.SITEMAP_URL, sitemap([]))
    assert await server.brand_index() is None


async def test_paging_dedupes_and_handles_vanishing_pages(site):
    url = "https://www.cardoen.be/en/search-car/electric/"
    cars = [vehicle(i) for i in range(24)]
    site.add(url, search_page(26, cars))
    site.add(url + "?page=2", search_page(25, [vehicle(23), vehicle(24)]))  # 23 repeated
    scan = await server.fetch_listing(url, 10)
    assert len(scan.vehicles) == 25 and not scan.consistent


async def test_refetch_that_404s_marks_truncated(site, monkeypatch):
    url = "https://www.cardoen.be/en/search-car/electric/"
    site.add(url, search_page(48, [vehicle(i) for i in range(24)]))
    site.add(url + "?page=2", search_page(47, [vehicle(i) for i in range(24, 47)]))
    f = server.fetcher()
    real = f.cached

    async def cached(u, ttl, parse_fn, force=False):
        if force:
            site.pages.pop(u)  # the page disappears before the refetch
        return await real(u, ttl, parse_fn, force)

    monkeypatch.setattr(f, "cached", cached)
    scan = await server.fetch_listing(url, 10)
    assert scan.refetched and not scan.consistent


def test_apply_filters_price_and_missing_values():
    cars = [parse.summarize(vehicle(1, price=10000)), parse.summarize(vehicle(2, price=None, km=None))]
    kw = dict(make=None, model=None, fuel=None, year_min=None)
    assert [c["id"] for c in server.apply_filters(cars, price_min=5000, price_max=None, km_max=None, **kw)] == ["1"]
    assert server.apply_filters(cars, price_min=None, price_max=5000, km_max=None, **kw) == []
    assert [c["id"] for c in server.apply_filters(cars, price_min=None, price_max=None, km_max=999999, **kw)] == ["1"]
    petrol = parse.summarize(vehicle(3, fuel="gasoline"))
    assert server.apply_filters([petrol], **dict(kw, fuel="electric"), price_min=None, price_max=None, km_max=None) == []


async def test_get_car_uses_known_url_and_cache(site):
    v = vehicle(7)
    known = parse.detail_url(v)
    server.fetcher().cache_put("idx:7", known)
    site.add(known, detail_page(v))
    assert (await server.get_car(" 7 "))["id"] == "7"
    assert (await server.get_car("7"))["id"] == "7"
    assert site.requests == [known]  # second call from cache


async def test_get_car_parse_error(site):
    site.add("https://www.cardoen.be/nl/auto/-/-/-/8", "<html>no data</html>")
    with pytest.raises(ToolError, match="__NUXT_DATA__"):
        await server.get_car("8")


async def test_showrooms_without_coordinates_and_errors(site):
    url = "https://showrooms.cardoen.be/cardoen/nl/branch/x/lier/1"
    nogeo = "https://showrooms.cardoen.be/cardoen/nl/branch/x/geel/2"
    empty = "https://showrooms.cardoen.be/cardoen/nl/branch/x/none/3"
    site.add("https://www.cardoen.be/nl/", f'<a href="{url}"></a><a href="{nogeo}"></a><a href="{empty}"></a>')
    site.add(url, _ld({"@type": "LocalBusiness", "@id": url, "name": "Lier", "geo": {"latitude": 51.12, "longitude": 4.54}}))
    site.add(nogeo, _ld({"@type": "LocalBusiness", "@id": nogeo, "name": "Geel"}))
    site.add(empty, "<html></html>")
    r = await server.list_showrooms(Ctx())
    assert [x["name"] for x in r["showrooms"]] == ["Geel", "Lier"]  # sorted by url, no distance
    r = await server.list_showrooms(Ctx(), lat=51.1, lon=4.6)
    assert [x["name"] for x in r["showrooms"]] == ["Lier", "Geel"] and "distance_km" not in r["showrooms"][1]


async def test_showrooms_fetch_error(site):
    site.add("https://www.cardoen.be/nl/", "down", status=500)
    with pytest.raises(ToolError, match="HTTP 500"):
        await server.list_showrooms(Ctx())


def test_main_runs_stdio(monkeypatch):
    seen = []
    monkeypatch.setattr(MCPServer, "run", lambda self, transport="stdio": seen.append(transport))
    server.main()
    with pytest.warns(RuntimeWarning, match="found in sys.modules"):
        runpy.run_module("cardoen_mcp.server", run_name="__main__")
    assert seen == ["stdio", "stdio"]


def test_fetcher_is_created_once():
    assert server.fetcher() is server.fetcher()


def test_fetch_error_is_a_runtime_error():
    assert issubclass(FetchError, RuntimeError)


def test_server_reports_package_version():
    from importlib.metadata import version

    assert server.mcp.version == version("cardoen-mcp") != ""
