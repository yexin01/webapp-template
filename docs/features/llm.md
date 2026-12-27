# Language models

Ask a language model for text, a tool call or a filled-in object, make vectors for search, and know what each user spent. The pack is `llm`. The provider is a setting: Anthropic, OpenAI, Gemini, Mistral, or any server that speaks OpenAI's chat completions, such as a model on your own machine or a gateway. With `LLM_MODE=mock`, the default, a mock answers and no key is needed.

Take this to call a model from your own code. It has no chat page.
For a ready chat with tools, take the [Assistant](assistant.md). <!-- pack:assistant -->
For a summary, labels, fields or a translation of a text, take [Text tools](nlp.md). <!-- pack:nlp -->

Requirements: LLM-01 to LLM-17 ([specification §10](../../dev-docs/engineering-implementation-plan.md)).

## What it does

- A feature asks in one vocabulary, whatever the provider: a whole answer, an answer as it is written, a tool call, an object that fits a schema.
- It turns texts into vectors of 1,024 numbers and length 1, for search.
- Every call that reaches a provider is counted: per day (UTC), user, organization, feature, provider and model, in tokens, with no text.
- A user has an allowance of tokens a day, and everyone together has one. Past either, a call is refused before the provider is asked. The application's own work, which no person asked for, counts to everyone's day alone.
- The signed-in user reads their own use (`GET /api/v1/llm/usage`, and `UsagePanel` in the web app).
- Operators check that the provider answers, without generating a token (`POST /api/v1/llm/check`).

It ships no page that asks a model anything: that is what the features built on it do.

## Use it

### Settings

In `.env`, after [`.env.example`](../../.env.example), which says what each takes. This is all a hosted provider needs:

```bash
LLM_MODE=sandbox
LLM_PROVIDER=openai
LLM_API_KEY=your-key
LLM_MODEL=a-model-your-key-can-use
```

Unset, `LLM_MODE` is `mock` and `LLM_PROVIDER` is `anthropic`; the table below has the other providers. `mock` and `sandbox` are refused in production, which takes `live` or `disabled`. `disabled` needs no key: a call raises `NotConfiguredError` and the app runs without it. **Set a spending limit at the provider**: the budgets below count tokens, not money.

The mock's plain answer repeats what you wrote (of a text of several paragraphs, the last one, and at most 300 characters of it), and ends with `[1]` where the system prompt shows a citation as `[1]`, so that a page of citations can be tried without a key. Of a tool's result it repeats at most 600 characters, without the marks a prompt puts around someone else's text.

| Provider (`LLM_PROVIDER`) | Text, streaming, tools | Structured output | Embeddings (model if none is named) |
|---|---|---|---|
| `anthropic` | yes | yes | none |
| `openai` | yes | yes | yes (`text-embedding-3-small`) |
| `gemini` | yes | yes | yes (`gemini-embedding-2`) |
| `mistral` | yes | yes | yes (`mistral-embed`) |
| `openai_compatible` | yes, tools where the server and model can | yes, or the schema in words where the server refuses it | where the server has `/embeddings` (you name the model) |

Where a provider cannot promise the schema, the model is told it in words. `generate_object` validates the answer either way.

**Where vectors come from.** By default, the chat provider where it offers them; with `anthropic`, nowhere, until you name one:

```bash
LLM_PROVIDER=anthropic
LLM_EMBEDDING_PROVIDER=openai
LLM_EMBEDDING_API_KEY=your-other-key
```

`LLM_EMBEDDING_MODEL` and `LLM_EMBEDDING_BASE_URL` are optional here. The chat's key is sent to the chat's address only. If `LLM_EMBEDDING_PROVIDER` is another provider, or `LLM_EMBEDDING_BASE_URL` is another address than `LLM_BASE_URL`, vectors need `LLM_EMBEDDING_API_KEY` (an `openai_compatible` server is then called without one if none is set). A key set for vectors with no address of its own goes to the chat's address of the same provider.

**Vectors of two models cannot be compared.** After a change of embedding model, embed again what you stored; `EmbeddingService.model` names the model, so store it beside each vector.

**The budgets.** `LLM_TOKENS_PER_USER_PER_DAY` (500000) and `LLM_TOKENS_GLOBAL_PER_DAY` (5000000), input and output together, a day being a day in UTC. A job that calls a model for no one person passes `Caller(None, org_id, feature)`: the call counts to everyone's day, and no person's budget or calls a minute are asked.

**The other limits**, each in `.env.example`: `LLM_MAX_INPUT_CHARACTERS` (400000), `LLM_MAX_OUTPUT_TOKENS` (8192), `LLM_CALLS_PER_USER_PER_MINUTE` (60), `LLM_MAX_CONCURRENT_CALLS` (8 answers or batches of embeddings at once, per instance), `LLM_ANSWER_TIMEOUT_SECONDS` (120; a question's vector has 40 seconds of it at most, retries included), and for the check `LLM_TIMEOUT_SECONDS` (30, also one attempt of an embedding call), `LLM_CHECKS_PER_USER_PER_MINUTE` (5), `LLM_CHECKS_GLOBAL_PER_DAY` (200) and `LLM_MAX_CONCURRENT_CHECKS` (4).

### Claude models

From Anthropic's documentation, read 2026-12-26; no model was called here. Names and prices change: [its list](https://platform.claude.com/docs/en/about-claude/models/overview) has the current ones.

| `LLM_MODEL` | What Anthropic offers it for |
|---|---|
| `claude-opus-5-6` | Most work: the model it advises to start with |
| `claude-sonnet-5-6` | Speed and intelligence together, at half the price of Opus |
| `claude-haiku-5-5` | Many small requests that must be quick: classification, extraction, routing. A request of more than 100,000 tokens costs five times as much for each token |

- **They think before they answer.** What a model thinks is billed as output, so it counts toward the budgets and toward `LLM_MAX_OUTPUT_TOKENS`, and it is not shown. An answer can therefore end cut (`StopReason.MAX_TOKENS`) after few words or none: allow more tokens, or have the model think less.
- **`LLM_EFFORT` says how much:** `low`, `medium`, `high`, `xhigh` or `max`. Left empty, each model has its own level: `medium` on the three above and on Claude Opus 5.5, `high` on the others that have one. Anthropic advises to start Opus and Sonnet 5.6 at `medium`, to take `low` where the quality holds, and to go higher only where a test of your own shows a gain. At `xhigh` and `max` it advises Opus 5.6 a limit of 64,000 tokens to start with; such an answer can also need more time than `LLM_ANSWER_TIMEOUT_SECONDS` and the feature that asks allow.
- **One request can name its own:** `effort=Effort.LOW` in the `ChatRequest` comes before the setting. Keep one level through a conversation: after a change, what Anthropic had cached of it may not be read again.
- **Where it is not taken.** Only Anthropic is sent an effort: with another `LLM_PROVIDER` the app does not start while `LLM_EFFORT` is set. A Claude model that takes none, or not that level, is asked without it from then on (`llm_parameter_dropped` in the log).
- **Claude Opus 5.6 needs data retention.** Anthropic offers it only where it keeps requests for 30 days, as it does for an account with its standard terms. An account with zero data retention is refused, unless Anthropic has cleared it for this model. Every call then fails with `503 NOT_CONFIGURED`, and the log has `llm_call_failed` with `http_status` 400 and `invalid_request_error`; the check only looks the model up, so it may pass all the same. Take `claude-opus-5-5` or `claude-sonnet-5-6` there, or turn retention on for the workspace at Anthropic.

### A model on your own machine (Ollama)

From Ollama's documentation and source (read 2026-12-22); Ollama itself was not run. llama.cpp's server, which speaks the same format, was: [what was seen](#seen-with-a-small-model).

```bash
OLLAMA_CONTEXT_LENGTH=32000 ollama serve
ollama pull bge-m3
ollama pull <a chat model that supports tools>
```

`bge-m3` makes embeddings of 1,024 numbers, from texts of up to 8K tokens.

```bash
LLM_MODE=sandbox
LLM_PROVIDER=openai_compatible
LLM_BASE_URL=http://localhost:11434/v1
LLM_MODEL=<that chat model>
LLM_EMBEDDING_MODEL=bge-m3
```

- No key is needed. `http` is accepted to a loopback host, and only while `APP_ENV` is `local` or `test`: a server elsewhere needs `https`. An `http` call is made directly, never through a proxy of the environment (`HTTP_PROXY`, `ALL_PROXY`), which would be sent the key and the prompt in clear text.
- Ollama cuts silently what does not fit: the default context is as little as 4,000 tokens (hence `OLLAMA_CONTEXT_LENGTH`), and a text too long for the embedding model is shortened rather than refused. Keep what you embed well under its limit.
- The vectors of a model with fewer than 1,024 numbers are filled with zeros, which changes no similarity; a model with more, and no way to ask for fewer, is refused.

#### Seen with a small model

On 2026-12-27 the features ran on models for the first time (`local`): llama.cpp's server, with Qwen3.5 4B for text and Qwen3 Embedding 0.6B for vectors, on four processor cores without a graphics card. Text, tools, streaming, answers in a given form and vectors worked through the adapter as it is.

- **Models differ a lot in how they use tools.** With the same instructions and tools, Qwen3.5 4B gave a full and right answer 16 times of 24, with several tools one after another where a question took several. Once it made a number up instead of looking for it. Qwen3 4B, an older model of the same size, called none in six tries and said that it did not know. Try yours on your own questions.
- **Give a slow machine more time.** One call took 10 to 41 seconds on this one, and takes longer while the server works on something else. `LLM_ANSWER_TIMEOUT_SECONDS` (at most 600) bounds one call.
  An answer of the assistant, which is several calls, took 13 to 127 seconds. `ASSISTANT_RUN_SECONDS` (at most 600) bounds the whole of it. <!-- pack:assistant -->
  An answer of the knowledge base took 12 to 24 seconds. It gives up after 80, whatever is set. <!-- pack:rag -->
- **Use a build of the model server that is made for your processor.** The same model wrote 1.5 tokens a second with a build that used none of the processor's vector instructions, and 6.5 with one that did.
- One small model on one machine: it says that the parts fit, not how good another model's answers are.
  The questions and the answers are in [the record](../../dev-docs/evidence/2026-12-27-demo.md). <!-- pack:template -->

### A gateway

A gateway that speaks OpenAI's chat completions (a self-hosted LiteLLM proxy, or a hosted router) is `openai_compatible`:

```bash
LLM_PROVIDER=openai_compatible
LLM_BASE_URL=https://gateway.example.com/v1
LLM_API_KEY=your-gateway-key
LLM_MODEL=the-name-the-gateway-gives-the-model
```

A gateway that keeps a provider's own format keeps that provider: set `LLM_PROVIDER=anthropic` (or another) with `LLM_BASE_URL`. The adapter adds its own path to the address (`https://gateway.example.com/openai` becomes `…/openai/v1/responses`). Neither was run against a gateway.

### Over HTTP

Both routes take the signed-in user's Clerk session token as the bearer. The schemas are in `packages/contracts/openapi.json`.

```http
GET /api/v1/llm/usage

200
{"day": "2026-06-01", "used": 53, "limit": 500000, "resets_at": "2026-06-02T00:00:00Z",
 "features": [{"feature": "digests", "used": 53}]}
```

It reads the caller's own tokens of today in every workspace, and no one else's. A session that someone else started (impersonation) is refused `403`, unless `CLERK_ALLOW_IMPERSONATION=true`.

```http
POST /api/v1/llm/check

200
{"ok": true, "provider": "mock", "model": "mock-model", "latency_ms": 0, "error_code": null}
```

The check is for operators (the [diagnostics policy](../integrations.md#the-integrations-page)); anyone else gets `404`. With `LLM_MODE=disabled` it answers `ok: false` with `error_code: not_configured` and calls nothing.

### From a module of your own

Other modules use `app/modules/llm/api.py`, and nothing of a provider. Below, a module `digests` asks for a summary and for vectors. Name your module as the `feature`: that is what the usage is counted under.

```python
# apps/api/app/modules/digests/service.py
from app.kernel.tenancy import TenantContext
from app.modules.llm.api import Caller, ChatRequest, EmbeddingService, LanguageModelService, Message


class DigestsService:
    def __init__(self, language_model: LanguageModelService, embeddings: EmbeddingService) -> None:
        self._llm = language_model
        self._embeddings = embeddings

    def summarize(self, ctx: TenantContext, text: str) -> str:
        result = self._llm.generate(
            Caller.of(ctx, "digests"),  # whose tokens these are, and which feature used them
            ChatRequest(system="Summarize in two sentences.", messages=(Message.user(text),)),
        )
        return result.text

    def vectors(self, ctx: TenantContext, texts: list[str]) -> tuple[tuple[float, ...], ...]:
        return self._embeddings.embed_documents(Caller.of(ctx, "digests"), texts)
```

- `generate` returns the whole answer. `stream(caller, request)` yields `TextDelta` events and last a `Completed` one with the whole answer. `generate_object(caller, request, Schema)` returns a validated Pydantic object, after one repair round if the first answer does not fit. An answer that does not fit because it was cut at its token limit gets no repair round (`llm_object_cut` in the log): allow a longer answer, or ask for less. With `timeout_seconds` on the request the two questions share it; without it each may take `LLM_ANSWER_TIMEOUT_SECONDS`, so a call that needs the repair can take twice that.
- **Read a stream to its end, or close it** (`with contextlib.closing(model.stream(caller, request)) as events:`). Closing is what counts an answer you stop reading: a stream that is only dropped gives its place back when Python collects it, logs `llm_stream_dropped`, and is **not counted**, because a garbage collector can run on any thread, the event loop's included, and asks nothing of the database there.
- `embed_query(caller, text)` embeds a question, `embed_documents` the texts that will be searched; some models treat them differently.
- For a long list, take the vectors one request at a time: `for part in embeddings.embed_in_batches(caller, texts):`. The parts come in the order of the texts. Store each before asking for the next, and a later failure or a used-up budget loses nothing you paid for; stop asking and nothing more is sent. `embed_documents` is all of them or nothing.
- `language_model.available` and `embeddings.available` are false while nothing is configured: show what to set up instead of failing at the first use.
- A call takes seconds. An outbox handler or a job makes it directly. A route makes it on threads of its own, with no request transaction, so that no database connection waits for a provider:

```python
# apps/api/app/modules/digests/routes.py
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.kernel.authorization import Access
from app.kernel.http.auth import AuthDeps, requires
from app.kernel.http.own_threads import OwnThreads
from app.kernel.http.schemas import errors
from app.kernel.strict_input import StrictInput
from app.kernel.tenancy import TenantContext
from app.modules.digests.service import DigestsService


class Text(StrictInput):  # every request body is one: a test fails a route whose body is not
    text: str


class Summary(BaseModel):
    summary: str


def build_router(service: DigestsService, auth: AuthDeps, write_limit: Any) -> APIRouter:
    # No request transaction: a call to a provider holds no database connection (ARCH-14).
    router = APIRouter(tags=["digests"], dependencies=[Depends(auth.authenticate), write_limit])
    Personal = Annotated[TenantContext, Depends(auth.personal)]
    threads = OwnThreads(4)  # threads of its own, so that a slow provider takes none of the request threads

    @router.post(
        "/digests/summary",
        response_model=Summary,
        responses=errors(400, 401, 403, 429, 503),
        dependencies=[requires(Access.OWN_ACCOUNT)],
    )
    async def create_summary(ctx: Personal, body: Text) -> Summary:
        """A summary of the text sent."""
        return Summary(summary=await threads.run(lambda: service.summarize(ctx, body.text)))

    return router
```

Wire it in `module.py` (`build_router(service, auth, kernel.limit_writes(auth))`) and in `app/bootstrap.py`, after the lines that build `llm`: hand `llm.language_model` and `llm.embeddings` to your builder. Then run `pnpm contracts`: the committed OpenAPI document must hold the new route. In the mock mode this answers without a key. A module from `pnpm new:module` runs its routes inside a request transaction: take the call out of it, as above, and declare the threads as a `Reservation` of 0 request threads ([architecture.md](../architecture.md#calling-a-language-model)).

What a caller sees when a call fails: `NotConfiguredError` (`503 NOT_CONFIGURED`: nothing configured, or the provider refused the key or the model), `DependencyUnavailableError` (`503`: down, busy or unreadable; a provider that is still busy after the retries is its subclass `BusyError`, with `retry_after_seconds` when the provider named a time, for work that can come back later: nothing ran), `BudgetExceededError` (`429 BUDGET_EXCEEDED` with `Retry-After`: the day's tokens, or the provider's own quota), `RateLimitedError` (`429`: too many calls this minute, or too many in flight), `ContextTooLongError` (`400 CONTEXT_TOO_LONG`: a caller that can shorten what it sends catches it and tries again).

**Do not call the model from an [agent tool](../architecture.md#adding-an-agent-tool) over MCP.** Its transactions are read-only, so the count could not be written: the call is refused, before the provider is asked, with `ReadOnlyTransactionError`. <!-- pack:mcp -->

### Tests

Write the model's answers instead of calling one:

```python
from tests.llm_fakes import ScriptedChatModel, says

h = make_harness(chat_model=ScriptedChatModel(says("A short summary.")))
```

### In the UI

```tsx
import { UsagePanel } from "@/features/llm";

<UsagePanel refresh={answers.length} />;
```

It shows "12,400 of 500,000 tokens used today", a bar, when the count starts again in the reader's own time zone, and a warning once the day is used up. It reads when it appears, again whenever `refresh` changes (leave it out on a page that makes no calls), and once the day it shows has ended (ten seconds after it, so that a browser clock that runs a little ahead does not read the old day again, or when a hidden tab is shown after that): while it reads it keeps the figure it had, so nothing moves, and the new one is announced politely to a screen reader. A read asked for with Try again says, on the page and to a screen reader, that it is reading. It brings its own loading and error states.

`/assistant` shows it below the conversation. <!-- pack:assistant -->
`/knowledge` shows it after the documents. <!-- pack:rag -->
`/text-tools` shows it below the answer. <!-- pack:nlp -->

## Take it elsewhere

In this repository, `pnpm --silent pack:show llm --summary` lists the files to copy whole and the shared files to merge; without `--summary` it also prints the lines to merge. <!-- pack:template -->
In any other codebase, copy the files of this list as they are, then write what the table names.
[The index](README.md#take-a-feature) has the command that copies them, and what a copy owes the licence. <!-- pack:template -->

```take
files:
  apps/api/app/__init__.py
  apps/api/app/kernel/__init__.py
  apps/api/app/kernel/application/__init__.py
  apps/api/app/kernel/application/outbox.py
  apps/api/app/kernel/application/rate_limit.py
  apps/api/app/kernel/authorization.py
  apps/api/app/kernel/diagnostics.py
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
  apps/api/app/modules/__init__.py
  apps/api/app/modules/llm/__init__.py
  apps/api/app/modules/llm/adapters/__init__.py
  apps/api/app/modules/llm/adapters/anthropic.py
  apps/api/app/modules/llm/adapters/chat_completions.py
  apps/api/app/modules/llm/adapters/check.py
  apps/api/app/modules/llm/adapters/embeddings.py
  apps/api/app/modules/llm/adapters/errors.py
  apps/api/app/modules/llm/adapters/gemini.py
  apps/api/app/modules/llm/adapters/http.py
  apps/api/app/modules/llm/adapters/mistral.py
  apps/api/app/modules/llm/adapters/mock.py
  apps/api/app/modules/llm/adapters/openai.py
  apps/api/app/modules/llm/adapters/openai_compatible.py
  apps/api/app/modules/llm/adapters/translate.py
  apps/api/app/modules/llm/adapters/usage.py
  apps/api/app/modules/llm/api.py
  apps/api/app/modules/llm/domain.py
  apps/api/app/modules/llm/ports.py
  apps/api/app/modules/llm/probe.py
  apps/api/app/modules/llm/service/__init__.py
  apps/api/app/modules/llm/service/check.py
  apps/api/app/modules/llm/service/embeddings.py
  apps/api/app/modules/llm/service/generation.py
  apps/api/app/modules/llm/service/limits.py
  apps/api/app/modules/llm/service/usage.py
tests:
  apps/api/tests/__init__.py
  apps/api/tests/cpu_budget.py
  apps/api/tests/deadlines.py
  apps/api/tests/frozen_clock.py
  apps/api/tests/llm_fakes.py
  apps/api/tests/llm_stubs.py
  apps/api/tests/stub_server.py
  apps/api/tests/unit/__init__.py
  apps/api/tests/unit/test_chat_model_contract.py
  apps/api/tests/unit/test_language_model.py
  apps/api/tests/unit/test_llm_anthropic.py
  apps/api/tests/unit/test_llm_embeddings.py
  apps/api/tests/unit/test_llm_gemini.py
  apps/api/tests/unit/test_llm_http.py
  apps/api/tests/unit/test_llm_mistral.py
  apps/api/tests/unit/test_llm_openai.py
  apps/api/tests/unit/test_llm_openai_compatible.py
  apps/api/tests/unit/test_llm_service.py
  apps/api/tests/unit/test_llm_usage_meter.py
  apps/api/tests/unit/test_own_threads.py
  apps/api/tests/unit/test_provider_address.py
  apps/api/tests/unit/test_provider_http.py
  apps/api/tests/waiting.py
packages:
  anyio
  httpcore>=1.0.9,<2
  httpx>=0.29,<0.30
  psycopg[binary]>=3.3,<3.4
  pydantic>=2.14,<3
  pytest>=9.1,<10
```

`pytest tests/unit` runs these tests with no database, no key and no fixture of the template. With the files alone, `LanguageModelService(model)` and `EmbeddingService(model)` work: no budget, no limits, nothing counted.

Write or adapt these:

| File | What it takes from the template | What to give it |
|---|---|---|
| `modules/llm/settings.py` | `CoreSettings`, `AppEnv`, `Mode`, `mode_problems`, `secret`, `key_problems`, `Reservation` | Your configuration with the same fields. Refuse to start with `mock` or `sandbox` in production, with `live` outside it, and in `sandbox` or `live` without a model and a key; `openai_compatible` needs `LLM_BASE_URL` and no key. Refuse an `LLM_BASE_URL` or `LLM_EMBEDDING_BASE_URL` that is not `https`, or holds credentials, a query or a fragment (`http` only to loopback, in local or test): keys and users' words would cross the network in the clear. Never send the chat key to another provider or address: embeddings there take `LLM_EMBEDDING_API_KEY` |
| `modules/llm/module.py` | `Kernel`, `Contribution`, `pick`, `Job` | The block under this table. Call its `close` at shutdown, and `meter.prune(60)` once a day |
| `modules/llm/routes.py` | `AuthDeps`, `requires`, `errors`, FastAPI | A `GET` over `meter.today(ctx)`, the signed-in user's own counts. A check of the provider is optional: `LLMService(provider, rate_limiter, analytics, transactions=…, checks_per_user_per_minute=…, checks_global_per_day=…)` with the `provider` the block returns, then `check_as_operator(ctx, request_id)`, for your operators alone. `analytics` needs `capture(user_id, event, properties)`, and `as_tenant(ctx)` of `transactions=` needs `audit(entry)`, which the block's `transactions` do not have |
| Your error answers | `kernel/http/problem.py` | Handlers for `DomainError` and for a body that does not fit, or every refusal is a `500` and a `422` repeats what was sent: [the index gives both](README.md#what-the-template-does-around-every-feature) |
| The limiter the services ask | `RateLimiter(tx, clock)` over `Transactions[KernelStore]` | Keep `rate_limit.py` and give it a `tx.as_system()` whose `.repo.increment_counter(bucket_key, window_start) -> int` counts in a store all your instances share, and whose `.repo.prune_counters(older_than, limit) -> int` drops the old counts (nothing you copy calls it: run the limiter's `prune(60)` once a day), or a class with `hit(bucket, limit, window_seconds) -> None` that raises `RateLimitedError(retry_after_seconds=…)` |
| The transactions the usage counts use | `adapters/usage.py` is a repository over one psycopg connection | `as_system()` and `as_tenant(ctx)`, each opening a transaction and giving an object whose `.repo` is `PgUsageRepository(conn)`. `as_system` runs as `app_worker`; `as_tenant` as `app_api` with the setting `app.user_id` set to the user's ID, so that row-level security applies |
| `supabase/migrations/20261222000100_llm_usage.sql` | `app.users`, `app.organizations`, `app.ctx_user_id()`, the roles `app_api` and `app_worker` | Your own tables of users and organizations under those names, or the same tables written against yours. Apply it before the code that uses it: without it every call fails, because the budget cannot be read |

`module.py` without the template. Every argument below is a bound on what a call may cost:

```python wiring
from app.modules.llm.adapters import (
    AnthropicProvider,
    MockChatModel,
    MockEmbeddingModel,
    MockLLMProvider,
    OpenAIEmbeddings,
)
from app.modules.llm.api import EmbeddingService, LanguageModelService
from app.modules.llm.service.limits import Places
from app.modules.llm.service.usage import UsageMeter


def build_llm(
    transactions,  # the last row but one of the table
    clock,  # an object with now()
    rate_limiter,  # the row above it
    *,
    mock=False,  # a run with no key: the mocks answer and nothing is called. Never in production
    api_key=None,
    model=None,
    embedding_key=None,  # the embeddings provider's own key: never give the chat key to another one
    embedding_model=None,
    base_url=None,
    embedding_base_url=None,
):
    meter = UsageMeter(transactions, clock, tokens_per_user_per_day=500_000, tokens_global_per_day=5_000_000)
    places = Places(8)  # calls in flight in one instance, answers and embeddings together
    if mock:
        chat, vectors, provider = MockChatModel(), MockEmbeddingModel(), MockLLMProvider()
    else:
        needed = dict(api_key=api_key, model=model, embedding_key=embedding_key, embedding_model=embedding_model)
        if missing := [name for name, value in needed.items() if not value]:
            raise ValueError(f"missing: {', '.join(missing)}")
        chat = AnthropicProvider(api_key=api_key, model=model, base_url=base_url, timeout_seconds=30)
        vectors = OpenAIEmbeddings(
            api_key=embedding_key, model=embedding_model, base_url=embedding_base_url, timeout_seconds=30
        )
        provider = chat  # what the optional check asks
    language_model = LanguageModelService(
        chat,
        rate_limiter=rate_limiter,
        calls_per_user_per_minute=60,
        places=places,
        max_input_characters=400_000,
        max_output_tokens=8192,
        usage=meter,
    )
    embeddings = EmbeddingService(vectors, usage=meter, max_input_characters=400_000, places=places)

    def close():
        if not mock:  # a mock holds no connection and has no close()
            chat.close()
            vectors.close()

    return language_model, embeddings, meter, provider, close
```

Leave an argument out and its bound is gone, without an error:

- `usage=meter`: nothing is counted, and no budget of a day holds, neither a person's nor everybody's.
- `rate_limiter=` or `calls_per_user_per_minute=`: one person calls as often as they like.
- `places=`: any number of calls in flight, each holding a thread. Give both services the same `Places`.
- `max_input_characters=`: any length of text is sent, and paid for.
- `max_output_tokens=`: a call may ask for an answer as long as it likes.

`effort=` is no bound: it names how much a [Claude model](#claude-models) thinks where a request does not, and left out each model keeps its own level.

Without a key, for local runs, pass `mock=True`. The check then asks `MockLLMProvider()`: `MockChatModel` has no `check()`.

The web part, `apps/web/src/features/llm/`, uses the template's web kit: `useApi`, the state views and the generated types. Write your own panel over the two routes.

Tests that stay behind, and what to test in their place:

| Test | Why it stays | Test instead |
|---|---|---|
| `tests/unit/test_llm_adapters.py` | Builds the template's configuration and wiring | A call is tried again within its time limit, the provider's request ID is logged, and the clients are closed at shutdown |
| `tests/unit/test_llm_settings.py` | Builds the template's configuration | Each refusal of the table's first row, among them a plain `http` address of another machine and the chat key taken to another address |
| `tests/integration/test_llm_*.py` | The app harness and the database | A user sees their own counts alone, a budget that is used up refuses the next call, and a deleted user's call still counts for the day |
| `tests/integration/test_packs_together.py` | The app harness and five other packs; an app without one of them has no such file | One run through your product, with the tokens counted to whoever asked |
| `features/llm/llm-check.test.tsx`, `features/llm/usage-panel.test.tsx` | The template's web kit | A new check hides the earlier answer, two clicks start one check, and the day's count is said in words |

For text generation only, leave out `adapters/embeddings.py`, `service/embeddings.py` and `test_llm_embeddings.py`, and delete their imports and names from `adapters/__init__.py`, `service/__init__.py` and `api.py`, and the lines of the wiring above that build `vectors` and `embeddings`. `test_language_model.py`, `test_llm_http.py` and `test_llm_usage_meter.py` stay: delete from them the cases that build an `EmbeddingService` or an embeddings adapter. Keep both `usage.py` files: they count the text calls and hold the daily budgets.

Around the files, do what the index lists under [What the template does around every feature](README.md#what-the-template-does-around-every-feature). The counts are in a table of users and organizations: that is where the last row applies.

## How it works

- **One vocabulary.** `domain.py` holds `ChatRequest`, `ChatResult`, `Message`, `ToolSpec` and the events of a stream. Each file of `adapters/` translates them to and from one provider, over plain HTTP: no SDK.
- **Before a call** (LLM-17), in this order: the size of what is sent, a place among the calls in flight, the user's calls of the minute, the day's budgets. Only then is the provider asked. A batch of embeddings goes through the same, without the minute: it holds a place for its own request and gives it back before its vectors are handed over.
- **Retries.** A chat call is sent again only when the provider surely did not run it (the connection failed, or `429`, `503`, or the `529` of Anthropic and of compatible servers), at most twice, never after a read timeout and never once a stream has begun. Connecting to one address of the provider's name takes at most 3 s, and a slower one counts as a connection that failed. An embedding call is also sent again after a timeout or a lost connection: computing a vector twice changes nothing.
- **The count** is written after the call, in a transaction of its own by the worker. It stays when the work that made the call fails afterwards, and no connection is held while the provider works.
- **What is counted** is what the provider reports. Where it says nothing, about three characters are a token. A call that ends without its answer (a stream its reader closes, a timeout, a lost connection) counts as input what the provider had reported, or the estimate of what was sent when that is more, and as output the most of: what had been reported, what was written, and what the time it ran allows (100 tokens a second, at most `max_output_tokens`). A model that thinks before it writes is billed even when nothing has arrived. Anthropic and Gemini say what a stream has used while it is written, as does a server that puts `usage` into a chunk before its last; OpenAI says it only at the end, so its broken streams are counted by the estimate.
- **Which failures count.** Those of a call that may have run: the ones above, an answer or stream that says it failed (with what it says was used), and a `502`, `504` or `520` to `524`, by which something in between says that it lost the answer of a request it had passed on. A `500`, `503` or `529` is the provider's own word that it failed or did not start, and nothing is counted, as for a request it refuses (a wrong one, a rate limit, a used-up quota). A stream may also end in such a refusal: with no word of the answer passed on and no figure of usage said by then it counts nothing, and with either it is counted as a broken stream is. A batch of embeddings with one attempt lost is counted once, whatever the later attempts say.
- **A vector** is asked at 1,024 numbers where the provider takes a size; a shorter one is filled with zeros, a longer one refused with a message that names the model; then each is scaled to length 1. Texts go in batches: OpenAI 256 texts and 150,000 characters, Gemini 100 and 1,000,000, Mistral 64 and 16,000, a compatible server 32 and 500,000. A batch holds fewer texts where an answer for that many could not be read, which a larger `EMBEDDING_DIMENSIONS` brings about (at 1,536, OpenAI takes 217). A server that numbers none of the vectors of an answer is taken to answer in the order asked.
- **Keep each text under about 8,000 characters**, whatever the provider. Most refuse a text that is too long, but Ollama cuts it without a word, and Gemini may (it is asked not to; where its API says it does not take that, it is asked without it from then on): what was cut off is then in no vector and never found by a search.
- **The job** `prune-llm-usage` (04:45 UTC daily) deletes counts older than 400 days. By hand: `cd apps/api && uv run python -m app.cli job prune-llm-usage`.
- **A deleted account.** The counts go with the user's row. When Clerk deletes an account the template keeps that row and marks it, so the counts stay until they are 400 days old, unless your deletion policy removes them ([data inventory](../data-inventory.md#adopter-decision-checklist)).

## Edge cases handled

| Case | What happens | Test |
|---|---|---|
| A plain `http` address of another machine | The settings stop the start, and an adapter given one raises `ValueError` | `test_an_adapter_sends_no_key_in_the_clear_to_another_machine` |
| No texts to embed | No call | `test_no_texts_are_no_call` |
| An empty text in the list | `ValueError` naming it, before any call: leave it out | `test_an_empty_text_is_refused_before_any_call_and_named` |
| A text longer than a call may send | `ContextTooLongError`, before any call | `test_a_text_longer_than_a_call_may_send_is_refused_before_any_call` |
| A text longer than the model reads | `ContextTooLongError` where the provider refuses it; Ollama, and perhaps Gemini, cut it: keep texts under about 8,000 characters | `TestRefusals::test_a_text_longer_than_the_model_reads` |
| A batch fails halfway | The error is raised; the earlier batches are counted | `test_a_batch_that_fails_halfway_leaves_the_earlier_ones_counted` |
| A later request of `embed_in_batches` fails | The parts before it are yours, and counted | `test_the_parts_answered_before_a_request_fails_are_the_callers` |
| Vectors answered in another order | Put back by their index | `test_vectors_in_another_order_are_put_back_by_their_index` |
| An answer that numbers its vectors partly or twice | Refused | `test_an_answer_numbered_wrongly_is_refused` |
| A vector of zeros, NaN or infinity | Refused | `test_a_vector_with_no_direction_is_refused` |
| Two calls end at once | Both counted | `test_calls_that_finish_at_once_add_up` |
| Midnight passes during a stream | Counted on the day it ends | `test_it_is_counted_on_the_day_it_ends` |
| The user's row is removed during a call | The call still answers; its tokens count for everyone only | `test_a_user_deleted_during_a_call` |
| An organization is removed | The members' counts stay, without it | `test_an_organization_removed_keeps_the_users_count_and_a_user_takes_theirs_with_them` |
| A budget lowered below what was used | The next call is refused | `test_a_budget_lowered_below_what_was_used_refuses_at_once` |
| A stream stopped before its first word | Counted by the time it ran | `test_a_stream_stopped_before_its_first_word` |
| A stream dropped without being closed | Its place is given back and `llm_stream_dropped` logged; it is not counted | `test_one_that_is_only_dropped_gives_its_place_back_and_asks_the_database_nothing` |
| The count cannot be written | The answer is kept, `llm_usage_not_recorded` is logged | `test_a_record_that_cannot_be_written_does_not_lose_the_answer` |
| A call that could not be counted at all | Refused before the provider | `test_a_call_that_could_not_be_counted_is_not_made` |
| An answer that fails to be read in a way nobody foresaw | Counted, and the error is raised as it is | `test_a_whole_call_that_fails_in_no_foreseen_way_counts_what_was_sent` |
| Tool arguments nested deeper than Python recurses | Read, like any others | `test_arguments_nested_past_what_python_recurses_are_read` |
| An object asked for, its answer cut at the token limit | Not asked for again; `llm_object_cut` is logged | `test_an_answer_cut_at_its_limit_is_not_asked_for_again` |
| An answer that Anthropic could not hold to its schema (`schema_enforcement_failed`) | Thrown away and asked for once more, like one that does not fit | `test_an_object_the_api_could_not_hold_to_the_schema_is_asked_for_once_more` |
| A Claude model that takes no effort, or not the level asked for | Asked without it from then on; `llm_parameter_dropped` is logged | `test_a_model_that_refuses_it_is_asked_without_from_then_on` |
| A model the account may not use, as Claude Opus 5.6 without data retention | `503 NOT_CONFIGURED`, and the call is not repeated | `test_each_refusal_becomes_the_applications_error` |
| A user asks for another's use | There is no way to: the route takes no ID, and row-level security shows a user's own rows | `test_a_request_sees_its_users_rows_only_and_never_everyones_total` |

The tests are in `apps/api/tests/unit/test_llm_embeddings.py`, `test_llm_usage_meter.py` and `tests/integration/test_llm_usage.py`; those of the adapters and the order of the checks are beside them (`test_chat_model_contract.py`, `test_language_model.py`, `test_llm_http.py`, `test_llm_<provider>.py`, `integration/test_llm_limits.py`).

## Extend it

**Another limit** goes into `service/limits.py`, where the order is written; its setting into `settings.py` and `.env.example`.

**A sixth provider:**

1. Add its name to `LLMProviderName` in `settings.py`, and to `_EMBEDDING_MODELS` there if it makes vectors.
2. Write `adapters/<name>.py`: subclass `HttpChatModel` (or `ChatCompletionsModel`, if it speaks that format) with `name`, `default_base_url`, its headers, how a request, an answer, a stream and an error are worded, and the model lookup the check uses (`mistral.py` is the short example).
3. Export it in `adapters/__init__.py` and add it to `_ADAPTERS` in `module.py`; for vectors, a class in `embeddings.py` and an entry in `_EMBEDDING_ADAPTERS`.
4. Add its dialect to `tests/llm_stubs.py`, so that `test_chat_model_contract.py` runs every case against it, a test file of its own for the request it sends, and its name to `PROVIDERS` in `test_llm_settings.py`.
   Add the file to the pack's `owns` in `scripts/lib/packs.mjs`. <!-- pack:template -->

**Another tool** for a model is the caller's: pass a `ToolSpec` in the request, run the tool when the answer holds a `ToolCall`, and send its `ToolResult` back in the next user message. The next request holds the earlier messages, then `result.message` as it came (its `raw` content goes back with it, unchanged), then `Message(Role.USER, …)` with one `ToolResult` for every call, under the same system text and tools. Never run a call marked `malformed` (its arguments were not a JSON object): answer it with `is_error=True`. Bound the loop, and end it with `tool_choice=ToolChoice.NONE` and the tools still listed, never by leaving them out.

## Limits and cost

- **The budgets count tokens, not money**: prices differ by model, and cached input is counted like any other. Set a spending limit at the provider too.
- **Anthropic is asked to cache what a loop of tools sends again.** A request that lets the model call a tool carries `cache_control`, so that the next step reads the conversation so far from the cache at a tenth of the price or less (a twentieth with Claude Opus and Sonnet 5.6, read 2026-12-26), where writing it costs a quarter more: a loop that ends after one step pays that quarter for nothing. An endpoint that refuses the field, as Amazon Bedrock's `bedrock-runtime` does, is asked without it from then on (`llm_parameter_dropped`). Not tried against either (`NOT RUN`).
- **Calls under way can pass a budget by their own size**, since what they use is known only when they end: up to `LLM_MAX_CONCURRENT_CALLS` per instance, answers (each at most its input and `LLM_MAX_OUTPUT_TOKENS`) and batches of embeddings together. With several instances, each has its own places.
- **Embeddings have no limit per user and minute.** A batch takes a place among the calls in flight, as an answer does, and the day's budget is asked before each; who may make the application embed, and how often, is for the feature that embeds (a permission, the user's rate).
- **A count can be lost** if the process stops between the call and its record, the database fails then (`llm_usage_not_recorded`), or a caller drops a stream without closing it (`llm_stream_dropped`). An embedding sent again after a lost answer is counted once, though the provider may bill each attempt. The budgets guard the bill; they do not reconcile it.
- **A provider or server that reports no usage** is counted from characters, so what a model thinks without saying is not counted on a completed answer.
- The log says `llm_budget_exhausted` once a day per instance for each of the two budgets ([operations.md](../operations.md)).

## What it does not do

- No page that chats, no prompt management, no history: those are the features built on it.
- No money, no per-organization budget, no per-model prices.
- The user's panel shows their own tokens, not everyone's: when the shared day is used up, calls are refused while a user's own count is low.
- No failover between providers, and no choice of model by the caller: one model for text and one for vectors.
- Embedding models that need a setting of their own are not supported: OpenRouter's Perplexity models refuse a request without `input_type`, which is not sent.
- Only Anthropic is told how much to think (`LLM_EFFORT`): what the other providers have for it is not sent.
- Nothing of prompts or answers is stored or logged by the pack.

## Evidence

`mocked` and `local`, recorded with the template's evidence ([`dev-docs/evidence/`](../../dev-docs/evidence/)): each adapter against a loopback stub in the shape of its provider's reference, the counts and row-level security against a local PostgreSQL. No provider and no gateway was called (`NOT RUN`). One server of an open model on the same machine was ([above](#seen-with-a-small-model)). Where a provider publishes two forms, the one of its REST reference is sent and was not tried: Gemini's size and task type go into `embedContentConfig`. To verify against a provider, set its keys and run `pnpm check:setup`, which retrieves the chat model and generates no token. It does not try the embedding settings: the first `embed_query` does.
