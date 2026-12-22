# Recipes

How to combine features, for a coding agent that has never seen this repository. A recipe says what the user gets, which features to keep, what already works together, what is left to write and how to test it. What each feature does is in its guide, which the recipe links; [the index](README.md) lists them all.

## Before a recipe

- **Keep the features** when you create an app: add `--with <names>` to `init-template`, run as in the [quick start](../../README.md#quick-start). What a feature needs comes with it. An app made earlier takes a feature by a merge of the template's newer state ([Take a feature](README.md#take-a-feature)); `pnpm --silent pack:show <name> --summary`, in a clone of this repository, lists what a feature is made of.
- **Apart from Clerk, no account of a provider is needed to try one.** The models, the search, the page reader and the file store each have a mock, and the mock is the default (`LLM_MODE`, `WEBSEARCH_MODE`, `SCRAPE_MODE`, `FILES_MODE`). Run the app as in [setup](../setup.md); signing in needs Clerk.
- **In production** every mode is `live` or `disabled`: `mock` and `sandbox` are refused there, and `live` is refused anywhere else. `sandbox` below means a real provider on your machine or a preview.
- **Tests:** `cd apps/api && uv run pytest --require-db <files>` needs the local PostgreSQL (`pnpm db:up`); the web's are `pnpm --filter web exec vitest run <paths>`. Before you say that something works, follow [AGENTS.md](../../AGENTS.md), "Verify before claiming anything works".
- **The assistant only reads.** A tool that changes something is not a recipe here.

## Chat with your documents

**The user gets** a page to upload files (`/files`), a knowledge base to put them in (`/knowledge`) and a chat that looks in it and answers from what it finds (`/assistant`).

**Keep** `--with assistant,rag`. `rag` brings `llm` and `files`.

**Wired already:**

- The assistant has the tools `search_knowledge` (the passages of the workspace it is in that are nearest the question, each with its document's title), `list_files` and `read_file` ([Assistant](assistant.md), [Knowledge base](rag.md), [Files](files.md)).
- A file is read in the background after its upload, and a document added while its file is still being read waits, then goes on by itself.
- Files and documents belong to a person or an organization, and the database enforces it. Conversations belong to one person.
- With `notifications` kept, whoever uploaded a file or added a document is told "A file could not be read" (`files.file_failed`), "A document can be searched" (`rag.document_ready`) and "A document could not be added" (`rag.document_failed`).
- With `outgoing-webhooks` kept, the endpoints are sent `file.ready`, `file.failed`, `file.deleted`, `knowledge.document_ready` and `knowledge.document_failed`, with IDs, and a failure's code ([Outgoing webhooks](outgoing-webhooks.md)).

**Left to write:** your own instructions, in `ASSISTANT_INSTRUCTIONS` (who the app serves, what to help with). The assistant is asked to cite documents by their title; the numbered citations `[1]` are those of the Ask box on `/knowledge`.

**For real use:** an embedding model and a chat model ([Knowledge base](rag.md#settings)), a file store ([Files](files.md#set-up-a-store)), and the job `drain-outbox` every minute if your plan allows it: a step that failed waits for it ([Scheduled jobs](../operations.md#scheduled-jobs)).

**Test it.** The packs bring their tests (`apps/api/tests/*/test_rag_*.py`, `test_assistant_*.py`, `test_files_*.py`). In an app that keeps `notifications` and `outgoing-webhooks` too, `apps/api/tests/integration/test_packs_together.py` goes the whole way once, with the mocks: an upload to an organization, the knowledge base, a question to the assistant, the notice, the signed webhook, the tokens counted to the member, and nothing of it for another organization. By hand with the mock: upload a file, add it on `/knowledge`, and ask the assistant "Search the knowledge base for <a word of the file>"; it calls `search_knowledge`, and the mock repeats what the tool returned.

## An assistant that searches the web and reads pages

**The user gets** a chat that looks something up on the web, opens what it found, and answers, showing each step and the addresses it used.

**Keep** `--with assistant,websearch,scrape`.

**Wired already:** the assistant has the tools `web_search` and `read_web_page` ([Web search](websearch.md), [Reading web pages](scrape.md)). Their limits are the user's, as on their own pages. A page is opened only if the user wrote its address, or an earlier result of the conversation held it, so text from outside cannot make the model send away what it read ([which addresses a tool may open](assistant.md#which-addresses-a-tool-may-open)).

**Left to write:** nothing for the chat itself. Choose the search provider first: **the assistant stores what its tools returned, in the conversation, and Brave's and Exa's terms do not allow storing results. Use Tavily (`WEBSEARCH_PROVIDER=tavily`), or get your provider's permission** ([what the terms say](websearch.md#what-the-providers-terms-say-about-keeping-results)). Tell your users that their questions reach the search provider.

**For real use:** `WEBSEARCH_MODE=live` with `WEBSEARCH_API_KEY`, `SCRAPE_MODE=live` (the default `SCRAPE_PROVIDER=direct` needs no key), and a chat model (`LLM_MODE=live`, [Assistant](assistant.md#settings)). On your machine or a preview, `sandbox` in place of `live`.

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

**Wired already:** `/knowledge` adds a web page by its address, and so does `POST /api/v1/rag/pages` with `{"url": "https://..."}` ([Knowledge base](rag.md#http)). The page is fetched under the protections and limits of [page reading](scrape.md): no request to your own network, `robots.txt`, the user's pages a minute. A page that shows almost nothing without scripts, or holds no text, is refused.

**Left to write:** a whole site. `ScrapeService.list_pages(ctx, url)` gives the addresses a site names, and `KnowledgeService.add_page(ctx, url)` adds one. Each waits for the site and counts against the user's pages a minute, so add them from a job or a `slow=True` outbox handler, a few at a time, never in the request. That works for a person's own knowledge base, whose context a job can build from the user alone. For an organization's it needs the member's role as it is now, read from the membership, and nothing offers that outside a request today ([Assistant](assistant.md#from-another-module-or-a-job), "From another module, or a job"): never build an organization's context with a role you chose yourself, as that passes the permission checks for somebody who may have been removed. A page added again with the same text is found, not added twice; a changed page is added as a new document, so delete the old one. Nothing reads a page again by itself: to do it on a schedule, start from [the recipe below](#tell-me-when-this-page-changes).

**Test it.** `apps/api/tests/integration/test_rag_*.py` hold the cases of a page added by its address. By hand with the mocks: add `https://example.com/article` on `/knowledge`, then search for a word of the article.

## Tell me when this page changes

A worked example, with all its code: a user gives the address of a page and a name; once a day a job reads the page, and when its text is no longer what it was, the user gets a notice in the app. It is a module with a table of its own, a job, the `ScrapeService` and a notice. `pnpm test:recipe` puts every block below into a fresh copy of this repository and runs the checks.

**Keep** `--with scrape,notifications`. Without `notifications` the code is the same, and the notice goes nowhere.

**What bounds it:**

- A person watches at most 20 pages in a workspace (`MAX_WATCHES_PER_USER`); one more is a `409`.
- A member deletes the watches they made, an administrator of the organization anyone's.
- A run reads at most 25 pages (`PAGES_PER_RUN`), those tried longest ago first. With the job once a day, watching more than 25 pages in the whole app means each is read less than daily: raise the number, or run the job more often. The job's summary counts what a run left unread (`left`).
- The first reading tells nobody: there is nothing to differ from.
- A page that cannot be read, its site gone or too slow included, or that shows almost nothing without its scripts, keeps what was read last. After three failures in a row its watcher is told, once. The price: an outage of the app's own network, or a Firecrawl that hangs instead of refusing, counts against the pages.
- A provider that cannot answer (`ProviderUnavailableError`) is not the page's failure: nothing is counted against the watch, which waits its turn behind the others, and the run goes on. Three such pages in a row end the run (`PROVIDER_FAILURES_THAT_END_A_RUN`): then no page can be read just now. Watches that are due alike are taken in a random order, so a page the provider always fails on neither ends every run nor keeps another page waiting.
- Each reading counts against the watcher's own page limits, of a minute and of a day, and against everyone's limit of a day. A page refused for a limit is not lost: it keeps its place and a later run takes it first. At a limit of one watcher, their other pages wait with it and everyone else's are still read; everyone's limit ends the run.
- Two runs at once are safe: one change is told once.
- When an account is deleted, its own watches go. Those it made for an organization stay, unread, until an administrator deletes them.
- "Changed" means the text differs. A page with a clock, a counter or an advertisement differs every time.

**Why a job, and no `slow` handler.** Nothing happens in the app when a page changes, so somebody has to look, on a schedule. The job bounds its own time: no page is started after 60 seconds (`TIME_BUDGET_SECONDS`), and one reading ends within `SCRAPE_TIMEOUT_SECONDS` (15). Neither outbox handler waits for anything, so neither subscription is `slow` ([Domain events and the outbox](../architecture.md#domain-events-and-the-outbox)).

### 1. Generate the module

```bash
pnpm new:module page_watches
```

It writes the module, its migration, its tests and the panel ([Adding a feature](../architecture.md#adding-a-feature)). The rest is edits to what it wrote.

### 2. The rules

In `apps/api/app/modules/page_watches/domain.py`, add `import hashlib` to the imports, `is_allowed` to the names imported from `app.kernel.authorization` and `TenantContext` to those from `app.kernel.tenancy`, and put these three lines where the one that imports `InvalidRequestError` is (ruff sorts imports in step 9):

```python
from app.kernel.errors import ConflictError, InvalidRequestError
from app.kernel.notices import NoticeKind
from app.kernel.web_address import web_address
```

Every member may delete a watch they made: in `PAGE_WATCH_DELETE`, `org_roles=ADMIN_ONLY` becomes `org_roles=ALL_ROLES`. Deleting anyone's is a second permission, added below. Give `PageWatch` a last field:

```python
    url: str
```

and add at the end of the file:

```python
# Every member holds PAGE_WATCH_DELETE, above, and may use it on what they made; this one is for anyone's.
PAGE_WATCH_DELETE_ANY = Permission("page_watch:delete_any", personal=True, org_roles=ADMIN_ONLY)

# What bounds the watching.
MAX_WATCHES_PER_USER = 20  # pages one user watches in one workspace
PAGES_PER_RUN = 25  # pages one run of the job reads, those tried longest ago first
UNREADABLE_AFTER = 3  # readings in a row that fail before the watcher is told, once
PROVIDER_FAILURES_THAT_END_A_RUN = 3  # pages in a row that the provider cannot read: it is not answering

PAGE_CHANGED = NoticeKind("page_watches.changed", "A page you watch has changed")
PAGE_UNREADABLE = NoticeKind("page_watches.unreadable", "A page you watch cannot be read")


class TooManyWatchesError(ConflictError):
    default_message = "You watch as many pages here as one person may. Delete one first."


def may_delete(ctx: TenantContext, *, created_by: UUID) -> bool:
    """A watch of one's own, or anyone's for who may delete any."""
    return is_allowed(ctx, PAGE_WATCH_DELETE_ANY) or (
        created_by == ctx.user_id and is_allowed(ctx, PAGE_WATCH_DELETE)
    )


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
    tried_before: datetime | None  # when it was tried before this run took it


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

from collections.abc import Collection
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
    def maker(self, ctx: TenantContext, item_id: UUID) -> UUID | None: ...
    # For system work only: the job and the two handlers.
    def claim_due(self, now: datetime, waiting: Collection[UUID]) -> DuePage | None: ...
    def release(self, item_id: UUID, now: datetime, tried_before: datetime | None) -> None: ...
    def count_due(self, now: datetime) -> int: ...
    def record_reading(self, item_id: UUID, claimed_hash: str | None, content_hash: str) -> bool: ...
    def record_failure(self, item_id: UUID, now: datetime) -> int: ...
    def find(self, item_id: UUID) -> PageWatch | None: ...
    def delete_personal(self, user_id: UUID) -> None: ...
```

In `adapters.py`, add `from collections.abc import Collection` and `from datetime import datetime` to the imports, import `DuePage` beside `PageWatch`, give the column list and the row the address, and say once which watches are due:

```python
_COLUMNS = "id, name, org_id, created_by, created_at, url"
# The watches a run at ``now`` may still read: not tried in it, the watcher's account live, and, in an organization,
# the watcher still a member.
_DUE = """
    FROM app.page_watches AS w
    JOIN app.users AS u ON u.id = w.created_by AND u.deleted_at IS NULL
    WHERE (w.checked_at IS NULL OR w.checked_at < %(now)s)
      AND (w.org_id IS NULL OR EXISTS (
        SELECT 1 FROM app.organization_memberships AS m WHERE m.org_id = w.org_id AND m.user_id = w.created_by))
"""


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

    def maker(self, ctx: TenantContext, item_id: UUID) -> UUID | None:
        """Who made a watch of this workspace; None when it has none with this ID."""
        tenant_sql, params = tenant_filter(ctx)
        with self._conn.cursor() as cur:
            cur.execute(
                f"SELECT created_by FROM app.page_watches WHERE id = %s AND {tenant_sql}",  # noqa: S608
                (item_id, *params),
            )
            row = cur.fetchone()
        return None if row is None else row[0]

    def claim_due(self, now: datetime, waiting: Collection[UUID]) -> DuePage | None:
        """The watch tried longest ago that is not one of the ``waiting`` users', by chance among those alike, marked
        as tried at ``now`` so that this run does not take it again; None when none is left. A run started meanwhile may
        take it too: ``record_reading`` settles that."""
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                f"""
                WITH due AS MATERIALIZED (
                  SELECT w.id, w.checked_at {_DUE}
                    AND w.created_by <> ALL(%(waiting)s::uuid[])
                  ORDER BY w.checked_at NULLS FIRST, random()
                  LIMIT 1 FOR UPDATE OF w SKIP LOCKED
                )
                UPDATE app.page_watches AS watch SET checked_at = %(now)s
                FROM due, app.users AS watcher
                WHERE watch.id = due.id AND watcher.id = watch.created_by
                RETURNING watch.id, watch.url, watch.created_by, watcher.clerk_user_id, watch.content_hash,
                  due.checked_at AS tried_before
                """,  # noqa: S608 - _DUE is a constant
                {"now": now, "waiting": list(waiting)},
            )
            row = cur.fetchone()
        if row is None:
            return None
        return DuePage(
            row["id"], row["url"], row["created_by"], row["clerk_user_id"], row["content_hash"], row["tried_before"]
        )

    def release(self, item_id: UUID, now: datetime, tried_before: datetime | None) -> None:
        """Gives back a watch that was claimed at ``now`` and not read, so that it keeps its place."""
        with self._conn.cursor() as cur:
            cur.execute(
                "UPDATE app.page_watches SET checked_at = %s WHERE id = %s AND checked_at = %s",
                (tried_before, item_id, now),
            )

    def count_due(self, now: datetime) -> int:
        with self._conn.cursor() as cur:
            cur.execute(f"SELECT count(*) {_DUE}", {"now": now})  # noqa: S608
            row = cur.fetchone()
        return int(row[0]) if row else 0

    def record_reading(self, item_id: UUID, claimed_hash: str | None, content_hash: str) -> bool:
        """Writes only where the row still holds what this run claimed. False when it was deleted while its page was
        read, or another run wrote first."""
        with self._conn.cursor() as cur:
            cur.execute(
                "UPDATE app.page_watches SET content_hash = %s, failures = 0 "
                "WHERE id = %s AND content_hash IS NOT DISTINCT FROM %s",
                (content_hash, item_id, claimed_hash),
            )
            return cur.rowcount == 1

    def record_failure(self, item_id: UUID, now: datetime) -> int:
        """Counts a failure for the run that claimed the watch at ``now``. The failures in a row, this one included;
        0, and nothing counted, when a later run has claimed it or it is gone."""
        with self._conn.cursor() as cur:
            cur.execute(
                "UPDATE app.page_watches SET failures = failures + 1 WHERE id = %s AND checked_at = %s "
                "RETURNING failures",
                (item_id, now),
            )
            row = cur.fetchone()
        return int(row[0]) if row else 0

    def find(self, item_id: UUID) -> PageWatch | None:
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(f"SELECT {_COLUMNS} FROM app.page_watches WHERE id = %s", (item_id,))  # noqa: S608
            row = cur.fetchone()
        return None if row is None else _row(row)

    def delete_personal(self, user_id: UUID) -> None:
        with self._conn.cursor() as cur:
            cur.execute("DELETE FROM app.page_watches WHERE owner_user_id = %s", (user_id,))
```

### 4. The use cases

Replace `apps/api/app/modules/page_watches/service.py`:

```python
"""PageWatches use cases."""

from __future__ import annotations

import time
from datetime import datetime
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
from app.modules.identity.api import UserDeleted
from app.modules.page_watches.domain import (
    MAX_WATCHES_PER_USER,
    PAGE_CHANGED,
    PAGE_UNREADABLE,
    PAGE_WATCH_CREATE,
    PAGE_WATCH_DELETE,
    PAGE_WATCH_DELETE_ANY,
    PAGE_WATCH_READ,
    PAGES_PER_RUN,
    PROVIDER_FAILURES_THAT_END_A_RUN,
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
from app.modules.scrape.api import OwnDayUsedUpError, ProviderUnavailableError, ScrapeService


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
        """The UI shows actions from this, never from a role. ``delete`` says whether anyone's watch may be deleted;
        each watch says whether it may (``may_delete``)."""
        return Capabilities(create=is_allowed(ctx, PAGE_WATCH_CREATE), delete=is_allowed(ctx, PAGE_WATCH_DELETE_ANY))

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
        """A member deletes the watches they made; who may delete anyone's (PAGE_WATCH_DELETE_ANY), any."""
        authorize(ctx, PAGE_WATCH_DELETE)  # what the route declares, and every member holds
        with self._tx.as_tenant(ctx) as t:
            maker = t.repo.maker(ctx, item_id)  # who made a watch never changes, so it may be read ahead

        def remove(t: Tx[PageWatchesRepository]) -> None:
            if maker is None or not t.repo.delete(ctx, item_id):
                raise NotFoundError()

        guarded_write(
            self._tx,
            ctx,
            PAGE_WATCH_DELETE if maker in (None, ctx.user_id) else PAGE_WATCH_DELETE_ANY,
            target_type="page_watch",
            target_id=item_id,
            request_id=request_id,
            write=remove,
        )

    def check_due(self) -> JobSummary:
        """The job: read the pages tried longest ago, at most ``PAGES_PER_RUN`` of them, and say what changed.

        It bounds its time: no page is started after ``TIME_BUDGET_SECONDS``, and each read ends within
        ``SCRAPE_TIMEOUT_SECONDS``. A watch that is not read (its watcher's limit of a minute or of a day, everyone's
        limit of a day, reading switched off) keeps its place, so that a later run takes it first. One that the
        provider could not read is not counted against it and waits its turn behind the others. Any other page that
        cannot be read, its site gone or too slow included, counts against its watch.
        """
        now = self._clock.now()
        deadline = time.monotonic() + TIME_BUDGET_SECONDS
        waiting: set[UUID] = set()  # watchers who met a limit of their own: their other pages wait too
        tried = changed = unreadable = 0
        unanswered = 0  # pages in a row that the provider could not read
        while tried < PAGES_PER_RUN and time.monotonic() < deadline:
            with self._tx.as_system() as t:
                due = t.repo.claim_due(now, waiting)
            if due is None:
                break
            # The watcher's own context, outside any organization: the permission and the limits are theirs.
            ctx = TenantContext(due.user_id, due.external_user_id, ContextKind.PERSONAL)
            try:
                page = self._scrape.read(ctx, due.url)
            except NotConfiguredError:
                self._release(due, now)
                raise  # reading is off, or a key was refused: the pages are not to blame
            except OwnDayUsedUpError:
                self._release(due, now)
                waiting.add(due.user_id)  # this watcher's pages of the day: everyone else has their own
                continue
            except BudgetExceededError:
                self._release(due, now)
                break  # everyone's pages of the day are used up
            except RateLimitedError:
                self._release(due, now)
                waiting.add(due.user_id)
                continue
            except ProviderUnavailableError:
                # Nothing says that the page is at fault, so nothing is counted against it. Nor is it given back: it
                # would be first at the next run, and a page the provider always fails on would end that one too.
                tried += 1
                unanswered += 1
                if unanswered == PROVIDER_FAILURES_THAT_END_A_RUN:
                    break
                continue
            except DomainError:
                page = None
            unanswered = 0
            tried += 1
            if page is None or page.needs_javascript:
                unreadable += 1
                self._failed(due, now)
            else:
                changed += self._read(due, fingerprint(page.markdown))
        with self._tx.as_system() as t:
            left = t.repo.count_due(now)
        return {"tried": tried, "changed": changed, "unreadable": unreadable, "left": left}

    def _release(self, due: DuePage, now: datetime) -> None:
        with self._tx.as_system() as t:
            t.repo.release(due.id, now, due.tried_before)

    def _read(self, due: DuePage, content_hash: str) -> bool:
        """Keep what was read, and say so when it differs. The first reading has nothing to differ from."""
        changed = due.content_hash is not None and due.content_hash != content_hash
        # The new hash and the event in one transaction: a crash loses neither. The hash is written only over the one
        # this run claimed, so of two runs that read one change, one tells it.
        with self._tx.as_system() as t:
            kept = t.repo.record_reading(due.id, due.content_hash, content_hash)
            if kept and changed:
                t.record(PageWatchNews(page_watch_id=due.id, changed=True))
        return kept and changed

    def _failed(self, due: DuePage, now: datetime) -> None:
        """The last reading stays. After ``UNREADABLE_AFTER`` failures in a row the watcher is told, once. Of two runs
        that try one page at once, the one that claimed it last counts it."""
        with self._tx.as_system() as t:
            if t.repo.record_failure(due.id, now) == UNREADABLE_AFTER:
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

    def forget_user(self, delivered: Delivered[UserDeleted]) -> None:
        """Outbox handler for a deleted account: the watches only they could see go with it. Those they made for an
        organization stay, unread, for an administrator to delete."""
        with self._tx.as_system() as t:
            t.repo.delete_personal(delivered.event.user_id)
```

### 5. Wire it

In `module.py`, add these imports (ruff sorts them in step 9), and `Subscription` beside `Contribution` and `Kernel`:

```python
from app.kernel.jobs import Job
from app.modules.identity.api import UserDeleted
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
        subscriptions=[
            Subscription(PageWatchNews, "page_watches.tell", service.tell),
            Subscription(UserDeleted, "page_watches.forget_user", service.forget_user),
        ],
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

In `routes.py`, add `field_validator` to the import from `pydantic`, `clean_url` and `may_delete` to the names imported from the module's `domain`, and these two imports:

```python
from app.kernel.errors import InvalidRequestError
from app.kernel.web_address import MAX_ADDRESS_LENGTH
```

add `409` to the errors of a create:

```python
CREATE_ERRORS = errors(400, 401, 403, 409, 429, 503)
```

replace the class `PageWatch`, so that each watch says whether the caller may delete it (hand `ctx` to every `PageWatch.from_record`):

```python
class PageWatch(BaseModel):
    id: UUID
    name: str
    url: str
    organization_scoped: bool
    created_at: datetime
    # The caller made it, or may delete anyone's: the page shows Delete from this, never from a role.
    can_delete: bool

    @classmethod
    def from_record(cls, record: PageWatchRecord, ctx: TenantContext) -> Self:
        return cls(
            id=record.id,
            name=record.name,
            url=record.url,
            organization_scoped=record.org_id is not None,
            created_at=record.created_at,
            can_delete=may_delete(ctx, created_by=record.created_by),
        )
```

give `PageWatchCreate` its second field, checked there so that the answer names it and the page can show the message beside it:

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

and, in both places that create, call `service.create(ctx, body.name, body.url)`. The docstring of the organization's delete says who may: `(an admin, or the member who made it: see `can_delete`)` in place of `(admins only: see `can.delete`)`.

### 7. The database

In the new migration (`supabase/migrations/*_page_watches.sql`), add these columns inside `CREATE TABLE`, before its `CONSTRAINT`. The default is there for rows written without the API, as the generated page-plan test writes them:

```sql
  url           text NOT NULL DEFAULT '' CHECK (length(url) <= 2048),  -- the API requires one
  content_hash  text CHECK (length(content_hash) = 64),  -- NULL until the page was first read
  checked_at    timestamptz,  -- when the job last tried it
  failures      bigint NOT NULL DEFAULT 0,  -- readings in a row that failed
```

after its two page indexes add:

```sql
CREATE INDEX page_watches_due_idx ON app.page_watches (checked_at NULLS FIRST, id);
```

and replace the comment "Nothing for the worker role" with what the job and the handler need:

```sql
-- The job reads every watch and writes what it found, one handler reads the watch it tells about, and the other
-- removes a deleted account's own. Nothing else.
GRANT SELECT, DELETE ON app.page_watches TO app_worker;
GRANT UPDATE (content_hash, checked_at, failures) ON app.page_watches TO app_worker;
CREATE POLICY page_watches_worker_select ON app.page_watches FOR SELECT TO app_worker USING (true);
CREATE POLICY page_watches_worker_update ON app.page_watches FOR UPDATE TO app_worker
  USING (true) WITH CHECK (true);
CREATE POLICY page_watches_worker_delete ON app.page_watches FOR DELETE TO app_worker
  USING (owner_user_id IS NOT NULL);
```

In `vercel.json`, add the job to `crons`:

```json
    {
      "path": "/api/v1/jobs/check-watched-pages",
      "schedule": "0 6 * * *"
    },
```

Write it down where the app's operators look: the job in the table of [Scheduled jobs](../operations.md#scheduled-jobs), and the watched addresses and names, with what removes them, in [data-inventory.md](../data-inventory.md).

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

show the address with the name in each row, inside the row's first child, which wraps a long address:

```tsx
              <span>
                <span id={`${rowId}-name-${index}`}>{item.name}</span>{" "}
                <span className="muted">{item.url}</span>
              </span>
```

and let each watch say whether it may be deleted: the line `{can?.delete && (` becomes

```tsx
              {item.can_delete && (
```

In `page-watches-panel.test.tsx`, give the item of the fixtures a `url` and `can_delete: false`, and expect both fields to be sent:

```tsx
    expect(api.createPageWatch).toHaveBeenCalledWith(null, { name: "First", url: "" }, expect.any(String));
```

```tsx
    expect(api.createPageWatch).toHaveBeenCalledWith(null, { name: fits, url: "" }, expect.any(String));
```

give each item of `listing` the decision that the test asks for:

```tsx
  return { items: items.map((i) => ({ ...i, can_delete: can.delete })), next_cursor: nextCursor, can };
```

and add two cases beside "shows a name the server rejects next to the field", for the address and for a member's own watch:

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

  it("offers Delete on a member's own watch and not on another's", async () => {
    api.listPageWatches.mockResolvedValue({
      items: [{ ...item, can_delete: true }, older],
      next_cursor: null,
      can: { create: true, delete: false },
    });
    render(<PageWatchesPanel />);
    expect(await screen.findByRole("button", { name: "Delete First" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Delete Older" })).toBeNull();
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

In the generated `tests/integration/test_page_watches.py`, the tests still speak of one permission for deleting. Replace `PAGE_WATCH_DELETE` with `PAGE_WATCH_DELETE_ANY` everywhere in that file: what its tests grant or take away is the deleting of anyone's watch. Let the admin create the item of `test_the_role_recheck_applies_the_declared_permission`, so that the grant is what lets the member delete it, and the member that of `test_denial_by_the_role_recheck_is_audited`, so that the downgraded admin meets a watch that is not their own; the action that one expects in the audit log is then `page_watch:delete_any`. And replace `test_members_create_but_only_admins_delete` with:

```python
def test_a_member_deletes_their_own_watch_and_an_admin_any(harness: Harness, people: dict[str, Any]) -> None:
    body = {"url": "https://example.com/article", "name": "shared"}
    admins = harness.client.post(IN_ORG, json=body, headers=people["admin"]).json()
    own, another = (harness.client.post(IN_ORG, json=body, headers=people["member"]).json() for _ in range(2))
    listed = harness.client.get(IN_ORG, headers=people["member"]).json()["items"]
    assert {i["id"]: i["can_delete"] for i in listed} == {admins["id"]: False, own["id"]: True, another["id"]: True}

    assert harness.client.delete(f"{IN_ORG}/{admins['id']}", headers=people["member"]).status_code == 403
    assert ("page_watch:delete_any", "denied") in superuser_query(
        harness.database_url, "SELECT action, outcome FROM app.audit_log"
    )
    assert harness.client.delete(f"{IN_ORG}/{own['id']}", headers=people["member"]).status_code == 204
    assert harness.client.delete(f"{IN_ORG}/{another['id']}", headers=people["admin"]).status_code == 204
```

Some tests list everything the app has, so that nothing is added by accident. Add `("check-watched-pages", "0 6 * * *"),` to `JOBS`, `"page_watches.news": ["page_watches.tell"],` to `HANDLERS`, and `"page_watches.forget_user"` to the handlers of `identity.user_deleted` there (a line of its own when nothing else handles it) in `tests/unit/test_composition_contributions.py`; `"check-watched-pages",` to the job names in `tests/integration/test_outbox_jobs.py`; `"page_watches",` to the modules in `tests/unit/test_doctor.py`; and what the worker reaches to `tests/integration/test_rls.py`:

```python
WORKER_REACHES |= {"page_watches": {"SELECT", "UPDATE", "DELETE"}}
```

Then the job's own test, `apps/api/tests/integration/test_page_watches_job.py`:

```python
"""The job that reads the watched pages, and what it tells."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from app.kernel.errors import BudgetExceededError, DependencyUnavailableError, NotConfiguredError
from app.kernel.notices import Notice
from app.kernel.tenancy import Role, TenantContext
from app.modules.identity.adapters.clerk import ClerkWebhookVerifier
from app.modules.identity.domain import ExternalMembership
from app.modules.page_watches import service
from app.modules.scrape.api import ProviderUnavailableError, ScrapedPage
from app.modules.scrape.domain import SiteFailedError
from tests.conftest import Harness, superuser_query
from tests.integration.test_platform import SVIX_SECRET, clerk_send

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


def rows(harness: Harness, sql: str, *params: Any) -> list[tuple[Any, ...]]:
    return superuser_query(harness.database_url, sql, params or None)


def a_day_later(harness: Harness) -> dict[str, Any]:
    """One run of the job, then the handlers of what it recorded."""
    harness.clock.advance(days=1)
    summary = harness.container.kernel.jobs.get("check-watched-pages").run()
    harness.container.kernel.outbox.drain()
    return dict(summary)


def the_page_was_different(harness: Harness) -> None:
    """As if the page read last time had held other words: the mock always serves the same."""
    rows(harness, "UPDATE app.page_watches SET content_hash = repeat('0', 64) RETURNING id")


def test_the_first_reading_tells_nobody_and_a_change_tells_the_watcher_once(harness: Harness, told: Told) -> None:
    item = watch(harness)

    assert a_day_later(harness) == {"tried": 1, "changed": 0, "unreadable": 0, "left": 0}
    assert a_day_later(harness) == {"tried": 1, "changed": 0, "unreadable": 0, "left": 0}
    assert told.notices == []

    the_page_was_different(harness)
    assert a_day_later(harness) == {"tried": 1, "changed": 1, "unreadable": 0, "left": 0}
    a_day_later(harness)

    assert [(n.user_id, n.kind, n.title, n.body, n.link) for n in told.notices] == [
        (item.created_by, "page_watches.changed", "A page you watch has changed", "Pricing", "/page-watches")
    ]


def test_a_page_is_told_unreadable_once_after_three_failures_in_a_row(harness: Harness, told: Told) -> None:
    watch(harness, MISSING)
    for url in (MISSING, MISSING, ARTICLE, MISSING, MISSING):
        rows(harness, "UPDATE app.page_watches SET url = %s RETURNING id", url)
        a_day_later(harness)
    assert told.notices == []  # the reading in between started the count again

    for _ in range(2):
        assert a_day_later(harness) == {"tried": 1, "changed": 0, "unreadable": 1, "left": 0}

    assert [(n.kind, n.body) for n in told.notices] == [("page_watches.unreadable", "Pricing")]


def test_what_is_no_address_is_refused_by_name_of_its_field(harness: Harness) -> None:
    refused = harness.client.post(
        "/api/v1/page-watches", json={"name": "Pricing", "url": "pricing"}, headers=harness.login("user_a")
    )

    assert (refused.status_code, refused.json()["code"]) == (422, "VALIDATION_FAILED")
    assert [error["loc"] for error in refused.json()["errors"]] == [["body", "url"]]


def test_an_address_that_is_never_requested_counts_as_unreadable(harness: Harness) -> None:
    watch(harness, "http://127.0.0.1/admin")

    assert a_day_later(harness)["unreadable"] == 1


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

    assert a_day_later(harness) == {"tried": 1, "changed": 0, "unreadable": 0, "left": 1}
    assert a_day_later(harness)["tried"] == 1
    unread = rows(harness, "SELECT count(*) FROM app.page_watches WHERE content_hash IS NULL")
    assert unread == [(0,)]  # the second run read the one the first left


def test_a_limit_of_a_minute_leaves_pages_for_the_next_run_and_reads_them_all(
    make_harness: Callable[..., Harness],
) -> None:
    harness = make_harness({"scrape_pages_per_user_per_minute": 1})
    for name in ("one", "two", "three"):
        watch(harness, name=name)
    harness.container.page_watches.service.create(harness.context("user_b"), "Another's", ARTICLE)

    for _ in range(3):  # one of user_a's pages in each run, and user_b's in every one
        assert a_day_later(harness) == {"tried": 2, "changed": 0, "unreadable": 0, "left": 2}

    assert rows(harness, "SELECT count(*) FROM app.page_watches WHERE content_hash IS NULL") == [(0,)]


def test_when_the_days_pages_are_used_up_the_run_stops_and_none_is_blamed(
    make_harness: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch
) -> None:
    harness = make_harness({"scrape_pages_global_per_day": 1})
    watch(harness)
    for other in ("user_b", "user_c"):
        harness.container.page_watches.service.create(harness.context(other), "Another's", ARTICLE)
    reader = harness.container.scrape.service
    read, asked = reader.read, []

    def counted(ctx: TenantContext, url: str) -> ScrapedPage:
        asked.append(url)
        return read(ctx, url)

    monkeypatch.setattr(reader, "read", counted)

    for _ in range(3):
        asked.clear()
        assert a_day_later(harness) == {"tried": 1, "changed": 0, "unreadable": 0, "left": 2}
        assert len(asked) == 2  # the second found the day's pages used up, and nothing is asked for after it

    unread_or_blamed = "SELECT count(*) FROM app.page_watches WHERE content_hash IS NULL OR failures > 0"
    assert rows(harness, unread_or_blamed) == [(0,)]


def test_a_watcher_whose_own_day_is_used_up_waits_and_the_others_are_read(
    make_harness: Callable[..., Harness],
) -> None:
    harness = make_harness({"scrape_pages_per_user_per_day": 1})
    for name in ("one", "two"):
        watch(harness, name=name)
    theirs = harness.container.page_watches.service.create(harness.context("user_b"), "Another's", ARTICLE)
    # Tried before, so that both of user_a's come first: the one their day has no room for is met before user_b's.
    tried = "UPDATE app.page_watches SET checked_at = '2000-01-01' WHERE id = %s"
    superuser_query(harness.database_url, tried, (theirs.id,))

    assert a_day_later(harness) == {"tried": 2, "changed": 0, "unreadable": 0, "left": 1}


def test_with_reading_switched_off_the_run_fails_and_no_page_is_blamed(
    make_harness: Callable[..., Harness],
) -> None:
    harness = make_harness({"scrape_mode": "disabled"})
    watch(harness)

    with pytest.raises(NotConfiguredError):
        a_day_later(harness)

    assert rows(harness, "SELECT checked_at, failures FROM app.page_watches") == [(None, 0)]


def test_two_runs_at_once_tell_one_change_once(harness: Harness, told: Told, monkeypatch: pytest.MonkeyPatch) -> None:
    watch(harness)
    a_day_later(harness)
    the_page_was_different(harness)
    reader = harness.container.scrape.service
    read, second = reader.read, []

    def while_the_first_run_waits(ctx: TenantContext, url: str) -> ScrapedPage:
        monkeypatch.setattr(reader, "read", read)  # the second run reads as usual
        harness.clock.advance(minutes=1)
        second.append(harness.container.kernel.jobs.get("check-watched-pages").run())
        return read(ctx, url)

    monkeypatch.setattr(reader, "read", while_the_first_run_waits)

    assert a_day_later(harness) == {"tried": 1, "changed": 0, "unreadable": 0, "left": 0}
    assert second == [{"tried": 1, "changed": 1, "unreadable": 0, "left": 0}]
    assert len(told.notices) == 1


def while_a_second_run_reads(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, answer: Callable[[TenantContext, str], ScrapedPage]
) -> None:
    """The first read of the next run waits while another run goes by, and is then answered by ``answer``."""
    reader = harness.container.scrape.service
    read = reader.read

    def waiting(ctx: TenantContext, url: str) -> ScrapedPage:
        monkeypatch.setattr(reader, "read", read)  # the second run reads as usual
        harness.clock.advance(minutes=1)
        harness.container.kernel.jobs.get("check-watched-pages").run()
        return answer(ctx, url)

    monkeypatch.setattr(reader, "read", waiting)


def test_two_runs_at_once_count_one_bad_page_once(harness: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    watch(harness, MISSING)
    while_a_second_run_reads(harness, monkeypatch, harness.container.scrape.service.read)

    a_day_later(harness)

    assert rows(harness, "SELECT failures FROM app.page_watches") == [(1,)]


def test_a_run_that_gives_a_watch_back_leaves_a_later_runs_mark(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch(harness)

    def used_up(ctx: TenantContext, url: str) -> ScrapedPage:
        raise BudgetExceededError(60)

    while_a_second_run_reads(harness, monkeypatch, used_up)

    a_day_later(harness)

    assert rows(harness, "SELECT checked_at IS NULL FROM app.page_watches") == [(False,)]


def test_a_provider_that_cannot_answer_is_not_counted_against_the_page(
    harness: Harness, told: Told, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch(harness)

    def down(ctx: TenantContext, url: str) -> ScrapedPage:
        raise ProviderUnavailableError()

    monkeypatch.setattr(harness.container.scrape.service, "read", down)

    for _ in range(3):
        assert a_day_later(harness) == {"tried": 1, "changed": 0, "unreadable": 0, "left": 0}

    assert told.notices == []
    assert rows(harness, "SELECT failures FROM app.page_watches") == [(0,)]


def test_three_pages_in_a_row_that_the_provider_cannot_read_end_the_run(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    urls = [f"https://example.com/{n}" for n in range(1, 8)]
    for day, url in enumerate(urls, start=1):  # due in this order
        watch(harness, url, str(day))
        rows(harness, "UPDATE app.page_watches SET checked_at = %s WHERE url = %s RETURNING id", f"2000-01-0{day}", url)
    reader = harness.container.scrape.service
    read = reader.read
    asked: list[str] = []

    def down_for_most(ctx: TenantContext, url: str) -> ScrapedPage:
        asked.append(url)
        if url == urls[2]:
            return read(ctx, ARTICLE)
        raise ProviderUnavailableError()

    monkeypatch.setattr(reader, "read", down_for_most)

    assert a_day_later(harness) == {"tried": 6, "changed": 0, "unreadable": 0, "left": 1}
    assert asked == urls[:6]  # two, one that is read, then three: the seventh is not asked for
    assert rows(harness, "SELECT url FROM app.page_watches WHERE checked_at < '2001-01-01'") == [(urls[6],)]
    assert rows(harness, "SELECT count(*) FROM app.page_watches WHERE failures > 0") == [(0,)]


def test_a_page_the_provider_always_fails_on_holds_up_no_other(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service, "PAGES_PER_RUN", 3)
    stuck = "https://example.com/stuck"
    pages = [f"https://example.com/page-{n}" for n in range(9)]
    for url in (stuck, *pages):
        watch(harness, url, url.rsplit("/", 1)[1])
    reader = harness.container.scrape.service
    read = reader.read
    asked: list[str] = []

    def fails_on_one(ctx: TenantContext, url: str) -> ScrapedPage:
        if url == stuck:
            raise ProviderUnavailableError()
        asked.append(url)
        return read(ctx, ARTICLE)

    monkeypatch.setattr(reader, "read", fails_on_one)
    last_read = dict.fromkeys(pages, 0)

    for run in range(1, 21):
        asked.clear()
        assert a_day_later(harness)["tried"] == 3
        assert len(asked) >= 2  # no run reads nothing
        for url in asked:
            assert run - last_read[url] <= 4  # ten watches, three a run
            last_read[url] = run

    assert min(last_read.values()) > 20 - 4


def test_a_site_that_is_gone_is_counted_and_its_watcher_told(
    harness: Harness, told: Told, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch(harness)

    def gone(ctx: TenantContext, url: str) -> ScrapedPage:
        raise DependencyUnavailableError()  # what a refused connection raises: it is not the provider's

    monkeypatch.setattr(harness.container.scrape.service, "read", gone)

    for _ in range(3):
        assert a_day_later(harness) == {"tried": 1, "changed": 0, "unreadable": 1, "left": 0}

    assert [n.kind for n in told.notices] == ["page_watches.unreadable"]


def test_a_site_that_cannot_give_its_page_is_counted_against_it(
    harness: Harness, told: Told, monkeypatch: pytest.MonkeyPatch
) -> None:
    watch(harness)

    def failed(ctx: TenantContext, url: str) -> ScrapedPage:
        raise SiteFailedError("The site could not give the page just now.", 503)

    monkeypatch.setattr(harness.container.scrape.service, "read", failed)

    for _ in range(3):
        assert a_day_later(harness)["unreadable"] == 1

    assert [n.kind for n in told.notices] == ["page_watches.unreadable"]


@pytest.mark.parametrize("error", [DependencyUnavailableError, ProviderUnavailableError])
def test_a_page_that_is_never_answered_does_not_hold_up_the_others(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, error: type[Exception]
) -> None:
    monkeypatch.setattr(service, "PAGES_PER_RUN", 1)
    silent = "https://example.com/silent"
    watch(harness, silent, "Silent")
    watch(harness)
    # The other was read before, so that the silent one is taken first.
    rows(harness, "UPDATE app.page_watches SET checked_at = '2000-01-01' WHERE url = %s RETURNING id", ARTICLE)
    reader = harness.container.scrape.service
    read = reader.read

    def silent_for_one(ctx: TenantContext, url: str) -> ScrapedPage:
        if url == silent:
            raise error()
        return read(ctx, url)

    monkeypatch.setattr(reader, "read", silent_for_one)

    a_day_later(harness)
    a_day_later(harness)

    assert rows(harness, "SELECT url FROM app.page_watches WHERE content_hash IS NOT NULL") == [(ARTICLE,)]


def test_a_watch_deleted_before_its_news_is_delivered_tells_nobody(harness: Harness, told: Told) -> None:
    item = watch(harness)
    a_day_later(harness)
    the_page_was_different(harness)
    harness.clock.advance(days=1)
    harness.container.kernel.jobs.get("check-watched-pages").run()  # records the event, delivers nothing

    harness.container.page_watches.service.delete(harness.context("user_a"), item.id, None)
    harness.container.kernel.outbox.drain()

    assert told.notices == []
    outcome = "SELECT status, attempts FROM app.outbox WHERE event_type = 'page_watches.news'"
    assert rows(harness, outcome) == [("processed", 1)]


def test_the_watch_of_somebody_who_left_the_organization_rests(harness: Harness) -> None:
    harness.directory.set("user_a", [ExternalMembership("org_watchers", Role.MEMBER)])
    ctx = harness.context("user_a", "org_watchers")
    harness.container.page_watches.service.create(ctx, "Theirs", ARTICLE)
    rows(harness, "DELETE FROM app.organization_memberships RETURNING user_id")

    assert a_day_later(harness)["tried"] == 0


def test_the_watch_of_a_deleted_account_is_not_read(harness: Harness) -> None:
    watch(harness)
    # The mark identity sets when the deletion is reported, before any handler has run.
    rows(harness, "UPDATE app.users SET deleted_at = now() RETURNING id")

    assert a_day_later(harness)["tried"] == 0


def test_a_deleted_account_takes_its_own_watches_with_it(make_harness: Callable[..., Harness]) -> None:
    harness = make_harness({}, identity_webhook_verifier=ClerkWebhookVerifier(SVIX_SECRET))
    watch(harness)

    clerk_send(harness, "user.deleted", {"id": "user_a", "deleted": True})
    harness.container.kernel.outbox.drain()

    assert rows(harness, "SELECT count(*) FROM app.page_watches") == [(0,)]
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

On your machine the job runs by hand: `cd apps/api && uv run python -m app.cli job check-watched-pages`, then `uv run python -m app.cli job drain-outbox`, which delivers what it recorded (without it, the next request's pass or the scheduled drain does). With the mock you cannot make a change by hand, as it serves the same page every time: the job's test does that.
