# Contributing to cardoen-mcp

Thanks for helping out! This project is a small, read-only MCP server for the
public car listings on cardoen.be. Please read the rules about the site below
before changing anything that fetches pages.

## Setup

Requires [uv](https://docs.astral.sh/uv/) (Python 3.12 is installed by uv
from `.python-version`).

```bash
git clone https://github.com/gjoris/cardoen-mcp.git
cd cardoen-mcp
uv sync
uv run pytest --cov
```

## Respect cardoen.be

Every change must keep these rules intact (they are enforced in
`src/cardoen_mcp/fetch.py` and covered by tests):

- **10 s between requests** to www.cardoen.be (`Crawl-delay: 10` in
  robots.txt), shared across processes through the lock file.
- **No filter URLs.** robots.txt disallows parameters such as `fuelTypes`,
  `mileage`, `pricesTotal`, `years[min]`, `orderBy`, `text`. Only use the
  plain listing paths from `sitemap-search.xml` plus `?page=N`, and filter
  locally.
- **Cache** results (listings 1 h, details 1 day, sitemap and showrooms
  7 days) rather than fetching more often.
- **Downloaded content is untrusted.** Parse it as data (`json.loads`, regular
  expressions); never evaluate it. Only request `https://www.cardoen.be` and
  `https://showrooms.cardoen.be`.
- **The test suite never touches the network.** Use the fake site in
  `tests/conftest.py` and the page builders in `tests/helpers.py`; do not
  commit pages copied from cardoen.be.

## Workflow: TDD and BDD

1. Start from an issue. Create a branch, e.g. `fix/12-short-name`.
2. Write a failing test first:
   - user-visible behaviour: a scenario in `tests/features/*.feature` with
     steps in `tests/test_bdd.py`;
   - internals and edge cases: a unit test in `tests/test_*.py`.
3. Make it pass with the smallest change, then refactor.
4. Keep **100 % line and branch coverage**: `uv run pytest --cov` fails below
   that, and so does CI.
5. If you change how pages are parsed, also run the live smoke test once:
   `uv run python scripts/smoke.py --detail` (makes a few requests to
   cardoen.be, 10 s apart).

## Commits and pull requests

- [Conventional Commits](https://www.conventionalcommits.org/), one line,
  no body: `feat: ...`, `fix: ...`, `test: ...`, `docs: ...`, `ci: ...`,
  `build: ...`, `chore: ...`.
- Atomic commits: one logical change each. Reference the issue in the commit
  that resolves it, e.g. `fix: cache 404s of listing pages (closes #6)`.
- Open a pull request; it is merged (rebase, so the commits stay as they are)
  once CI is green.

## Releases

Versions follow [Semantic Versioning](https://semver.org/). The version lives
only in `pyproject.toml`; the server reports it in `serverInfo`.

1. On a branch, bump `version` in `pyproject.toml` and run `uv lock`. Commit
   as `chore: release X.Y.Z`, open a PR and merge it when green.
2. Tag the merge on `main` and push the tag:

   ```bash
   git switch main && git pull --ff-only
   git tag -a vX.Y.Z -m vX.Y.Z
   git push origin vX.Y.Z
   ```

3. The `Release` workflow checks that the tag matches `pyproject.toml`, runs
   the full test suite with the coverage gate, builds the sdist and wheel and
   publishes a GitHub release with generated notes.

## Reporting a broken parser

The weekly `Live smoke test` workflow fails when cardoen.be changes its page
layout. If you see `degraded: true` in a search response or the smoke test
fails, please open an issue with the car or listing URL.
