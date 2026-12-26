# Search over the app's rows

One box on every signed-in page finds the rows of the app that the signed-in person may list, in every module: projects, and with their packs files, documents of the knowledge base and conversations, and the rows of each module you add. The pack is `app-search` (aliases `find`, `command-palette`). It has no provider, no key, no mode, no table and no migration: every module says how its own rows are found, and the search asks each of them.

Take this to find rows the app already holds, by their titles.
For the public web, take [Web search](websearch.md). <!-- pack:websearch -->
To search the text inside documents and answer from it, take [A knowledge base](rag.md). <!-- pack:rag -->

Requirements: FIND-01 to FIND-06 ([specification §10.13](../../dev-docs/engineering-implementation-plan.md)).

## What it does

- A person types two characters or more. The app answers with the rows whose **title holds every word typed**, in any letter case and any script, grouped by kind. Titles that begin with what was typed come first, then the newest.
- It finds only what that person may list where they are: their own rows in their personal workspace, one organization's rows in that organization. A kind that their role may not read is not searched.
- A kind that fails or is slow fails alone: the others answer, and the answer says which kind could not be searched.
- The box opens from every signed-in page, by the **Search** button of the header and by a key (⌘K on an Apple keyboard, Ctrl+K elsewhere). The page `/search` shows more hits of each kind.
- A module made with `pnpm new:module` is found from its first commit, and proves that it keeps the rules.
- The assistant searches the same way, through its tool `search_app`. <!-- pack:assistant -->

Nothing that was typed is kept: not in the address, not in the browser's storage, not in a log line, and not after the box closes.

## Use it

### Settings

| Setting | Default | What it does |
|---|---|---|
| `APP_SEARCH_SEARCHES_PER_USER_PER_MINUTE` | `120` (1 to 600) | The searches one user may run in a minute, in every workspace together. Past it the API answers `429` with `Retry-After` |

There is no mode and no key, and no job. The search box asks once for each pause in typing, so the default is far above what a person types.

### Over HTTP

Each route takes the caller's Clerk session token as the bearer and needs the permission `search:run`, which everyone signed in has. The OpenAPI document (`packages/contracts/openapi.json`) has the schemas.

| Route | What it searches |
|---|---|
| `POST /api/v1/search` | The caller's own rows: the personal workspace |
| `POST /api/v1/orgs/{org_id}/search` | The rows of that organization which the caller's role may read |

```http
POST /api/v1/search
{"query": "road map", "limit": 5}

200
{"groups": [
  {"kind": "projects", "label": "Projects", "more": false, "failed": false,
   "hits": [{"id": "0b9f6c1e-4a57-4d2b-9a55-3f1c2e7d8a10", "title": "Road map 2027", "snippet": "",
             "path": "/dashboard", "updated_at": "2026-12-01T09:30:00Z"}]},
  {"kind": "notes", "label": "Notes", "more": false, "failed": true, "hits": []}
]}
```

| Field of the request | Rule |
|---|---|
| `query` | Required. 2 to 200 characters once it is normalized, and at most 10 different words. At most 1,000 characters as sent |
| `kinds` | Optional, at most 20 names: only these kinds are searched. A kind that does not exist, or that the caller may not read, has no group |
| `limit` | Optional, 1 to 20, default 5: the most hits of each kind |

- **What is searched for.** The query without control characters and without the characters that hide or reorder text, each run of whitespace as one space. Its spelling stays as typed, and its length is counted as a person counts it (composed, NFC).
- **What matches.** Every different word must be in the title, in any order, as a part of it: `map` finds "Roadmap". The letter case does not matter, as the database's locale folds it. `%`, `_` and `\` are characters like any other.
- **The order.** Titles that begin with the whole query, then the newest, then by ID, so that the order is one order.
- **`more`** says that the kind has more hits than `limit`. **`failed`** says that the kind could not be searched this time: its `hits` are empty, the status is still `200`, and the other kinds answered.
- **`title` and `snippet`** are text somebody wrote: plain text on one line, at most 200 and 300 characters. Render them as text.
- **`path`** is a path of this app, never another address: the page that shows the row.
- **Refusals.** `400` `INVALID_REQUEST` for a body that cannot be read (bytes that are not UTF-8), as on every route with a body. `401` without a valid token. `403` `FORBIDDEN` for a session that someone else started (impersonation), and for a role without `search:run`, which every role has as shipped. `404` `NOT_FOUND` on the organization's route for a caller who is not a member. `422` `VALIDATION_FAILED` for a body outside the rules: `errors[].msg` is the rule in plain words ("A search has 2 to 200 characters."), never what was sent. `429` `RATE_LIMITED` with `Retry-After` past the user's searches per minute. `503` while the server has no place for one more search or the database does not answer; on the organization's route also when the caller's memberships must be read from Clerk again and cannot be. That read happens when the app's copy of them is older than `MEMBERSHIP_MAX_STALENESS_SECONDS` (300) or does not hold the organization, and the search keeps its place while it waits: a slow Clerk can fill the places, and then searches, personal ones among them, answer `503`.

In the example, `notes` stands for a module of your own whose source failed this time. The routes are `POST` so that the words reach no access log, and no log line, error or trace holds them. A request that is refused for its body, or for want of a place, is not counted among the user's searches.

### The kinds

| Kind | Label | Matched on | Newest by | A hit opens |
|---|---|---|---|---|
| `projects` | Projects | `name` | `created_at` | `/dashboard`, which lists them |
| `files` | Files | `name` | `created_at` | `/files`, which lists them | <!-- pack:files -->
| `documents` | Knowledge base | `title` | `updated_at` | `/knowledge`, which lists them | <!-- pack:rag -->
| `conversations` | Conversations | `title` | `updated_at` | `/assistant`, which lists the caller's own | <!-- pack:assistant -->
| A generated module's name, such as `time_entries` | "Time entries" | `name` | `created_at` | `/dashboard`, until you name its page |

No page of the template opens one row by its address, so every hit opens the list that shows the row. A page that does takes the row's ID: see [Extend it](#extend-it).

### From a module of your own

A module says how its rows are found by one `SearchSource` in its `Contribution`: a kind, a label, the permission that reads the rows, a function that finds them with the caller's context, and the page that shows them. The contract is `app/kernel/search_sources.py`.

**A module made with `pnpm new:module <name>` has all of it** ([Adding a feature](../architecture.md#adding-a-feature)): the repository's `search_titles`, the service's `search_titles` and `search_source`, the line in `module.py`, and eight tests in the module's test file. Change two things when the module has a page of its own: the path in `search_source`, and `page` in the test's `FOUND`.

**For a module written by hand**, add the same four things. Below, a module `tasks` whose table `app.tasks` has a `title`, and whose page `/tasks/{id}` opens one task.

In `ports.py`, the repository's method:

```python
from app.kernel.search_sources import Found

    def search_titles(self, ctx: TenantContext, query: str, limit: int) -> tuple[Found, ...]: ...
```

In `adapters.py`, the read. It is the read of the module's list with one more predicate: the same tenant filter, on the caller's connection.

```python
from app.kernel.search_sources import Found, title_match

    def search_titles(self, ctx: TenantContext, query: str, limit: int) -> tuple[Found, ...]:
        tenant_sql, params = tenant_filter(ctx)
        match = title_match(query, "title", newest="updated_at")
        with self._conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT id, title, updated_at FROM app.tasks
                WHERE {tenant_sql} AND {match.where}
                ORDER BY {match.order_by}
                LIMIT %s
                """,  # noqa: S608 - fragments are constants; values are bound parameters
                [*params, *match.where_params, *match.order_params, limit],
            )
            return tuple(Found(id=row[0], title=row[1], updated_at=row[2]) for row in cur.fetchall())
```

In `service.py`, the use case and the declaration. The permission is the one of the module's list, and the transaction is the caller's, under forced row-level security:

```python
from app.kernel.search_sources import Found, SearchSource

    def search_titles(self, ctx: TenantContext, query: str, limit: int) -> tuple[Found, ...]:
        authorize(ctx, TASK_READ)
        with self._tx.as_tenant(ctx) as t:
            return t.repo.search_titles(ctx, query, bounded_limit(limit))

    def search_source(self) -> SearchSource:
        return SearchSource("tasks", "Tasks", TASK_READ, self.search_titles, "/tasks/{id}")
```

In `module.py`, one line of the `Contribution`:

```python
        search_sources=[service.search_source()],
```

Then prove it. `tests/search_source_rules.py` holds the rules every source keeps, and a module's test calls them with a description of its rows. This is what the generator writes; `add_found` and `remove_found` make and delete a row as the module's users do, over its own routes:

```python
FOUND = search_source_rules.Rows(
    kind="tasks",
    page="/tasks/{id}",
    listed="GET /api/v1/tasks",
    table="app.tasks",
    add=add_found,
    remove=remove_found,
    repository=PgTasksRepository,
)


def test_a_search_finds_a_row_only_in_the_context_it_belongs_to(harness: Harness) -> None:
    search_source_rules.assert_found_only_in_its_context(harness, FOUND)
```

and one test for each of the other seven: `assert_read_with_the_permission_of_the_list`, `assert_not_found_after_leaving`, `assert_a_deleted_row_is_not_found`, `assert_each_guard_holds_alone`, `assert_matches_titles_the_one_way`, `assert_the_best_hits_come_first` and `assert_reads_as_the_caller_read_only_within_two_seconds`. `apps/api/tests/integration/test_app_search_sources.py` is the model.

The rules of a source, which hold where it is declared and where a hit is built, so a mistake shows in every app:

| Part | Rule |
|---|---|
| `kind` | A lower-case word of at most 40 characters (`projects`, `time_entries`), declared once in the application: a second module that declares it stops startup |
| `label` | 1 to 40 characters of plain text on one line: what a person reads above the group |
| `permission` | The permission that reads the rows, registered by a module. A caller who lacks it is not asked and gets no group |
| `search(ctx, query, limit)` | Returns at most `limit` rows as `Found(id, title, updated_at, snippet="")`, the best first. It reads through the module's own service, in the caller's context |
| `path` | A path of this application (`/tasks`, `/tasks/{id}`): never a host, a scheme, a backslash, `//`, or a `.` or `..` step; at most 500 characters. `{id}` is replaced by the row's ID, percent-encoded. Anything else stops startup, and a row whose ID leaves no such path fails its source |

- **Never search another module's table.** A source belongs to the module that owns the rows and goes through that module's service: the search module holds no SQL. That is what keeps a search inside what its caller may list.
- **One way to match.** `title_match` writes the predicate and the order, with every part of the query as a bound parameter and the wildcards of `LIKE` escaped. No source escapes a query or orders hits by rules of its own.
- **Only read.** A source runs in a read-only transaction: a use case that writes, an audit entry included, fails there.

### In the UI

The header of a signed-in user has the **Search** button, with the key written on it. The button, the key ⌘K (Apple) or Ctrl+K (elsewhere), and the line "Search" of the Tools menu, which goes to the page `/search`, are the three ways in.

| In the box | What happens |
|---|---|
| Typing | 200 ms after the last key the app asks, for five hits of each kind; while an input method is composing a character, 600 ms after it. A question of fewer than two characters asks nothing |
| ↓ and ↑ | Move through the hits, across the kinds. The keyboard stays in the field. ↑ from the first hit goes back to no hit; ↑ with no hit chosen goes to the last |
| Home and End | The first and the last hit, once a hit is chosen. Before that they move the caret in the field, as in any field |
| ← and →, or typing | Give the keys back to the field: no hit is chosen |
| Enter | Opens the chosen hit, and closes the box. With no hit chosen it does nothing |
| A press on a hit | Opens it; with a modifier key or the middle button it opens in another tab, and the box stays |
| Escape, the Close button, the key again, a press beside the box | Close it |
| Tab | Stays inside the box: the field, Close, and a link or a button of a message |

- No hit is chosen until an arrow key chooses one, so Enter never opens something the person did not pick.
- While it is open, the rest of the page is inert. When it closes, the keyboard goes back to what had it before; when that has left the page, to the header's button. After a hit was opened, it goes to the content of the page that the hit opened.
- One line under the field says what happened, and a screen reader reads it once for each answer: "Searching…", "3 results.", "Nothing found.", "More matches in Projects than are shown. Type more to narrow the search.", "Notes could not be searched." with a **Try again** button. A refusal shows the API's sentence beside the field; a failure shows the app's error message with a way to try again.
- An answer is shown only for the question that is in the field. The request that a newer question replaces is aborted, and an answer that arrives late, or for another workspace, is never shown.
- **The key is left alone** while another dialog is shown, inside an editor (`contenteditable`, where the same key makes a link), and when a field or a widget has used the key itself (the event arrives with its default prevented). In a plain text field it opens the search: such a field has no use for it. On an Apple keyboard Ctrl+K stays the field's, where it deletes to the end of the line.
- The box follows the WAI-ARIA Authoring Practices: [Dialog (Modal)](https://www.w3.org/WAI/ARIA/apg/patterns/dialog-modal/) and [Combobox](https://www.w3.org/WAI/ARIA/apg/patterns/combobox/) with a list popup and manual selection (both read on 2026-12-25). It differs in one thing: one press of Escape closes the dialog, where the combobox pattern has the first press close the list. The list is the body of the dialog here, not a popup over something else.

The parts, under `apps/web/src/`:

| Part | Where | What it is |
|---|---|---|
| `AppSearchTrigger`, `openAppSearch`, `closeAppSearch` | `ui/app-search-trigger.tsx` | The header's button, the key, and whether the box is open. Call `openAppSearch` from a button of your own |
| `AppSearchDialog` | `features/app-search` | The box. The root layout mounts it once, for every page |
| `AppSearchPanel` | `features/app-search` | The page `/search`: the same question, 20 hits of each kind, as lists of links |
| `api.appSearch(orgId, body, { signal })` | `lib/api/client.ts` | The typed call. `orgId` is null for the personal workspace |

<!-- pack:assistant:start -->
### From the assistant

The module offers the assistant one tool, `search_app`: `query` and `limit`, with the bounds of the route. It answers the kind, the title and the path of each row found, which kinds have more (`more_kinds`), which could not be searched (`failed_kinds`), and how many rows it left out to stay within what the assistant keeps of a result (`left_out`). It only reads, it is declared `untrusted` because another member may have written a title, it counts as a search of its user, and its result never repeats the query.
<!-- pack:assistant:end -->

## Take it elsewhere

**In a new app**, keep it when you create the app: `pnpm init-template --with app-search`. <!-- pack:template -->

**In an app made from this template**, the pack's files and lines come in with the template's update: see [the features index](README.md#take-a-feature). `pnpm --silent pack:show app-search --summary`, in a clone of this repository, lists every file and every line of the shared ones. <!-- pack:template -->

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
  apps/api/app/kernel/notices.py
  apps/api/app/kernel/ports.py
  apps/api/app/kernel/search_sources.py
  apps/api/app/kernel/tenancy.py
  apps/api/app/kernel/text.py
  apps/api/app/modules/__init__.py
  apps/api/app/modules/app_search/__init__.py
  apps/api/app/modules/app_search/domain.py
  apps/api/app/modules/app_search/service.py
tests:
  apps/api/tests/__init__.py
  apps/api/tests/cpu_budget.py
  apps/api/tests/unit/__init__.py
  apps/api/tests/unit/test_app_search_domain.py
  apps/api/tests/unit/test_app_search_service.py
  apps/api/tests/unit/test_search_sources.py
  apps/api/tests/unit/test_text.py
packages:
  pytest>=9.1,<10
web files:
  apps/web/src/features/app-search/query.ts
  apps/web/src/lib/app-path.ts
  apps/web/src/ui/app-search-trigger.module.css
  apps/web/src/ui/app-search-trigger.module.css.d.ts
  apps/web/src/ui/app-search-trigger.tsx
web tests:
  apps/web/src/features/app-search/query.test.ts
  apps/web/src/lib/app-path.test.ts
web packages:
  react@19.3.1
  vitest@5.1.2
```

`pytest tests/unit` runs these tests with no database and no fixture of the template. `kernel/notices.py` holds the rule of a path of the app, which a hit's page keeps, as a notice's link does. `outbox.py`, `events.py` and `ports.py` come with the limiter that `service.py` asks. `ui/app-search-trigger.tsx` is the button, the key and whether the box is open, with React alone; it takes the class `button` of `app/globals.css`, so give it that rule or your own. `query.ts` imports only `lib/app-path.ts`, which says whether a path is a path of the app: it holds what is asked for what was typed, which hits can be opened, and the line that says what an answer holds.

Write or adapt these:

| File | What it takes from the template | What to give it |
|---|---|---|
| `modules/app_search/routes.py` (under `apps/api/app/`) | `AuthDeps`, `requires`, `errors`, `StrictInput`, `Admission` of `kernel/http/admission.py` and FastAPI | Your two routes over `service.search(ctx, Search(query=…, kinds=…, limit=…))`, as a `POST`, with your authentication giving a `TenantContext` for the caller's own rows or for one organization. Answer a query outside the rules (`query_problem(query)`, `kinds_problem(kinds)`) as a `422` that says the rule and not the query. Keep the routes **outside** any transaction that spans the request, and bound how many run at once, as `Admission(places, wait_seconds)` does |
| Your error answers | `kernel/http/problem.py` | Handlers for `DomainError` and for a body that does not fit, or every refusal is a `500` and a `422` repeats what was sent: [the index gives both](README.md#what-the-template-does-around-every-feature) |
| `modules/app_search/module.py`, `modules/app_search/settings.py` | `Kernel`, `Contribution`, `pick`, `AuthDeps`, `read_only_transactions` and `statement_timeout` of `kernel/infrastructure/db.py`, the settings | `sources = SearchSources()`, then `sources.register(…)` with the sources of every module, then `AppSearchService(sources, limiter, searches_per_user_per_minute=120, read_only=…, statement_timeout=…)`. `read_only` and `statement_timeout` each give a block (a context manager) inside which every transaction a source opens is read-only, and its statements are cancelled after that many milliseconds: with another database, write both for it |
| The limiter `service.py` asks | `RateLimiter(tx, clock)` over `Transactions[KernelStore]` | Keep `rate_limit.py` and give it a `tx.as_system()` whose `.repo.increment_counter(bucket_key, window_start) -> int` counts in a store all your instances share, and whose `.repo.prune_counters(older_than, limit) -> int` drops the old counts when `prune(60)` runs, once a day. Or write a class with `hit(bucket, limit, window_seconds) -> None` that raises `RateLimitedError(retry_after_seconds=…)` and change the one import in `service.py` |
| A source in each module that has rows to find | `Transactions`, `tenant_filter`, `authorize`, `bounded_limit` | `SearchSource("tasks", "Tasks", TASK_READ, service.search_titles, "/tasks/{id}")`, whose function reads with `title_match(query, "title", newest="updated_at")` and your own predicate for the caller's rows, as [above](#from-a-module-of-your-own) |
| `modules/app_search/tools.py` | `ModelTool` of `kernel/model_tools.py`, `StrictInput` | Only for a model that calls tools: one tool over `service.search`, which gives the query back to nobody | <!-- pack:assistant -->

| Web files, under `apps/web/src/` | Needs | In their place |
|---|---|---|
| `features/app-search/` (but `query.ts`), `app/search/page.tsx` | React and Next.js (`next/link`, `next/navigation`); Clerk's `useAuth`; the typed API client (the method `appSearch` in `lib/api/client.ts`); `useApi`, `useActiveTenant`, `TenantScope`, `PanelBoundary`, `ErrorState`, `inputErrors` and the classes of `globals.css` | Your own dialog and page over `query.ts` and `ui/app-search-trigger.tsx`. Keep what the tests name: the wait, the abort, an answer only for the question in the field, the rest of the page inert, where the keyboard goes back to, and text rendered as text |

Tests that stay behind, and what to test in their place:

| Test | Why it stays | Test instead |
|---|---|---|
| `tests/search_source_rules.py`, `tests/integration/test_app_search_sources.py`, `tests/integration/test_*_app_search.py` | The app harness, the database under forced row-level security, and the modules whose rows are found | For each source: a row of another user, of another organization of the same user, of an organization the user left, and a deleted row are not found; the search needs the permission of the list; the wildcards of `LIKE` are text; the read changes nothing, and each of its statements is cancelled after two seconds |
| `tests/integration/test_app_search_routes.py`, `tests/integration/test_app_search_statement_timeout.py`, `tests/integration/test_search_sources_pg.py` | The app harness and PostgreSQL | A body outside the bounds is refused before anything is counted; a source that raises, and one that is slow, each fail alone; the query is in no log line; what your database makes of `%`, `_`, `\`, a quote and letters of other scripts |
| `tests/integration/test_app_search_model_tools.py` | The app harness and the assistant's tools | The tool only reads, and its result repeats no argument | <!-- pack:assistant -->
| `tests/unit/test_app_search_admission.py`, `tests/unit/test_app_search_composition.py`, `tests/unit/test_app_search_settings.py` | The routes, the composition root and the settings of the template | No more searches at once than places, and a place given back however a search ends; a kind declared twice stops startup |
| `features/app-search/*.test.tsx`, `ui/app-search-trigger.test.tsx` | The template's web kit | Every row of the table under [In the UI](#in-the-ui), with fake timers for the wait and an answer to the first request sent after the second |

Around the files, do what the index lists under [What the template does around every feature](README.md#what-the-template-does-around-every-feature). The search calls no provider and holds no secret: what applies is the row about owners and row-level security, and the one about request bodies.

What to put in place elsewhere:

- **Without row-level security,** the tenant predicate of each source is the only guard: test it for every source, with the rows of two owners.
- **Without organizations,** a source's predicate is the caller's user alone, and one route is enough.
- **Another database** needs its own `title_match`: the escape of its pattern characters, a case-insensitive match, and the order. Keep one function for every source.
- **A request-scoped transaction** around your routes makes every source share it: one that fails then fails the others, and a statement that is cancelled ends the request. Open a transaction for each source.

## How it works

1. **At startup** the composition root registers every module's `Contribution.search_sources` in one `SearchSources`, in the order the modules are composed, which is the order of the groups in an answer. A kind declared twice, a permission that no module registers, and a page that is no path of the app stop startup.
2. **A request** has its token verified, then takes one of the places for searches: as many as the API's pool has connections (`DATABASE_POOL_MAX_SIZE`), waiting for one as long as a connection is waited for (`DATABASE_CONNECT_TIMEOUT_SECONDS`), and `503` after that. The routes have no transaction of the request, so this gate is theirs.
3. Then, in this order: the permission `search:run` and, in an organization, the membership, read from Clerk again when the app's copy is old or lacks it, while the search keeps its place; the body's bounds (`422`); the user's searches of this minute, counted once however many kinds are asked (`429`).
4. **Each source** the caller may read is asked in turn, with one hit more than the limit, which tells whether there are more. The source's own service opens its own transaction: as the runtime role, with the caller's context, under forced row-level security. The search has made that transaction read-only and given its statements two seconds.
5. Each row becomes a hit of the source's kind on the source's page (`SearchSource.hit`). The title and the snippet are made one line of plain text and cut, and the path is checked again. A row that breaks a rule fails its source: no hit of that kind is answered.
6. **A source that raises, or whose statement is cancelled,** has `failed: true` and no hits. The log line `app_search_source_failed` names the kind, the type of the error and the database's code (`57014` for a statement that ran too long), never the query or an error's own words, which can quote a statement. The next source is asked in a new transaction.
7. A search that has run eight seconds asks no further source: the kinds left are `failed`. The source asked last still has its time: the wait for a connection (`DATABASE_CONNECT_TIMEOUT_SECONDS`, 5) and two seconds for each statement it runs (every source shipped runs one). So a search ends within about fifteen seconds, however many sources there are, while the database answers. A database that has stopped answering is given up on at the round-trip deadline, as in every request ([operations.md](../operations.md#provider-outages)).
8. **In the browser** each change of the field starts a timer of 200 ms, of 600 ms while a character is being composed, and aborts what the change replaces: the timer, or the request already sent. The end of a composition starts the 200 ms, and asks nothing that was already asked. An answer is kept with what it answers (the workspace, the question, the limit), and shown only while that is what the field holds.

**What many sources cost.** The sources are asked one after the other, so a search takes the sum of their times: a few milliseconds each at the sizes below, and two seconds for each one whose statement is cancelled, until the eight are over. They are not asked at once on purpose: each would hold a connection of the API's pool, and one search would take as many connections as the app has kinds. One after the other, a search holds one connection at a time, and the places of step 2 bound the connections that all searches hold.

## Edge cases handled

| Case | What happens | Proved by |
|---|---|---|
| A quote, an operator, `%`, `_` or a backslash in a query | Each is looked for as itself; nothing of the query is written into the SQL | `test_the_wildcards_of_like_and_its_escape_character_are_escaped`, `test_nothing_of_a_query_is_written_into_the_sql`, `test_a_wildcard_a_quote_and_an_operator_are_looked_for_as_themselves`, `test_a_query_within_the_bounds_is_searched_whatever_it_holds` |
| A NUL in a query | The body is refused (`422`) | `test_a_request_outside_the_bounds_is_refused_before_anything_counts`, `test_a_nul_cannot_be_sent_to_postgresql` |
| A body of bytes that are not UTF-8 | Refused (`400`) without the bytes; nothing is searched or counted | `test_a_body_that_cannot_be_read_is_refused_and_counts_nothing` |
| A query of one character, or of nothing visible | Refused with the rule (`422`); the box asks nothing below two characters | `test_a_query_outside_the_bounds_is_refused_in_words_that_never_repeat_it`, `test_a_refusal_is_the_rule_in_plain_words`, "asks nothing for …: fewer than two characters" |
| 200 combining marks | One word, counted composed, searched like any other | `test_two_hundred_combining_marks_are_one_word_of_one_form`, `test_two_hundred_combining_marks_are_a_word_like_any_other`, `test_the_length_of_a_query_is_counted_composed` |
| A title typed decomposed (a file named on macOS), a query typed composed | Found: each word is looked for as typed, composed and decomposed | `test_a_word_is_matched_as_typed_composed_and_decomposed`, `test_a_title_is_found_whichever_form_it_and_the_query_were_typed_in` |
| A title with characters that hide or reorder text | Answered without them, on one line, cut at 200 characters; shown as text, each part in its own direction | `test_a_title_and_a_snippet_are_plain_text_on_one_line_without_what_hides_or_reorders`, `test_a_title_is_answered_as_one_line_of_plain_text_of_bounded_length`, "shows what a hit says as text, each part in its own direction" |
| A title that shows nothing (spaces, or characters that are not seen) | The hit reads Untitled, so that its link has a name | `test_a_title_that_shows_nothing_reads_untitled_and_a_snippet_stays_empty` |
| The same characters in a query | Removed before the search | `test_a_query_is_searched_without_hidden_characters_and_with_single_spaces` |
| A source that raises | Its kind is `failed`; the others answer; the box names it and offers to try again | `test_a_source_that_raises_fails_alone` (unit and routes), "says which kind could not be searched, shows the others, and asks again on Try again" |
| A source that is slow | Its statement is cancelled after two seconds, alone; the next search works | `test_a_source_that_is_slow_is_cancelled_alone_and_the_next_search_works`, `test_a_statement_that_runs_longer_is_cancelled_and_the_next_transaction_works`, `test_the_sources_timeout_is_two_seconds` |
| Many slow sources | No further source is asked after eight seconds | `test_a_search_that_has_run_too_long_asks_no_further_source` |
| A source whose use case writes | It fails, and nothing is written | `test_a_source_that_writes_fails_and_writes_nothing`, `test_the_read_is_the_callers_read_only_and_ends_within_two_seconds` |
| A user in two organizations | Only the rows of the one asked in; the box asks again when the workspace changes and shows nothing of the one before | `test_a_user_in_two_organizations_finds_the_rows_of_the_one_asked_in_only`, `test_a_row_is_found_only_in_the_context_it_belongs_to`, "asks again in the organization the user switched to, and shows nothing of the one before" |
| A member removed between two keystrokes | Once the app's copy of the memberships says so, the next search answers `404`, and a request that still holds the old context finds nothing: the table's policy asks the membership at every statement. The box shows nothing of that organization | `test_a_member_removed_between_two_searches_gets_no_more_of_the_organization`, `test_a_row_of_an_organization_the_user_left_is_not_found`, "shows nothing of an organization the user was removed from between two keys" |
| A row deleted between the search and the click | The hit opens the list, which no longer has it; the next search does not find it | `test_a_row_deleted_between_two_searches_is_not_found_again`, `test_a_deleted_row_is_not_found` |
| A role that may not read a kind | No group of that kind, and its source is not asked | `test_a_kind_whose_permission_the_callers_role_lacks_has_no_group`, `test_a_kind_is_read_with_the_permission_of_its_list` |
| A query that forgets its tenant predicate, or a table without its policy | Each guard keeps the rows of others out without the other | `test_the_tenant_predicate_and_the_tables_policy_each_hold_alone` |
| No source at all | An answer without groups; the box says "Nothing found." | `test_no_source_at_all_answers_no_group`, "says nothing was found when no kind may be searched at all" |
| A kind declared twice | Startup stops | `test_a_kind_declared_twice_is_refused`, `test_a_kind_declared_twice_stops_startup_and_closes_what_was_opened` |
| A source whose permission no module registers | Startup stops | `test_a_source_whose_permission_no_module_registers_stops_startup` |
| A source whose page is not a path of this app | Startup stops | `test_a_source_whose_page_is_no_path_of_this_application_is_refused_when_it_is_declared`, `test_a_source_whose_page_is_no_path_of_this_application_stops_startup` |
| A row whose ID leaves no path of this app | Its source fails; the browser checks each path again before it offers a link | `test_a_row_that_leaves_no_path_of_this_application_fails_its_source`, "offers no hit whose path is not a path of this app" |
| Answers that arrive out of order | The answer to an older question is never shown, whichever arrives last; neither is its failure | "never shows the answer to the older question when it arrives last", "… when it arrives first", "never shows the failure of an older question in place of a newer answer" |
| A request that a newer question replaces | Aborted, before it was sent or after; also when the box closes | "is stopped, before it was sent or after", "is stopped when the box closes" |
| The same answer twice | Read out both times | "says how many results there are once for each answer, also when two answers say the same" |
| The search key in an editor, or in a field that uses it | Left to them | "is left to a field that uses the key itself", "is left to …, where it makes a link" |
| The search key while another dialog is shown | Nothing | "does nothing while … is on the page", "does not open on the key while another dialog is open" |
| A keyboard layout without a Latin K | The key where K is | "… is the key: …" |
| A character being composed (an input method) | The app waits 600 ms instead of 200, so the letters on the way to a character are rarely asked, and text whose composition stays open after the last key, as the last syllable of a Korean word does, is found without another key. Escape, the arrow keys and Enter are the input method's, the Escape that Safari sends after a composition has ended among them | "waits 600 ms, not 200, while a character is being composed, then asks for the text once", "starts the short wait when a composition ends", "starts the short wait when a composition ends with the text it began to wait for", "waits longer while a character is being composed, as the box of the header does", "leaves the keys to the input method while it composes, though hits are shown by then", "leaves the Escape that cancelled a composition to the input method, as Safari sends it" |
| The box is closed, or another user signs in | Nothing typed or found is left; the address, the history, the storage and the cookies hold nothing | "starts empty each time it opens, and asks nothing for what was typed before", "puts nothing in the address, the history, the browser's storage or a cookie", "starts anew for another user: nothing the one before typed or found is shown" |
| Too many searches at once | Past the places, a search waits, then gets `503`; it costs none of the user's searches, and its place is given back however a search ends | `test_a_search_that_finds_no_place_is_refused_and_uses_none_of_the_allowance`, `test_a_search_gives_its_place_back_however_it_ends` |
| A log line, also when a source fails | Never holds the query | `test_the_query_reaches_no_log_line_also_when_a_source_fails`, `test_a_failed_source_is_logged_by_kind_and_error_type_and_never_with_the_query` |
| The assistant searches | For the user of the run, in the workspace of the run; only reads; the result never repeats the query | `test_the_assistant_searches_the_app_for_the_user_of_the_run`, `test_it_only_reads`, `test_what_it_returns_repeats_no_argument` | <!-- pack:assistant -->

The contract's tests are in `apps/api/tests/unit/test_search_sources.py` and `tests/integration/test_search_sources_pg.py`; the module's in `tests/unit/test_app_search_*.py` and `tests/integration/test_app_search_*.py`; the rules of every source in `tests/search_source_rules.py`, run for projects in `tests/integration/test_app_search_sources.py` and for each generated module in its own test. The web's are beside the feature and in `apps/web/src/ui/app-search-trigger.test.tsx`.
Files are among the kinds of `tests/integration/test_app_search_sources.py`. <!-- pack:files -->
The knowledge base's are in `tests/integration/test_rag_app_search.py`. <!-- pack:rag -->
The conversations' are in `tests/integration/test_assistant_app_search.py`. <!-- pack:assistant -->

## Extend it

- **Another kind** is a source in the module that owns the rows: [From a module of your own](#from-a-module-of-your-own). It appears in the box by itself, after the kinds of the modules composed before it.
- **Search a second column.** Name it after the first: `title_match(query, "title", "notes", newest="updated_at")`. A word may then be in either column, and the first column still decides which rows come first. Select the second one as the snippet, so that a hit shows why it matched: `Found(id=row[0], title=row[1], updated_at=row[2], snippet=row[3])`. The snippet is cut at 300 characters from its beginning, so a match further on is not shown. Each column is one more test for every row read.
- **A page that opens one row.** Give the source the page's path with `{id}`, as `"/tasks/{id}"`, and change `page` in the module's `FOUND`. Until then the hit opens the list.
- **A join.** The columns may be qualified, as `title_match(query, "d.title", newest="d.updated_at", tiebreak="d.id")`.
- **Ranking by relevance, typing mistakes, word stems** are not built. They belong behind `title_match`, for every source at once, or in a search engine fed from the outbox.

### When a table grows

The default needs no index of its own. A source finds the caller's rows with the index of the module's list (`projects_org_page_idx` for projects) and tests the title of **each row of that owner**. So what a search costs follows the rows of one owner, of one kind, not the size of the table.

Measured on 2026-12-25 with `EXPLAIN (ANALYZE, BUFFERS)`, in a database made for it and dropped afterwards: PostgreSQL 17.12, the template's migrations, 711,000 projects (79 MB) of 104 organizations, as the runtime role `app_api` with the caller's context, under forced row-level security. The statement is the projects source's own, for six rows (the box's five and one more). Times are the fastest of three runs on a laptop that other work was loading heavily, so a quiet server is faster; the pages read do not depend on the load.

| Rows of the owner | One rare word | Plan | Pages read |
|---|---|---|---|
| 1,000 | 0.9 ms | Index scan on the list's index, the title tested on each row | 26 |
| 10,000 | 8.8 ms | Bitmap scan on the list's index | 219 |
| 100,000 | 97 ms | Bitmap scan on the list's index | 2,147 |
| 500,000 of the 711,000 | 612 ms | Sequential scan of the table | 10,159 |

More words cost more, since each is tested on every row that the words before it left: two words, one of them in every title, took 170 ms at 100,000 rows and 1,714 ms at 500,000, where one run of three took 2,122 ms, which is past the two seconds a statement of a source is given. Three words at 100,000 rows took 188 ms.

**So the default is right up to about 100,000 rows of one owner and one kind**: a tenth of a second or two for that kind. Past a few hundred thousand, searches of that kind begin to fail at the two seconds, alone.

**A trigram index** is the usual answer for `ILIKE '%word%'`, and here it has a condition. The migration, as it was run:

```sql
CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public;
CREATE INDEX IF NOT EXISTS projects_name_trgm ON app.projects USING gin (name public.gin_trgm_ops);
```

On Supabase the extensions are in the schema `extensions`: name that one in both lines (not run there). The build took 29 s for the 711,000 names on that loaded laptop and the index is 63 MB. A plain `CREATE INDEX` blocks writes to the table while it builds, and the migrations run in a transaction, so on a busy table build it by hand with `CONCURRENTLY` first ([operations.md](../operations.md#migrations)).

The same statement for the owner with 500,000 rows, after the index:

| Who runs it | One rare word | Plan | Pages read |
|---|---|---|---|
| `app_api`, under forced row-level security | 782 ms | Sequential scan, as before: **the index is not used** | 10,159 |
| The superuser, whom row-level security does not apply to | 0.4 ms | Bitmap scan on `projects_name_trgm` | 106 |
| `app_api`, after `ALTER FUNCTION pg_catalog.texticlike(text, text) LEAKPROOF` | 0.5 ms | Bitmap scan on `projects_name_trgm` | 107 |

PostgreSQL uses an index for a condition on a table with a policy only when the condition's function is marked `LEAKPROOF`, since an index tests the condition on rows that the policy has not yet hidden. The function of `ILIKE` is not marked so: it raises an error for a pattern that ends in the escape character, and only once a row has matched up to there, which would tell a caller about rows they cannot see. With the mark, the other measurements were: 0.3 ms at 100,000 rows of the owner, 1.0 ms at 10,000, 0.3 ms at 1,000; two words, 15 ms (871 pages); and a word of two characters, which has no trigram, a sequential scan again: 1,531 ms.

What follows:

- **Only a superuser can set that mark**, so not on a managed database that gives you none (Supabase's `postgres` role is not one). There the trigram index does nothing for the application, and costs its writes and its 63 MB.
- **The mark is a promise for the whole database**: every role under row-level security could then use `ILIKE` to ask about rows it cannot see, with a pattern of its own. The application never sends such a pattern (`title_match` escapes every backslash). Whoever else can run SQL as one of those roles could. It is a decision for whoever answers for the database, to be recorded where the template records its security decisions.
- **Without a superuser, bound what is read.** Search the newest rows of the owner only: the list's index gives them in order, and the search stops at the bound. Measured the same way for the owner with 500,000 rows, searching the newest 50,000: 120 ms and 1,076 pages for one word, 113 ms for two. Older rows are then not found, which the page must say:

  ```sql
  SELECT id, name, created_at FROM (
    SELECT id, name, created_at FROM app.projects
    WHERE org_id = %s ORDER BY created_at DESC, id DESC LIMIT 50000
  ) newest
  WHERE (name ILIKE %s ESCAPE '\')
  ORDER BY (name ILIKE %s ESCAPE '\') DESC, created_at DESC, id DESC
  LIMIT %s
  ```

- A search engine beside the database, fed from the outbox, is the step after that. It is not built.

The pack ships no extension and no migration: none of this is on unless you add it.

## Limits and cost

- A query: 2 to 200 characters once normalized, at most 10 different words, at most 1,000 characters as sent.
- 1 to 20 hits of each kind in one answer; at most 20 kinds named. The box asks for 5, the page for 20.
- A title 200 characters, a snippet 300, a path 500, a label 40.
- Two seconds for each statement of a source, not for the source as a whole; no further source after eight seconds of one search.
- 120 searches a minute for each user (`APP_SEARCH_SEARCHES_PER_USER_PER_MINUTE`), in every workspace together.
- As many searches at once as the API's pool has connections (`DATABASE_POOL_MAX_SIZE`, 5); the others wait up to `DATABASE_CONNECT_TIMEOUT_SECONDS` (5), then get `503`.
- One search is one small write (the count of the user's minute) and one read for each kind the caller may read. A read tests every row of that owner and kind: [When a table grows](#when-a-table-grows) has the sizes.
- The box asks once for each pause of 200 ms in typing (600 ms while a character is being composed): a word typed without a pause is one request.

## What it does not do

- It searches titles, and the columns a source names: not what a file says, not the messages of a conversation.
- No typing mistakes, no word stems, no synonyms, no ranking by relevance, and no highlight of the words that matched.
- The letter case is folded as the database's locale does: every script in a database with a UTF-8 locale, which the template's local database has (`en_US.utf8`); ASCII alone in a database of the locale `C`. `test_letters_of_other_scripts_match_in_any_case_as_the_database_folds_them` says what is true of the database it runs on. Accents are not folded: `e` does not find `é`.
- No hit opens one row yet: every page of the template shows a list. A deleted row's hit opens a list without it.
- One workspace for each search: never the personal rows and an organization's together, or two organizations'.
- No history of searches and no suggestions: nothing typed is kept.
- No index for large tables, for the reasons above.
- Membership is the app's copy of Clerk's. A member removed in Clerk still finds that organization's rows until the copy says so: when Clerk's webhook arrives, or at the latest `MEMBERSHIP_MAX_STALENESS_SECONDS` (300) later, when a request in that organization reads the membership again ([Request lifecycle](../architecture.md#request-lifecycle)).
- It does not search the passages of the knowledge base: that is the knowledge base's own search ([A knowledge base](rag.md)). <!-- pack:rag -->

## Evidence

`mocked` and `local`: there is no provider. The unit tests run without a database; the tests of every source, of the routes and of the matching run against PostgreSQL 17 on this machine, as the runtime role under forced row-level security; the box and the page are tested in jsdom, with axe on every state. Not run: a signed-in browser with Clerk, and a deployment. The template's evidence records the runs, and what was not run.
