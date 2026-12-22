# Recipes

How to combine features, for a coding agent that has never seen this repository. A recipe says what the user gets, which features to keep, what already works together, what is left to write and how to test it. What each feature does is in its guide, which the recipe links; [the index](README.md) lists them all.

## Before a recipe

- **Keep the features** when you create an app: `pnpm init-template --name "Your Product" --slug your-product --with <names>` ([quick start](../../README.md#quick-start)). What a feature needs comes with it. In an app made earlier, take them with `pnpm --silent pack:show <name> --summary` ([Take a feature](README.md#take-a-feature)).
- **No account of a provider is needed to try one.** The models, the search, the page reader and the file store each have a mock, and the mock is the default (`LLM_MODE`, `WEBSEARCH_MODE`, `SCRAPE_MODE`, `FILES_MODE`). Run the app as in [setup](../setup.md); signing in needs Clerk.
- **In production** every mode is `live` or `disabled`: `mock` and `sandbox` are refused there, and `live` is refused anywhere else. `sandbox` below means a real provider on your machine or a preview.
- **Tests:** `cd apps/api && uv run pytest --require-db <files>` needs the local PostgreSQL (`pnpm db:up`); the web's are `pnpm --filter web exec vitest run <paths>`. Before you say that something works, follow [AGENTS.md](../../AGENTS.md), "Verify before claiming anything works".
- **The assistant only reads.** A tool that changes something is not a recipe here.

## Chat with your documents

**The user gets** a page to upload files (`/files`), a knowledge base to put them in (`/knowledge`) and a chat that looks in it and answers from what it finds (`/assistant`).

**Keep** `--with assistant,rag`. `rag` brings `llm` and `files`.

**Wired already:**

- The assistant has the tools `search_knowledge` (the passages of the workspace it is in that are nearest the question, each with its document's title), `list_files` and `read_file` ([Assistant](assistant.md), `rag.md`, [Files](files.md)).
- A file is read in the background after its upload, and a document added while its file is still being read waits, then goes on by itself.
- Files and documents belong to a person or an organization, and the database enforces it. Conversations belong to one person.
- With `notifications` kept, a user is told "A file could not be read" (`files.file_failed`), "A document can be searched" (`rag.document_ready`) and "A document could not be added" (`rag.document_failed`).
- With `outgoing-webhooks` kept, the endpoints are sent `file.ready`, `file.failed`, `file.deleted`, `knowledge.document_ready` and `knowledge.document_failed`, with IDs only.

**Left to write:** your own instructions, in `ASSISTANT_INSTRUCTIONS` (who the app serves, what to help with). The assistant is asked to cite documents by their title; the numbered citations `[1]` are those of the Ask box on `/knowledge`.

**For real use:** an embedding model and a chat model (`rag.md`, "Settings"), a file store ([Files](files.md#set-up-a-store)), and the job `drain-outbox` every minute if your plan allows it: a step that failed waits for it ([Scheduled jobs](../operations.md#scheduled-jobs)).

**Test it.** The packs bring their tests (`apps/api/tests/*/test_rag_*.py`, `test_assistant_*.py`, `test_files_*.py`). Where every pack is kept, as here, `apps/api/tests/integration/test_packs_together.py` goes the whole way: upload, add, ask, told, and nothing of it for another organization. By hand with the mock: upload a file, add it on `/knowledge`, and ask the assistant "Search the knowledge base for <a word of the file>"; it calls `search_knowledge`, and the mock repeats what the tool returned.

## An assistant that searches the web and reads pages

**The user gets** a chat that looks something up on the web, opens what it found, and answers, showing each step and the addresses it used.

**Keep** `--with assistant,websearch,scrape`.

**Wired already:** the assistant has the tools `web_search` and `read_web_page` ([Web search](websearch.md), [Reading web pages](scrape.md)). Their limits are the user's, as on their own pages. A page is opened only if the user wrote its address, or an earlier result of the conversation held it, so text from outside cannot make the model send away what it read ([which addresses a tool may open](assistant.md#which-addresses-a-tool-may-open)).

**Left to write:** nothing for the chat itself. Choose the search provider first: **the assistant stores what its tools returned, in the conversation, and Brave's and Exa's terms do not allow storing results. Use Tavily (`WEBSEARCH_PROVIDER=tavily`), or get your provider's permission** ([what the terms say](websearch.md#what-the-providers-terms-say-about-keeping-results)). Tell your users that their questions reach the search provider.

**For real use:** `WEBSEARCH_MODE=sandbox` with `WEBSEARCH_API_KEY`, `SCRAPE_MODE=sandbox` (`direct` needs no key), and a chat model (`LLM_MODE`, [Assistant](assistant.md#settings)).

**Test it.** By hand with the mocks: "Search the web for passkeys" calls `web_search`, and "Open the page https://example.com/article" calls `read_web_page`. The mock calls one tool a question; a test that scripts the model goes through both. Save it as `apps/api/tests/integration/test_recipe_search_and_read.py`:

```python
"""A search, then a page it found, in one answer (docs/features/recipes.md)."""

from __future__ import annotations

import json
from collections.abc import Callable
from uuid import uuid4

import pytest

from tests.conftest import Harness
from tests.llm_fakes import ScriptedChatModel, call, calls, says

pytestmark = pytest.mark.db

FOUND = "https://example.org/questions"  # one of the pages the mock search finds


def test_the_assistant_searches_and_then_reads_a_page_it_found(make_harness: Callable[..., Harness]) -> None:
    model = ScriptedChatModel(
        calls(call("web_search", {"query": "passkeys"}, "1")),
        calls(call("read_web_page", {"url": FOUND}, "2")),
        says("Passkeys are a way to sign in without a password."),
    )
    harness = make_harness(chat_model=model)
    headers = harness.login("user_a")
    conversation = harness.client.post("/api/v1/assistant/conversations", headers=headers).json()["id"]

    answer = harness.client.post(
        f"/api/v1/assistant/conversations/{conversation}/messages",
        json={"id": str(uuid4()), "text": "What are passkeys? Look it up."},
        headers=headers,
    )

    events = [
        json.loads(line.removeprefix("data: ")) for line in answer.text.split("\n\n") if line.startswith("data: ")
    ]
    assert [event["ok"] for event in events if event["type"] == "tool_finished"] == [True, True]
    assert events[-1]["type"] == "completed"
```

## Web pages in a knowledge base

**The user gets** a page's address in the knowledge base like any other document: found by a search, cited by an answer.

**Keep** `--with rag,scrape` (`rag` brings `llm` and `files`).

**Wired already:** `/knowledge` adds a web page by its address, and so does `POST /api/v1/rag/pages` with `{"url": "https://..."}` (`rag.md`, "HTTP"). The page is fetched under the protections and limits of [page reading](scrape.md): no request to your own network, `robots.txt`, the user's pages a minute. A page that shows almost nothing without scripts, or holds no text, is refused.

**Left to write:** a whole site. `ScrapeService.list_pages(ctx, url)` gives the addresses a site names, and `KnowledgeService.add_page(ctx, url)` adds one. Each waits for the site and counts against the user's pages a minute, so add them from a job or a `slow=True` outbox handler, a few at a time, never in the request. A page added again with the same text is found, not added twice; a changed page is added as a new document, so delete the old one. Nothing reads a page again by itself: to do it on a schedule, start from [the recipe below](#tell-me-when-this-page-changes).

**Test it.** `apps/api/tests/integration/test_rag_*.py` hold the cases of a page added by its address. By hand with the mocks: add `https://example.com/article` on `/knowledge`, then search for a word of the article.

## Tell me when this page changes

A worked example, with all its code: a user gives the address of a page and a name; once a day a job reads the page, and when its text is no longer what it was, the user gets a notice in the app. It is a module with a table of its own, a job, the `ScrapeService` and a notice. Every block below was run in a copy of this repository that keeps `scrape` and `notifications`.

**Keep** `--with scrape,notifications`. Without `notifications` the code is the same, and the notice goes nowhere.

**What bounds it:**

- A person watches at most 20 pages in a workspace (`MAX_WATCHES_PER_USER`); one more is a `409`.
- A run reads at most 25 pages (`PAGES_PER_RUN`), those tried longest ago first. With the job once a day, watching more than 25 pages in the whole app means each is read less than daily: raise the number, or run the job more often.
- The first reading tells nobody: there is nothing to differ from.
- A page that cannot be read, or that shows almost nothing without its scripts, keeps what was read last. After three failures in a row its watcher is told, once.
- Each reading counts against the watcher's own page limits, and the day's limit of everyone.
- "Changed" means the text differs. A page with a clock, a counter or an advertisement differs every time.

**Why a job, and no `slow` handler.** Nothing happens in the app when a page changes, so somebody has to look, on a schedule. The job bounds its own time: no page is started after 60 seconds (`TIME_BUDGET_SECONDS`), and one reading ends within `SCRAPE_TIMEOUT_SECONDS` (15). The outbox handler that tells the watcher waits for nothing, so its subscription is not `slow` ([Domain events and the outbox](../architecture.md#domain-events-and-the-outbox)).

### 1. Generate the module

```bash
pnpm new:module page_watches
```

It writes the module, its migration, its tests and the panel ([Adding a feature](../architecture.md#adding-a-feature)). The rest is edits to what it wrote.

### 2. The rules

In `apps/api/app/modules/page_watches/domain.py`, add `import hashlib` to the imports, and put these three lines where the one that imports `InvalidRequestError` is (ruff sorts imports in step 9):

```python
from app.kernel.errors import ConflictError, InvalidRequestError
from app.kernel.notices import NoticeKind
from app.kernel.web_address import web_address
```

Give `PageWatch` a last field:

```python
    url: str
```

and add at the end of the file:

```python
# What bounds the watching.
MAX_WATCHES_PER_USER = 20  # pages one user watches in one workspace
PAGES_PER_RUN = 25  # pages one run of the job reads, those tried longest ago first
UNREADABLE_AFTER = 3  # readings in a row that fail before the watcher is told, once

PAGE_CHANGED = NoticeKind("page_watches.changed", "A page you watch has changed")
PAGE_UNREADABLE = NoticeKind("page_watches.unreadable", "A page you watch cannot be read")


class TooManyWatchesError(ConflictError):
    default_message = "You watch as many pages here as one person may. Delete one first."


def clean_url(url: str) -> str:
    """The address in its one form, or a 400. Whether it may be requested is checked at every reading (SEC-01)."""
    address = web_address(url)
    if address is None:
        raise InvalidRequestError("Give the address of a web page, such as https://example.com/pricing.")
    return address


def fingerprint(markdown: str) -> str:
    """What is kept of a page: enough to see that its text changed, and nothing of the text."""
    return hashlib.sha256(markdown.encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class DuePage:
    """A watch the job has taken for this run: whose it is, and what was read last."""

    id: UUID
    url: str
    user_id: UUID
    external_user_id: str
    content_hash: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class PageWatchNews(DomainEvent):
    event_type: ClassVar[str] = "page_watches.news"
    page_watch_id: UUID
    changed: bool  # False: the page cannot be read
```

### 3. Storage

Replace `apps/api/app/modules/page_watches/ports.py`:

```python
"""PageWatches persistence port."""

from __future__ import annotations

from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.kernel.pagination import PageCursor
from app.kernel.tenancy import TenantContext
from app.modules.page_watches.domain import DuePage, PageWatch


class PageWatchesRepository(Protocol):
    """Tenant-scoped storage. Row-level security enforces the tenant again in the database."""

    def list(self, ctx: TenantContext, limit: int, after: PageCursor | None) -> list[PageWatch]: ...
    def create(self, ctx: TenantContext, name: str, url: str) -> PageWatch: ...
    def delete(self, ctx: TenantContext, item_id: UUID) -> bool: ...
    def count_mine(self, ctx: TenantContext) -> int: ...
    # For system work only: the job, and the handler that tells the watcher.
    def claim_due(self, now: datetime) -> DuePage | None: ...
    def record_reading(self, item_id: UUID, content_hash: str) -> bool: ...
    def record_failure(self, item_id: UUID) -> int: ...
    def find(self, item_id: UUID) -> PageWatch | None: ...
```

In `adapters.py`, add `from datetime import datetime` to the imports, import `DuePage` beside `PageWatch`, and give the column list and the row the address:

```python
_COLUMNS = "id, name, org_id, created_by, created_at, url"


def _row(row: dict[str, Any]) -> PageWatch:
    return PageWatch(row["id"], row["name"], row["org_id"], row["created_by"], row["created_at"], row["url"])
```

Replace the method `create`:

```python
    def create(self, ctx: TenantContext, name: str, url: str) -> PageWatch:
        org_id, owner_user_id = owner_columns(ctx)
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                f"""
                INSERT INTO app.page_watches (org_id, owner_user_id, created_by, name, url)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING {_COLUMNS}
                """,  # noqa: S608 - column list is a constant
                (org_id, owner_user_id, ctx.user_id, name, url),
            )
            row = cur.fetchone()
        if row is None:  # pragma: no cover
            raise RuntimeError("insert returned no row")
        return _row(row)
```

and add at the end of the class:

```python
    def count_mine(self, ctx: TenantContext) -> int:
        """How many the caller watches here. The lock makes two creates at once count each other."""
        tenant_sql, params = tenant_filter(ctx)
        with self._conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"page_watches:{ctx.user_id}",))
            cur.execute(
                f"SELECT count(*) FROM app.page_watches WHERE created_by = %s AND {tenant_sql}",  # noqa: S608
                (ctx.user_id, *params),
            )
            row = cur.fetchone()
        return int(row[0]) if row else 0

    def claim_due(self, now: datetime) -> DuePage | None:
        """The watch tried longest ago, marked as tried at ``now``, so that no run takes it twice; None when none is
        left. A watch of a deleted account, or of somebody who left its organization, rests."""
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                UPDATE app.page_watches AS watch SET checked_at = %(now)s
                FROM app.users AS watcher
                WHERE watcher.id = watch.created_by AND watch.id = (
                  SELECT w.id FROM app.page_watches AS w
                  JOIN app.users AS u ON u.id = w.created_by AND u.deleted_at IS NULL
                  WHERE (w.checked_at IS NULL OR w.checked_at < %(now)s)
                    AND (w.org_id IS NULL OR EXISTS (
                      SELECT 1 FROM app.organization_memberships AS m
                      WHERE m.org_id = w.org_id AND m.user_id = w.created_by))
                  ORDER BY w.checked_at NULLS FIRST, w.id
                  LIMIT 1 FOR UPDATE OF w SKIP LOCKED
                )
                RETURNING watch.id, watch.url, watch.created_by, watcher.clerk_user_id, watch.content_hash
                """,
                {"now": now},
            )
            row = cur.fetchone()
        if row is None:
            return None
        return DuePage(row["id"], row["url"], row["created_by"], row["clerk_user_id"], row["content_hash"])

    def record_reading(self, item_id: UUID, content_hash: str) -> bool:
        """False when the watch was deleted while its page was read."""
        with self._conn.cursor() as cur:
            cur.execute(
                "UPDATE app.page_watches SET content_hash = %s, failures = 0 WHERE id = %s", (content_hash, item_id)
            )
            return cur.rowcount == 1

    def record_failure(self, item_id: UUID) -> int:
        """The failures in a row, this one included; 0 for a watch that is gone."""
        with self._conn.cursor() as cur:
            cur.execute(
                "UPDATE app.page_watches SET failures = failures + 1 WHERE id = %s RETURNING failures", (item_id,)
            )
            row = cur.fetchone()
        return int(row[0]) if row else 0

    def find(self, item_id: UUID) -> PageWatch | None:
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(f"SELECT {_COLUMNS} FROM app.page_watches WHERE id = %s", (item_id,))  # noqa: S608
            row = cur.fetchone()
        return None if row is None else _row(row)
```

### 4. The use cases

Replace `apps/api/app/modules/page_watches/service.py`:

```python
"""PageWatches use cases."""

from __future__ import annotations

import time
from uuid import UUID

from app.kernel.application.tenant_writes import guarded_write, require_member
from app.kernel.authorization import authorize, is_allowed
from app.kernel.errors import (
    BudgetExceededError,
    DomainError,
    NotConfiguredError,
    NotFoundError,
    RateLimitedError,
)
from app.kernel.events import Delivered
from app.kernel.jobs import TIME_BUDGET_SECONDS, JobSummary
from app.kernel.notices import Notice, Notifier
from app.kernel.pagination import PageCursor, bounded_limit
from app.kernel.ports import Clock, Transactions, Tx
from app.kernel.tenancy import ContextKind, TenantContext
from app.modules.page_watches.domain import (
    MAX_WATCHES_PER_USER,
    PAGE_CHANGED,
    PAGE_UNREADABLE,
    PAGE_WATCH_CREATE,
    PAGE_WATCH_DELETE,
    PAGE_WATCH_READ,
    PAGES_PER_RUN,
    UNREADABLE_AFTER,
    Capabilities,
    DuePage,
    PageWatch,
    PageWatchCreated,
    PageWatchNews,
    TooManyWatchesError,
    clean_name,
    clean_url,
    fingerprint,
)
from app.modules.page_watches.ports import PageWatchesRepository
from app.modules.scrape.api import ScrapeService


class PageWatchesService:
    def __init__(
        self, tx: Transactions[PageWatchesRepository], scrape: ScrapeService, notifier: Notifier, clock: Clock
    ) -> None:
        self._tx = tx
        self._scrape = scrape
        self._notifier = notifier
        self._clock = clock

    def list(self, ctx: TenantContext, limit: int, after: PageCursor | None) -> list[PageWatch]:
        authorize(ctx, PAGE_WATCH_READ)
        with self._tx.as_tenant(ctx) as t:
            return t.repo.list(ctx, bounded_limit(limit), after)

    def capabilities(self, ctx: TenantContext) -> Capabilities:
        """The UI shows actions from this, never from a role: one flag per action a route enforces."""
        return Capabilities(create=is_allowed(ctx, PAGE_WATCH_CREATE), delete=is_allowed(ctx, PAGE_WATCH_DELETE))

    def create(self, ctx: TenantContext, name: str, url: str) -> PageWatch:
        authorize(ctx, PAGE_WATCH_CREATE)
        clean, address = clean_name(name), clean_url(url)
        with self._tx.as_tenant(ctx) as t:
            # Since the context was resolved: a removal is a 404, not an RLS error (TEN-05), and a downgrade to a
            # role without the create permission is a 403 (TEN-07).
            require_member(t, ctx, PAGE_WATCH_CREATE)
            if t.repo.count_mine(ctx) >= MAX_WATCHES_PER_USER:
                raise TooManyWatchesError()
            item = t.repo.create(ctx, clean, address)
            t.record(PageWatchCreated(page_watch_id=item.id, user_id=ctx.user_id, org_id=ctx.org_id, context=ctx.kind))
        return item

    def delete(self, ctx: TenantContext, item_id: UUID, request_id: str | None) -> None:
        def remove(t: Tx[PageWatchesRepository]) -> None:
            if not t.repo.delete(ctx, item_id):
                raise NotFoundError()

        guarded_write(
            self._tx,
            ctx,
            PAGE_WATCH_DELETE,
            target_type="page_watch",
            target_id=item_id,
            request_id=request_id,
            write=remove,
        )

    def check_due(self) -> JobSummary:
        """The job: read the pages tried longest ago, at most ``PAGES_PER_RUN`` of them, and say what changed.

        It bounds its time: no page is started after ``TIME_BUDGET_SECONDS``, and each read ends within
        ``SCRAPE_TIMEOUT_SECONDS``.
        """
        now = self._clock.now()
        deadline = time.monotonic() + TIME_BUDGET_SECONDS
        tried = changed = unreadable = 0
        while tried < PAGES_PER_RUN and time.monotonic() < deadline:
            with self._tx.as_system() as t:
                due = t.repo.claim_due(now)
            if due is None:
                break
            tried += 1
            # The watcher's own context, outside any organization: the permission and the limits are theirs.
            ctx = TenantContext(due.user_id, due.external_user_id, ContextKind.PERSONAL)
            try:
                page = self._scrape.read(ctx, due.url)
            except NotConfiguredError:
                raise  # reading is off, or a key was refused: the pages are not to blame
            except BudgetExceededError:
                break  # everyone's pages of the day are used up: the rest wait
            except RateLimitedError:
                continue  # this watcher's pages of the minute: this one waits for its next turn
            except DomainError:
                page = None
            if page is None or page.needs_javascript:
                unreadable += 1
                self._failed(due)
            else:
                changed += self._read(due, fingerprint(page.markdown))
        return {"tried": tried, "changed": changed, "unreadable": unreadable}

    def _read(self, due: DuePage, content_hash: str) -> bool:
        """Keep what was read. The first reading has nothing to differ from, so it tells nobody."""
        changed = due.content_hash is not None and due.content_hash != content_hash
        # The new hash and the event in one transaction: a crash loses neither.
        with self._tx.as_system() as t:
            if t.repo.record_reading(due.id, content_hash) and changed:
                t.record(PageWatchNews(page_watch_id=due.id, changed=True))
        return changed

    def _failed(self, due: DuePage) -> None:
        """The last reading stays. After ``UNREADABLE_AFTER`` failures in a row the watcher is told, once."""
        with self._tx.as_system() as t:
            if t.repo.record_failure(due.id) == UNREADABLE_AFTER:
                t.record(PageWatchNews(page_watch_id=due.id, changed=False))

    def tell(self, delivered: Delivered[PageWatchNews]) -> None:
        """Outbox handler. A watch deleted meanwhile tells nobody, and the event's key tells nothing twice."""
        news = delivered.event
        with self._tx.as_system() as t:
            watch = t.repo.find(news.page_watch_id)
        if watch is None:
            return
        kind = PAGE_CHANGED if news.changed else PAGE_UNREADABLE
        self._notifier.notify(
            Notice(
                user_id=watch.created_by,
                org_id=watch.org_id,
                kind=kind.name,
                title=kind.label,
                body=watch.name,
                link="/page-watches",
                key=f"{kind.name}:{delivered.id}",
            )
        )
```

### 5. Wire it

In `module.py`, add these imports (ruff sorts them in step 9), and `Subscription` beside `Contribution` and `Kernel`:

```python
from app.kernel.jobs import Job
from app.modules.page_watches.domain import PAGE_CHANGED, PAGE_UNREADABLE, PageWatchNews
from app.modules.scrape.api import ScrapeService
```

Start the builder like this:

```python
def build_page_watches(kernel: Kernel, auth: AuthDeps, scrape: ScrapeService) -> PageWatchesModule:
    service = PageWatchesService(kernel.transactions(PgPageWatchesRepository), scrape, kernel.notifier, kernel.clock)
```

and in `Contribution(...)`, replace the commented example of an outbox handler with:

```python
        notice_kinds=[PAGE_CHANGED, PAGE_UNREADABLE],
        subscriptions=[Subscription(PageWatchNews, "page_watches.tell", service.tell)],
        jobs=[
            Job(
                name="check-watched-pages",
                description="Reads the watched pages again and tells their watchers what changed",
                schedule="0 6 * * *",
                run=service.check_due,
            )
        ],
```

In `apps/api/app/bootstrap.py`, hand the builder the page reader: `build_page_watches(kernel, identity.auth, scrape.service)`.

In `apps/api/app/doctor.py`, a job records `page_watches.news`, so add this line to `WORKER_EVENT_TYPES`:

```python
        "page_watches.news": "the job that reads the watched pages (PageWatchesService.check_due)",
```

### 6. The HTTP API

In `routes.py`, add `field_validator` to the import from `pydantic`, `clean_url` to the names imported from the module's `domain`, and these two imports:

```python
from app.kernel.errors import InvalidRequestError
from app.kernel.web_address import MAX_ADDRESS_LENGTH
```

add `409` to the errors of a create:

```python
CREATE_ERRORS = errors(400, 401, 403, 409, 429, 503)
```

give `PageWatch` a field `url: str` (after `name`) and `from_record` the line `url=record.url,`, give `PageWatchCreate` its second field, checked there so that the answer names it and the page can show the message beside it:

```python
    url: str = Field(min_length=1, max_length=MAX_ADDRESS_LENGTH)

    @field_validator("url")
    @classmethod
    def _web_address(cls, value: str) -> str:
        try:
            return clean_url(value)
        except InvalidRequestError as exc:
            raise ValueError(exc.public_message) from None
```

and, in both places that create, call `service.create(ctx, body.name, body.url)`.

### 7. The database

In the new migration (`supabase/migrations/*_page_watches.sql`), add these columns inside `CREATE TABLE`, before its `CONSTRAINT`. The default is there for rows written without the API, as the generated page-plan test writes them:

```sql
  url           text NOT NULL DEFAULT '' CHECK (length(url) <= 2048),  -- the API requires one
  content_hash  text CHECK (length(content_hash) = 64),  -- NULL until the page was first read
  checked_at    timestamptz,  -- when the job last tried it
  failures      integer NOT NULL DEFAULT 0,  -- readings in a row that failed
```

after its two page indexes add:

```sql
CREATE INDEX page_watches_due_idx ON app.page_watches (checked_at NULLS FIRST, id);
```

and replace the comment "Nothing for the worker role" with what the job and the handler need:

```sql
-- The job reads every watch and writes what it found; the handler reads the watch it tells about. Nothing else.
GRANT SELECT ON app.page_watches TO app_worker;
GRANT UPDATE (content_hash, checked_at, failures) ON app.page_watches TO app_worker;
CREATE POLICY page_watches_worker_select ON app.page_watches FOR SELECT TO app_worker USING (true);
CREATE POLICY page_watches_worker_update ON app.page_watches FOR UPDATE TO app_worker
  USING (true) WITH CHECK (true);
```

In `vercel.json`, add the job to `crons`:

```json
    {
      "path": "/api/v1/jobs/check-watched-pages",
      "schedule": "0 6 * * *"
    },
```

### 8. The page

In `apps/web/src/lib/api/client.ts`, `createPageWatch` takes the whole body: its second parameter becomes `body: Schemas["PageWatchCreate"]`, and both of its `body: { name }` become `body`.

In `features/page-watches/page-watches-panel.tsx`, let the errors name both fields:

```tsx
const NO_ERRORS: FormErrors<"name" | "url"> = { fields: {}, form: null };
```

keep the address beside the name:

```tsx
  const [url, setUrl] = useState("");
```

send both:

```tsx
  const create = useAction((body: { name: string; url: string }) => {
    setErrors(NO_ERRORS);
    panel.clear();
    return api.createPageWatch(orgId, body, keys.keyFor(JSON.stringify(body)));
  });
```

In `onCreate`, run `create.run({ name: trimmed, url: url.trim() })`, add `setUrl("");` after `setName("");`, and place the server's messages with `inputErrors(result.error, ["name", "url"], "name")`: the API names the address when it refuses it, and a refusal that names no field stays with the name. Put this field before the one for the name:

```tsx
          <TextField
            label="Address of the page"
            value={url}
            onChange={setUrl}
            error={errors.fields.url}
            type="url"
            autoComplete="off"
          />
```

and show the address in each row, after the name:

```tsx
              <span className="muted">{item.url}</span>
```

In `page-watches-panel.test.tsx`, give the item of the fixtures a `url`, and expect both fields to be sent:

```tsx
    expect(api.createPageWatch).toHaveBeenCalledWith(null, { name: "First", url: "" }, expect.any(String));
```

```tsx
    expect(api.createPageWatch).toHaveBeenCalledWith(null, { name: fits, url: "" }, expect.any(String));
```

and add a case beside "shows a name the server rejects next to the field", for the address:

```tsx
  it("shows what the server says about the address next to it", async () => {
    const message = "Give the address of a web page.";
    api.createPageWatch.mockRejectedValue(
      new ApiError(422, "VALIDATION_FAILED", "The request body or parameters are invalid.", "req_1", {
        fieldErrors: [{ location: "body", field: "url", message, type: "value_error" }],
      }),
    );
    render(<PageWatchesPanel />);
    await userEvent.type(await screen.findByLabelText("Name"), "First");
    await userEvent.click(screen.getByRole("button", { name: "Create" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(message);
    expect(screen.getByLabelText("Address of the page")).toHaveAttribute("aria-invalid", "true");
  });
```

Create `apps/web/src/app/page-watches/page.tsx`:

```tsx
import { PageWatchesPanel } from "@/features/page-watches";

export const metadata = { title: "Watched pages" };

export default function PageWatchesPage() {
  return <PageWatchesPanel />;
}
```

and add it to the list in `ui/tools-menu.tsx`:

```tsx
  { href: "/page-watches", label: "Watched pages" },
```

### 9. The tests

The generated tests create watches with a name only. Give them an address (the first command leaves the job's test, added below, alone; run it before you create that file):

```bash
perl -pi -e 's#json=\{"name":#json={"url": "https://example.com/article", "name":#g' apps/api/tests/integration/test_page_watches*.py
perl -pi -e 's#json=\{"name":#json={"url": "https://example.com/article", "name":#g if /page-watches/' apps/api/tests/integration/test_contract_conformance.py
```

Some tests list everything the app has, so that nothing is added by accident. Add `("check-watched-pages", "0 6 * * *"),` to `JOBS` and `"page_watches.news": ["page_watches.tell"],` to `HANDLERS` in `tests/unit/test_composition_contributions.py`; `"check-watched-pages",` to the job names in `tests/integration/test_outbox_jobs.py`; `"page_watches",` to the modules in `tests/unit/test_doctor.py`; and what the worker reaches to `tests/integration/test_rls.py`:

```python
WORKER_REACHES |= {"page_watches": {"SELECT", "UPDATE"}}
```

Then the job's own test, `apps/api/tests/integration/test_page_watches_job.py`:

```python
"""The job that reads the watched pages, and what it tells."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from app.kernel.notices import Notice
from app.kernel.tenancy import Role
from app.modules.identity.domain import ExternalMembership
from app.modules.page_watches import service
from tests.conftest import Harness, superuser_query

pytestmark = pytest.mark.db

ARTICLE = "https://example.com/article"  # the mock serves it, the same every time
MISSING = "https://example.com/nowhere"  # the mock has no such page


class Told:
    def __init__(self) -> None:
        self.notices: list[Notice] = []

    def notify(self, notice: Notice) -> None:
        self.notices.append(notice)


@pytest.fixture
def told() -> Told:
    return Told()


@pytest.fixture
def harness(make_harness: Callable[..., Harness], told: Told) -> Harness:
    return make_harness(notifier=told)


def watch(harness: Harness, url: str = ARTICLE, name: str = "Pricing") -> Any:
    return harness.container.page_watches.service.create(harness.context("user_a"), name, url)


def a_day_later(harness: Harness) -> dict[str, Any]:
    """One run of the job, then the handlers of what it recorded."""
    harness.clock.advance(days=1)
    summary = harness.container.kernel.jobs.get("check-watched-pages").run()
    harness.container.kernel.outbox.drain()
    return dict(summary)


def the_page_was_different(harness: Harness) -> None:
    """As if the page read last time had held other words: the mock always serves the same."""
    superuser_query(harness.database_url, "UPDATE app.page_watches SET content_hash = repeat('0', 64) RETURNING id")


def test_the_first_reading_tells_nobody_and_a_change_tells_the_watcher_once(harness: Harness, told: Told) -> None:
    item = watch(harness)

    assert a_day_later(harness) == {"tried": 1, "changed": 0, "unreadable": 0}
    assert a_day_later(harness) == {"tried": 1, "changed": 0, "unreadable": 0}
    assert told.notices == []

    the_page_was_different(harness)
    assert a_day_later(harness) == {"tried": 1, "changed": 1, "unreadable": 0}
    a_day_later(harness)

    assert [(n.user_id, n.kind, n.title, n.body, n.link) for n in told.notices] == [
        (item.created_by, "page_watches.changed", "A page you watch has changed", "Pricing", "/page-watches")
    ]


def test_a_page_that_cannot_be_read_is_told_once_after_three_tries(harness: Harness, told: Told) -> None:
    watch(harness, MISSING)

    a_day_later(harness)
    a_day_later(harness)
    assert told.notices == []
    for _ in range(3):
        assert a_day_later(harness) == {"tried": 1, "changed": 0, "unreadable": 1}

    assert [(n.kind, n.body) for n in told.notices] == [("page_watches.unreadable", "Pricing")]


def test_what_is_no_address_is_refused_by_name_of_its_field(harness: Harness) -> None:
    refused = harness.client.post(
        "/api/v1/page-watches", json={"name": "Pricing", "url": "pricing"}, headers=harness.login("user_a")
    )

    assert (refused.status_code, refused.json()["code"]) == (422, "VALIDATION_FAILED")
    assert [error["loc"] for error in refused.json()["errors"]] == [["body", "url"]]


def test_an_address_that_is_never_requested_counts_as_unreadable(harness: Harness) -> None:
    watch(harness, "http://127.0.0.1/admin")

    assert a_day_later(harness) == {"tried": 1, "changed": 0, "unreadable": 1}


def test_a_user_watches_so_many_pages_and_a_run_reads_so_many(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service, "MAX_WATCHES_PER_USER", 2)
    monkeypatch.setattr(service, "PAGES_PER_RUN", 1)
    headers = harness.login("user_a")
    for name in ("first", "second"):
        watch(harness, name=name)

    refused = harness.client.post("/api/v1/page-watches", json={"name": "third", "url": ARTICLE}, headers=headers)
    assert (refused.status_code, refused.json()["code"]) == (409, "CONFLICT")

    assert a_day_later(harness)["tried"] == 1
    assert a_day_later(harness)["tried"] == 1
    unread = superuser_query(harness.database_url, "SELECT count(*) FROM app.page_watches WHERE content_hash IS NULL")
    assert unread == [(0,)]  # the second run read the one the first left


def test_a_watch_deleted_before_its_news_is_delivered_tells_nobody(harness: Harness, told: Told) -> None:
    item = watch(harness)
    a_day_later(harness)
    the_page_was_different(harness)
    harness.clock.advance(days=1)
    harness.container.kernel.jobs.get("check-watched-pages").run()  # records the event, delivers nothing

    harness.container.page_watches.service.delete(harness.context("user_a"), item.id, None)
    harness.container.kernel.outbox.drain()

    assert told.notices == []


def test_the_watch_of_somebody_who_left_the_organization_rests(harness: Harness) -> None:
    harness.directory.set("user_a", [ExternalMembership("org_watchers", Role.MEMBER)])
    ctx = harness.context("user_a", "org_watchers")
    harness.container.page_watches.service.create(ctx, "Theirs", ARTICLE)
    superuser_query(harness.database_url, "DELETE FROM app.organization_memberships RETURNING user_id")

    assert a_day_later(harness)["tried"] == 0
```

Run them:

```bash
pnpm contracts
cd apps/api && uv run ruff check --fix app tests && uv run ruff format app tests && uv run mypy
uv run pytest --require-db tests/integration/test_page_watches*.py tests/integration/test_contract_conformance.py \
  tests/integration/test_rls.py tests/integration/test_outbox_jobs.py tests/integration/test_policy_plans.py \
  tests/unit/test_composition_contributions.py tests/unit/test_doctor.py tests/architecture
cd ../.. && pnpm --filter web exec tsc --noEmit -p tsconfig.json
pnpm --filter web exec vitest run src/features/page-watches
pnpm db:migrate
```

On your machine the job runs by hand: `cd apps/api && uv run python -m app.cli job check-watched-pages`.
