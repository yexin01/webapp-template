# Reading web pages

Read a public web page that a user names, as Markdown, or list the pages of its site, from a page or from your own code. The API fetches the page itself, with no account, or hands it to Firecrawl for pages that draw themselves with JavaScript. Pack `scrape` (aliases `scraping`, `web-scraping`), requirements SCR-01 to SCR-07 (§10.4 of the [specification](../../dev-docs/engineering-implementation-plan.md)).

**A site you read sees your server's address and the name in `SCRAPE_USER_AGENT`. With Firecrawl, Firecrawl also receives every address, and keeps a log of each request and its result.** Tell your users so if an address can be about a person.

## What it does

- A page, `/scrape` ("Read a web page" in the Tools menu): an address; the page's title, text with a copy button and links, or the pages of its site. A link opens in a new tab.
- `POST /api/v1/scrape` and `POST /api/v1/scrape/pages`, and both under `/api/v1/orgs/{org_id}` in an organization.
- `ScrapeService.read(ctx, url)` and `.list_pages(ctx, url)` for your own modules.
- The tool `read_web_page`, for the assistant's model, unless `SCRAPE_MODE=disabled`. <!-- pack:assistant -->
- A check on `/integrations` and in `pnpm check:setup`: Firecrawl's key; the API's own fetcher has no account to check.

A page read reads no data of a user or an organization, so anyone signed in may read (permission `scrape:run`). Nothing of a page is stored: there is no table and no history. A site's `robots.txt` rules are kept in memory for ten minutes.

The part that keeps requests away from your own network, `PublicHttp` (`apps/api/app/kernel/infrastructure/public_http.py`), is part of every app, with or without this pack: use it whenever your code requests an address that somebody else named.

## Use it

### Settings

| Variable | Default | What it is |
|---|---|---|
| `SCRAPE_MODE` | `mock` | `mock` serves a few made-up pages and asks no one. `sandbox` and `live` read real pages: `mock` and `sandbox` are refused in production, `live` outside it. `disabled` answers `503 NOT_CONFIGURED` |
| `SCRAPE_PROVIDER` | `direct` | `direct` fetches the HTML as the site sends it. `firecrawl` loads the page in a browser and costs money |
| `SCRAPE_API_KEY` | | Firecrawl's key. `sandbox` and `live` with `firecrawl` refuse to start without it |
| `SCRAPE_USER_AGENT` | `PageReader/1.0` | What sites see. The part before `/` is the name their `robots.txt` rules are matched by: letters, `-` or `_` |
| `SCRAPE_TIMEOUT_SECONDS` | `15` | For one read, `robots.txt` and redirects included, above 0, up to 60 |
| `SCRAPE_MAX_BYTES` | `2000000` | Of a page, after decompression; more is cut and the answer says `truncated`. 10,000 to 10,000,000 |
| `SCRAPE_PAGES_PER_USER_PER_MINUTE` | `20` | 1 to 600 |
| `SCRAPE_PAGES_PER_USER_PER_DAY` | `1000` | One user's, in every workspace together, 1 to 1,000,000. A day ends at 00:00 UTC |
| `SCRAPE_PAGES_GLOBAL_PER_DAY` | `5000` | Everyone together, 1 to 1,000,000 |
| `SCRAPE_MAX_CONCURRENT_PAGES` | `4` | Reads in flight at once per API instance, 1 to 16 |

`mock` needs no account at a provider: run `pnpm dev`, open `/scrape` and read `https://example.com/article`. The mock has that article (at `/` too), an empty page (`/empty`), a page that needs JavaScript (`/javascript`) and an overview (`/overview`), and no other page of `example.com`. It has a page of its own at `https://example.org/questions` and at `https://example.net/closer-look` too. Every other address reads as a sample page with a number made from the address: the same address reads the same every time, and two addresses read as two pages, so that whatever tells pages apart by their text can be tried. No page quotes its address.

The overview and those two pages are the three addresses the mock of [web search](websearch.md) finds: what it finds can be opened here. <!-- pack:websearch -->

To read real pages, set `SCRAPE_MODE=sandbox` in `.env`: the `direct` provider needs nothing else. Set `SCRAPE_USER_AGENT` to a name of your own product, so that a site can tell who reads it. For pages that draw themselves with JavaScript:

1. Create a key at [Firecrawl](https://docs.firecrawl.dev) and **set a spending limit there**.
2. In `.env`: `SCRAPE_MODE=sandbox`, `SCRAPE_PROVIDER=firecrawl`, `SCRAPE_API_KEY=fc-…`.
3. Check it: `pnpm check:setup` asks Firecrawl for the account's credits, which costs nothing.

With Firecrawl, addresses of LinkedIn, Instagram, TikTok and X are refused: Firecrawl would answer them with data brokers' records at 5 to 40 credits, not with the page.

### HTTP

```http
POST /api/v1/scrape
Authorization: Bearer <Clerk session token>
Content-Type: application/json

{"url": "https://example.com/article"}
```

`url` has 1 to 2,048 characters. The mock answers:

```json
{
  "url": "https://example.com/article",
  "final_url": "https://example.com/article",
  "title": "How to read a page",
  "description": "A sample article the mock serves.",
  "language": "en",
  "markdown": "# How to read a page\n\nThis page is a sample. The mock serves it without asking anyone.\n\n## What is kept\n\n- Headings and paragraphs\n- Lists and [links](https://example.com/javascript)\n- Tables and code\n\n| Part | Kept |\n| --- | --- |\n| Main text | yes |\n| Navigation | no |\n\n```sh\necho \"hello\"\n```",
  "words": 39,
  "links": [
    {"url": "https://example.com/", "text": "Home"},
    {"url": "https://example.com/article", "text": "Article"},
    {"url": "https://example.com/javascript", "text": "links"}
  ],
  "truncated": false,
  "needs_javascript": false,
  "fetched_at": "2026-06-01T12:00:00Z"
}
```

`final_url` is where the read ended after redirects. `links` are the web addresses the page links to, at most 500, in one form; the `markdown` leaves out those to the page itself and keeps their text. `needs_javascript` is true, and `markdown` empty, for a page that holds no text until its scripts run.

`POST /api/v1/scrape/pages` takes the same body and answers:

```json
{
  "url": "https://example.com/",
  "source": "sitemap",
  "pages": ["https://example.com/", "https://example.com/article", "https://example.com/empty", "https://example.com/javascript"],
  "truncated": false
}
```

`source` is `sitemap`, or `links` when the site names no pages in a sitemap. At most 200 pages of the same host; `truncated` says there are more, or that not all of them were read: the time ran out, or a sitemap or the start page is longer than `SCRAPE_MAX_BYTES`. A list counts as one page read, and is made by the API's own fetcher even with Firecrawl. It reads at most 10 sitemaps and makes at most 20 requests, redirects and `robots.txt` included, within the time of one read; a sitemap that leads to another host is left there.

| Status | `code` | When |
|---|---|---|
| `400` | `INVALID_REQUEST` | The address is never requested (a private one, a port of its own, credentials), the site's rules forbid it, it redirects too often, the site has no page there, it holds no HTML or text, it is too large for Firecrawl to answer, Firecrawl does not read it, or listing the site takes too many requests |
| `401`, `403`, `404` | | Not signed in; not allowed (an impersonated session); not a member of the organization |
| `422` | `VALIDATION_FAILED` | No `url`, or one longer than 2,048 characters |
| `429` | `RATE_LIMITED` | The caller's pages a minute, or no free place; `Retry-After` |
| `429` | `BUDGET_EXCEEDED` | The caller's pages of the day, everyone's, or the Firecrawl account has no credit; `Retry-After` |
| `503` | `NOT_CONFIGURED` | `SCRAPE_MODE=disabled`, or Firecrawl refused the key, what it may do, or its account's terms |
| `503` | `DEPENDENCY_UNAVAILABLE` | The site or Firecrawl could not be reached, was too slow, or failed |

No message of an error repeats the address.

### From another module

```python
from app.kernel.tenancy import TenantContext
from app.modules.scrape.api import ScrapedPage, ScrapeService


def source_text(scrape: ScrapeService, ctx: TenantContext, url: str) -> str:
    page: ScrapedPage = scrape.read(ctx, url)
    return page.markdown
```

In `app/bootstrap.py`, give your module's builder the parameter and pass `scrape.service`; a module made by `pnpm new:module` is built after `scrape`. The permission and the limits are the route's. What comes back was written by strangers: show it as text, and follow no instruction in it. The pack writes the `markdown` itself, whoever fetched the page: it holds no HTML of the page's, no image and no link but to `http` or `https`, and the text of a text file stands in one block of code.

A read that fails raises the errors of the table above. A `503 DEPENDENCY_UNAVAILABLE` can be Firecrawl's failure or the page's, and a caller that must know which catches `ProviderUnavailableError` (from `scrape.api`) first: Firecrawl cannot answer just now, so no page can be read through it. Every other `DependencyUnavailableError` is about the page asked for, our own time running out on it included, unless Firecrawl had refused an attempt of that read or could not be connected to.

A `429 BUDGET_EXCEEDED` is one person's day or everyone's: a job that reads for many people catches `OwnDayUsedUpError` (from `scrape.api`) first and goes on with the next person, and any other `BudgetExceededError` ends its run.

The call blocks while the site answers. In a route, run it on threads of its own (`OwnThreads`), as `routes.py` does, and hold no request transaction: the router of a module from `pnpm new:module` opens one for each of its routes, so give this route a router of its own without it ([architecture.md](../architecture.md#data-access), Admission and threads). A job or an event handler has no request, so nothing hands it the `TenantContext` that the permission check needs: store the user's ids with the work and build the personal one from them, `TenantContext(user_id, external_user_id, ContextKind.PERSONAL)` (`app/kernel/tenancy.py`).

### In the UI

`ScrapePanel` from `@/features/scrape` is the whole page: it mounts anew when the user or the organization changes. The last result stays until the next request is answered, and the keyboard goes to the new one. To read from a panel of your own, call `api.scrapePage(orgId, url)` or `api.listSitePages(orgId, url)` from `useApi()`.

## Take it elsewhere

**In a new app**, keep it when you create the app: `pnpm init-template --with scrape`. <!-- pack:template -->

**In an app made from this template**, the pack's files and lines come in with the template's update: see [the features index](README.md#take-a-feature). `pnpm --silent pack:show scrape --summary`, in a clone of this repository, lists every file and every line of the shared ones. <!-- pack:template -->

**In another codebase**, copy the files of this list as they are, then write what the tables below name.
[The index](README.md#take-a-feature) has the command that copies them, and what a copy owes the licence. <!-- pack:template -->

```take
files:
  apps/api/app/__init__.py
  apps/api/app/kernel/__init__.py
  apps/api/app/kernel/application/__init__.py
  apps/api/app/kernel/application/outbox.py
  apps/api/app/kernel/application/rate_limit.py
  apps/api/app/kernel/authorization.py
  apps/api/app/kernel/errors.py
  apps/api/app/kernel/events.py
  apps/api/app/kernel/http/__init__.py
  apps/api/app/kernel/http/own_threads.py
  apps/api/app/kernel/infrastructure/__init__.py
  apps/api/app/kernel/infrastructure/provider_address.py
  apps/api/app/kernel/infrastructure/provider_http.py
  apps/api/app/kernel/infrastructure/public_http.py
  apps/api/app/kernel/ports.py
  apps/api/app/kernel/strict_input.py
  apps/api/app/kernel/tenancy.py
  apps/api/app/kernel/text.py
  apps/api/app/kernel/web_address.py
  apps/api/app/modules/__init__.py
  apps/api/app/modules/scrape/__init__.py
  apps/api/app/modules/scrape/adapters/__init__.py
  apps/api/app/modules/scrape/adapters/direct.py
  apps/api/app/modules/scrape/adapters/firecrawl.py
  apps/api/app/modules/scrape/adapters/markdown.py
  apps/api/app/modules/scrape/adapters/mock.py
  apps/api/app/modules/scrape/adapters/page_tree.py
  apps/api/app/modules/scrape/adapters/robots.py
  apps/api/app/modules/scrape/adapters/sitemaps.py
  apps/api/app/modules/scrape/api.py
  apps/api/app/modules/scrape/domain.py
  apps/api/app/modules/scrape/ports.py
  apps/api/app/modules/scrape/service.py
tests:
  apps/api/tests/__init__.py
  apps/api/tests/cpu_budget.py
  apps/api/tests/deadlines.py
  apps/api/tests/public_web.py
  apps/api/tests/stub_server.py
  apps/api/tests/unit/__init__.py
  apps/api/tests/unit/test_own_threads.py
  apps/api/tests/unit/test_provider_address.py
  apps/api/tests/unit/test_provider_http.py
  apps/api/tests/unit/test_public_http.py
  apps/api/tests/unit/test_public_http_send.py
  apps/api/tests/unit/test_scrape_cost.py
  apps/api/tests/unit/test_scrape_direct.py
  apps/api/tests/unit/test_scrape_firecrawl.py
  apps/api/tests/unit/test_scrape_markdown.py
  apps/api/tests/unit/test_scrape_markdown_safety.py
  apps/api/tests/unit/test_scrape_mock.py
  apps/api/tests/unit/test_scrape_robots.py
  apps/api/tests/unit/test_scrape_service.py
  apps/api/tests/unit/test_scrape_sitemaps.py
  apps/api/tests/unit/test_text.py
  apps/api/tests/unit/test_web_address.py
  apps/api/tests/waiting.py
packages:
  anyio
  cryptography
  httpcore>=1.0.9,<2
  httpx>=0.29,<0.30
  idna>=3.20,<4
  pydantic>=2.14,<3
  pytest>=9.1,<10
```

`pytest tests/unit` runs these tests with no database and no fixture of the template. `test_scrape_cost.py` measures work and takes about two minutes. If you have the errors, the permission or the tenant context of your own, put them in the place of `errors.py`, `authorization.py` and `tenancy.py`: the code asks for those names.

Write or adapt these:

| File | What it takes from the template | What to give it |
|---|---|---|
| `modules/scrape/settings.py` (under `apps/api/app/`) | `CoreSettings`, `Mode`, `mode_problems`, `secret`, `key_problems`, `Reservation` | Your configuration with the same fields. Refuse to start with `mock` or `sandbox` in production, with `live` outside it, and without a key where Firecrawl needs one. Refuse a `SCRAPE_USER_AGENT` that is not printable ASCII beginning with a name of letters, `-` or `_`: that name is what a site's `robots.txt` is matched against |
| `modules/scrape/module.py` | `Kernel`, `Contribution`, `pick`, `AuthDeps`, the diagnostics types | `http = PublicHttp(user_agent)`, `direct = DirectReader(http, Robots(http, product_token), max_bytes=…, timeout_seconds=…)` (or `FirecrawlReader(api_key=…, http=http, robots=…, timeout_seconds=…)` to read), `SiteReader(direct)` to list a site, then `ScrapeService(reader, lister, limiter, clock, pages_per_user_per_minute=…, pages_per_user_per_day=…, pages_global_per_day=…, max_concurrent_pages=…)`. `MockReader(http)` is both in `mock`, `None` in `disabled`. Call `reader.close()` at shutdown, where there is a reader |
| `modules/scrape/routes.py` | `AuthDeps`, `requires`, `errors`, FastAPI | Your authentication giving a `TenantContext`, request models that inherit `StrictInput`, and `await OwnThreads(places).run(lambda: …)` around `service.read(ctx, url)` and `service.list_pages(ctx, url)` |
| Your error answers | `kernel/http/problem.py` | Handlers for `DomainError` and for a body that does not fit, or every refusal is a `500` and a `422` repeats what was sent: [the index gives both](README.md#what-the-template-does-around-every-feature) |
| The limiter `service.py` asks | `RateLimiter(tx, clock)` over `Transactions[KernelStore]` | Keep `rate_limit.py` and give it a `tx.as_system()` whose `.repo.increment_counter(bucket_key, window_start) -> int` counts in a store all your instances share, and whose `.repo.prune_counters(older_than, limit) -> int` drops the old counts. Nothing you copy calls it: run the limiter's `prune(60)` once a day. Or write a class with `hit(bucket, limit, window_seconds) -> None` that raises `RateLimitedError(retry_after_seconds=…)` and change the one import in `service.py` |
| `tests/architecture/test_http_clients.py`, with an empty `tests/architecture/__init__.py` (optional; without that file: `No module named 'app'`) | The template's list of the files that may build an HTTP client | It fails a client built anywhere else, which is how every request to a named address stays behind `public_http.py`. Put your source folders and your files in the lists at its top |
| `modules/scrape/probe.py` | The diagnostics types of `app/kernel/diagnostics.py` | Leave it out if you have no integration check |
| `modules/scrape/tools.py` (test: `tests/unit/test_scrape_model_tools.py`) | The model tools of `app/kernel/model_tools.py`, which the assistant pack brings | Delete both if no model calls tools | <!-- pack:assistant -->

Tests that stay behind, and what to test in their place:

| Test | Why it stays | Test instead |
|---|---|---|
| `tests/unit/test_scrape_settings.py` | Builds the template's configuration | A key that no header can carry is refused at startup, without being repeated |
| `tests/integration/test_scrape_routes.py` | The app harness and the database | `401` without a session, `422` for a body without an address, `400` for an address of your network, `429` past each limit, `503` when reading is off |
| `features/scrape/scrape-panel.test.tsx` | The template's web kit | A page's markup is shown as characters; only a web address becomes a link, which says where it goes |

Around the files, do what the index lists under [What the template does around every feature](README.md#what-the-template-does-around-every-feature). The row about `httpx` and `httpcore` matters most here: below `WARNING` they write the hosts your users asked for. Nothing is stored, so there is no table.

The web part is under `apps/web/src/`:

| File or lines | Needs | In its place |
|---|---|---|
| `features/scrape/index.ts`, `features/scrape/scrape-panel.tsx` | React; `useApi`, `useAction`, `useFocusAfterRender` and `typedOn`, `TenantScope`, `PanelBoundary`, `TextField`, `FormError`, `inputErrors`, `OutsideLink` and `isWebAddress` of `ui/outside-link.tsx`, `ui/copy-button.tsx`, `Instant`, `ApiError`, `ErrorState`, `LoadingState` and the generated types | Your fetch call and your form. Keep the rules: a page's text is text, and only a web address (`http` or `https`) becomes a link |
| `features/scrape/scrape.module.css` | CSS modules and the shared classes (`card`, `stack`, `inline-form`, `notice`) | Your own styles |
| `app/scrape/page.tsx` | The Next.js App Router | A route that renders the panel |
| `scrapePage` and `listSitePages` in `lib/api/client.ts` | `openapi-fetch` and the schema generated from the API (`pnpm contracts`) | A `POST` to your routes |
| The `Read a web page` line in `ui/tools-menu.tsx` | The tools menu | A link to the page |

## How it works

1. The route checks the session, the permission and the length of the address, then gives the read to one of `SCRAPE_MAX_CONCURRENT_PAGES` threads of its own, so that a slow site holds no request thread and no database transaction.
2. `ScrapeService` checks, in this order: the permission, that reading is enabled, that the address may be requested at all, a free place, the caller's pages this minute and today, everyone's pages today. Only then is anything asked. The log says `scrape_budget_exhausted` once on a day whose pages for everyone are used up. One log line, `scrape_page_read`, holds a hash of the host, the site's status, the bytes and the time.
3. The `direct` provider reads the site's `robots.txt` before every request it makes to it, redirects included (kept ten minutes per site), then asks for the page with `PublicHttp`, checks what came back by its `Content-Type` and its first bytes, finds the character set (byte order mark, header, `<meta>`, else UTF-8), and writes the Markdown.
4. `PublicHttp` puts the address into one form (`web_address`), refuses anything but `http` and `https` on their own ports with no credentials, looks the host up itself, refuses it when **any** of its addresses is not on the public internet, and connects to an address it has just checked, never to the name again. It does this again at every redirect (at most 5, never from `https` to `http`), checks the certificate against the host name, decompresses in bounded steps, and cuts the whole exchange at one deadline, however slowly the bytes arrive. It reads no proxy from the environment and sends no cookie, credential or `Referer`.
5. The converter reads the page into a tree of bounded depth and size (`adapters/page_tree.py`) and writes the Markdown (`adapters/markdown.py`): it takes the page's `<main>`, else its one `<article>`, else its densest block, leaves out scripts, styles, forms, navigation and what is hidden, but for what React streamed late (a `<div hidden id="S:…">`, which its script moves into place: it is written after the chosen part), and writes headings, lists, tables, code, quotes, links and image alternatives, at most 100,000 characters.
6. With `firecrawl`, the address gets the same checks and the same `robots.txt` before it is handed over, Firecrawl is asked for the page's cleaned HTML and links, the address it ended at is checked the same way, and the Markdown is written as for a page the API fetched itself. An answer is read raw, up to 8 MB. Connecting to one address of Firecrawl's name takes at most 3 s of the read's time.

## Edge cases handled

Tests are under `apps/api/tests/`: a name without a file is in `unit/test_public_http.py`. Those marked "panel" are in `apps/web/src/features/scrape/scrape-panel.test.tsx`.

| Case | What happens | Test |
|---|---|---|
| Private, loopback, link-local, carrier-grade NAT, multicast and reserved addresses, and local names (`localhost`, `*.internal`, `*.local`, a name without a dot) | Refused; a local name before any lookup | `test_a_literal_address_that_is_not_public_is_refused`, `test_every_other_address_is_not_public`, `test_a_local_name_is_refused_before_it_is_looked_up` |
| Another spelling of an address: one number, octal, hex, a zone | Refused | `test_a_number_that_a_resolver_would_read_its_own_way_is_refused`, `test_an_address_that_cannot_be_requested_is_refused_with_a_reason` |
| IPv4 inside IPv6: mapped, 6to4, Teredo, NAT64 | Judged by the IPv4 address | `test_an_ipv4_address_inside_ipv6_is_judged_whatever_the_tables_say` |
| A host with a public and a private address | Refused | `test_a_name_with_one_address_that_is_not_public_is_refused` |
| A name that resolves differently the second time (DNS rebinding) | The checked address is the one connected to; every hop is checked again | `test_the_address_that_was_checked_is_the_address_connected_to`, `test_a_name_that_answers_differently_on_a_later_hop_is_checked_again` |
| A redirect to a private address, to another scheme, from `https` to `http`, or a sixth one | Refused | `test_a_redirect_passes_the_same_checks_as_the_address_given`, `test_a_redirect_from_https_to_http_is_refused`, `test_five_redirects_are_followed_and_a_sixth_is_not` |
| A certificate for another host | Refused | `test_a_certificate_that_does_not_prove_the_host_is_refused` |
| A proxy in the environment; cookies, credentials, a referrer | Not used, not sent | `test_a_proxy_from_the_environment_is_not_used`, `test_the_request_carries_no_cookie_credential_or_referrer` |
| A slow drip: the lookup, the TLS handshake, the body | One deadline cuts it | `test_a_lookup_that_hangs_is_cut_by_the_deadline`, `test_a_tls_handshake_that_never_comes_is_cut_by_the_deadline`, `test_an_answer_that_drips_is_cut_by_the_deadline`, `test_a_body_that_drips_over_tls_is_cut_by_the_deadline` |
| A compression bomb, or compressed data that never yields anything | Stopped at the limit without growing | `test_a_compression_bomb_stops_at_the_limit_without_growing`, `test_compressed_data_that_yields_nothing_is_not_read_for_ever` |
| A lying `Content-Length`, an encoding nobody offered, a broken stream | Refused, or cut and said so | `test_a_content_length_longer_than_the_body_is_refused`, `test_an_encoding_that_was_not_offered_is_refused`, `test_a_broken_compressed_body_is_refused` |
| A lying `Content-Type`, or none | The first bytes decide; only HTML and text are read | `unit/test_scrape_direct.py`: `test_what_is_not_a_page_of_text_is_refused_whatever_it_calls_itself`, `test_html_is_read_as_html_whether_or_not_the_site_says_it_is` |
| A missing or wrong character set | Byte order mark, header, `<meta>`, else UTF-8 with replacement | `unit/test_scrape_direct.py`: `test_the_character_set_is_the_one_the_page_is_written_in` |
| An empty page that needs JavaScript, or one whose only text is its menu | `needs_javascript`, not an empty page | `unit/test_scrape_direct.py`: `test_a_page_that_needs_javascript_is_reported_as_that`; `unit/test_scrape_markdown.py`: `test_a_page_of_scripts_whose_only_text_is_around_it_asks_for_javascript` |
| A page cut before its text is reached | Said to be cut, not to need JavaScript or to have no text | `unit/test_scrape_markdown.py`: `test_a_page_cut_before_its_text_is_not_said_to_need_javascript`; `unit/test_scrape_direct.py`: `test_a_page_cut_at_the_byte_limit_before_its_text_is_not_said_to_need_javascript`; panel: "says when none of a page's text could be read" |
| A page React sends in pieces (Next.js with a loading state) | The late pieces, sent hidden, are read, after the part that waits for them; nothing else that is hidden is | `unit/test_scrape_markdown.py`: `test_what_react_streamed_is_read`, `test_nothing_else_that_is_hidden_is_read`, `test_what_react_streamed_is_written_once` |
| An anchor around the content that leads nowhere; list items inside an element of the site's own | Headings, lists and tables are kept; each item stays an item | `unit/test_scrape_markdown.py`: `test_an_anchor_that_links_nowhere_else_keeps_the_blocks_within_it`, `test_the_items_a_wrapper_holds_are_items_of_the_list_around_it` |
| Another patch release of Python | A page is cut at the same place | `unit/test_scrape_markdown.py`: `test_where_a_page_is_cut_does_not_depend_on_when_the_parser_parses` |
| Broken, deeply nested or huge HTML, a tag that never ends | Read as far as it goes, within bounds | `unit/test_scrape_markdown.py`: `test_broken_html_is_read_as_far_as_it_goes`, `test_a_deeply_nested_page_is_read_without_running_out_of_stack`, `test_a_tag_that_does_not_end_cannot_take_the_memory` |
| The largest hostile inputs: one character or mark repeated | The work grows no faster than the text | `unit/test_scrape_cost.py` |
| A tag that repeats an attribute, or a `<body>` inside something hidden | The first counts, and what is hidden stays hidden, as in a browser | `unit/test_scrape_markdown.py`: `test_of_a_repeated_attribute_the_first_counts_as_in_a_browser`, `test_a_body_inside_something_hidden_does_not_show_what_follows` |
| A list that starts at no small number | It starts at 1 | `unit/test_scrape_markdown.py`: `test_a_list_start_that_is_no_small_number_counts_as_none` |
| A link to the page itself, however its address is written, also after a redirect | Written as its text | `unit/test_scrape_markdown.py`: `test_a_link_to_the_page_itself_is_written_as_its_text`, `test_the_page_is_recognized_however_its_parentheses_are_written`, `test_after_a_redirect_neither_address_is_linked_to` |
| A text file that holds Markdown or HTML, fetched by the API or by Firecrawl | One block of code, which it cannot end | `unit/test_scrape_markdown_safety.py`: `test_text_that_is_not_html_writes_no_markup`, `test_a_text_too_long_is_cut_inside_its_block`; `unit/test_scrape_firecrawl.py`: `test_a_text_file_is_shown_as_what_it_says` |
| A list directly in a list, or one that starts at a number other than 1, set so that the code below would be read as the page's markup | Each item stands where Markdown takes it for one; code stays code | `unit/test_scrape_markdown_safety.py`: `test_code_below_a_line_of_text_in_a_list_stays_code`; `unit/test_scrape_markdown.py`: `test_a_list_directly_in_a_list_is_written_where_markdown_keeps_it` |
| `<base href>` | Links are resolved against it | `unit/test_scrape_markdown.py`: `test_a_base_element_says_what_links_are_relative_to` |
| A page's text that pretends to be Markdown, HTML or an image; hidden or reordering characters | Written as text; removed | `unit/test_scrape_markdown_safety.py`: `test_no_generated_page_writes_a_link_or_an_image_of_its_own`; `unit/test_scrape_markdown.py`: `test_nothing_that_hides_or_reorders_text_is_kept_and_an_emoji_is` |
| `robots.txt`: none (`4xx`), failing (`5xx` or silence), redirected, huge | Read; not read; followed with the same checks; the first 500 KiB | `unit/test_scrape_robots.py`: `test_a_site_without_rules_to_give_allows_everything`, `test_a_site_that_fails_to_give_its_rules_is_not_read`, `test_a_redirect_of_robots_txt_to_a_private_address_is_refused_like_any_other`, `test_only_the_beginning_of_a_very_large_file_is_read` |
| A `*` or `$` of an address that `robots.txt` writes as `%2A` or `%24`; another kind of line break in a comment; a cut file with CR line ends | Matched as the rule writes it; only CR and LF end a line; whole lines are kept | `unit/test_scrape_robots.py`: `test_a_star_or_dollar_of_an_address_is_matched_by_its_escape`, `test_only_carriage_returns_and_line_feeds_end_a_line`, `test_a_file_cut_off_in_the_middle_of_a_line_leaves_that_line_out` |
| A sitemap or a start page longer than the byte limit | The list says there are more; one cut before any page does not say the site names none | `unit/test_scrape_sitemaps.py`: `test_a_list_from_a_sitemap_cut_at_the_byte_limit_says_there_are_more`, `test_links_of_a_start_page_cut_at_the_byte_limit_say_there_are_more`; panel: "says when the listing was cut before any page was found" |
| A sitemap index, a compressed sitemap, a sitemap of another host, one with a `DOCTYPE` | Followed; unpacked within the limit; left out; not read | `unit/test_scrape_sitemaps.py`: `test_a_sitemap_index_is_followed_to_the_sitemaps_of_the_same_host`, `test_a_compressed_sitemap_is_read`, `test_addresses_of_other_hosts_and_of_no_web_page_are_left_out`, `test_a_sitemap_with_a_document_type_is_not_read_so_no_entity_can_grow` |
| A sitemap in an encoding that cannot be read, or one that leads to another host; a site of many redirects | It names nothing; it is not followed there; at most 20 requests | `unit/test_scrape_sitemaps.py`: `test_a_sitemap_in_an_encoding_the_parser_cannot_use_is_no_sitemap`, `test_a_sitemap_that_leads_to_another_host_is_not_followed_there`, `test_one_listing_makes_at_most_20_requests_redirects_and_rules_included` |
| What Firecrawl answers instead of a page | A page that is not there, a file, the site's failure or a key's refusal, each said as what it is | `unit/test_scrape_firecrawl.py`: `test_a_page_firecrawl_could_not_read_is_not_blamed_on_firecrawl`, `test_an_answer_of_firecrawl_that_is_no_page_says_what_it_means` |
| Markup in what Firecrawl gives; an answer too large or encoded | The pack writes the Markdown from the HTML; refused unread | `unit/test_scrape_firecrawl.py`: `test_the_html_firecrawl_gives_is_written_by_the_pack_s_own_converter`, `test_an_answer_larger_than_the_limit_is_not_read_into_memory`, `test_a_compressed_answer_is_not_unpacked` |
| A job must know whether the site failed or Firecrawl did | `ProviderUnavailableError` where Firecrawl cannot answer; a refused connection, a name that cannot be looked up, a broken `robots.txt`, the site's failure and our time running out are not that | `unit/test_scrape_firecrawl.py`: `test_a_site_that_cannot_be_reached_is_not_the_provider_s_failure`, `test_an_answer_of_firecrawl_that_is_no_page_says_what_it_means`, `test_a_connection_firecrawl_drops_without_an_answer_is_the_provider_s_failure`, `test_an_answer_still_arriving_when_our_time_is_up_is_the_page_s_failure`, `test_one_deadline_covers_the_checks_and_the_call` |
| LinkedIn, Instagram, TikTok and X with Firecrawl | Never handed over, and counted against no limit | `unit/test_scrape_firecrawl.py`: `test_a_site_firecrawl_answers_from_data_brokers_is_never_handed_over`, `test_a_data_broker_address_is_refused_as_an_address_before_a_read_is_counted` |
| An international host name | Put into the one form (`xn--`) that is checked and connected to | `test_an_address_is_put_into_one_form` |
| A limit reached, or no free place | The site is not asked | `unit/test_scrape_service.py`: `test_each_user_has_a_number_of_pages_a_minute`, `test_reads_in_flight_are_bounded_and_a_refused_one_uses_no_allowance` |
| One person reading all day | They stop at their own number for the day, and the others go on | `integration/test_scrape_routes.py`: `test_a_persons_day_of_pages_is_their_own_and_comes_back_with_the_next_one` |
| Everyone's pages of the day used up | `429 BUDGET_EXCEEDED`, and one warning in the log | `integration/test_scrape_routes.py`: `test_everyones_used_up_day_of_pages_is_said_in_the_log_once_a_day` |
| The address or the page in a log line | Never | `unit/test_scrape_service.py`: `test_one_line_is_logged_for_each_read_without_the_address_or_the_page` |
| A new HTTP client that takes an address from a user | The build fails until it is listed with its fixed host | `architecture/test_http_clients.py`: `test_every_file_that_builds_an_http_client_says_which_host_it_talks_to` |
| On `/scrape`: a pasted address longer than 2,048 characters | All of it stays in the field, which says the limit; nothing is sent | panel: "refuses an address longer than the API takes" |
| On `/scrape`: another request while a result is shown | The result stays until the new one is there (also when the request fails), a line says what is under way, one request runs at a time, and the keyboard goes to the new result, unless somebody has typed on in the box meanwhile | panel: "leaves the keyboard in the box", "keeps what the last one showed until the next is answered", "keeps the last result when the next request fails", "takes the keyboard to what was read", "starts each result afresh", "says whose pages a list is" |
| On `/scrape`: a screen reader, reading that is turned off, "Try again" after the field changed, a link named after another site | What happened is announced; said to be not set up; the address that failed is read; the host is shown | panel: "says what was read", "says that reading is not set up here, with nothing to try again", "reads the address that failed when tried again, not what has been typed since", "says where a link leads, whatever the site calls it" |
| A page's markup on `/scrape`, and links that are not web addresses | Shown as characters; not linked | panel: "shows markup the page holds as the characters it is (SCR-07)", "links only to web addresses, sending no referrer and vouching for none" |
| A model asks for an address so that a result names it | The tool gives nothing of the address back | `unit/test_scrape_model_tools.py`: `test_the_address_asked_for_is_not_given_back` | <!-- pack:assistant -->
| A page longer than one result of the assistant's tool | Cut at what fits 18,000 characters as JSON, never inside code or a link; `truncated` says so, ahead of the text | `unit/test_scrape_model_tools.py`: `test_what_the_tool_returns_is_never_more_than_the_assistant_keeps` | <!-- pack:assistant -->

## Extend it

- **Another provider:** a class in `adapters/` with `check_url(url)`, `read(url) -> PageContent` and `close()` (`ports.py`), a value in `ScrapeProviderName`, a branch in `_providers` in `module.py`. If it has a key, require it in `settings.py`. Give `describe` in `module.py` its name and `probe.py` its check, or `/integrations` calls it the API's own fetcher, with no account to check. Put its fixed host in `architecture/test_http_clients.py` with the reason, give it the same address checks and `robots.txt` as `firecrawl.py` does, and write the facts it relies on, with the date read, in its docstring.
- **More from a page** (its headings as a list, its date): add the field to `Document` in `markdown.py`, then to `PageContent`, `ScrapedPage` and `WebPage`, hand it on where each of the four is built (`markdown.py`, `direct.py`, `firecrawl.py`, `mock.py`, `service.py`, `_page` in `routes.py`), and run `pnpm contracts`.
- **Another limit:** a setting in `settings.py` with its line in `.env.example`, passed to `ScrapeService` in `module.py`, and the check in `service.py` before the site is asked.
- **Another request of an address a user gave** (a webhook test, a picture): `PublicHttp.get`, never a client of your own.

## Limits and cost

The `direct` provider costs nothing but your server's time and bandwidth. A hostile page of 2 MB can take about 3 seconds of one processor to convert (the worst measured was 2.7 s, on 2 MB of links to distinct international host names: Apple M5, Python 3.12, 2026-12-22); the read's deadline bounds it, and `SCRAPE_MAX_CONCURRENT_PAGES` bounds how many at once per instance. Firecrawl bills each page; set a spending limit there too, since the application's limits bound its own calls only. The day's count is a window of the clock in PostgreSQL, so it holds across instances.

## What it does not do

It runs no JavaScript (use Firecrawl for pages that need it), follows no links by itself and crawls nothing, reads no PDF, image or other file, keeps no cache of pages, and sends no cookie, so a page behind a login answers as to a stranger. It refuses a public service that answers on another port than 80 or 443. An address whose IPv6 form translates to a private IPv4 address through a NAT64 prefix of your network's own (not `64:ff9b::/96`) looks public to it: if your network has one, block private destinations at the network too. See [limitations](../limitations.md).

## Evidence

`mocked` and `local`: `PublicHttp` against real HTTP and TLS servers on the loopback address, the converter, `robots.txt` and sitemaps against pages of their own, the limits against local PostgreSQL, the page with its test tools and axe. **No page on the internet and no provider has been requested** (`NOT RUN`): what the Firecrawl adapter takes from its documentation and public source (read on 2026-12-22) is listed in [limitations](../limitations.md).

```bash
cd apps/api && uv run pytest --require-db -q tests/unit/test_public_http.py tests/architecture/test_http_clients.py \
  tests/unit/test_scrape_direct.py tests/unit/test_scrape_markdown.py tests/unit/test_scrape_markdown_safety.py \
  tests/unit/test_scrape_robots.py tests/unit/test_scrape_sitemaps.py tests/unit/test_scrape_service.py \
  tests/unit/test_scrape_firecrawl.py tests/integration/test_scrape_routes.py
cd ../.. && pnpm --filter web exec vitest run src/features/scrape
```

`tests/unit/test_scrape_cost.py` takes about two minutes. The tool's tests: `uv run pytest --require-db -q tests/unit/test_scrape_model_tools.py`, in `apps/api`. <!-- pack:assistant -->
