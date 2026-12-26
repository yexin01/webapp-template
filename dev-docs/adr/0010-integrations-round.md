# ADR-0010 — The Integrations Round: More Packs, and a Repository Agents Can Take From

- **Status:** The request is the owner's (2026-12-25). What was built for it, and how, was handed over, so the choices below are **adopted by delegation** and `OPEN` until the owner confirms them (AGENTS.md rule 3; DEC-018 in the specification's register). [Open for the owner](#open-for-the-owner) lists what to confirm.
- **Date:** 2026-12-26
- **Decided by:** The owner asked for the round. Agents chose what to build and its details under the owner's delegation: for each, the most conservative option that still gives a feature that works on the first run, and nothing that a standing decision of the owner excludes.
- **Relates to:**
  - specification §3 (DEC-018), §6 (REPO-15 to REPO-20), §10.10 to §10.16, §13.2 (T-35 to T-43), §21;
  - the plan, [`01-plans/2026-12-26-integrations-round.md`](../01-plans/2026-12-26-integrations-round.md);
  - [ADR-0007](0007-composable-integrations.md), whose packs these are, and [ADR-0009](0009-toolkit-features.md), whose principles they follow (F1 item 4: a feature works on the first run; F3: written for agents that have never seen the repository; F4: plain HTTP behind ports, no framework).
- **Amends:** see each section; a section that changes an earlier requirement or decision says so in its first line.

## Context

On 2026-12-25 the owner wrote (quoted as written):

> "Review this application template with toolkits of any kind pre built and ready to be copied or built together as choosing different modules, and actually improve everything about it. […] Now I want every possible integration and optimization you can do. Especially considering all the integrations and functions any webapp should be able to provide. Search other mcp or toolkits or systems, and take inspiration from them when we can develop them."

> "This repository should be very easy to point to, to any ai coding agent, and it should be easily replicated, downloaded or so on, depending on what they need (which tool or which combo)"

> "After 2 adversarial reviews you can commit and push into main"

The template had been reviewed adversarially the same day ([the record](../evidence/2026-12-25-adversarial-review.md)), so this round adds rather than repairs: what other toolkits ship and this one lacked, and what makes the repository easier to take from.

Rules for reading this record:

- **Labels.** G1 to G12 name the choices; the items under each are numbered, so that each can be confirmed or reversed alone, as in "G3, item 2". The labels are not requirement IDs.
- **Evidence.** All evidence is `mocked` or `local`. No provider was called, and nothing was deployed. A confirmation records a decision, not a verification.
- **What did not change.** The behavior of every earlier integration, the tenancy and authorization rules for a session, and the owner's decisions of §3.

## G1 — What was chosen, and how

1. Two surveys, read on 2026-12-25, chose the work: what SaaS starter kits and backend platforms ship (API keys, a reader for the audit log, feature flags, an operators' console, a public site with what search engines read, containers to host the app oneself), and what makes a repository legible to coding agents and easy to take from (a machine-readable catalogue, a command that takes a feature, skills, a server that answers questions about the toolkit). Most of what the surveys say was read from search results and from the sources' own files on GitHub, not from the vendors' pages; nothing in this record rests on a claim about another product.
2. Every new feature is a pack (REPO-14): an app that leaves it out has no trace of it. None needs a new account, and none adds a dependency unless its section says so.
3. What a standing decision excludes was not built, in any form: [What was not built, on purpose](#what-was-not-built-on-purpose).
4. Two of the packs give operators something new (`flags`, `backoffice`). ADM-02 asks a register entry and approval for any operator capability: DEC-018 is the entry, and both use the operator policy that DEC-014 describes, unchanged.
5. One pack adds a way to authenticate (`api-keys`). AUTH-01 to AUTH-07 are unchanged for sessions; [G2](#g2--api-keys) says what a key is beside them.

## G2 — API keys

Keys that programs send in place of a session token (the `api-keys` pack, KEY-01 to KEY-12). This adds a way to authenticate beside a session; AUTH-01 to AUTH-07 are unchanged for sessions. The guide is [features/api-keys.md](../../docs/features/api-keys.md); threats T-35 and T-36.

1. **The pack is on once kept** (`API_KEYS_ENABLED=true`): a key exists only once a user makes one, and the setting turns every key off at once. Alternative: off until set. Reversal: one default in `settings.py` and `.env.example`.
2. **A key is a user's, for one context** (personal, or one organization), with no role of its own: it acts as its user, narrowed by its scopes. No service accounts, and no key for two organizations. Alternative: keys the organization owns, which outlive their maker. Reversal: a new table and policies, and an authorization model for an actor that is no user.
3. **Format and storage:** `uak_`, 32 random bytes and a CRC-32 in base62; only the SHA-256 is stored (256 random bits need no slow hash). Reversal: the prefix is written in `domain.py`, the two redactions, the bundle scan and `.gitleaks.toml`; changing it makes every existing key unrecognized.
4. **Every route that declares a permission takes a key that names it**, with nothing to write per route: 80 of the 103 operations of the template with every pack when this was written, among them `billing:manage` (a checkout or portal address) and `webhook:manage`. Alternative: each route opts in. Reversal: a flag on `requires` and an edit of each route.
5. **A route with an access kind refuses every key**, `/me` and the notifications among them, except `GET /api/v1/api-keys/current`. The routes that manage keys are such routes, so no key manages keys; `api_key:create` and `api_key:manage_all` are checked by the service and never offered as scopes. Reversal: give a route a permission.
6. **Every member may make a key** for an organization (`api_key:create` for all roles), since a key holds nothing its user lacks. Alternative: administrators only. Reversal: one line in `domain.py`; existing keys keep working until revoked.
7. **The rule sits in authentication** (`admit_key` in `kernel/http/auth.py`, through the kernel's `AccessKeys`), so no route can forget it or order its dependencies around it. Identity implements `AuthDeps` and imports no module.
8. **The document** names a second security scheme, `apiKeyAuth`, on each operation that takes a key, with the scope as its requirement, and adds `401`, `403` and `429` there, only where something issues keys. Alternative: a vendor extension, which generic clients would not read. `pnpm contracts:compat` reports the additions as notices.
9. **No `Idempotency-Key` on creation:** the stored answer would keep the key. A create sent again makes a second key, which its user can revoke.
10. **A session that someone else started cannot make a key** (KEY-09), even where impersonation is allowed: the key would outlive the session. Reversal: remove one check.
11. **One answer for a dead key** (`401`), whether unknown, expired, revoked or turned off; a removed member's key is answered like a non-member's session (`404`); a missing scope or another context is `403` and says which.
12. **The 10 keys of a user and context count expired ones** until they are deleted (30 days) or revoked.
13. **A new key stays on screen when its tab is hidden**, unlike a webhook's signing secret, because it cannot be shown again; leaving the page or "Done" drops it. The `curl` example reads the key with `read -rs`, so that it is not typed into a command the shell records.
14. **The secret-scan rule and its samples are in every app**, not in the pack's marked lines: `.gitleaks.toml` and `scripts/check-secret-scan.mjs` are files the trimming never rewrites, and a rule for a shape no app makes costs nothing. Alternative: let the trimming edit them.
15. **A run of the assistant that a key starts** is offered only the tools that name a permission the key holds; a tool that names an access kind is withheld.

**Questions for the owner:**

- Should some permissions never be a scope (billing, webhooks), or should routes opt in (item 4)?
- A user whom the identity provider locks or bans keeps their keys until they expire: should the Clerk webhook's ban revoke them (not built: the template does not read it)?
- A member who is removed and later added again finds their keys working: should removal delete them?

## G3 — Reading the audit log

Requirements AUD-01 to AUD-08 (specification §10.11); threat T-37. The pack is `audit`.

1. **Two readers, two permissions, both an administrator's in an organization.** `audit_log:read` and `audit_log:export`. A user also reads their own entries of their personal context, those of no organization. A member reads nothing of the organization's log, their own entries in it included.
2. **The database decides too.** The pack's migration grants the request role the `SELECT` and adds its policy (an organization's rows to a user whose membership there is `admin`; a user's own of no organization), and an index for the personal pages. Without the pack the role keeps the insert alone, and the core's tests assume no more.
3. **Who is the internal user ID, and "you"; no name.** The log stores no name and nothing new is stored. Only Clerk holds names: showing them would mean publishing Clerk user IDs or asking Clerk on every page, and deciding who may see the name of a member who left. Whether someone acted for the user is a yes or no (ADM-03); who, is not read.
4. **An export is a `POST` that answers JSON, with the file in `content`.** A `POST` because it writes an entry and spends one of the hour's exports, so it is also counted as a write. JSON because every documented response is JSON and checked against the document: a `text/csv` answer would have needed the contract check and the CORS headers of the core to change. The page makes the download from the content.
5. **An export is bounded twice:** 10,000 entries and 4,000,000 bytes of content, so that the response stays under the platform's 4.5 MB. With long values a part holds fewer than 10,000 entries; the answer says `more`, and the next request goes on from `next_cursor` with the same `since` and `until`.
6. **The order of an export:** the request is validated, the permission evaluated, the hour's limit counted, the membership read again under a lock, the entries read, and the export recorded, the last three in one transaction. A refused export (`403`, `404`) is recorded as `denied` and is not counted; a `429` is not recorded, as for every limit. A `GET` is not recorded, refused or not, as no read of the application is.
7. **A range is `[since, until)`,** the last 31 days when it is not given. Only an `until` that the caller gave bounds the query: the database dates the entries, and its clock may be a little ahead of the application's.
8. **Every string is cleaned** (one line, no hidden or bidirectional characters, at most 1,000 characters) before it is shown or exported, and in CSV what a spreadsheet would run stands behind a `'`, after a `;` too, since some spreadsheets split a line there.
9. **No index for the filters.** A page walks its context's entries newest first; a filter on the action, actor, target type or outcome is applied on the way. In a very large log a rare value reads many rows: stated in `docs/limitations.md`, and an adopter's to index.

For the owner: whether names should stand beside IDs (item 3), and how long the log is kept (DEC-004, unchanged).

## G4 — Feature flags

The `flags` pack and a port in the kernel (FLAG-01 to FLAG-07). It amends nothing: sessions, tenancy and authorization are as before, and a flag grants nothing.

1. **Flags are declared in code and overridden at run time** (`Contribution.flags`). An operator cannot make one up: a flag no code reads would be a switch that does nothing, and a key that code reads is checked at startup and by a test.
2. **The port, the default answers, the two values routes and `useFlag` are core; the store, the rules, the operators' routes and the page are the pack.** So a module asks on the server and in its pages without knowing whether the pack is there. Cost: every app carries two more operations and a hook, which asks nothing until a component calls it. The alternative, everything in the pack, would give a module's page a pack marker or a hook of its own.
3. **One rule per flag, in one row** (everyone, a percentage, users, organizations), so that one read by primary key answers any number of flags. Cost: at most 1,000 targets of each, and a change replaces the whole rule.
4. **Who decides first:** on or off for everyone, then a target, then the percentage, then the default. "Off for everyone" is the switch for an incident: it keeps the rest of the rule.
5. **A percentage is of the organization in an organization's context and of the user in the personal one**: the first eight bytes of SHA-256 of `<key>:<id>`, modulo 100. A test pins the values, because another function would deal every percentage anew.
6. **An evaluation reads as `app_worker`, on a connection of its own**, and the request role has no privilege on the table. A read that fails then leaves no request transaction aborted, and `is_on` works inside a use case's block. Cost: a second connection while a block is open.
7. **Operators are the diagnostics operators** (DEC-014, unchanged), checked before a request's key or fields are validated (a body that is not JSON at all is refused by the framework first, as on every route with a body). No new setting: `DIAGNOSTICS_ENABLED=false` turns the capability off, and rules already stored still apply. Refusals are audited, at most a user's write limit a minute; operators' writes count against that limit.
8. **A change names the revision it replaces, a deletion the one it deletes**, and each is answered `409` when the rule has changed since: without it, a form or a page loaded before an incident would silently turn a feature back on. Cost: an API client reads before it writes, and a deletion takes a query parameter.
9. **Targets are internal IDs that reference nothing**: nothing is looked up, so an answer says nothing about who exists. A deleted user is taken out of every rule; an organization's ID stays.

For the owner: confirm that operators may manage flags (DEC-018, question 2), under the one factor that DEC-014 leaves open.

## G5 — The operators' console

**Amends ADM-01 in two places:** reading the console writes no audit entry (item 6), and the entry of `outbox retry` names no actor and no request ID (item 5). The requirements are BKO-01 to BKO-08 ([specification §10.13](../engineering-implementation-plan.md)); the threat is T-39.

1. **A pack of its own.** `backoffice` (aliases `ops`, `operations`, `admin`): a module, four `GET` routes and the page `/backoffice`. It requires no other pack, has no provider, key or setting, and adds no dependency. *Weighed:* a section of the Integrations page, whose module every app keeps; a pack must be removable. *Reversing:* delete the pack (`pnpm init-template` does).
2. **Who.** The operator policy of DEC-014, unchanged: `404` to everyone else, decided before any input is judged. No setting of its own, so `DIAGNOSTICS_ENABLED` turns the diagnostics and the console on and off together, and `DIAGNOSTICS_OPERATOR_IDS` names the operators of both. *Weighed:* a `BACKOFFICE_ENABLED` setting or a list of its own. *Reversing:* one setting and one condition in the route dependency and in the web's header link.
3. **What a failure is.** The console never shows `app.outbox.last_error`. It shows a class (`handler_failed`, `lease_expired`, `unknown_event_type`, `attempts_exhausted`, `other`), read by matching the dispatcher's own messages whole, and of a list of handlers only the names this release registers for the event's type. Of a job's exception it keeps the class's name and an application error's code, both identifiers, never the message. *Weighed:* showing `last_error` as it is, which this release writes without any such text today, and which an adopter's change could fill with it. *Reversing:* one function and one field.
4. **Counts are capped.** At most 10,000 events of each state are counted, in one statement of four bounded index reads; a state that reaches the cap says so, its total reads "or more", each type's share of it is a lower bound, and a type whose events of it all lie beyond the cap is not listed. The age of the oldest pending event stays exact. Migration `20261226000400` adds `outbox_status_age_idx` for the pending and the dead. *Weighed:* exact counts, which read the whole table on every visit; counters kept by triggers, which cost every write. *Reversing:* a constant; or a counter table and its migration.
5. **Retrying stays on the command line.** `python -m app.cli outbox dead` and `outbox retry` (at most 100 IDs; `--allow-remote` for a database that is not local) are for whoever holds the database. A retried event is pending, due at once, with no attempt made and no last error, and every handler of it runs again. Each is audited as `outbox:retry` (target `outbox_event`) and logged; nobody is signed in there, so the entry has no actor. *Weighed:* a button on the page, which would be a write over HTTP by an operator, needing its own approval under ADM-02. *Reversing:* a route with the same operator check, which would give the entry its actor.
6. **Reading is not audited**, as the report of the Integrations page is not, and a refused caller leaves no entry either. ADM-01 asks a record of each operation of operator tooling; a read changes nothing and shows no tenant's data. *Weighed:* an entry for each read, which grows the audit log with every reload, and the log is kept without limit. *Reversing:* one call in each route.
7. **How each job last ran.** A port of the kernel (`JobRecorder`, `app/kernel/jobs.py`) hears of each run's start and end, over HTTP or from the command line; the pack keeps one row per job in `app.job_outcomes`. A record that cannot be written is logged and the run goes on; a later start is never overwritten by an earlier run that ends late; a run with no end after 15 minutes (the guard's lease) reads as unfinished. *Weighed:* a history of runs, which needs pruning; columns on `app.job_runs`, which is the HTTP guard's lease and knows nothing of the command line. *Reversing:* a table of runs and a job that prunes it; the port stays.
8. **Which migrations were applied.** The ledger stays private to every runtime role. `app.applied_migrations()`, `SECURITY DEFINER` and owned by a new role without login, `app_ledger_reader`, returns its versions and times (the newest 1,000), and only `app_worker` may call it. The restore procedure knows the role and the function. *Weighed:* a grant on the ledger to `app_worker`, simpler and wider. *Reversing:* drop the function and the role; grant the two columns instead.
9. **A deployed bundle cannot tell what is pending.** It holds the API's package and no `supabase/` folder, so the console shows what the database applied and says that the files are not there. *Weighed:* a generated list of versions inside the package, one more generated file to keep in step. *Reversing:* a generator, a drift check and a line in `CheckoutMigrations`.

**For the owner:** (a) confirm that operators may read the console under the policy of DEC-014 (ADM-02, DEC-018); (b) should each read of the console be audited after all (item 6); (c) is an audit entry with no actor acceptable for `outbox retry`, or should the command ask who runs it (item 5); (d) should a deployment also be able to tell which migrations are pending (item 9)?

## G6 — The public site

A pack `site` (aliases `marketing`, `landing`, `seo`): what a visitor sees before signing in, and what search engines and link previews read. No API, table, provider or key; requirements SITE-01 to SITE-10, threat T-40, [the guide](../../docs/features/site.md).

1. **The public pages** are sections on the home page, `/terms`, `/privacy` and a footer that links the two. Their words are placeholders in square brackets about the adopter's product. A legal page says it is a placeholder and not legal advice while any of its text is one.
2. **`check:placeholders` covers all of that text**, the home page's sections and the one-sentence description as well as the legal pages: each would otherwise be published as written. So in an app that keeps the pack, `pnpm verify` fails at that step until the owner writes the text. An owner who wants only the legal pages held deletes two entries of `SITE_PLACEHOLDERS` (`scripts/lib/template.mjs`).
3. **The metadata files of the framework** (`app/robots.ts`, `sitemap.ts`, `manifest.ts`), not files of `public/`: they are built from `APP_BASE_URL`, which a file in `public/` cannot be. They are route handlers underneath, read no request, and are written once by `next build`; the rendering baseline's source check (no `route.*` file, no request-time API) and `pnpm build:check`'s prerender check pass unchanged. **The preview image is a file** (`app/opengraph-image.png`, plain shapes, no words), never drawn by code.
4. **Default deny for search engines, as for page access.** The root layout marks every page `noindex, nofollow`; a public page opts in with `indexedPage(path)`, and the sitemap is `PUBLIC_PAGES` without its sign-in flows. A test loads every page and layout, so a signed-in page added later cannot be listed. No `X-Robots-Tag` header: the pinned headers are unchanged.
5. **`robots.txt` disallows `/api/` only.** A crawler that is kept out of a signed-in page never reads that the page is `noindex`.
6. **The public origin is fixed at build time.** `next.config.ts` passes `APP_BASE_URL`'s origin to the app as `NEXT_PUBLIC_SITE_ORIGIN` (the only new name). Preview and production already require `APP_BASE_URL`; a preview deployment points at the address configured for it, not at its own.
7. **Not built:** a pricing page (prices live in Stripe, and a copy would drift), a blog, translations, `security.txt` (it expires and nothing would renew it), structured data, an installable web app (the manifest says `display: browser`).

**For the owner.** The home page's headline and first sentence are core and unchanged: with or without this pack they describe the template, so an adopter rewrites them by hand, and no check asks them to. Moving them into the placeholder check would mean changing the core home page.

## G7 — Connectors: other systems' tools for the assistant

The assistant uses tools of other systems through the Model Context Protocol (the `connectors` pack, CONN-01 to CONN-10). It extends the kernel's contract for the assistant's tools, which changes how AST-03 and AST-05 are read (§10.15), and adds one line to the chat of the `assistant` pack (item 15).

1. **A tool is offered only if the operator listed it by name and its server declares it read-only.** The list is the control; the declaration, which a server can make falsely, only narrows it. Alternative: every read-only tool of a named server, which lets a tool added later reach the model unseen. Reversing: a form of the setting that names all, and a few lines; the cost is what an operator no longer reads.
2. **Servers are settings, not rows.** Nothing a user types adds one, which keeps to DEC-017. Alternative: a page where a user or an organization adds a server, with addresses from users (so `PublicHttp`), tokens stored encrypted and a consent per tenant. Reversing: a table with row-level security, a page and those rules, a large change.
3. **The revision 2026-07-28, and the handshake of 2025-11-25 and 2025-06-18 for a server that refuses it** (read on 2026-12-26 from the specification's repository). Alternative: the current revision alone, which servers not yet moved to it would refuse, or the older one alone. Reversing: the fallback is one path of the client; removing it removes its tests.
4. **What of the protocol is left out:** no stream opened to listen on, none resumed, no request of a server's answered (no capability is declared), an answer that asks for input is a failure, no authorization flow (a fixed token or none), no redirect, no proxy of the environment. A session that an older server gives lives for one operation and is ended. What the current revision asks is built: an argument that a server marks with `x-mcp-header` is sent as a header too, and a mark the protocol does not allow keeps the tool out. Alternative for each thing left out: build it. The one most likely to be asked for is OAuth, which needs a token store, a consent page and refresh. Reversing: additions to the adapter behind the `ToolServer` port, OAuth apart.
5. **Nothing is kept between operations.** Each run lists the tools, and each call lists them again before it calls. Alternative: listings cached for minutes, faster and cheaper for the server, but the check that a tool is unchanged would be against old data, and the round builds no cache without a record of its own. Reversing: a bounded cache in the service and a rule for when it is dropped.
6. **A tool that changed since it was offered is not called** (its description, its input schema and its read-only declaration are compared). Alternative: call it while it is still declared read-only. Reversing: one comparison.
7. **Names are `remote_<server>_<tool>`; two that would be one are both left out.** No tool of the application begins so. Alternative: number the second, so that which tool a name means would depend on the order a server lists them. Reversing: a few lines.
8. **What a server says of a tool is bounded and checked.** The description is cleaned, cut to 1,000 characters and preceded by a sentence that says whose words it is. A schema with `$ref` or recursion, with alternatives beside its top-level object or an argument name a model's provider may refuse (so that one server's tool cannot make a provider refuse every request; no provider was asked), deeper than 10, over 8,000 characters or 1,000 values, whose smallest argument would hold more than 1,000 items or characters (nested lists multiply their minimums), with characters that hide text, or not of an object keeps the tool out. The mock model, which builds example arguments, now reads a schema that says `true` for any value (the `llm` pack). Alternative: resolve references, with a bound on what they expand to. Reversing: a resolver and its bounds.
9. **The kernel's `ModelTool` takes a JSON schema of its own (`parameters`), says whether its result teaches addresses (`teaches_addresses`), and a module may contribute a source asked at each run (`Contribution.model_tool_sources`).** The assistant's tools as they were are unchanged. Alternative: build a Pydantic model from a server's schema, which loses what it cannot express, or have the assistant know the pack. Reversing: the three fields are unused without the pack and small to remove.
10. **No result of these tools teaches the assistant an address, and none is listed as a source.** The assistant's own tools promise that a result repeats no argument; nobody can promise that for someone else's. Alternative: cut from a result what repeats an argument, which no comparison can do against an encoding, or trust a named server's results, an operator's choice per server. Reversing: one flag, set from a server's configuration.
11. **Bounds:** 10 calls a minute and 200 a day for a user, 4 in flight per instance, 10 s a call, 1,000,000 bytes an answer, 18,000 characters a result, 8,000 bytes of arguments; `connector:use` for every role. The calls run on the thread of the run that makes them, so the pack reserves no request thread and needs no threads of its own. Alternative: no limit of the application, the server's own being left to do it. Reversing: settings.
12. **At most 5 servers and 20 listed tools.** Each tool's description and schema go to the model with every call of every run. Alternative: more, or a choice of tools per conversation. Reversing: two constants, or a page.
13. **`mock` has a built-in server with two tools whose answers are made up** (`office_hours`, `service_status`), in the process, with no socket; neither repeats an argument. Alternative: `disabled` by default, and nothing to see on a first run (ENV-02). Reversing: a default.
14. **The client is written on `httpcore`**, with no dependency added. Alternative: the protocol's Python SDK, a new dependency with an event loop of its own. Reversing: another adapter of the port.
15. **The chat says where a conversation starts that the answers come from an AI model and can be wrong** (the `assistant` pack, its own commit; nothing of `connectors` depends on it). Alternative: a consent step before the first message, or a setting. Reversing: a string and its test.
16. **The footprint check passes an allow-list entry whose files an absent pack owns**, since the removal deletes them: the client of this pack has to say the protocol's name, which is the `mcp` pack's word, in an app without that pack. Alternative: avoid the word in code that speaks the protocol. Reversing: two lines of `check-packs.mjs` and the entries.
17. **A module with no endpoints has no `routes.py`**: the import contract's `routes` layer is optional, and an architecture test holds that a router is made only in `routes.py`. Alternative: an empty `routes.py` in this module. Reversing: add the file and make the layer mandatory again.

**Not verified:** no server outside this machine has been called (DEC-006). The client is written from the specification and tested against servers that the tests play.

## G8 — Containers

A new pack, `docker`: the app without Vercel. DEC-018 is the register entry that ARCH-09 asks for a new component (the scheduler, and the server of the image). Requirements HOST-01 to HOST-08, threat T-43. Nothing about the Vercel build changes, and no setting of the applications is added or relaxed.

1. **A container is a deployment.** The images take `APP_ENV` `preview` or `production` and nothing else. The API refuses `local`, or none, by itself in a bundle like its image; `test`, which it accepts in a bundle because Vercel's variables rule it out there, is refused by the image's start command; the web build refuses both. Alternative: let the stack run in `local` mode, with every integration mocked and no TLS rule. Reversing is small (two lines and their tests), and would ship developer affordances in something that looks like a deployment.
2. **Bases.** Debian trixie slim images of the Python and Node versions CI runs, and the development database image (pgvector 0.8.7 on PostgreSQL 17), each pinned by digest; `uv` and `pnpm` installed from files checked against a hash. Alternative: Alpine (other wheels and native packages than the ones tested) or distroless (no shell for the start guard and the checks). Reversing: the `FROM` lines and their tests.
3. **The API's server** is `uvicorn[standard]`, in a dependency group of its own (`container`, locked in `uv.lock`), at the development version: the Vercel function does not install it. Alternative: a runtime dependency, or gunicorn as a process manager. Reversing: small.
4. **One network namespace** for the API, the web app and the jobs, held by a service that only sleeps. The web app reaches the API at `http://127.0.0.1:8000`, as in development, the API listens nowhere else, and no rule of the web app is changed. Alternative: separate networks with `API_ORIGIN=http://api:8000`, which the web app refuses in production (an `API_ORIGIN` off the loopback address must be `https`). The cost is a failure mode: a restart of the holder alone leaves the others without a network, which their health checks repair by ending them.
5. **Migrations** run in a container that ends, in the database's namespace, connecting on `127.0.0.1`: the migration command's rule for a remote database (`--allow-remote`) is unchanged. Alternative: pass the flag. Reversing: small.
6. **Jobs** are run by a script of the standard library in the API image, which reads the crons of `vercel.json`, held in the image, and calls the routes with `CRON_SECRET`. There is no second copy of the schedule to drift, and no scheduler binary downloaded at build time. A minute that passed while it was not running is not run later, as on Vercel. Alternative: supercronic or ofelia (another pinned download), or `pg_cron` (not in the image, and it would call HTTP from the database). Reversing: small.
7. **No default secret.** The compose file requires the database passwords, `CRON_SECRET` and the Clerk keys; a missing one stops the start and names it. Alternative: generate them on the first start into a volume. Reversing: moderate (a step, a volume, how the operator reads them).
8. **One published port**, the web app's, on `127.0.0.1`; TLS and the proxy are the operator's. Alternative: ship a proxy with automatic certificates, which needs a domain and the certificate authority. Reversing: one service.
9. **The web image runs `next start`** with the production dependencies, not Next.js's standalone output, so `next.config.ts` and the Vercel build stay as their tests pin them. The image is about 1.2 GB. Alternative: the standalone output behind a variable of the build; the smaller size was not measured.
10. **A proxy and a company certificate authority** reach the build only when the environment sets them (`HTTP_PROXY` and the like, `DOCKER_BUILD_CA_FILE`, `DOCKER_BUILD_NETWORK`), the bundle as a build secret. Alternative: none for companies behind a proxy. No layer, setting or history of an image keeps any of them, which `pnpm test:docker` checks.
11. **Proof and upkeep:** `pnpm test:docker`, a CI job `docker`, and Dependabot entries for the base images. Alternative: build the images only on release. Reversing: the job.

## G9 — The catalogue, `pack:take` and the toolkit's MCP server

*(The `agent-kit` lane fills this section.)*

## G10 — Skills, entry files and a dev container

*(The `agent-entry` lane fills this section.)*

## G11 — The dependency refresh

*(The `deps` lane fills this section.)*

## G12 — Optimizations that a measurement justified

Nothing that a user or a client of the API sees changed: the generated contract is the same, byte for byte. No cache and no new dependency. How each number was taken is in [the evidence record](../evidence/2026-12-26-integrations-round.md#optimizations-that-a-measurement-justified). The machine was shared and loaded, so counts are the firm numbers and a time is the least of 25 fresh processes, with the median beside it (`local`). A platform's cold start was not measured (`NOT VERIFIED`).

Items 1 to 3 together, from the start of the process to its first answer to a route that is matched last: the start went from 844 ms to 636 ms (median 966 to 744), that answer from 110 ms to 65 ms (median 132 to 76), and the modules loaded at the start from 1,497 to 1,112.

1. **`svix` is imported at the first Clerk webhook delivery, not at the start.** `import svix.webhooks` runs the package's `__init__`, which imports its whole API client, and the template uses only the signature check, on one route. Measured: 342 of the 1,497 modules of a start, and about 140 ms of it (844 to 704 ms). The alternative, a signature check of our own, would replace the provider's library where a mistake accepts a forged event. Cost: the first delivery an instance receives pays that import, once. Reversing: two imports moved back to the top of `clerk.py`, and one test.
2. **The PostHog SDK is imported where its client is built.** The client is built only while analytics is on, yet the module imported the SDK for every app. Measured, with analytics off (the default): 43 modules. The time it saves is within the noise of this machine (704 to 690 ms). With analytics on, the SDK loads at the start as before. Reversing: one import.
3. **`errors()` names the `Problem` schema instead of giving FastAPI a model for each status.** For every status a route declares with a model, FastAPI builds a response field, once when the route is declared and again at the first request that walks past it. An error's field only describes it in the document: a problem is raised, and the exception handlers render it. Measured: 567 response fields built at the start became 87, and the same again at the first request; the start went from 690 to 636 ms (median 795 to 744) and the first answer from 116 to 65 ms (median 125 to 76). The document's hook now adds the schema (`_document_problem_schema`, `app/kernel/http/app.py`). The alternative, keeping the model and sharing the built field between routes, would reach into FastAPI's internals. Cost: a route that declares `{"model": Problem}` by hand builds the field again, which a test refuses. Reversing: `errors()` gives `model` again, and the hook and its test go.

Measured, and left alone:

- **`sentry_sdk` at the start:** about 40 ms of an import profile, of which about 20 ms is a library that the Stripe SDK loads anyway. Only an app with error reporting off would gain, and the adapter's seven uses of it sit where reports are scrubbed.
- **`stripe` at the start:** 15 to 30 ms. A production app has billing on.
- **FastAPI builds every route twice**, the second time at the first request (about 65 ms after item 3). Avoiding it would rely on FastAPI's internals, or change how every module declares its routes.
- **Queries of a request.** `/me` takes 4 round trips to the database, a list 6 to 8. Nothing on the way to an answer is read twice. The tenant context is set as each thing becomes known (the user, then the organization), up to three statements: changing it would touch row-level security for one round trip.
- **The web app's first load.** Every page loads 6 shared files (138 kB gzipped), a panel page 233 to 249 kB in all. A boundary's `catchError` from `next/error` brings Next's error page of the Pages Router along: 1.8 kB gzipped, about 0.7 % of a first load, on the pages with a boundary. The only other import is a path inside Next, which an upgrade may move.
- **The web suite in a browser-like environment.** A file's `jsdom` costs about half a second. Seven files that need none took 5.8 s with it and 2.3 s without, one after another: about 2 s of the suite's wall time on two workers, for a line in each file that the next such file would have to remember.
- **The API tests' cleanup.** After each of the 2,260 tests that use the database, one `TRUNCATE` of every table takes 26 ms; a `DELETE` from each, with triggers off, 2.5 to 4 ms, about a minute of work less across the suite's workers. Not taken: it needs a superuser, which Supabase's image does not give the tests, so two ways to clean; and deleted rows stay in the files until a vacuum, under the tests that read query plans.
- **`pnpm verify`'s overlap:** `next build` checks the types (10 s) that `web-types` has checked. The steps mirror CI's jobs.

## What was not built, on purpose

- **Account deletion and data export, an analytics consent banner.** Adopter-owned by DEC-004 and [limitations](../../docs/limitations.md#what-the-template-deliberately-does-not-do). The surveys list both as common.
- **An organization plan, seats, billing by use.** DEC-002 makes a subscription an individual's.
- **Email the product sends** (a digest, a notice by email, a waiting list that confirms an address). DEC-015 blocks any product email.
- **Tools that change something**, for the assistant or over MCP, with or without a confirmation. DEC-016 and DEC-017 keep them proposals.
- **Translations of the interface.** Every page and every test of the web app would change, and a static page cannot know the reader's language without a route per language: an architectural decision, proposed below.
- **A blog, a change log, an onboarding checklist, web push, a command palette.** Content or product choices of each adopter, or rare among the toolkits surveyed.

## Open for the owner

1. **Confirm or reverse each of G2 to G12**, item by item.
2. **The operator capabilities of G4 and G5** (ADM-02): confirm that operators may manage flags and read the console, under the policy of DEC-014.
3. **A second way to authenticate** (G2): confirm that the template ships API keys, on by default once the pack is kept.
4. **What was not built**: translations, account deletion and export, a consent banner, an organization plan, product email and tools that change something each need a decision of the owner before any work.
5. The questions the lanes raised are listed in their sections.
