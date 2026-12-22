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

## Fix round 2: code in a list could be written as markup

The re-review found that the text of a `<pre>` could become a live image, link or HTML. A list directly in a list was set in from the margin, and the number of the item that followed (any but 1) was then read as more of that line, so the fence after it never opened. A second way in: an item whose content began set in. The writer now builds a list's items before it writes them, so nothing starts set in and an item stands right under another only where a mark at the margin ends it. Also from that review: a text file read through Firecrawl is now one block of code (`mocked`).

The pages were read back by `markdown-it-py` 4.4.0, with HTML on and every link allowed, installed in a scratch folder and not in the project; the generators are scratch scripts, not tests. "Before" is the writer at `de5359c`.

| What | Before | After |
|---|---|---|
| 40,000 generated pages of lists in lists, with `start`, quotes, multi-line items and `<pre>`: pages with live markup / with an indented code block (the writer writes none) | 75 / 6,965 | 0 / 0 |
| 20,000 of those: pages where a list mark is read as the text of a paragraph | 152 | 0 |
| 30,000 pages of any element, with characters that hide or look like space, and 116,252 cuts of what was written: live pages / live cuts / indented code blocks | 3 / 8 / 800 | 0 / 0 / 0 |

On the last run, everything `markdown-it-py` found live was also found by the reader in `test_scrape_markdown_safety.py`, which did not know the two rules before. The files under "Take it elsewhere" were copied again and their tests run there: 987 passed.

## Not run

- Any request to a site on the internet, and any call to Firecrawl: what the adapter takes from its documentation and public source is listed in `docs/limitations.md`.
- The page used in a running app by a signed-in person.
- `pnpm verify`, the whole API and web suites, `pnpm test:compose` and the browser tests, the new line of `e2e/http.spec.ts` among them: the controller runs them on `toolkit`.
