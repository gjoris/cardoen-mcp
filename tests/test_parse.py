import json

import pytest

from cardoen_mcp import parse
from cardoen_mcp.fetch import FetchError, check_allowed
from cardoen_mcp.server import apply_filters, list_url


def devalue(obj):
    """Minimal devalue encoder, enough to build synthetic Nuxt payloads."""
    out: list = []

    def enc(v):
        i = len(out)
        out.append(None)
        if isinstance(v, dict):
            out[i] = {k: enc(x) for k, x in v.items()}
        elif isinstance(v, list):
            out[i] = [enc(x) for x in v]
        else:
            out[i] = v
        return i

    root = len(out)
    out.append(["ShallowReactive", 1])
    enc({"data": obj, "state": {}})
    assert root == 0
    return out


def page(data, extra=""):
    payload = json.dumps(devalue(data))
    return (
        "<html><head>"
        f'<script type="application/json" data-nuxt-data="nuxt-app" id="__NUXT_DATA__">{payload}</script>'
        f"</head><body>{extra}</body></html>"
    )


CAR = {
    "id": "340593",
    "makerName": "Volvo",
    "modelName": "EX30",
    "engineName": "69 kwh rwd single motor extended range plus 272 AT",
    "energyType": {"id": "electric", "label": "Elektrisch"},
    "body": {"id": "suv"},
    "offerType": {"id": "nearly-new"},
    "mileage": {"km": 27618},
    "firstRegistrationDate": "2024-06-10",
    "sellingPriceWithTaxes": {"eur": 31999},
    "electricRange": {"wltp": {"km": 480}},
    "promotions": [{"label": "IN PRIJS VERLAAGD"}],
}


def test_search_page():
    html = page({"srp-search:/en/search-car/electric/": {"result": {"count": 92, "vehicles": [CAR]}}})
    count, vehicles = parse.parse_search_page(html)
    assert count == 92
    s = parse.summarize(vehicles[0])
    assert s["year"] == 2024 and s["price_eur"] == 31999 and s["fuel"] == "electric"
    assert s["url"] == (
        "https://www.cardoen.be/nl/auto/volvo/ex30/"
        "69-kwh-rwd-single-motor-extended-range-plus-272-at/340593"
    )


def test_detail_page_flags_and_battery():
    car = dict(CAR)
    car.update(
        {
            "electricBatteryCapacity": {"kwh": 69},
            "electricBatteryStateOfHealth": {"percent": 97},
            "equipments": [
                {"type": {"id": "standard"}, "category": {"id": "comfort"}, "genericDescription": "Warmtepomp"},
                {"type": {"id": "option"}, "category": {"id": "exterior"}, "genericDescription": "trekhaak afneembaar"},
                {"type": {"id": "standard"}, "category": {"id": "security"}, "genericDescription": "ABS"},
            ],
            "highlights": [{"id": "reverse-camera", "label": "Achteruitrijcamera"}],
        }
    )
    d = parse.detail(parse.parse_detail_page(page({"vdp-vehicle:nl:offer:340593:": {"vehicle": car}})))
    assert d["battery_kwh"] == 69 and d["battery_soh_percent"] == 97
    assert d["flags"] == {"heat_pump": True, "tow_hitch": True, "camera_360": None}
    assert d["flag_evidence"] == {
        "heat_pump": "Warmtepomp",
        "tow_hitch": "trekhaak afneembaar",
        "camera_360": None,
    }
    assert len(d["equipment"]) == 3


def test_missing_payload():
    with pytest.raises(parse.ParseError):
        parse.parse_search_page("<html></html>")


def test_devalue_never_executes_and_bounds():
    with pytest.raises(parse.ParseError):
        parse.decode_devalue([[5]])
    # Unknown tags are just data.
    assert parse.decode_devalue([["__import__", 1], "os"]) == [None, "os"]


def test_showrooms():
    url = "https://showrooms.cardoen.be/cardoen/nl/branch/belgie/vlaams-gewest/antwerpen/lier/lier/1476"
    ld = {
        "@type": "LocalBusiness",
        "@id": url,
        "name": "Cardoen Lier",
        "address": {"streetAddress": "Mechelsesteenweg 254/1", "postalCode": "2500", "addressLocality": "Lier"},
        "geo": {"latitude": "51.1226", "longitude": "4.5453"},
    }
    other = dict(ld, **{"@id": "https://showrooms.cardoen.be/x/1", "name": "Other"})
    html = (
        f'<a href="{url}?utm=1">x</a>'
        f'<script type="application/ld+json">{json.dumps({"@graph": [other]})}</script>'
        f'<script type="application/ld+json">{json.dumps(ld)}</script>'
    )
    assert parse.showroom_links(html) == [url]
    r = parse.parse_showroom_page(html, url)
    assert r["name"] == "Cardoen Lier" and r["lat"] == pytest.approx(51.1226)


def test_list_url_and_robots_guard():
    assert list_url(None, "electric") == "https://www.cardoen.be/en/search-car/electric/"
    assert list_url("volvo", "electric") == "https://www.cardoen.be/en/search-car/volvo/offers/electric/"
    check_allowed(list_url("volvo", None) + "?page=2")
    for bad in (
        "https://www.cardoen.be/en/search-car/?fuelTypes%5B%5D=electric",
        "https://www.cardoen.be/en/search-car/?mileage%5Bmax%5D=1",
        "https://example.com/",
        "http://www.cardoen.be/",
    ):
        with pytest.raises(FetchError):
            check_allowed(bad)


def test_filters():
    cars = [parse.summarize(CAR), parse.summarize(dict(CAR, id="2", firstRegistrationDate="2022-01-01"))]
    kw = dict(make=None, model=None, fuel="electric", price_min=18000, price_max=35000, km_max=None)
    assert [c["id"] for c in apply_filters(cars, year_min=2023, **kw)] == ["340593"]
    assert len(apply_filters(cars, year_min=None, **kw)) == 2
    assert apply_filters(cars, year_min=None, **dict(kw, model="ioniq")) == []


def test_sold_excluded_by_default():
    sold = parse.summarize(dict(CAR, availability={"id": "sold"}))
    kw = dict(make=None, model=None, fuel=None, price_min=None, price_max=None, year_min=None, km_max=None)
    assert apply_filters([sold], **kw) == []
    assert len(apply_filters([sold], include_sold=True, **kw)) == 1


def test_html_entities_unescaped():
    assert parse._s("Rue des Pipiers 34 (Blvd de l&#039;automobile)") == "Rue des Pipiers 34 (Blvd de l'automobile)"


SITEMAP = """<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
<url><loc>https://www.cardoen.be/en/search-car/</loc></url>
<url><loc>https://www.cardoen.be/en/search-car/electric/</loc></url>
<url><loc>https://www.cardoen.be/en/search-car/alfa-romeo/offers/</loc></url>
<url><loc>https://www.cardoen.be/en/search-car/alfa-romeo/tonale/offers/</loc></url>
<url><loc>https://www.cardoen.be/en/search-car/ds/offers/electric/</loc></url>
<url><loc>https://www.cardoen.be/en/search-car/ds/offers/</loc></url>
<url><loc>https://www.cardoen.be/en/search-car/mercedes-benz/offers/</loc></url>
<url><loc>https://www.cardoen.be/en/search-car/citroen/offers/</loc></url>
<url><loc>https://www.cardoen.be/en/search-car/volkswagen/offers/</loc></url>
<url><loc>https://www.cardoen.be/en/search-car/volvo/offers/</loc></url>
<url><loc>https://www.cardoen.be/nl/auto-kopen/volvo/offers/</loc></url>
</urlset>"""


def test_brand_slugs_from_sitemap():
    assert parse.brand_slugs(SITEMAP) == [
        "alfa-romeo", "citroen", "ds", "mercedes-benz", "volkswagen", "volvo"
    ]


def test_slugify_strips_accents():
    assert parse.slugify("Citroën") == "citroen"
    assert parse.slugify("Škoda") == "skoda"


@pytest.mark.parametrize(
    "given, expected",
    [
        ("volvo", "volvo"),
        ("Volvo", "volvo"),
        ("Citroën", "citroen"),
        ("Mercedes", "mercedes-benz"),
        ("mercedes benz", "mercedes-benz"),
        ("Alfa", "alfa-romeo"),
        ("DS Automobiles", "ds"),
        ("VW", "volkswagen"),
        ("vol", None),  # ambiguous prefix: volkswagen / volvo
        ("tesla", None),  # not in stock
        ("volvp", None),  # typo
    ],
)
def test_resolve_make(given, expected):
    slugs = parse.brand_slugs(SITEMAP)
    assert parse.resolve_make(given, slugs) == expected


def test_suggest_make():
    slugs = parse.brand_slugs(SITEMAP)
    assert parse.suggest_makes("volvp", slugs)[0] == "volvo"


def test_make_filter_uses_slug():
    benz = parse.summarize(dict(CAR, makerName="Mercedes-Benz"))
    kw = dict(model=None, fuel=None, price_min=None, price_max=None, year_min=None, km_max=None)
    assert len(apply_filters([benz], make="mercedes-benz", **kw)) == 1
    assert apply_filters([benz], make="volvo", **kw) == []


class _Ctx:
    async def report_progress(self, *a, **k):
        pass


async def test_search_cars_resolves_make(monkeypatch):
    from cardoen_mcp import server

    async def fake_index():
        return parse.brand_slugs(SITEMAP)

    seen = []

    async def fake_listing(url, max_pages, ctx=None):
        seen.append(url)
        return server.Scan([parse.summarize(dict(CAR, makerName="Mercedes-Benz"))], 1, 1, 1)

    monkeypatch.setattr(server, "brand_index", fake_index)
    monkeypatch.setattr(server, "fetch_listing", fake_listing)

    r = await server.search_cars(_Ctx(), make="Mercedes", fuel="electric")
    assert seen == ["https://www.cardoen.be/en/search-car/mercedes-benz/offers/electric/"]
    assert r["matches"] == 1

    seen.clear()
    r = await server.search_cars(_Ctx(), make="volvp")
    assert seen == []  # nothing fetched for an unknown make
    assert r["matches"] == 0 and "volvo" in r["note"] and "volvo" in r["makes_in_stock"]


async def test_search_cars_falls_back_without_sitemap(monkeypatch):
    from cardoen_mcp import server

    async def no_index():
        return None

    seen = []

    async def fake_listing(url, max_pages, ctx=None):
        seen.append(url)
        return server.Scan()

    monkeypatch.setattr(server, "brand_index", no_index)
    monkeypatch.setattr(server, "fetch_listing", fake_listing)
    await server.search_cars(_Ctx(), make="Citroën")
    assert seen == ["https://www.cardoen.be/en/search-car/citroen/offers/"]


@pytest.mark.parametrize(
    "items, expected",
    [
        ([], {"heat_pump": None, "tow_hitch": None, "camera_360": None}),
        (["trekhaak inklapbaar"], {"heat_pump": None, "tow_hitch": True, "camera_360": None}),
        (["zonder trekhaak"], {"heat_pump": None, "tow_hitch": False, "camera_360": None}),
        (["geen warmtepomp"], {"heat_pump": False, "tow_hitch": None, "camera_360": None}),
        (["Heat pump"], {"heat_pump": True, "tow_hitch": None, "camera_360": None}),
        (["360° camera"], {"heat_pump": None, "tow_hitch": None, "camera_360": True}),
        (["camera 360 graden"], {"heat_pump": None, "tow_hitch": None, "camera_360": True}),
        (["Surround View"], {"heat_pump": None, "tow_hitch": None, "camera_360": True}),
        (["rondomzicht camera"], {"heat_pump": None, "tow_hitch": None, "camera_360": True}),
        # A bare "360" is not a camera.
        (["koppel 360 Nm", "velgen 19 inch"], {"heat_pump": None, "tow_hitch": None, "camera_360": None}),
        (["achteruitrijcamera"], {"heat_pump": None, "tow_hitch": None, "camera_360": None}),
    ],
)
def test_equipment_flags_tri_state(items, expected):
    flags, _evidence = parse.equipment_flags(items)
    assert flags == expected


def test_positive_mention_wins_over_negation():
    flags, evidence = parse.equipment_flags(["zonder trekhaak", "trekhaak afneembaar"])
    assert flags["tow_hitch"] is True and evidence["tow_hitch"] == "trekhaak afneembaar"


async def test_get_car_ignores_old_cache_format(monkeypatch, tmp_path):
    from cardoen_mcp import server

    monkeypatch.setenv("CARDOEN_MCP_CACHE_DIR", str(tmp_path))
    f = server.fetcher()
    f.cache_put("detail:340593", {"flags": {"heat_pump": False}})  # v1 entry
    html = page({"vdp-vehicle:nl:offer:340593:": {"vehicle": CAR}})

    async def fake_get_html(url, max_redirects=2):
        return url, html

    monkeypatch.setattr(f, "get_html", fake_get_html)
    d = await server.get_car("340593")
    assert d["flags"]["heat_pump"] is None and "flags_note" in d


def test_reserved_excluded_by_default():
    reserved = parse.summarize(dict(CAR, availability={"id": "reserved"}))
    kw = dict(make=None, model=None, fuel=None, price_min=None, price_max=None, year_min=None, km_max=None)
    assert apply_filters([reserved], **kw) == []
    hit = apply_filters([reserved], include_reserved=True, **kw)
    assert hit[0]["availability"] == "reserved"


ITEM_LIST = {
    "@type": "ItemList",
    "numberOfItems": 2,
    "itemListElement": [
        {"@type": "ListItem", "position": 1, "item": {
            "@type": ["Car", "Product"],
            "name": "Volvo EX30 69 kwh rwd single motor extended range plus 272 AT",
            "url": "https://www.cardoen.be/en/auto/volvo/ex30/69-kwh-rwd-single-motor-extended-range-plus-272-at/340593?vehicleId=340593",
            "offers": {"@type": "Offer", "price": 31999, "priceCurrency": "EUR"},
        }},
        {"@type": "ListItem", "position": 2, "item": {"name": "broken"}},
    ],
}


def jsonld_page(extra_links=""):
    return (
        f'<script id="srp-item-list-jsonld" type="application/ld+json">{json.dumps(ITEM_LIST)}</script>'
        f'<a href="/en/search-car/electric/?page=2">2</a><a href="/en/search-car/electric/?page=4">4</a>{extra_links}'
    )


def test_jsonld_fallback_for_search_page():
    count, cars, degraded = parse.parse_search_page_any(jsonld_page())
    assert degraded is True
    assert count == 4 * 24  # estimated from the highest page link
    assert len(cars) == 1
    c = cars[0]
    assert (c["id"], c["make"], c["model"], c["price_eur"]) == ("340593", "volvo", "ex30", 31999)
    assert c["year"] is None and c["url"].endswith("/340593")


def test_nuxt_preferred_over_jsonld():
    html = page({"srp-search:/x": {"result": {"count": 1, "vehicles": [CAR]}}}, extra=jsonld_page())
    count, cars, degraded = parse.parse_search_page_any(html)
    assert (count, degraded, cars[0]["make"]) == (1, False, "Volvo")


def test_no_data_at_all_raises():
    with pytest.raises(parse.ParseError):
        parse.parse_search_page_any("<html>nothing</html>")


def test_unknown_fuel_is_kept_because_listing_is_per_fuel():
    _count, cars, _ = parse.parse_search_page_any(jsonld_page())
    kw = dict(make=None, model=None, price_min=None, price_max=35000, year_min=None, km_max=None)
    assert len(apply_filters(cars, fuel="electric", include_reserved=True, **kw)) == 1
