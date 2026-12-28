"""Builders for synthetic cardoen.be pages (no real site content in the repo)."""

import json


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

    out.append(["ShallowReactive", 1])
    enc({"data": obj, "state": {}})
    return out


def page(data, extra=""):
    payload = json.dumps(devalue(data))
    return (
        "<html><head>"
        f'<script type="application/json" data-nuxt-data="nuxt-app" id="__NUXT_DATA__">{payload}</script>'
        f"</head><body>{extra}</body></html>"
    )


def vehicle(
    id,
    make="Volvo",
    model="EX30",
    version="69 kwh rwd single motor extended range plus 272 AT",
    fuel="electric",
    price=31999,
    km=27618,
    registered="2024-06-10",
    availability="available",
    **extra,
):
    v = {
        "id": str(id),
        "makerName": make,
        "modelName": model,
        "engineName": version,
        "energyType": {"id": fuel},
        "body": {"id": "suv"},
        "transmission": {"id": "automatic"},
        "offerType": {"id": "used"},
        "availability": {"id": availability},
        "mileage": {"km": km},
        "firstRegistrationDate": registered,
        "sellingPriceWithTaxes": {"eur": price},
        "mainEnginePower": {"kw": 200},
        "electricRange": {"wltp": {"km": 480}},
        "color": {"id": "white"},
        "shortestDeliveryTime": {"days": 14},
        "promotions": [],
    }
    v.update(extra)
    return v


def search_page(count, vehicles, extra=""):
    return page({"srp-search:/x": {"result": {"count": count, "vehicles": vehicles}}}, extra)


def detail_page(v):
    return page({f"vdp-vehicle:nl:offer:{v['id']}:": {"vehicle": v}})


SHOWROOM_BASE = "https://showrooms.cardoen.be/cardoen/nl/branch/belgie/vlaams-gewest"


def showroom_url(path, id):
    return f"{SHOWROOM_BASE}/{path}/{id}"


def showroom_page(url, name, street, postal, city, lat, lon):
    ld = {
        "@context": "https://schema.org",
        "@type": "LocalBusiness",
        "@id": url,
        "name": name,
        "address": {"streetAddress": street, "postalCode": postal, "addressLocality": city, "addressCountry": "BE"},
        "geo": {"latitude": str(lat), "longitude": str(lon)},
        "telephone": "+32 0 000 00 00",
    }
    return f'<script type="application/ld+json">{json.dumps(ld)}</script>'


def sitemap(brands):
    locs = "".join(
        f"<url><loc>https://www.cardoen.be/en/search-car/{b}/offers/</loc></url>" for b in brands
    )
    return f'<?xml version="1.0"?><urlset>{locs}</urlset>'
