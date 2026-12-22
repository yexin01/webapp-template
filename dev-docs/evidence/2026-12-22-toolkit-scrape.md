# Evidence: the scrape pack and `PublicHttp` (2026-12-22)

Scope: the pack `scrape` (SCR-01 to SCR-07, SEC-01, T-30) and the core's `PublicHttp`, on branch `toolkit-scrape`, made from `2ea8bb1`, with `toolkit` merged up to `c021af7`. Every result here is `mocked` or `local`: neither the product nor a test requested a page on the internet or a provider. One machine (macOS, Apple M5), Python 3.12.13, PostgreSQL 17 in Docker.

## Runs

| What | Result |
|---|---|
| The files the guide names under "Take it elsewhere", copied into an empty folder with `httpcore`, `idna`, `httpx`, `cryptography` and `pytest` | Every module imported; 843 tests passed (`test_scrape_cost.py` deselected) |
| Processor time of `read_html` on hostile pages of 2 MB, 76 shapes of one piece or tag repeated and seven of links and items, with a load average of 45 to 60 | The worst 2.7 s (links to distinct international host names); of the 76, the worst 1.9 s |
| `pytest` of the scrape tests, `test_public_http.py`, the architecture tests and those of the environment file, the reservations and the model tools, after the merge | 1028 passed |
| `pytest tests/integration/test_assistant_api.py`, which now lists the pack's tool | 66 passed |
| `vitest` of `features/scrape` and the accessibility states | 133 passed |

The lane's closing checks run on the commit that adds this record and are quoted in the task's report.

## What the reviews changed

The task had two reviews (the API at `916b898`; the page, the registration and the documents at `a15ea7a`). Their findings about behaviour were each reproduced by a test that failed before the fix, among them: two kinds of site input that answered `500`; a page's own Markdown passing through from a text file or from Firecrawl; hidden text shown through a repeated attribute or a second `<body>`; a listing that could send hundreds of requests; states of the page a screen reader was not told. The check of the client scan that asserted nothing now refuses every other way of building `PublicHttp`.

## Not run

- Any request to a site on the internet, and any call to Firecrawl: what the adapter takes from its documentation and public source is listed in `docs/limitations.md`.
- The page used in a running app by a signed-in person.
- `pnpm verify`, the whole API and web suites, `pnpm test:compose` and the browser tests, the new line of `e2e/http.spec.ts` among them: the controller runs them on `toolkit`.
