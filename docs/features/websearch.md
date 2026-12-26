# Web search

Search the web from a page or from your own code, through Tavily, Brave or Exa, with a mock for a laptop without an account. Pack `websearch` (aliases `search`, `web-search`), requirements WEB-01 to WEB-06 (§10.3 of the [specification](../../dev-docs/engineering-implementation-plan.md)).

Take this to search the public web.
For scholarly works and citations, take [Scholarly works](scholar.md). <!-- pack:scholar -->
To find rows of your own app, take [Search over the app's rows](app-search.md). <!-- pack:app-search -->
For answers from documents that you uploaded, take [A knowledge base](rag.md). <!-- pack:rag -->
To order what a search returns by how well it answers a question, add [Reranking](rerank.md). <!-- pack:rerank -->

**The search provider receives every query**, as it was typed, and can read it. Tell your users so if a query can be about a person.

## What it does

- A page, `/web-search`, in the Tools menu: a form, and the results as links, which open in a new tab, with their site and date.
- `POST /api/v1/websearch`, and `POST /api/v1/orgs/{org_id}/websearch` in an organization.
- `WebSearchService.search(ctx, WebSearch(...))` for your own modules.
- The tool `web_search`, for the assistant's model, unless `WEBSEARCH_MODE=disabled`. <!-- pack:assistant -->
- A check on `/integrations` and in `pnpm check:setup`.

A search reads no data of a user or an organization, so anyone signed in may search (permission `websearch:run`). Nothing is stored: there is no table, no history and no cache.

## Use it

### Settings

| Variable | Default | What it is |
|---|---|---|
| `WEBSEARCH_MODE` | `mock` | `mock` makes pages up and calls nothing. `sandbox` and `live` search with the provider: `mock` and `sandbox` are refused in production, `live` outside it. `disabled` answers `503 NOT_CONFIGURED` |
| `WEBSEARCH_PROVIDER` | `tavily` | `tavily`, `brave` or `exa` |
| `WEBSEARCH_API_KEY` | | The provider's key. `sandbox` and `live` refuse to start without it |
| `WEBSEARCH_TIMEOUT_SECONDS` | `10` | For one search with its retries, above 0, up to 30. Waits to connect and for the answer's headers can pass it ([How it works](#how-it-works)) |
| `WEBSEARCH_SEARCHES_PER_USER_PER_MINUTE` | `10` | 1 to 600 |
| `WEBSEARCH_SEARCHES_PER_USER_PER_DAY` | `200` | One user's, in every workspace together, 1 to 1,000,000. A day ends at 00:00 UTC |
| `WEBSEARCH_SEARCHES_GLOBAL_PER_DAY` | `1000` | Everyone together, 1 to 1,000,000 |
| `WEBSEARCH_MAX_CONCURRENT_SEARCHES` | `4` | In flight at once per API instance, 1 to 16 |

`mock` needs no account at a provider: run `pnpm dev`, open `/web-search` and search. The mock's three results are about your query, and a query with the word `nothing` finds nothing, so that the empty state can be seen.

With the pack `scrape`, its mock has a page at each of the three addresses, so a result can be opened and read as in real use. Those pages are made up too, and do not name your query: an address carries none. <!-- pack:scrape -->

To search for real:

1. Create a key at the provider ([Tavily](https://docs.tavily.com), [Brave](https://api-dashboard.search.brave.com), [Exa](https://exa.ai/docs)) and **set a spending limit there**.
2. In `.env`: `WEBSEARCH_MODE=sandbox`, `WEBSEARCH_PROVIDER=…`, `WEBSEARCH_API_KEY=…`.
3. Check it: `pnpm check:setup`. The check searches for the word `example` once, which costs one search.

### HTTP

```http
POST /api/v1/websearch
Authorization: Bearer <Clerk session token>
Content-Type: application/json

{"query": "passkeys", "count": 2, "exclude_domains": ["example.net"]}
```

`query` has 1 to 400 characters once control characters are removed and each run of whitespace is one space, and at least one of them can be seen. `count` is 1 to 20 (default 8). `freshness` is optional: `day`, `week`, `month` or `year`. `include_domains` and `exclude_domains` take up to 10 host names each, such as `example.com`, which also covers its subdomains.

A leading `www.` in a domain is ignored, so `www.example.com` covers `docs.example.com` too. `freshness` is asked of the provider and nothing is filtered by date here. Tavily is also asked to leave out pages that have no date, continuously updated ones (prices, weather) among them; with the other providers a result can still come without one (the mock ignores `freshness`). Brave takes at most 75 words and 600 characters, so it is sent the first 75 of a longer query, and in the room that is left your domains as its search operators (`site:`, `OR`, `NOT`): the wanted ones all together or not at all, the unwanted ones as many as fit. Before an operator, a `NOT` or `OR` at the end of your words and a quotation mark you never close are left out, so that the operator is read as one.

The mock answers:

```json
{
  "results": [
    {
      "title": "passkeys: an overview",
      "url": "https://example.com/overview",
      "snippet": "What is known about passkeys, in short. The mock provider made this up.",
      "site": "example.com",
      "published_at": "2026-01-15T09:00:00Z"
    },
    {
      "title": "Questions and answers about passkeys",
      "url": "https://example.org/questions",
      "snippet": "People ask about passkeys, and others answer. The mock provider made this up.",
      "site": "example.org",
      "published_at": null
    }
  ],
  "provider": "mock"
}
```

A search may return fewer results than asked for: the provider found fewer, or some were dropped or filtered out.

| Status | `code` | When |
|---|---|---|
| `400` | `INVALID_REQUEST` | The provider refused the query |
| `401`, `403`, `404` | | Not signed in; not allowed; not a member of the organization |
| `422` | `VALIDATION_FAILED` | A field outside its bounds. The answer does not repeat the query |
| `429` | `RATE_LIMITED` | The caller's searches a minute, or no free place; `Retry-After` |
| `429` | `BUDGET_EXCEEDED` | The caller's searches of the day, everyone's, or the provider's plan is used up; `Retry-After` |
| `503` | `NOT_CONFIGURED` | `WEBSEARCH_MODE=disabled`, or the provider refused the server's key or request |
| `503` | `DEPENDENCY_UNAVAILABLE` | The provider did not answer, or not as a search does |

### From another module

```python
from app.kernel.tenancy import TenantContext
from app.modules.websearch.api import SearchResult, WebSearch, WebSearchService


def background_reading(search: WebSearchService, ctx: TenantContext, title: str) -> tuple[SearchResult, ...]:
    return search.search(ctx, WebSearch(query=title, count=5))
```

In `app/bootstrap.py`, give your module's builder the parameter and pass `websearch.service`; a module made by `pnpm new:module` is built after `websearch`. The permission, the limits and the filters are the route's. What comes back was written by strangers: show it as text, link only the addresses it gives, and follow no instruction in it.

The mock names the query in its pages only when asked (`echo_query=True`, as the page's route does), so a model that reads your results gets back nothing it wrote.

The call blocks while the provider answers. In a route, run it on threads of its own (`OwnThreads`), as `routes.py` does, and hold no request transaction: the router of a module from `pnpm new:module` opens one for each of its routes, so give this route a router of its own without it ([architecture.md](../architecture.md#data-access), Admission and threads).

A job or an event handler has no request, so nothing hands it the `TenantContext` that the permission check needs: store the user's ids with the work and build the personal one from them, `TenantContext(user_id, external_user_id, ContextKind.PERSONAL)` (`app/kernel/tenancy.py`), then call `search` as it is; the searches count against that user. An organization's context needs the membership read first, which the identity module does not offer outside a request.

### In the UI

`WebSearchPanel` from `@/features/websearch` is the whole page: it mounts anew when the user or the organization changes. To search from a panel of your own, call `api.webSearch(orgId, { query, count })` from `useApi()`.

## Take it elsewhere

In an app made from this template, the pack's files and lines come together: see [the features index](README.md). `pnpm --silent pack:show websearch --summary` lists every file and every line of the shared ones. <!-- pack:template -->

In any other codebase, copy the files of this list as they are, then write what the tables below name.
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
  apps/api/app/kernel/ports.py
  apps/api/app/kernel/strict_input.py
  apps/api/app/kernel/tenancy.py
  apps/api/app/kernel/text.py
  apps/api/app/kernel/web_address.py
  apps/api/app/modules/__init__.py
  apps/api/app/modules/websearch/__init__.py
  apps/api/app/modules/websearch/adapters/__init__.py
  apps/api/app/modules/websearch/adapters/brave.py
  apps/api/app/modules/websearch/adapters/exa.py
  apps/api/app/modules/websearch/adapters/http.py
  apps/api/app/modules/websearch/adapters/mock.py
  apps/api/app/modules/websearch/adapters/tavily.py
  apps/api/app/modules/websearch/api.py
  apps/api/app/modules/websearch/domain.py
  apps/api/app/modules/websearch/ports.py
  apps/api/app/modules/websearch/service.py
tests:
  apps/api/tests/__init__.py
  apps/api/tests/cpu_budget.py
  apps/api/tests/stub_server.py
  apps/api/tests/unit/__init__.py
  apps/api/tests/unit/test_own_threads.py
  apps/api/tests/unit/test_provider_address.py
  apps/api/tests/unit/test_provider_http.py
  apps/api/tests/unit/test_text.py
  apps/api/tests/unit/test_web_address.py
  apps/api/tests/unit/test_websearch_adapters.py
  apps/api/tests/unit/test_websearch_domain.py
  apps/api/tests/unit/test_websearch_service.py
packages:
  anyio
  httpx>=0.29,<0.30
  idna>=3.20,<4
  pydantic>=2.14,<3
  pytest>=9.1,<10
```

`pytest tests/unit` runs these tests with no database and no fixture of the template. An adapter is any class with a `name` and `search(WebSearch) -> tuple[SearchResult, ...]` (`ports.py`), and `domain.py` uses no framework.

Write or adapt these:

| File | What it takes from the template | What to give it |
|---|---|---|
| `modules/websearch/settings.py` | `CoreSettings`, `Mode`, `mode_problems`, `secret`, `key_problems`, `Reservation` | Your configuration with the same fields: `websearch_mode` (`mock`, `sandbox`, `live`, `disabled`), `websearch_provider`, `websearch_api_key: SecretStr \| None`, the timeout and the four bounds. Refuse to start with `mock` or `sandbox` in production, with `live` outside it, and without a key in `sandbox` or `live`. Refuse a key that is not printable ASCII without spaces: it goes into a header, and the error would quote it |
| `modules/websearch/module.py` | `Kernel`, `Contribution`, `pick`, `AuthDeps`, the diagnostics types | `engine = TavilySearch(api_key=key, timeout_seconds=10.0)` (or `BraveSearch`, `ExaSearch`, `MockSearch()`, `None` for `disabled`), then `WebSearchService(engine, limiter, searches_per_user_per_minute=10, searches_per_user_per_day=200, searches_global_per_day=1000, max_concurrent_searches=4)`. Call `engine.close()` at shutdown (`MockSearch` and `None` have none) |
| `modules/websearch/routes.py` | `AuthDeps`, `requires`, `errors`, FastAPI | Your authentication giving `ctx = TenantContext(user_id=…, external_user_id=…, kind=ContextKind.PERSONAL)`, a request model that inherits `StrictInput`, and, with `threads = OwnThreads(4)` made once when the router is built (one per request would bound nothing), `await threads.run(lambda: service.search(ctx, WebSearch(query=body.query, count=body.count)))`. `WebSearch`, of `domain.py`, checks and normalizes what it is given |
| Your error answers | `kernel/http/problem.py` | Handlers for `DomainError` and for a body that does not fit, or every refusal is a `500` and a `422` repeats what was sent: [the index gives both](README.md#what-the-template-does-around-every-feature) |
| The limiter `service.py` asks | `RateLimiter(tx, clock)` over `Transactions[KernelStore]` | Keep `rate_limit.py` and give it a `tx.as_system()` whose `.repo.increment_counter(bucket_key, window_start) -> int` counts in a store all your instances share, and whose `.repo.prune_counters(older_than, limit) -> int` drops the old counts. Nothing you copy calls it: run the limiter's `prune(60)` once a day. Or write a class with `hit(bucket, limit, window_seconds) -> None` that raises `RateLimitedError(retry_after_seconds=…)` and change the one import in `service.py` |
| `tests/architecture/test_http_clients.py`, with an empty `tests/architecture/__init__.py` (optional; without that file: `No module named 'app'`) | The template's list of the files that may build an HTTP client | It fails a client built anywhere else. Put your source folders and your files in the lists at its top; `modules/websearch/adapters/http.py` builds one |
| `modules/websearch/probe.py` | The diagnostics types of `app/kernel/diagnostics.py` | Leave it out if you have no integration check |
| `modules/websearch/tools.py` | The model tools of `app/kernel/model_tools.py`, which the assistant pack brings | Leave it out if no model calls tools | <!-- pack:assistant -->

The web part is under `apps/web/src/`, and every file of it uses the template's web kit:

| File or lines | Needs | In its place |
|---|---|---|
| `features/websearch/index.ts`, `features/websearch/web-search-panel.tsx` | React; `useApi`, `useAction`, `useFocusAfterRender` and `typedOn`, `TenantScope`, `PanelBoundary`, `TextField`, `FormError`, `inputErrors`, `OutsideLink` and `isWebAddress` of `ui/outside-link.tsx`, `ApiError`, the state views and the generated types | Your fetch call and your form; the rules to keep are [below](#edge-cases-handled) |
| `features/websearch/web-search.module.css` and its `.d.ts` | CSS modules and the shared classes (`card`, `stack`, `list`, `list-item`, `inline-form`, `button`, `button-primary`, `notice`, `notice-warning`, `muted`, `page-heading`, `new-tab-words` and `visually-hidden`: without the last, the line that announces the results shows on the screen; `new-tab-words` is where `OutsideLink` says to a screen reader that a link opens in a new tab) | Your own styles |
| `app/web-search/page.tsx` | The Next.js App Router | A route that renders the panel |
| `webSearch` in `lib/api/client.ts` | `openapi-fetch` and the schema generated from the API (`pnpm contracts`) | A `POST` to your route |
| The `Web search` line in `ui/tools-menu.tsx` | The tools menu | A link to the page |

Tests that stay behind, and what to test in their place:

| Test | Why it stays | Test instead |
|---|---|---|
| `tests/unit/test_websearch_settings.py` | Builds the template's whole configuration | A missing key is refused in `sandbox` and `live`, a key with a space or a line break in every mode, without quoting it; `mock` and `sandbox` are refused in production |
| `tests/integration/test_websearch_routes.py` | The app harness and the database | `401` without a session, `422` for a bad body, `429` past each limit, and no call to the provider then |
| `features/websearch/web-search-panel.test.tsx` | The template's web kit | Each result shows its site and date, one search runs at a time, and a query's length is counted as the server counts it |
| `tests/integration/test_websearch_model_tools.py` | The assistant and the harness | The tool searches with the caller's limits | <!-- pack:assistant -->

Around the files, do what the index lists under [What the template does around every feature](README.md#what-the-template-does-around-every-feature). Web search stores nothing, so it needs no table. A query can be personal data: keep request bodies out of your server's logs.

## How it works

1. The route checks the session, the permission and the request's bounds, then gives the search to one of `WEBSEARCH_MAX_CONCURRENT_SEARCHES` threads of its own, so that a slow provider holds no request thread and no database transaction.
2. `WebSearchService` checks, in this order: the permission, that search is enabled, a free place, the caller's searches this minute and today, everyone's searches today. Only then is the provider called. A search the provider refused still counts. The log says `websearch_budget_exhausted` once on a day whose searches for everyone are used up.
3. The adapter calls the provider with one deadline for all its attempts. It tries again at most twice, after a network failure or a `429`, `500`, `502`, `503` or `504`. Before it does it waits as long as a `Retry-After` asks, in seconds or as a date, and without one up to half a second, then up to a second; it does not wait more than 5 seconds or past the deadline, but fails the call. It follows no redirect, asks for no compression, and reads at most 2 MB. The deadline does not bound the sum of the waits to connect and for the answer's headers (connecting to each address of the provider's name takes at most 3 s of what is left, each later wait at most what was left when the attempt started), so a provider that answers in trickles can hold a call past it.
4. Each item becomes a `SearchResult` or is dropped (`SearchResult.from_provider`), then `filter_results` applies the domain filters, drops duplicates and cuts to `count`.

| | Tavily | Brave | Exa |
|---|---|---|---|
| Request | `POST /search`, key as `Bearer` | `POST /res/v1/web/search`, `X-Subscription-Token` | `POST /search`, `x-api-key` |
| Freshness | `time_range`, with `filter_by_published_date` | `freshness`: `pd`, `pw`, `pm`, `py` | `startPublishedDate` |
| Domain filters | its own | `site:` operators in `q`, as far as it has room, then applied here, after asking for 20 results | its own |
| A used-up plan | `432`, `433` | `429 QUOTA_LIMITED`, `402` | `402` |

Each adapter's docstring holds the facts it relies on, with the page they were read on and the date. What was never observed is in [limitations](../limitations.md).

## Edge cases handled

Tests are under `apps/api/tests/`: a name without a file is in `unit/test_websearch_domain.py` or `unit/test_websearch_adapters.py`. Those marked "panel" are in `apps/web/src/features/websearch/web-search-panel.test.tsx`.

| Case | What happens | Test |
|---|---|---|
| A query of spaces or control characters, or of which nothing can be seen (a lone joiner or accent) | Refused; nothing counts | `unit/test_websearch_domain.py`: `test_one_of_only_spaces_and_control_characters_is_empty_and_refused`, `test_one_of_which_nothing_can_be_seen_is_empty_and_refused` |
| A query too long only before it is normalized | Counted after normalization | `test_its_length_is_counted_after_normalization` |
| Markup, entities, scripts and comments in a title or snippet | Plain text | `test_markup_is_removed_and_entities_are_read`, `test_scripts_styles_and_comments_go_and_what_never_ends_is_text` |
| Invisible or reordering characters, written plainly or as entities | Removed from text (a single joiner or direction mark stays, for the scripts that need it); escaped in an address | `test_nothing_invisible_is_left_in_a_result_and_in_an_address_it_is_escaped`, `test_a_run_of_joiners_is_one_however_it_is_written` |
| The largest inputs: one character repeated, a mark that never ends, combining marks | The work grows no faster than the text | `TestTheLargestInputs`, `test_a_tag_that_holds_only_space_is_read_in_one_pass` |
| A hidden element, a tag or an entity cut off by the length limit | What it would have hidden or split goes, and the text ends in "…": it is only the start of the value | `test_a_hidden_element_that_ends_past_the_cut_is_dropped`, `test_a_tag_that_the_cut_splits_is_dropped`, `test_a_value_read_only_in_part_ends_in_an_ellipsis_and_keeps_nothing_the_cut_split` |
| Somebody types on while a search is under way | The results arrive and the keyboard stays in the box | panel: "leaves the keyboard in the box" |
| No address, or a `javascript:`, `data:` or credential-bearing one | The result is dropped; the page links only `http(s)` | `test_anything_else_is_dropped`; panel: "makes no link of the address" |
| An address written another way (capitals, a default port, `..`, a space) | Kept in the one ASCII form of `app/kernel/web_address.py`; a name in another script shows as `xn--` | `test_an_http_address_with_a_host_is_kept_in_its_one_form`, `test_a_space_in_a_path_or_a_query_is_escaped` |
| The same page twice, with tracking parameters or a fragment | Shown once | `test_duplicates_are_found_without_fragment_and_tracking_parameters` |
| No title, or one of which nothing can be seen (only joiners, marks or blanks) | The site's name; such a snippet is empty | `test_a_page_without_a_title_is_named_after_its_site`, `test_text_of_which_nothing_can_be_seen_is_empty` |
| Dates in each provider's form, and nonsense | Read as UTC, or no date | `test_the_providers_forms_are_read_as_utc`, `test_no_date_a_provider_sends_raises` |
| A host spelled another way (capitals, a final dot, another script) | The filters and duplicates see the name a browser opens | `TestOneSpellingOfAHost`, `TestHostsAsABrowserReadsThem` |
| A query of more than 75 words, which Brave does not take | Its first 75 are searched | `unit/test_websearch_adapters.py`: `test_it_sends_the_first_75_words` |
| A Brave plan that does not cover the call (`400 OPTION_NOT_IN_PLAN`) | `503 NOT_CONFIGURED`, logged for the operator, not blamed on the query | `TestBrave`: `test_what_each_answer_means` |
| A domain filter the provider lacks | Brave is asked with its `site:` operators, and what it returns is filtered here all the same; fewer results may remain | `unit/test_websearch_adapters.py`: `test_it_asks_for_the_most_results_when_the_domains_are_filtered_here`, `test_the_domains_are_asked_for_in_braves_operators_too`, `test_the_words_come_first_and_the_domains_as_far_as_q_has_room`, `test_the_users_words_do_not_take_the_operators_as_theirs`, `test_no_word_of_the_user_widens_what_the_caller_restricted` |
| Nothing found | An empty list, and the page says so | `test_nothing_in_gives_nothing_out`, `test_a_search_that_found_nothing_is_empty`; panel: "says so when nothing was found" |
| A `200` that is not a search's answer, such as an error, or a list none of whose items has an address | `503 DEPENDENCY_UNAVAILABLE`, never "nothing found" | `test_an_answer_of_another_shape_is_an_outage`, `test_an_answer_that_is_not_a_search_is_an_outage`, `test_a_list_whose_items_have_no_address_is_an_outage` |
| The provider's plan is used up | `429 BUDGET_EXCEEDED`, not an outage | `TestTavily`, `TestBrave`, `TestExa` |
| One person searching all day | They stop at their own number for the day, and the others go on | `integration/test_websearch_routes.py`: `test_a_persons_day_is_their_own_and_comes_back_with_the_next_one` |
| Everyone's searches of the day used up | `429 BUDGET_EXCEEDED`, and one warning in the log | `integration/test_websearch_routes.py`: `test_everyones_used_up_day_is_said_in_the_log_once_a_day` |
| A limit reached, or no free place | The provider is not called | `unit/test_websearch_service.py`: `test_past_a_limit_nothing_is_called`; `integration/test_websearch_routes.py`: `test_a_search_with_no_free_place_is_refused_and_uses_no_quota` |
| A compressed, huge or redirected answer | Refused without being unpacked or followed | `test_a_compressed_answer_is_refused_without_being_read`, `test_an_answer_too_large_is_not_read_whole`, `test_a_redirect_is_not_followed` |
| The key or the query in a log or an error | Never; every provider gets the query in a request's body, not in its address | `test_neither_the_key_nor_the_query_reaches_a_log_or_an_error`, `test_what_is_sent` |
| The provider is down | Only searches fail; readiness does not ask it | `integration/test_websearch_routes.py`: `test_a_provider_that_is_down_does_not_fail_readiness` |
| A query the page or the server refuses, after a search | The last results stay, and they are not announced again | panel: "announces only what the latest submit found" |
| A search fails on the page | The last results and what you typed stay | panel: "keeps the last results, and the new query, when a search fails" |
| A model writes an address into its query | The tool gives nothing of the query back | `integration/test_websearch_model_tools.py`: `test_the_tool_gives_back_nothing_of_the_query` | <!-- pack:assistant -->
| Results longer than one result of the assistant's tool | The first ones that fit 18,000 characters as JSON are given, none of them cut, and `left_out` counts the others | `integration/test_websearch_model_tools.py`: `test_what_the_tool_returns_is_never_more_than_the_assistant_keeps` | <!-- pack:assistant -->

## Extend it

- **Another provider:** a class in `adapters/` that extends `HttpSearchEngine` (a `name`; a constructor that takes `api_key` and `timeout_seconds`, as `module.py` passes them, and gives the base class the address and the headers; its `search`; and `final_error` or `wait_hint` where it says more than a status), a value in `SearchProviderName`, an entry in `_ADAPTERS` in `module.py`, and its cases in `test_websearch_adapters.py`. Put the facts it relies on, and the date, in its docstring.
- **A filter on the page:** `freshness` and the domain lists are already in the API; add the fields to the form and to the `api.webSearch` call.
- **Another limit:** a setting in `settings.py` with its line in `.env.example`, passed to `WebSearchService` in `module.py`, and the check in `service.py` before the provider is called.
- **Another tool for the assistant**, such as one that searches a single site: `tools.py`. <!-- pack:assistant -->

## Limits and cost

Each search is one call to the provider, and a retry after a failure may be charged too. The defaults allow one user 10 a minute and 200 a day, everyone 1,000 a day, and 4 at once per API instance; past them a caller gets `429`. The day's count is a window of the clock in PostgreSQL, so it holds across instances. Set a spending limit at the provider too: the application's limits bound its own calls only.

### What the providers' terms say about keeping results

As read on 2026-12-22. This is not legal advice: read the terms themselves, which set other limits too, before real users search.

- **Brave** ([terms of service](https://api-dashboard.search.brave.com/documentation/resources/terms-of-service/index.html.md), last updated 2026-09-01): no storing, caching or database of search results beyond the transient storage that operating needs. You must bind your own end users to the same limits.
- **Exa** ([terms of service](https://exa.ai/assets/Exa_Labs_Terms_of_Service.pdf), §4.2(a)): no copying, storing or distributing of what the service gives, beyond a browser's temporary files for display, without written permission.
- **Tavily** ([help article](https://help.tavily.com/articles/1612400809), [terms](https://www.tavily.com/terms)): results may be stored; what a page holds stays its publisher's.

Exa (§1.2(c) of its terms) and Tavily also take a perpetual licence to what you send them, the queries: say so in your app's privacy notice.

The pack's search keeps no result. Code of your own that stores one needs Tavily, or the provider's permission.
The assistant is such code: it keeps what its tools returned in the conversation. <!-- pack:assistant -->

## What it does not do

It does not open or read the pages it finds. It searches web pages only (no images or news), returns one list without further pages, keeps no history and no cache, writes no answer from the results, and the page offers no freshness or domain filters. It sends no country, language or adult-content setting, so each provider's default applies: Brave searches as for the US in English, filters adult content moderately and corrects the query's spelling; Tavily and Exa filter no adult content.

## Evidence

`mocked` and `local`: the adapters against stub servers on the loopback address and a stub transport, the limits against local PostgreSQL, the page with its test tools and axe. **No provider has been called** (`NOT RUN`): what the adapters take from the providers' documentation is listed in [limitations](../limitations.md).

```bash
cd apps/api && uv run pytest --require-db -q tests/unit/test_websearch_domain.py tests/unit/test_websearch_adapters.py \
  tests/unit/test_websearch_service.py tests/unit/test_websearch_settings.py tests/integration/test_websearch_routes.py
cd ../.. && pnpm --filter web exec vitest run src/features/websearch
```

The tool's tests: `uv run pytest --require-db -q tests/integration/test_websearch_model_tools.py`, in `apps/api`. <!-- pack:assistant -->
