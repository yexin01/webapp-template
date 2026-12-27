# Assistant

A chat inside the app: a language model answers from what the signed-in user may read, with tools that only read, in a bounded loop, and the answer arrives as it is written. Pack `assistant` (aliases `ai-agent`, `chat`), needs the `llm` pack; requirements AST-01 to AST-10 (§10.7 of the [specification](../../dev-docs/engineering-implementation-plan.md)).

Take this for a chat whose model reads what the signed-in user may read.
For one operation on one text (summarize, classify, translate), take [Text tools](nlp.md). <!-- pack:nlp -->
For tools that another system offers, add [Tools of other systems](connectors.md). <!-- pack:connectors -->
For an agent outside the app that reads it, take the `mcp` pack ([MCP clients](../integrations.md#mcp-clients-optional)). <!-- pack:mcp -->

**The model provider receives the conversation, the instructions and everything a tool returns**, which includes what other members wrote (a project's name, for one). Tell your users so.

## What it does

- A page, `/assistant`, in the Tools menu: the person's conversations (new, open, delete), the thread, a box to write in (Enter sends, Shift+Enter starts a new line), Stop while an answer is written, and each tool as a line that opens to its arguments and the addresses it returned. Under a line whose result came from documents their titles stand, without opening it: three, then how many more; the opened line lists them all (AST-10). On a narrow screen the conversation stands below the list, which scrolls on its own, and choosing one brings it into view.
- Where a conversation starts, the page says in plain text that the answers come from an AI model and can be wrong: the transparency a deployer owes its users (`FROM_A_MODEL` in `apps/web/src/features/assistant/thread.tsx`). Keep it, or say it your own way, wherever else your app shows an answer.
- The API, in personal and organization contexts: conversations, their messages, and the answer to a message as a stream of server-sent events.
- `RunService` and `ConversationService` for your own code, without the page.
- Tools: `current_time` (its own), `list_projects` (the projects module), and whatever a module offers as a `ModelTool`. The page names no tool: it shows the label, the addresses and the documents each event carries.
  - `web_search`, in an app that has web search, unless it is switched off <!-- pack:websearch -->
  - `read_web_page`, in an app that reads web pages, unless reading is switched off <!-- pack:scrape -->
  - `search_knowledge`, in an app with a knowledge base, while an embedding model is configured <!-- pack:rag -->
  - `list_files` and `read_file`, in an app with files <!-- pack:files -->
  - `list_webhook_endpoints`, in an app with outgoing webhooks <!-- pack:outgoing-webhooks -->
  - `search_papers`, in an app that has scholarly works, unless they are switched off <!-- pack:scholar -->
  - `search_app`, in an app with the search over its rows: the kind, the title and the page of each row found <!-- pack:app-search -->
  - `remote_<server>_<tool>`, in an app with connectors: the tools of other systems that its operator lists, each declared read-only by its server ([Tools of other systems](connectors.md)) <!-- pack:connectors -->
- A conversation belongs to the person who started it. Nobody else reads it, an administrator of the organization included (row-level security).
- The search over the app's rows finds a person's own conversations by their titles: `ConversationService.search_source` ([Search over the app's rows](app-search.md)). <!-- pack:app-search -->

Anyone signed in may use it (permission `assistant:use`, personal and every organization role).

## Use it

### Settings

| Variable | Default | What it is |
|---|---|---|
| `ASSISTANT_INSTRUCTIONS` | | Added after the built-in rules: who the app serves, what to help with. At most 4,000 characters |
| `ASSISTANT_MAX_STEPS` | `8` | Calls of the model in one answer, 1 to 16. The last offers no tools, so that the run ends in words |
| `ASSISTANT_RUN_SECONDS` | `120` | For one answer, 10 to 600 |
| `ASSISTANT_RUNS_PER_USER_PER_MINUTE` | `10` | 1 to 600 |
| `ASSISTANT_MAX_CONCURRENT_RUNS` | `4` | Answers written at once per API instance, 1 to 16 |

The model is the `llm` pack's: `LLM_MODE`, `LLM_PROVIDER`, `LLM_API_KEY` and `LLM_MODEL` ([settings](../architecture.md#settings), `.env.example`). Without a chat model for the mode, the list of conversations says `"available": false`, the page says what to set, and a send answers `503 NOT_CONFIGURED`.

With `LLM_MODE=mock` it needs no account: run the app as in [setup](../setup.md) and open `/assistant`. The mock calls the tool whose name shares a word with the question ("What time is it?" calls `current_time`, "What are my projects called?" calls `list_projects`) and otherwise repeats the question back.

### HTTP

The personal paths start with `/api/v1/assistant`, an organization's with `/api/v1/orgs/{org_id}/assistant`. All need `Authorization: Bearer <Clerk session token>`.

| Request | Answer |
|---|---|
| `GET …/conversations?limit=&cursor=` | `{items, next_cursor, can: {use}, available}`, newest first |
| `POST …/conversations` (`Idempotency-Key` optional) | `201` and the conversation; no body |
| `GET …/conversations/{id}` | `{id, title, created_at, updated_at}`; the title is the first line of the first message in which something can be seen, cut at 100 characters |
| `DELETE …/conversations/{id}` | `204`; its messages go with it |
| `GET …/conversations/{id}/messages?limit=&cursor=` | `{items, next_cursor, can: {use}}`, newest first |
| `POST …/conversations/{id}/messages` | `{"id": <UUID you choose>, "text": <1 to 20,000 characters>}`; the answer as `text/event-stream` |

```bash
curl -s -X POST http://127.0.0.1:8000/api/v1/assistant/conversations \
  -H "Authorization: Bearer $TOKEN" -H "Idempotency-Key: $(uuidgen)"
curl -sN -X POST http://127.0.0.1:8000/api/v1/assistant/conversations/$ID/messages \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d "{\"id\": \"$(uuidgen)\", \"text\": \"What time is it?\"}"
```

The mock answers the second with (IDs and the message of `completed` shortened):

```text
data: {"type":"started","conversation_id":"13bc…","user_message_id":"f35b…","message_id":"42d4…"}

data: {"type":"tool_started","call_id":"mock-current_time","name":"current_time","label":"Check the time","arguments":"{}"}

data: {"type":"tool_finished","call_id":"mock-current_time","ok":true,"sources":[],"documents":[]}

data: {"type":"text","text":"The tool current_time re"}

data: {"type":"text","text":"turned: {\"utc\":\"2026-12-"}

data: {"type":"completed","message":{"id":"42d4…","role":"assistant","parts":[…],"status":"complete","error_code":null,"usage":{…},"created_at":"…","completed_at":"…"}}
```

One `data:` line holds one JSON object, and a comment (`: ping`) comes every 15 seconds while nothing happens. The events:

| `type` | Fields | |
|---|---|---|
| `started` | `conversation_id`, `user_message_id`, `message_id` | First. The message is stored |
| `text` | `text` | The next piece of the answer |
| `tool_started` | `call_id`, `name`, `label`, `arguments` (short) | |
| `tool_finished` | `call_id`, `ok`, `sources`, `documents` | `sources`: addresses the result held; `documents`: titles of the documents it came from. Both are text, not links you can trust |
| `completed` | `message` | Last: the answer as it is stored. `error_code` `max_tokens` says it was cut |
| `failed` | `code`, `message` | Last. `interrupted`, `time_up`, `refused`, `max_tokens`, `empty_answer`, `unavailable`, `internal_error`, or a code of the API's errors |

A stream that ends with neither `completed` nor `failed` is an interrupted answer: treat it so, and read the messages again.

In a stored message, the part of a tool (`"type": "tool"`) has `call_id`, `name`, `label`, `arguments`, `ok`, `sources` and `documents`, as the two events had them. A message stored before documents were kept has `[]`; a client of its own treats a missing `documents`, from an API one deployment older, as `[]` too.

What refuses a message is an ordinary error before the stream begins:

| Status | `code` | When |
|---|---|---|
| `400` | `INVALID_REQUEST`, `CONTEXT_TOO_LONG` | No visible text; the conversation is too long for the model |
| `401`, `403`, `404` | | Not signed in; not allowed; no such conversation of yours, or not a member |
| `409` | `CONFLICT` | This `id` was sent already, or an answer of the conversation is still being written |
| `422` | `VALIDATION_FAILED` | The body does not fit: `id` is no UUID, `text` is empty or longer than 20,000 characters, a NUL character, or a field the API does not know |
| `429` | `RATE_LIMITED`, `BUDGET_EXCEEDED` | Too many messages or answers at once, or the model's budget; `Retry-After` |
| `503` | `NOT_CONFIGURED`, `DEPENDENCY_UNAVAILABLE` | No model; the model's provider does not answer |

Send the same `id` again when you do not know whether the message arrived: it is never answered twice (`409`). A refusal before the model's first answer removes the message, so the same `id` works then. A caller that goes away stops the run; what was said is kept, as `cancelled`. The run notices at the model's next piece of text, or between its steps and tools: a model that thinks for long before it writes is still asked (and billed) until then or until the call's time is up, and a new message in the conversation gets `409` meanwhile.

### From another module, or a job

The same loop, without HTTP. A module of yours imports `apps/api/app/modules/assistant/api.py` and nothing else of the assistant (`tests/architecture/test_modules.py` holds it to that): `ConversationService`, `RunService`, the `PreparedRun` between them, the events of a run, and the `Conversation` and `StoredMessage` they give. The caller reads the events to the end:

```python
import threading
from uuid import uuid4

from app.kernel.tenancy import TenantContext
from app.modules.assistant.api import ConversationService, RunCompleted, RunFailed, RunService


def ask(conversations: ConversationService, runs: RunService, ctx: TenantContext, question: str) -> str:
    conversation = conversations.create(ctx)
    run = runs.prepare(ctx, conversation.id, uuid4(), question)  # raises what refuses it
    answer, failed = None, None
    for event in runs.events(run, threading.Event()):  # to the end: the run's place is free from the last event on
        if isinstance(event, RunCompleted):
            answer = event.message.text
        elif isinstance(event, RunFailed):
            failed = event.code
    if answer is None:
        raise RuntimeError(f"no answer: {failed}")
    return answer
```

- `ctx` is the user's, and every limit counts against them: their runs per minute, a place among the runs of the instance, the model's budgets. The conversation appears in their list; `conversations.delete(ctx, conversation.id)` removes it.
- A job or an event handler has no request: store the user's IDs with the work and build the personal context from them, `TenantContext(user_id, external_user_id, ContextKind.PERSONAL)`. An organization's context needs the membership read first, which the identity module does not offer outside a request.
- Setting the `Event` passed to `events` stops the run from another thread.
- The assistant is built after all modules, over their tools, so a module cannot take it as a builder's parameter: hand the builder a function that asks late, such as `runs=lambda: container.assistant.runs` in `app/bootstrap.py`, as `build_llm` gets `may_use_operator_tools`.

### In the UI

`AssistantPanel` from `@/features/assistant` is the whole page: it mounts anew when the user or the organization changes. Its prop `Usage` is a component shown below the conversation and told when an answer has ended (`refresh` counts them), and `app/assistant/page.tsx` hands it the `UsagePanel` of the `llm` pack, so the day's tokens are read where they are spent. To build your own, the API client has `listConversations`, `getConversation`, `createConversation`, `deleteConversation`, `listMessages` and `sendMessage(orgId, conversationId, {id, text}, {signal, onEvent})`, which resolves to the `completed` or `failed` event, or to `null` for an interrupted answer, and rejects with an `ApiError` for what refused the run, or with the abort.

## Take it elsewhere

In an app made from this template, the pack's files and lines come together: see [the features index](README.md). `pnpm --silent pack:show assistant --summary` lists every file and every line of the shared ones. <!-- pack:template -->

In any other codebase, copy the files of this list as they are, on top of [the language models' list](llm.md#take-it-elsewhere), then write what the tables below name.
[The index](README.md#take-a-feature) has the command that copies them, and what a copy owes the licence. <!-- pack:template -->

```take
needs:
  llm.md
files:
  apps/api/app/kernel/application/tenant_writes.py
  apps/api/app/kernel/first_steps.py <!-- pack:first-steps -->
  apps/api/app/kernel/model_tools.py
  apps/api/app/kernel/notices.py
  apps/api/app/kernel/pagination.py
  apps/api/app/kernel/search_sources.py <!-- pack:app-search -->
  apps/api/app/kernel/text.py
  apps/api/app/kernel/web_address.py
  apps/api/app/modules/assistant/__init__.py
  apps/api/app/modules/assistant/api.py
  apps/api/app/modules/assistant/domain/__init__.py
  apps/api/app/modules/assistant/domain/addresses.py
  apps/api/app/modules/assistant/ports.py
  apps/api/app/modules/assistant/service/__init__.py
  apps/api/app/modules/assistant/service/calls.py
  apps/api/app/modules/assistant/service/conversations.py
  apps/api/app/modules/assistant/service/history.py
  apps/api/app/modules/assistant/service/prompt.py
  apps/api/app/modules/assistant/service/run.py
tests:
  apps/api/tests/cpu_budget.py
  apps/api/tests/model_tool_rules.py
  apps/api/tests/unit/test_assistant_addresses.py
  apps/api/tests/unit/test_assistant_gate.py
  apps/api/tests/unit/test_assistant_history.py
  apps/api/tests/unit/test_model_tools.py
  apps/api/tests/unit/test_text.py
  apps/api/tests/unit/test_web_address.py
packages:
  httpx>=0.29,<0.30
  idna>=3.20,<4
  pydantic>=2.14,<3
  pytest>=9.1,<10
web files:
  apps/web/src/features/assistant/assistant.module.css
  apps/web/src/features/assistant/markdown-view.tsx
  apps/web/src/features/assistant/markdown.ts
  apps/web/src/ui/outside-link.tsx
web tests:
  apps/web/src/features/assistant/markdown.test.ts
web packages:
  react@19.3.1
  vitest@5.1.2
```

`pytest tests/unit` runs these tests with no database, no key and no fixture of the template. The Markdown files take the text as the API cleaned it: no bidirectional or other invisible character, and lines that end in `\n`. Without that cleaning, do it before them, or put each link's text in `<bdi>`, so that it cannot reorder the address beside it. `ui/outside-link.tsx` hides its words for a screen reader with the classes `visually-hidden` and `new-tab-words` of `app/globals.css`: take those two rules with it.

Write or adapt these:

| File | What it takes from the template | What to give it |
|---|---|---|
| `modules/assistant/routes.py` | `AuthDeps`, `requires`, `errors`, the idempotency dependencies, the page cursors, FastAPI with `starlette` and `anyio` | Your router: `run = runs.prepare(ctx, conversation_id, message_id, text)`, then `runs.events(run, stop)` read on a thread of its own into a queue that the response sends as server-sent events, with pings and a deadline. `stop` is a `threading.Event`: set it when the client goes, and for every run at shutdown. If the thread never starts, call `runs.abandon(run)`, or its place stays taken and its two messages stay. The other routes call `ConversationService` (`list`, `create`, `get`, `delete`, `messages`); both lists answer `can.use`, and the list of conversations `available` (`runs.available`), which the page of this pack offers by |
| Your error answers | `kernel/http/problem.py` | Handlers for `DomainError` and for a body that does not fit, or every refusal is a `500` and a `422` repeats what was sent: [the index gives both](README.md#what-the-template-does-around-every-feature) |
| `modules/assistant/module.py` | `Kernel`, `Contribution`, `AuthDeps` | `ConversationService(tx, clock, run_seconds)` and `RunService(tx, language_model, lambda: [*your_tools], limiter, clock, RunLimits(max_steps=…, run_seconds=…, runs_per_minute=…, max_concurrent=…, instructions=…))`, where `language_model` is the `LanguageModelService` of the `llm` list, [with its meter and limits](llm.md#take-it-elsewhere): one built from a model alone lets the assistant spend with no budget of a day |
| `modules/assistant/adapters.py` with `supabase/migrations/20261222000300_assistant.sql` | psycopg, `keyset_filter` of `kernel/infrastructure/tenant_sql.py`, the template's roles, `app.ctx_*()` functions and the tables `app.users`, `app.organizations` and `app.organization_memberships` | `tx.as_tenant(ctx)` giving an object with `repo` (the methods of `ConversationRepository` in `ports.py`), `lock_my_role(org_id)` and `audit(entry)`. Each row's owner is checked in every query and by row-level security |
| `modules/assistant/settings.py` | `CoreSettings`, `Reservation` | Your configuration with the same `assistant_*` fields |
| `modules/assistant/tools.py` (the tool that tells the time) | `StrictInput` through `kernel/http/schemas.py` | Copy it, and import `StrictInput` from `app.kernel.strict_input` |
| `modules/*/tools.py`, of the other modules | Each is over the service of its own module | Nothing, unless you take that module: its guide says what to give. `modules/projects/tools.py` is an example over the template's projects |

The web part, under `apps/web/src/`, apart from the Markdown files of the list:

| File or lines | Needs | In its place |
|---|---|---|
| `lib/api/assistant-stream.ts` | `ApiError` and the generated types | Your error type and your event types |
| `listConversations` to `sendMessage` in `lib/api/client.ts` | `openapi-fetch`, the schema of `pnpm contracts`, the client's token and 401 handling | Your fetch with `Accept: text/event-stream`, and the body given to `readAnswer` |
| The rest of `features/assistant/` | React; `Schemas` and `submissionKeys` of the client; `ApiError`, `hasCode` and `presentError`; `useApi`, `useResource`, `usePagedList`, `useListPanel`, `focusIn`, `TenantScope`, `PanelBoundary`, the state views; the shared classes of `app/globals.css` | Your own data loading and list; keep the rules below |
| `app/assistant/page.tsx` | `AssistantPanel`, and `UsagePanel` of the `llm` pack (`features/llm`), which the page hands the panel | A route that renders your panel. It can leave `UsagePanel` out, which the panel takes as its prop `Usage`: the page then shows no token use |
| The `Assistant` line in `ui/tools-menu.tsx` | The tools menu | A link to the page |

Tests that stay behind, and what to test in their place:

| Test | Why it stays | Test instead |
|---|---|---|
| `tests/unit/test_assistant_stream.py` | Imports the routes | The deadline ends a run and counts from its start, a client that goes stops it, a shutdown stops the runs under way, and a run that cannot start gives its place back |
| `tests/unit/test_assistant_settings.py` | Builds the template's configuration | Each bound, and that a value outside it stops the start |
| `tests/integration/test_assistant_*.py` | The app harness and the database | Another user's or organization's conversation is not found, one answer runs at a time in a conversation, a repeated message ID is refused, and the events come in their order |
| `tests/integration/test_*_model_tools.py` | Each tests the tool of another module | With that module: its tool reads what its caller may read, and no more |
| `tests/unit/test_scrape_model_tools.py` | The same, for the tool that reads web pages | With that module | <!-- pack:scrape -->
| `tests/integration/test_packs_together.py` | The app harness and five other packs; an app without one of them has no such file | One run through your product: a question answered from a file that the asker uploaded |
| `tests/integration/test_chat_with_documents.py` | The app harness and the `rag` pack's test helpers; an app without `rag` has no such file | With a knowledge base: from an upload to an answer that names the file, and nothing of it for anyone else | <!-- pack:rag -->
| `features/assistant/assistant-panel.test.tsx`, `features/assistant/composer.test.tsx`, `features/assistant/sent.test.ts`, `features/assistant/answer-state.test.ts`, `lib/api/assistant-stream.test.ts`, `app/assistant/page.test.tsx` | The template's web kit and generated types | A message that the API may not have is sent again with the same ID; an answer's events are read however the bytes are cut; a lost connection is an interrupted answer; a click on Stop sends nothing; the second click of a double click, on Send or on Stop, does nothing; the page shows the day's tokens |

Around the files, do what the index lists under [What the template does around every feature](README.md#what-the-template-does-around-every-feature). Do not put the run on your request threads or on `OwnThreads`: it has a thread of its own, which `routes.py` starts.

## How it works

1. A send is refused, in order, for the permission, an empty text, no model, an unknown conversation, a repeated ID or a running answer, no free place, the user's rate. Then the question and an answer marked `running` are stored.
2. The run is on a thread of its own, which feeds a queue that the response reads, so a slow model holds no request thread and no database transaction.
3. Each step sends the model the instructions (among them what the chat shows, and that of this user and their data it says only what the conversation and the tools hold, while a general question it may answer from what it knows) and the newest turns that fit in about 100,000 characters (tool results cut to 2,000 characters in storage), without the turns that were declined, with the tools this user is offered. The model answers in words, or asks for tools.
4. Each call goes through one gate (`service/calls.py`): the tool is offered to this user, the arguments validate, the permission still holds, and an address it opens was shown before. The tool runs the module's own use case with the user's context. Its result is cut at 20,000 characters (the tools of the packs keep theirs under that, so that nothing is lost there: a long file is given a portion at a time) and, unless the tool says that nobody else wrote it (`untrusted=False`), handed to the model between marks with a boundary chosen for the run. A tool that says which documents its result came from has their titles cleaned, stored with the result and sent with `tool_finished`; they are not sent to the model again.
5. The run ends in one of: an answer, a failure with its code, `cancelled` for a caller who left, or nothing when the server died, which a later read shows as `interrupted`. What was said is written, and the run's place given back, before the last event. Each call of the model gets only the time the run has left, and one cut off by it ends the run `time_up`; a last step that writes nothing ends it `empty_answer`.

The page reads the stream through `next`'s rewrite (and Vercel's), renders text as React text through its own Markdown subset (paragraphs, lists, code, bold, links), shows pieces at most every 50 ms, and follows an answer only while the reader is at its end. To a screen reader it says that an answer is coming, and reads the answer once it is complete. An answer it does not stream itself (another tab, the page opened again) is read every 2 seconds until it has ended, while the tab is shown, and at once when it is shown again; if the API removes it meanwhile, it leaves the page with its question.

A message shows on the thread as soon as it is sent. If sending it fails and the API did not get it, or the page cannot find out, its words go back into the box, before anything typed since. While the page does not know whether the API has a message, sending the same words again gives them the same `id`, so the API cannot answer them twice. After a Stop the words can stay on the thread although they never arrived. Leaving the conversation or the page loses words that never arrived, as it loses what is in the box. The rules are in `features/assistant/sent.ts`.

### Which addresses a tool may open

A tool that declares `opens` gets an address only if the user wrote it in the conversation, or an earlier result of the conversation contained it (a result of a tool that says `teaches_addresses=False` counts for nothing), and only when the model could not have put it there: an address, a host, a path or a parameter value the model wrote itself is not learned from a result that repeats it. It is passed to the tool in one form (`kernel/web_address.py`) without the fragment. So text from outside cannot make the model send what it has read away in an address of its own making. A user writes `example.com/pricing` and it counts; a result needs the `http(s)://`.

A search result's `url` or any other value that is nothing but an address, the destination of a Markdown link and `<…>` are read to their last character, so `…/Washington,_D.C.` opens as it is. In running text an address ends at a space and at a bracket that closes around it, so a link's `)` ends it whatever follows. There a final `.` or `!` may be the sentence's, and a script written without spaces goes on at once, after `。` or a closing quotation mark or with the next word. Such a text reads two ways: both may be opened and the shorter is shown; no other reading is made of it. Latin letters that follow a bare address at once are part of it.

What this cannot catch:

- Which of the addresses shown the model opens says a little to their owner, at most `ASSISTANT_MAX_STEPS` times a run.
- A search query the model wrote reaches the search provider.
- A page, or a tool that composes addresses from words, that encodes what it was sent into the addresses it shows.
- A tool that hands the model's own host back in another spelling: with a variation selector after a digit, or an IPv6 address next to punctuation echoed in its short form.
- An address the user writes is opened, even one an answer asked them to write.
- Honest addresses are sometimes refused (`site:example.com` in a search; a domain without `https://` that Japanese or Chinese text touches, as in `example.comを見て`); writing the address whole, with its scheme, works.
- Of a long conversation only the newest addresses are read again (`MAX_REPLAYED_ADDRESSES`, 1,000, among the newest `REPLAYED_USER_CHARS`, 200,000, characters of the user's messages): an older one can be opened once it is written again. The model gets that sentence with the refusal.
- Of one result, the first 200 addresses that end within what the model is given (20,000 characters) are learned, with at most 200 other readings of them; a longer result is read no further (`MAX_STORED_LINKS`, `MAX_RESULT_CHARS`).
- In a conversation where the model has written a great deal into its calls, past 200,000 characters or 3,000 different words (about 600 in a script other than Latin), an address that a result shows for the first time is no longer opened; one the user writes still is. A new conversation starts from nothing. (`MAX_WRITTEN_CHARS` and `MAX_WRITTEN_WORDS`; `domain/addresses.py` says how they count.)
- The answer's text may hold a link the model composed. The page follows it only on a click and shows where it leads: the whole host, however long, beside any text that hides it.

## Edge cases handled

API tests are under `apps/api/tests/`: a name without a file is in `integration/test_assistant_api.py`; "gate", "addresses", "history" and "stream" are `unit/test_assistant_<name>.py`. "Panel" is `apps/web/src/features/assistant/assistant-panel.test.tsx`, "client" `apps/web/src/lib/api/assistant-stream.test.ts`, "Markdown" `apps/web/src/features/assistant/markdown.test.ts`, "composer" `apps/web/src/features/assistant/composer.test.tsx`.

| Case | What happens | Test |
|---|---|---|
| Another member, or an administrator, asks for a conversation | `404` | `test_a_conversation_is_its_creators_only_even_for_an_admin_of_the_organization`; `integration/test_assistant_isolation.py` |
| The same message sent twice, or two at once | One run; the other `409` | `test_the_same_message_sent_again_starts_nothing`, `test_two_sends_at_once_answer_one` |
| A second message while an answer is written (two tabs) | `409`; the page keeps the words, shows the other answer and waits for it | `test_a_send_while_an_answer_is_written_is_refused`; panel: "refuses a second message" |
| A refusal before the model's first answer | An ordinary error; nothing is left behind, the same ID works | `test_what_refuses_the_first_answer_is_an_ordinary_error_and_leaves_nothing_behind` |
| A conversation too long for the model | Sent once more, shortened | `test_a_conversation_too_long_for_the_model_is_shortened_once` |
| A question that the model or its provider declines (a refusal, a content filter) | The answer says so. The turn stays in the conversation the user reads and is not sent to the model again: sent again it would be declined again, and every later question with it | `test_a_turn_the_model_declined_is_not_sent_again`; history: `test_a_declined_turn_is_left_out_whole_and_takes_nothing_of_what_fits` |
| The model keeps calling tools, or the same call keeps failing | The last step, or the third failure, offers no tools | `test_the_last_step_offers_no_tools_and_ends_the_run`, `test_the_same_failing_call_a_third_time_ends_the_tools` |
| An answer longer than the time allowed | `failed time_up`, stored. Each call of the model is given only the time that is left | `test_an_answer_that_takes_longer_than_allowed_ends_and_is_stored`, `test_each_call_of_the_model_gets_the_time_that_is_left`; stream: `test_a_run_past_the_deadline_is_ended_and_told_to_stop` |
| A message of which nothing can be seen: a lone joiner or direction mark, a blank Braille pattern, an accent without a letter | `400`; nothing is stored or sent. An answer like that is `failed empty_answer` | `test_a_message_of_only_what_does_not_show_is_refused`, `test_an_answer_of_which_nothing_can_be_seen_is_an_empty_one` |
| A last step that writes nothing | `failed empty_answer`, stored | `test_a_last_step_that_writes_nothing_is_no_finished_reply` |
| A model's text cut anywhere between two pieces: inside a flag's tags, before an emoji's selector, inside a line end | Shown and stored as the whole text would be. Nothing that shows is held back | history: `test_any_stream_reads_as_its_whole_text_does`; `test_a_flag_that_arrives_in_pieces_is_shown_and_stored_whole` |
| A very long conversation, or a model that writes very much | Reading them for addresses has a bound: see [above](#which-addresses-a-tool-may-open) | history: `test_only_the_newest_addresses_of_a_conversation_are_read`, `test_only_the_newest_messages_of_the_user_are_read_for_addresses`; addresses: `test_past_the_words_it_reads_the_model_has_written_too_much` |
| The server dies during a run | Shown `interrupted` when the run is older than two times `ASSISTANT_RUN_SECONDS` plus one minute (5 minutes as shipped). Until then a new message in that conversation gets `409`; from then on nothing is blocked | `test_a_run_whose_server_died_is_shown_interrupted_and_blocks_nothing` |
| A caller who goes away; the page left | The run stops, what was said is kept | `test_a_client_that_disconnects_stops_the_run`; panel: "stops when the page is left" |
| A stop before the first word | Cancelled; the page asks what was kept. A message that never reached the API stays on the thread, unconfirmed | panel: "stops before the first word"; stream: `test_a_run_stopped_before_it_said_anything_ends_with_a_failure` |
| A stop while the conversation is being made, or while a refused message is looked up | The words go back into the box, and the composer is free | panel: "leaves the composer free", "stops asking when a Stop comes while a refused message is looked up" |
| A double click, or a double tap, on Send | The answer goes on: Stop takes the place of Send, and ignores the second press of the two (the browser counts a click; a tap is told by coming within 400 ms). A key goes through at once | composer: "does not stop the answer it asked for", "on Send does not stop the answer", "is told from a press of a mouse" |
| A double click, or a double tap, on Stop with a draft typed | The draft stays unsent: Send takes the place of Stop, and ignores the second press of the two | composer: "does not send the draft", "on Send does not stop the answer" |
| The page opened again during a run | It shows what is stored and asks again until the run has ended, and nothing while the tab is hidden | panel: "is waited for", "is not asked about while the tab is hidden" |
| The API removes the answer another page waits for (refused before the model's first answer) | The answer and its question leave the thread, and Send works again. What that page sent itself stays | panel: "leaves the thread with its question"; `answer-state.test.ts` |
| A stream cut without `completed` or `failed`, or silent too long | An interrupted answer | client: "are an interrupted answer when the connection drops", "after a silence longer than the pings allow"; panel: "shows an answer whose stream ends with nothing" |
| A failure, then Try again | The same words with a new ID; an unconfirmed send keeps its ID | panel: "is asked again with a new ID", "is sent again with the same ID" |
| No model, or a provider that refuses the server's key or request | The page says who sets what; a refusal offers no Try again, since it would be refused again | panel: "says what to set when there is no model", "offers no Try again", "says of a stored answer that was refused who has to act" |
| The same words sent again after a stop or a lost connection | The same ID while the API may not have the first; a new one once a read shows it. If the API has the first after all, the words come back into the box and the message stays where it was | panel: "is sent anew once a read has shown", "gives the words back when the API says it has them already"; `sent.test.ts` |
| A send that fails, when the API has not got the message or the page cannot find out, however it was sent (typed, or Try again) | Its words go back into the box, before what was typed since, and only once | panel: "keeps the words of a message asked again", "keeps both when something was typed", "gives its words back once" |
| The page left, or the conversation found deleted, while earlier messages are read | The read is given up, and nothing of it is shown | panel: "are given up when the page is left", "are given up when the conversation turns out to be deleted" |
| The conversation left while the API is asked about a message | Nothing is sent | panel: "is not sent once the conversation has been left" |
| A `401` before the stream | Sent once more with a new token, for the same session only | client: "sends the message once more with a new token after a 401" |
| An event type this build does not know | Ignored | client: "skip a type this build does not know" |
| A stored part of a message of a kind this build does not know | Skipped; the rest of the message shows | panel: "is skipped, and the rest of the message shows" |
| A very long answer | Parsed in time that grows with its length; the view moves only while the reader is at its end | Markdown: "work that grows no faster than the text"; panel: "shows a very long answer whole" |
| HTML, images, `javascript:`, user names in an address | Stay text | Markdown: "makes no link of"; panel: "keeps a javascript: link of an answer as text" |
| A link whose text hides where it leads, a long or look-alike host | The real address beside it, the host never cut, in punycode | Markdown: "is never cut inside its origin", "shows a look-alike host"; panel: "shows the whole host" |
| An address with text right after it: a link before `’s`, another link or Japanese text; a bare address before `。` or the next word of Japanese, Chinese, Korean or Thai | Read as the address. An address in its own letters (`…/wiki/日本`) still opens | addresses: `test_what_follows_a_link_at_once_is_no_part_of_its_address`, `test_what_a_sentence_of_another_script_goes_on_with_is_no_part_of_an_address`, `test_an_address_written_in_its_own_letters_is_still_read_whole`, `test_an_address_in_other_letters_teaches_no_shorter_one_that_nobody_wrote` |
| An address that ends in punctuation (`…/Washington,_D.C.`, `…/Yahoo!`), in a result or pasted by the user | Opened as it is. In a sentence, where the mark may be the sentence's, both readings open and the one without it is shown | addresses: `test_a_value_that_is_nothing_but_an_address_is_read_to_its_last_character`, `test_the_destination_of_a_link_is_read_to_its_last_character`, `test_an_address_a_user_pasted_may_be_opened_as_it_was_pasted`, `test_punctuation_put_after_an_address_the_model_wrote_does_not_get_it_learned` |
| A page tells the model to open an address it composed | Not opened | `test_an_address_a_page_tells_the_model_to_compose_is_not_opened` |
| Text that tries to close its `<tool-data>` block, or characters that show nothing | It cannot; they are removed | history: `test_a_result_that_holds_the_marks_cannot_close_its_block`; `test_nothing_that_does_not_show_is_stored_sent_or_shown` |
| Titles with line breaks or hidden characters, blank, repeated, too many or too long | Each on one line, cleaned, the first of equal ones; 20 at most, of 200 characters, never cut off from a character's marks | gate: `test_a_result_comes_with_the_titles_of_its_documents_as_they_may_be_shown`, `test_only_so_many_titles_are_kept_and_each_only_so_long`, `test_a_title_is_not_cut_between_a_character_and_what_belongs_to_it` |
| A title that holds an address, Markdown or HTML, or is written right to left | Text, in its own direction; the address is not opened unless the result itself held it | gate: `test_a_title_teaches_no_address_that_the_result_did_not_hold`; panel: "are text in their own direction" |
| A tool that cannot say which documents its result came from | A tool that failed: nothing of its result is kept or learned | gate: `test_a_function_of_documents_that_raises_is_a_tool_that_failed` |
| An answer stored before documents were kept, or an API one deployment older than the page | No documents | `test_an_answer_stored_before_documents_were_kept_reads_with_none`; panel: "are not spoken of for a result that had none", "when an older API ends a tool" |
| A tool that fails, or loses the permission mid-run | The model is told, without anything internal; a removed member's run in that organization ends, and so does a run of a person marked deleted | gate: `test_an_unexpected_failure_says_nothing_about_itself_to_the_model_or_the_log`; `test_a_member_removed_during_a_run_gets_no_more_of_the_organizations_data`; `test_a_person_marked_deleted_during_a_run_is_sent_no_more_of_their_data` |
| A conversation deleted during a run, or elsewhere | The run ends and asks no model; the page says so, in a region that was there before, and keeps the words for a new one | `test_a_conversation_deleted_during_a_run_ends_it`; panel: "in a conversation deleted elsewhere", "in a region that was there before", "of a message asked again has been deleted" |
| An untitled conversation | Listed as "Untitled conversation", and its name read again after a message | panel: "the name of a conversation" |
| A conversation chosen, or a new one begun | Below 44rem, where the chat stands under the list, it is brought into view, and again when the messages arrive unless the page was scrolled meanwhile. The list scrolls in a height of its own, Load more its last line. Chosen with the keyboard, the focus goes to the message box once the conversation is there; a tap or a click leaves it | panel: "choosing a conversation", "does not pull back somebody", "has Load more as the last line" |
| A control that goes with what it did (Try again, Show earlier messages) | The keyboard goes to the message box, or to the first earlier message that came: a press by keyboard brings it into view, a press of a mouse does not move the view. While the box is off (no model): to that message, to Show earlier messages, or to the conversation; never to the page | panel: "where the keyboard is after a control has gone", "when the box is off", "without scrolling to it", "brings that message into view" |
| What a screen reader is told | "The assistant is answering." once, then the answer once. Of an answer written elsewhere: once that it is being written, then the answer | panel: "says that an answer is coming", "says that an answer written elsewhere" |
| A long line of code | Wraps: nothing scrolls sideways | panel: "wraps, so that it never scrolls sideways" |
| Messages and results in logs | Never | `test_no_log_line_holds_what_was_asked_answered_or_passed_to_a_tool` |

## Extend it

- **Another tool:** in your module's `tools.py`, a function that returns `ModelTool`s, as `apps/api/app/modules/projects/tools.py` does, and `model_tools=build_model_tools(service)` in the module's `Contribution`. `pnpm new:module` writes both. The rules, and `opens` for a tool that requests an address: [Adding a tool for the assistant](../architecture.md#adding-a-tool-for-the-assistant). A tool only reads, never repeats an argument in its result (test it with `assert_never_repeats_arguments`, `tests/model_tool_rules.py`), and leaves `untrusted` true (the default) unless nothing in its result is anyone's writing. One whose result comes from documents names them with `documents=`, a function of what `run` returned that gives their titles, best first (`documents=lambda found: [passage.title for passage in found.passages]`), and the chat shows them with the answer.
- **Tools another system describes:** a `ModelToolSource` in the module's `Contribution`, asked at the start of each run ([Adding a tool for the assistant](../architecture.md#adding-a-tool-for-the-assistant)).
- **Change what the model is told:** `ASSISTANT_INSTRUCTIONS` adds to the built-in rules; those are `_INSTRUCTIONS` in `service/prompt.py`. Keep the sentences about tools and their data: they are part of the defence against text that carries instructions.
- **Another limit:** a setting in `settings.py` with its line in `.env.example`, a field of `RunLimits` that `module.py` fills from it, and the check in `RunService.prepare` before the message is stored.
- **A tool that changes something** needs the user's confirmation first, which the assistant does not have: build that before adding such a tool.

## Limits and cost

One answer is up to `ASSISTANT_MAX_STEPS` calls of the model, each with the history (about 25,000 tokens of English at most) and the tools' results (20,000 characters each). A step runs at most 8 of the calls the model asks for (`MAX_CALLS_PER_STEP`); the others are answered that they were not run. With Anthropic, each step reads what the step before wrote to the cache; each message has a system text of its own, so nothing is read back from an earlier message, and an answer given at once pays the write for nothing ([the language models' guide](llm.md#limits-and-cost)). A Claude model thinks less at each step, and calls fewer tools, with a lower `LLM_EFFORT` ([Claude models](llm.md#claude-models)). The limits above, and the `llm` pack's budgets, bound them per user and per instance; set a spending limit at the provider too. The page gives up if an answer has not begun after 90 seconds, or after 60 seconds of silence once it has; `next`'s proxy ends a connection silent for 95 seconds. The pings keep an answer that is slow to go on.

## What it does not do

It changes nothing, renames no conversation, searches none, and takes no files or images. It does not know which of a result's documents the model used: the line under a tool names what the tool found. A run is not resumed after the server dies. The page renders no headings, tables, images or italics (the model is told to write none), and follows no link by itself. Leaving the page stops the answer being written.

## Evidence

`mocked` and `local`: the API with scripted models against local PostgreSQL, the page with its test tools and axe. **No provider has been called** (`NOT RUN`). A small open model on the same machine has: 16 of 24 answers were full and right, it called up to four tools one after another, and once it made a number up ([what was seen](llm.md#seen-with-a-small-model)). Streaming was measured once on a laptop, with the mock slowed to a piece every 0.4 seconds: the pieces arrived one by one, as far apart, through `next dev`'s rewrite and through `next start`, with no content encoding even when gzip was asked for.

```bash
cd apps/api && uv run pytest --require-db -q tests/unit/test_assistant_*.py tests/integration/test_assistant_api.py \
  tests/integration/test_assistant_isolation.py tests/integration/test_project_model_tools.py tests/unit/test_model_tools.py
cd ../.. && pnpm --filter web exec vitest run src/features/assistant src/lib/api/assistant-stream.test.ts
```
