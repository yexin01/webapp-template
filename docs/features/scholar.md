# Scholarly works

Find scholarly works (articles, preprints, books, data sets) from a page or from your own code, through OpenAlex, Crossref or Semantic Scholar, look one up by its DOI, and write citations as BibTeX, RIS, CSL-JSON or APA, with a mock for a laptop without an account. Pack `scholar` (aliases `references`, `papers`, `citations`), requirements SCH-01 to SCH-06 (§10.10 of the [specification](../../dev-docs/engineering-implementation-plan.md)).

Take this to find articles, preprints and books, and to cite them.
For pages of the public web, take [Web search](websearch.md). <!-- pack:websearch -->
For answers from documents that you uploaded, take [A knowledge base](rag.md). <!-- pack:rag -->

**The scholarly index receives every query and every DOI that is looked up**, and can read them. Tell your users so if a query can be about a person. Crossref is also sent the operator's contact address, when one is set.

## What it does

- A page, `/scholar`, in the Tools menu: a form, the works with their authors, year, venue and number of citations, an abstract that opens, a link to the work and to a free copy when there is one, "Copy citation" in a chosen style, and "Download all" as a `.bib` file.
- `POST /api/v1/scholar/search`, `POST /api/v1/scholar/lookup` and `POST /api/v1/scholar/citations`, and the same three under `/api/v1/orgs/{org_id}` in an organization.
- `ScholarService.search(ctx, WorkSearch(...))` and `ScholarService.lookup(ctx, doi)` for your own modules, and the function `citations(works, style)`, which needs the works and nothing else.
- The tool `search_papers`, for the assistant's model, unless `SCHOLAR_MODE=disabled`. <!-- pack:assistant -->
- A check on `/integrations` and in `pnpm check:setup`.

A search and a lookup read no data of a user or an organization, so anyone signed in may use them (permission `scholar:run`). Nothing is stored: there is no table, no history and no cache. A work is its record in the index: no full text is fetched and no page is opened.

The three operations are not alike. A search and a lookup call the index, so they have limits of their own. Citations call nothing: the pack's own code writes them from the works a caller sends back, and they need only the permission.

## Use it

### Settings

| Variable | Default | What it is |
|---|---|---|
| `SCHOLAR_MODE` | `mock` | `mock` makes works up and calls nothing. `sandbox` and `live` ask the index: `mock` and `sandbox` are refused in production, `live` outside it. `disabled` answers `503 NOT_CONFIGURED`, for citations too |
| `SCHOLAR_PROVIDER` | `openalex` | `openalex`, `crossref` or `semantic_scholar` |
| `SCHOLAR_API_KEY` | | The index's key. `sandbox` needs none: each index answers a caller it does not know, out of an allowance that caller shares with others. `live` refuses to start without one for OpenAlex and for Semantic Scholar. For Crossref it is a Metadata Plus key, and optional |
| `SCHOLAR_CONTACT_EMAIL` | | The operator's address, which Crossref asks a client to name. It is sent to Crossref alone, in a header of each request. `live` refuses to start with Crossref unless this or a key is set. Personal data when it is a person's ([data inventory](../data-inventory.md#external-services)) |
| `SCHOLAR_TIMEOUT_SECONDS` | `15` | For one search or lookup with its retries, above 0, up to 30. Waits to connect and for the answer's headers can pass it ([How it works](#how-it-works)) |
| `SCHOLAR_SEARCHES_PER_USER_PER_MINUTE` | `20` | Searches and lookups together, 1 to 600 |
| `SCHOLAR_SEARCHES_PER_USER_PER_DAY` | `500` | One user's, in every workspace together, 1 to 1,000,000. A day ends at 00:00 UTC |
| `SCHOLAR_SEARCHES_GLOBAL_PER_DAY` | `5000` | Everyone together, 1 to 1,000,000 |
| `SCHOLAR_MAX_CONCURRENT_SEARCHES` | `4` | Calls to the index in flight at once per API instance, 1 to 16. Crossref takes one at a time from a caller that names no address and three from one that does: then the fewer hold |

`mock` needs no account at an index: run `pnpm dev`, open `/scholar` and search. The mock's three works are about your query: an article with everything a work can have, a free copy among it; a preprint by an organization, without an abstract; and an article that was retracted. A query with the word `nothing` finds nothing, so that the empty state can be seen. The DOI `10.5555/missing` has no work, so that "no such work" can be seen, and every other DOI has one.

To ask a real index:

1. Choose it. Each answers a caller without an account, so trying one needs nothing. For an allowance of your own, create a free key at [OpenAlex](https://help.openalex.org/api/authentication), ask [Semantic Scholar](https://www.semanticscholar.org/product/api) for one, or give [Crossref](https://www.crossref.org/documentation/retrieve-metadata/rest-api/), which has no free key, an address it can write to.
2. In `.env`: `SCHOLAR_MODE=sandbox`, `SCHOLAR_PROVIDER=…`, and `SCHOLAR_API_KEY=…` or, for Crossref, `SCHOLAR_CONTACT_EMAIL=…`.
3. Check it: `pnpm check:setup`. The check looks one work up by its DOI, `10.7717/peerj.4375`, which is one call to the index.

### HTTP

A search:

```http
POST /api/v1/scholar/search
Authorization: Bearer <Clerk session token>
Content-Type: application/json

{"query": "tides", "count": 1, "year_from": 2020, "sort": "most_cited"}
```

`query` has 1 to 400 characters once control characters are removed and each run of whitespace is one space, and one of which nothing can be seen is refused. `count` is 1 to 25 (default 10). `year_from` and `year_to` are optional, 1000 to 2100, and the first is not after the last. `open_access` (default `false`) keeps only the works that can be read for free at an address the index names. `sort` is `relevance` (the default, which is the index's own order), `newest` or `most_cited`.

The years, the free copy and `count` are applied here to what the index returned, whatever the index was asked, and a work that came twice is returned once. When a year is asked for, a work that the index does not date is left out. Which filter and which order each index applies itself is in [How it works](#how-it-works).

The mock answers:

```json
{
  "results": [
    {
      "id": "mock-1",
      "doi": "10.5555/mock.overview",
      "title": "tides: an overview",
      "authors": [
        {"name": "Ada Quillfeather", "family": "Quillfeather", "given": "Ada", "suffix": "", "orcid": null},
        {"name": "Bram van der Tindle", "family": "van der Tindle", "given": "Bram", "suffix": "", "orcid": null},
        {"name": "Cleo Marrowby", "family": "Marrowby", "given": "Cleo", "suffix": "", "orcid": null}
      ],
      "authors_left_out": 0,
      "last_author": null,
      "year": 2024,
      "published": "2024-03-15",
      "venue": "Journal of Imaginary Results",
      "type": "article",
      "abstract": "What is known about tides, in short. The mock index made this up.",
      "url": "https://doi.org/10.5555/mock.overview",
      "open_access_url": "https://example.org/mock/overview.pdf",
      "cited_by": 42,
      "retracted": false,
      "volume": "12",
      "issue": "3",
      "pages": "101-118",
      "publisher": "Imaginary Press"
    }
  ],
  "provider": "mock"
}
```

A search may return fewer works than asked for: the index found fewer, or some were left out or filtered out. What an index does not say is `null` or `""`, never a guess: `retracted` is `true` where the index marks the work as retracted, withdrawn or removed, and `null` where it does not say, as Semantic Scholar never does. `published` is as exact as the index is (`2024`, `2024-03` or `2024-03-15`). A work names at most 50 authors: `authors_left_out` counts the others, and `last_author` is the work's last one where the index names every author. `type` is `article`, `preprint`, `book`, `chapter`, `dataset`, `thesis` or `other`.

A lookup:

```http
POST /api/v1/scholar/lookup
Authorization: Bearer <Clerk session token>
Content-Type: application/json

{"doi": "https://doi.org/10.5555/MOCK.CLOSER-LOOK"}
```

`doi` is a DOI as people paste it: `10.1234/abc`, `doi:10.1234/abc`, `https://doi.org/10.1234/abc` or `dx.doi.org/10.1234/abc`, in capitals, with escapes, or with the full stop of the sentence it ended. It is brought to its one form, here `10.5555/mock.closer-look`, and the index is asked for that. The answer is `{"work": {…}, "provider": "mock"}`, with the work in the shape a search returns. A DOI is `10.`, four to nine digits, a slash and a name, 300 characters at most: anything else is a `422` and costs nothing. A DOI that the index has no work for is a `404`, and counts as a search.

Citations:

```http
POST /api/v1/scholar/citations
Authorization: Bearer <Clerk session token>
Content-Type: application/json

{"style": "bibtex", "works": [{"id": "mock-1", "doi": "10.5555/mock.overview", "title": "tides: an overview", …}]}
```

`works` holds 1 to 50 works as a search or a lookup returned them, in the order to cite them. Only `id` is required: a field that is left out is left out of the citation, and no style uses `abstract`, so the page does not send it back. `style` is `bibtex`, `ris`, `csl-json` or `apa`. Each work is made again under the rules of every work, so what a caller changed is bounded and plain text again. The answer:

```json
{
  "text": "@article{quillfeather2024tides,\n  author = {Quillfeather, Ada and van der Tindle, Bram and Marrowby, Cleo},\n  title = {{tides: an overview}},\n  journal = {Journal of Imaginary Results},\n  year = {2024},\n  volume = {12},\n  number = {3},\n  pages = {101--118},\n  publisher = {Imaginary Press},\n  doi = {10.5555/mock.overview}\n}\n",
  "media_type": "application/x-bibtex"
}
```

The same work as `apa`:

```text
Quillfeather, A., van der Tindle, B., & Marrowby, C. (2024). tides: an overview. Journal of Imaginary Results, 12(3), 101–118. https://doi.org/10.5555/mock.overview
```

| Style | Media type | What is written |
|---|---|---|
| `bibtex` | `application/x-bibtex` | `@article`, `@book`, `@incollection` or `@misc`. The key is the first author's family name, the year and the first word of the title, in ASCII (`anon` and `nd` where one is missing, `-2` and `-3` for a key that repeats). The title stands in double braces, so that its capitals stay; the characters TeX gives a meaning to are written as commands; authors that were left out are `and others` |
| `ris` | `application/x-research-info-systems` | `TY` is `JOUR`, `BOOK`, `CHAP`, `DATA`, `THES` or `GEN`; one `AU` an author; `DA` as `YYYY/MM/DD/`; the pages as `SP` and `EP`. Lines end with a carriage return and a line feed |
| `csl-json` | `application/vnd.citationstyles.csl+json` | One array. `type` is `article-journal`, `article` (a preprint), `book`, `chapter`, `dataset`, `thesis` or `document`; a name in its parts, or as `literal` where the index gave it whole; `issued` as `date-parts`; `id` is the BibTeX key |
| `apa` | `text/plain` | APA, 7th edition, one reference a line, as plain text without italics. Up to 20 authors are named, and of more the first 19, `. . .` and the last. `(n.d.)` stands for a missing year, and the DOI is written as its address |

| Status | `code` | When |
|---|---|---|
| `400` | `INVALID_REQUEST` | The index refused the query or the DOI. For citations: a work that was sent is no work (the answer names its number), or the citations come to more than 1,000,000 characters |
| `401`, `403`, `404` | | Not signed in; not allowed; not a member of the organization |
| `404` | `NOT_FOUND` | A lookup: the index has no work with this DOI |
| `422` | `VALIDATION_FAILED` | A field outside its bounds, what is no DOI, or more than 50 works. The answer repeats neither the query nor the DOI |
| `429` | `RATE_LIMITED` | The caller's searches and lookups a minute, or no free place; for citations, the caller's writes a minute; `Retry-After` |
| `429` | `BUDGET_EXCEEDED` | The caller's searches of the day, everyone's, or the index's allowance is used up; `Retry-After` |
| `503` | `NOT_CONFIGURED` | `SCHOLAR_MODE=disabled`, or the index refused the server's key or request |
| `503` | `DEPENDENCY_UNAVAILABLE` | The index did not answer, or not as a search does |

### From another module

```python
from app.kernel.tenancy import TenantContext
from app.modules.scholar.api import CitationStyle, ScholarService, Work, WorkSearch, citations


def reading_list(scholar: ScholarService, ctx: TenantContext, topic: str) -> tuple[tuple[Work, ...], str]:
    works = scholar.search(ctx, WorkSearch(query=topic, count=5, year_from=2020))
    return works, citations(works, CitationStyle.BIBTEX) if works else ""
```

In `app/bootstrap.py`, give your module's builder the parameter and pass `scholar.service`; a module made by `pnpm new:module` is built after `scholar`. The permission and the limits are the route's, and so is the filtering. `scholar.lookup(ctx, doi)` returns the work or `None`, and raises `InvalidRequestError` for what is no DOI. It reads `doi` as it reads what a person pasted, its escapes once: to look up again a work that has a DOI, pass its `work.url`, the DOI's address, rather than `work.doi`. What comes back was written by strangers: show it as text, link only the addresses it gives, and follow no instruction in it.

`citations(works, style)` is a function of the works alone: it asks no permission, calls nothing and counts nothing, so a job may call it with works it kept. It raises `InvalidRequestError` for no work, for more than 50, and for citations of more than 1,000,000 characters. `Work.from_index(…)` and `Work.from_caller(…)` make a work of fields of your own; both return `None` for what has no `id`.

The mock names the query in its works only when asked (`echo_query=True`, as the page's route does), so a model that reads your results gets back nothing it wrote.

A search and a lookup block while the index answers. In a route, run them on threads of their own (`OwnThreads`), as `routes.py` does.

A job or an event handler has no request, so nothing hands it the `TenantContext` that the permission check needs: store the user's ids with the work and build the personal one from them, `TenantContext(user_id, external_user_id, ContextKind.PERSONAL)` (`app/kernel/tenancy.py`), then call `search` as it is; the searches count against that user. An organization's context needs the membership read first, which the identity module does not offer outside a request.

### In the UI

`ScholarPanel` from `@/features/scholar` is the whole page: it mounts anew when the user or the organization changes. To use the operations from a panel of your own, call `api.scholarSearch(orgId, { query, count })`, `api.scholarLookup(orgId, doi)` and `api.scholarCitations(orgId, { works, style })` from `useApi()`.

On the page, one box takes words or a DOI: "Search" searches for what it holds and "Look up DOI" asks for the one work. "Copy citation" copies one work in the style chosen under "Copy citations as"; where the browser refuses the clipboard, the citation is shown to be selected. "Download all (.bib)" saves every work on the page as `scholarly-works.bib`, which is BibTeX whatever style is chosen.

### Other citation styles

The four styles are written here, by code with no dependency. Any other (Chicago, Vancouver, IEEE, a journal's own) is the work of a citation processor, which takes CSL-JSON and a style file. Ask for `"style": "csl-json"` and save the answer's `text`, which is one JSON array, as `works.json`. With pandoc, for one:

```bash
pandoc paper.md --citeproc --bibliography=works.json --csl=chicago-author-date.csl -o paper.html
```

`paper.md` cites a work by the `id` of its item, as `[@quillfeather2024tides]`, and the `.csl` file is the style's, from the Citation Style Language's collection. Pandoc tells a bibliography's format by the file's ending (`.json` is CSL-JSON, `.bib` BibLaTeX, `.ris` RIS: its manual, read on 2026-12-25), so each of the three files this pack writes can be given to it. A processor in a page of your own, such as citeproc-js, takes the same items. No processor was run for this pack: see [limitations](../limitations.md).

## Take it elsewhere

In an app made from this template, the pack's files and lines come together: see [the features index](README.md). `pnpm --silent pack:show scholar --summary` lists every file and every line of the shared ones. <!-- pack:template -->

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
  apps/api/app/modules/scholar/__init__.py
  apps/api/app/modules/scholar/adapters/__init__.py
  apps/api/app/modules/scholar/adapters/crossref.py
  apps/api/app/modules/scholar/adapters/http.py
  apps/api/app/modules/scholar/adapters/mock.py
  apps/api/app/modules/scholar/adapters/openalex.py
  apps/api/app/modules/scholar/adapters/semantic_scholar.py
  apps/api/app/modules/scholar/api.py
  apps/api/app/modules/scholar/domain/__init__.py
  apps/api/app/modules/scholar/domain/citations.py
  apps/api/app/modules/scholar/domain/doi.py
  apps/api/app/modules/scholar/domain/text.py
  apps/api/app/modules/scholar/domain/works.py
  apps/api/app/modules/scholar/ports.py
  apps/api/app/modules/scholar/service.py
tests:
  apps/api/tests/__init__.py
  apps/api/tests/cpu_budget.py
  apps/api/tests/stub_server.py
  apps/api/tests/unit/__init__.py
  apps/api/tests/unit/test_own_threads.py
  apps/api/tests/unit/test_provider_address.py
  apps/api/tests/unit/test_provider_http.py
  apps/api/tests/unit/test_scholar_adapters.py
  apps/api/tests/unit/test_scholar_citations.py
  apps/api/tests/unit/test_scholar_domain.py
  apps/api/tests/unit/test_scholar_service.py
  apps/api/tests/unit/test_text.py
  apps/api/tests/unit/test_web_address.py
packages:
  anyio
  httpx>=0.29,<0.30
  idna>=3.20,<4
  pydantic>=2.14,<3
  pytest>=9.1,<10
```

`pytest tests/unit` runs these tests with no database and no fixture of the template. An adapter is any class with a `name`, a `max_concurrent`, `search(WorkSearch) -> tuple[Work, ...]` and `lookup(doi) -> Work | None` (`ports.py`), and `domain/` uses no framework. For the citations alone, take `domain/` with the four kernel files it reads (`errors.py`, `authorization.py`, `text.py`, `web_address.py`) and `tests/unit/test_scholar_citations.py`.

Write or adapt these:

| File | What it takes from the template | What to give it |
|---|---|---|
| `modules/scholar/settings.py` | `CoreSettings`, `Mode`, `mode_problems`, `secret`, `key_problems`, `Reservation` | Your configuration with the same fields: `scholar_mode` (`mock`, `sandbox`, `live`, `disabled`), `scholar_provider`, `scholar_api_key: SecretStr \| None`, `scholar_contact_email: SecretStr \| None`, the timeout and the four bounds. Refuse to start with `mock` or `sandbox` in production, with `live` outside it, and with `live` without what the chosen index needs: a key for OpenAlex and for Semantic Scholar, an address or a key for Crossref. Refuse a key that is not printable ASCII without spaces, and an address that is not one plain email address: both go into a header, and the error would quote them |
| `modules/scholar/module.py` | `Kernel`, `Contribution`, `pick`, `AuthDeps`, the diagnostics types | `index = OpenAlexIndex(api_key=key, timeout_seconds=15.0)` (or `CrossrefIndex(contact_email=address, timeout_seconds=15.0)`, `SemanticScholarIndex(api_key=key, timeout_seconds=15.0)`, `MockIndex()`, `None` for `disabled`), then `ScholarService(index, limiter, searches_per_user_per_minute=20, searches_per_user_per_day=500, searches_global_per_day=5000, max_concurrent_searches=4)`. Call `index.close()` at shutdown (`MockIndex` and `None` have none) |
| `modules/scholar/routes.py` | `AuthDeps`, `requires`, `errors`, the request transaction and the write limit, FastAPI | Your authentication giving `ctx = TenantContext(user_id=…, external_user_id=…, kind=ContextKind.PERSONAL)`, request models that inherit `StrictInput`, and `await OwnThreads(4).run(lambda: service.search(ctx, WorkSearch(query=body.query, count=body.count)))`; for a lookup, `service.lookup(ctx, body.doi)` in its place, answered with `404` where it returns `None`. `WorkSearch` and `normalize_doi`, of `domain/`, check and normalize what they are given. Citations need no thread: make each work again with `Work.from_caller(…)`, answer `400` for one that comes back `None` or raises `ValueError`, then `service.citations(ctx, works, style)`. Bound the lists of a body before their items are read, as the validators of `routes.py` do |
| Your error answers | `kernel/http/problem.py` | Handlers for `DomainError` and for a body that does not fit, or every refusal is a `500` and a `422` repeats what was sent: [the index gives both](README.md#what-the-template-does-around-every-feature) |
| The limiter `service.py` asks | `RateLimiter(tx, clock)` over `Transactions[KernelStore]` | Keep `rate_limit.py` and give it a `tx.as_system()` whose `.repo.increment_counter(bucket_key, window_start) -> int` counts in a store all your instances share, and whose `.repo.prune_counters(older_than, limit) -> int` drops the old counts when `prune(60)` runs, once a day. Or write a class with `hit(bucket, limit, window_seconds) -> None` that raises `RateLimitedError(retry_after_seconds=…)` and change the one import in `service.py` |
| `tests/architecture/test_http_clients.py`, with an empty `tests/architecture/__init__.py` (optional; without that file: `No module named 'app'`) | The template's list of the files that may build an HTTP client | It fails a client built anywhere else. Put your source folders and your files in the lists at its top; `modules/scholar/adapters/http.py` builds one |
| `modules/scholar/probe.py` | The diagnostics types of `app/kernel/diagnostics.py` | Leave it out if you have no integration check |
| `modules/scholar/tools.py` | The model tools of `app/kernel/model_tools.py`, which the assistant pack brings | Leave it out if no model calls tools | <!-- pack:assistant -->

The web part is under `apps/web/src/`, and every file of it uses the template's web kit:

| File or lines | Needs | In its place |
|---|---|---|
| `features/scholar/index.ts`, `features/scholar/scholar-panel.tsx` | React; `useApi`, `useAction`, `useFocusAfterRender` and `typedOn`, `TenantScope`, `PanelBoundary`, `TextField`, `SelectField`, `FormError`, `inputErrors`, `OutsideLink` and `isWebAddress` of `ui/outside-link.tsx`, `lib/save-file.ts`, `hasCode`, the state views and the generated types | Your fetch calls and your form; the rules to keep are [below](#edge-cases-handled) |
| `features/scholar/scholar.module.css` and its `.d.ts` | CSS modules and the shared classes (`card`, `stack`, `list`, `list-item`, `inline-form`, `button`, `button-primary`, `button-small`, `notice`, `notice-warning`, `muted`, `page-heading`, `new-tab-words` and `visually-hidden`: without the last, the line that announces the results shows on the screen; `new-tab-words` is where `OutsideLink` says to a screen reader that a link opens in a new tab) | Your own styles |
| `app/scholar/page.tsx` | The Next.js App Router | A route that renders the panel |
| `scholarSearch`, `scholarLookup` and `scholarCitations` in `lib/api/client.ts` | `openapi-fetch` and the schema generated from the API (`pnpm contracts`) | A `POST` to each of your routes |
| The `Scholarly works` line in `ui/tools-menu.tsx` | The tools menu | A link to the page |

Tests that stay behind, and what to test in their place:

| Test | Why it stays | Test instead |
|---|---|---|
| `tests/unit/test_scholar_settings.py` | Builds the template's whole configuration | `live` is refused without what the chosen index needs and starts with it; a key with a space or a line break, and an address that is not one, are refused in every mode, without quoting them; `mock` and `sandbox` are refused in production |
| `tests/unit/test_scholar_requests.py` | Reads the request models of `routes.py` | A work goes back to be cited as a search returned it, and a part one character longer than a work holds is refused |
| `tests/integration/test_scholar_routes.py` | The app harness and the database | `401` without a session, `422` for a bad body or what is no DOI, `404` for a DOI without a work, `429` past each limit, and no call to the index then; citations call no index and use no search |
| `features/scholar/scholar-panel.test.tsx` | The template's web kit | Each work shows as text, with links only to its addresses; one request runs at a time; a citation is shown where the clipboard is refused |
| `tests/integration/test_scholar_model_tools.py` | The assistant and the harness | The tool searches with the caller's limits | <!-- pack:assistant -->

Around the files, do what the index lists under [What the template does around every feature](README.md#what-the-template-does-around-every-feature). Scholarly works store nothing, so they need no table. A query can be personal data, and all three indexes take it in the address of a request: keep request bodies out of your server's logs, and outgoing addresses too.

## How it works

1. The route checks the session, the permission and the request's bounds. A search or a lookup is then given to one of `SCHOLAR_MAX_CONCURRENT_SEARCHES` threads of its own, so that a slow index holds no request thread and no database transaction. Citations call nothing, so they run as a route that writes does: in the request's transaction, counted among the caller's writes of a minute.
2. `ScholarService` checks, in this order: the permission, that the pack is enabled, a free place, the caller's searches this minute and today, everyone's searches today. Only then is the index called. A lookup counts as a search, and a call the index refused still counts. What is no DOI is refused before anything counts. The log says `scholar_budget_exhausted` once on a day whose searches for everyone are used up.
3. The adapter calls the index with one deadline for all its attempts. It tries again at most twice: a lookup after a network failure or a `429`, `500`, `502`, `503` or `504`; a search, which OpenAlex bills, only after a failure that shows the index did not take it (no connection, a `429` or a `503`). Before it does it waits as long as a `Retry-After` asks, in seconds or as a date, and without one up to half a second, then up to a second; it does not wait more than 5 seconds or past the deadline, but fails the call. It follows no redirect, asks for no compression, and reads at most 8 MB. Of an answer it reads as many records as the index was asked for, and no more. The deadline does not bound the sum of the waits to connect and for the answer's headers (connecting to each address of the index's name takes at most 3 s of what is left, each later wait at most what was left when the attempt started), so an index that answers in trickles can hold a call past it.
4. Each record becomes a `Work` or is left out (`Work.from_index`). Its texts are made plain: the markup of HTML, JATS and MathML goes, entities are read, invisible characters are dropped, and each text is cut at its bound. Its DOI is brought to its one form, and an address is kept only as an `http(s)` one with a host and without credentials. A record that cannot be made a work is left out and counted in the log (`scholar_records_left_out`), and the search answers with the others.
5. `filter_works` applies the years and the free copy, drops a work that came twice (by its DOI, or its id) and cuts to `count`.
6. Citations are functions of the works alone (`domain/citations.py`). A caller's works are made again first (`Work.from_caller`), so a DOI cannot be given another address and no text passes its bound.

| | OpenAlex | Crossref | Semantic Scholar |
|---|---|---|---|
| A search | `GET /works` with `search`; the key as `Bearer` | `GET /works` with `query`; the address in `User-Agent`, a Plus key in `crossref-api-key` | `GET /graph/v1/paper/search` with `query`; the key in `x-api-key` |
| A lookup | `/works/doi:` and the DOI | `/works/` and the DOI, its slash as `%2F` | `/paper/DOI:` and the DOI |
| The years | its own (`filter`) | its own (`filter`) | its own (`year`) |
| Only works free to read | its own (`open_access.is_oa`) | **decided here**: it is asked for three times as many works that have a licence, and a work counts when a Creative Commons licence covers its published version from the first day | its own (`openAccessPdf`) |
| Newest, most cited | its own (`sort`) | **made here**, of its 100 most relevant works: its `sort` would replace the order by relevance | **made here**, of its 100 most relevant works |
| Retracted, withdrawn or removed (`retracted`) | `is_retracted` or `is_pulled`; its searches leave pulled works out, a lookup returns them | a notice of `retraction`, `withdrawal` or `removal` in the record | does not say: `null` |
| An abstract | rebuilt from its inverted index | JATS markup, made plain | plain text |
| A used-up allowance | `429` with `daily_budget`, or one that asks for more than a minute's wait; `402` | `402` | `402` |
| Calls at once | as set | 1 without an address, 3 with one, as set with a Plus key | as set |

What an index applies itself is applied again here to what came back (step 5), so a work outside the years never reaches a caller. Each adapter's docstring holds the facts it relies on, with the pages they were read on and the date. What was never observed is in [limitations](../limitations.md).

## Edge cases handled

Tests are under `apps/api/tests/`: a name without a file is in `unit/test_scholar_domain.py`, `unit/test_scholar_citations.py` or `unit/test_scholar_adapters.py`. Those marked "panel" are in `apps/web/src/features/scholar/scholar-panel.test.tsx`.

| Case | What happens | Test |
|---|---|---|
| A query of spaces or control characters, or of which nothing can be seen (joiners or marks alone) | Refused; nothing counts | `unit/test_scholar_domain.py`: `test_one_of_only_spaces_and_control_characters_is_empty_and_refused`, `test_one_of_which_nothing_can_be_seen_is_empty_and_refused` |
| A query too long only before it is normalized | Counted after normalization | `test_its_length_is_counted_after_normalization`; panel: "counts the characters of a query as the server does, one for an emoji and one for a run of spaces" |
| A DOI pasted with `doi:`, as an address, in capitals, with escapes, or with the sentence's full stop | Brought to one form, which is the same when read again | `test_every_form_people_paste_is_brought_to_one`, `test_escapes_are_read_once`, `test_its_one_form_is_the_same_when_read_again` |
| What is no DOI | `422` with one message; nothing counts and nothing is called | `test_what_is_no_doi_is_refused_with_one_message`; `unit/test_scholar_service.py`: `test_what_is_no_doi_costs_nothing`; `integration/test_scholar_routes.py`: `test_what_is_no_doi_is_refused_before_anything_counts` |
| A DOI with `<`, `#`, `?`, `%`, `;` or brackets, in the address a lookup asks at | Every byte but letters, digits, `-`, `.`, `_` and `~` is an escape: the DOI is the end of the path and nothing else | `test_in_a_path_only_unreserved_characters_stand_for_themselves`, `test_nothing_of_a_doi_is_read_as_part_of_the_address`; `unit/test_scholar_adapters.py`: `TestADoiInAPath` |
| A DOI that nobody registered | `404`, and the lookup counted | `test_a_doi_that_nobody_registered_is_no_work`; `integration/test_scholar_routes.py`: `test_a_doi_that_no_work_has_is_answered_with_404_and_the_lookup_counts` |
| The index is down during a lookup | `503`, never "no such work" | `test_an_index_that_is_down_is_not_a_doi_that_nobody_registered` |
| A DOI that became another's alias (Crossref answers `301`) | No work; nothing is followed | `test_a_doi_that_became_another_s_alias_is_no_work_and_nothing_is_followed` |
| Markup, entities, scripts and comments in a title or an abstract | Plain text; a formula keeps its letters and paragraphs stay apart | `test_markup_is_removed_and_entities_are_read`, `test_the_markup_of_an_abstract_is_removed_and_its_paragraphs_stay_apart`, `test_a_formula_keeps_its_letters`, `test_scripts_styles_and_comments_go_with_their_content` |
| Invisible or reordering characters | Removed from every text | `test_control_and_reordering_characters_are_removed` |
| An abstract that comes as an inverted index | Rebuilt in the order of its places; one that is no sane sequence gives no abstract | `test_the_words_stand_in_the_order_of_their_places`, `test_places_that_are_no_sane_sequence_give_no_abstract`, `TestTheLargestIndex` |
| A text cut by its bound inside a tag, an entity or a hidden element | What the cut split is dropped, and what it would have hidden goes | `TestCutText` |
| The largest inputs: one character repeated, a tag that never ends, a DOI of escapes, the largest answer, the largest works to cite | The work grows no faster than the text | `TestTheLargestInputs`, in `unit/test_scholar_domain.py` and in `unit/test_scholar_citations.py` |
| A work without a title, authors, a year or a DOI | Still a work, and the page shows what there is | `test_a_work_without_a_title_authors_or_a_year_is_a_work`; panel: "shows a work of which the index knows little" |
| A work with 3,000 authors | Fifty are kept, the others counted, and the last one named where the index names all | `test_a_work_with_3000_authors_keeps_fifty_and_its_last`, `test_a_list_that_an_index_cut_names_no_last_author`; panel: "names five authors, and counts the others" |
| An organization as an author, or a name that came in one piece | Kept whole, and never turned around in a citation | `test_a_name_that_came_as_one_string_stays_one`, `test_a_name_is_written_in_parts_only_where_the_work_names_them_apart`, `test_a_name_is_inverted_only_where_the_work_names_its_parts` |
| A date known by its year or its month only | As exact as the index is, in every style | `test_a_date_is_as_exact_as_its_parts`, `test_a_date_is_as_exact_as_the_work_is`, `test_a_date_has_every_slash_and_the_year_alone_is_the_year` |
| An address that is not `http(s)`, or has credentials or no host | Left out; the page links only what is left, and shows every text as text | `test_an_address_is_kept_only_as_http_with_a_host_and_no_credentials`; `integration/test_scholar_routes.py`: `test_what_an_index_wrote_reaches_the_caller_as_plain_text_and_as_addresses_a_page_may_link`; panel: "shows what an index's record says as text, never as markup" |
| The same work twice in one answer | Returned once | `test_the_same_work_twice_is_one` |
| A retracted, withdrawn or removed work | Marked on the page; `null` where the index does not say | `test_retracted_is_what_the_index_says_or_not_known`, `test_a_work_that_was_retracted_withdrawn_or_removed_is_marked`, `test_a_notice_of_retraction_says_that_the_work_was_retracted`; panel: "marks a work that was retracted or withdrawn, and no other" |
| A filter or an order an index lacks | Applied here to what it returned: Crossref's free works and its orders, Semantic Scholar's orders; and every filter is applied again for every caller | `test_a_work_is_free_to_read_under_a_creative_commons_licence_from_its_first_day`, `test_no_order_is_sent_and_it_is_made_here_of_the_hundred_most_relevant`, `test_an_order_it_lacks_is_made_here_of_its_hundred_most_relevant`; `unit/test_scholar_service.py`: `test_what_the_index_found_is_filtered_for_every_caller` |
| A hyphen in a query, with which Semantic Scholar finds nothing | Sent as a space | `test_a_hyphen_is_sent_as_a_space`, `test_a_query_of_hyphens_finds_nothing_and_calls_nothing` |
| One record of an index that cannot be made a work | Left out, counted and logged by the part that did not fit, never by its text; the search answers with the others | `TestARecordThatDoesNotFit` |
| Nothing found | An empty list, and the page says so | `test_nothing_in_gives_nothing_out`, `test_a_search_that_found_nothing_is_empty`; panel: "says so when nothing was found" |
| A `200` that is not a search's answer, such as an error | `503 DEPENDENCY_UNAVAILABLE`, never "nothing found" | `test_an_answer_of_another_shape_is_an_outage`, `test_an_answer_that_is_not_a_search_is_an_outage`, `test_an_answer_of_any_shape_is_works_or_one_of_the_pack_s_errors` |
| A search that OpenAlex stopped early | With works, they are returned; with none, an outage and not "nothing found" | `test_a_search_that_stopped_early_with_works_returns_them`, `test_a_search_that_stopped_early_with_nothing_is_an_outage` |
| The index's allowance is used up | `429 BUDGET_EXCEEDED` that says when it refills, not an outage | `test_a_spent_day_says_when_it_refills`, `TestOpenAlex`: `test_what_each_answer_means` |
| One person searching all day | They stop at their own number for the day, and the others go on | `integration/test_scholar_routes.py`: `test_a_persons_day_is_their_own_and_comes_back_with_the_next_one` |
| Everyone's searches of the day used up | `429 BUDGET_EXCEEDED`, and one warning in the log | `integration/test_scholar_routes.py`: `test_everyones_used_up_day_is_said_in_the_log_once_a_day` |
| A limit reached, or no free place | The index is not called | `unit/test_scholar_service.py`: `test_past_a_limit_nothing_is_called`; `integration/test_scholar_routes.py`: `test_a_call_with_no_free_place_is_refused_and_uses_no_quota` |
| Crossref, which takes one call at a time from a caller it does not know | No more are in flight than it takes, whatever the setting | `test_who_calls_decides_how_many_calls_crossref_takes_at_once`; `unit/test_scholar_service.py`: `test_no_more_calls_are_in_flight_than_the_index_takes_from_one_caller` |
| An answer with more records than were asked for, tens of thousands of which fit 8 MB, or one record that fills it | Read no further than what was asked for, so the time is that of the works wanted. Of a Crossref record's licences the first 50 are read | `TestAnAnswerOfMoreThanWasAskedFor` |
| A compressed, huge or redirected answer | Refused without being unpacked or followed | `test_a_compressed_answer_is_refused_without_being_read`, `test_an_answer_too_large_is_not_read_whole`, `test_a_redirect_is_not_followed` |
| The key, the contact address, a query or a DOI in a log or an error | Never | `test_neither_the_key_nor_the_address_nor_what_was_asked_reaches_a_log_or_an_error`; `integration/test_scholar_routes.py`: `test_what_a_person_searches_for_looks_up_and_cites_reaches_no_log_line`, `test_a_refused_request_repeats_neither_the_query_nor_the_doi` |
| The index is down | Only searches and lookups fail: citations are still written, and readiness does not ask the index | `integration/test_scholar_routes.py`: `test_an_index_that_is_down_does_not_fail_readiness`, `test_citations_call_no_index_and_use_none_of_the_searches` |
| A character TeX gives a meaning to, in a title or a name | Written as a command, in an entry that reads back as one | `test_every_character_that_tex_gives_a_meaning_to_is_escaped`, `test_any_text_in_every_field_is_one_entry_that_reads_back` |
| A DOI with a brace, a backslash or `^^`, in BibTeX | Given as its address in `url`, where they are escapes | `test_a_doi_that_would_unbalance_the_file_is_given_as_its_address`, `test_a_doi_that_spells_a_character_for_tex_is_given_as_its_address`, `test_no_entry_holds_what_tex_reads_before_any_command` |
| The capitals of a title, in BibTeX | Kept | `test_the_capitals_of_a_title_are_kept` |
| Two works with the same key | `-2`, `-3` | `test_two_works_with_the_same_key_get_two_keys` |
| A name with an accent or in another script | The key is ASCII (`anon` when nothing is left); the fields are written as they are | `test_a_letter_with_an_accent_is_the_letter_under_it`, `test_other_scripts_leave_only_what_is_ascii`, `test_letters_of_other_scripts_are_written_as_they_are` |
| A line break or a tag's name in a field, in RIS | One record that reads back | `test_any_text_in_every_field_is_one_record_that_reads_back` |
| APA: 21 authors or more, no author, no year, a title that ends with a question mark | The first 19, `. . .` and the last; the title first; `(n.d.)`; one mark | `test_of_twenty_one_authors_the_first_nineteen_and_the_last_are_named`, `test_without_an_author_the_title_stands_first`, `test_without_a_year_the_date_is_n_d`, `test_a_title_ends_with_one_mark` |
| More than 50 works, or citations of more than 1,000,000 characters | `422`; `400` that says to cite fewer | `integration/test_scholar_routes.py`: `test_citations_outside_the_bounds_are_refused`, `test_citations_longer_than_one_answer_may_be_are_refused` |
| A work sent to be cited that is no work | `400` that names its number, never a `500`; and no caller gives a DOI another address | `integration/test_scholar_routes.py`: `test_a_work_that_is_none_is_the_callers_mistake_and_is_named_by_its_number`, `test_a_work_whose_making_raises_is_the_callers_mistake_and_never_a_server_error`; `test_a_caller_cannot_give_a_doi_another_address` |
| The browser refuses the clipboard, or has none | The citation is shown to be selected | panel: "shows the citation to select when the browser does not let it copy", "shows the citation to select where the browser has no clipboard" |
| "Download all" with another style chosen | The file is BibTeX all the same | panel: "asks for all the works as BibTeX, whatever style is chosen, and saves the answer as a .bib file" |
| A search or a lookup fails on the page | The last results and what you typed stay | panel: "keeps the last results, and the new query, when a search fails", "says next to the DOI that the index has no such work, and keeps the last results" |
| A query the page or the server refuses, after a search | The last results stay, and they are not announced again | panel: "announces only what the latest submit found" |
| Somebody types on while a search is under way | The results arrive and the keyboard stays in the box | panel: "leaves the keyboard in the box" |
| Words written right to left | Each has its own direction | panel: "have their own direction: the search words, a title, the authors, a venue and an abstract" |
| A model writes an address into its query | The tool gives nothing of the query back | `integration/test_scholar_model_tools.py`: `test_the_tool_gives_back_nothing_of_the_query` | <!-- pack:assistant -->
| A work with many authors or a long abstract, for a model | Three authors and how many more; the first 600 characters of the abstract, which say that they were cut | `integration/test_scholar_model_tools.py`: `test_three_authors_are_named_and_the_rest_are_counted`, `test_the_start_of_an_abstract_is_returned_and_says_that_it_was_cut` | <!-- pack:assistant -->
| Whether a work was retracted or withdrawn, for a model | As the index says it: true, false, or null where it does not say | `integration/test_scholar_model_tools.py`: `test_whether_a_work_was_retracted_is_said_as_the_index_says_it` | <!-- pack:assistant -->
| Results longer than one result of the assistant's tool | The first ones that fit 18,000 characters as JSON are given, none of them cut, and `left_out` counts the others | `integration/test_scholar_model_tools.py`: `test_what_the_tool_returns_is_never_more_than_the_assistant_keeps` | <!-- pack:assistant -->

## Extend it

- **Another index:** a class in `adapters/` that extends `HttpScholarIndex` (its `search` and `lookup`, and `final_error` or `wait_hint` where an answer says more than a status), a value in `ScholarProviderName`, an entry in `_ADAPTERS` in `module.py`, what production asks of it in `production_needs` (`settings.py`), and its cases in `test_scholar_adapters.py`. Put the facts it relies on, and the date, in its docstring.
- **Another citation style:** a writer in `domain/citations.py`, a value in `CitationStyle`, its media type in `MEDIA_TYPES`, an example written by hand in `test_scholar_citations.py`, and the option in the page's list. For a style that a `.csl` file describes, use a citation processor instead ([Other citation styles](#other-citation-styles)).
- **A field of a work:** in `Work` with its bound (`domain/works.py`), in each adapter's `_work`, in `ScholarWork` and `ScholarCitedWork` (`routes.py`), then `pnpm contracts`.
- **Another limit:** a setting in `settings.py` with its line in `.env.example`, and the check in `service.py` before the index is called.
- **Another tool for the assistant**, such as one that looks a DOI up: `tools.py`. <!-- pack:assistant -->

## Limits and cost

Each search and each lookup is one call to the index, and a retry after a failure is another; a search is sent again only when the index did not take it. The defaults allow one user 20 a minute and 500 a day, everyone 5,000 a day, and 4 at once per API instance; past them a caller gets `429`. The day's count is a window of the clock in PostgreSQL, so it holds across instances. Citations cost nothing at an index: they count among the caller's writes of a minute.

What the indexes' own pages said about their allowances, as read on 2026-12-25; none was observed:

- **OpenAlex** counts money, not calls: without a key, 0.10 US dollars a day for all callers of one network address together; with a free key, 1 dollar a day. A search costs 0.001 dollars, and looking one work up costs nothing. A used-up day is answered with `429 BUDGET_EXCEEDED` here, with the time until it refills.
- **Crossref** has no key to create. It takes one call at a time from a caller that names no address and three from one that does, and the pack keeps to that in each API instance; across several instances the bound is not kept ([limitations](../limitations.md)). Metadata Plus, which is paid, has no such bound.
- **Semantic Scholar** shares one allowance among all callers without a key, and gives a key one request a second.

The application's limits bound its own calls only, and they do not follow an index's pace: an index that slows the caller down (`429`) is tried again twice and then answered as `503`.

Memory: an answer is read up to 8 MB. Read into objects, a byte of an answer can take 25 bytes of memory (measured on 1 MB of empty objects, the costliest answer found), so an index that sent 8 MB of them would take about 200 MB until the works are made, for each call in flight; `SCHOLAR_MAX_CONCURRENT_SEARCHES` is how many there are. The size of a real answer was never measured.

The terms under which each index gives its records (what may be kept or passed on, and what must be attributed) were not read for this pack: read them before real users search. The pack's search keeps no work. Code of your own that stores one is bound by those terms.
The assistant is such code: it keeps what its tools returned in the conversation. <!-- pack:assistant -->

## What it does not do

It does not fetch, open or read a work: there is no full text, and no PDF is downloaded. It returns one list without further pages, keeps no history, no cache and no library of saved works, and writes no answer from what it found. It looks works up by DOI only (no PubMed, arXiv or ISBN number), searches no authors or journals, and follows no citations from one work to another. The page offers no choice of how many works to show. It formats four citation styles and no in-text citations.

## Evidence

`mocked` and `local`: the adapters against stub servers on the loopback address and a stub transport, the limits against local PostgreSQL, the citations against examples written by hand and readers written for the tests, the page with its test tools and axe. **No index has been called** (`NOT RUN`), and no reference manager, BibTeX or citation processor has read a citation: what the adapters take from the indexes' documentation is listed in [limitations](../limitations.md).

```bash
cd apps/api && uv run pytest --require-db -q tests/unit/test_scholar_domain.py tests/unit/test_scholar_citations.py \
  tests/unit/test_scholar_adapters.py tests/unit/test_scholar_service.py tests/unit/test_scholar_settings.py \
  tests/unit/test_scholar_requests.py tests/integration/test_scholar_routes.py
cd ../.. && pnpm --filter web exec vitest run src/features/scholar
```

The tool's tests: `uv run pytest --require-db -q tests/integration/test_scholar_model_tools.py`, in `apps/api`. <!-- pack:assistant -->
