# ADR-0006 — The Owner's Answers of 2026-12-16, and the Details Adopted by Delegation in Building Them

- **Status:** Answered by the owner on 2026-12-16. Each section's answer is the owner's: a question answered, or a proposal decided. The details of how each answer was built are listed in each section under **Adopted by delegation**. They stay `OPEN` until the owner confirms them (AGENTS.md rule 3). [Open for the owner](#open-for-the-owner) lists what to confirm and the questions the work raised.
- **Date:** 2026-12-16
- **Decided by:** The owner gave the answers on 2026-12-16. Agents filled in the details the answers left open, under the owner's delegation: for each, the most conservative option that fits the answer. A choice that would change behavior beyond an answer was not built; it is a question under [Open for the owner](#open-for-the-owner).
- **Relates to:**
  - specification §3 (DEC-001, DEC-004, DEC-006, DEC-016) and §23;
  - [ADR-0004](0004-cycle-1-adopted-decisions.md) and [ADR-0005](0005-improvement-round-adopted-decisions.md);
  - [`evidence/2026-12-12-owner-decisions-round.md`](../evidence/2026-12-12-owner-decisions-round.md#left-for-the-owner) ("Left for the owner": the questions this record answers);
  - [`evidence/2026-12-16-owner-answers-round.md`](../evidence/2026-12-16-owner-answers-round.md) (what was built, and its checks).
- **Amends:** these records, by pointer lines in each file:
  - ADR-0003 (the `prune-expired` job);
  - ADR-0004 §3, §18, §25 and §28 (facts that changed);
  - ADR-0005 §1, §16, §22, §23 and the proposals it left open.

  The decisions of ADR-0001 to ADR-0005 stand.

## Context

On 2026-12-12 the owner confirmed ADR-0005, and agents built the owner's answers to it. That work left open:

- 21 questions, item 5 of "Left for the owner" in [the record of 2026-12-12](../evidence/2026-12-12-owner-decisions-round.md#left-for-the-owner);
- the proposals that the review list of 2026-12-12 still held.

On 2026-12-16 the owner settled them:

- answered every question by accepting the recommended answer;
- chose ten proposals to build now and six to keep as proposals;
- said who applies the GitHub settings;
- confirmed that `users_memberships_reconcile_idx` is dropped in the next release;
- had the web lint guards' wiring applied.

For each answer, this record holds what was built or what stands, and the details the answer left open.

Rules for reading it:

- **Labels.** The labels are this record's own:
  - Q1 to Q21 number the questions in the order of item 5 of the 2026-12-12 record.
  - T1 to T4, B1, B2 and S1 to S4 name the proposals the owner decided to build.
  - P-6 names the GitHub settings.

  The labels are not requirement IDs. S1 to S4 are not the steps of the Clerk setup in [setup.md](../../docs/setup.md). Other documents name the answers in words and cite the specification's requirements.
- **Kinds.** Each answer is one of three kinds:
  - **keep**: the answer is recorded and nothing changes. It reads "answered by the owner on 2026-12-16".
  - **docs**: documentation only. It also reads "answered by the owner on 2026-12-16".
  - **build**: it reads "decided by the owner on 2026-12-16".
- **Sections.** Each section gives:
  - the context;
  - the answer;
  - what was built, or what stands. The [record](../evidence/2026-12-16-owner-answers-round.md#what-changed-by-answer) lists the files and checks;
  - the details adopted by delegation. They are numbered so that each can be confirmed or reversed alone, as in "B1, item 7". Reversing one is a normal change: the section names the code that carries it.
- **Evidence.** All evidence is `mocked` or `local`. No provider was contacted, nothing was pushed or deployed, and nothing on GitHub changed. What a section calls NOT VERIFIED stays so. A confirmation records a decision, not a verification.
- **What did not change.**
  - DEC-001, DEC-006, DEC-013, DEC-014 and DEC-015 stay `OPEN`.
  - ADR-0004's sections stay adopted by delegation and `OPEN`. This round added dated pointer lines only.
  - DEC-016 stays `RESOLVED`.
  - The round's only billing behavior change is B1's, which the owner approved (§17 rule 5).

## Q1 — A JWT template's token stays refused (keep)

- **Context.** The API accepts only the session category (AUTH-01), as `@clerk/backend` 3.28's session path does. So a token minted from a Clerk JWT template is refused, like any token that is not a session token.
- **Answer.** Answered by the owner on 2026-12-16: confirmed.
- **What stands.**
  - AUTH-01 as amended on 2026-12-12. [integrations.md](../../docs/integrations.md#clerk) says so under the session tokens.
  - Nothing changed.
  - That real session tokens carry the `cat` header is NOT VERIFIED until a sign-in against a Clerk development instance (DEC-006).
- **Adopted by delegation.** None.

## Q2 — The access-token lifetime ceiling stays a setting (keep)

- **Context.** `MCP_ACCESS_TOKEN_MAX_LIFETIME_SECONDS` (2026-12-12) bounds `exp` minus `iat` of an agent's access token. Its range is 60 to 86400 seconds, and the default of 86400 leaves no margin over the day that Clerk documents. The question was whether to keep it a setting, make it a constant, or allow more than a day.
- **Answer.** Answered by the owner on 2026-12-16: it stays a setting, 60 to 86400, default 86400.
- **What stands.**
  - AGT-03.
  - The comment in `apps/api/app/modules/mcp/settings.py` now also says that a deleted user is refused once `user.deleted` is processed ([B1](#b1--a-deleted-users-remaining-tokens-are-refused-build)).
- **Adopted by delegation.** None.

## Q3 — A token that expires at or before its issue time is refused (build)

- **Context.** Neither verifier compared `exp` with `iat`.
- **Answer.** Decided by the owner on 2026-12-16. Both verifiers refuse a token whose `exp` is at or before its `iat`: the session verifier (`apps/api/app/modules/identity/adapters/clerk.py`) and the access-token verifier (`clerk_access_tokens.py` beside it).
- **Built** ([record](../evidence/2026-12-16-owner-answers-round.md#what-changed-by-answer)).
  - The refusal is the invalid token's `401` (AUTH-03). Its cause is `lifetime_not_positive`, logged on `clerk_token_refused` or `clerk_access_token_refused`.
  - Specification: AUTH-01, AGT-03, AGT-08.
  - Tests: `apps/api/tests/unit/test_clerk_verifier.py` and `test_clerk_access_tokens.py`.
- **Adopted by delegation** (`OPEN`):
  1. There is one cause for the order (`lifetime_not_positive`) and one for every type failure of [Q4](#q4--time-claims-must-be-json-numbers-build) (`time_claim_malformed`). The order is compared on the values as written, fractions included.
  2. Timers:
     - The session verifier's two new causes share `clerk_token_refused`'s once-a-minute timer.
     - The access verifier's two new causes get a timer each, as its other causes do.
  3. The order check comes after `azp` (session tokens) or the audience (access tokens), and before the class check or the lifetime ceiling.
     - The placement decides only which cause is logged for a token that breaks two rules: every order refuses such a token.
     - A test per verifier pins it.

## Q4 — Time claims must be JSON numbers (build)

- **Context.** PyJWT accepts numeric strings for `exp`, `iat` and `nbf`.
- **Answer.** Decided by the owner on 2026-12-16.
  - Both verifiers require `exp`, `iat` and `nbf` (where present) to be JSON numbers: integers or floats, never booleans or strings.
  - A token that breaks this is refused through the existing refusal path, with a named cause.
- **Built** ([record](../evidence/2026-12-16-owner-answers-round.md#what-changed-by-answer)).
  - The cause is `time_claim_malformed`. The response is the same `401`.
  - Specification: AUTH-01, AGT-03, AGT-08.
  - Code and tests: as in [Q3](#q3--a-token-that-expires-at-or-before-its-issue-time-is-refused-build). The shared decoder is `_StrictTimesJWT` in `clerk.py`.
- **Adopted by delegation** (`OPEN`):
  1. The type check runs in `_decode_payload`, the step that PyJWT documents for subclasses. That step runs after the signature and before any claim check, so a token signed with another key leaves no log line.
  2. These claims are malformed (`time_claim_malformed`):
     - a null time claim. It is not treated as missing.
     - a float that is not finite: NaN and the infinities.
  3. The cause names and timers are those of Q3, items 1 and 2.

## Q5 — The doctor names an event type that no outbox insert policy allows (build)

- **Context.** A module generated before migration `20261212000100` must add its own outbox insert policy first: this was a documented release-note step. The question was whether to grant such policies automatically, by the table's shape.
- **Answer.** Decided by the owner on 2026-12-16.
  - Keep the documented step. There are no automatic grants.
  - Add a check that names the gap before or at deploy. The operator's doctor command reports every outbox event type that a module records in requests and that no `app_api` outbox insert policy allows, with the fix. It reuses the comparison that `apps/api/tests/integration/test_rls.py` makes.
- **Built** ([record](../evidence/2026-12-16-owner-answers-round.md#what-changed-by-answer)).
  - `pnpm check:setup` checks the outbox insert policies after the integration checks, with the code in `apps/api/app/doctor.py` and `refused_outbox_event_types` in `apps/api/app/kernel/infrastructure/store.py`.
  - The `setup` line of `pnpm verify:sandbox` carries the check's outcome.
  - Documentation:
    - [operations.md](../../docs/operations.md#integration-diagnostics), and the release note of [migration `20261212000100`](../../docs/operations.md#migration-20261212000100-narrower-runtime-privileges);
    - [setup.md](../../docs/setup.md), step 6;
    - [integrations.md](../../docs/integrations.md#pnpm-checksetup).
  - Tests: `apps/api/tests/integration/test_outbox_policy_check.py`, `apps/api/tests/unit/test_doctor.py`, `test_rls.py` and `scripts/tests/verify-sandbox.test.mjs`.
- **Adopted by delegation** (`OPEN`):
  1. **The probe.** The check makes rolled-back inserts as `app_api` in the command line's synthetic personal context. It does not read `pg_policies`, which would mean parsing policy expressions. A type that a policy allows only in an organization context is reported as a gap, with a printed note to keep such a policy.
  2. **The worker's list.** `WORKER_EVENT_TYPES`, the types only system work records, moved from `test_rls.py` to `apps/api/app/doctor.py`.
  3. **The printed fix.** It is the module template's policy for each module (`<module>_outbox_api_insert`), then notes on:
     - where to number the migration, on a database that has applied `20261212000100` and on one that has not;
     - `ALTER POLICY`;
     - `WORKER_EVENT_TYPES`;
     - the organization-only case.

     The check is skipped while the database check fails. A gap exits 1 and adds the "Fix the FAIL lines above" step. The evidence block is unchanged.
  4. **The undeclared type.** The check also asks about `doctor__undeclared.event`, a type no module can declare. A database whose policies allow that type is reported `SKIPPED` ("cannot tell"), not `PASS` and not `FAIL`. This happens before `20261212000100` is applied, or where a policy lists no types.
  5. **Errors the check tells apart.**
     - A missing `INSERT` privilege on `app.outbox`, as distinct from a policy's refusal, is detected by an insert of no row. It is a `FAIL` that names the grant.
     - An import failure while finding the event types is a `FAIL` that names only the kind of error, and the rest of the report still prints.
  6. **The `pnpm verify:sandbox` line.** The `setup` line carries the check's outcome after the integrations' tally.

## Q6 — An outbox payload is not bound to the caller; subscribers re-read (docs)

- **Context.** An event that a request records carries a payload the request wrote. Binding it to the caller needs envelope columns and a rollout over two releases.
- **Answer.** Answered by the owner on 2026-12-16: not now.
  - [architecture.md](../../docs/architecture.md#domain-events-and-the-outbox) gains the rule ("What a subscriber trusts"). A subscriber of an event that a request recorded re-reads what it acts on, scoped to the event's organization, and never trusts identity fields in the payload.
  - The binding stays a proposal, listed in [limitations.md](../../docs/limitations.md#follow-ups-in-the-code).
- **Adopted by delegation.** None.

## Q7 — The worker-only login role comes with the worker's own deployment (keep)

- **Context.** The request role and the worker role share one login (`app_login`). The question was when the second, worker-only login role comes.
- **Answer.** Answered by the owner on 2026-12-16: when the worker gets a deployment of its own, after DEC-001's platform verification.
- **What stands.**
  - Until then, the event allowlist and the audit binding of migration `20261212000100` hold for the request role.
  - DB-11's residual risk stands.
  - Documented in [limitations.md](../../docs/limitations.md#follow-ups-in-the-code) and [integrations.md](../../docs/integrations.md#supabase-and-postgresql).
- **Adopted by delegation.** None.

## Q8 — The last-resort `500` carries the CORS headers (build)

- **Context.** Since 2026-12-12 the `413` carries the CORS headers, but the `500` for an unhandled exception did not. A browser could not read that `500` as the problem document.
- **Answer.** Decided by the owner on 2026-12-16.
  - The last-resort `500` carries the CORS headers for an allowed Origin, as the `413` does. It is still the problem document.
  - Tests cover an allowed and a disallowed Origin.
- **Built** ([record](../evidence/2026-12-16-owner-answers-round.md#what-changed-by-answer)).
  - `UnhandledExceptionMiddleware` in `apps/api/app/kernel/http/middleware.py`, added in `app.py`.
  - Specification: API-02 and API-04.
  - Tests: `apps/api/tests/unit/test_app_factory.py`, `apps/api/tests/integration/test_transport_security.py`.
- **Adopted by delegation** (`OPEN`):
  1. **Placement.** The conversion moved into a middleware directly inside CORS. `RequestContextMiddleware` keeps a last-resort conversion, without CORS headers, for an exception that CORS itself raises.
  2. **Logging.** Each failure leaves one log record.

## Q9 — Problem titles from a fixed table of reason phrases (build)

- **Context.** Problem titles other than the `413`'s followed Python's status phrases, so the `422`'s title changes on Python 3.13.
- **Answer.** Decided by the owner on 2026-12-16.
  - Titles come from a fixed table of RFC 9110 reason phrases, independent of the Python version: `422` "Unprocessable Content", `413` "Content Too Large", and every other status the API sends.
  - Tests pin each title.
- **Built** ([record](../evidence/2026-12-16-owner-answers-round.md#what-changed-by-answer)).
  - `REASON_PHRASES` in `apps/api/app/kernel/http/problem.py`.
  - Specification: API-02.
  - Test: `apps/api/tests/unit/test_problem_titles.py`.
- **Adopted by delegation** (`OPEN`):
  1. **The table.** It holds RFC 9110's phrase for every 4xx and 5xx that RFC 9110 defines, except 418, which is reserved (§15.5.19). It also holds the other 4xx that a standard defines:
     - RFC 6585's 428, 429 and 431;
     - RFC 4918's 423 and 424;
     - RFC 8470's 425;
     - RFC 7725's 451.

     So every status a module's `DomainError` may declare has its phrase, with no kernel edit.
  2. **A status outside the table.** A 4xx or 5xx keeps its status and is titled with RFC 9110's name of its class, "Client Error" or "Server Error". Python's phrase is never used. This keeps what `tests/unit/test_error_codes.py` pins: a framework `418` stays a `418` problem with `HTTP_ERROR`. Consequences:
     - A `DomainError` with a status Python does not know (499, which API-07 allows) is answered with its status. Before, it failed as the `500` problem. `test_problem_titles.py` still fails any application class whose status the table lacks.
     - A framework `HTTPException` with a status that is not an error (302) ends as the `500` problem. Before, it was a `302` problem titled "Found".
     - A framework `HTTPException` with a status Python does not know (499, 599) gets its status, with its class's name as title and detail. Before, it was the `500` problem.
  3. **One source of titles.** `problem(title=...)` is removed. Its only caller was the `413`.
  4. **The framework's `404` and `405`.** Their detail still comes from `HTTPStatus.description`, which is identical on Python 3.12 and 3.13. Only the title's source changed.

## Q10 — `Container.close` runs every closer (build)

- **Context.** `Container.close()` stopped at the first closer that failed.
- **Answer.** Decided by the owner on 2026-12-16. `Container.close()` runs every closer even when one fails, logs each failure (an event added to the catalogue), and raises after all have run.
- **Built** ([record](../evidence/2026-12-16-owner-answers-round.md#what-changed-by-answer)).
  - `_Closing` in `apps/api/app/bootstrap.py`.
  - Specification: ARCH-18.
  - The event is `container_close_failed`, listed in the [catalogue](../../docs/operations.md#log-events).
  - Test: `apps/api/tests/unit/test_composition_contributions.py`.
- **Adopted by delegation** (`OPEN`):
  1. **What it raises.** Once every closer has run, `Container.close` raises the first error itself, with a note that names the later failures. It does not raise an `ExceptionGroup`. Reasons:
     - The caller gets the failing closer's own error, of the type it was before. Today's callers are the command line's and the doctor's `finally` blocks and the API's lifespan, and none of them catches it.
     - Each failure is already logged as its own event.
     - The database's own close follows the same rule, so a pool's error arrives as itself, not as a group nested in a group.
  2. **The event.** `container_close_failed` is a WARNING on logger `bootstrap`, with the fields `closer` and `error_type`, like `startup_close_failed`. `Container.close` keeps its existing order; only its failure handling changed.
  3. **Pools.** `Database.close` logs each pool that fails to close as `database_pool_close_failed`: a WARNING on logger `kernel.infrastructure.db`, with the fields `role` and `error_type`. This comes on top of the closer's own line, so a failed startup's cleanup, which raises nothing, still leaves a line for each pool. This item is shared with Q11.

## Q11 — A failed startup also closes the database pools, newest first (build)

- **Context.** On 2026-12-12 a builder that fails before the container exists closes what the builders before it opened. That cleanup did not cover what the database pools opened.
- **Answer.** Decided by the owner on 2026-12-16. The cleanup after a failed builder also closes what the database pools opened, newest first.
- **Built** ([record](../evidence/2026-12-16-owner-answers-round.md#what-changed-by-answer)).
  - The code is in `apps/api/app/bootstrap.py` and `Database.close` in `apps/api/app/kernel/infrastructure/db.py`.
  - Specification: ARCH-18.
  - Test: `apps/api/tests/unit/test_composition_contributions.py`.
- **Adopted by delegation** (`OPEN`):
  1. **When cleanup begins.** It begins as soon as the database exists. So a failure while the kernel is built also closes the analytics client and the database. The kernel is the error reporter, the outbox and the kernel's jobs.
  2. **The order.** It is the reverse of opening throughout:
     - the modules, the last built first;
     - then the analytics client;
     - then the kernel's closers, the last registered first;
     - then the database's pools, newest first.

     Each pool closes even when closing another raised.
  3. **After the container exists.** When composition fails at that point, the container's closers all run and a failure is logged as `startup_close_failed`. Composition's own error propagates. Before, a closer's error replaced it. This follows the owner's rule for builders of 2026-12-12 (ARCH-18).
  4. See Q10, item 3 (`database_pool_close_failed`).

## Q12 — GitHub's verdict on a code owner's login (docs)

- **Context.** An Enterprise Managed User's login in `.github/CODEOWNERS` is not verified here: `pnpm init-template` checks only an owner's form.
- **Answer.** Answered by the owner on 2026-12-16. GitHub checks the login. The documentation says how to see GitHub's verdict: the file's error view on GitHub, or GitHub's CODEOWNERS errors API. Nothing runs against GitHub.
- **What stands.** [setup.md](../../docs/setup.md#steps) (the `--code-owners` paragraph) and [limitations.md](../../docs/limitations.md) say so.
- **Adopted by delegation.** None.

## Q13 — `unmatched` keeps the transaction source `custom` (keep)

- **Context.** A request that no route matched reaches Sentry as the transaction `unmatched`. The question was whether its source should be `custom` or `url`.
- **Answer.** Answered by the owner on 2026-12-16: `custom`.
- **What stands.** OBS-02. Nothing changed. The web server's `unmatched` ([Q17](#q17--the-web-server-names-a-request-no-route-matched-unmatched-build)) uses the same source.
- **Adopted by delegation.** None.

## Q14 — A frame's `filename` is rewritten like its `abs_path` (build)

- **Context.** Since 2026-12-12, each frame's `abs_path` is sent relative to the repository. A frame's `filename` could still carry an absolute path or a home folder.
- **Answer.** Decided by the owner on 2026-12-16. A frame's `filename` gets the same rewrite as its `abs_path` when it is absolute or names a home folder. This applies to the API and the web server.
- **Built** ([record](../evidence/2026-12-16-owner-answers-round.md#what-changed-by-answer)).
  - The API's `before_send` in `apps/api/app/kernel/infrastructure/observability.py`.
  - The web server's event processor in `apps/web/src/sentry.frames.ts`.
  - Specification: OBS-02 and OBS-08.
  - Tests: `apps/api/tests/unit/test_sentry_frame_paths.py`, `apps/web/src/sentry.frames.test.ts` and `sentry-canary.test.ts`.
- **Adopted by delegation** (`OPEN`):
  1. **The API's home-folder rule.** It covers:
     - the conventional home roots (`/home/<account>/`, `/Users/<account>/`, `/root/`);
     - the running account's own home folder (`Path.home()`).

     It leaves a module's own package path alone.
  2. **The web server's rule.** It uses the conventional roots only: its configuration also runs in the edge runtime, which has no `os.homedir`.
  3. **A `filename` that is `abs_path` without its leading separator.** The Python SDK makes one when a module's package was imported from elsewhere. The API compares the two normalized and rewrites such a `filename` as an absolute one, outside home folders too.

## Q15 — The deployed API's frame paths start with `apps/api/` (build)

- **Context.** A deployed API's frame paths were relative to the function's root (`app/kernel/...`), and a checkout's to the repository. So the two needed separate Sentry code mappings.
- **Answer.** Decided by the owner on 2026-12-16. The deployed API's frame paths start with `apps/api/`, so one code mapping serves a checkout and a deployment.
- **Built** ([record](../evidence/2026-12-16-owner-answers-round.md#what-changed-by-answer)).
  - `apps/api/app/kernel/infrastructure/observability.py`.
  - Specification: OBS-02.
  - Test: `apps/api/tests/unit/test_sentry_frame_paths.py`.
  - How Sentry maps and groups these paths is NOT VERIFIED without a deployment.
- **Adopted by delegation** (`OPEN`):
  1. The prefix `apps/api/` is the API's folder in the repository, which is the root of its Vercel service (`services.api.root`). It applies to everything under the bundle's root, `_vendor/` included.

## Q16 — A frame outside the repository and every package folder keeps its file's name only (keep)

- **Context.** Neither the repository nor a package folder (`site-packages`, `dist-packages`, `node_modules`) contains such a frame. So it is sent with its file's name only, with no folder.
- **Answer.** Answered by the owner on 2026-12-16: acceptable as it is.
- **What stands.** OBS-02 as of 2026-12-12. Nothing changed.
- **Adopted by delegation.** None.

## Q17 — The web server names a request no route matched `unmatched` (build)

- **Context.** Since 2026-12-12 the API sends a request that no route matched as `unmatched`, with an origin-only URL. The web server still sent the raw path.
- **Answer.** Decided by the owner on 2026-12-16. The web server names such a request `unmatched`, with an origin-only URL, as the API does.
- **Built** ([record](../evidence/2026-12-16-owner-answers-round.md#what-changed-by-answer)).
  - The code is in `apps/web/src/sentry.unmatched.ts`, registered in `apps/web/src/sentry.server.config.ts`.
  - Specification: OBS-02, and OBS-08's canaries.
  - Tests: `apps/web/src/sentry.unmatched.test.ts`, `sentry-canary.test.ts` and `sentry-config.test.ts`.
  - Sentry's display of these names is NOT VERIFIED without a deployment.
- **Adopted by delegation** (`OPEN`):
  1. **What "no route matched" means on the web server.** Next.js answered with its not-found page (route `/_not-found` or `/404`, or their `/page` and `/route` forms), whether the proxy passed the request on or its matcher skipped it. Since 2026-12-27 also a request it answered with `/_error`, its page for one it cannot read (a path with a broken `%` escape, `OPTIONS *<anything>`), which the SDK names after the path. A request that the proxy answered itself (`middleware <METHOD>`) is not `unmatched`, because routing never ran for it.
  2. **Child spans.** Next.js's request-level child spans (`BaseServer.handleRequest`, `Middleware.execute`) lose the request's URL and path attributes, whether a route matched or not. When they end, whether a route matched is not known yet. The segment carries the target once.
  3. **Error events.** An error event is `unmatched` in any of these cases:
     - its name is the not-found page's (`GET /_not-found`);
     - `contexts.nextjs.router_path` is a not-found route;
     - the request was marked when not-found was resolved, by a `spanStart` hook on the span that carries `next.route`.

     Its `contexts.nextjs.request_path` goes too. The trace context is renamed through its name or the marked request.
  4. **The proxy's own segment.** The proxy's segment (`middleware <METHOD>`) keeps its name and its URL's origin only, for every request, matched or not. Since 2026-12-26 (Sentry SDK 11.27) the SDK adds to that name the pattern of the app's route the path fits, such as `middleware GET /sign-in/[[...sign-in]]`: the app's own words, never the caller's. It was known by the operation `middleware`, by the span type `Middleware.execute` or `Next.request` as a segment, or by that name. Those marks missed a method the SDK has no name for (`PROPFIND`) and a refused `/_next/data` address, so since 2026-12-26 none is needed: every segment of a request that names no route of the app keeps its URL's origin only. Next.js's page for a failure, `/500`, is no route of the app (since 2026-12-27): a page or a route handler that fails keeps its own route's name, so what bears that name matched none, such as a call passed on to an API that does not answer. The reason: when it ends, whether a route will match is not known. On a production server (`next start` 16.4.6), a request that the proxy passed on and one that it redirected carry the same attributes, status 200 included. One effect: a request the proxy answered itself, such as a signed-out visitor's redirect to sign-in, reaches Sentry with the pattern and without its path. Keeping that path would need the proxy to record its decision on its span, a change to `proxy.ts`.

## Q18 — One `h1` in each placeholder of the page gate (build)

- **Context.** The page gate shows placeholders before a protected page renders, and every protected page shares it. The placeholders had no `h1`.
- **Answer.** Decided by the owner on 2026-12-16: each placeholder state of the page gate has one `h1`.
- **Built** ([record](../evidence/2026-12-16-owner-answers-round.md#what-changed-by-answer)).
  - The code is in `apps/web/src/ui/page-gate.tsx` and `state-views.tsx`.
  - Specification: FE-01.
  - Test: `apps/web/src/ui/page-gate.test.tsx`.
- **Adopted by delegation.** None: the answer fixed the behavior.

## Q19 — Focus moves to the message after Checkout's `409` (build)

- **Context.** A Checkout `409` removes the Checkout button, so focus fell to the page.
- **Answer.** Decided by the owner on 2026-12-16. After a Checkout `409` removes its button, focus moves to the message that explains it.
- **Built** ([record](../evidence/2026-12-16-owner-answers-round.md#what-changed-by-answer)).
  - The code is in `apps/web/src/features/billing/billing-panel.tsx`. The message is an alert with `tabIndex -1`.
  - Specification: FE-09.
  - Test: `billing-panel.test.tsx`.
- **Adopted by delegation** (`OPEN`):
  1. **When focus moves.** It goes to the message at once when the button had focus. It goes back to the message once the re-read plan is shown, when focus fell to the page. It never moves when the click gave no focus, or when the re-read fails.
  2. **A refused Customer Portal.** It keeps the rule of any failed redirect: focus goes back to Manage billing. This is a question under [Open for the owner](#open-for-the-owner).

## Q20 — The test-only lint exceptions stay as narrow as they are (keep)

- **Context.** On 2026-12-12, the wiring of the web lint guards met 11 errors, all in tests and test tooling. They were fixed by test-only exceptions in `apps/web/eslint.guards.mjs`, each the narrowest that fixes its errors. The question was whether to widen any of them.
- **Answer.** Answered by the owner on 2026-12-16: they stay as narrow as they are.
- **What stands.** `apps/web/eslint.guards.mjs` is unchanged.
- **Adopted by delegation.** None.

## Q21 — The checkout confirmation page aborts its read when it unmounts (build)

- **Context.** The checkout confirmation page's read kept running after the page unmounted.
- **Answer.** Decided by the owner on 2026-12-16. The page aborts its read under way when it unmounts. An abort is not reported as an error.
- **Built** ([record](../evidence/2026-12-16-owner-answers-round.md#what-changed-by-answer)).
  - The code is in `apps/web/src/features/billing/checkout-confirmation.tsx`.
  - Test: `checkout-confirmation.test.tsx`.
- **Adopted by delegation.** None: the answer fixed the behavior.

## T1 — The reverse status check (build)

- **Context.** API-08 checked each response a test received against the OpenAPI document, but nothing checked the converse. A declared (operation, status) pair that no code path produces went unnoticed.
- **Answer.** Decided by the owner on 2026-12-16.
  - At the end of the API test session, every (operation, status) pair that `packages/contracts/openapi.json` declares has been answered by at least one test response. The pytest-xdist workers are aggregated in the controller.
  - The only exception is an explicit exemption list in the test code, where each entry carries its reason.
  - Missing pairs fail the run, by name.
- **Built** ([record](../evidence/2026-12-16-owner-answers-round.md#what-changed-by-answer)).
  - `apps/api/tests/conftest.py` and `apps/api/tests/openapi_contract.py` (`STATUS_EXEMPTIONS`, empty).
  - Specification: API-08.
  - A full run prints "Checked that every (operation, status) pair of packages/contracts/openapi.json was answered by a test: 128 pairs."
  - Tests: `apps/api/tests/unit/test_contract_status_coverage.py`, and the classes added to `tests/integration/test_contract_conformance.py`.
- **Adopted by delegation** (`OPEN`):
  1. **When the check runs.** Only on a full run, which means:
     - the suite's own configuration: no `-c`, no `--rootdir`, and no `-o` of a setting that decides what is collected;
     - the configured test paths as pytest expands them, with no narrowing option and nothing deselected;
     - the database tests run;
     - every test passed;
     - every worker was checked.

     The summary always prints whether the check ran, and why not. A run that is not judged never fails on the pairs it did not exercise. `-c` and `--rootdir` count even when they name the suite's own file or root: the check then says it did not run.
  2. **Exemptions.** `STATUS_EXEMPTIONS` is empty. An exemption that does not apply fails the run, so the list cannot hold an entry without its reason, or silently outlive the entry. That covers:
     - one whose reason is blank;
     - one whose pair is no longer declared;
     - one whose pair a test answers.
  3. **What a response answers.** It answers the declared entry it is checked against: its status, else `4XX`, else `default`.
     - The platform's `413` and `500`, declared nowhere, answer no pair.
     - The responses of a `contract_exempt` test answer none.
  4. **Deselection with xdist.** Each worker deselects the same tests, so the run's count is the largest one a worker reports, not their sum.
  5. **How the missing pairs were closed.** The first full run with the check named 28 missing pairs. They were closed with one test per kernel-wide class over every protected operation of the committed document:
     - `403` for an actor session;
     - `503` for unreadable keys;
     - `422` for refused input;
     - `400` for an unreadable cursor;
     - `429` for the write limit.

     No declaration was removed, and the document did not change.

## T2 — The startup permission check (build)

- **Context.** Startup did not know which permissions the modules register. The route and tool manifest tests held that rule (ADR-0005 §1).
- **Answer.** Decided by the owner on 2026-12-16.
  - The app refuses to start when a route's `Requires(...)` or an agent tool declares a permission that is not registered. The refusal names the route or tool and the permission.
  - The tests' helper (`registered_permissions()`) now uses the app's own function.
- **Built** ([record](../evidence/2026-12-16-owner-answers-round.md#what-changed-by-answer)).
  - The code is `registered_permissions` and the check in `build_container` (`apps/api/app/bootstrap.py`), with `route_requirements` in `apps/api/app/kernel/http/auth.py`.
  - Specification: TEN-02, AGT-04 and AGT-05.
  - Tests: `apps/api/tests/unit/test_composition_contributions.py`, and `tests/integration/test_platform.py::test_startup_reads_what_every_route_the_app_serves_declares`.
- **Adopted by delegation** (`OPEN`):
  1. **What "registered" means.** A `Permission` defined at module level in the `domain.py` of a package of `app.modules`. This is the scan the route and tool manifests and the architecture tests already used. A permission is compared whole, grants included.
  2. **What the check reads.** Every contribution: the modules', the diagnostics' and MCP's, with MCP on or off. It runs after the contributions are registered. It raises `ValueError`, naming every offending route or tool, and the container is closed.
  3. **Where a route's declaration is read from.** Wherever FastAPI takes it when it serves the route:
     - the route's own dependencies;
     - those of each include that added the route: the including router's own, and those given to `include_router`, through every level;
     - what those depend on.

     An include's dependencies above an application mounted in the included router are not read, because FastAPI does not run them there.

## T3 — The outbox claims first attempts first, on a retry schedule in time (build)

- **Context.** The outbox claimed events in due order, so a backlog of retries could hold back first attempts. Its retry schedule was 2^attempt seconds, about 17 minutes from the first attempt to the last.
- **Answer.** Decided by the owner on 2026-12-16.
  - The outbox claims first-attempt events before retried ones, with the matching partial index in a new migration.
  - The retry schedule is expressed in time: a 30 s base, doubling, capped at one hour.
  - The drain's cadence (`vercel.json` crons) does not change: that is DEC-001.
- **Built** ([record](../evidence/2026-12-16-owner-answers-round.md#what-changed-by-answer)).
  - The claim is `claim_outbox` in `apps/api/app/kernel/infrastructure/store.py`. The schedule is `retry_delay` in `apps/api/app/kernel/application/outbox.py`.
  - The migration is `supabase/migrations/20261216000300_outbox_claim_order.sql`, which is additive. Its [release note](../../docs/operations.md#migration-20261216000300-the-outboxs-claim-order) describes it.
  - Specification: ARCH-15.
  - Tests: `apps/api/tests/unit/test_outbox_schedule.py`, `apps/api/tests/integration/test_outbox_claim_order.py` and `test_outbox_guards.py`.
  - The schedule is in [operations.md](../../docs/operations.md#outbox). With `OUTBOX_MAX_ATTEMPTS` at its default of 10, the last attempt comes 3 h 3 min 30 s after the first when the drain runs whenever an event falls due.
- **Adopted by delegation** (`OPEN`):
  1. **The formula.** After the n-th failed attempt, the delay is `min(30 s × 2^(n-1), 1 h)`. The cap applies from the 8th failed attempt, the owner's "around attempt 7". The base and the cap are constants, not settings. `OUTBOX_MAX_ATTEMPTS` keeps its meaning.
  2. **The claim order.** It is `ORDER BY attempts > 0, available_at, id`. Among retries the due time decides, so an event that keeps killing its worker still holds back the retries due after it. Also adopted:
     - the index's definition and name, `outbox_claim_order_idx`, partial on `status = 'pending'`;
     - the always-true `(attempts > 0) IN (false, true)`, which bounds a claim that finds nothing due;
     - keeping `outbox_due_idx`, because the previous release's claim reads it. Dropping it later would be this change's contract step, which is not built.

## T4 — The bundle scan runs in the web service's Vercel build (build)

- **Context.** The bundle secret scan ran in CI and in `pnpm test:vercel-build`, but not in the Vercel build itself ([ADR-0004 §18](0004-cycle-1-adopted-decisions.md)).
- **Answer.** Decided by the owner on 2026-12-16.
  - The web service's Vercel build runs the scan after `next build` and fails on a hit, printing names only.
  - It is verified locally with `pnpm test:vercel-build`. It is NOT VERIFIED on the platform.
- **Built** ([record](../evidence/2026-12-16-owner-answers-round.md#what-changed-by-answer)).
  - `services.web.buildCommand` in the root `vercel.json` is `pnpm run build && node ../../scripts/check-bundle-secrets.mjs`.
  - `scripts/check_vercel_build.py` checks the command, and that the scan passed inside `vercel build`.
  - Specification: ENV-07.
  - Tests: the checker's self-test (41 planted defects), and `apps/api/tests/unit/test_vercel_config.py`.
  - The documentation is in [deployment.md](../../docs/deployment.md). Whether the platform's service build reaches `../../scripts` is NOT VERIFIED.
- **Adopted by delegation** (`OPEN`):
  1. **The command.** The in-build scan is `node ../../scripts/check-bundle-secrets.mjs` with no option. A finding fails the build. A build with no server-only value set does not fail: there is no `--require-values`, which the owner's answer did not ask for. The command is a service `buildCommand`, not a change to the web app's `build` script, so a local `pnpm build` and CI's builds are unchanged.
  2. **The build log.** `check_vercel_build.py check` requires `--build-log`. Its log check requires every scan in the log to have compared at least one value. `pnpm test:vercel-build` builds with canary values, so a scan that compared nothing there is a defect.
  3. **The step before the scan.** One of the steps before the scan must be the web app's build: `pnpm run build`, `pnpm build` or `next build`.

## B1 — A deleted user's remaining tokens are refused (build)

- **Context.** Tokens are verified offline. After `user.deleted`, a deleted user's remaining token kept working: a session token until it expired, and an agent's access token for up to a day. It could read and write data and start a checkout. A user the application had never seen was provisioned on their first request.
- **Answer.** Decided by the owner on 2026-12-16.
  - Processing `user.deleted` sets `app.users.deleted_at`.
  - A deleted user's still-valid session token or MCP access token gets `401` at context resolution, personal and organization, for session and agent identities.
  - `ensure_user` and `replace_user_memberships` refuse a deleted user, so there is no re-creation and no restored membership. A late membership event for a deleted user changes nothing.
  - Only what processes `user.deleted` may set the mark; `app_api` cannot change it.
  - The migration is expand-only.
  - **The owner approved the billing effect:** such a token can no longer open a Checkout Session or create a Stripe customer.
- **Built** ([record](../evidence/2026-12-16-owner-answers-round.md#what-changed-by-answer)).
  - AUTH-07, a new requirement.
  - The migration is `supabase/migrations/20261216000100_user_deletion_mark.sql`, expand-only. Its [release note](../../docs/operations.md#migration-20261216000100-the-deletion-mark) describes it.
  - The identity module's `domain.py`, `ports.py`, `adapters/repository.py` and `service.py`. The refusal is logged as `identity_refused`.
  - Tests: `apps/api/tests/integration/test_deleted_user_block.py`, `test_user_deleted.py`, `test_identity.py`, `test_mcp.py`, `test_rls.py` and `apps/api/tests/unit/test_agent_auth.py`.
  - Clerk's real `user.deleted` delivery and token shapes are NOT VERIFIED (DEC-006).
- **Adopted by delegation** (`OPEN`):
  1. **The mark's value.** The mark is a nullable `timestamptz` that holds the application clock's time of processing, not Clerk's deletion time. A repeated event keeps the first time.
  2. **A user the application never saw.**
     - They get a tombstone row (`clerk_user_id`, `deleted_at`), as an unknown organization's `organization.deleted` does, with no `identity.user_deleted` event.
     - A malformed ID stores nothing.
     - A race with the user's first request is settled by `ON CONFLICT DO NOTHING` and a second read, which then marks the existing row.
     - The tombstone is kept like any `app.users` row, and nothing prunes it.
  3. **A repeated message.** Another `user.deleted` message for a marked user records `identity.user_deleted` again, as before this round; billing ends nothing twice. The mark keeps its first time.
  4. **Membership calls.** A membership event for a deleted user is answered `ignored`, not `processed`, and costs no directory read. `replace_user_memberships` refuses by returning `False`, and `ensure_user` returns `None`.
  5. **The refusal's status.** The refusal is the invalid token's `401` (AUTH-03), not a `403` or `410`, so a response does not tell a token's holder that the account was deleted.
  6. **The refusal's log.** It is logged as `identity_refused` with `cause` only, once per refused request, and not rate-limited.
  7. **Privileges.**
     - The request role cannot pre-set the mark because its insert policy is narrowed (`AND deleted_at IS NULL`). No REVOKE is used, so the migration stays expand-only under MIG-02.
     - The worker's privilege to set the mark is a column grant.
  8. **No backfill.** Nothing is backfilled for users deleted before the migration.
  9. **Where the mark is read.** Only where a context is resolved. What is answered before that answers a deleted user's unexpired token as it answers any token, with no user data:
     - the MCP methods that resolve no context: `initialize`, `ping`, `server/discover`, `tools/list`;
     - a tool call refused for a reason of its own: an organization not granted, a missing scope, an unknown tool, or invalid arguments;
     - the write and MCP rate limits, which count the request by Clerk user ID (`429` past the limit).
  10. **The requirement ID.** The block is specified as AUTH-07.

## B2 — An optional `Idempotency-Key` on creates (build)

- **Context.** A create that timed out could be sent again and create twice. Only Checkout took an idempotency key.
- **Answer.** Decided by the owner on 2026-12-16.
  - A kernel dependency, which the module generator adds to each create.
  - A table, in a new migration with RLS bound to the request's user, written in the request's own transaction.
  - A replay returns the stored status and body, marked as a replay.
  - The same key with a different body is refused, and so is a duplicate still in flight.
  - Keys expire after 24 hours and are pruned by the existing `prune-expired` job.
  - It covers `POST /api/v1/projects` and the generated modules. The web client sends a key per create attempt.
  - The contract change is additive.
- **Built** ([record](../evidence/2026-12-16-owner-answers-round.md#what-changed-by-answer)).
  - API-05, amended.
  - The code is `apps/api/app/kernel/http/idempotency.py` and `apps/api/app/kernel/infrastructure/idempotency.py`.
  - The migration is `supabase/migrations/20261216000200_idempotency_keys.sql`. Its [release note](../../docs/operations.md#migration-20261216000200-the-stored-responses-of-keyed-creates) describes it.
  - The projects module, the module templates, and the web client and projects panel.
  - The contract gains the `Idempotency-Key` header, `Idempotent-Replayed`, and the `409` `IDEMPOTENCY_KEY_IN_USE`.
  - Tests: `apps/api/tests/unit/test_idempotency.py`, `apps/api/tests/integration/test_idempotency.py`, `test_idempotency_keys_table.py`, and the web client's and panel's tests.
- **Adopted by delegation** (`OPEN`):
  1. **A reused key with another request.** It gets `422 VALIDATION_FAILED` at `["header", "Idempotency-Key"]`, type `idempotency_key_reused`. Every route with a body already declares the `422`, so no new status was needed.
  2. **A key still in flight.** It gets `409` with a new code, `IDEMPOTENCY_KEY_IN_USE`. The answer is decided without waiting (`pg_try_advisory_xact_lock`), so no request thread blocks on another.
  3. **Headers.** The header names are `Idempotency-Key` (as billing's) and `Idempotent-Replayed: true` on a replay. A malformed key is a `422` before the route runs. The contract has no `pattern`: the visible-ASCII rule is a validator and a table CHECK.
  4. **A key's scope.** The scope is the user, the context (an organization or none), the method and the route template, without `/api/v1`.
     - The fingerprint covers the path parameters, the query (by name, repeated values in order) and the JSON body with sorted keys.
     - Numbers compare as written, so `1` and `1.0` differ.
  5. **Answers from the key alone.** A replay, the `409` and the `422` first evaluate the route's declared permission. Without it they answer `403`, which is not audited. A first keyed request is left to the use case, which decides and audits as it does without a key. An organization's rows need a current membership (RLS).
  6. **Expiry.** A key lasts 24 hours by the application's clock, also bounded by a table CHECK. A request that finds its key expired deletes it.
  7. **What is stored.** Only a 2xx response. A failed create stores nothing and runs again.
  8. **The worker's access.** The worker reads only `id` and `expires_at`, and may delete any row (`USING (true)`, like the other worker policies). Restricting it to `expires_at <= now()` was rejected, because the application's clock decides expiry. This widens DB-11's residual risk: code that can `SET ROLE app_worker` can delete every tenant's stored keys, though not read them. That costs only their replay protection.
  9. **Cascades.** Rows cascade with their user or organization row. `user.deleted` keeps the user row, so the user's keys stay until pruned.
  10. **Readiness.** `idempotency_keys` is a kernel table for readiness.
  11. **Logs.** Log lines carry `key_digest` (12 hex digits of the SHA-256), never the key. The levels are INFO, INFO and WARNING.
  12. **The prune budget.** It is split in three, 20 s each. The job's total stays 60 s.
  13. **The web client.**
      - The key is a required parameter of `createProject`.
      - There is one key per submission (the trimmed name). It is kept across any failure, and renewed after a success or for other input.
      - There is no automatic retry.
      - The `409` is shown as "Still in progress", with a retry action.
  14. **The requirement ID.** API-05 is amended. No new ID was made, because the specification's API-06 is the health requirement.
  15. **The lock.** The key's advisory lock is a pair of 32-bit values: `hashtext('app.idempotency_keys')` and the `hashtext` of the JSON scope. This is PostgreSQL's two-value lock space, apart from the single-value locks of the migration runner and billing. A shared hash only makes the later of two keys in flight a `409`, never a wrong replay.

## S1 — pnpm 10 with a minimum release age (build)

- **Context.** The template pinned pnpm 9.15.0, which installs a version as soon as it is published. That release is affected by advisories that pnpm 10 fixes. Release-age limits were deferred ([ADR-0004 §28](0004-cycle-1-adopted-decisions.md)).
- **Answer.** Decided by the owner on 2026-12-16.
  - `packageManager` moves to the newest pnpm 10 release that is at least 15 days old, and at least 10.16. pnpm 11 only if it is stable, at least 15 days old, and nothing breaks.
  - `minimumReleaseAge` is 15 days (21600 minutes), with only the exclusions that the recorded exceptions need.
  - pnpm 10's refusal of dependency build scripts is handled with an allowlist of exactly the packages that need them.
  - CI, Dependabot and the documentation follow.
  - Vercel's support of the version is NOT VERIFIED on the platform.
- **Built** ([record](../evidence/2026-12-16-owner-answers-round.md#what-changed-by-answer)).
  - Files: `package.json`, `pnpm-workspace.yaml`, `.npmrc`, `pnpm-lock.yaml`, `.github/dependabot.yml` and `.github/CODEOWNERS`.
  - Specification: SEC-04 and SEC-07.
  - Tests: `apps/api/tests/unit/test_pnpm_release.py` and `scripts/tests/install-scripts.test.mjs`.
  - The steps to move a checkout are in [setup.md](../../docs/setup.md#prerequisites).
- **Adopted by delegation** (`OPEN`):
  1. **The version.** pnpm 10.34.9, not pnpm 11.29.0, for these reasons:
     - pnpm 11 requires Node 22.13 or later, while the repository declares 22.12 or later.
     - It records its version in `pnpm-lock.yaml`. This was read in pnpm's source, not tried.
     - The local build cannot show that Vercel's build image has it.
     - Dependabot's support for it is not checked.
  2. **`.npmrc`.** It holds `manage-package-manager-versions=true`, so an older pnpm (9.7 or later) runs the pin. Not `package-manager-strict-version`, which would stop every command run with another pnpm instead of switching.
  3. **No `minimumReleaseAgeExclude`.** An exception is one `name@version`, with its reason, recorded as a decision.
  4. **Build scripts.**
     - `pnpm.ignoredBuiltDependencies` lists the five decided packages, so pnpm 10's warning names only undecided scripts.
     - `onlyBuiltDependencies` stays the allowlist (SEC-07), not pnpm 10.26's `allowBuilds`.
     - `strictDepBuilds` stays off: `pnpm test:scripts` catches an undecided script, as before.
  5. **The lockfile.** It was re-resolved from the round's base lockfile with the limit on, instead of updating single packages; pnpm refuses to update past a locked version that is too young. semver moved to 6.3.2 through a temporary override that is not kept, so nothing else changed.
  6. **Dependabot.** Its npm cooldown is 15 days, without `include` or `exclude`. The uv and other ecosystems are unchanged.
  7. **CODEOWNERS.** It gains rules for `/pnpm-workspace.yaml` and `/.npmrc`.
  8. **ws 8.21.0.** Its development-only advisory is reported, not overridden: the audit's rule for development packages.

## S2 — A pinned clerk-js (build)

- **Context.** The browser loaded the newest clerk-js release of its major, whichever one Clerk served when the page loaded.
- **Answer.** Decided by the owner on 2026-12-16.
  - The browser loads an exact clerk-js version, compatible with the installed `@clerk/nextjs`.
  - The version lives where Dependabot bumps it, and a test checks that the pinned value equals the installed version.
  - It is NOT VERIFIED against Clerk: the account-free browser tier blocks clerk-js.
- **Built** ([record](../evidence/2026-12-16-owner-answers-round.md#what-changed-by-answer)).
  - The anchor is `@clerk/clerk-js` 6.48.1, a development dependency of `apps/web` that nothing imports.
  - `apps/web/next.config.ts` sets `NEXT_PUBLIC_CLERK_JS_VERSION` from it.
  - Specification: SEC-04.
  - Test: `apps/web/src/next-config.test.ts`.
  - The documentation is in [integrations.md](../../docs/integrations.md#clerk).
- **Adopted by delegation** (`OPEN`):
  1. **How the version reaches Clerk.** Through `NEXT_PUBLIC_CLERK_JS_VERSION`, set by `next.config.ts` from the installed anchor, because Clerk Core 3 has no public `clerkJSVersion` prop.
  2. **The pin.** It is 6.48.1, the newest release at least 15 days old on 2026-12-16 (the owner's age rule). It is not 6.43.0, the release the installed SDK was built with, which would take browsers back past session fixes.
  3. **The compatibility test.** It accepts any release of the SDK's major that is no older than 6.43.0. Dependabot proposes the next one.

## S3 — CSP violation reports to the API itself (build)

- **Context.** The CSP reported its violations nowhere.
- **Answer.** Decided by the owner on 2026-12-16. A public endpoint of the API receives CSP reports in `application/reports+json` and `application/csp-report`. Its rules:
  - a small body limit;
  - rate limited;
  - nothing stored;
  - one sanitized log line per report: the directive, the disposition, the blocked URL reduced to its origin or keyword, and the document URL reduced to its path without query, with no identity;
  - never forwarded to a third party.

  The web's CSP gains `report-to`, with a `Reporting-Endpoints` header, and `report-uri` as the fallback. The contract change is additive, and the data inventory records it.
- **Built** ([record](../evidence/2026-12-16-owner-answers-round.md#what-changed-by-answer)).
  - The endpoint is `POST /api/v1/csp-reports`, in `apps/api/app/kernel/http/csp_reports.py`.
  - The web side is `apps/web/src/lib/csp.ts` and `apps/web/next.config.ts`.
  - Specification: SEC-02.
  - [data-inventory.md](../../docs/data-inventory.md) and the [log events](../../docs/operations.md#log-events) `csp_report` and `csp_reports_suppressed`.
  - Tests: `apps/api/tests/unit/test_csp_reports.py`, `apps/api/tests/integration/test_csp_reports.py`, `apps/web/src/lib/csp.test.ts` and `next-config.test.ts`.
  - Delivery over HTTPS on a deployment is NOT VERIFIED.
- **Adopted by delegation** (`OPEN`):
  1. **Limits.** They are constants, not settings:
     - 256 KiB per body (a browser's full batch);
     - 100 reports per request;
     - 120 requests a minute per instance, in memory, with no IP-based limit in the application;
     - 60 log lines a minute;
     - the same report once a minute.
  2. **Refused bodies.**
     - Another media type gets `415`, with a new error code `UNSUPPORTED_MEDIA_TYPE` (additive).
     - A body that is not UTF-8 JSON, or not a report, gets `400` (`INVALID_REQUEST`).
     - So does a body the client stops sending midway, with no ERROR line.
  3. **The endpoint path.** It is relative in both `report-uri` and `Reporting-Endpoints`. The Reporting API resolves it against the response's URL, so every deployment and preview reports to its own origin without configuration.
  4. **The logged page path.** It keeps only plain lower-case words: at most 32 characters, hyphens between. Every other segment is written as `{id}`. This is the reading of "no identity" for a path whose routes the API does not know. A plain-word slug in an adopter's route is logged as it is, and the data inventory says so.
  5. **Scheme-only resources.** A blocked resource that the browser names by its scheme alone (`data`, `blob`, as CSP3 sends it) is logged as that scheme, like the full URL of such a scheme.

## S4 — Trusted Types, report-only (build)

- **Context.** Enforcing Trusted Types first needs to know which sinks the application feeds.
- **Answer.** Decided by the owner on 2026-12-16.
  - A separate `Content-Security-Policy-Report-Only` header with `require-trusted-types-for 'script'`, reporting to S3's endpoint.
  - The enforced CSP does not change.
- **Built** ([record](../evidence/2026-12-16-owner-answers-round.md#what-changed-by-answer)).
  - `TRUSTED_TYPES_REPORT_ONLY_POLICY` in `apps/web/src/lib/csp.ts`, sent by `apps/web/next.config.ts`.
  - Specification: SEC-02 and TEST-06.
  - Tests: `csp.test.ts`, `next-config.test.ts`, and the browser tests' guard (`apps/web/e2e/support/browser.ts`, `apps/web/src/e2e-support.test.ts`, `apps/web/e2e/pages.spec.ts`).
  - Enforcing Trusted Types stays a later step, decided on the reports ([limitations.md](../../docs/limitations.md#follow-ups-in-the-code)).
- **Adopted by delegation** (`OPEN`):
  1. **Which builds send it.** Production builds only, as with HSTS. The reporting directives and `Reporting-Endpoints` are sent in every mode.
  2. **The browser tests' guard.** It counts a CSP violation as the enforced policy's unless the browser marks it `report`, so it fails closed. Its check is tested on a page of its own.

## Kept as proposals (decided by the owner on 2026-12-16)

- **Context.** The review list of 2026-12-12 held proposals that the owner had not chosen to build.
- **Answer.** Decided by the owner on 2026-12-16: never build these six. Each stays listed in [limitations.md](../../docs/limitations.md#follow-ups-in-the-code).
  1. Re-admission priority under overload: serving requests that come back after a membership read before first-time ones.
  2. An idle-in-transaction limit of 120 s. The limit stays `0`, which is off (`DATABASE_IDLE_IN_TRANSACTION_TIMEOUT_MS`).
  3. MCP write tools. No new tools: MCP stays read-only (DEC-016).
  4. Migrations with `CREATE INDEX CONCURRENTLY`. [ADR-0004 §14](0004-cycle-1-adopted-decisions.md) stands: every migration runs in a transaction.
  5. A root well-known metadata path for MCP. API-01 stands: `/.well-known/oauth-protected-resource` at the root is outside `/api/v1` and is not served.
  6. Per-provider limiters, off the request thread pool.
- **Adopted by delegation.** None: nothing was built.

## P-6 — The GitHub settings are the owner's to apply (answered)

- **Context.** Three GitHub settings were proposed:
  - secret scanning push protection;
  - private vulnerability reporting;
  - a branch ruleset that requires code-owner review.
- **Answer.** Answered by the owner on 2026-12-16: the owner applies them, and the documentation gives the exact steps. Nothing on GitHub changes.
- **What stands.** The exact steps are in [setup.md: Owner steps that change GitHub settings](../../docs/setup.md#owner-steps-that-change-github-settings), under the authorizations only the owner can give (A1). They are D9 and D10 of the manual-steps checklist, and [deployment.md](../../docs/deployment.md#set-up-github) points to them:
  - D9: the ruleset, with "Require review from Code Owners" once a second maintainer exists;
  - D10: push protection, and private vulnerability reporting.

  Specification §23 lists them as a step for the owner. No agent applied or checked a setting.
- **Adopted by delegation.** None.

## The next-release drop of `users_memberships_reconcile_idx`

- **Context.** Migration `20261207000130` superseded the index, and the previous release's reconcile statement still walks it. On 2026-12-12 the owner answered that the index is dropped in the next release, as the contract step of that change.
- **Answer.** On 2026-12-16 the owner confirmed it. The index is dropped in the next release, never in this round's tree.
- **What stands.**
  - The drop is prepared as an owner patch on 2026-12-16, outside this tree: the migration that drops the index, and its release note (specification §23, step 12).
  - The index stays in this tree.
  - Applying the patch is a destructive change under MIG-02. It needs review, a verified backup, and the owner's authorization before it runs against a shared environment.
- **Adopted by delegation.** None.

## The web lint guards' wiring, applied at the owner's request

- **Context.** On 2026-12-12 the wiring of the stricter web lint guards was left to the owner, as two edits that agents may not make (AGENTS.md rule 7; specification §23, next step 4).
- **Answer.** At the owner's request, on 2026-12-16 the owner patch of 2026-12-12 was applied to the checkout, before this round began.
  - `apps/web/eslint.config.mjs` spreads `guardConfigs(import.meta.dirname)`.
  - `apps/web/src/boundaries.test.ts` runs "are applied by eslint.config.mjs".
- **What stands.**
  - ESLint over `apps/web` found 153 files and 0 problems, and `boundaries.test.ts` gave 166 passed, at the time of the wiring.
  - The full `pnpm verify` of this round's final tree passed its `web-lint` step with the guards on ([record](../evidence/2026-12-16-owner-answers-round.md#results)).
  - `apps/web/eslint.config.mjs` stays protected: agents never edit it, and a change to it goes to the owner as a patch.
- **Adopted by delegation.** None.

## Open for the owner

1. **Confirm or reverse the details adopted by delegation**, item by item. They are listed under "Adopted by delegation" in these sections:
   - the authentication and MCP questions: Q3, Q4 and Q5;
   - the API contract and architecture questions: Q8, Q9, Q10 and Q11;
   - the operations and web questions: Q14, Q15, Q17 and Q19;
   - the proposals built: T1, T2, T3, T4, B1, B2, S1, S2, S3 and S4.

   Until confirmed, each stays `OPEN` and stands as built.
2. **Answer the questions the work raised.** None is built. What stands meanwhile follows each question.
   - **Deleted users (B1).**
     1. Should what is answered before a context is resolved also refuse a deleted user's token? That covers the MCP methods that resolve no context, a tool call refused for a reason of its own, and the rate limits. None returns user data, and refusing them needs a user lookup on each of those paths. Meanwhile they answer until the token expires: a day at most.
     2. Should the migration be followed by a backfill for users deleted before it? A backfill needs Clerk lookups or the outbox's recent `identity.user_deleted` events, and is a data rewrite under MIG-02. Meanwhile their tokens end at expiry.
     3. How long should the tombstone of a user deleted before they used the API be kept? Meanwhile it is kept like any user row, and nothing prunes it: the adopter's retention decision (DEC-004). Pruning it in `prune-expired` would need a new, narrow privilege. The tombstone is needed only while a token or a retried event can still arrive, which is NOT VERIFIED against Clerk.
     4. Should a trigger keep a deletion mark from being cleared? The worker role may set the mark, and the same column privilege lets it clear the mark (specification DB-11, residual risk; reproduced in the final review, `local`). No code clears it; only code that runs arbitrary SQL as the worker could. A trigger that refuses a change of a set mark would be the schema's first. Meanwhile the column privilege and the code hold.
   - **Problem titles (Q9).** For a `DomainError` whose status no standard names (418, 499), keep its status, titled with its class's name (built)? Or refuse such a class when it is defined, which would be an API-07 change? No application class has such a status today.
   - **Idempotency keys (B2).**
     1. API-05 is amended. Keep that, or give the rule a new ID?
     2. Should a replay count against the per-user write limit? Today it does, because the limit runs before the route.
     3. Should the web panel keep a submission's key across a reload (sessionStorage), so that a reload after a timeout does not create twice? Not built.
     4. Should a replay refused because the caller lost the route's permission be audited? Today it is not.
   - **Architecture (Q10), and a timing test.**
     1. At shutdown, should `Container.close` also close the newest first, as the startup cleanup now does? Today it keeps its historical order: the analytics client, then the modules oldest first, then the database.
     2. A latency bound in the billing tests fails on a saturated machine: refused requests must answer within 0.5 s of wall time, in `test_billing.py::test_stripe_calls_from_checkout_and_the_portal_are_bounded_per_instance`. Should the bound give way to the causal check the test already makes, or be widened? Either changes a check. It passed in every run of the integrated tree and of the final tree.
   - **Telemetry and the build (T4, Q15, Q17).**
     1. Add `--require-values` to the scan inside the Vercel build? A build with no server-only value would then fail, instead of checking only the secret-shaped patterns.
     2. Mark the API's frames under `apps/api/_vendor/` not in-app? On a deployment they are in-app (a local observation of a simulated layout).
     3. A finding from before this round: the web server's `scrubEvent` (`apps/web/src/lib/redact.ts`) does not scrub `event.transaction`. An error event captured outside Next.js's `onRequestError`, for a matched request that passed the proxy, can carry the SDK's first name for the request, `GET <path>`, without the `{id}` rule that span names get. This was read in the SDK's code, not reproduced.
     4. Should both scrubbers also rewrite a home folder in the text of an exception or a log message, as they do in stack frames? A file error's message names its file, and so can name the account. Q14's answer covers frames. Meanwhile that text is only pattern-redacted, as [limitations.md](../../docs/limitations.md#known-limits-by-area) says under Telemetry (found before this round, reproduced in the final review, `mocked`).
   - **The outbox (Q5, T3).**
     1. The doctor refuses `APP_ENV=production`, so the check names a gap against a database migrated with the release's migrations, not against production itself. Should a production-safe entry point run it at deploy, for example in the migrate workflow?
     2. Should the doctor fail in the other direction: on an `app_api` policy that allows a type only system work records, or a type no module declares? Today a policy that lists no types makes the check `SKIPPED`. `test_rls.py` fails on both in CI.
     3. Drop `outbox_due_idx` in a later release, as this change's contract step?
   - **Web (Q19, S2, S4).**
     1. Should a refused Customer Portal (`409`) also move focus to its message?
     2. Pin Clerk's UI layer (`@clerk/ui`) with a second anchor?
     3. Log the Trusted Types sink name, the part of a report's `sample` before `|`, checked against a strict pattern?
     4. Group `@clerk/*` updates in Dependabot?
3. **Owner steps that are not decisions** are listed in specification §23, next steps 12 to 15:
   - the GitHub settings (P-6);
   - the next-release patch;
   - moving a checkout to pnpm 10.34.9;
   - a sign-in against a Clerk development instance (DEC-006). It is still pending for `cat`, and now also for the deleted-user block, the time claims and the clerk-js pin.

   The [record](../evidence/2026-12-16-owner-answers-round.md#left-for-the-owner) has the full list.
