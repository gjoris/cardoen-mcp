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
    assert d["flags"] == {"heat_pump": True, "tow_hitch": True, "camera_360": False}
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
