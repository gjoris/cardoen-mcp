"""Step definitions for the Gherkin scenarios in tests/features/."""

import json

import pytest
from conftest import Ctx, run
from helpers import detail_page, search_page, showroom_page, showroom_url, sitemap, vehicle
from mcp.server.mcpserver.exceptions import ToolError
from pytest_bdd import given, parsers, scenarios, then, when

from cardoen_mcp import parse, server
from cardoen_mcp.fetch import FetchError, check_allowed

scenarios("features")

SITE = "https://www.cardoen.be"
ELECTRIC = f"{SITE}/en/search-car/electric/"
ALL = f"{SITE}/en/search-car/"


@pytest.fixture
def world():
    return {}


def _call(world, coro):
    try:
        world["result"], world["error"] = run(coro), None
    except ToolError as e:
        world["result"], world["error"] = None, str(e)


def _listing(site, url, cars, total=None):
    """Spread cars over 24-car pages at url, url?page=2, ..."""
    total = len(cars) if total is None else total
    for p in range(0, max(len(cars), 1), 24):
        n = p // 24 + 1
        site.add(server.page_url(url, n), search_page(total, cars[p : p + 24]))


# -- Given ------------------------------------------------------------------


@given("Cardoen lists these electric cars")
def electric_cars(site, datatable):
    header, *rows = datatable
    cars = []
    for row in rows:
        d = dict(zip(header, row))
        cars.append(
            vehicle(
                d["id"], make=d["make"], model=d["model"], price=int(d["price"]),
                km=int(d["km"]), registered=f"{d['year']}-01-15", availability=d["availability"],
            )
        )
    _listing(site, ELECTRIC, cars)


@given(parsers.parse('the sitemap lists the brands "{brands}"'))
def brands(site, brands):
    site.add(server.SITEMAP_URL, sitemap([b.strip() for b in brands.split(",")]))


@given(parsers.parse('Cardoen lists {n:d} electric cars of make "{make}" on its brand page'))
def brand_page(site, n, make):
    cars = [vehicle(i, make=make, model="ID.3") for i in range(n)]
    _listing(site, f"{SITE}/en/search-car/{parse.slugify(make)}/offers/electric/", cars)


@given(parsers.parse('Cardoen has no "{fuel}" listing for "{slug}"'))
def no_listing(site, fuel, slug):
    site.add(f"{SITE}/en/search-car/{slug}/offers/{fuel}/", "gone", status=404)


@given(parsers.parse("the whole stock has {n:d} cars over {pages:d} pages"))
def whole_stock(site, n, pages):
    _listing(site, ALL, [vehicle(i) for i in range(n)])
    assert pages == server.pages_for(n)


@given(parsers.parse("the Volvo listing has {n:d} cars over {pages:d} pages"))
def volvo_listing(site, n, pages):
    _listing(site, f"{SITE}/en/search-car/volvo/offers/", [vehicle(i) for i in range(n)])
    assert pages == server.pages_for(n)


@given(parsers.parse('car {car_id:d} has a {kwh:d} kWh battery at {soh:d} % health with equipment "{equipment}"'))
def car_detail(site, car_id, kwh, soh, equipment):
    v = vehicle(
        car_id,
        electricBatteryCapacity={"kwh": kwh},
        electricBatteryStateOfHealth={"percent": soh},
        equipments=[
            {"type": {"id": "standard"}, "category": {"id": "x"}, "genericDescription": e.strip()}
            for e in equipment.split(",")
        ],
    )
    canonical = parse.detail_url(v)
    # Unknown slug first: the site redirects to the canonical URL.
    site.add(f"{SITE}/nl/auto/-/-/-/{car_id}", status=301, headers={"location": canonical})
    site.add(canonical, detail_page(v))


@given("Cardoen has the showrooms")
def showrooms(site, datatable):
    header, *rows = datatable
    links = []
    for i, row in enumerate(rows, 1):
        d = dict(zip(header, row))
        url = showroom_url(f"x/{parse.slugify(d['city'])}", i)
        links.append(f'<a href="{url}">{d["name"]}</a>')
        site.add(url, showroom_page(url, d["name"], d["street"], d["postal"], d["city"], d["lat"], d["lon"]))
    site.add(f"{SITE}/nl/", "<footer>" + "".join(links) + "</footer>")


@given(parsers.parse("the electric listing only has JSON-LD for car {car_id:d} at {price:d} euro"))
def jsonld_only(site, car_id, price):
    ld = {
        "@type": "ItemList",
        "itemListElement": [{"item": {
            "name": "Volvo EX30",
            "url": f"{SITE}/en/auto/volvo/ex30/69-kwh/{car_id}?vehicleId={car_id}",
            "offers": {"price": price},
        }}],
    }
    site.add(ELECTRIC, f'<script type="application/ld+json">{json.dumps(ld)}</script>')


@given(parsers.parse("page 1 of the electric listing says {a:d} cars and page 2 says {b:d} cars every time"))
def shifting(site, a, b):
    site.add(ELECTRIC, search_page(a, [vehicle(i) for i in range(24)]))
    site.add(ELECTRIC + "?page=2", search_page(b, [vehicle(i) for i in range(24, a)]))


# -- When -------------------------------------------------------------------


def _search(world, **kw):
    _call(world, server.search_cars(Ctx(), **kw))


@when(parsers.parse('I search for "{fuel}" cars from {pmin:d} to {pmax:d} euro built in {year:d} or later'))
def search_price_year(world, site, fuel, pmin, pmax, year):
    _search(world, fuel=fuel, price_min=pmin, price_max=pmax, year_min=year)


@when(parsers.parse('I search for "{fuel}" cars from {pmin:d} to {pmax:d} euro'))
def search_price(world, site, fuel, pmin, pmax):
    _search(world, fuel=fuel, price_min=pmin, price_max=pmax)


@when(parsers.parse('I search for "{fuel}" cars including sold and reserved ones'))
def search_all(world, site, fuel):
    _search(world, fuel=fuel, include_sold=True, include_reserved=True)


@when(parsers.parse('I search for "{fuel}" cars sorted by "{sort}"'))
def search_sorted(world, site, fuel, sort):
    _search(world, fuel=fuel, sort=sort)


@when(parsers.parse('I search for "{fuel}" cars with at most {km:d} km'))
def search_km(world, site, fuel, km):
    _search(world, fuel=fuel, km_max=km)


@when(parsers.parse('I search for "{fuel}" cars'))
def search_fuel(world, site, fuel):
    _search(world, fuel=fuel)


@when(parsers.parse('I search for make "{make}" with fuel "{fuel}"'))
def search_make_fuel(world, site, make, fuel):
    _search(world, make=make, fuel=fuel)


@when(parsers.parse('I search for make "{make}" reading at most {n:d} pages'))
def search_make_pages(world, site, make, n):
    _search(world, make=make, max_pages=n)


@when(parsers.parse('I search for make "{make}"'))
def search_make(world, site, make):
    _search(world, make=make)


@when("I search without make or fuel")
def search_nothing(world, site):
    _search(world)


@when("I search without make or fuel, allowing a full scan")
def search_full(world, site):
    _search(world, allow_full_scan=True)


@when(parsers.parse('I ask for the details of car "{car_id}"'))
def details(world, site, car_id):
    _call(world, server.get_car(car_id))


@when(parsers.parse("I list the showrooms near {lat:f}, {lon:f}"))
def near(world, site, lat, lon):
    _call(world, server.list_showrooms(Ctx(), lat=lat, lon=lon))


# -- Then -------------------------------------------------------------------


def _ids(world):
    assert world["error"] is None, world["error"]
    return [c["id"] for c in world["result"]["cars"]]


@then(parsers.parse("I get the cars {ids} in that order"))
@then(parsers.parse("the result contains the cars {ids}"))
def cars_in_order(world, ids):
    assert _ids(world) == [i.strip() for i in ids.split(",")]


@then(parsers.parse("I get {n:d} cars"))
def n_cars(world, n):
    assert len(_ids(world)) == n == world["result"]["matches"]


@then(parsers.parse('the search used only the listing "{url}"'))
def used_listing(world, site, url):
    assert [r for r in site.requests if "/search-car/" in r] == [url]


@then("no listing page was requested")
def no_listing_requested(site):
    assert not [r for r in site.requests if "/search-car/" in r]


@then(parsers.parse('the note suggests "{text}"'))
@then(parsers.parse('the note says "{text}"'))
def note(world, text):
    assert text in (world["result"]["note"] or "")


@then(parsers.parse("the response estimates about {seconds:d} seconds"))
def estimate(world, seconds):
    assert world["result"]["estimated_seconds"] == seconds


@then("the scan is complete and consistent")
def complete_consistent(world):
    assert world["result"]["complete"] and world["result"]["consistent"]


@then("the scan is incomplete")
def incomplete(world):
    assert world["result"]["complete"] is False


@then("the scan is not consistent")
def inconsistent(world):
    assert world["result"]["consistent"] is False


@then("the response is marked degraded")
def degraded(world):
    assert world["result"]["degraded"] is True


@then(parsers.parse("the battery is {kwh:d} kWh with {soh:d} % health"))
def battery(world, kwh, soh):
    assert (world["result"]["battery_kwh"], world["result"]["battery_soh_percent"]) == (kwh, soh)


@then(parsers.parse('the flag "{flag}" is true because of "{evidence}"'))
def flag_true(world, flag, evidence):
    assert world["result"]["flags"][flag] is True
    assert world["result"]["flag_evidence"][flag] == evidence


@then(parsers.parse('the flag "{flag}" is unknown'))
def flag_unknown(world, flag):
    assert world["result"]["flags"][flag] is None


@then(parsers.parse('I get the error "{text}"'))
def error(world, text):
    assert world["error"] and text in world["error"]


@then(parsers.parse('the showrooms are "{names}" in that order'))
def showroom_order(world, names):
    assert [r["name"] for r in world["result"]["showrooms"]] == [n.strip() for n in names.split(",")]


@then(parsers.parse('"{name}" is about {km:d} km away'))
def distance(world, name, km):
    room = next(r for r in world["result"]["showrooms"] if r["name"] == name)
    assert round(room["distance_km"]) == km


@then(parsers.parse('fetching "{url}" is refused'))
def refused(url):
    with pytest.raises(FetchError):
        check_allowed(url)
