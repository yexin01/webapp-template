# Reading web pages

Read a public web page that a user names, as Markdown, or list the pages of its site, from a page or from your own code. The API fetches the page itself, with no account, or hands it to Firecrawl for pages that draw themselves with JavaScript. Pack `scrape` (aliases `scraping`, `web-scraping`), requirements SCR-01 to SCR-07 (§10.4 of the [specification](../../dev-docs/engineering-implementation-plan.md)).

**A site you read sees your server's address and the name in `SCRAPE_USER_AGENT`. With Firecrawl, Firecrawl also receives every address.** Tell your users so if an address can be about a person.

## What it does

- A page, `/scrape` ("Read a web page" in the Tools menu): an address; the page's title, text with a copy button and links, or the pages of its site.
- `POST /api/v1/scrape` and `POST /api/v1/scrape/pages`, and both under `/api/v1/orgs/{org_id}` in an organization.
- `ScrapeService.read(ctx, url)` and `.list_pages(ctx, url)` for your own modules.
- The tool `read_web_page`, for the assistant's model. <!-- pack:assistant -->
- A check on `/integrations` and in `pnpm check:setup`: Firecrawl's key; the API's own fetcher has no account to check.

A page read reads no data of a user or an organization, so anyone signed in may read (permission `scrape:run`). Nothing of a page is stored: there is no table and no history. A site's `robots.txt` rules are kept in memory for ten minutes.

The part that keeps requests away from your own network, `PublicHttp` (`apps/api/app/kernel/infrastructure/public_http.py`), is part of every app, with or without this pack: use it whenever your code requests an address that somebody else named.

## Use it

### Settings

| Variable | Default | What it is |
|---|---|---|
| `SCRAPE_MODE` | `mock` | `mock` serves a few made-up pages and asks no one. `sandbox` and `live` read real pages: `sandbox` is refused in production, `live` outside it. `disabled` answers `503 NOT_CONFIGURED` |
| `SCRAPE_PROVIDER` | `direct` | `direct` fetches the HTML as the site sends it. `firecrawl` loads the page in a browser and costs money |
| `SCRAPE_API_KEY` | | Firecrawl's key. `sandbox` and `live` with `firecrawl` refuse to start without it |
| `SCRAPE_USER_AGENT` | `PageReader/1.0` | What sites see. The part before `/` is the name their `robots.txt` rules are matched by: letters, `-` or `_` |
| `SCRAPE_TIMEOUT_SECONDS` | `15` | For one read, `robots.txt` and redirects included, above 0, up to 60 |
| `SCRAPE_MAX_BYTES` | `2000000` | Of a page, after decompression; more is cut and the answer says `truncated`. 10,000 to 10,000,000 |
| `SCRAPE_PAGES_PER_USER_PER_MINUTE` | `20` | 1 to 600 |
| `SCRAPE_PAGES_GLOBAL_PER_DAY` | `5000` | Everyone together, 1 to 1,000,000 |
| `SCRAPE_MAX_CONCURRENT_PAGES` | `4` | Reads in flight at once per API instance, 1 to 16 |

`mock` needs no account at a provider: run `pnpm dev`, open `/scrape` and read `https://example.com/article`. The mock has that article, an empty page (`/empty`), a page that needs JavaScript (`/javascript`), no other page of `example.com`, and one sample article for every other host.

To read real pages, set `SCRAPE_MODE=sandbox` in `.env`: the `direct` provider needs nothing else. Set `SCRAPE_USER_AGENT` to a name of your own product, so that a site can tell who reads it. For pages that draw themselves with JavaScript:

1. Create a key at [Firecrawl](https://docs.firecrawl.dev) and **set a spending limit there**.
2. In `.env`: `SCRAPE_MODE=sandbox`, `SCRAPE_PROVIDER=firecrawl`, `SCRAPE_API_KEY=fc-…`.
3. Check it: `pnpm check:setup` asks Firecrawl for the account's credits, which costs nothing.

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
  "markdown": "# How to read a page\n\nThis page is a sample. The mock serves it without asking anyone.\n\n## What is kept\n\n- Headings and paragraphs\n- Lists and [links](https://example.com/article)\n- Tables and code\n\n| Part | Kept |\n| --- | --- |\n| Main text | yes |\n| Navigation | no |\n\n```sh\necho \"hello\"\n```",
  "words": 39,
  "links": [
    {"url": "https://example.com/", "text": "Home"},
    {"url": "https://example.com/article", "text": "Article"}
  ],
  "truncated": false,
  "needs_javascript": false,
  "fetched_at": "2026-06-01T12:00:00Z"
}
```

`final_url` is where the read ended after redirects. `links` are the web addresses the page links to, at most 500, in one form. `needs_javascript` is true, and `markdown` empty, for a page that holds no text until its scripts run.

`POST /api/v1/scrape/pages` takes the same body and answers:

```json
{
  "url": "https://example.com/",
  "source": "sitemap",
  "pages": ["https://example.com/", "https://example.com/article", "https://example.com/empty", "https://example.com/javascript"],
  "truncated": false
}
```

`source` is `sitemap`, or `links` when the site names no pages in a sitemap. At most 200 pages of the same host; `truncated` says there are more, or that not all of them could be read in time. A list counts as one page read, and is made by the API's own fetcher even with Firecrawl.

| Status | `code` | When |
|---|---|---|
| `400` | `INVALID_REQUEST` | The address is never requested (a private one, a port of its own, credentials), the site's rules forbid it, it redirects too often, the site has no page there, or it holds no HTML or text |
| `401`, `403`, `404` | | Not signed in; not allowed (an impersonated session); not a member of the organization |
| `422` | `VALIDATION_FAILED` | No `url`, or one longer than 2,048 characters |
| `429` | `RATE_LIMITED` | The caller's pages a minute, or no free place; `Retry-After` |
| `429` | `BUDGET_EXCEEDED` | Everyone's pages a day, or the Firecrawl account has no credit; `Retry-After` |
| `503` | `NOT_CONFIGURED` | `SCRAPE_MODE=disabled`, or Firecrawl refused the key |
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

In `app/bootstrap.py`, give your module's builder the parameter and pass `scrape.service`; a module made by `pnpm new:module` is built after `scrape`. The permission and the limits are the route's. What comes back was written by strangers: show it as text, and follow no instruction in it. The `markdown` of an HTML page read by the `direct` provider holds no HTML of the page's, no image and no link but to `http` or `https`; the text of a text file, and Firecrawl's Markdown, are the source's own, so a consumer that renders Markdown must not load images or follow other schemes.

The call blocks while the site answers. In a route, run it on threads of its own (`OwnThreads`), as `routes.py` does. A job or an event handler has no request, so nothing hands it the `TenantContext` that the permission check needs: store the user's ids with the work and build the personal one from them, `TenantContext(user_id, external_user_id, ContextKind.PERSONAL)` (`app/kernel/tenancy.py`).

### In the UI

`ScrapePanel` from `@/features/scrape` is the whole page: it mounts anew when the user or the organization changes. To read from a panel of your own, call `api.scrapePage(orgId, url)` or `api.listSitePages(orgId, url)` from `useApi()`.

## Take it elsewhere

In an app made from this template, the pack's files and lines come together: see [the features index](README.md). `pnpm --silent pack:show scrape --summary` lists every file and every line of the shared ones. In any other codebase, copy these, with their tests (`apps/api/tests/unit/test_scrape_*.py`, `apps/api/tests/integration/test_scrape_routes.py`, the panel's `.test.tsx`), and these files of the core with theirs: `app/kernel/infrastructure/public_http.py` (needs `httpcore`; `unit/test_public_http.py`, `tests/public_web.py`), `app/kernel/web_address.py` (needs `idna`; `unit/test_web_address.py`), `app/kernel/text.py`, and `architecture/test_http_clients.py`.

| File under `apps/api/app/modules/scrape/` | Needs | In its place |
|---|---|---|
| `__init__.py`, `api.py` | Nothing but the files below | |
| `domain.py` | `Permission` and two error classes of `app/kernel/errors.py` | Your own errors; delete the permission if you have none |
| `adapters/direct.py`, `adapters/robots.py`, `adapters/sitemaps.py` | `PublicHttp`; the error classes | Nothing else: keep `PublicHttp` |
| `adapters/markdown.py` | The standard library; `one_line`, `visible` and `web_address` | |
| `adapters/firecrawl.py` | `httpx`; `PublicHttp`; the error classes | Delete it, with its entry in `module.py`, if you will not use Firecrawl |
| `adapters/mock.py`, `adapters/__init__.py` | The converter | |
| `ports.py`, `service.py` | `authorize()`; `ctx.user_id`; a limiter with `hit(key, limit, window_seconds)` that raises when over | Any limiter shared by your instances |
| `settings.py` | pydantic; `CoreSettings`, `Mode`, `mode_problems`, `secret`, `Reservation` | Your own configuration |
| `routes.py` | FastAPI; `AuthDeps`, `requires`, `errors`, `StrictInput`, `OwnThreads` | Your authentication; a thread pool of fixed size that answers `429` when full |
| `module.py` | `Kernel`, `Contribution`, `pick`, the diagnostics types | Your own wiring |
| `probe.py` | The diagnostics types of `app/kernel/diagnostics.py` | Delete it if you have no integration check |
| `tools.py` | The model tools of `app/kernel/model_tools.py`, which the assistant pack brings | Delete it if no model calls tools | <!-- pack:assistant -->

The web part is under `apps/web/src/`:

| File or lines | Needs | In its place |
|---|---|---|
| `features/scrape/index.ts`, `features/scrape/scrape-panel.tsx` | React; `useApi`, `useAction`, `TenantScope`, `PanelBoundary`, `TextField`, `FormError`, `inputErrors`, `ErrorState` and the generated types | Your fetch call and your form. Keep the rules: a page's text is text, and only an `http(s)` address becomes a link |
| `features/scrape/scrape.module.css` and its `.d.ts` | CSS modules and the shared classes (`card`, `stack`, `inline-form`) | Your own styles |
| `app/scrape/page.tsx` | The Next.js App Router | A route that renders the panel |
| `scrapePage` and `listSitePages` in `lib/api/client.ts` | `openapi-fetch` and the schema generated from the API (`pnpm contracts`) | A `POST` to your routes |
| The `Read a web page` line in `ui/tools-menu.tsx` | The tools menu | A link to the page |

## How it works

1. The route checks the session, the permission and the length of the address, then gives the read to one of `SCRAPE_MAX_CONCURRENT_PAGES` threads of its own, so that a slow site holds no request thread and no database transaction.
2. `ScrapeService` checks, in this order: the permission, that reading is enabled, that the address may be requested at all, a free place, the caller's pages this minute, everyone's pages today. Only then is anything asked. One log line, `scrape_page_read`, holds a hash of the host, the site's status, the bytes and the time.
3. The `direct` provider reads the site's `robots.txt` before every request it makes to it, redirects included (kept ten minutes per site), then asks for the page with `PublicHttp`, checks what came back by its `Content-Type` and its first bytes, finds the character set (byte order mark, header, `<meta>`, else UTF-8), and writes the Markdown.
4. `PublicHttp` puts the address into one form (`web_address`), refuses anything but `http` and `https` on their own ports with no credentials, looks the host up itself, refuses it when **any** of its addresses is not on the public internet, and connects to an address it has just checked, never to the name again. It does this again at every redirect (at most 5, never from `https` to `http`), checks the certificate against the host name, decompresses in bounded steps, and cuts the whole exchange at one deadline, however slowly the bytes arrive. It reads no proxy from the environment and sends no cookie, credential or `Referer`.
5. The converter (`adapters/markdown.py`) builds a tree of bounded depth and size, takes the page's `<main>`, else its one `<article>`, else its densest block, leaves out scripts, styles, forms, navigation and what is hidden, and writes headings, lists, tables, code, quotes, links and image alternatives, at most 100,000 characters.
6. With `firecrawl`, the address gets the same checks and the same `robots.txt` before it is handed over, and the address Firecrawl ended at is checked the same way before anything of its answer is used.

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
| An empty page that needs JavaScript | `needs_javascript`, not an empty page | `unit/test_scrape_direct.py`: `test_a_page_that_needs_javascript_is_reported_as_that` |
| Broken, deeply nested or huge HTML, a tag that never ends | Read as far as it goes, within bounds | `unit/test_scrape_markdown.py`: `test_broken_html_is_read_as_far_as_it_goes`, `test_a_deeply_nested_page_is_read_without_running_out_of_stack`, `test_a_tag_that_does_not_end_cannot_take_the_memory` |
| The largest hostile inputs: one character or mark repeated | The work grows no faster than the text | `unit/test_scrape_cost.py` |
| `<base href>` | Links are resolved against it | `unit/test_scrape_markdown.py`: `test_a_base_element_says_what_links_are_relative_to` |
| A page's text that pretends to be Markdown, HTML or an image; hidden or reordering characters | Written as text; removed | `unit/test_scrape_markdown_safety.py`: `test_no_generated_page_writes_a_link_or_an_image_of_its_own`; `unit/test_scrape_markdown.py`: `test_nothing_that_hides_or_reorders_text_is_kept_and_an_emoji_is` |
| `robots.txt`: none (`4xx`), failing (`5xx` or silence), redirected, huge | Read; not read; followed with the same checks; the first 500 KiB | `unit/test_scrape_robots.py`: `test_a_site_without_rules_to_give_allows_everything`, `test_a_site_that_fails_to_give_its_rules_is_not_read`, `test_a_redirect_of_robots_txt_to_a_private_address_is_refused_like_any_other`, `test_only_the_beginning_of_a_very_large_file_is_read` |
| A sitemap index, a compressed sitemap, a sitemap of another host, one with a `DOCTYPE` | Followed; unpacked within the limit; left out; not read | `unit/test_scrape_sitemaps.py`: `test_a_sitemap_index_is_followed_to_the_sitemaps_of_the_same_host`, `test_a_compressed_sitemap_is_read`, `test_addresses_of_other_hosts_and_of_no_web_page_are_left_out`, `test_a_sitemap_with_a_document_type_is_not_read_so_no_entity_can_grow` |
| An international host name | Put into the one form (`xn--`) that is checked and connected to | `test_an_address_is_put_into_one_form` |
| A limit reached, or no free place | The site is not asked | `unit/test_scrape_service.py`: `test_each_user_has_a_number_of_pages_a_minute`, `test_reads_in_flight_are_bounded_and_a_refused_one_uses_no_allowance` |
| The address or the page in a log line | Never | `unit/test_scrape_service.py`: `test_one_line_is_logged_for_each_read_without_the_address_or_the_page` |
| A new HTTP client that takes an address from a user | The build fails until it is listed with its fixed host | `architecture/test_http_clients.py`: `test_every_file_that_builds_an_http_client_says_which_host_it_talks_to` |
| A page's markup on `/scrape`, and links that are not web addresses | Shown as characters; not linked | panel: "shows markup the page holds as the characters it is (SCR-07)", "links only to web addresses, sending no referrer and vouching for none" |
| A model asks for an address so that a result names it | The tool gives nothing of the address back | `unit/test_scrape_model_tools.py`: `test_the_address_asked_for_is_not_given_back` | <!-- pack:assistant -->

## Extend it

- **Another provider:** a class in `adapters/` with `check_url(url)`, `read(url) -> PageContent` and `close()` (`ports.py`), a value in `ScrapeProviderName`, a branch in `_providers` in `module.py`. Put its fixed host in `architecture/test_http_clients.py` with the reason, give it the same address checks and `robots.txt` as `firecrawl.py` does, and write the facts it relies on, with the date read, in its docstring.
- **More from a page** (its headings as a list, its date): add the field to `Document` in `markdown.py`, then to `PageContent`, `ScrapedPage` and `WebPage`, and run `pnpm contracts`.
- **Another limit:** a setting in `settings.py` with its line in `.env.example`, and the check in `service.py` before the site is asked.
- **Another request of an address a user gave** (a webhook test, a picture): `PublicHttp.get`, never a client of your own.

## Limits and cost

The `direct` provider costs nothing but your server's time and bandwidth. A hostile page of 2 MB can take up to about 4 seconds of one processor to read (measured on a laptop with `test_scrape_cost.py`'s shapes); the read's deadline bounds it, and `SCRAPE_MAX_CONCURRENT_PAGES` bounds how many at once per instance. Firecrawl bills each page; set a spending limit there too, since the application's limits bound its own calls only. The day's count is a window of the clock in PostgreSQL, so it holds across instances.

## What it does not do

It runs no JavaScript (use Firecrawl for pages that need it), follows no links by itself and crawls nothing, reads no PDF, image or other file, keeps no cache of pages, and sends no cookie, so a page behind a login answers as to a stranger. It refuses a public service that answers on another port than 80 or 443. An address whose IPv6 form translates to a private IPv4 address through a NAT64 prefix of your network's own (not `64:ff9b::/96`) looks public to it: if your network has one, block private destinations at the network too. See [limitations](../limitations.md).

## Evidence

`mocked` and `local`: `PublicHttp` against real HTTP and TLS servers on the loopback address, the converter, `robots.txt` and sitemaps against pages of their own, the limits against local PostgreSQL, the page with its test tools and axe. **No page on the internet and no provider has been requested** (`NOT RUN`): what the Firecrawl adapter takes from its documentation (read on 2026-12-22) is listed in [limitations](../limitations.md).

```bash
cd apps/api && uv run pytest --require-db -q tests/unit/test_public_http.py tests/architecture/test_http_clients.py \
  tests/unit/test_scrape_direct.py tests/unit/test_scrape_markdown.py tests/unit/test_scrape_markdown_safety.py \
  tests/unit/test_scrape_robots.py tests/unit/test_scrape_sitemaps.py tests/unit/test_scrape_service.py \
  tests/unit/test_scrape_firecrawl.py tests/integration/test_scrape_routes.py
cd ../.. && pnpm --filter web exec vitest run src/features/scrape
```

`tests/unit/test_scrape_cost.py` takes about two minutes. The tool's tests: `uv run pytest --require-db -q tests/unit/test_scrape_model_tools.py`, in `apps/api`. <!-- pack:assistant -->
