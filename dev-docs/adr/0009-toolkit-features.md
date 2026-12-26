# ADR-0009 — Toolkit Features: Common Features, Ready Made, as Packs

- **Status:** The features are the owner's (2026-12-22). How each is built was handed over, so the choices below are **adopted by delegation** and `OPEN` until the owner confirms them (AGENTS.md rule 3; DEC-017 in the specification's register). [Open for the owner](#open-for-the-owner) lists what to confirm and the questions the work raised. A review on 2026-12-24 and 2026-12-25 changed some of the choices and added a few: [What the review of 2026-12-25 changed](#what-the-review-of-2026-12-25-changed) lists them as R1 to R15, as open as the rest. A check of the Claude and agent setup on 2026-12-26 added [R16](#what-the-check-of-2026-12-26-added).
- **Date:** 2026-12-22 (the review's changes: 2026-12-25; the check's: 2026-12-26)
- **Decided by:** The owner asked for the features and named most of them. Agents chose the details under the owner's delegation: for each, the most conservative option that still gives a feature that works on the first run.
- **Relates to:**
  - specification §2, DEC-017 (§3), §10.1 and §10.3 to §10.9 (the requirements LLM-11 to LLM-17, WEB, SCR, FILE, RAG, AST, NTF and HOOK), SEC-01, the threats T-28 to T-34 (§13.2), §15.3, §16.4, REPO-14, D-004 (§18) and §21;
  - the design, [`00-brainstorming/2026-12-22-toolkit-features-design.md`](../00-brainstorming/2026-12-22-toolkit-features-design.md), and its plan, [`01-plans/2026-12-22-toolkit-features.md`](../01-plans/2026-12-22-toolkit-features.md);
  - [ADR-0007](0007-composable-integrations.md), whose packs these features are.
- **Amends:**
  - ADR-0007, C2 item 1 ("the developer picks jobs, never providers"): for language models, web search, page reading and file storage, a setting picks one of the providers the pack ships. Its C7 and C8: the supported selections grow with the packs, and a pack may require others ([F2](#f2--packs-that-need-others-and-packshow)).
  - The specification's SEC-01 (one exception, [F9](#f9--reading-pages-and-requests-to-addresses-people-give)), LLM-01 (generation has its requirements now) and D-004 (the database image, [F5](#f5--the-database-image)).

## Context

On 2026-12-22 the owner wrote (quoted as written):

> "in the toolkits we should also develop pre made common features needed. so i want you to be the orchestrator and develop in parallel work […] for each useful function/features."

> "this is a toolkit, so for any external coding agent, they can ask use as reference this public repo, and build me name of feature wanted. and modular."

> "so i thought of online search, website scraping, RAG, basic AI agent model agnostic (anthropic, openai, gemini, minstral etc), document/file upload and ingestions, or anything else needed."

Until then the packs were integrations: a provider, wired. A developer who wanted a feature built on one had to write it. The `llm` pack could only check a connection, no code read an address a user gave (SEC-01), and no file could be uploaded.

Rules for reading this record:

- **Labels.** F1 to F14 name the choices; the items under each are numbered, so that each can be confirmed or reversed alone, as in "F7, item 3". The labels are not requirement IDs.
- **Evidence.** All evidence is `mocked` or `local`. No provider was called, and nothing was pushed or deployed. What was taken from a provider's documentation and never observed is listed in [`docs/limitations.md`](../../docs/limitations.md). A confirmation records a decision, not a verification.
- **What did not change.** The behavior of every earlier integration, the tenancy and authorization rules, and the owner's decisions of §3.

## F1 — The features, their packs and their names

1. Eight packs: `llm` (extended), `websearch`, `scrape`, `files`, `rag` and `assistant`, which the owner named; `notifications` and `outgoing-webhooks`, chosen under "or anything else needed" because most products need them and the other features can use them. Each is one feature with an API module, a page, tests, settings and one documentation page. An app without a pack has no trace of it (REPO-14).
2. Aliases are the words people use: `search` and `web-search`; `scraping` and `web-scraping`; `uploads` and `documents`; `knowledge` and `knowledge-base`; `ai-agent` and `chat`; `inbox`; `webhooks`.
3. The agent inside the app is called the *assistant*, in names and in text. `agents` stays the alias of `mcp`, which lets agents outside the app read it, and the footprint check keeps the two apart.
4. Every feature that calls a provider works on the first run without that provider's account: `mock` is its default mode, and the mock's answers are deterministic and useful enough to build a page against. Error reporting and analytics have no mock and are off, and signing in needs a free Clerk development instance.
5. `rag` and `assistant` have no mode of their own. They work when the models of the `llm` pack do, and say what to set when those are off.

## F2 — Packs that need others, and `pack:show`

1. A pack names the packs it cannot do without (`requires`): `assistant` needs `llm`; `rag` needs `llm` and `files`. `--with rag` keeps all three and says so.
2. The preset `no-<name>` leaves out the pack and whatever requires it. A state that `requires` makes impossible is not a missing test.
3. Code of a pack may name what the packs it requires brought. Nothing else in the footprint check is relaxed.
4. `pnpm --silent pack:show <name> [--json]` prints all that a pack is: its files, its regions of shared files with their text, its settings, dependencies and JSON entries. An app made from the template earlier takes a pack with the template's update instead ("Take a feature" in `docs/features/README.md`), which also brings what the core has gained since; a guided copy (ADR-0007, C3 item 4) fits an app whose core is at the template's commit.

## F3 — Written for agents that have never seen the repository

1. `docs/features/README.md` is the entry: one row per feature, and the three ways to take one (a new app, an app made from the template, any other codebase). `docs/features/<pack>.md` has the same headings for every feature, "Take it elsewhere" and "Edge cases handled" among them.
2. The root `llms.txt` points an agent that opens the repository to that entry. It belongs to the template and does not go into an app.
3. The index of features is part of every app, with one row per pack kept.
4. What a guide says to copy into another codebase is one fenced block of a fixed form, not prose, and `apps/api/tests/unit/test_feature_guides.py` holds it: the files exist, they import only each other, the standard library and the named packages, the ranges are the project's, and the listed tests need nothing the block does not bring. What the files cannot be used without and import nothing of (a router, settings, a migration) is in a table under the block, with the interface each needs. `pnpm pack:show` lists the same kind of thing for a whole pack: the packages its files import that the project already has.

## F4 — Providers: plain HTTP behind ports, and no agent framework

1. Every provider is called over `httpx`, without its SDK: one adapter each behind a port of ours. An SDK per provider would add five dependency trees to each app, retries and timeouts of its own, and types that cross the boundary ARCH-04 draws.
2. No framework for agents, retrieval or model routing. The loop, the ranking and the translation between providers are small, and in this repository they are where the security rules live (F11). A developer reads one file instead of a framework's internals.
3. The features are in the API, in Python, and not in the web server: secrets, tenancy, limits and the database are there (FE-02).
4. Two dependencies are new: `pypdf`, to read PDF files, and the PostgreSQL extension `vector`. `idna` and `httpcore`, which `httpx` brings in every app, are now named too, because code of the core uses them directly.
5. Text from outside (a page, a search result, a file, a model's answer) loses the characters that hide or reorder text before anyone reads it, by one function of the core (`app/kernel/text.py`). It removes more than the MCP endpoint does (DEC-016, unchanged): the blank fillers, and runs of variation selectors and joiners, which can spell out hidden data. What emoji and scripts need stays. (Changed on 2026-12-25, [R1 and R2](#what-the-review-of-2026-12-25-changed): three flags stay that the MCP endpoint still breaks, and a text of which nothing can be seen counts as empty.)
6. An address from outside has one form, given by one function of the core (`app/kernel/web_address.py`): ASCII, the host as a browser looks it up, no user name or password, nothing invisible. Search results, links on a page, sources of documents and receivers of webhooks go through it, because each of them reading addresses by rules of its own is how what was checked and what is opened come apart. What it refuses and a browser would open (a host with a character that IDNA 2008 does not allow, such as an emoji) is left out.

## F5 — The database image

1. The local and CI database is `pgvector/pgvector:0.8.7-pg17` for every app, whatever its packs: the same PostgreSQL 17 with one more extension available. A choice of image per selection would have to edit the Compose file, CI and the volume when a pack is removed or added. Only the migration of `rag` creates the extension. Supabase has it too.
2. The local volume has a new name (`pgdata-glibc`), because the earlier image sorted text by another C library and an index built by one is not valid for the other. The earlier volume is neither used nor deleted: `pnpm db:up && pnpm db:migrate` gives an empty, migrated database.

## F6 — Slow calls, limits and budgets

1. A route that calls a slow provider runs it on threads of its own, a small number per feature, and answers `429` when they are taken. It holds no request thread and no request-scoped transaction, so a slow provider cannot stop the rest of the API.
2. The order is the same everywhere: permission, input limits, a place, the user's rate limit, the day's shared budget, the provider.
3. The defaults are in §15.3 of the specification. They are guesses that keep a mistake cheap, not measurements. (Added on 2026-12-25, [R4](#what-the-review-of-2026-12-25-changed): every list in a request has a limit.)
4. Per-day limits use the shared rate limiter of the database; tokens have tables of their own, because they are also shown to the user. Where one person could use up the day for everyone (tokens, uploads, searches, pages read), each has a limit of their own below it.
5. Slow work that the user need not wait for goes through the outbox (ARCH-15), one event per step: an upload is read, then indexed. Before, an event that a handler recorded, and one that found no free slot after its request, waited for `drain-outbox`, which runs once a day as shipped. Now the pass after a response goes on with what its handlers recorded, and then with events that others left untried for longer than a request waits for a slot, for at most 60 s in all. It leaves retries to the job, so an event that kills its worker cannot take down the instances that answer requests. The cost: a request that records an event can keep its instance busy after its response for up to a minute, and a failed step still waits for the job's next run, so an app that uses these features should run it every minute.

   Slow work has places of its own (added on 2026-12-22, after a review showed that a few endpoints which accept a delivery and never answer hold every place of the pass, so that no event of any module was handled meanwhile; reading a file and embedding a document held the same places).
   - A subscription says `slow=True` when its handler waits for a system that is not ours or a user's, or works for seconds. A type with a slow handler is slow as a whole, because an event is claimed as a whole. Such a handler holds no database connection while it waits.
   - The pass has two parts, each on places and threads of its own, with one deadline: the first (`DATABASE_WORKER_POOL_MAX_SIZE - 1` places) never starts a slow event; the second (4 places, `SLOW_PLACES`) runs the request's slow events and those the first hands over to it, what follows from each, and then the slow ones others left, and starts none after the deadline. The second starts as soon as the first is through with the request's own events, beside what others left, so that neither part waits for the other's backlog. Each slow event that waits gets a run of the second part while a place is free, also one that another request gives back, a further run of the same pass only while another place stays free after it: a request takes up to three of the four places. A request with no event that is not slow takes no place for the first part. In an app with slow handlers, a pass with no run of the second part looks once for slow events that others left, while no slow run goes on in the process, so an event put off or left is found by any request that records one. When nothing was left, this costs a request with quick events only one more claim; when something was, its pass goes on with it, one event at a time, until its deadline. Changed after the second review (2026-12-22): one request could take all four places, a second run could start for one event, and what was put off waited for a request with slow work. Changed after the final review (2026-12-22): a place that another request gave back was not noticed, so a request could handle its events one by one beside three free places. Changed after review (2026-12-22): the second part used to run again only when the first had ended, so what it recorded during a long backlog could miss the deadline while places were free.
   - `drain-outbox` takes a slow event only when no other is due, so the order of the owner's decision of 2026-12-16 (first attempts before retries) now holds within each kind: a retry that is not slow runs before a slow event nobody has tried.
   - The threads of both parts together hold at most one worker connection fewer than the pool has, so the connection readiness and rate limits count on stays free. Those of the second hold at most one fewer still (one, at least), so a slow handler that works in the database leaves a connection to the quick ones, with a pool of 3 or more; a pool of 2 has one for both. A thread of either part waits up to 60 s for one, not the connect timeout, so that the outcome of a handler that ran is recorded. Changed after review (2026-12-22): with one shared limit and the connect timeout, two slow handlers working in the database held back every quick event and could make a finished handler run again.
   - The places that bound how many threads wait for a connection outside a request scope (a `503` at once past them) are for request threads alone. A thread of the pass waits its 60 s, place and connection together, and a thread of a route's own (point 1), of the readiness check or of a job run over HTTP waits for the connect timeout; none of them takes one of those places. Changed after the final review (2026-12-22): they were counted like request threads, so with every place taken a handler that had run was not recorded and ran again, the usage of a call was lost, and requests found places taken by threads that are not theirs. Not chosen: more waiter places, which the request threads could not back.
   - Billing's handler for a deleted user calls Stripe, and is slow. The analytics handlers are not: a send waits at most 2 s, and after one that timed out the next ones are skipped for 30 s. Marking one would make its whole event type slow, the handlers other modules subscribed to it included, so the contract names the exception: a wait that the handler itself bounds to 2 s.
   - Not chosen: places per module, owner or endpoint, which would also keep one slow module from another. Slow events still wait for each other ([limitations.md](../../docs/limitations.md#known-limits-by-area)).
6. A step that fails because another system is down (a provider, a customer's server) is retried like any failed one, but it is a warning and not an error of the application: the handler raises `RetryLaterError`. Otherwise every outage elsewhere would page the operator of this one.
7. A step that was not tried spends no attempt (added on 2026-12-22): the handler raises `PutOffError` with the moment the event is due again. Outgoing webhooks leave an endpoint alone for some minutes after it did not answer, and each delivery that came up meanwhile counted as a failed attempt, so deliveries to a receiver that works were given up without ever being sent (measured: 23 of 30). A document whose embedding found no free place lost attempts in the same way. (Added on 2026-12-25, [R3](#what-the-review-of-2026-12-25-changed): an event of a type that no code declares is put off in the same way, and no longer marked as handled.)
   - The claim's attempt is given back, so an event that never failed stays one that no worker has tried. The fence on a lease still holds: a worker whose lease ran out was counted as a failure, so its number is never held again.
   - The moment is kept between one second and one day from now, and an event older than 7 days is no longer put off: each round is then a failed attempt, so no event lives for ever.
   - Not chosen: a counter of its own in a new column, or counting the rounds. Either needs a migration, and a limit by rounds would depend on how often the drain runs, where the age does not.

## F7 — Language models

1. Text comes from Anthropic (Messages), OpenAI (Responses), Gemini (`generateContent`), Mistral (chat completions), or any server with OpenAI's chat-completions format, chosen by `LLM_PROVIDER`; `LLM_BASE_URL` points to a gateway or a local model. The default provider stays Anthropic. An app uses one provider at a time; the end user does not choose the model.
2. Embeddings have settings of their own, because Anthropic offers none. Left alone, they follow `LLM_PROVIDER` where it has them, and are off where it has not.
3. Every vector has 1,024 numbers and length 1. The three hosted providers with embeddings can produce that size; a shorter vector from another model is filled with zeros, which changes no similarity, and a longer one is refused.
4. What a provider returned with an answer (thinking and its signature) is kept with the message and goes back unchanged to that provider and model only.
5. Structured output is validated on our side, whatever the provider promises, with one repair round. (Changed on 2026-12-25, [R5](#what-the-review-of-2026-12-25-changed): an answer cut at its token limit gets none.)
6. Tokens are counted per day, user, organization, feature and model, for 400 days, without any text; users see their own use. A call is recorded after it ends, in a transaction of its own: a crash in between loses that one count, which is accepted. A call that was sent and lost (a timeout, a broken answer, a gateway's `502` or `504`) is counted by an estimate; one that the provider itself says failed (`500`, `503`) is not. (Added on 2026-12-25, [R6](#what-the-review-of-2026-12-25-changed): a call that fails in a way no code foresaw is counted by an estimate too.) A stream that its caller drops without closing it is logged and not counted.
7. A budget is read before a call and not reserved, so calls under way may pass it by their own size. A reservation would refuse calls that would have fitted.
8. Embeddings share the places of the calls in flight with the answers. Vectors are handed over one request at a time, so that whoever stores each part before asking for the next never pays for a text twice.
9. A request that offers tools asks Anthropic to cache what stands before each step, because every step of a run repeats the whole conversation; an endpoint that refuses the field is asked without it from then on. A request without tools does not: it would pay for writing what nobody reads again.
10. (Added on 2026-12-26, [R16](#what-the-check-of-2026-12-26-added).) How much a Claude model thinks is a setting, `LLM_EFFORT`, which one request can name for itself.

## F8 — Web search

1. Tavily is the default; Brave and Exa are the alternatives. All three have a search API meant for programs.
2. A search is a `POST`, to our API and to all three providers. Queries say much about a person, and an address with the query in it reaches access logs.
3. A search the provider refused counts against the limits: the request was made, and whether the provider bills it is not for the API to guess.
4. A filter one provider lacks is applied to its results afterwards, so an answer may hold fewer results than asked.
5. Whether results may be stored differs. As read on 2026-12-22, the terms of Brave and Exa do not allow it, and a conversation of the assistant keeps what its tools returned. The guide says so and names Tavily for an app that has both packs; the code does not enforce it.
6. The integration check asks the provider for one word, because no provider has a request that only proves a key. So `pnpm check:setup` spends a search when `WEBSEARCH_MODE=sandbox`, as it writes and deletes one small object when `FILES_MODE=sandbox` ([F10](#f10--files), item 6): with either, it needs the owner's go-ahead ([question 6](#open-for-the-owner)).

## F9 — Reading pages, and requests to addresses people give

1. `PublicHttp`, in the kernel of every app, is the only client that is given an address from a user, a model or a document. It resolves the name itself, refuses the host when *any* of its addresses is not public, and connects to an address it checked, which leaves no second lookup to deceive. (Changed on 2026-12-25, [R7](#what-the-review-of-2026-12-25-changed): which addresses are public is a list of the kernel's own.) It is in the core rather than in `scrape`, so that a feature an adopter writes has a safe way to do this too.
2. `robots.txt` is obeyed, with a parser of our own for RFC 9309: the standard library's, in Python 3.12, does not know `*`, `$` and the longest match. When a site's server fails to answer for its rules, the page is not read.
3. HTML becomes Markdown with the standard library's parser, over a bounded tree. All Markdown comes from this one writer: Firecrawl is asked for HTML and not for its own Markdown, and a text file is put in a fence, so that no site writes markup of its own into an app. Pages that only a browser can render need Firecrawl, and the answer says so instead of returning an empty text. (Changed on 2026-12-25, [R8](#what-the-review-of-2026-12-25-changed): a page cut before its text is the exception.)
4. An address goes to Firecrawl only after the same checks. LinkedIn, Instagram, TikTok and X are refused there: Firecrawl answers for them with records of data brokers, at several times the price of a page.
5. The host of a page read is logged as a hash.

## F10 — Files

1. A file goes from the browser straight to the store. The platform limits a request body to 4.5 MB, and a file that passes through the API would hold its memory and a thread.
2. Any S3-compatible store works, with Signature Version 4 from the standard library. In `mock` the store is a local folder behind a signed route that exists in no other mode.
3. The signed address writes to a staging key. Completing the upload checks the object and copies exactly that one, by its ETag, to its final key. A link that is still valid can then change nothing that was checked.
4. Text is extracted after the response, by an outbox handler, in a child process that is killed when it takes too long. No file is ever parsed in the process that answers requests: where no child process can be started, reading is tried again and in the end the file is marked as failed. The child is a bound on time and memory, not a sandbox.
5. A trigger queues the deletion of an object in the transaction that deletes its row, whatever deletes it. A foreign key alone would leave the object behind.
6. Files are given back only as downloads. Showing them in the page would run what is in them in the app's origin. The stored object says so itself (`Content-Disposition: attachment`, a neutral type), and the integration check downloads one to see that the store keeps to it.
7. Files are not scanned for malware ([question 4](#open-for-the-owner)).
8. The text of a spreadsheet gives dates, times, percentages and plain numbers as a person sees them in Excel, and not as the file stores them (a due date is `2026-12-31`, not `46387`). Currencies and thousands separators are left out.

## F11 — The assistant

1. Tools only read. A tool runs the use case of the module's own route with the user's own rights, so the assistant can never see more than its user.
2. What a tool returns is wrapped as data, with a boundary drawn at random for each run. (Changed on 2026-12-25, [R9](#what-the-review-of-2026-12-25-changed): unless the tool says that the application wrote every word of it.) This lowers the risk of prompt injection and does not remove it; the rules in items 1 and 3 hold whatever the model does.
3. A tool that opens an address opens only one the user wrote or an earlier result contained. Otherwise a page could ask the model to send data away in an address it composes.
4. A conversation is visible only to the user who started it, in an organization too, and to no administrator.
5. The client chooses the ID of a message, so a request sent twice starts one run. One run at a time per conversation; a run whose server died is shown as interrupted after twice its time and a minute (its time alone is shorter than one slow call of the model). Until then a new message in that conversation answers `409`.
6. The answer streams as server-sent events, from a thread of the run's own, with a comment every 15 seconds to keep the connection open. The events are declared in the OpenAPI document, so the web client is typed.
7. An answer is rendered with a small Markdown subset of our own: no HTML, no images, no new dependency.
8. A last step without tools makes a run end in an answer rather than in an error.
9. An answer shows where it comes from: beside the addresses, the titles of the documents a tool's result came from, under the tool's line without a click (AST-10). The tool says which they are, from what it returned, so nothing is guessed from the answer's words. The line says what the tool found, not what the model used, which nobody knows.
10. (Added on 2026-12-25, [R10](#what-the-review-of-2026-12-25-changed).) A turn that the model or its provider declined is not sent to the model again.

## F12 — The knowledge base

1. pgvector in the application's own database, and no vector service: row-level security holds for passages as it does for projects, a deletion is a deletion, and an app has nothing more to run.
2. A person adds each document. Uploading a file does not add it, so nobody makes a private file searchable for an organization by accident. (Added on 2026-12-25, [R11](#what-the-review-of-2026-12-25-changed): of a page longer than is read at once, the first part is added.)
3. Search joins vectors (HNSW, inner product, with iterative scans so that the owner's filter cannot empty a result) and full text by reciprocal rank (k = 60). Full text uses the configuration `simple`, because the language of a document is not known, and ranks at most 5,000 matches, so that a common word in a large knowledge base stays cheap. A passage is embedded under one line of its document's title and its label, and its words column holds the title, the label and the text (added after the final review: a title alone could not tell three contracts of one template apart, and doing this later means embedding everything again).
4. Every vector is labelled with its model. After a change of model, old documents are left out of the search, counted in the answer, and embedded again by a job, whose work counts to everyone's day and to nobody's own. Nothing is sent for an owner that is marked deleted. A document that a used-up budget stops is put off until the next day, and one that a busy provider stops for as long as the provider asks, without counting as a try ([F6](#f6--slow-calls-limits-and-budgets), item 7); both go on by themselves; one that gets nowhere for three days is failed, says why, and can be tried again. (Changed on 2026-12-25, [R12](#what-the-review-of-2026-12-25-changed): waiting for a budget while other documents get their vectors is not getting nowhere.)
5. An answer comes only from the passages found and cites them. When nothing is near enough, it says so without asking a model. (Added on 2026-12-25, [R13](#what-the-review-of-2026-12-25-changed): passages too long for the model are sent once more, fewer of them.)
6. Adding a web page takes no `Idempotency-Key`: the key lives in the request's transaction, and reading a page must not hold one. A request sent twice reads the page twice, and the second is answered with the first document, marked `already_added`, because a document is found again by its content; only a page that changed between the two reads makes a second document. (Corrected on 2026-12-25: this sentence said that the second document ends as a duplicate, which the code never did.)

## F13 — Notifications

1. Modules notify through a port of the kernel with an adapter that does nothing, as they send analytics. A module needs no marker to notify, and an app without the pack loses nothing else. (Added on 2026-12-25, [R14](#what-the-review-of-2026-12-25-changed): a notice sent inside a request's transaction is refused.)
2. A notice carries a key, and the same key is one notification: the handlers that send them run at least once.
3. The bell asks once a minute while its tab is visible. A connection held open for each reader would cost a thread each, and a minute is soon enough.
4. Nothing is sent by email: whether the template sends any is the owner's question in DEC-015.

## F14 — Outgoing webhooks

1. The signature follows the Standard Webhooks specification, for which receivers find ready libraries.
2. Secrets are derived from one key of the deployment and never stored. Whoever reads the database cannot sign; whoever changes the key changes every secret, and the guide says so.
3. The outbox delivers. It already retries with a backoff and survives a crash, so there is no second queue; order is not promised.
4. Every attempt goes through `PublicHttp`, because a name that was public when it was saved can point inside later.
5. Of an endpoint's answer only the status is kept. Showing the body would let a manager read what an address holds.
6. An endpoint that did not answer is left alone for 5 minutes, and one that needed longer than a second for three times as long as it took, so that none keeps the places that deliveries to others need. (Changed on 2026-12-25, [R15](#what-the-review-of-2026-12-25-changed): one that answers `429`, `502` or `504` rests 30 seconds, however quickly it answered.) What comes up meanwhile is put off, which costs a delivery none of its attempts ([F6](#f6--slow-calls-limits-and-budgets), item 7); one that has not arrived after 72 hours is given up, and counts against its endpoint only if it was really sent. Nothing more is sent for an organization that is marked deleted. Test deliveries and deliveries repeated by hand are limited to 10 a minute for each person, and take no `Idempotency-Key`, for the reason of [F12](#f12--the-knowledge-base), item 6.

## What the review of 2026-12-25 changed

On 2026-12-24 the owner asked for an adversarial review of the features, each to be stress-tested and repaired. Most repairs make the code do what an item above already said, and those are in [the round's record](../evidence/2026-12-25-adversarial-review.md). The ones below change a choice of this record or add one. Each has a label of its own, so that it can be confirmed or reversed alone, as "R5"; each is adopted by delegation and `OPEN` like F1 to F14. The evidence is `mocked` and `local`, as for the rest.

1. **R1, on F4, item 5: three flags stay.** The flags of England, Scotland and Wales are a black flag followed by tag characters, and tag characters can also carry a hidden message. The core's function keeps these three sequences whole and removes every other tag character; before, each of the flags became a plain black flag. The MCP endpoint still removes all tag characters, as the specification says for it (AGT-07), so the sentence "it removes more than the MCP endpoint does" no longer holds for these.
2. **R2, on F4, item 5: a text of which nothing can be seen is no text.** A joiner, an accent with no letter under it, a blank Braille cell or a Hangul filler passes the removal and shows nothing. A search query, a file's name, a project's name, the name of a generated module's record and a question to the knowledge base that hold nothing else are refused as empty. A title that holds nothing else is replaced by what the feature shows without one, and a conversation is named after its first line that shows something. A page or a sheet of a file that holds nothing else is no part of its text, and a file of nothing else has no text (`no_text`), which is what the knowledge base says of the same words (RAG-04).
3. **R3, on F6, items 5 and 7: an event of a type that no code declares is kept.** It was marked as handled, so a release rolled back after it recorded events of a new type lost them. Now such an event waits an hour at a time without spending an attempt, until it is 7 days old; then each round is a failed attempt and it ends dead, where an operator sees it. The numbers are a guess. Not covered: a rollback that removes one handler of a type the older release also knows still loses that handler's work, because an event has one state, not one per handler.
4. **R4, on F6, item 3: every list in a request has a limit.** An input holds at most 1,000 list items and object members in all (§15.3), and a test of the architecture fails an input whose list has no limit of its own. A body filled with invalid items used to cost seconds of processor time before it was refused.
5. **R5, on F7, item 5: an answer cut at its token limit gets no repair round.** The same question would be cut at the same place and billed again, so the call fails at once and logs `llm_object_cut`. As before, there is none after a refusal either. LLM-12 says "at most one", which allows it; reverting `dec5677d` brings the round back for cut answers.
6. **R6, on F7, item 6: a call that fails in a way no code foresaw is counted by an estimate.** The provider may have run it and billed it, as with a call that was sent and lost.
7. **R7, on F9, item 1: which addresses are public is a list of the kernel's own.** It follows IANA's registries of special-purpose addresses, as read on 2026-12-25. Python's `ipaddress` holds a copy of them that differs between patch releases: the same address was public on one and not on the other, which is how these features failed in CI. The whole of `192.0.0.0/24` and `2001::/23` is refused, the few parts included that IANA calls globally reachable (anycast services, Teredo), because no web server is there. The cost: the list is changed by hand when a registry changes ([limitations.md](../../docs/limitations.md)). Of a name's addresses all are checked and at most 16 are tried. A lookup that fails on our side is answered `503`, not as a refusal of the address.
8. **R8, on F9, item 3: a page cut before its text.** A page whose body ends at the size limit before any text is answered with an empty text and `truncated`, and not with `needs_javascript`: what was not read is not known to hold nothing.
9. **R9, on F11, item 2: a tool's result is data unless the tool says otherwise.** `untrusted` is true unless a tool sets it, where it used to be false, so a tool written without the field is wrapped. Only the tool that tells the time says that the application wrote every word of its result.
10. **R10, on F11: a turn that the model or its provider declined is not sent again.** The answer is stored as refused, with the text that had come, and the user still sees the turn. Its question, its tool calls and their results are left out of every later request of the conversation: sent again they would be declined again, and every later question with them. The cost: the model answers "why did you refuse?" without the question it declined.
11. **R11, on F12, items 2 and 6: a page longer than is read at once.** Its first part is added and the answer says `truncated`. A page cut before any text is refused, with a message of its own.
12. **R12, on F12, item 4: waiting for a budget is not getting nowhere.** A document that was searchable before, is being embedded again and waits only for a day's budget is not failed after three days while any document got vectors in those 72 hours: it gets a new event and waits on. A person's retry of such a document is taken over by the job, so its vectors count to everyone's day, and no notice says that it is ready. The job has at most 100 documents under way.
13. **R13, on F12, item 5: passages too long for the model are sent once more.** When the model says that the passages and the question are more than it reads at once, the question is asked a second time with a quarter as many characters of passages; if that is no fewer passages, or fails too, the question fails as before.
14. **R14, on F13, item 1: a notice sent inside a request's transaction is refused.** What stores a notice commits on its own, so the notice would stay when the request rolled back, and would not find a user or a membership that the request has not committed yet. `notify` raises there, with the pack or without it, and the message says what to do: record an event, and notify from its handler.
15. **R15, on F14, item 6: an endpoint that answers `429`, `502` or `504` rests 30 seconds, however quickly it answered.** These are the statuses with which the Standard Webhooks specification asks a sender to slow down. Without the rest, every delivery waiting for that endpoint was sent against its limit and spent an attempt there.

## What the check of 2026-12-26 added

On 2026-12-25 the owner asked that the Claude and agent setups be checked and tuned for the new models. What was checked, found and repaired is in [the check's record](../evidence/2026-12-26-claude-setup-audit.md). One choice came of it, adopted by delegation and `OPEN` like the others:

1. **R16, on F7: how much a Claude model thinks is a setting, and only Anthropic is sent it.** The newest Claude models always think and refuse the older controls (a budget of tokens, switching it off). What is left is the level of effort, which no request could name. `LLM_EFFORT` names it for the app, and a request can name its own.
   - Empty by default, so nothing changes until somebody sets it: each model has a level of its own, older ones take fewer levels or none, and which level is worth its price has to be measured on an app's own questions.
   - A model that refuses the level is asked without it from then on, as with a temperature. With another provider the setting stops the start, because it would change nothing without a word.
   - Not chosen: a level for each feature (the assistant, the knowledge base), which nobody has measured; and the same for the other four providers, whose controls this check did not read.

## What was not built, on purpose

Tools of the assistant that change something; a choice of model for the end user; images, audio and video; reading text out of scanned pages; crawls on a schedule; a browser of our own; sharing a conversation; permissions per file or per document; a queue beside the outbox.

## Open for the owner

1. **Confirm or reverse the choices adopted by delegation**, item by item: F1 to F14, R1 to R15 of [the review](#what-the-review-of-2026-12-25-changed), and [R16](#what-the-check-of-2026-12-26-added). Until confirmed, each stays `OPEN` and stands as built.
2. **Answer the questions of [DEC-017](../engineering-implementation-plan.md#33-decision-entries).** What stands meanwhile follows each.
   1. **Providers.** Are the defaults right (Anthropic, Tavily, the API's own fetcher)? They stand.
   2. **Budgets.** Are the daily budgets of §15.3 right? They stand; each is a setting.
   3. **Tools that change something.** May the assistant get them, each confirmed by the person before it runs? Every tool only reads.
   4. **Malware.** Should a file be scanned before it can be downloaded again? It is not.
   5. **Sandbox keys.** For which providers first (DEC-006)? None was called.
   6. **Checks that spend or write.** Should the checks of web search and files wait for `--send-test-events`, as a test email does? They run with the plain `pnpm check:setup`, and the documents say so.
3. **CI's `compose` job.** Each pack adds one selection to its matrix, a full set of gates on its own copy. ADR-0007's question 2.5 (required, on a schedule, or as it is) covers these too.
4. **The questions the review of 2026-12-25 raised.** Nothing was changed for them; what stands follows each.
   1. **Web search: adult content, country and language.** Should a search ask the provider to filter adult content, or name a country or a language? No such setting is sent, so each provider's default applies.
   2. **`robots.txt` answered with `429`.** Should the page then not be read? It is read: the status counts as "no rules" for 10 minutes, as RFC 9309 says of a `4xx`; Google's parser treats it as unreachable.
   3. **Webhooks: how long a delivery is retried.** Ten attempts span about 3 hours, where the Standard Webhooks specification suggests days. Should deliveries get a longer schedule of their own in the outbox? Should `Retry-After` be read? Should somebody be told when an endpoint is turned off, and who? Today the list of endpoints shows it.
   4. **The knowledge base after a change of model.** Documents of the earlier model are left out of the search by words too (RAG-06), and the job takes on 100 a run. Should they stay searchable by words until they are embedded again?
   5. **A file whose reading the system killed.** It is marked `too_large` for good, also when the instance and not the file ran out of memory. Should reading be tried again instead?
   6. **The numbers of R3** (an hour, 7 days), and whether a handler removed by a rollback should keep its work, which needs a state per handler and a migration.
5. **The questions the check of 2026-12-26 raised.** Nothing was changed for them; what stands follows each.
   1. **The length of an answer.** `LLM_MAX_OUTPUT_TOKENS` is 8,192 for every provider, and a model that thinks spends part of it before its first word. Should it be higher? That also raises what one call can cost. It stands until somebody measures an app's own questions.
   2. **A second model for a declined request.** Anthropic can pass a request that its safety check declined to another Claude model by itself (`fallbacks`, a beta). Should the template ask for that? It does not: a declined answer is shown as declined.
6. **Webhooks and a session that someone else started.** Where `CLERK_ALLOW_IMPERSONATION=true` (off by default), should such a session be refused when it registers a webhook endpoint, changes its address or reads its secret, as it is refused an API key ([ADR-0010](0010-integrations-round.md) G2, item 10)? Both outlast it. It is allowed today, and its audit entries are marked as impersonated.
