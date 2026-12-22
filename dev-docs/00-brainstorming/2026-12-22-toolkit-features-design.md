# Toolkit Features: Design

- **Date:** 2026-12-22
- **Asked for by the owner (2026-12-22), quoted as written:** "in the toolkits we should also develop pre made common features needed […] this is a toolkit, so for any external coding agent, they can ask use as reference this public repo, and build me name of feature wanted. and modular. so i thought of online search, website scraping, RAG, basic AI agent model agnostic (anthropic, openai, gemini, minstral etc), document/file upload and ingestions, or anything else needed."
- **Decisions:** [ADR-0009](../adr/0009-toolkit-features.md). The features are the owner's; how each is built was handed over, so the details below are adopted by delegation and `OPEN` until the owner confirms them.
- **Plan:** [`01-plans/2026-12-22-toolkit-features.md`](../01-plans/2026-12-22-toolkit-features.md)
- **Requirements:** specification §10.1 (LLM-11 to LLM-17), §10.3 to §10.9, SEC-01, threats T-28 to T-34

## 1. What a developer gets

Each feature is a **pack** (REPO-14): an API module, a page, tests, settings and one documentation page, kept or left out by `pnpm init-template --with <names>`. A feature works on the first run with no account, because its provider has a mock. Another module reaches it through its `api.py`, and the assistant reaches it through a tool.

| Pack | Aliases | The feature | Provider (first is the default) | Needs |
|---|---|---|---|---|
| `llm` (extended) | | Text generation, streaming, tool calls, structured output and embeddings behind one port; usage and budgets. The connectivity check stays | Anthropic, OpenAI, Gemini, Mistral, any OpenAI-compatible server | |
| `websearch` | `search`, `web-search` | Search the web | Tavily, Brave, Exa | |
| `scrape` | `scraping`, `web-scraping` | Read a web page as Markdown; find a site's pages | The API's own fetcher; Firecrawl | |
| `files` | `uploads`, `documents` | Upload files straight to storage, read their text (PDF, Word, PowerPoint, Excel, HTML, text, CSV) | Any S3-compatible store | |
| `rag` | `knowledge`, `knowledge-base` | A knowledge base per user and per organization: hybrid search, answers with citations | pgvector, and the `llm` pack's models | `llm`, `files` |
| `assistant` | `ai-agent`, `chat` | An AI agent: a chat that streams, calls tools in a bounded loop, and keeps its conversations | The `llm` pack's model | `llm` |
| `notifications` | `inbox` | Tell a user inside the app that something happened: a bell, a list, read and unread, preferences | None: the app's own database | |
| `outgoing-webhooks` | `webhooks` | Let customers receive the app's events at an address of theirs, signed and retried | None: the customer's server | |

The alias `agents` stays the MCP pack's (outside agents reading the app). The in-app agent is called *assistant* everywhere, so the two never mix.

## 2. How an outside coding agent uses it

Three ways, in the order an agent should try them. `docs/features/README.md` is the entry, the root `llms.txt` points there, and each feature has `docs/features/<pack>.md`.

1. **A new app:** `pnpm init-template --with rag,assistant`. What a pack needs comes with it.
2. **An app made from this template earlier:** `pnpm --silent pack:show <pack> --json` in a clone of this repository lists all that the pack is: its own files, its regions of shared files with their text, its settings, dependencies and JSON entries. Copy them, then run the checks.
3. **Any other codebase:** read `docs/features/<pack>.md`, "Take it elsewhere": which files are plain Python or TypeScript, what they expect from the kernel, and what to put in its place.

Every feature page has the same sections: What it does; Use it (settings, HTTP, from another module, in the UI); Take it elsewhere; How it works; Edge cases handled; Extend it; Limits and cost; What it does not do; Evidence.

## 3. Rules every feature follows

The repository's rules hold ([docs/architecture.md](../../docs/architecture.md)): layers, `api.py` between modules, row-level security, `can` flags, idempotent creates, the OpenAPI contract, the footprint check. What these features add:

- **R1. Modes.** `<PACK>_MODE` is `disabled`, `mock` (default), `sandbox` or `live`, as ENV-02 has it. `mock` needs no key, calls nothing and gives a deterministic, useful answer. A key or a provider missing in `sandbox` or `live` refuses startup, naming the variables.
- **R2. Slow calls run on threads of their own.** A route that calls a provider is `async def` and awaits `OwnThreads.run(...)` (`app/kernel/http/own_threads.py`). It holds no request thread, uses no request-scoped transaction, and answers `429` when its places are taken. Its `*_MAX_CONCURRENT_*` setting declares a `Reservation` of 0 threads and says why.
- **R3. Limits before cost.** In this order: permission, input limits, a place, the user's rate limit, the day's shared budget, the provider. A provider that bills has a per-user limit per minute and a budget per day for everyone.
- **R4. Providers over raw `httpx`,** no SDK: one adapter each, behind a port. Every call has a timeout within one deadline. At most two retries, only when the request was surely not accepted or repeating it is free (a search, a page read). Errors become the kernel's. No key, query, prompt, address or content in a log line or an error.
- **R5. Text from outside is data.** What a search result, a web page, a file or a user wrote is never an instruction. In the UI it is rendered as text: no HTML, no remote image, links only `http(s)` with `rel="noopener noreferrer nofollow"`. A tool that returns it is declared `untrusted`.
- **R6. A tool for the assistant.** Each feature contributes at least one `ModelTool` (`tools.py`, `app/kernel/model_tools.py`) that calls the same use case as its route, inside `pack:assistant` markers. Tools only read.
- **R7. Evidence is honest.** Everything here is `mocked` or `local`. No provider is called: what comes from a provider's documentation and was not observed is listed in `docs/limitations.md`.

## 4. Kernel additions (core, in every app)

- `app/kernel/http/own_threads.py`, `OwnThreads(places)`: `await threads.run(work)` runs blocking work outside the request threads, at most `places` at once, else `RateLimitedError(1)`.
- `app/kernel/infrastructure/public_http.py` (built with `scrape`): the one way to request an address a user gave (SEC-01). It resolves the host, refuses every address that is not public, connects to the address it checked, and repeats the check at each redirect. An architecture test keeps user-given URLs out of every other client.
- The layer `tools` in a module: `tools.py`, beside `routes.py`, may import pydantic, the kernel's `model_tools` and `http.schemas`, and its own service and domain. The files belong to the `assistant` pack.
- The local and CI database is PostgreSQL 17 with pgvector available (`pgvector/pgvector:0.8.7-pg17`). Supabase has the extension too. Only the `rag` migration creates it.
- `PACKS` entries gain `requires`. `--with rag` keeps `llm` and `files` and says so; `no-llm` drops what needs it; a line inside a pack may name what that pack requires.
- The web app gains a *Tools* menu in the header, one line per pack's page, absent when no pack has one.

## 5. `llm`: generation and embeddings

**Contract** (`llm/domain.py`, `llm/ports.py`, exported by `llm/api.py`; frozen dataclasses, provider-neutral):

```python
class Role(StrEnum): USER, ASSISTANT
class StopReason(StrEnum): END, MAX_TOKENS, TOOL_USE, REFUSAL, OTHER
class ToolChoice(StrEnum): AUTO, NONE, REQUIRED
class EmbeddingPurpose(StrEnum): DOCUMENT, QUERY

TextPart(text)
ToolCall(id, name, arguments: Mapping[str, Any])
ToolResult(call_id, name, content: str, is_error=False)
Message(role, parts: tuple[TextPart | ToolCall | ToolResult, ...], raw: ProviderContent | None = None)
ToolSpec(name, description, input_schema: Mapping[str, Any])
ChatRequest(messages, system=None, tools=(), tool_choice=AUTO, output_schema=None, max_output_tokens=1024, temperature=None)
Usage(input_tokens, output_tokens, cached_input_tokens=0)
ChatResult(message, stop_reason, usage, provider, model)   # .text, .tool_calls
TextDelta(text); Completed(result)                         # ChatEvent = TextDelta | Completed; Completed is last
Embeddings(vectors: tuple[tuple[float, ...], ...], usage, provider, model)
Caller(user_id, org_id, feature)                           # who a call is counted against; Caller.of(ctx, feature)

class ChatModel(Protocol):       provider, model; complete(request) -> ChatResult; stream(request) -> Iterator[ChatEvent]
class EmbeddingModel(Protocol):  provider, model, dimensions; embed(texts, purpose) -> Embeddings
```

`Message.raw` carries what the provider returned (thinking blocks and their signatures, thought signatures, reasoning items). An adapter that finds its own provider's content sends it back unchanged inside a tool loop; any other rebuilds the message from its parts.

**Services** (`llm/service.py` or files beside it): `LanguageModelService` with `available`, `generate(caller, request) -> ChatResult`, `stream(caller, request) -> Iterator[ChatEvent]`, `generate_object(caller, request, schema: type[BaseModel]) -> BaseModel` (validated; one repair round with the validation errors, then an error); `EmbeddingService` with `available`, `model`, `dimensions`, `embed_documents(caller, texts)`, `embed_query(caller, text)`, batching as the provider allows.

**Adapters:** Anthropic Messages; OpenAI Responses; Gemini `generateContent`; Mistral chat completions; `openai_compatible` chat completions for any `LLM_BASE_URL` (Ollama, vLLM, OpenRouter, Groq, Vercel AI Gateway). Embeddings: OpenAI, Gemini, Mistral, `openai_compatible`. Anthropic offers none, so `LLM_EMBEDDING_PROVIDER` is its own setting. Vectors have 1,024 dimensions by default, which all of them can produce, and are normalized to length 1.

**Limits and usage:** requests per user per minute; tokens per user per day; tokens for everyone per day (LLM-06); a cap on output tokens and on input size; generations at once per instance. Usage is kept per day, user, organization, feature and model (`app.llm_usage`, no text), shown to the user it belongs to, and read by the budget. An aborted stream is counted with what is known.

**Edge cases:** an answer cut at the token limit; a refusal; a tool call with arguments that are not a JSON object; parallel tool calls; a stream that ends without its final event, or with an error event after text; `429` with and without `Retry-After`; an overloaded provider (`529`); a context that is too long; a model that refuses `temperature`; an unknown model; an empty answer; usage missing from a stream; a key with no quota; surrogate pairs split across chunks; a base URL that is not HTTPS (allowed only for a loopback host outside production).

## 6. `websearch`

- `POST /api/v1/websearch` (`run_web_search`), permission `websearch:run`: `query` (1 to 400 characters), `count` (1 to 20, default 8), `freshness` (`day`, `week`, `month`, `year`, optional), `include_domains` and `exclude_domains` (at most 10 each). Answer: `results[]` of `title`, `url`, `snippet`, `site`, `published_at`, and `provider`. A `POST`, so that a query reaches no access log.
- Port `SearchEngine.search(WebSearch) -> tuple[SearchResult, ...]`; adapters `tavily`, `brave`, `exa`, mock.
- From another module: `WebSearchService.search(ctx, WebSearch)`. Tool: `web_search`, untrusted.
- Page `/web-search`: a form, results as links, the states of every panel.
- Settings: `WEBSEARCH_MODE`, `_PROVIDER`, `_API_KEY`, `_TIMEOUT_SECONDS` (10), `_SEARCHES_PER_USER_PER_MINUTE` (10), `_SEARCHES_GLOBAL_PER_DAY` (1,000), `_MAX_CONCURRENT_SEARCHES` (4).
- **Edge cases:** markup and entities in titles and snippets; results without a URL, with a `javascript:`, `data:` or credential-bearing URL (dropped); duplicates; a missing title; dates in the providers' several forms; no result; a filter a provider lacks (applied after the call); a used-up plan (each provider's own status) as a budget error, not an outage; a query of spaces or control characters.

## 7. `scrape`

- `POST /api/v1/scrape` (`run_scrape`), permission `scrape:run`: `url`. Answer: `url`, `final_url`, `title`, `description`, `language`, `markdown`, `words`, `links[]`, `truncated`, `fetched_at`. `POST /api/v1/scrape/pages` (`list_site_pages`): the pages a site names in its sitemaps, else those its start page links to, same host, at most 200.
- `public_http` (section 4) does the fetching: `http` and `https` on ports 80 and 443, no credentials in the URL, at most 5 redirects, a deadline, a cap on the decompressed body, HTML and text only.
- `robots.txt` is obeyed (RFC 9309) under the product token of `SCRAPE_USER_AGENT`, cached per instance for ten minutes.
- HTML to Markdown with the standard library: the main content (`main`, `article`, else the densest block); headings, lists, tables, code, quotes, links and image alternatives; no script, style, form, navigation or hidden text.
- Providers: `direct` (default) and `firecrawl`, for pages that need a browser. The same URL rules hold before a URL is handed to Firecrawl.
- From another module: `ScrapeService.read(ctx, url)`. Tool: `read_web_page`, untrusted, with `opens="url"` (section 9).
- Page `/scrape`: a URL, the page's text, its links, and a copy button.
- Settings: `SCRAPE_MODE`, `_PROVIDER`, `_API_KEY` (Firecrawl), `_USER_AGENT`, `_TIMEOUT_SECONDS` (15), `_MAX_BYTES` (2,000,000), `_PAGES_PER_USER_PER_MINUTE` (20), `_PAGES_GLOBAL_PER_DAY` (5,000), `_MAX_CONCURRENT_PAGES` (4).
- **Edge cases:** every spelling of a private address (decimal, octal, IPv6-mapped, 6to4, NAT64, link-local with a zone, a host with a public and a private address); a name that resolves differently the second time; a redirect to a private address or to another scheme; a compression bomb; a slow drip; a lying `Content-Length` or `Content-Type`; a missing or wrong charset; a page that is not HTML; an empty page that needs JavaScript (said as such); broken and deeply nested HTML; `<base href>`; a sitemap index, a compressed sitemap, a sitemap of another host; international host names.

## 8. `files`

- **Flow:** `POST /files` (name, media type, size) stores a row and returns a signed upload; the browser sends the bytes **to the store**, because Vercel limits a request body to 4.5 MB; `POST /files/{id}/complete` checks the object and records an event; an outbox handler reads the bytes, finds the real type, extracts the text and stores it in labelled parts ("Page 3", "Sheet Budget"); the row becomes `ready`, `unsupported` or `failed` with a code. Then `files.file_ready` is recorded for others (`rag`).
- **Routes,** personal and under `/orgs/{org_id}`: list, create, get, delete, complete, `POST …/download` (a signed URL that downloads, never displays), `GET …/text` (the parts, paged). Permissions `file:read`, `file:create`, `file:delete` (an admin, or the member who uploaded it).
- **Port `FileStore`:** `upload_url`, `download_url`, `stat`, `read` (bounded), `delete`. Adapters: S3 with Signature Version 4 from the standard library (AWS, Cloudflare R2, Supabase Storage, MinIO); a local folder for `mock`, served by a signed route that exists only in that mode. The signature covers the size and the type, so the store refuses another file.
- **Extraction,** all bounded in pages, entries, decompressed bytes and time: PDF with `pypdf`; DOCX, PPTX and XLSX from their XML, with document types and entities refused; HTML, Markdown, text, CSV and JSON. The type comes from the bytes, not from the name.
- **Nothing is left behind:** deleting a row, directly or by a cascade from its user or organization, queues its object's deletion in the same transaction. The daily job `sweep-files` deletes what is queued and uploads never completed after a day.
- From another module: `FileService.get(ctx, id)`, `.text(owner, id)`, the events `files.file_ready` and `files.file_deleted`. Tools: `list_files`, `read_file`, untrusted.
- Page `/files`: choose or drop, progress, cancel, status, text, download, delete.
- Settings: `FILES_MODE`, `FILES_S3_ENDPOINT`, `_REGION`, `_BUCKET`, `_ACCESS_KEY_ID`, `_SECRET_ACCESS_KEY`, `FILES_MAX_BYTES` (20,000,000), `FILES_MAX_TOTAL_BYTES_PER_OWNER` (1,000,000,000), `FILES_UPLOADS_PER_USER_PER_MINUTE` (20), `FILES_URL_TTL_SECONDS` (600), `FILES_LOCAL_DIR`; in the web app `NEXT_PUBLIC_FILES_ORIGIN`, the store's origin for the Content Security Policy.
- **Edge cases:** a file larger or of another type than declared; an upload never finished, finished twice, or completed before its bytes arrived; names with paths, control characters, right-to-left overrides or 300 characters; an empty file; an encrypted, damaged or scanned PDF; a zip bomb; a macro document; a text file in UTF-16 or Latin-1; two deletes at once; a delete while it is being read; an owner over quota; an expired link; a user or an organization removed.

## 9. `assistant`

- **Tables:** `app.assistant_conversations` and `app.assistant_messages`, visible only to the user who started the conversation, in an organization too.
- **Routes,** personal and under `/orgs/{org_id}`: list, create, get and delete a conversation; list its messages; `POST …/messages`, which answers as server-sent events: `started`, `text`, `tool_started`, `tool_finished`, `completed` or `failed`. What refuses a run (permission, conflict, limits, no model) is an ordinary error response, before the stream begins. Permission `assistant:use`.
- **The loop:** the model answers or calls tools; a call is checked (known tool, valid arguments, permission), run with the user's own context, and its result goes back; until an answer, 8 steps, or the run's time is up. The last step offers no tools, so that the run ends in an answer.
- **Tools** come from the modules' `Contribution.model_tools`. The assistant itself offers `current_time`.
- **Injection and leaks (T-28, T-29):** tool results are wrapped as data and the system prompt says so; tools only read; every call runs with the caller's rights; a tool with `opens` may open only an address the user wrote or an earlier result contained, so text on a page cannot make the model send data out in a URL it composed; answers are rendered without images or HTML.
- **Streaming:** the run holds a thread of its own; a client that leaves stops the run after the step under way, and what was said is kept as `cancelled`. A comment every 15 seconds keeps the connection open.
- Page `/assistant`: the conversations, the thread, what each tool did, stop, retry, and what to do when no model is set.
- Settings: `ASSISTANT_INSTRUCTIONS` (optional), `ASSISTANT_MAX_STEPS` (8), `ASSISTANT_RUN_SECONDS` (120), `ASSISTANT_RUNS_PER_USER_PER_MINUTE` (10), `ASSISTANT_MAX_CONCURRENT_RUNS` (4).
- **Edge cases:** two messages at once in one conversation; the same message sent twice; a model that repeats a failing call; unknown tools and invalid arguments; a tool that fails or returns too much; a conversation longer than the context; a failure in mid-answer; a server that stops in mid-run (the message must not stay `running` for ever); a conversation deleted during a run.

## 10. `rag`

- **Tables:** `app.rag_documents` (source `file`, `text` or, with `scrape`, `url`; status; hash; the embedding model) and `app.rag_chunks` (text, label, `embedding vector(1024)`, a generated `tsvector`), with an HNSW and a GIN index, under forced row-level security.
- **Ingestion** in outbox handlers: a file's text when it is ready; chunks along headings and paragraphs, about 1,800 characters with an overlap, each with its page or heading; embeddings in batches; a document is searchable only when it is complete. The same content twice is one document. A deleted file takes its document along.
- **Search:** vectors and full text, fused by reciprocal rank. **Answer:** the best chunks, numbered, to the model; the answer cites them as `[1]`, a number that names no source is removed, and with nothing relevant the answer says so without a model call.
- **Routes,** personal and under `/orgs/{org_id}`: list, create, delete documents; `POST /rag/search`; `POST /rag/answer`. Permissions `knowledge:read`, `knowledge:add`, `knowledge:delete`.
- **Another embedding model** makes old vectors meaningless: search reads only documents of the model in use, and the job `reindex-knowledge` embeds the others again.
- From another module: `KnowledgeService.search(ctx, query)`. Tool: `search_knowledge`, untrusted.
- Page `/knowledge`: add a file, text or a page; the documents and their state; ask, with citations that open their source text.
- **Edge cases:** a document with no text, one huge paragraph, or a language without spaces; a handler that runs twice or stops halfway; a delete during ingestion; the embedding provider failing after some batches; a query of stop words only; quotes and operators in a query; a filter by tenant that leaves the index few candidates (iterative scan).

## 11. `notifications`

The owner's list ends with "or anything else needed". This feature and the next are the two that most products need and that the others here can use.

- **For other modules,** a port in the kernel, `Notifier.notify(Notice)`, with an adapter that does nothing when the pack is absent, as `Analytics` has: a module calls it without a marker. A `Notice` has a user, an organization or none, a kind, a title, a body, a path inside the app, and a **key**: the same key for the same user is one notification, so a handler that runs twice sends one. It is called from outbox handlers and jobs, never from a request.
- **Kinds** are declared by the modules (`Contribution.notice_kinds`: name, label), so that a user can turn each off. The first ones: a change of plan (`billing`), a file that was read or could not be (`files`), a document that is ready or failed (`rag`).
- **Table** `app.notifications`, visible only to its user, and one about an organization only while they are a member; `app.notification_preferences`. The job `prune-notifications` deletes read ones after 90 days and all after a year.
- **Routes** (`Access.OWN_ACCOUNT`): `GET /notifications` (newest first, `unread`, the unread count, at most 99 counted), `POST /notifications/{id}/read`, `POST /notifications/read-all` (up to the newest one the reader saw), `GET /notifications/preferences`, `PUT /notifications/preferences/{kind}`.
- **UI:** a bell in the header with the count, refreshed every minute while the tab is visible and when it becomes so; the page `/notifications` with the list and the preferences.
- No email: DEC-015 is open. The guide says where one would be sent from.
- **Edge cases:** the same key twice at once; a kind turned off between the event and the handler; a notice for a deleted user or a former member; a link that is not a path of this app (refused); a new notice while "mark all as read" runs (it stays unread); 5,000 unread; a kind a deployment no longer knows.

## 12. `outgoing-webhooks`

- **What is sent:** modules declare public events (`Contribution.public_events`: a name such as `project.created`, a description, the domain event it comes from, and what of it is sent: IDs and small facts, no personal data). A customer subscribes an endpoint to names.
- **Signed** as the Standard Webhooks specification says (`webhook-id`, `webhook-timestamp`, `webhook-signature: v1,…`, HMAC-SHA256), so that receivers can use its libraries. An endpoint's secret is derived from `OUTGOING_WEBHOOKS_SIGNING_KEY`, the endpoint and a version: none is stored. Rotating signs with the old and the new one for 24 hours.
- **Sent** by outbox handlers: one event fans out to one delivery per endpoint, each retried on its own with the outbox's backoff (about three hours), always with the same `webhook-id`. `PublicHttp` sends it: public addresses only, checked at every attempt, `https`, no redirect, 10 seconds; of the answer only the status is kept. After 20 deliveries in a row that failed over at least a day, the endpoint is turned off and says so.
- **Tables** `app.webhook_endpoints` and `app.webhook_deliveries` (the body, attempts, last status), owned as projects are, kept for 30 days.
- **Routes,** personal and under `/orgs/{org_id}`: endpoints (list, create, change, delete), `POST …/secret` (shows it; audited), `POST …/rotate-secret`, `POST …/test`, `GET …/deliveries`, `POST …/deliveries/{id}/redeliver`. Permission `webhook:manage`: an admin in an organization.
- **Modes:** `mock` records deliveries and sends nothing; `sandbox` and `live` send.
- Page `/webhooks`: endpoints, their secret, the last deliveries, a test, resend.
- **Edge cases:** an endpoint on a private address, or whose name starts to resolve to one; an endpoint that hangs, redirects, answers 410 (turned off at once) or with 50 MB; an endpoint deleted while a delivery waits; an event twice; order (not promised, and said so); a signing key that is changed; two managers rotating at once.

## 13. Threats added

| ID | Threat | Answer |
|---|---|---|
| T-28 | Prompt injection: a page, file, search result or document steers the assistant | R5; tools only read; the caller's rights; wrapped results. Residual: the answer can still be misled |
| T-29 | Data leaves through a URL the model composes, or an image in an answer | `opens` rule; no remote images; links only on click |
| T-30 | SSRF through a URL a user gives | `public_http` |
| T-31 | A hostile file: bombs, entity expansion, endless parsing, stored script | Bounded extraction; type from the bytes; downloads as attachments from the store's origin |
| T-32 | One tenant's files, chunks or conversations reach another | Forced row-level security; keys derived from the owner; signed URLs that expire |
| T-33 | Cost abuse of a paid provider | R3; usage per user and per day |
| T-34 | A webhook endpoint is aimed at an internal address, or a receiver is sent a forged event | `PublicHttp` at every attempt; signatures; secrets that are not stored |

## 14. Not built, on purpose

Write tools for the assistant; several models chosen by the end user; image, audio and video; OCR; scheduled crawls; a browser of its own; sharing a conversation; fine-grained permissions per file or document; a queue beside the outbox.
