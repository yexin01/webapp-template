# ADR-0010 — Toolkit Features, Round 2: What Other Products Have, as Packs

- **Status:** The request is the owner's (2026-12-24). Which features, and how each is built, was handed over, so the choices below are **adopted by delegation** and `OPEN` until the owner confirms them (AGENTS.md rule 3; DEC-018 in the specification's register). [Open for the owner](#open-for-the-owner) lists what to confirm and the questions the work raised.
- **Date:** 2026-12-24
- **Decided by:** The owner asked for the round and named its subjects. Agents chose the packs and their details under the owner's delegation: for each, the most conservative option that still gives a feature that works on the first run.
- **Relates to:**
  - specification DEC-018 (§3), §10.10 to §10.19 (the requirements SCH, RRK, TXT, FIND, FLAG, SEO, STEP, CSV, KEY and OCR), §7.5 (AGT-09, AGT-10), the threats T-28, T-32, T-33 and T-35 to T-42 (§13.2) with T-13, T-24 and T-25 amended, §15.3, REPO-14 and §21;
  - the design, [`00-brainstorming/2026-12-24-toolkit-round-2-design.md`](../00-brainstorming/2026-12-24-toolkit-round-2-design.md), and its plan, [`01-plans/2026-12-24-toolkit-round-2.md`](../01-plans/2026-12-24-toolkit-round-2.md);
  - [ADR-0009](0009-toolkit-features.md), whose rules these packs follow, and [ADR-0007](0007-composable-integrations.md), whose packs they are.
- **Amends:** nothing. ADR-0009's F1 to F14 hold; where a pack of this round adds lines to a pack of the first, [G3](#g3--a-pack-that-makes-another-better) says how.
- **Joined since:** the integrations round, built in the same days ([ADR-0011](0011-integrations-round.md#g13--two-rounds-at-once), G13). Where both rounds had built the same thing (API keys, feature flags, what search engines read), this record's version stands. ADR-0011 adds the reference of the API and the notice of a new key to G15, and builds three things that G17 left to the owner (items 1, 2 and 6): each is the owner's to confirm or refuse there.

## Context

On 2026-12-24 the owner wrote (quoted as written):

> "search online what other kind of premade features are useful for any general webapp softwares, mcp, etc. and build them for our repository as the best repository for templates and modular functions we want to integrate alltogether in 1 reference to coding ai agents. like security, auth, personal accounts, emails with resend, nlp, embeddings, scraping, websearch, ai agent, database retrieval and search, ranking, references search, document ingestions, pdf and other formats, etc. do all that we might be interested at all."

Shown the list of what was found and a proposal of three waves, the owner answered:

> "run autonoumsly till you finished. For the development you will be the orchestrator and use multiple subagents to parallel the work as much as possible, to make it more fast and modular. Then you review the work and send the fixes to the subagents if needed to fix. You can commit when the work is verified, reviewed and tested, make sure no duplicates, not to leak sensible information, api keys, or files that should be in the gitignore."

So the owner asked for the round and for local commits, and did not pick among the proposed packs: the proposal stands as adopted by delegation, not as decided. Nothing was pushed.

Rules for reading this record:

- **Labels.** G1 onward name the choices; the items under each are numbered, so that each can be confirmed or reversed alone, as in "G5, item 2". The labels are not requirement IDs.
- **Evidence.** All evidence is `mocked` or `local`. No provider was called, and nothing was pushed or deployed. What was taken from a provider's documentation and never observed is listed in [`docs/limitations.md`](../../docs/limitations.md). A confirmation records a decision, not a verification.
- **What did not change.** The behavior of every earlier pack, the tenancy and authorization rules, and the owner's decisions of §3.

## G1 — The packs, their names and their order

1. What the owner listed was held against the repository, and against what six starters and two enterprise checklists name (the design, section 1, with the sources and the day they were read). A gap became a pack when the owner named its subject, or when most of those sources have it.
2. Three waves (the design, section 2). The first is what the owner's own list lacks: `scholar` ("references search"), `rerank` ("ranking"), `nlp`, `app-search` ("database retrieval and search"), then text from scanned files and more formats ("document ingestions, pdf and other formats") and a whole site into the knowledge base. The second is what other products have for their customers and operators; the third what their public side has.
3. A pack's name is a word nothing else in the repository uses, because the footprint check finds a pack by its identifiers (REPO-14). `references`, `search` and `text` are in every second file, so the packs are `scholar`, `app-search` and `nlp`, and the words people say are their aliases. Cost of reversal: a rename across a pack's files and markers.
4. A wave is designed when it starts. A pack listed in the design without a section is a plan, not a promise: if its design shows that it does not fit (it needs a decision of the owner's, or a service the template cannot mock), it is recorded here as not built, with the reason.

## G2 — What is left out

Five things that other products have are not built, because the owner decided each before, and a round asked for in general terms does not reverse a decision made in particular:

1. deleting an account and exporting its data: each adopter's (DEC-004, ADR-0002);
2. tools of an MCP client that change something: deferred by the owner on 2026-12-12 and kept so on 2026-12-16 (DEC-016);
3. tools of the assistant that change something: question 3 of DEC-017, unanswered;
4. a plan for an organization, and so billing by seat: subscriptions belong to individuals (ADR-0002);
5. email for notifications: DEC-015 blocks every product email.

Each is a question in [Open for the owner](#open-for-the-owner).

## G3 — A pack that makes another better

1. A pack of this round may add lines to a pack of the first, inside its own markers, when it makes that pack better: a reranker for the knowledge base's search, a search source for files. The other pack works as before without it, and neither requires the other.
2. Such lines add and never choose: a parameter with a default on a marked line, a block that reorders a list, an entry in a contribution. Removing the pack deletes them and leaves correct code (ADR-0007).
3. A pack that changes what an earlier pack does (text from a scanned file where there was none) starts only after the adversarial review round of 2026-12-24 is merged, so that it is not built on code about to be corrected.

## G4 — `scholar`

1. Three indexes behind one port: OpenAlex (the default: the widest, free, no account needed to try), Crossref (the registry of DOIs itself) and Semantic Scholar. A setting picks one. Alternative: one provider only. Cost of reversal: delete two adapters.
2. `SCHOLAR_CONTACT_EMAIL`, optional, is the operator's address that OpenAlex and Crossref ask a client to name. It is sent to the provider only, never logged, and listed in the data inventory. Without it the pack works, at the provider's slower service.
3. Citations are written by the pack: BibTeX, RIS, CSL-JSON, and APA 7 as the one style a person reads. No citation processor is added: the thousands of other styles are its work, from the CSL-JSON. Alternative: a dependency on a citation processor.
4. No full text is fetched: the pack gives the address of a free copy when the index names one, and reading it is the `scrape` or `files` pack's work, under their rules.
5. A lookup counts as a search against the same limits.

## G5 — `rerank`

1. Cohere (the default), Voyage and Jina behind one port, and `compatible` for a server of one's own that takes the same request. Alternative considered: a chat model as the reranker; not built, since it is slower and costs more than a cross-encoder for a worse order, and the port takes one if an adopter wants it.
2. Documents are cut to 4,000 characters and counted to at most 100 before a call, so that one call's cost has a ceiling whatever a caller sends.
3. The knowledge base uses the reranker when the pack is there and one is set up (`RERANK_MODE` `sandbox` or `live`), for the first 40 candidates of a search: each search then costs one call. When the reranker is over a limit or down, the search answers in its fused order: a worse order is better than no answer. `RERANK_KNOWLEDGE=false` turns only this off. In `mock`, the default on a developer's machine, and in `disabled` the knowledge base asks no reranker: the mock's order is by shared words and can be worse than the fused one, and a mock shows a feature on that feature's own page, not by changing what another feature answers. Alternatives: fail the search; let the mock reorder (cost of reversal: one condition each).
4. A call that timed out while its answer was read is not sent again: it may have been billed.
5. A call's time limit is not a hard bound: looking up a name, connecting to one address after another (at most 3 s each) and a provider that answers in trickles can pass it. A deadline that always holds needs a thread or a connection of the kernel's own, one decision for every provider adapter (`websearch` and `llm` behave alike); not built.
6. The rule of which host is this machine is written twice in the pack, in the adapter and in the settings, held equal by a test: a settings file may import only the kernel's configuration, and `llm` and `files` keep two copies of a rule of their own for the same reason. Alternative: one file in the kernel; cost: small, and it should take those two packs with it.

## G6 — `nlp`

1. Five operations: summarize, classify, extract, translate, redact. Detecting a language, sentiment and entities are `classify` and `extract` with a recipe in the guide, not operations of their own.
2. Redaction uses patterns with their checksums and no model, so that it can run before a text leaves for a provider (`redact: true` on the other four). It finds what has a form (addresses, numbers); it does not find names, and says so.
3. `extract` takes a list of fields, not a JSON Schema: the pack builds the schema, so its size and depth are bounded, and no validator is added. Code passes a Pydantic model (`extract_as`).
4. No mode and no budget of its own: the `llm` pack's model, limits and usage, under features of its own. One more limit, the calls per user per minute, since one request may be several model calls.

## G7 — `app-search`

1. A module says how its rows are found (`SearchSource`), and the pack asks each source when a person searches. Alternative: an index table kept in step by events; not built, since it can lag and drift, needs a backfill, and repeats row-level security in a second place. Cost of reversal: the sources stay, and an index becomes one more source.
2. Matching is by the words of the title, any script, no stemming, with `ILIKE` and escaped wildcards: right for thousands of rows per owner. The guide says how to add a trigram index. Alternative: full-text search with a language configuration, which splits no Chinese or Thai and needs a language per row.
3. A source that fails, or whose statement runs longer than two seconds, fails alone, and the answer says which.
4. The search box is in the header of every signed-in page, because that is where people look for it.

## G8 — How the round is run

1. Lanes in parallel, one worktree and branch each (`r2-<lane>`), merged into `r2` by the orchestrator after a review by an agent that did not write the code. The implementers and reviewers run on the session's model.
2. The machine is shared with the adversarial review round, so both use the same two limiters for commands that are heavy on the processor or the memory.
3. `r2` is committed locally. `main` is not moved by this round: the review round's result (`adv`) comes first and is the owner's to accept.
4. At most four agents of this round run at once, lanes and reviewers together, each with one test command at a time. On 2026-12-25 at 00:52 the machine ran out of memory under both programs' agents and suites and restarted; the lanes were resumed from where they had stopped, and nothing committed was lost.

## G9 — `feature-flags`

1. The contract (what a module declares, and the port that code asks) is the pack's own file in the kernel, as the assistant's tools and the outgoing webhooks' events are. Without the pack there are no flags, and a line of another module that uses one is marked and goes with the pack. Alternative: the contract in every app, with every flag at its default when the pack is left out, as the notice kinds and the `Notifier` are. Not taken: no module of the template needs a flag, so every app would carry a contract that nothing uses. Cost of reversal: unmark the contract and give it an implementation that answers the defaults.
2. Rules are changed by the operator's command (`python -m app.cli flags`), never over HTTP. Why: a route that changes what every user sees is an administrative surface, and the operator capability is an open decision (DEC-014). Alternative: a page for operators. Cost of reversal: a route and a page on top of the same table.
3. The browser gets only the flags declared `public`, as values for the caller: a key can name a feature that is not announced. Alternative: every flag.
4. A flag is not a permission: `requires_flag` comes after the route's authorization and answers `404`.
5. No provider (PostHog's flags stay off, as they are): a flag is read on every request that asks, and must not depend on a network call. Alternative: a flag provider behind the port; an adopter who has one writes a second implementation of `Flags`.

## G10 — `seo`

1. The pack reads which pages are public from the one list that decides it (`page-access.ts`, FE-15) and adds no list of its own.
2. Only the production deployment may be indexed: every other build disallows everything and marks every page `noindex`. Alternative: leave previews to the platform's own header, which holds only on Vercel.
3. The card's image is made at build time from the app's name, with no font or picture fetched. Alternative: a picture file the adopter replaces.
4. No new setting: the site's address is `APP_BASE_URL`, which every app has and the web build already validates. Alternative: a setting of the pack's own, for a site whose public address is not the app's (a marketing site on another host); an adopter with that case adds it. Not taken: two settings that say the same thing can disagree.
5. It ships no marketing pages. A landing page, a pricing page and legal pages are each product's own words; the pack is what every one of them needs. Such pages, in placeholder words, are the `site` pack's ([ADR-0011](0011-integrations-round.md#g6--the-public-site), G6).

## G11 — `first-steps`

1. A step is done while the thing exists, and the pack stores nothing about steps. Alternative: a record of each step taken, kept in step by events; not built, since it can drift from the rows, needs a backfill for the users who are already there, and would keep a step done for a thing that was deleted. Cost of reversal: a table and handlers beside the same contract.
2. The pack's name is `first-steps`. `onboarding` is in the `resend` pack's files (the sender a new Resend account starts with), so the footprint check could not tell the two apart (G1, item 3); it is an alias.
3. A list, not a wizard: steps that a person takes in any order, on the pages where the work is done. A wizard that a new account must walk through (name the workspace, invite people, pick a plan) depends on each product's sign-up and on Clerk's own screens, and is not built.
4. That a user put the list away is stored on the server, for the user and the context, so that it is away on every device. Alternative: the browser's storage, with no table.
5. A check that fails fails the request, and the card is then absent; a check that the module refuses with a `403` leaves only its step out. For that, each check runs in a transaction of its own, opened by its module, and the read takes no request transaction (it has an admission gate of its own, of the same size): inside one transaction for the whole request, a refused check rolled it back and the request answered `500` (seen in a test). Alternative: a check that fails is left out too, as a search source that fails fails alone (G7, item 3); not taken: a check is one small read through a module's list, so what fails it fails the page's other reads as well.

## G12 — `import-export`

1. A file goes through the module's own use cases, the list for an export and the create for an import, row by row. Authorization, row-level security, validation, events and limits are then the module's, and a row written from a file is the row a request would have written. Alternative: `COPY`, or one statement for all rows: faster, and it would pass by everything a module decides about its rows. The cost: an import of 1,000 rows is 1,000 creates in one transaction, which is why a file is bounded.
2. An import writes every row or none, and is checked first by a route that writes nothing. Alternative: write the rows that are right and report the others; not taken: a person then has a file that is half in, and no way to send the rest without doubling the first half.
3. CSV only, read and written with the standard library, and no dependency. A spreadsheet's own format is a zipped XML document from outside, which is the `files` pack's work under its bounds; every spreadsheet reads and writes CSV.
4. A text cell that a spreadsheet would run as a formula is written with an apostrophe in front (the remedy OWASP names for CSV injection), and an import takes exactly that apostrophe away. The cost is an apostrophe that shows in a spreadsheet before a cell such as `-5 degrees` or `+49 30 …`.
5. The file is UTF-8 with a byte order mark, so that a spreadsheet reads the letters right; an import takes it with and without one. Alternative: no mark, which Excel reads in the machine's older encoding.
6. Two permissions of the pack's own, `rows:export` and `rows:import`, held by every signed-in context, and then the module's: what a caller may list they may export, what they may create they may import. An adopter who wants exports for admins only changes one line.
7. No job in the background: an import and an export are one request each, bounded so that each fits one, and a larger set is sent or fetched in parts. Alternative: a queued job with a notice when it ends; an adopter with files of a hundred thousand rows builds it on the same contract.
8. An import only creates. Updating the rows that are already there needs a key to match them by and a rule for a row that changed meanwhile, which is each module's own decision.
9. The pack's name is `import-export`: `csv` is a format the `files` pack reads, and is in its files (G1, item 3). `csv`, `import` and `export` are aliases.

## G13 — Resources and prompts of the MCP endpoint (`mcp`)

The owner's words name MCP ("mcp, etc."). The `mcp` pack served tools only; it now also serves resources and prompts (AGT-09, AGT-10), as part of that pack and not as one of its own.

1. Both are read-only, with the caller's rights, under the rules of the tools: the same token, scopes, consented organizations, authorization and limits, in read-only transactions, logged by kind and name only. Nothing that changes data, no subscription or change notification, and no argument completion. DEC-016's answer to question 4 ("no new tools") is about tools and stands.
2. A module declares them as it declares tools, on lines marked for the pack (`agent_resources`, `agent_prompts`), and the contract is the pack's own file beside the tools' (`app/kernel/http/agent_resources.py`), so the kernel's core does not grow and removing the pack removes it. A module names a kind and an ID; the pack writes and reads the URIs.
3. What is offered: a project, with its summary prompt; a knowledge base document's text (`rag`); a file's text (`files`). Alternative: more kinds (the assistant's conversations, notifications) and more prompts; an adopter adds them as the how-to says.
4. The URI is `app://{kind}/{id}`, or `app://orgs/{org_id}/{kind}/{id}`. Alternative: the app's address (`https://…/projects/{id}`), which promises a page that does not exist. Cost of reversal: the pattern of one module, and clients that stored a URI.
5. A record that is not there for the caller, whatever the reason, is answered alike, and the URI is not repeated (the protocol's example of the error carries the URI in `data`; a URI of another user's record is theirs to name, not ours to repeat).
6. Documents' and files' texts are a new way out of the app. Their scopes, `knowledge:read` and `file:read`, are not asked for up front and no client holds them until an adopter creates them in Clerk; `project:read` covers a project's resource as it covers `list_projects`. Alternative: ask for them up front (`basic`), so that a first consent covers them. Cost of reversal: one flag each.
7. A list reads at most 12 pages of the modules' lists a request, 20 entries at most, with a cursor that the server checks but does not sign: a cursor can move a list only within what the token may already read. Alternative: a signed cursor, which needs a key.
8. A result is at most 64 KiB, as a tool's: a text is cut and says so, and no request reads further; a document gives its first 100 passages and a file its first 200 parts. Alternative: pages of one resource (`?part=`), which the protocol has no field for; an adopter who needs them adds a tool.

## G14 — More formats in `files`

1. In `files`, not a pack of their own: leaving "EPUB" alone out of an app is no adopter's wish, and a format is a few dozen to a few hundred lines. Alternative: a pack per family. Cost of reversal: manifest entries, markers and a check of each.
2. No older Office (`.doc`, `.xls`, `.ppt`) and no Outlook `.msg`: binary formats that need parsers of their own. Declared as what they are, `POST /files` refuses them (400); sent as `application/octet-stream` (or as `application/vnd.ms-excel`, as Windows calls a `.xls`), they end `unsupported` with `unsupported_type`. Alternative: a converter (LibreOffice) or a library, which is a service or a dependency.
3. No dependency: the standard library only. Alternative: `ebooklib`, `odfpy`, `striprtf` and the like. Cost of reversal: replace a reader.
4. Attachments are named and never read: an attachment is a file of its own. Alternative: read each within the message's bounds, with every reader recursing into every other.
5. An email is read as one only when it is declared `message/rfc822`; the page declares that for `.eml`. Alternative: guess it from header lines, which would take any text that begins with "Subject:" for mail. Cost of reversal: one condition.
6. An EPUB chapter is labelled by its first heading, else by its number; the table of contents (`nav`, NCX) is not read. Alternative: read them, two more formats to parse; LibreOffice's export, which writes titles as paragraphs, gets numbers until then.
7. An ODF manifest's document type without declarations is taken off before it is parsed: TextEdit and OpenOffice.org write one, and nothing it names is loaded. This narrows FILE-06's "XML with a document type is refused" for that one file. Alternative: refuse such files (`unsafe_xml`), which fails TextEdit's ODT files. Cost of reversal: three lines.
8. Text a document hides is read, as a Word file's is (hidden runs); text it deletes (RTF's `\deleted`, ODF's tracked deletions) is not. Alternative: leave hidden text out in every reader.
9. The bounds are fixed numbers in the readers, not settings: 2,000 chapters, sheets and slides; a chain of fallbacks of 32; a package name of 1,000 characters and a manifest of 10,000 items; RTF groups 500 deep; an email of 500 parts, 30 deep, 2,000,000 lines, messages within messages 5 deep, headers of 20,000 characters and 100 different charsets. Alternative: settings, each passed to the child process.
10. A ZIP that holds `vbaProject.bin` is `macros` whatever its `mimetype` entry says, and whether or not it holds Office parts: the entry is the file's own claim, and an added one would let a `.docm` in. Alternative: check Office documents only. Cost of reversal: one condition.
11. A charset that decodes no charset (`unicode_escape`, `raw_unicode_escape`, `punycode`, `idna`) is never used, whether a header or an HTML file's markup names it: it would turn written text into other text. HTML and text files used them before this change. Alternative: keep them for markup. Cost of reversal: one call.

## G15 — `api-keys`

1. A key only reads, and only the routes that say so take one: the two project lists. Alternative: every read route takes a key; not taken, since each route is then a second door that nobody decided to open, and some reads cost money at a provider. A route is added by one argument and one line of the test that holds the list. There is no route that reads one project, and the pack adds none.
2. Reading is held in two places: the permissions of a key are read permissions, and the request runs in read-only transactions, so a route that is declared wrongly cannot write either. A key that may write is a new decision (and a new confirmation, audit and idempotency story), not a setting.
3. A key is the person's, never the organization's: each member makes and revokes their own, and an administrator sees none of another member's (with the `audit` pack, which joined later, they read in the audit log when a member's key was made, revoked, or refused after that, with its ID). Removing a member stops their keys at once or within the membership's bound; adding them back lets the keys work again, as their sessions do, until they are revoked or expire. Alternative: revoke on removal, which needs an event that the identity module does not publish.
4. Every member may make a key of their own for an organization, since it can read no more than they can. Restricting it to administrators is one line of the permission.
5. In production `API_KEYS_ENABLED` needs `CLERK_WEBHOOK_SIGNING_SECRET`: a key does not end by itself as a session does, and `user.deleted` is what marks a deleted user and deletes their keys (without it their keys are only refused, once Clerk is read again).
6. No `Idempotency-Key` on a creation: the stored answer would hold the key's text for a day, and the key is shown once.
7. The list shows the keys that are not revoked, and an expired one for 30 days; a revoked key leaves it and stays in the table and the audit log.
8. The pack's name is `api-keys`; `key` alone is in every provider's variable, so the footprint check reads the plural and the pack's own names.
9. A key is honoured only while Clerk has not barred its owner: before it is, the API reads Clerk's user (banned, deprovisioned, unknown), at most DEC-009's bound old, shared by requests, and refuses with `503` when it cannot read it past that. A ban and a deprovisioning revoke the user's sessions, and a key has no session. A lock, as after failed sign-ins, bars no key: Clerk documents that it stops new sign-ins, not the sessions there are, and anyone who knows a user's sign-in identifier can cause one, which would stop that user's programs (adopted by delegation after the pack's review, 2026-12-25; the alternative, to bar a lock too, is one condition in the Clerk adapter). `user.updated`, handled only while keys are on, only shortens the wait: the database counts these reports, and a read keeps its answer only if the count has not moved since before it asked Clerk, so one under way while the ban happens cannot put the older answer back; and an answer that bars the user is never replaced, while it is fresh, by one that allows them. Neither rests on the order of two instances' clocks. Alternatives: trust the webhooks (a missed delivery would leave a banned user's key working for up to a year), or end a banned user's keys on `user.updated` (the event says too little to rest on, and unbanning would not give them back). Reversal: remove the check, one call in the service.
10. An operator ends every key of one user with `python -m app.cli api-keys revoke --user <id>`, audited with no user as actor, refused on a remote database without `--allow-remote`. An operator page is not built.

## G16 — Reading scans (`ocr`)

The owner's words name "document ingestions, pdf and other formats"; the `files` pack reads the text a file holds, and a scan holds none. Requirements OCR-01 to OCR-06; design §17.

1. A recognizer behind a port of its own (`TextRecognizer`), not the language model given pictures. The `llm` port takes text only, and widening it to pictures and files changes an earlier pack for one use; a model asked to transcribe can also rewrite what it reads. Alternative: pictures on the `llm` port, with a prompt for each page. Cost of reversal: an adapter behind the same port.
2. Automatic, with budgets, not a button: a scan becomes text when it is uploaded, so that it goes into the knowledge base like any file. Cost is bounded before it is made: the first 50 pages of a file, 2 calls at once per instance, 100 pages a day per user and 1,000 for everyone. Alternative: a button for each file. Cost of reversal: a route and a state of the file.
3. No rasterizer and no dependency: the provider takes the PDF itself, and only the pages asked for are read and billed. So a PDF with text on any page is not sent: nothing looks for the pages that are pictures. Alternative: render each page without text to a picture, which needs a library. Cost of reversal: a dependency and a step before the call.
4. A call that timed out while its answer was read, or whose answer was lost or could not be used, is never sent again: the file fails (`processing_failed`). A call is sent again only where the provider surely did not run it. Alternative: try again, at the risk of paying twice. Cost of reversal: one branch.
5. Mistral OCR is the default and the only provider, since it takes a PDF or a picture in one synchronous call: an open question for the owner. Azure Document Intelligence's read model was not built. Its analysis is asynchronous (`202` with an `Operation-Location` to ask until it is done: its reference, read 2026-12-25), so a reading longer than the call's deadline would be paid for and lost (keeping that address for a later run needs storage the pack does not have, and item 4 forbids sending the file again), and it reads no WebP, one of the four kinds of picture the pack takes (its page of limits). An app on Azure writes an adapter behind the port. Cost of reversal: that adapter, and a place to keep an operation's address.
6. A day with too few pages left for a file ends it `unsupported` with a code of the pack's own, `scan_limit` ("upload it again tomorrow"), and its uploader hears of it at once. Alternative: put the file off until the next day. Cost of reversal: one condition.
7. With `OCR_MODE=disabled`, a picture may still be declared and uploaded, and ends `unsupported_type`: what can be declared does not change with a setting. Cost of reversal: one condition in the `files` pack.
8. A page of which the provider found no blocks is left out, where other pages of the same answer have some: Mistral says that a model may write words for a blank page, and such words would be kept and searched as the file's. Alternative: keep every page as it came. Cost of reversal: one condition.
9. No record of a call is kept: a worker stopped during one, or a result that cannot be written, has the file read again, and the provider may bill both calls; the pages of the day bound it. Alternative: a row for each call, which needs a table (the pack has none). Cost of reversal: a migration.
10. `mistral` is the language-model pack's word and this pack's provider. The footprint check now lets a pack name words it shares with another (`SHARED_WORDS` in `scripts/lib/packs.mjs`), in its own files and lines only. Alternative: make `ocr` require `llm`, which has nothing it needs. Cost of reversal: the list and one function of the check.

## G17 — What was looked at and not built

The design's waves name more than this round built. Each was held against the repository; the reason it is not
built is below, and each stays a question for the owner. The integrations round has built items 1, 2 and 6 since:
[ADR-0011](0011-integrations-round.md#g13--two-rounds-at-once), G13, says what each is and is not, and asks the owner.

1. A page for the audit log. The API's database role may insert into the audit log and not read it (migrations
   `20261014000001` and `20261212000100`). A page needs that role to read it: a row-level policy for an
   organization's admins, and a decision about what an admin may see of other members' actions (ADM-01). That
   widens what the running app can do to the database, which is not a feature to adopt by delegation.
2. An operator's console, with impersonation. Any operator capability needs a register entry and approval
   (ADM-02), DEC-014 is open, and a session someone else started is refused by default (ADM-03).
3. Billing by use. Subscriptions belong to individuals (ADR-0002) and the plan-change policy is decided
   (DEC-010); billing by use changes both.
4. Live updates. A push needs a channel between the API's instances: PostgreSQL's `LISTEN` needs a session of
   its own, which the pooled connection the app is deployed with does not give, so it needs a broker or a hosted
   realtime service that the template does not have. No page needs it: they read on demand, and the assistant
   already streams its answer.
5. Several languages. Every text of the web app and every error message of the API would move to catalogues:
   a change to all features at once, not a pack that can be added or removed.
6. The rest of a marketing site. It is a product's own words and pictures; the `seo` pack covers what a public
   page needs to be found and shared.
7. A consent banner. Which consent a product must ask for, and when, depends on its law and its data: each
   adopter's (DEC-004). The analytics code already has the call to make for a person who declines
   (`discardPendingEvents`).
8. A whole site into the knowledge base. The parts exist: `scrape` lists a site's pages and `rag` adds one page
   by its address, so adding many is a loop over the two. Reading them again on a schedule would act with a
   person's rights while they are not there (a removed member, a lowered role), which is a decision about
   delegated rights and not one to adopt.

## Open for the owner

1. Are the packs of the three waves the right ones, and is the first wave first (G1)?
2. Of the five things left out (G2), which do you want? Each reverses or completes a decision of yours.
3. `scholar`: OpenAlex as the default; do you want a contact address sent (G4, item 2)?
4. `rerank`: Cohere as the default, and the knowledge base reranking wherever a reranker is set up, at one call per search (G5, item 3)?
5. The budgets (§15.3): 500 scholarly searches and 2,000 reranker calls per user per day; 5,000 and 20,000 for everyone.
6. Each pack adds a selection to CI's `compose` job, which ADR-0007 keeps whole on every pull request. With this round's packs it grows from 15 selections toward 30. Keep every selection on every pull request, or run a part of them per pull request and all of them nightly?
7. Which providers do you give sandbox keys for first (DEC-006)?
8. `feature-flags`: rules changed by the operator's command only (G9, item 2), or do you want a page for operators, which widens the operator capability (DEC-014)?
9. `seo`: nothing but production indexed (G10, item 2)?
10. `first-steps`: is a list on the dashboard what you mean by onboarding, or do you want a wizard that a new account walks through (G11, item 3)?
11. `import-export`: may every member export what they can list, or only admins (G12, item 6)?
12. `mcp`: should an agent be able to read documents' and files' texts at all, and should their scopes be asked for at the first consent (G13, items 3 and 6)?
13. `api-keys`: which routes should take a key besides the two project lists (G15, item 1), should a key ever write (item 2), should an organization's administrators see and revoke their members' keys (item 3), and should a lock at Clerk, which ends no session, bar a key too (item 9)?
14. `ocr`: every uploaded scan and picture goes to Mistral once reading is on. Is that the provider and the default you want (G16, items 2 and 5), and are 100 pages a day per user and 1,000 for everyone right?
15. Which of the things looked at and not built (G17) do you want? Each needs a decision of yours first, is the adopter's, or changes every feature at once.
