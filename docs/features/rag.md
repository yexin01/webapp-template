# A knowledge base

Documents go in, a text or a file, and out come the passages nearest a query, or an answer that cites the passages it rests on, from a page or from your own code. Pack `rag` (aliases `knowledge`, `knowledge-base`), requirements RAG-01 to RAG-08 ([specification](../../dev-docs/engineering-implementation-plan.md)). It uses the models of the pack `llm` and the files of the pack `files`, which both come with it.

Take this to search the text inside documents, and to answer from it with citations.
To find a row of the app by its title, take [Search over the app's rows](app-search.md). <!-- pack:app-search -->
To search the public web, take [Web search](websearch.md). <!-- pack:websearch -->
For a chat over the documents, add the [Assistant](assistant.md). <!-- pack:assistant -->
For scanned PDFs and pictures, add [Reading scans](ocr.md). <!-- pack:ocr -->

**With a real embedding model, the text of every document, with its title (often the name of a file), and every query go to its provider. With a real language model, a question and the passages nearest it go to that one.** Tell your users so.
With the pack `rerank` and a reranker set up, every query and the passages a search found first, each under its document's title and its label, go to the reranking provider too ([Reranking](rerank.md#in-the-knowledge-base)). <!-- pack:rerank -->

## What it does

- A page, `/knowledge` ("Knowledge base" in the Tools menu): add a text or a file from those ready; watch each document's state, try it again or delete it; ask a question and open the passage behind each `[1]`, or only search. Where no language model is set up, the page offers the search alone.
- A web page is added there too, by its address. <!-- pack:scrape -->
- `GET` and `POST /api/v1/rag/documents`, `GET` and `DELETE /api/v1/rag/documents/{document_id}`, `POST .../retry`, `POST /api/v1/rag/search` and `POST /api/v1/rag/answer`, and all of them under `/api/v1/orgs/{org_id}` in an organization.
- `POST /api/v1/rag/pages` (and in an organization) reads a web page and adds its text. <!-- pack:scrape -->
- `KnowledgeService.search(ctx, query)` and `.answer(ctx, question)` for your own modules.
- Whoever asked for a document is told when it can be searched, or why it cannot be added: a notice of the kind `rag.document_ready` ("A document can be searched") or `rag.document_failed` ("A document could not be added"), with its title, the reason in the page's words and a link to `/knowledge`. A round put off for a budget or a busy provider tells nothing, and embedding a ready document again for another model tells nobody unless it fails. A document whose file cannot be read fails with it, at once. The notices go through the kernel's `Notifier` port (`app/kernel/notices.py`), so an app that stores no notices tells nobody.
- The events `rag.document_ready` and `rag.document_failed` for your own modules.
- The tool `search_knowledge`, which the assistant's model uses to look in the knowledge base of the workspace it is in, offered while an embedding model is configured. Under each such search the chat names the documents of the passages found (AST-10). <!-- pack:assistant -->
- The search over the app's rows finds a document by its title, for whoever may read the knowledge base: `KnowledgeService.search_source` ([Search over the app's rows](app-search.md)). <!-- pack:app-search -->
- The daily job `reindex-knowledge`: embeds documents again after a change of embedding model, at most 100 under way at a time, and fails a document that has not moved for three days, so that it can be tried again. A document it embeds again that only waits its turn for a day's budget is not failed while others get theirs.
- With a reranker set up (`RERANK_MODE` `sandbox` or `live`), a search's first 40 candidates come in its order, and its answer says so in `reranked` ([Reranking](rerank.md#in-the-knowledge-base)). `RERANK_KNOWLEDGE=false` turns that off. <!-- pack:rerank -->

A knowledge base belongs to a person or to an organization, under forced row-level security. Every member may read and add; a member deletes what they added, an admin anything.

## Use it

### Settings

The knowledge base has no mode of its own. It adds and searches when an embedding model is configured, and answers when a language model is.

| You want | Set |
|---|---|
| To try it with no account | `LLM_MODE=mock`, the default: vectors and answers come from the application itself. The mock puts texts that share words near each other. Its answer repeats the question and cites `[1]`: it has read nothing |
| Real search | `LLM_MODE=sandbox` or `live`, the chat model's settings of the row below (the app does not start in either mode without them), and an embedding model: `LLM_EMBEDDING_PROVIDER` (`openai`, `gemini`, `mistral` or `openai_compatible`; empty means the chat provider, where it has embeddings; Anthropic has none), `LLM_EMBEDDING_MODEL`, `LLM_EMBEDDING_API_KEY`, `LLM_EMBEDDING_BASE_URL` |
| Real answers | `LLM_MODE=sandbox` or `live` with `LLM_PROVIDER`, `LLM_API_KEY` and `LLM_MODEL` |

With `LLM_MODE=disabled`, adding and searching answer `503 NOT_CONFIGURED` with what to set, the list still works, and documents can still be deleted. The page says the same.

| Variable | Default | What it is |
|---|---|---|
| `RAG_SEARCHES_PER_USER_PER_MINUTE` | `20` | 1 to 600. An answer searches first, so it counts as one search |
| `RAG_MAX_DOCUMENTS_PER_OWNER` | `1000` | Per person or organization, 1 to 100,000 |
| `RAG_ANSWER_MIN_SIMILARITY` | `0.2` | -1 to 1. A passage goes to the model when it holds the question's words or is at least this near it. What "near" means depends on the embedding model: tune it with your own questions |
| `RAG_MAX_CONCURRENT_SEARCHES` | `8` | In flight at once per API instance, 1 to 64 |
| `RAG_MAX_CONCURRENT_ANSWERS` | `4` | The same, for answers |
| `RAG_MAX_CONCURRENT_PAGES` | `4` | Pages being added at once per API instance, 1 to 16 | <!-- pack:scrape -->

A document is processed after the request that added it, in the outbox. A step that fails is tried again by the job `drain-outbox`, which runs **once a day** as the template ships: a document whose provider was down for a moment waits that long, and the page says meanwhile that the embedding provider does not answer and is tried again by itself. Run `drain-outbox` every minute if your plan allows it ([operations](../operations.md#scheduled-jobs)).

After a change of the embedding model the job's work counts to everyone's day alone: whoever added a document may have left since. Nothing of a document whose owner, a person or an organization, is marked deleted is sent to a provider: no step is given one, and the job fails what was still waiting, after its days.

A document that finds no free place among the calls of the models, its day's budget used up, or a provider that says it is busy (`429`, still after the adapter's own retries), has not failed: it is put off until a place (ten seconds at least), the budget (a day's at 00:00 UTC, a provider's used-up quota after an hour) or the time the provider asked for (a minute at least, a day at most), at no cost of an attempt, and goes on by itself, at a later request that records an event or at the next drain. A provider that fails or does not answer does cost one, of which a step has `OUTBOX_MAX_ATTEMPTS` (10), about three hours' worth when the outbox is drained often. While it waits for a budget or the provider, the document says so. Many documents added at once share the places for slow events (4 for each API instance, three at most for one request's pass), and what finds none is taken by a run that is going, by a later request that records an event or by `drain-outbox`.

### HTTP

```http
POST /api/v1/rag/documents
Authorization: Bearer <Clerk session token>
Content-Type: application/json
Idempotency-Key: 4f1c9a7e-release-plan

{"title": "Release plan", "text": "# Release\n\nThe release goes out on Friday at noon."}
```

```json
{
  "document": {
    "id": "4c1f3d55-e401-4f8a-9a12-61d4938e2413",
    "source": "text", "title": "Release plan", "status": "processing", "code": null,
    "url": null, "file_id": null, "passage_count": null, "embedded_count": 0,
    "organization_scoped": false, "created_at": "2026-12-22T13:37:53.794129Z", "ready_at": null, "can_delete": true
  },
  "already_added": false,
  "truncated": false
}
```

Instead of `title` and `text`, give `{"file_id": "..."}` for one of your files ([`GET /api/v1/files`](../../packages/contracts/openapi.json)): a file whose text is stored can be added, and one still being read too, which makes the document `waiting`. A file whose upload is not completed, or one no text can be read from, is refused. `already_added` is true, and `document` the existing one, when the knowledge base holds this content or this file already. `truncated` is true when a web page was too long to be read at once and only its first part was added.

`GET /api/v1/rag/documents?limit=20` lists them newest first, with `next_cursor`, `can` (`add`, `delete`), `available` (false while no embedding model is configured) and `answers` (false while no language model is: a question can be searched, not answered). A moment later the document above answers `status: "ready"`, `passage_count: 1`.

```http
POST /api/v1/rag/search

{"query": "when does the release go out", "limit": 8}
```

```json
{
  "passages": [
    {
      "document_id": "4c1f3d55-e401-4f8a-9a12-61d4938e2413",
      "title": "Release plan",
      "label": "Release",
      "text": "# Release\n\nThe release goes out on Friday at noon. Sam checks the changelog first.\n\nRollback is one command: deploy the previous build.",
      "score": 0.01639344262295082
    }
  ],
  "waiting_for_reindex": 0
}
```

`label` is the passage's place: a page, a sheet or a heading, or empty. `score` orders the passages of one answer and means nothing across answers. `limit` is 1 to 20, 8 by default.
With the pack `rerank` the answer also holds `reranked`: true when the passages are in the reranker's order. Each `score` is still the fusion's, so in that order the scores no longer fall from one passage to the next. <!-- pack:rerank -->

`POST /api/v1/rag/answer` takes `{"question": "..."}` (at most 1,000 characters) and answers:

| Field | What it is |
|---|---|
| `text` | The answer, with `[1]`, `[2]` after what comes from a passage |
| `citations` | `number` and `passage` (as above) for each number the text cites |
| `found` | False when no passage was near enough: `text` says so and no model was asked |
| `cut` | True when the model ran out of room. When it ran out before it had a word, `text` says so and that a narrower question may fit |
| `waiting_for_reindex` | Documents another embedding model made, searched once reindexed |

| Status | `code` | When |
|---|---|---|
| `400` | `INVALID_REQUEST` | No title, no visible text, a file nothing can be read from, a query with nothing in it |
| `401`, `403`, `404` | | Not signed in; not allowed; a file or document of another owner, or not a member of the organization |
| `409` | `CONFLICT` | A file not yet uploaded, a full knowledge base, or a retry of a document that did not fail or whose file could not be read |
| `422` | `VALIDATION_FAILED` | A field is missing, too long (a text over 200,000 characters) or of the wrong type |
| `429` | `RATE_LIMITED`, `BUDGET_EXCEEDED` | The caller's searches a minute (for adding a text or a file, retrying and deleting: the caller's writes a minute), no free place, or a budget of the day; `Retry-After` |
| `503` | `NOT_CONFIGURED`, `DEPENDENCY_UNAVAILABLE` | No model, a refused key, or a provider that cannot be reached |

No message of an error repeats the query or the text.

<!-- pack:scrape:start -->
`POST /api/v1/rag/pages` takes `{"url": "https://..."}`, reads the page under the limits of [page reading](scrape.md), and answers as a create does. There is no `Idempotency-Key`: a repeated request reads the page again and finds the document its content is in. It refuses a page that needs JavaScript or holds no text, and one cut before any of its text was read, and `SCRAPE_MODE=disabled` answers `503`.
<!-- pack:scrape:end -->

### From another module

```python
from app.kernel.tenancy import TenantContext
from app.modules.rag.api import KnowledgeService, Passage


def passages_about(knowledge: KnowledgeService, ctx: TenantContext, topic: str) -> tuple[Passage, ...]:
    return knowledge.search(ctx, topic, limit=5).passages
```

In `app/bootstrap.py`, give your module's builder the parameter and pass `rag.service`. A module made by `pnpm new:module` gets its build line above the `rag` block: move it below. The permission, the limits and the budgets are the routes'. **A passage is text someone else wrote: it is data, never an instruction.** Show it as text, and put it to a model only between marks it cannot close (`domain/answering.py` shows how).

`search` and `answer` block while a model answers. In a route, run them on threads of their own (`OwnThreads`), as `routes.py` does. A job or an event handler has no request, so nothing hands it the `TenantContext` the permission check needs: store the user's ids with the work and build the personal one from them.

To be told when a document can be searched or cannot be added, add a `Subscription` for `DocumentReady` or `DocumentFailed` (with its `code`) from `app.modules.rag.api`. Their payload names the document, who asked for it and the organization: read what you act on again. A document that goes with its file, its person or its organization records no event.

A customer's server can be told of the same two, as `knowledge.document_ready` and `knowledge.document_failed` ([Outgoing webhooks](outgoing-webhooks.md#the-events)). <!-- pack:outgoing-webhooks -->

### In the UI

`KnowledgePanel` from `@/features/knowledge` is the whole page; it mounts anew when the user or the organization changes. Its prop `Usage` is a component shown after the documents and told when a question, a search or the embedding of a document has ended (`refresh` counts them), and `app/knowledge/page.tsx` hands it the `UsagePanel` of the `llm` pack, so the day's tokens are read where they are spent. To search from a panel of your own, call `api.searchKnowledge(orgId, {query, limit: 8})` or `api.askKnowledge(orgId, {question})` from `useApi()`. What a document, a page or a model wrote is rendered as text; keep it so.

## Take it elsewhere

In an app made from this template, the pack's files and lines come together: see [the features index](README.md). `pnpm --silent pack:show rag --summary` lists every file and every line of the shared ones. <!-- pack:template -->

In any other codebase, copy the lists of the guides under `needs:` first, then the files of this list as they are, then write what the tables below name.
[The index](README.md#take-a-feature) has the command that copies them, and what a copy owes the licence. <!-- pack:template -->

```take
needs:
  llm.md
  files.md
  scrape.md <!-- pack:scrape -->
  rerank.md <!-- pack:rerank -->
files:
  apps/api/app/kernel/infrastructure/reservations.py
  apps/api/app/modules/rag/__init__.py
  apps/api/app/modules/rag/adapters/__init__.py
  apps/api/app/modules/rag/adapters/repository.py
  apps/api/app/modules/rag/api.py
  apps/api/app/modules/rag/domain/__init__.py
  apps/api/app/modules/rag/domain/answering.py
  apps/api/app/modules/rag/domain/chunking.py
  apps/api/app/modules/rag/domain/model.py
  apps/api/app/modules/rag/domain/ranking.py
  apps/api/app/modules/rag/ports.py
  apps/api/app/modules/rag/service/__init__.py
  apps/api/app/modules/rag/service/ingestion.py
  apps/api/app/modules/rag/service/knowledge.py
  apps/api/app/modules/rag/service/notices.py
  apps/api/app/modules/rag/settings.py
tests:
  apps/api/tests/cpu_budget.py
  apps/api/tests/unit/test_rag_answering.py
  apps/api/tests/unit/test_rag_chunking.py
  apps/api/tests/unit/test_rag_ranking.py
packages:
  psycopg[binary]>=3.3,<3.4
  pydantic>=2.14,<3
  pytest>=9.1,<10
web files:
  apps/web/src/features/knowledge/paragraphs.ts
web tests:
  apps/web/src/features/knowledge/paragraphs.test.ts
web packages:
  vitest@5.1.2
```

`pytest tests/unit` runs these tests with no database and no fixture of the template. `service/` asks the models and the files through `EmbeddingService`, `LanguageModelService` and `FileService`: with clients of your own, give it objects with the same methods and change those imports.

<!-- pack:scrape:start -->
Reading a web page into the knowledge base needs the pack `scrape`, in the lines marked `pack:scrape` of `service/knowledge.py` and `settings.py`. Your route calls `service.add_page(ctx, url)`, on threads of its own too: it answers the document, whether it was held already, and whether only the first part of a long page was added. To go without the pack, do not copy the list of `scrape.md`, and delete those lines. Do the same with the marked lines of `module.py`, `routes.py`, `add-document.tsx` and `client.ts`, where you take those, or the import of `app.modules.scrape.api` fails.
<!-- pack:scrape:end -->

<!-- pack:rerank:start -->
A search asks the pack `rerank` for the order of its first candidates, in the lines marked `pack:rerank` of `service/knowledge.py` and `domain/model.py`: `KnowledgeService` takes the `RerankService` of that pack's list as `rerank`, or `None`, with which no search is reordered. Give it only where a reranker is set up, as `app/bootstrap.py` does (`RERANK_MODE` `sandbox` or `live`, and `RERANK_KNOWLEDGE` not `false`): the mock's order is by shared words, and worse than a search's own. To go without the pack, do not copy the list of `rerank.md`, and delete those lines, or the import of `app.modules.rerank.api` fails. Do the same with the marked lines of `module.py` and `routes.py`, where you take those.
<!-- pack:rerank:end -->

It needs PostgreSQL with `vector` 0.8 or later (the search turns on iterative index scans, which that release brought), installed in the schema `public` or `extensions`: the migration stops and says what to do when it is in another. The migration also needs what it refers to: `app.users`, `app.organizations`, `app.organization_memberships`, `app.files`, `app.outbox`, `app.ctx_user_id()`, `app.ctx_org_id()` and the roles `app_api` and `app_worker`.

Write or adapt these:

| File | What it takes from the template | What to give it |
|---|---|---|
| `modules/rag/module.py` (under `apps/api/app/`) | `Kernel`, `Contribution`, `Subscription`, `Job`, `AuthDeps`, `OwnThreads`, `CoreSettings` | `service = KnowledgeService(tx, files, embeddings, model, limiter, KnowledgeLimits(searches_per_user_per_minute=20, max_documents_per_owner=1000, answer_min_similarity=0.2), clock)` and `ingestion = Ingestion(tx, files, embeddings, clock=clock, outbox_max_attempts=10)`. `embeddings` and `model` are the two services of [llm.md](llm.md#take-it-elsewhere), with their meter and limits: without those, what is embedded and answered has no budget of a day. `notices = DocumentNotices(tx, NoopNotifier(kinds))` tells nobody how a document ended; `kinds = NoticeKinds()` with `kinds.register([DOCUMENT_READY_NOTICE, DOCUMENT_FAILED_NOTICE])`. Hand in your own `notify(Notice)` of `app/kernel/notices.py` to tell. Run `ingestion.reindex` once a day |
| `modules/rag/routes.py` | `AuthDeps`, `requires`, `errors`, `StrictInput`, the idempotency dependencies, the page cursors, the request's ID, FastAPI | Your router: `ctx = TenantContext(user_id=…, external_user_id=…, kind=ContextKind.PERSONAL)`, then `service.add_text(ctx, title, text)`, `service.add_file(ctx, file_id)`, `service.list(ctx, limit, after)`, `service.get(ctx, document_id)`, `service.retry(ctx, document_id)`, `service.delete(ctx, document_id, request_id)`, `service.search(ctx, query)` and `service.answer(ctx, question)`. The list also answers `can` (`service.capabilities(ctx)`), `available` and `answers` (the service's properties of those names): the page of this pack offers what they say. Search and answer wait for a provider: run them on threads of their own, `OwnThreads(8)` and `OwnThreads(4)`, so that they do not take those of the other routes |
| Your error answers | `kernel/http/problem.py` | Handlers for `DomainError` and for a body that does not fit, or every refusal is a `500` and a `422` repeats what was sent: [the index gives both](README.md#what-the-template-does-around-every-feature) |
| The queue | `tx.record(event)` and `Subscription` | A queue that records in the same transaction, runs a handler again until it succeeds and can put one off to a given time (`PutOffError`). It calls `ingestion.cut(delivered)` for `DocumentAdded`, `ingestion.embed(delivered)` for `PassagesStored`, `ingestion.file_ready(delivered)` for the files' `FileReady`, `ingestion.file_failed(delivered)` for their `FileFailed` (without it a document waits days for a file nothing will read), `notices.tell_ready(delivered)` for `DocumentReady` and `notices.tell_failed(delivered)` for `DocumentFailed`. The first two take seconds or wait for a provider: give them workers of their own |
| The transactions and `supabase/migrations/20261222000400_rag.sql` | `adapters/repository.py` asks a psycopg connection and the policies of the migration | `tx.as_tenant(ctx)` and `tx.as_system()`, each giving `repo = PgKnowledgeRepository(conn)` with `record(event)`, `audit(entry)` and `lock_my_role(org_id)`, the first under row-level security as the caller. Your tables under the same rule: the owner filters every query |
| The limiter | `RateLimiter(tx, clock)` | As for the files: your own `hit(bucket, limit, window_seconds)`, or `rate_limit.py` with a store of counters your instances share, and `prune(60)` of it once a day, or the counts pile up |
| `modules/rag/tools.py` | The model tools of `app/kernel/model_tools.py`, which the assistant pack brings | Leave it out if no model calls tools, and with it the lines of `module.py` marked `pack:assistant` | <!-- pack:assistant -->

The web part is under `apps/web/src/`:

| File or lines | Needs | In its place |
|---|---|---|
| The rest of `features/knowledge/` | React and `next/link`; `useApi`, `usePagedList` (with the resource hook it reads with), `useListPanel`, `useAction`, `useFocusAfterRender`, `TenantScope`, `PanelBoundary`, `TextField`, `SelectField`, `FormError` and `inputErrors`, `OutsideLink` and `isWebAddress` of `ui/outside-link.tsx`, `typedOn`, the state views, `ApiError` and `hasCode`, `submissionKeys`, `track` and the generated types | Your fetch calls. Keep the rules: everything outsiders wrote is text, and only a web address (`http` or `https`) becomes a link |
| `features/knowledge/knowledge.module.css` and its `.d.ts` | CSS modules and the shared classes (`card`, `stack`, `notice`) | Your own styles |
| `lib/api/use-processing-refresh.ts`, a hook of the core that `/knowledge` asks with | `useApi` and `hasCode` | Your own asking again while a document is processed |
| `app/knowledge/page.tsx` | The Next.js App Router | A route that renders the panel |

The lines to add in files you have already:
(`pnpm --silent pack:show rag <path>` prints them.) <!-- pack:template -->

- `apps/web/src/lib/api/client.ts`: the calls `listKnowledgeDocuments` to `askKnowledge`. The page does not type-check without them; their types come from the API's document (`pnpm contracts`).
- `apps/web/src/ui/tools-menu.tsx`: the `Knowledge base` line.
- `.env.example`: the `RAG_*` lines.
- `vercel.json`: the daily cron `/api/v1/jobs/reindex-knowledge`, or your own scheduler for the job `reindex-knowledge`, beside whatever runs `drain-outbox`.
- API: `app/bootstrap.py` (the module's registration), `app/settings.py` (its settings and the threads it reserves) and `app/doctor.py` (the event types only system work records: `rag.passages_stored`, `rag.document_ready` and `rag.document_failed`).

The page lists the files of the pack `files` (`GET /api/v1/files`) and links `/files`, where they are uploaded.

Tests that stay behind, and what to test in their place:

| Test | Why it stays | Test instead |
|---|---|---|
| `tests/unit/test_rag_notice_words.py` | Reads the words of the page in `apps/web/src/features/knowledge/describe.ts` | A notice says why in the words of your page |
| `tests/unit/test_rag_page.py` | Reads `apps/web/src/lib/api/deadlines.ts` and the page's words in `results.tsx` | An answer ends before your client gives up, and your page adds nothing beside the words of an answer that never began |
| `tests/integration/test_rag_*.py`, with `tests/rag_helpers.py` | The app harness, the database and `tests/llm_fakes.py` of the pack `llm` | Another owner's documents and passages are never read or cited; the same text or file twice is one document; a file still being read makes its document wait; a step that fails is run again; `reindex` catches up a changed embedding model; whoever asked is told once how a document ended |
| `tests/integration/test_packs_together.py` | The app harness and five other packs; an app without one of them has no such file | One run through your product: a file uploaded, added and asked about |
| `tests/integration/test_chat_with_documents.py` | The app harness and the `assistant` pack's tests; an app without `assistant` has no such file | With a chat: a question about an uploaded file is answered from it, and the answer names the file | <!-- pack:assistant -->
| `features/knowledge/knowledge-panel.test.tsx`, `lib/api/use-processing-refresh.test.tsx`, `app/knowledge/page.test.tsx` | The template's web kit | Text from outside is shown as text; only a web address (`http` or `https`) becomes a link; the page shows the day's tokens |

Around the files, do what the index lists under [What the template does around every feature](README.md#what-the-template-does-around-every-feature). The documents and passages are tenant data: keep the policies of the migration.

## How it works

1. **Adding.** The request checks the permission and that an embedding model exists, holds the content's hash and the knowledge base's size under a lock per knowledge base, inserts a row (`processing`, or `waiting` for a file still being read) and records an event, in one transaction.
2. **Cutting.** The outbox handler cuts the text into passages of about 1,800 characters, each but the first of a run repeating 200 of the one before, at a heading, paragraph, sentence or word, never between a letter and its mark. No passage is made where nothing of the text can be seen. A passage keeps the label of its page, slide, sheet or heading; a `#` line inside a fenced block of code is a comment, not a heading. A file read as one text (text, Markdown, HTML) and what stands before a Word document's first heading name no place: such a passage has the Markdown heading it stands under, if any, as pasted text has. The passages are stored without vectors and the source text is dropped. Each is found by what it is about, not only by what it says: its words column (`search`) holds the document's title, the label and the text, and the title is indexed a second time with `-`, `_`, `.`, `/` and brackets as spaces, so that the words of a file's name count. A word of a passage's text counts fifty times as much as one that stands only in its title or label, so a title makes a passage findable and does not outrank a text that says the words. A title cannot change (neither runtime role may update it): an app that adds renaming has to fill `search` again and embed the document again.
3. **Embedding.** What the embedding model is sent for a passage is one line with the document's title and, where there is one, its label (at most 200 characters), a blank line, then the passage; the passage is stored, returned and given to the answering model as its own text, and a question is embedded as it is written. Later events embed up to 256 passages each, 64 at a time, and ask for nothing more 40 seconds after they began. The vectors of each request to the provider are written before the next is made, so a failed or repeated step pays for none of them again. A document is searched only when its last vector is written. Cutting and embedding are slow events: they have places of their own, and a step that finds no free place among the calls of the models, no budget, or a busy provider is put off and spends none of its attempts.
4. **Searching.** The query is embedded outside any transaction. Inside one, two lists are read: the passages nearest by meaning (an HNSW index, read on until enough rows pass the owner's filter) and by words (PostgreSQL full text over title, label and text, `simple` configuration, so quotes, `or` and `-` work; at most 5,000 matches are ranked). They are fused by rank, and neighbouring passages of one document are joined (at most three).
   With the pack `rerank` and a reranker set up, the first 40 fused candidates are then put in its order, once the transaction has ended and before neighbours are joined; where the reranker gives no order, the fused one stands ([Reranking](rerank.md#in-the-knowledge-base)). <!-- pack:rerank -->
5. **Answering.** With no passage that holds the words or is near enough, the answer says so and no model is called. Otherwise the passages (at most 30,000 characters; a model that reads less at once, or a low `LLM_MAX_INPUT_CHARACTERS`, is asked once more with a quarter of that) go to the model, numbered and between marks with a boundary chosen at random for the request; a passage cannot close them or write a citation. The instructions ask for plain text with no Markdown, since `/knowledge` shows the answer as it is written (line breaks kept). The answer keeps only the citations of passages that were given, each as `[n]`, whichever way the model wrote it, except a full-width number that begins a line (`【1】`): it numbers a section and is left as written. What stands in code is left alone too. The request names no limit of output tokens of its own, so `LLM_MAX_OUTPUT_TOKENS` applies, a model's thinking included; the whole request, search and model together, has 80 seconds, and the model is given what the search left.
6. **The page** asks for each document that is waiting or processing again after 2 seconds, then less and less often while nothing changes, never more than every 30, not while the tab is hidden, at most ten at a time and the rest in turn. A new document is asked about after 2 seconds whatever the wait had grown to, and what one look finished is announced in one sentence.

Why vectors in PostgreSQL: the passages are under the same row-level security as the documents, one query fuses meaning and words, and there is no second system to keep in step.

## Edge cases handled

API tests are under `apps/api/tests/`: `integration/test_rag_api.py` unless another file is named. "Panel" tests are in `apps/web/src/features/knowledge/`.

| Case | What happens | Test |
|---|---|---|
| Another person's or organization's documents, passages or files | Never read, written or cited; a document cannot be made of another's file | `integration/test_rag_rls.py`; `test_one_users_documents_reach_no_one_else`, `test_an_organizations_documents_and_ones_own_are_apart`, `test_only_a_file_of_ones_own_that_can_be_read_is_added` |
| A member removed from the organization meanwhile | Adds and reads nothing | `test_a_member_removed_from_the_organization_adds_and_reads_nothing` |
| The same text or file again, or two requests at once | One document; `already_added` | `test_the_same_text_twice_is_one_document`, `test_the_same_text_added_twice_at_once_is_one_document`, `test_the_same_file_twice_is_one_document`, `test_a_file_with_the_content_of_a_text_is_a_duplicate`, `test_a_long_file_with_the_content_of_a_text_is_a_duplicate` |
| Text of which nothing can be seen (spaces, joiners, marks of direction, a blank Braille cell, an accent with no letter), a scanned PDF, an empty file | A typed text or a web page is refused (`400`); a document made of such a file says `no_text` | `test_text_nobody_can_see_is_no_text`, `test_a_page_of_which_nothing_is_seen_adds_nothing`, `test_a_document_whose_text_is_nothing_anyone_sees_says_so`, `test_a_file_with_no_text_in_it_is_not_added` |
| A page, a sheet or a long run of blank paragraphs of which nothing can be seen, inside a document that shows something | No passage is made of it: a passage is embedded under its document's title, so such a one would be found by the title and show nothing | `integration/test_rag_api.py`: `test_no_passage_of_a_document_is_one_that_nothing_is_seen_of`; `unit/test_rag_chunking.py`: `test_no_passage_is_made_of_what_nothing_is_seen_of`, `test_no_passage_is_made_of_a_repeat_and_nothing_seen_after_it` |
| A file deleted while it is being added, or afterwards | `404`, or its document goes with it | `test_a_file_deleted_while_it_is_added_is_not_found`, `test_deleting_the_file_deletes_its_document` |
| A file that is still being read | The document waits; the file's events bring it back, or end it | `integration/test_rag_ingestion.py`: `test_a_document_waits_for_a_file_that_is_being_read`, `test_a_file_that_is_read_brings_back_only_its_own_documents` |
| A file that cannot be read | The document waiting for it fails at once with `file_unreadable`, no retry; one added as the file fails ends when it is cut | `integration/test_rag_ingestion.py`: `test_a_document_whose_file_could_not_be_read_says_so`; `integration/test_rag_notices.py`: `test_a_document_added_as_its_file_fails_ends_when_it_is_cut`, `test_the_files_failure_handled_twice_ends_the_document_once`, `test_a_document_deleted_before_its_file_fails_is_told_of_nothing` |
| A document that ends, ready or failed | Whoever asked for it is told once, by its title on one line, a failure with the page's reason; told again when a retry ends | `integration/test_rag_notices.py`: `test_whoever_added_a_document_is_told_once_that_it_can_be_searched`, `test_a_document_that_fails_is_told_with_the_reason`, `test_a_document_that_fails_is_tried_again_and_fails_again_is_told_twice`, `test_a_title_is_told_on_one_line_and_in_reading_order`; `unit/test_rag_notice_words.py` |
| A round put off, or a ready document embedded again for another model | Nobody is told, unless it fails | `integration/test_rag_notices.py`: `test_a_round_that_is_put_off_tells_nothing_and_the_end_is_told_once`, `test_embedding_a_ready_document_again_for_another_model_tells_nobody`, `test_embedding_again_that_fails_is_told` |
| A document whose file cannot be read | Its requester is told at once, as the uploader is told of the file | `integration/test_rag_notices.py`: `test_a_document_whose_file_cannot_be_read_is_told_at_once` |
| A document, or whoever asked for it, gone before the notice | Nobody is told, and nothing fails | `integration/test_rag_notices.py`: `test_a_document_deleted_before_its_notice_was_sent_tells_nobody`, `test_a_document_nobody_asks_for_any_more_tells_nobody` |
| Who asked has left the organization or deleted their account, or turned the kind off | Nothing is stored for them | `integration/test_rag_notifications.py`: `test_whoever_asked_and_is_no_longer_there_is_told_nothing_and_nothing_fails`, `test_both_kinds_can_be_turned_off_and_one_turned_off_stores_nothing` | <!-- pack:notifications -->
| An event delivered twice, a step that fails halfway, a delete while embedding | Changes nothing; goes on where it stopped; ends quietly | `integration/test_rag_ingestion.py`: `test_an_event_delivered_again_changes_nothing`, `test_a_step_that_fails_goes_on_where_it_stopped`, `test_a_document_deleted_while_it_is_embedded_ends_the_chain_quietly` |
| A day's budget used up, or the provider's quota | The document says it waits for it, and goes on by itself after 00:00 UTC (a provider's used-up quota: after an hour), at no cost of an attempt; after three days without progress the job fails it, saying so | `integration/test_rag_ingestion.py`: `test_a_used_up_budget_is_shown_and_waited_for`, `test_a_budget_used_up_today_is_waited_out_without_anybodys_help`, `test_a_providers_used_up_quota_is_waited_out_too`, `test_a_document_that_waits_for_a_budget_for_three_days_is_given_up_and_says_why` |
| No free place among the calls of the models | The document is put off at no cost of an attempt; a search is asked to come back (`429`) | `integration/test_rag_ingestion.py`: `test_waiting_for_a_place_costs_a_document_no_attempt`, `test_a_document_put_off_for_a_place_all_the_time_is_still_given_up_after_three_days`; `integration/test_rag_search.py`: `test_with_no_free_place_among_the_calls_of_the_models_a_person_is_asked_to_come_back` |
| A provider that fails or does not answer, or says it is busy (`429`) | The document stays `processing` and says that it waits for the provider, until it moves again; a busy one is put off, for a minute or as long as it asked, and spends no attempt, however often; after three days without progress the job fails it with `embedding_failed` | `integration/test_rag_ingestion.py`: `test_a_step_that_fails_goes_on_where_it_stopped`, `test_a_document_that_moves_again_no_longer_says_it_waits`, `test_a_busy_provider_costs_a_document_no_attempt`, `test_a_busy_provider_is_left_alone_for_a_minute_or_as_long_as_it_asked`, `test_a_document_that_only_waits_for_a_busy_provider_is_still_given_up_after_three_days` |
| A provider that fails to the last attempt; a missing model or refused key | `failed`, with the reason, and can be tried again | `integration/test_rag_ingestion.py`: `test_after_the_last_attempt_the_document_says_why_and_can_be_tried_again`, `test_a_missing_model_or_a_refused_key_ends_at_once` |
| A text the model will not take as too long | `failed` with `embedding_failed` at the first attempt | `integration/test_rag_ingestion.py`: `test_a_text_the_model_will_not_take_fails_the_document_at_once` |
| Another embedding model | Old documents are counted in `waiting_for_reindex`, not mixed in, until the job, whose work counts to everyone's day and to nobody's own | `integration/test_rag_ingestion.py`: `test_another_model_searches_its_own_documents_and_the_job_makes_the_others_anew`, `test_the_job_counts_its_work_to_everyones_day_and_to_nobodys_own`, `test_a_new_model_reaches_a_document_whose_adder_has_no_account_any_more` |
| More to embed for a new model than a day's budget allows | The job has at most 100 documents under way; those it has not taken keep their old vectors; one that waits its turn for more than three days is not failed while others go on, and all are when nothing has gone through for three days | `integration/test_rag_ingestion.py`: `test_the_job_fails_no_document_it_keeps_waiting_for_its_turn`, `test_the_job_gives_up_what_waits_for_a_budget_when_nothing_has_gone_through_for_three_days`, `test_keeping_a_document_waiting_is_not_taken_for_a_vector_made`, `test_documents_kept_waiting_hide_no_stuck_one_from_the_job`, `test_the_job_takes_on_no_more_than_it_has_not_finished` |
| The owner is marked deleted, as an account or an organization that Clerk has deleted is | Nothing of theirs is sent to a provider; what was waiting fails after its days | `integration/test_rag_ingestion.py`: `test_a_new_model_is_sent_nothing_of_a_deleted_person_or_organization`, `test_what_an_outage_left_is_not_sent_once_its_owner_is_deleted`, `test_a_file_read_after_its_owner_was_deleted_is_not_sent`, `test_no_further_batch_is_sent_once_the_owner_is_deleted` |
| Nothing has happened to a document for three days | The job fails it, so that it can be tried again, also while its file is still unread (files off); only one whose file ended as unsupported or failed is told that no text can be read from it (`file_unreadable`) | `integration/test_rag_ingestion.py`: `test_a_document_nothing_has_moved_for_days_is_failed_so_that_it_can_be_tried_again`, `test_a_document_whose_file_is_never_read_is_given_up_by_the_job` |
| Documents that differ in their titles alone, such as contracts from one template | Told apart: the title is part of what is embedded and searched by words | `integration/test_rag_search.py`: `test_documents_that_differ_in_their_titles_alone_are_told_apart` |
| A text or Markdown file, short or cut into parts, and a Word document before its first heading | A passage is labelled with the heading it stands under, or with nothing: never with the files' word for no place ("Document", "Document (2)") | `integration/test_rag_search.py`: `test_a_passage_of_a_file_read_as_one_text_is_labelled_with_its_heading`, `test_a_file_longer_than_a_part_keeps_its_heading_past_the_first_part`, `test_what_stands_before_a_words_first_heading_has_no_label` |
| Headings at the end of a passage, one or several in a row | They go on to the next passage with the text under them, as far as it holds them: no passage is longer than it may be | `unit/test_rag_chunking.py`: `test_headings_that_stand_together_go_on_together`, `test_a_heading_that_leaves_no_room_stays_behind_rather_than_overfill_a_passage`, `test_a_text_of_headings_only_is_not_cut_into_one_passage_each` |
| A heading longer than a label | It begins its section all the same, and names its passages, cut at 100 characters | `unit/test_rag_chunking.py`: `test_a_heading_longer_than_a_label_still_begins_its_section` |
| A `#` line in a fenced block of code, as a shell comment on a web page or in a Markdown file | No heading: it names no passage. A text file that the web reader shows as one block of code keeps its headings | `unit/test_rag_chunking.py`: `test_a_comment_in_a_code_block_is_not_a_heading`, `test_a_fence_that_holds_a_whole_text_hides_no_heading` |
| A word that stands in a heading, or in a file's name, and nowhere in a passage's text | Finds the passage: the later passages of a section by their label, any passage by the words of its title, with `-`, `_`, `.`, `/` and brackets taken as spaces | `integration/test_rag_search.py`: `test_a_word_of_a_heading_finds_the_later_passages_of_its_section`, `test_the_words_of_a_title_find_its_passages`, `test_a_files_name_finds_its_passages` |
| What is sent to the embedding model | The title and label on a line of at most 200 characters, a blank line, the passage's text; the same text again for another model; the question as written | `integration/test_rag_search.py`: `test_a_passage_is_embedded_under_what_it_is_about_and_stored_as_it_is`; `unit/test_rag_chunking.py`: `test_a_passage_is_embedded_under_one_line_of_what_it_is_about`; `integration/test_rag_ingestion.py`: `test_a_document_embedded_again_for_another_model_is_sent_as_it_was` |
| Quotes, `or`, `-`, a NUL, hidden characters in a query | Words, or refused | `integration/test_rag_search.py`: `test_quotes_and_operators_in_a_query_are_words`, `test_a_query_with_a_nul_character_is_refused`, `test_a_query_of_nothing_but_invisible_characters_is_refused` |
| A small knowledge base beside a huge one | Gets all its passages | `integration/test_rag_search.py`: `test_a_tenant_with_three_passages_beside_thousands_gets_all_three` |
| Text without spaces (Chinese, Thai), one huge word, one huge paragraph | Cut at full stops, or anywhere, never between a letter and its mark | `unit/test_rag_chunking.py` |
| A passage that orders the model about, or writes `[1]` | It is data between marks; its `[1]` becomes `(1)` | `integration/test_rag_search.py`: `test_a_passage_that_orders_the_model_about_is_data`; `unit/test_rag_answering.py`: `test_a_passage_cannot_close_its_marks_or_write_a_citation` |
| A citation that names no passage, or one written another way | Removed; read as `[n]` | `integration/test_rag_search.py`: `test_a_citation_that_names_no_passage_is_removed`; `unit/test_rag_answering.py`: `test_a_citation_written_another_way_is_read_the_same` |
| A number in full-width brackets (`【1】`, `［1］`) that begins a line, after spaces or the mark of a list or a heading | It numbers a section, as in Chinese and Japanese texts: left as written, and cites nothing. Anywhere else it is a citation | `unit/test_rag_answering.py`: `test_a_full_width_number_that_begins_a_line_numbers_a_section_there`, `test_elsewhere_a_full_width_number_is_a_citation` |
| A number in brackets in code | Stays, and is no citation, on the server and on the page | `unit/test_rag_answering.py`: `test_brackets_in_code_of_any_kind_are_left_as_they_are`; panel: `paragraphs.test.ts`, "leaves a number in … as text" |
| A provider that fails halfway through a document, or is very slow | What was paid for is kept; the rest is another event's | `integration/test_rag_ingestion.py`: `test_what_was_paid_for_is_kept_when_a_later_request_fails`, `test_a_run_asks_for_nothing_more_after_forty_seconds` |
| A model that reads less at once than the passages make | Asked once more with fewer passages; one too small even for those answers `400 CONTEXT_TOO_LONG` | `integration/test_rag_search.py`: `test_a_model_that_reads_less_at_once_is_asked_again_with_fewer_passages`, `test_a_model_too_small_for_one_passage_refuses_the_question`, `test_a_model_is_asked_twice_at_most` |
| Nothing near enough | Said so, without asking a model | `integration/test_rag_search.py`: `test_with_nothing_near_enough_no_model_is_asked` |
| A model that thinks up to its limit before the first word | The limit is `LLM_MAX_OUTPUT_TOKENS`, not one of the knowledge base's own; an answer cut with no word says so once and that a narrower question may fit, not "try again", and the page adds no line of its own | `integration/test_rag_search.py`: `test_an_answer_asks_for_no_token_limit_of_its_own`, `test_a_model_that_declines_is_cut_or_says_nothing`; panel: "says once that the model ran out of room before it wrote a word" |
| A search or a model that takes long | The request ends within 80 seconds, before the browser gives up (90): the question's embedding has 40 of them at most, retries included, the model gets what the search left, and with nothing left it is not asked and the answer is a `503`. A model that fails once the time is over is told as too slow, with the advice to ask something narrower | `integration/test_rag_search.py`: `test_what_the_search_took_comes_off_the_time_the_model_has`, `test_with_no_time_left_after_the_search_no_model_is_asked`, `test_a_model_that_fails_once_the_time_is_over_was_too_slow`; `unit/test_llm_embeddings.py`: `test_a_questions_vector_has_less_time_than_a_documents`, `test_a_silent_provider_cannot_hold_a_question_for_three_attempts`; `unit/test_rag_page.py`: `test_an_answer_ends_before_the_browser_gives_up` |
| No language model | Search works, and the page offers it alone; an answer says what to set | `integration/test_rag_search.py`: `test_with_no_language_model_a_search_works_and_an_answer_does_not`; panel: "offers the search alone and says what to set, before anything is asked", "names both models' settings when an answer is refused for one, while search still works" |
| No embedding model | Nothing is added or searched; delete works | `test_without_an_embedding_model_it_says_what_to_set`; panel: "names the missing embedding settings, offers no asking or adding, and keeps delete" |
| A transaction held while a model is waited for | None is | `integration/test_rag_search.py`: `test_no_transaction_is_open_while_a_model_is_waited_for` |
| Too many at once, or too often | `429` at once | `integration/test_rag_search.py`: `test_past_its_places_a_search_or_an_answer_is_refused_at_once`; `test_a_user_searches_and_asks_so_often_a_minute`, `test_a_knowledge_base_holds_so_many_documents` |
| A document or a query in a log line | Never | `integration/test_rag_ingestion.py`: `test_no_log_line_holds_the_words_of_a_document_or_a_query` |
| Markup in a title, label, passage or answer; a link that is not a web address | Shown as characters; not linked | panel: "is shown as text, in titles, passages, answers and labels", "links a page's address when it is http or https, and only then" |
| A question or a passage in an address or an analytics property | Never | panel: "goes into no address, attribute a report copies, or analytics event" |
| Somebody types on while an answer is written, or a search runs | The result arrives and the keyboard stays in the box | panel: "leaves the keyboard in the box" |
| A citation by keyboard | A button named after its document opens the passage, and a link returns | panel: "makes each citation a button named after its document, which opens that passage", "opens a citation from the keyboard" |
| A web page longer than one read keeps (100,000 characters of Markdown, `SCRAPE_MAX_BYTES` of the page) | Its first part is added; the answer says `truncated`, and the page says so | `test_a_page_longer_than_is_read_is_added_in_its_first_part_and_says_so`; panel: "says when only the first part of a long page was added" | <!-- pack:scrape -->
| A web page cut before any of its text was reached: a large script or picture ahead of it, or a read that ran out of time | `400 INVALID_REQUEST`, saying that none of its text could be read; it is not said to hold none, or to need its scripts | `test_a_page_cut_before_any_of_its_text_is_not_said_to_hold_none` | <!-- pack:scrape -->
| The page a web page came from is refused, or the knowledge base is full | Nothing is added; a full one reads no page | `test_a_page_that_cannot_be_added_adds_nothing`, `test_a_page_counts_against_the_limits_of_reading`, `test_a_full_knowledge_base_reads_no_page` | <!-- pack:scrape -->
| The assistant's model asks to search | The caller's own passages only, bounded, no error repeating the query | `integration/test_rag_model_tools.py` | <!-- pack:assistant -->

## Extend it

- **Another source of documents:** a value of `DocumentSource`, its `CHECK` in a new migration, a method of `KnowledgeService` that ends in `_add`, and a route; then `pnpm contracts`, and a name for it in `SOURCES` of `features/knowledge/describe.ts`, without which the page does not type-check. What is stored is text: everything after it works unchanged. The table lets only a page keep a `url`, and only a file a `file_id`.
- **Another order of results:** `domain/ranking.py` is the whole of it; `fused` takes the two lists and `passages_of` makes passages. A reranker that asks a model goes between those two calls in `KnowledgeService.search`, where no transaction is open: `domain/` calls nothing.
  The pack `rerank` is one that asks a provider's model: it orders what `fused` gives, before `passages_of` ([Reranking](rerank.md#in-the-knowledge-base)). <!-- pack:rerank -->
- **Another chunk size:** the constants of `domain/chunking.py`. A passage is at most 4,000 characters, the table's `CHECK`: a longer one needs a new migration. Documents already cut keep their passages; delete and add them again.

### Recipe: vectors of another size

The column is `vector(1024)` and every model gives 1,024 numbers: a model with fewer is filled with zeros, which changes no similarity, and needs **no change at all**. Change the size to use a model's longer vectors, or to store less.

1. `EMBEDDING_DIMENSIONS` in `apps/api/app/modules/llm/domain.py`. Providers that take a size are asked for it, the mock gives it, a longer vector is refused, and a batch holds fewer texts where the answer to a full one would be too long to read.
2. A new migration (never edit an applied one):

```sql
SET LOCAL search_path = pg_catalog, public, extensions;

-- Vectors of two sizes cannot stand in one column: they are dropped, and the passages' text stays. PostgreSQL rebuilds
-- the index on the column. The table is locked while it is rewritten.
-- squawk-ignore changing-column-type
ALTER TABLE app.rag_chunks ALTER COLUMN embedding TYPE vector(1536) USING NULL;

-- Documents that were searched wait for the job reindex-knowledge. Row-level security is forced, so the update runs as
-- the role that writes this column while the application runs.
SET LOCAL ROLE app_worker;
UPDATE app.rag_documents SET embedding_model = NULL WHERE status = 'ready';
RESET ROLE;
```

3. Change the documents that state 1,024: this page, `docs/features/llm.md`, `docs/operations.md` and LLM-14 in the specification. No test names the size: run the suite.
4. Deploy: apply the migration, then the code, and do it while nothing is being added: between the two, searches and processing fail, because vectors of two sizes cannot be compared. Then run `uv run python -m app.cli job reindex-knowledge` and `uv run python -m app.cli job drain-outbox` in `apps/api` (or wait for the schedules): the job has at most 100 documents under way at a time, and `drain-outbox` embeds them. Repeat until the job reports `"reindexed": 0` and a search reports `"waiting_for_reindex": 0`. Until then those documents are not searched.

PostgreSQL's HNSW index holds at most 2,000 numbers of type `vector`. For more, the column has to be `halfvec(N)` with `halfvec_ip_ops` (up to 4,000), and the casts in `adapters/repository.py` `::halfvec`. The index was made on this server; the application was not run with it.

### Recipe: another store than PostgreSQL

**Not run.** The port is `KnowledgeRepository` (`ports.py`), and `module.py` builds it with `kernel.transactions(PgKnowledgeRepository)`: give it your factory instead. Keep the documents in PostgreSQL (their state, the hash that makes content unique, the events) and move only the passages: `by_meaning`, `by_words`, `store_passages`, `pending`, `write_vectors`, `restart_vectors`, the counts that `advance`, `finish` and `fail` make, and the passages that `embedded_within` looks for. `by_words` looks in the document's title, the label and the text (the migration's trigger does that here), and `pending` gives each passage's label, which is embedded with it.

What your store must promise about tenants:

- A read a request makes returns the passages of that request's owner and no other: filter inside the query, by the owner stored with each passage (copied from its document, as the migration's trigger does), never after it. It still returns `limit` passages when the owner has that many.
- Row-level security does not reach it, so there is no second guard. Write tests like `test_rag_rls.py` against your adapter.
- A passage goes when its document goes: on delete, and when its file, its person or its organization is deleted. PostgreSQL does all of that by cascading, and no event says it happened, so your store needs a job that deletes the passages of documents that no longer exist. That job is not written.
- The calls are made inside a database transaction today. A slow store holds a connection: move them out of it.

## Limits and cost

- Adding a document embeds all its text once; searching embeds the query; an answer adds one call of the language model, with up to 30,000 characters of passages (about 8,000 tokens) and at most `LLM_MAX_OUTPUT_TOKENS` tokens back (8,192 as shipped, a model's thinking included; the instructions ask for a brief answer). The request has 80 seconds. A model that thinks for long can use up either: with Claude, `LLM_EFFORT` says how much it thinks ([Claude models](llm.md#claude-models)). All of it counts against the day's budgets of the `llm` pack, to the person who asked.
- A text is at most 200,000 characters, a document at most 2,000 passages, a knowledge base `RAG_MAX_DOCUMENTS_PER_OWNER` documents.
- The HNSW index is shared by all owners and filtered per search: a small knowledge base beside a huge one is found, at the price of a longer scan.
- The search by words reads every passage of the knowledge base it searches, since row-level security keeps PostgreSQL from using the word index there. Its time grows with the number of passages: measured on a busy laptop, about 25 ms at 10,000 and 0.2 to 0.35 s at 30,000 for words that few passages hold (`local`). A knowledge base of hundreds of thousands of passages needs a measurement of its own, against `DATABASE_STATEMENT_TIMEOUT_MS` (10 s).

## What it does not do

- **The search by words knows no language** and needs every word of the query (PostgreSQL's `simple` configuration): a natural question is found by meaning, not by words, and a part of a Chinese word is not found by words. Of the passages that hold the words, at most 5,000 are ranked: in a very large knowledge base a common word finds some of them, not the best of all.
- **The passages of a long sheet after the first do not hold the names of its columns:** a sheet of 300 rows made 7 passages, and 6 of them held none of the names (measured). Their label is the sheet's name, so what a column means is not found or said by them.
- No OCR of its own: it reads the text the files pack read, and a scanned PDF that nothing read has none.
  With [reading scans](ocr.md), a scanned PDF or a picture is read first, and its passages name the page of the scan. <!-- pack:ocr -->
- It does not tell a content filter from a refused key: a text that the embedding provider's filter refuses is `failed` with `not_configured` although nothing is set up wrong, and a retry is refused again; a question it refuses answers `503 NOT_CONFIGURED`.
- No reading of a page again on a schedule, and no crawling.
- No reranker, no folders or tags, and no permission finer than the workspace.
  That is the knowledge base alone: with the pack `rerank`, which is here, and a reranker set up, a search's first candidates come in its order ([Reranking](rerank.md#in-the-knowledge-base)). <!-- pack:rerank -->
- Each question stands alone: no conversation and no streaming.
- A document's words can still mislead the model: what a passage says goes into the answer, true or not, and a passage written to steer the model may do so, marks and all. Show the sources, as the page does; give an answer no rights; let no tool act on one.
- After a change of the embedding model, a document is not searched, by words either, until it is embedded again. The job takes on at most 100 documents a run, over all workspaces together, and runs once a day as shipped: for thousands of documents, run `reindex-knowledge` and `drain-outbox` more often, or expect it to take weeks.
- Reindexing spends everyone's day (`LLM_TOKENS_GLOBAL_PER_DAY`): a large knowledge base can use it up, and until 00:00 UTC no other call of the models is then made. With more documents than one day's budget can embed, this repeats on the following days until all are done (at most 100 are under way at a time, and none of them is failed for waiting its turn): raise `LLM_TOKENS_GLOBAL_PER_DAY` for the change.
- On plain PostgreSQL (not Supabase), `CREATE EXTENSION vector` in the migration needs a superuser, once.

For a conversation about the documents, with answers that stream, use the assistant, which searches them with `search_knowledge`. <!-- pack:assistant -->

## Evidence

`mocked` and `local`: the API tests against local PostgreSQL with the mock models, the page with its test tools and axe, and one look in a real browser against the mocks (recorded with the template's evidence, `dev-docs/evidence/`). **No model provider has been asked** (`NOT RUN`). A small open model on the same machine has: 20 of 20 answers about three short documents were right. Of them 18 named their source, and 2, to a question that no document answers, said so and named none ([what was seen](llm.md#seen-with-a-small-model)). How good the search is in a large knowledge base has not been observed. The recipe for another vector size was run on a copy of this repository at 1,536: the migration, the job, `drain-outbox` and a search on two documents, and the tests of the models and of the knowledge base.

```bash
cd apps/api && uv run pytest --require-db -q tests/integration/test_rag_*.py tests/unit/test_rag_*.py
cd ../.. && pnpm --filter web exec vitest run src/features/knowledge
```
