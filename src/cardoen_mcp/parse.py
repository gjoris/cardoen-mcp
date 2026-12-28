"""Parsers for cardoen.be pages.

Everything downloaded is treated as untrusted data: it is only ever decoded
with ``json.loads`` and walked as plain data. Nothing is evaluated.
"""

from __future__ import annotations

import html as _html
import json
import difflib
import re
import unicodedata
from typing import Any

_NUXT_RE = re.compile(
    r'<script[^>]*\bid="__NUXT_DATA__"[^>]*>(.*?)</script>', re.S
)
_JSONLD_RE = re.compile(
    r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', re.S
)
_SHOWROOM_LINK_RE = re.compile(
    r'https://showrooms\.cardoen\.be/cardoen/nl/branch/[a-z0-9/-]+/\d+'
)

# Wrapper types used by Nuxt's payload serialiser (devalue). They wrap a
# single value and carry no information we need.
_WRAPPERS = {
    "ShallowReactive",
    "Reactive",
    "Ref",
    "ShallowRef",
    "EmptyRef",
    "EmptyShallowRef",
    "NuxtError",
}


class ParseError(ValueError):
    """The page did not have the structure we expect."""


def decode_devalue(payload: list[Any]) -> Any:
    """Decode a devalue-serialised payload (flat array with index refs).

    Only JSON values are produced; unknown tagged types are returned as their
    raw tag list so they can never trigger anything.
    """
    if not isinstance(payload, list) or not payload:
        raise ParseError("empty or invalid Nuxt payload")
    memo: dict[int, Any] = {}

    def hydrate(i: Any) -> Any:
        if not isinstance(i, int) or isinstance(i, bool):
            return None
        if i < 0:  # devalue uses negative ints for undefined/NaN/etc.
            return None
        if i >= len(payload):
            raise ParseError(f"payload reference {i} out of range")
        if i in memo:
            return memo[i]
        v = payload[i]
        if isinstance(v, list):
            if v and isinstance(v[0], str):
                tag = v[0]
                if tag in _WRAPPERS:
                    r = hydrate(v[1]) if len(v) > 1 else None
                    memo[i] = r
                    return r
                if tag == "Date":
                    memo[i] = v[1] if len(v) > 1 else None
                    return memo[i]
                if tag == "Set":
                    r = []
                    memo[i] = r
                    r.extend(hydrate(x) for x in v[1:])
                    return r
                if tag == "Map":
                    m: dict[str, Any] = {}
                    memo[i] = m
                    for k in range(1, len(v) - 1, 2):
                        m[str(hydrate(v[k]))] = hydrate(v[k + 1])
                    return m
                if tag in ("BigInt", "RegExp", "null"):
                    memo[i] = None
                    return None
            arr: list[Any] = []
            memo[i] = arr
            arr.extend(hydrate(x) for x in v)
            return arr
        if isinstance(v, dict):
            obj: dict[str, Any] = {}
            memo[i] = obj
            for k, x in v.items():
                obj[k] = hydrate(x)
            return obj
        memo[i] = v
        return v

    return hydrate(0)


def nuxt_data(html: str) -> dict[str, Any]:
    m = _NUXT_RE.search(html)
    if not m:
        raise ParseError("no __NUXT_DATA__ script found")
    try:
        raw = json.loads(m.group(1))
    except json.JSONDecodeError as e:
        raise ParseError(f"invalid __NUXT_DATA__ JSON: {e}") from e
    root = decode_devalue(raw)
    if not isinstance(root, dict) or not isinstance(root.get("data"), dict):
        raise ParseError("Nuxt payload has no data object")
    return root["data"]


def parse_search_page(html: str) -> tuple[int, list[dict[str, Any]]]:
    """Return (total count, vehicles on this page) from a search-car page."""
    data = nuxt_data(html)
    for key, val in data.items():
        if key.startswith("srp-search:") and isinstance(val, dict):
            result = val.get("result")
            if isinstance(result, dict) and isinstance(result.get("vehicles"), list):
                count = result.get("count")
                vehicles = [v for v in result["vehicles"] if isinstance(v, dict)]
                return (count if isinstance(count, int) else len(vehicles)), vehicles
    raise ParseError("no srp-search result in page")


_CAR_URL_RE = re.compile(
    r"^https://www\.cardoen\.be/[a-z]{2}/auto/([a-z0-9-]+)/([a-z0-9-]+)/([a-z0-9-]+)/(\d+)"
)
_PAGE_LINK_RE = re.compile(r'href="[^"]*[?&]page=(\d{1,3})"')


def _jsonld_cars(html: str) -> list[dict[str, Any]]:
    """Minimal car summaries from the search page's ItemList JSON-LD."""
    cars = []
    for block in jsonld_blocks(html):
        if not isinstance(block, dict) or block.get("@type") != "ItemList":
            continue
        for el in block.get("itemListElement") or []:
            item = el.get("item") if isinstance(el, dict) else None
            if not isinstance(item, dict):
                continue
            m = _CAR_URL_RE.match(str(item.get("url") or ""))
            if not m:
                continue
            make, model, slug, car_id = m.groups()
            price = _get(item, "offers", "price")
            cars.append(
                {
                    "id": car_id,
                    "make": make,
                    "model": model,
                    "version": _s(item.get("name")),
                    "fuel": None,
                    "body": None,
                    "transmission": None,
                    "offer_type": None,
                    "availability": None,
                    "price_eur": price if isinstance(price, (int, float)) else None,
                    "mileage_km": None,
                    "first_registration": None,
                    "year": None,
                    "power_kw": None,
                    "range_wltp_km": None,
                    "color": None,
                    "delivery_days": None,
                    "promotions": [],
                    "url": f"https://www.cardoen.be/nl/auto/{make}/{model}/{slug}/{car_id}",
                }
            )
    return cars


def parse_search_page_any(html: str) -> tuple[int, list[dict[str, Any]], bool]:
    """(count, car summaries, degraded) from a search page.

    Prefers the full Nuxt payload. If that is missing or changed, falls back
    to the JSON-LD ItemList (name, price and URL only); the total count is
    then estimated from the highest ``?page=N`` link and degraded is True.
    """
    try:
        count, vehicles = parse_search_page(html)
        return count, [summarize(v) for v in vehicles], False
    except ParseError:
        cars = _jsonld_cars(html)
        if not cars:
            raise
    pages = max([int(n) for n in _PAGE_LINK_RE.findall(html)] or [1])
    return pages * 24, cars, True


def parse_detail_page(html: str) -> dict[str, Any]:
    data = nuxt_data(html)
    for key, val in data.items():
        if key.startswith("vdp-vehicle:") and isinstance(val, dict):
            v = val.get("vehicle")
            if isinstance(v, dict):
                return v
    raise ParseError("no vdp-vehicle in page (car sold or removed?)")


def showroom_links(html: str) -> list[str]:
    return sorted(set(_SHOWROOM_LINK_RE.findall(html)))


def jsonld_blocks(html: str) -> list[Any]:
    out = []
    for m in _JSONLD_RE.finditer(html):
        try:
            out.append(json.loads(m.group(1)))
        except json.JSONDecodeError:
            continue
    return out


def parse_showroom_page(html: str, url: str) -> dict[str, Any] | None:
    """Extract the LocalBusiness block whose @id is this page."""
    for block in jsonld_blocks(html):
        candidates = block.get("@graph", [block]) if isinstance(block, dict) else []
        for c in candidates:
            if not isinstance(c, dict) or c.get("@type") != "LocalBusiness":
                continue
            if c.get("@id") not in (url, None) and c.get("url") != url:
                continue
            addr = c.get("address") or {}
            geo = c.get("geo") or {}
            return {
                "name": _s(c.get("name")),
                "street": _s(addr.get("streetAddress")),
                "postal_code": _s(addr.get("postalCode")),
                "city": _s(addr.get("addressLocality")),
                "country": _s(addr.get("addressCountry")),
                "lat": _f(geo.get("latitude")),
                "lon": _f(geo.get("longitude")),
                "phone": _s(c.get("telephone")),
                "url": url,
            }
    return None


def _s(v: Any, limit: int = 300) -> str | None:
    if v is None:
        return None
    s = _html.unescape(str(v)).strip()
    return s[:limit] or None


def _f(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _get(d: Any, *path: str) -> Any:
    for p in path:
        if not isinstance(d, dict):
            return None
        d = d.get(p)
    return d


def slugify(s: str | None) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()
    s = re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")
    return s or "-"


_BRAND_LOC_RE = re.compile(
    r"<loc>\s*https://www\.cardoen\.be/en/search-car/([a-z0-9-]+)/offers/\s*</loc>"
)

# Common short names that are not a prefix of the official slug.
MAKE_ALIASES = {"vw": "volkswagen", "merc": "mercedes-benz", "benz": "mercedes-benz"}


def brand_slugs(sitemap_xml: str) -> list[str]:
    """Brand slugs from sitemap-search.xml (``/en/search-car/<brand>/offers/``)."""
    return sorted(set(_BRAND_LOC_RE.findall(sitemap_xml)))


def resolve_make(make: str, slugs: list[str]) -> str | None:
    """Map user input to a Cardoen brand slug, or None if unknown/ambiguous."""
    want = slugify(make)
    if want in slugs:
        return want
    alias = MAKE_ALIASES.get(want)
    if alias in slugs:
        return alias
    flat = want.replace("-", "")
    same = [s for s in slugs if s.replace("-", "") == flat]
    if len(same) == 1:
        return same[0]
    # "mercedes" -> "mercedes-benz", "alfa" -> "alfa-romeo" (whole words only)
    longer = [s for s in slugs if s.startswith(want + "-")]
    if len(longer) == 1:
        return longer[0]
    # "ds-automobiles" -> "ds"
    shorter = [s for s in slugs if want.startswith(s + "-")]
    if len(shorter) == 1:
        return shorter[0]
    return None


def suggest_makes(make: str, slugs: list[str], n: int = 3) -> list[str]:
    want = slugify(make)
    close = difflib.get_close_matches(want, slugs, n=n, cutoff=0.6)
    return close or [s for s in slugs if s.startswith(want[:3])][:n]


def detail_url(v: dict[str, Any]) -> str:
    return (
        "https://www.cardoen.be/nl/auto/"
        f"{slugify(v.get('makerName'))}/{slugify(v.get('modelName'))}/"
        f"{slugify(v.get('engineName'))}/{v.get('id')}"
    )


def summarize(v: dict[str, Any]) -> dict[str, Any]:
    """Compact, stable view of a vehicle record from a list or detail page."""
    reg = _s(v.get("firstRegistrationDate"))
    return {
        "id": _s(v.get("id")),
        "make": _s(v.get("makerName")),
        "model": _s(v.get("modelName")),
        "version": _s(v.get("engineName")),
        "fuel": _s(_get(v, "energyType", "id")),
        "body": _s(_get(v, "body", "id")),
        "transmission": _s(_get(v, "transmission", "id")),
        "offer_type": _s(_get(v, "offerType", "id")),
        "availability": _s(_get(v, "availability", "id")),
        "price_eur": _get(v, "sellingPriceWithTaxes", "eur"),
        "mileage_km": _get(v, "mileage", "km"),
        "first_registration": reg,
        "year": int(reg[:4]) if reg and reg[:4].isdigit() else None,
        "power_kw": _get(v, "mainEnginePower", "kw"),
        "range_wltp_km": _get(v, "electricRange", "wltp", "km"),
        "color": _s(_get(v, "color", "id")),
        "delivery_days": _get(v, "shortestDeliveryTime", "days"),
        "promotions": [
            _s(p.get("label")) for p in (v.get("promotions") or []) if isinstance(p, dict)
        ],
        "url": detail_url(v),
    }


_FLAG_PATTERNS = {
    "heat_pump": re.compile(r"warmtepomp|heat\s*pump|pompe\s+[àa]\s+chaleur", re.I),
    "tow_hitch": re.compile(r"trekhaak|tow\s*(bar|hitch)|towing\s+hook|attelage", re.I),
    # Not a bare "360": that also matches torque ("360 Nm") and similar.
    "camera_360": re.compile(
        r"360\s*°?\s*(graden\s*)?(camera|cam\b|view|zicht)"
        r"|camera\s*360|surround\s*view|area\s*view|bird.?s.?eye|top\s*view"
        r"|rondomzicht|omgevingscamera|vue\s+360",
        re.I,
    ),
}
_NEGATION = re.compile(r"\b(zonder|geen|no|without|sans|pas\s+de)\s+$", re.I)


def equipment_flags(
    equipment: list[str],
) -> tuple[dict[str, bool | None], dict[str, str | None]]:
    """Tri-state flags plus the equipment line that decided each one.

    True: listed. False: explicitly negated ("zonder trekhaak"). None: not
    mentioned. Cardoen's equipment lists are incomplete (heat pumps and 360°
    cameras are almost never listed), so None must be read as "unknown".
    """
    flags: dict[str, bool | None] = {}
    evidence: dict[str, str | None] = {}
    for name, rx in _FLAG_PATTERNS.items():
        value: bool | None = None
        source: str | None = None
        for item in equipment:
            m = rx.search(item)
            if not m:
                continue
            if _NEGATION.search(item[: m.start()]):
                if value is None:
                    value, source = False, item
                continue
            value, source = True, item
            break
        flags[name] = value
        evidence[name] = source
    return flags, evidence


FLAGS_NOTE = (
    "Flags: true = listed, false = explicitly excluded, null = not listed "
    "(unknown). Cardoen's equipment lists rarely mention heat pumps or 360° "
    "cameras, so check the manufacturer spec for null values."
)


def detail(v: dict[str, Any]) -> dict[str, Any]:
    out = summarize(v)
    equipment = []
    for e in v.get("equipments") or []:
        if not isinstance(e, dict):
            continue
        desc = _s(e.get("manufacturerDescription")) or _s(e.get("genericDescription"))
        if not desc:
            continue
        equipment.append(
            {
                "name": desc,
                "category": _s(_get(e, "category", "id")),
                "type": _s(_get(e, "type", "id")),  # standard | option
            }
        )
    names = [e["name"] for e in equipment]
    # 360° camera is also signalled by highlights in some listings.
    names_for_flags = names + [
        _s(h.get("label")) or "" for h in (v.get("highlights") or []) if isinstance(h, dict)
    ]
    flags, evidence = equipment_flags(names_for_flags)
    out.update(
        {
            "battery_kwh": _get(v, "electricBatteryCapacity", "kwh"),
            "battery_soh_percent": _get(v, "electricBatteryStateOfHealth", "percent"),
            "quick_charge_min": _get(v, "electricBatteryQuickChargeTime", "min"),
            "doors": v.get("doors"),
            "seats": v.get("seats"),
            "weight_kg": _get(v, "weight", "kg"),
            "euronorm": _s(v.get("euronorm")),
            "manufacturer_color": _s(v.get("manufacturerColor")),
            "previous_owners": v.get("numberOfPreviousOwners"),
            "carpass_url": _s(_get(v, "belgianData", "carpassUrl")),
            "flags": flags,
            "flag_evidence": evidence,
            "flags_note": FLAGS_NOTE,
            "equipment": equipment,
            "photos": [
                _s(m.get("url"))
                for m in (v.get("media") or [])
                if isinstance(m, dict) and m.get("type") == "photo"
            ][:10],
        }
    )
    return out
