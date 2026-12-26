# Reranking

Put passages in the order of how well each answers a question, through Cohere, Voyage, Jina or a server of your own, with a mock for a laptop without an account. Pack `rerank` (aliases `reranker`, `ranking`), requirements RRK-01 to RRK-05 (§10.11 of the [specification](../../dev-docs/engineering-implementation-plan.md)).

Take this when a search already gave you passages and you want the best ones first: it finds nothing by itself.
The knowledge base uses it on what its own search finds. <!-- pack:rag -->

**The reranking provider receives the question and every passage of a call**, and can read them. Tell your users so if a question or a passage can be about a person.
With the knowledge base and a reranker set up, that is every question searched there and the passages the search found first, each under its document's title and its label. <!-- pack:rag -->

## What it does

- A page, `/rerank`, in the Tools menu, to try a provider on: a question, passages one per line, and the passages best first with their scores.
- `POST /api/v1/rerank`, and `POST /api/v1/orgs/{org_id}/rerank` in an organization.
- `RerankService.rerank(ctx, query, documents)` for your own modules, and `RerankService.order_for_search(ctx, query, texts, seconds_left)` for a search that has an order of its own and must answer when the reranker cannot.
- In the knowledge base, with a reranker set up (`sandbox` or `live`), a search's first 40 candidates come in its order, and the answer says so ([In the knowledge base](#in-the-knowledge-base)). <!-- pack:rag -->
- A check on `/integrations` and in `pnpm check:setup`.

A call reads no data of a user or an organization, so anyone signed in may rerank (permission `rerank:run`). Nothing is stored: there is no table, no history and no cache.
The assistant has no tool for it: a tool reads something, and this orders what another tool read. <!-- pack:assistant -->

## Use it

### Settings

| Variable | Default | What it is |
|---|---|---|
| `RERANK_MODE` | `mock` | `mock` orders by shared words and calls nothing. `sandbox` and `live` ask the provider: `mock` and `sandbox` are refused in production, `live` outside it. `disabled` answers `503 NOT_CONFIGURED` |
| `RERANK_PROVIDER` | `cohere` | `cohere`, `voyage`, `jina`, or `compatible`: [a server of your own](#a-server-of-your-own) |
| `RERANK_API_KEY` | | The provider's key. `sandbox` and `live` refuse to start without it, except with `compatible`, whose server may ask for none |
| `RERANK_MODEL` | the provider's | Without it: `rerank-v5.0-pro` (Cohere), `rerank-3` (Voyage), `jina-reranker-v3.5` (Jina), which their documentation named as current on 2026-12-25. A server of your own is sent no model, and uses the one it serves, unless you name one |
| `RERANK_BASE_URL` | the provider's | Another address in place of the provider's own, without the provider's path: a gateway, or a server of your own, which has no other (`sandbox` and `live` refuse to start without it then). `https`, in ASCII (a name in another script in its `xn--` form), without a user name, a password, a query or a fragment. `http` is taken only to this machine and only while `APP_ENV` is `local` or `test`: the name `localhost`, an address of `127.0.0.0/8`, or `[::1]`. Not `localhost.` with a final dot, not `[::ffff:127.0.0.1]` (an IPv4 address written as an IPv6 one) and no other name that resolves to this machine: which host is this machine is decided by this rule, the same on every Python release. An `http` call is made directly, never through a proxy of the environment (`HTTP_PROXY`, `ALL_PROXY`); an `https` one uses it, which only tunnels it. No redirect is followed |
| `RERANK_TIMEOUT_SECONDS` | `10` | For one call with its retries, above 0, up to 30. Not a hard bound: looking the name up, and waits that add up, can pass it ([How it works](#how-it-works)) |
| `RERANK_MAX_DOCUMENT_CHARACTERS` | `4000` | What is sent of each passage, from its start: 100 to 32,000 |
| `RERANK_CALLS_PER_USER_PER_MINUTE` | `60` | 1 to 6,000 |
| `RERANK_CALLS_PER_USER_PER_DAY` | `2000` | One user's, in every workspace together, 1 to 1,000,000. A day ends at 00:00 UTC |
| `RERANK_CALLS_GLOBAL_PER_DAY` | `20000` | Everyone together, 1 to 10,000,000 |
| `RERANK_MAX_CONCURRENT_CALLS` | `4` | In flight at once per API instance, 1 to 16 |
| `RERANK_KNOWLEDGE` | `true` | `false`: a search of the knowledge base asks no reranker and keeps its own order, as it does in `mock` and `disabled` whatever this says. The route, the page and other modules still rerank | <!-- pack:rag -->

`mock` needs no account at a provider: run `pnpm dev`, open `/rerank`, enter a question and a few passages. The mock gives a passage the share of the question's distinct words it holds, in lower case: 1 when it holds them all, 0 when it holds none. It knows nothing of meaning: `refund` and `refunds` are two words to it.

To rerank for real:

1. Create a key at the provider ([Cohere](https://docs.cohere.com/docs/rerank), [Voyage](https://docs.voyageai.com/docs/reranker), [Jina](https://jina.ai/reranker)) and **set a spending limit there**, where it has one.
2. In `.env`: `RERANK_MODE=sandbox`, `RERANK_PROVIDER=…`, `RERANK_API_KEY=…`.
3. Check it: `pnpm check:setup`. The check asks which of two sentences answers a question, once, which costs one call. It passes when an order comes back and says which sentence came first: if it is the wrong one, look at `RERANK_MODEL`.

### A server of your own

`RERANK_PROVIDER=compatible` sends one request, `POST <RERANK_BASE_URL>/rerank` with `{"query", "documents", "return_documents": false}` and `"model"` when `RERANK_MODEL` names one, and reads the list of an answer under `results` or `data` or alone, each item's score as `relevance_score` or `score`. As their documentation said on 2026-12-25 (no server was run):

| Server | Version read | Takes this request | `RERANK_BASE_URL` |
|---|---|---|---|
| [Infinity](https://michaelfeil.eu/infinity/latest/cli_v2/) | 0.0.78 | Yes: `POST /rerank` | `http://localhost:7997` on your machine (its default port); with its `--url-prefix /v1`, end the address with `/v1` |
| [vLLM](https://docs.vllm.ai/en/latest/models/pooling_models/scoring/) | 0.35 | Yes: `/rerank`, `/v1/rerank` and `/v2/rerank` are the same | The server's address, with or without `/v1` |
| [Text Embeddings Inference](https://huggingface.github.io/text-embeddings-inference/openapi.json) | 1.10.1 | No: it names the documents `texts`. Its answer is read, so an adapter for it only words the request ([Extend it](#extend-it)) | |

`RERANK_API_KEY` is the key the server was started with (`--api-key`, in both), or empty. It is sent as `Authorization: Bearer <key>`; that each server reads it there is not said on the pages read. On your machine the address may be `http`; anywhere else the server needs `https` in front of it.

### HTTP

```http
POST /api/v1/rerank
Authorization: Bearer <Clerk session token>
Content-Type: application/json

{
  "query": "when is a refund paid",
  "documents": ["Parcels leave within a day.", "A refund is paid within ten days.", "The shop opens at nine."]
}
```

`query` has 1 to 1,000 characters once the characters that hide or reorder text are removed and each run of whitespace is one space, and at most 4,000 as it is sent; one of which nothing can be seen is refused. `documents` holds 1 to 100 texts; each loses the same characters and the whitespace around it, keeps its line breaks, and is cut to `RERANK_MAX_DOCUMENT_CHARACTERS` from its start. `top_n` is optional, 1 to 100: only the best that many.

The mock answers:

```json
{
  "results": [
    {"index": 1, "score": 0.8},
    {"index": 0, "score": 0.2},
    {"index": 2, "score": 0.0}
  ],
  "provider": "mock",
  "model": "shared-words"
}
```

`results` names every document exactly once, by its `index` in the list you sent, best first. A document of which nothing can be seen (empty, spaces, joiners or marks alone) is not sent and comes last. The same text twice is sent once, and its copies come side by side with the one score. No text is repeated in the answer: read it from your own list. `model` is empty when a server of your own chose it.

**A score is the provider's own.** It orders the documents of one call, and compares with nothing across calls, models or providers:

| Provider | What its documentation says of a score (read 2026-12-25) |
|---|---|
| Cohere | "Normalized to be in the range [0, 1]", and for its current models "calibrated". It also says that 0.9 does not mean twice as relevant as 0.45 |
| Voyage | "The relevance score of the document with respect to the query". No range is promised |
| Jina | "Higher is more relevant". No range is promised |
| A server of your own | Whatever its model and its settings give: nothing here promises a range |
| The mock | The share of the question's words, 0 to 1 |

So drop nothing under a fixed score unless you chose the provider and the model the number belongs to. An empty document has the lowest score of its call, and 0 at most.

| Status | `code` | When |
|---|---|---|
| `400` | `INVALID_REQUEST` | The provider refused the request: a text longer than its model reads, or words it does not take |
| `401`, `403`, `404` | | Not signed in; not allowed; not a member of the organization |
| `422` | `VALIDATION_FAILED` | A field outside its bounds. The answer repeats neither the question nor a document |
| `429` | `RATE_LIMITED` | The caller's calls a minute, or no free place; `Retry-After` |
| `429` | `BUDGET_EXCEEDED` | The caller's calls of the day, everyone's, or the provider's plan is used up; `Retry-After` |
| `503` | `NOT_CONFIGURED` | `RERANK_MODE=disabled`, or the provider refused the server's key, model or address |
| `503` | `DEPENDENCY_UNAVAILABLE` | The provider did not answer in time, is down or busy, or answered with something that is no order of the documents |

### From another module

```python
from app.kernel.tenancy import TenantContext
from app.modules.rerank.api import RerankService


def best_first(rerank: RerankService, ctx: TenantContext, question: str, notes: list[str]) -> list[str]:
    return [notes[ranked.index] for ranked in rerank.rerank(ctx, question, notes, top_n=5)]
```

In `app/bootstrap.py`, give your module's builder the parameter and pass `rerank.service`; a module made by `pnpm new:module` is built after `rerank`. The permission, the bounds and the limits are the route's. What you pass is sent to the provider: pass one caller's texts in one call, and none the caller may not read.

The call blocks while the provider answers. In a route, run it on threads of its own (`OwnThreads`), as `routes.py` does.

A job or an event handler has no request, so nothing hands it the `TenantContext` that the permission check needs: store the user's ids with the work and build the personal one from them, `TenantContext(user_id, external_user_id, ContextKind.PERSONAL)` (`app/kernel/tenancy.py`), then call `rerank` as it is; the calls count against that user. An organization's context needs the membership read first, which the identity module does not offer outside a request.

A search of your own that must answer whatever the reranker does asks for an order instead:

```python
from collections.abc import Sequence

from app.kernel.tenancy import TenantContext
from app.modules.rerank.api import RerankService


def in_the_rerankers_order(
    rerank: RerankService, ctx: TenantContext, question: str, found: Sequence[str], seconds_left: float
) -> list[str]:
    order = rerank.order_for_search(ctx, question, found, seconds_left)
    return list(found) if order is None else [found[index] for index in order]
```

Give a search of your own the service only where a reranker is set up (`RERANK_MODE` is `sandbox` or `live`): the mock's order is by shared words, and worse than a real search's own.

`order_for_search` never raises. It sends the first 40 texts, as one call of `ctx` under the same limits, and gives every index back once: those 40 in the reranker's order, the rest after them as they were. It gives `None`, and writes one log line, `rerank_search_skipped`, with a reason and nothing of what was asked, when the order you have is to stand ([the reasons](#the-reasons-a-search-keeps-its-own-order)). With fewer than two texts it asks nothing and writes nothing. Call it when your read has ended and no transaction is open: a provider's wait must hold no database connection.

<!-- pack:rag:start -->
### In the knowledge base

With both packs and a reranker set up (`RERANK_MODE` is `sandbox` or `live`, and `RERANK_KNOWLEDGE` is not `false`), `KnowledgeService.search` asks it, and so do `POST /api/v1/rag/search`, `POST /api/v1/rag/answer` and the page `/knowledge`, which all search through it. Otherwise the knowledge base holds no reranker: nothing is asked, counted or logged, `reranked` is false, and a search is what it was without the pack. The mock never reorders it: the mock's order is by shared words, worse than the search's own beside a real embedding model. To see it reranked on your machine, set `RERANK_MODE=sandbox` with a provider's key, or with a server of your own (`RERANK_PROVIDER=compatible`, `RERANK_BASE_URL=http://localhost:…`, no key).
The assistant's tool `search_knowledge` searches through it too, so each search its model makes there is one reranking call of the user's. <!-- pack:assistant -->
A search then goes like this:

1. The search reads and fuses its two lists as it does without the pack ([A knowledge base](rag.md#how-it-works)).
2. Once the read has ended and no database connection is held, the first 40 fused candidates go to the reranker in one call. Each is sent as the embedding model read it: one line with its document's title and, where there is one, its label, a blank line, then the passage. A passage that says little alone ("Sixteen weeks are paid.") is then judged with the title it stands under.
3. The passages are built from the new order: neighbours of one document are still joined, `limit` cuts after that, and candidates past the 40th follow as they were. A passage keeps its document, title, label and text.
4. The search's answer says `"reranked": true`. A passage's `score` is still the fusion's, so with `reranked` the scores no longer fall from one passage to the next. The answer of `POST /api/v1/rag/answer` has no such field: it is written from the passages in the order the search gave.

The call is the caller's: it needs `rerank:run`, counts against their calls of the minute and of the day and against everyone's day, and takes a place among the calls in flight. The reranker is given what is left of the search's 80 seconds, `RERANK_TIMEOUT_SECONDS` at most, which is not a hard bound ([How it works](#how-it-works)). What it took comes off the time an answer's model has: with none left, the answer is `503 DEPENDENCY_UNAVAILABLE` and no model is asked.

**It never fails a search.** When the caller is over a limit, the plan is used up, the provider is down, slow or answers with something that is no order, the search answers in its fused order with `"reranked": false`, and one log line says why ([the reasons](#the-reasons-a-search-keeps-its-own-order)). With fewer than two candidates nothing is asked.

Two things to know before real users search:

- **The places.** The knowledge base runs 8 searches at once (`RAG_MAX_CONCURRENT_SEARCHES`) and the reranker 4 calls (`RERANK_MAX_CONCURRENT_CALLS`): a search that finds no place keeps its own order (`rate_limited` in the log). Raise the reranker's places to the searches' if you see it.
- **The numbers.** Each search of two candidates or more is one call: a user's 2,000 calls a day are 2,000 reranked searches, and everyone's 20,000 are shared with the route. Past them a search keeps its own order until 00:00 UTC.

`RERANK_KNOWLEDGE=false` turns only this off; `RERANK_MODE=mock` and `disabled` leave the knowledge base without a reranker too.
<!-- pack:rag:end -->

### The reasons a search keeps its own order

`rerank_search_skipped` has one field, `reason` (and `error_type` with `fault`). Its level says who has to do something:

| `reason` | Level | When |
|---|---|---|
| `disabled` | INFO | `RERANK_MODE=disabled`, for a search that asks whatever the mode is |
| `forbidden` | INFO | The caller may not rerank: only once you narrow `rerank:run` |
| `rate_limited` | INFO | The caller's calls of the minute, or no free place among the calls in flight |
| `budget_exceeded` | INFO | The caller's day, everyone's day, or the provider's plan |
| `no_time` | WARNING | Nothing was left of the search's time |
| `dependency_unavailable` | WARNING | The provider did not answer in time, is down or busy, or its answer was no order |
| `invalid_request` | WARNING | The provider refused the request (a text too long for its model, for one), or the question is outside a call's bounds |
| `provider_rejected` | ERROR | The provider refused the key, the model or the address: nothing is reranked until you act |
| `fault` | ERROR | Anything else |

A provider's failure writes a second line before it, `rerank_request_failed` (WARNING), with `provider`, `reason` (the provider's short error code where its answer had one, else the kind of failure) and `http_status` where there was an answer.

### In the UI

`RerankPanel` from `@/features/rerank` is the whole page: it mounts anew when the user or the organization changes. To rerank from a panel of your own, call `api.rerank(orgId, { query, documents })` from `useApi()`.

## Take it elsewhere

In an app made from this template, the pack's files and lines come together: see [the features index](README.md). `pnpm --silent pack:show rerank --summary` lists every file and every line of the shared ones. <!-- pack:template -->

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
  apps/api/app/modules/__init__.py
  apps/api/app/modules/rerank/__init__.py
  apps/api/app/modules/rerank/adapters/__init__.py
  apps/api/app/modules/rerank/adapters/cohere.py
  apps/api/app/modules/rerank/adapters/compatible.py
  apps/api/app/modules/rerank/adapters/http.py
  apps/api/app/modules/rerank/adapters/jina.py
  apps/api/app/modules/rerank/adapters/mock.py
  apps/api/app/modules/rerank/adapters/voyage.py
  apps/api/app/modules/rerank/api.py
  apps/api/app/modules/rerank/domain.py
  apps/api/app/modules/rerank/ports.py
  apps/api/app/modules/rerank/service.py
tests:
  apps/api/tests/__init__.py
  apps/api/tests/cpu_budget.py
  apps/api/tests/stub_server.py
  apps/api/tests/unit/__init__.py
  apps/api/tests/unit/test_own_threads.py
  apps/api/tests/unit/test_provider_address.py
  apps/api/tests/unit/test_provider_http.py
  apps/api/tests/unit/test_rerank_adapters.py
  apps/api/tests/unit/test_rerank_domain.py
  apps/api/tests/unit/test_rerank_service.py
  apps/api/tests/unit/test_text.py
packages:
  anyio
  httpx>=0.29,<0.30
  pydantic>=2.14,<3
  pytest>=9.1,<10
```

`pytest tests/unit` runs these tests with no database and no fixture of the template. An adapter is any class with a `name`, a `model` and `rerank(query, documents, timeout_seconds=None) -> tuple[Ranked, ...]` (`ports.py`), and `domain.py` uses no framework.

Write or adapt these:

| File | What it takes from the template | What to give it |
|---|---|---|
| `modules/rerank/settings.py` | `CoreSettings`, `Mode`, `mode_problems`, `secret`, `key_problems`, `Reservation` | Your configuration with the same fields: `rerank_mode` (`mock`, `sandbox`, `live`, `disabled`), `rerank_provider`, `rerank_api_key: SecretStr \| None`, `rerank_model`, `rerank_base_url`, the timeout, the cut and the four bounds. Refuse to start with `mock` or `sandbox` in production, with `live` outside it, without a key in `sandbox` or `live` (a server of your own may have none) and without the address of such a server. Refuse a key that is not printable ASCII without spaces (it goes into a header, and the error would quote it) and an address for which `may_be_sent(url, plain_http=…)` of `kernel/infrastructure/provider_address.py` says no (`plain_http` true in local and test only) |
| `modules/rerank/module.py` | `Kernel`, `Contribution`, `pick`, `AuthDeps`, the diagnostics types | `reranker = CohereReranker(api_key=key, model="rerank-v5.0-pro", timeout_seconds=10.0)` (or `VoyageReranker`, `JinaReranker`, `CompatibleReranker(base_url=…, api_key=None, model="", timeout_seconds=10.0)`, `MockReranker()`, `None` for `disabled`), then `RerankService(reranker, limiter, max_document_characters=4000, calls_per_user_per_minute=60, calls_per_user_per_day=2000, calls_global_per_day=20000, max_concurrent_calls=4)`. Call `reranker.close()` at shutdown (`MockReranker` and `None` have none) |
| `modules/rerank/routes.py` | `AuthDeps`, `requires`, `errors`, FastAPI | Your authentication giving `ctx = TenantContext(user_id=…, external_user_id=…, kind=ContextKind.PERSONAL)`, a request model that inherits `StrictInput`, and `await OwnThreads(4).run(lambda: service.rerank(ctx, body.query, body.documents, body.top_n))`. `rerank` checks and cleans what it is given itself; the checks of the request model make a refusal a `422` that names the field |
| Your error answers | `kernel/http/problem.py` | Handlers for `DomainError` and for a body that does not fit, or every refusal is a `500` and a `422` repeats what was sent: [the index gives both](README.md#what-the-template-does-around-every-feature) |
| The limiter `service.py` asks | `RateLimiter(tx, clock)` over `Transactions[KernelStore]` | Keep `rate_limit.py` and give it a `tx.as_system()` whose `.repo.increment_counter(bucket_key, window_start) -> int` counts in a store all your instances share, and whose `.repo.prune_counters(older_than, limit) -> int` drops the old counts when `prune(60)` runs, once a day. Or write a class with `hit(bucket, limit, window_seconds) -> None` that raises `RateLimitedError(retry_after_seconds=…)` and change the one import in `service.py` |
| `tests/architecture/test_http_clients.py`, with an empty `tests/architecture/__init__.py` (optional; without that file: `No module named 'app'`) | The template's list of the files that may build an HTTP client | It fails a client built anywhere else. Put your source folders and your files in the lists at its top; `modules/rerank/adapters/http.py` builds one |
| `modules/rerank/probe.py` | The diagnostics types of `app/kernel/diagnostics.py` | Leave it out if you have no integration check |
| The lines marked `pack:rerank` in the knowledge base's `service/knowledge.py`, `domain/model.py`, `module.py` and `routes.py` | The pack `rag` ([its guide](rag.md#take-it-elsewhere), which takes this list first) | Nothing, with that pack. In a search of your own: `service.order_for_search(ctx, query, texts, seconds_left)`, as [above](#from-another-module) | <!-- pack:rag -->

The web part is under `apps/web/src/`, and every file of it uses the template's web kit:

| File or lines | Needs | In its place |
|---|---|---|
| `features/rerank/index.ts`, `features/rerank/rerank-panel.tsx` | React; `useApi`, `useAction`, `useFocusAfterRender` and `typedOn`, `TenantScope`, `PanelBoundary`, `TextField`, `FormError`, `inputErrors`, `ApiError`, the state views and the generated types | Your fetch call and your form; the rules to keep are [below](#edge-cases-handled) |
| `features/rerank/rerank.module.css` and its `.d.ts` | CSS modules and the shared classes (`card`, `stack`, `list`, `list-item`, `inline-form`, `button`, `button-primary`, `notice`, `notice-warning`, `muted`, `page-heading`, `field-error` and `visually-hidden`: without the last, the line that announces an order shows on the screen) | Your own styles |
| `app/rerank/page.tsx` | The Next.js App Router | A route that renders the panel |
| `rerank` in `lib/api/client.ts` | `openapi-fetch` and the schema generated from the API (`pnpm contracts`) | A `POST` to your route |
| The `Reranking` line in `ui/tools-menu.tsx` | The tools menu | A link to the page |

Tests that stay behind, and what to test in their place:

| Test | Why it stays | Test instead |
|---|---|---|
| `tests/unit/test_rerank_settings.py` | Builds the template's whole configuration | A missing key is refused in `sandbox` and `live`, and so is a server of your own without its address; a key with a space or a line break in every mode, without quoting it; `mock` and `sandbox` in production; an address that is not `https`, except `http` to this machine in development |
| `tests/integration/test_rerank_routes.py` | The app harness and the database | `401` without a session, `422` for a bad body, `429` past each limit, and no call to the provider then |
| `tests/integration/test_rag_rerank.py` | The app harness, the database and the knowledge base | A search of yours keeps its own order, and answers, whatever the reranker does; what it shows of a result still belongs together in the new order | <!-- pack:rag -->
| `features/rerank/rerank-panel.test.tsx` | The template's web kit | What was entered is shown as text, one ranking runs at a time, and a question's length is counted as the server counts it |

Around the files, do what the index lists under [What the template does around every feature](README.md#what-the-template-does-around-every-feature). Reranking stores nothing, so it needs no table. A question and a passage can be personal data: keep request bodies out of your server's logs.

## How it works

1. The route checks the session, the permission and the request's bounds, then gives the call to one of `RERANK_MAX_CONCURRENT_CALLS` threads of its own, so that a slow provider holds no request thread and no database transaction.
2. `RerankService` checks the permission and the bounds, and sets aside what is not worth a call: each text is cleaned and cut, one of which nothing can be seen is empty and not sent, the same text is sent once. Then, in this order: that reranking is enabled, a free place, the caller's calls this minute and today, everyone's calls today. Only then is the provider called. A call the provider refused still counts; a call of only empty documents is none. The log says `rerank_budget_exhausted` once on a day whose calls for everyone are used up.
3. The adapter calls the provider with one deadline for all its attempts: `RERANK_TIMEOUT_SECONDS`, or the caller's time where that is less. A call is paid for, so it is sent again, at most twice, only where the provider surely did not accept it: the connection failed before the request left, or the answer was `429` or `503`. Before it is sent again it waits as long as a `Retry-After` asks, and without one up to half a second, then up to a second; where the wait does not fit before the deadline, the call fails without it. It is never sent again after a timeout while the answer is read, a lost connection, another `5xx`, or a `200` that cannot be used. It follows no redirect, asks for no compression, and reads at most 2 MB. The deadline is not a watchdog: connecting to each address of the provider's name takes at most 3 s of what is left, each later wait at most what was left when the attempt started, and looking the name up has no bound of the call's. So a name with several silent addresses, a slow lookup or a provider that answers in trickles can hold a call past it; a request that goes out late is still run, may be billed, and its answer is dropped.
4. The answer is checked before it is used (`domain.checked`): each text that was sent named exactly once, by a whole number, with a finite score. Anything else is the provider's failure, never a wrong order. `domain.ordered` then gives every document of the caller its place: copies side by side, the empty ones last.

| | Cohere | Voyage | Jina | A server of your own |
|---|---|---|---|---|
| Request | `POST /v2/rerank` | `POST /v1/rerank` | `POST /v1/rerank` | `POST /rerank` under `RERANK_BASE_URL` |
| The key | `Bearer` | `Bearer` | `Bearer` | `Bearer`, when one is set |
| The answer's list, and a score | `results`, `relevance_score` | `data`, `relevance_score` | `results`, `relevance_score` | `results`, `data` or the list alone; `relevance_score` or `score` |
| A text longer than the model reads | Cut by Cohere | Cut by Voyage (`truncation: true` is sent) | Cut by Jina | The server's choice: vLLM refuses it |
| A used-up plan | `402` | Not documented: a `402` is read as one | `402`, `403 AUTHZ_RESOURCE_LIMIT_EXCEEDED` | `402` |
| A model it does not know | `404` | Not documented | `400 INPUT_MODEL_NOT_FOUND` | Not known |

Every provider is asked for the rank of every text (none is sent a `top_n`), so that one it leaves out is seen, and not to repeat the texts in its answer. Each adapter's docstring holds the facts it relies on, with the page they were read on and the date. What was never observed is in [limitations](../limitations.md).

## Edge cases handled

Tests are under `apps/api/tests/`: a name without a file is in `unit/test_rerank_domain.py` or `unit/test_rerank_adapters.py`. Those marked "panel" are in `apps/web/src/features/rerank/rerank-panel.test.tsx`.

| Case | What happens | Test |
|---|---|---|
| A question of which nothing can be seen (spaces, control characters, joiners or marks alone), or of more than 1,000 characters once cleaned | Refused; nothing counts | `TestAQuery`; `unit/test_rerank_service.py`: `test_a_call_out_of_bounds_is_refused_before_anything_is_counted`, `test_a_query_of_which_nothing_can_be_seen_is_no_call_and_counts_against_nothing` |
| No document, or more than 100 | Refused; nothing counts | `test_a_call_has_1_to_100_documents` |
| One document | One call, and an order of one | `unit/test_rerank_service.py`: `test_one_document_is_still_a_call` |
| Only empty documents | No call and nothing counted; they come back in their own order, each with the score 0 | `test_only_empty_documents_come_back_in_their_own_order`; `unit/test_rerank_service.py`: `test_only_empty_documents_are_no_call_and_count_against_nothing` |
| An empty document among others, one of which nothing can be seen included | Not sent; it comes last, with the lowest score of the call, or 0 where that is higher | `test_an_empty_document_is_not_sent`, `test_a_document_of_which_nothing_can_be_seen_is_not_sent`, `test_an_empty_document_scores_no_more_than_any_other` |
| The same text twice | Sent once; the copies stand side by side with one score | `test_the_same_text_is_sent_once`, `test_names_every_document_once_with_equal_ones_side_by_side_and_empty_ones_last` |
| A document longer than `RERANK_MAX_DOCUMENT_CHARACTERS` | Cut from its start; texts that differ only past the cut are one text | `test_a_document_is_cleaned_and_cut`, `test_texts_that_differ_only_past_the_cut_are_the_same_text` |
| A text still too long for the provider's model | The hosted providers cut it; a server that refuses it answers `400 INVALID_REQUEST` | `test_what_voyage_is_sent`, `test_what_each_status_means` |
| `top_n` larger than the list | The whole order | `unit/test_rerank_service.py`: `test_a_top_n_larger_than_the_list_gives_all_of_it` |
| Invisible or reordering characters in a question or a document | Removed before anything is compared or sent | `test_is_read_on_one_line_without_what_hides_text`, `test_a_document_is_cleaned_and_cut` |
| Any lists of documents: empty ones, copies, long ones, in any mix | Every index comes back exactly once, and a score never rises along the order | `test_holds_for_generated_lists` |
| The largest call: 100 documents of 4,000 characters, one character repeated, combining marks | The work grows no faster than the text | `TestTheLargestInputs`; `TestMock`: `test_its_work_grows_no_faster_than_the_text` |
| An answer with fewer results than texts, an index out of range or named twice, a score that is `NaN`, infinite, a string or `null` | `503 DEPENDENCY_UNAVAILABLE`, never a wrong order, and not asked for again | `test_an_answer_that_is_no_order_of_what_was_sent_is_the_providers_failure`, `test_that_is_no_order_of_what_was_sent_is_refused` |
| An adapter of your own that returns a wrong order | The same: the service checks what any adapter gives | `unit/test_rerank_service.py`: `test_a_ranking_that_is_no_order_is_the_providers_failure_whatever_the_adapter` |
| A `200` of another shape, such as an error or another provider's answer | An outage, never an order | `test_an_answer_of_another_shape_is_an_outage`, `test_a_hosted_provider_reads_only_the_answer_its_reference_shows` |
| A timeout or a lost connection once the request has left | Not sent again: the call may have been run and charged | `TestCalls`: `test_a_call_that_was_sent_and_not_answered_is_not_sent_again`, `test_an_answer_still_arriving_at_the_deadline_is_given_up_and_not_asked_for_again` |
| A connection that fails before the request leaves, a `429` or a `503` | Tried again, at most twice, within the one deadline; a `Retry-After` is kept when it fits | `TestCalls`: `test_a_connection_that_failed_before_the_request_was_sent_is_tried_again`, `test_a_provider_that_did_not_accept_the_call_is_asked_again`, `test_the_wait_a_provider_asks_for_is_made_when_it_fits`, `test_retries_share_one_deadline` |
| A redirect, a compressed answer, an answer of more than 2 MB | Not followed, not unpacked, not read whole | `test_a_redirect_is_not_followed`, `test_a_compressed_answer_is_refused_without_being_read`, `test_an_answer_too_large_is_not_read_whole` |
| The provider's plan is used up | `429 BUDGET_EXCEEDED`, not an outage, to be tried again in an hour | `test_what_each_status_means`, `test_what_each_of_jinas_codes_means`, `test_a_used_up_plan_says_when_to_try_again` |
| A key, a model or an address the provider refuses | `503 NOT_CONFIGURED`, logged for the operator, not blamed on the request | `test_what_each_status_means`, `test_what_each_of_jinas_codes_means` |
| An address that is not `https` | Refused at startup and by the adapter, without repeating it. `http` only to this machine, and which host that is does not depend on the Python release | `TestTheAddress`, in `unit/test_rerank_adapters.py` and in `unit/test_rerank_settings.py` |
| One person calling all day | They stop at their own number for the day, and the others go on | `integration/test_rerank_routes.py`: `test_a_persons_day_is_their_own_and_comes_back_with_the_next_one` |
| Everyone's calls of the day used up | `429 BUDGET_EXCEEDED`, and one warning in the log | `integration/test_rerank_routes.py`: `test_everyones_used_up_day_is_said_in_the_log_once_a_day` |
| A limit reached, or no free place | The provider is not called | `unit/test_rerank_service.py`: `test_past_a_limit_nothing_is_called`; `integration/test_rerank_routes.py`: `test_a_call_with_no_free_place_is_refused_and_uses_no_quota` |
| The key, the question or a document in a log or an error | Never; they go in a request's header and body, not in its address | `test_neither_the_key_nor_the_query_nor_a_document_reaches_a_log_or_an_error`, `test_the_key_goes_in_a_header_and_the_texts_in_the_body`; `integration/test_rerank_routes.py`: `test_nothing_of_a_call_is_logged_or_answered_back` |
| The provider is down | Only reranking fails; readiness does not ask it | `integration/test_rerank_routes.py`: `test_a_provider_that_is_down_does_not_fail_readiness` |
| A knowledge search while the reranker is off, over a limit, out of its plan, down, too slow or lying | The search answers in its fused order, says `reranked: false`, and one log line gives the reason | `integration/test_rag_rerank.py`: `test_a_reranker_that_fails_leaves_the_search_its_own_order_and_an_answer`, `test_a_reranker_that_lies_leaves_the_search_its_own_order_and_an_answer`, `test_past_a_limit_or_a_budget_a_search_keeps_its_own_order`, `test_a_provider_that_does_not_answer_in_time_is_asked_once_and_the_search_keeps_its_own_order` | <!-- pack:rag -->
| A passage of a knowledge search in the new order | It keeps its document, title, label, text and fused score, and neighbours still join | `integration/test_rag_rerank.py`: `test_a_passage_keeps_its_document_its_title_its_label_and_its_score`, `test_passages_next_to_each_other_still_come_as_one` | <!-- pack:rag -->
| The wait for the reranker in a knowledge search | No database connection is held, and the time comes off the search's | `integration/test_rag_rerank.py`: `test_no_transaction_is_open_while_the_reranker_is_waited_for`, `test_the_reranker_is_given_what_is_left_of_the_searchs_time`, `test_what_the_reranker_took_comes_off_the_time_the_model_has` | <!-- pack:rag -->
| A knowledge search that finds more than 40 candidates, or fewer than two | The first 40 are sent and the rest follow as they were; with fewer than two, nothing is asked and nothing is logged | `integration/test_rag_rerank.py`: `test_only_the_first_forty_candidates_are_sent`, `test_with_fewer_than_two_candidates_nothing_is_asked_and_nothing_is_said` | <!-- pack:rag -->
| `RERANK_KNOWLEDGE=false`, or `RERANK_MODE` `mock` or `disabled` | No knowledge search asks a reranker, counts or logs anything; the route still reranks (except when disabled) | `integration/test_rag_rerank.py`: `test_the_switch_turns_only_the_knowledge_bases_question_off`, `test_where_no_reranker_is_set_up_a_search_asks_nothing_counts_nothing_and_logs_nothing` | <!-- pack:rag -->
| Two owners' knowledge bases | A call holds the passages of the caller's own only | `integration/test_rag_rerank.py`: `test_a_call_holds_the_passages_of_the_callers_own_knowledge_base_only` | <!-- pack:rag -->
| Somebody types on while a ranking is under way | The order arrives and the keyboard stays in the question | panel: "leaves the keyboard in the question" |
| Markup in a question or a passage | Shown as text | panel: "shows what was entered as text, never as markup" |
| More than 100 lines on the page | Refused with their number, never cut unseen | panel: "asks nothing of the server for more than 100 passages" |
| A ranking fails, or what was entered is refused, after an earlier one | The last order and what was typed stay, and the old order is not announced again | panel: "keeps the last order, and what is now entered, when a call fails", "announces only what the latest submit ranked" |
| Hebrew or Arabic | The question, the passages entered and the passages ranked each have their own direction | panel: "have their own direction: the question, the passages entered and the passages ranked" |

## Extend it

- **Another provider:** a class in `adapters/` that extends `HttpReranker` (its `name`, `path` and `body`; `list_names`, `score_names` and `bare_list` where its answer is worded otherwise; `final_error` where it says more than a status), a value in `RerankProviderName` and its model in `_MODELS` (`settings.py`), an entry in `_ADAPTERS` in `module.py`, and its cases in `test_rerank_adapters.py`. Put the facts it relies on, and the date, in its docstring.
- **Text Embeddings Inference:** such a class with `path = "/rerank"`, `bare_list = True`, `score_names = ("score",)` and a `body` of `{"query": query, "texts": list(documents)}`, as its reference (1.10.1, read 2026-12-25) words the request and the answer.
- **A search of your own in the reranker's order:** `order_for_search`, as [above](#from-another-module).
- **Another limit:** a setting in `settings.py` with its line in `.env.example`, and the check in `service.py` before the provider is called.
- **Leaving out what scores low:** in your own module, on `Ranked.score`, and only for a provider and a model whose scores you have looked at.

## Limits and cost

Each call is one request to the provider, and it is sent again only where the provider did not accept it. The defaults allow one user 60 calls a minute and 2,000 a day, everyone 20,000 a day, and 4 at once per API instance; past them a caller gets `429`. The largest call sends 100 texts of 4,000 characters and the question. The day's count is a window of the clock in PostgreSQL, so it holds across instances. Set a spending limit at the provider too: the application's limits bound its own calls only.

What a call costs is the provider's to say. Voyage counts the question's tokens once for every document, and the documents' tokens (its documentation, read 2026-12-25): a long question is paid for as many times as there are passages.

## What it does not do

It does not search: it orders the texts it is given, and reads text only. It cuts a text by characters, not by tokens, and a provider cuts further. A score is not made comparable across providers, and nothing is dropped for a low one. It keeps no order: the same call twice is two calls. It does not cover Text Embeddings Inference, and it has no reranker made of a model that writes text: the port takes one, if you write the adapter. The page is one to try a provider on, and keeps nothing.

In the knowledge base it reads the first 40 candidates only, the page `/knowledge` does not say which order it shows, and an answer does not say which order its passages were in. <!-- pack:rag -->

## Evidence

`mocked` and `local`: the adapters against stub servers on the loopback address and a stub transport, the limits against local PostgreSQL, the page with its test tools and axe. **No provider and no server of one's own has been called** (`NOT RUN`): what the adapters take from the documentation is listed in [limitations](../limitations.md).

```bash
cd apps/api && uv run pytest --require-db -q tests/unit/test_rerank_domain.py tests/unit/test_rerank_adapters.py \
  tests/unit/test_rerank_service.py tests/unit/test_rerank_settings.py tests/integration/test_rerank_routes.py
cd ../.. && pnpm --filter web exec vitest run src/features/rerank
```

The knowledge base's search with a fake reranker behind the real service, and where none is set up: `uv run pytest --require-db -q tests/integration/test_rag_rerank.py`, in `apps/api`. <!-- pack:rag -->
