# cardoen-mcp

[![CI](https://github.com/gjoris/cardoen-mcp/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/gjoris/cardoen-mcp/actions/workflows/ci.yml?query=branch%3Amain)
[![Live smoke test](https://github.com/gjoris/cardoen-mcp/actions/workflows/smoke.yml/badge.svg)](https://github.com/gjoris/cardoen-mcp/actions/workflows/smoke.yml)
[![Coverage: 100%](https://img.shields.io/badge/coverage-100%25-brightgreen)](https://github.com/gjoris/cardoen-mcp/blob/main/CONTRIBUTING.md#workflow-tdd-and-bdd)
[![Release](https://img.shields.io/github/v/release/gjoris/cardoen-mcp)](https://github.com/gjoris/cardoen-mcp/releases/latest)
[![License: MIT](https://img.shields.io/github/license/gjoris/cardoen-mcp)](https://github.com/gjoris/cardoen-mcp/blob/main/LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue)](https://github.com/gjoris/cardoen-mcp/blob/main/pyproject.toml)

A read-only [MCP](https://modelcontextprotocol.io) server (stdio) for the
used and nearly-new car stock of [Cardoen](https://www.cardoen.be), a Belgian
used-car group with 16 showrooms. Built with the official
[MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk).

Unofficial. Not affiliated with Cardoen or Aramis Group.

## Tools

| Tool | What it does |
|------|--------------|
| `search_cars` | Search the stock. Filters (applied **locally**): `make`, `model`, `fuel`, `price_min`/`price_max` (EUR incl. VAT), `year_min` (first registration), `km_max`, `include_sold`, `include_reserved` (both default `false`), `sort` (`price`, `km`, `year_desc`), `max_pages`, `allow_full_scan`. |
| `get_car` | One car by id: battery capacity (kWh), battery state of health (SoH %), full equipment list, and tri-state flags `heat_pump`, `tow_hitch`, `camera_360` (`true`/`false`/`null` = unknown) with the matching equipment line as evidence. |
| `list_showrooms` | The showrooms with address, phone and coordinates. Pass `lat`/`lon` to sort by straight-line distance. |

Cars are not tied to a showroom: Cardoen sells centrally ("delivery within
14 days") and lets you pick any showroom for pick-up.

## Install

Requires [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/gjoris/cardoen-mcp.git
cd cardoen-mcp
uv sync
claude mcp add --scope user cardoen -- uv run --directory "$PWD" cardoen-mcp
```

For other clients, run `uv run --directory /path/to/cardoen-mcp cardoen-mcp`
as a stdio server.

## Respecting robots.txt

`https://www.cardoen.be/robots.txt` sets `Crawl-delay: 10` and disallows
search URLs with filter parameters such as `fuelTypes`, `mileage`,
`pricesTotal`, `years[min]`, `orderBy`, `text`, `colors`, `vehicleId`, etc.
This server therefore:

- only fetches the plain listing pages that appear in Cardoen's own
  `sitemap-search.xml` (path segments only), e.g.
  `/en/search-car/electric/`, `/en/search-car/volvo/offers/`,
  `/en/search-car/volvo/offers/electric/`, plus `?page=N` pagination;
- fetches detail pages `/nl/auto/<make>/<model>/<slug>/<id>`;
- fetches `sitemap-search.xml` (about once a week) to know which brand
  slugs exist;
- applies **all** price, year, mileage and model filters locally;
- refuses any URL matching a disallowed pattern (guard in `fetch.py`);
- waits **10 s between requests** to www.cardoen.be (2 s to
  showrooms.cardoen.be, which sets no crawl delay). The delay is enforced
  across processes via a lock file, so several clients on one machine share
  the same budget;
- caches parsed results on disk: listing pages 1 h, detail pages 1 day,
  showrooms and the brand list from the sitemap 7 days (`~/.cache/cardoen-mcp`, override with
  `CARDOEN_MCP_CACHE_DIR`).

Consequence: a cold search costs ~10 s per 24 cars. All electric cars
(~4 pages) take ~30 s; the whole stock (~35 pages) takes ~6 min. Therefore:

- with `make` and/or `fuel`, at most `max_pages` (default 10) pages are read
  and `complete: false` reports truncation;
- without both, the server first estimates the time from what is cached. If
  that is over a minute it returns the estimate (`estimated_seconds`) without
  fetching anything, unless you pass `allow_full_scan: true`;
- pages are cached one by one, so a scan that the client times out on
  resumes where it stopped on the next call.

## Security

Downloaded pages are untrusted. They are parsed with `json.loads` (the Nuxt
`__NUXT_DATA__` payload and JSON-LD blocks) and walked as plain data; nothing
is evaluated. Only `https://www.cardoen.be` and `https://showrooms.cardoen.be`
are ever requested. Raw HTML is not stored. The User-Agent is a generic
browser string with no personal data.

## Development

```bash
uv run pytest --cov                                  # offline: unit + BDD, 100 % line and branch coverage
uv run python scripts/smoke.py --detail --showrooms  # live, over stdio (hits cardoen.be)
```

Behaviour is specified as Gherkin scenarios in [`tests/features/`](tests/features/)
(run by `pytest-bdd` against a fake cardoen.be), next to unit tests. The test
suite never touches the network, and CI fails below 100 % line and branch
coverage. See [CONTRIBUTING.md](CONTRIBUTING.md).

## Fragile parts

- **Nuxt payload layout.** Data comes from the `__NUXT_DATA__` script
  (devalue format) under keys starting with `srp-search:` and
  `vdp-vehicle:`. If that breaks on a listing page, the server falls back to
  the page's JSON-LD (name, price and URL only) and answers with
  `degraded: true`; year and km filters then drop those cars. Detail pages
  have no fallback and return a clear error. A weekly GitHub Actions job
  (`.github/workflows/smoke.yml`) runs `scripts/smoke.py` against the live
  site and fails when parsing is degraded or empty.
- **Equipment flags are keyword matches** on Cardoen's equipment list and
  are tri-state: `true` = listed, `false` = explicitly excluded (e.g.
  "zonder trekhaak"), `null` = not listed. `flag_evidence` shows the line
  that matched. Cardoen uses a fixed generic vocabulary: tow hitches show up
  (`trekhaak afneembaar`, `trekhaak inklapbaar`), but in a sample of 11
  electric cars (Dec 2026) no heat pump or 360° camera was ever listed, not
  even for models that have them as standard (e.g. BYD Sealion 7). Expect
  `null` for those and check the manufacturer spec.
- **Make names** are matched against the brand slugs in
  `sitemap-search.xml` (cached 7 days): `Mercedes` -> `mercedes-benz`,
  `VW` -> `volkswagen`, `Citroën` -> `citroen`. An unknown make returns no
  cars, a note with suggestions and `makes_in_stock`. If the sitemap is
  unreachable, the slug is guessed from the name as before. A make without
  stock for the given `fuel` (brand page 404) falls back to the fuel listing,
  and the response says so. A stale sitemap can briefly hide a brand that
  just came into stock.
- **Paging while stock changes** can skip or repeat a car at a page
  boundary. Every page reports the stock count; when pages disagree (stock
  changed mid-scan, or cached pages of different ages), the pages that differ
  from the freshest one are fetched again once. If they still disagree, the
  response has `consistent: false`. Results are de-duplicated by id.
- **Long tool calls:** a full scan takes minutes. The server sends progress
  notifications, but a client with a short tool timeout may still give up;
  just call again, the cached pages are reused.
- **Showroom list** is taken from the showroom links in the cardoen.be
  footer and the JSON-LD on each showroom page.

## License

MIT
