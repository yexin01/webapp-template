# Evidence: Adversarial Review of the Whole Repository (2026-12-24 to 2026-12-25)

| Field | Value |
|---|---|
| Scope | Everything on `main` at `61400d59`: the eight toolkit packs, the core they stand on, the older integrations (Clerk, Stripe, Resend, Sentry, PostHog, MCP), the pack tooling and the guides, `pnpm verify` and CI, and the factory's command line. On the local branch `adv`: 266 commits and 34 merges, before this record's |
| Why | The owner asked for an adversarial review of all of it: is each feature logically right, is it needed, does it hold at its edges, and can an agent copy it from the guides |
| Method | Nineteen areas, each read by an agent that had not written it, on a branch of its own, with the brief to prove it wrong, and to show a fault in behaviour by a failing test before repairing it, or a blind test by a mutation of the product that the repaired test catches. A second look then read the merged result from four sides (below). The integrator reviewed every branch before merging it. The final runs below were made on `b0d0099a`; two repairs came after them, each run on its own ("After the final runs") |
| Environment | macOS 26.6 (Apple M5, 10 CPUs, 16 GB, shared with other work: loads of 4 to 130), Node 25.8.2, pnpm 10.34.9, uv 0.11.1, Python 3.12.13, Docker 29.8.0. PostgreSQL 17.12 with pgvector 0.8.7 from `pnpm db:up` at `127.0.0.1:54329`, with `max_connections` raised to 400 for the parallel work. No `.env` in the working tree |
| Integration mode | `mocked` (loopback stubs and test doubles) and `local` (commands on this machine, against local services). **Nothing is `sandbox` or `live`: no provider was called** |
| Remote actions | None while the review ran: nothing was pushed, deployed or published, and `main` was not moved. `main` was pushed afterwards, on the owner's word ("After the merge"). Reads only: package registries and their advisory services, and providers' public documentation |

## Labels

- `mocked`: a test double or a stub stands in for the provider. It proves behavior against our model of the provider, never connectivity.
- `local`: a command run on one machine against local services. It is not `sandbox`.
- `NOT RUN`: a test or command exists and was not run. `NOT VERIFIED`: no sufficient evidence exists. Neither is PASS.

## What was found, area by area

"Defects" counts what a lane's ledger records as wrong and repaired; "commits" are the lane's own.

| Area | Defects repaired | Commits | The most serious, and what it does now |
|---|---|---|---|
| Language models (`llm`) | 5 | 6 | Tool arguments nested about 1,000 deep, or any other failure while an answer was read, gave an error after the provider had billed and counted nothing against the budgets: counted, then raised. An object answer cut at its token limit was asked for again and billed again: it fails at once |
| Web search (`websearch`) | 5 | 6 | A query of which nothing can be seen was sent and counted: refused. A provider that changed the shape of its results gave "No results" with no log line: an outage. An Exa refusal for the plan or region told the user to try a simpler query: `503`, not set up |
| Page reading (`scrape`) | 14 | 17 | Two ways past a site's `robots.txt`: a rule with `%2A` or `%24` did not match a literal `*` or `$`, and a U+2028 or a form feed in a comment could add an `Allow` rule. A page cut before its text was shown as empty or as needing JavaScript: said to be cut |
| Files (`files`) | 4 | 6 | A bare `404` (a wrong endpoint, a proxy) read as "the object is gone": queued deletions were forgotten and files marked missing. One bad byte garbled every accent of a UTF-8 file. The XML depth bound did not hold for streamed spreadsheet parts |
| Knowledge base (`rag`) | 10 | 15 | After a change of embedding model, documents waiting their turn were failed for lack of budget, and two half-embedded documents kept each other waiting for ever. A model that reads little refused every question: asked once more with fewer passages. A long web page was added cut without a word |
| Assistant (`assistant`) | 3 | 3 | A declined turn was sent again with every later message, so the conversation was stuck. A new tool that forgot to say its result is untrusted handed other people's text to the model unmarked: untrusted unless said otherwise |
| Notifications (`notifications`) | 6 | 7 | The nightly prune read the whole unread backlog and would fail every night once it took more than 10 s: two statements and an index. `notify` inside a request kept a notice after a rollback, or told nobody without a word: it raises |
| Outgoing webhooks (`outgoing-webhooks`) | 4 | 5 | A receiver answering `429`, `502` or `504` was sent everything that waited, burning attempts: it rests 30 s. A signing secret rotated by another administrator stayed on screen as the current one |
| `PublicHttp` and the address rules | 10 | 11 | Which addresses count as public depended on the patch release of Python (`3fff::1` was public on CI): the rules carry their own lists from IANA's registries. One read could try every one of thousands of addresses of a name: at most 16 |
| The HTTP layer, redaction, telemetry | 6 | 13 | One 1 MB body of invalid items cost 11 s of processor time and 400 MB: one error. Signed storage addresses and provider keys went whole into logs and error events: redacted. Sentry events kept the query of a quoted address |
| Settings, database, migrations | 11 | 12 | A host's statement timeout cancelled every longer migration. A database view would have passed row-level security with every test green, and a permission declared before the transaction on a router would have committed a failed request's writes: a test now fails each |
| Outbox, jobs, limits, idempotency | 2 | 3 | After a rollback, events of a type the running code does not know were marked processed and lost: kept, and dead after seven days. Two event classes could share a type name |
| Identity (Clerk) | 9 | 10 | The secret key could be sent over plain `http`, and a path in the API address emptied memberships: an `https` origin only. A `404` that was not Clerk's removed a user's memberships: an outage. The sign-in pages were blank while Clerk loaded or was down |
| Billing (Stripe) | 8 | 10 | The Stripe check could never pass (the portal's products were not asked for). A deleted user with a later cancellation date went on being charged. One customer Stripe could not answer for ended every reconciliation |
| Email, projects, agent access, diagnostics | 6 | 7 | A bad key or subject gave a `500`, and an unreadable answer from Resend read as a missing domain. A project named with nothing visible was stored, in generated modules too |
| The web app's core | 14 | 15 | Signed addresses, keys, tokens and search words could reach the error monitor from the browser: redacted as on the server. A thrown `null` replaced the whole page |
| Packs, guides, the module generator | 11 | 12 | `init-template` deleted files in the folders it removes that git did not hold: it stops and names them. A run killed half way exited 0 when repeated, having done nothing |
| `pnpm verify`, CI, scans, restore | 15 | 16 | Web checks, test steps and a migration lint that ran nothing were reported as PASS: they fail. Restoring a database dump failed once the files migration was applied. A custom diff tool let the Docker pre-commit hook pass a staged key |
| The factory's command line | 16 | 20 | `exec` and `lock` rewrote output that is not UTF-8 (a broken file, exit 0). A clone or worktree killed half way was used as complete. Its proxy reached this machine's own network address |

No defect was found in the access rules that would let one tenant or user read another's data. The MCP server was checked against the 2026-07-28 specification without finding one.

## The second look

After the lanes were merged, readers who had seen none of the work read it again: the repaired code against the lanes' own claims, the seams between two packs, the guides read cold (as an agent that knows nothing of the repository), and every test for the fault that had made CI red.

| Finding | What was done |
|---|---|
| An empty variable let `.env` win for `migrate` and `api-login`, so `pnpm test:supabase` could have migrated the database named in `.env` | Repaired (`104f8bbc`) |
| Code points that Unicode has not assigned counted as visible, so a name could show nothing | Repaired (`fe5aa43c`) |
| The API did not redact a key written straight after a letter of another script; the browser did | Repaired (`b549f2ca`) |
| Deliveries of outgoing webhooks went on for a user marked deleted until a later handler ran | Repaired (`83a13e9e`) |
| The knowledge base took a text, a page or a stretch of a document of which nothing can be seen; in mock mode, what a web search found could not be read or added | Repaired (`2e0b6f3d`, `f42616da`) |
| The files reader kept a page of which nothing can be seen, so a file of nothing else was `ready` there and `no_text` in the knowledge base | Repaired (`13f2d607`) |
| The assistant: an address glued to the words around it, or ending in punctuation, was not the address read; a flag split over two pieces of a stream was stored as a plain one; a message or answer showing nothing was accepted; there was no `api.py` for another module | Repaired (`7f339d0d`, `0448c1d5`, `71ffcc7f`, `a4330779`, `067da48d`) |
| The files guide said a kept copy carries `Content-Disposition` on Supabase Storage; its source takes none on a copy | The guide and the limitations say so (`5ecb771b`); not observed against a real store |
| The guides and the reference pages, read cold: 13 commits of corrections | Merged (`e3bb9dd1`, `53b2e2b1`, `5173258e`) |
| ADR-0009 against the code: 14 omissions or contradictions | Written into the record as R1 to R15, with six questions for the owner (`a0673a53`, `03037a71`) |
| Scrape's `describe` and probe treat every provider but Firecrawl as the own fetcher | Not changed; the guide warns whoever adds a provider |

## Cross-checks and stress runs

Made by the integrator on `0fb9df2a` with one-off scripts that are not committed, `local`.

| Checked | Against | Result |
|---|---|---|
| Which addresses are public | `ipaddress` of Python 3.12.13, on 300,266 addresses: the edges of every block, random ones, and IPv4 carried in IPv6 | Every difference refuses more here, except for one kind: a 6to4 address that carries a public IPv4 address is judged by that address, as intended. No private, metadata or carried private address passed |
| `robots.txt` matching and precedence | A matcher written apart from the product's, 120,000 random cases; the longest rule, on 20,000 | No difference |
| The one form of a web address | Node's URL parser (WHATWG), on 64,320 accepted addresses | The same host and port in every one. 273 differ only in the parser writing `%27` for an apostrophe in a query. 41 with an `xn--` label that is no valid punycode are accepted here and refused by the parser: a browser does not open such a link, and a fetch of one fails as for any name that does not resolve. Left as it is |
| Answers a provider could send that nobody wrote | The adapters behind a stub transport: 22,500 mutated answers of the five language models, 18,000 random ones of the three web searches, 10,000 of Firecrawl | Each ended in a result or one of the application's own errors |
| Hostile pages and `robots.txt` files | 8,000 random documents, 40,000 random files | Read or refused; nothing else raised |
| The assistant's address reading | 16 kinds of hostile text of about 100,000 characters each | At most 0.2 s of processor time |
| The knowledge base's splitting and citation reading | 12 kinds of hostile text and 6 random mixes of 1,000,000 characters each; 5 hostile answers | At most 1.1 s of processor time; no passage over its bound |

## Why CI on `main` was red, and what changed

GitHub's run on `61400d59` failed 18 of 20 jobs; the API job failed 2 of 9,749 tests. The logs need a sign-in and were not read. CI ran Ubuntu's Python 3.12.3 while developers run 3.12.13: on 3.12.3, locally on Linux arm64, 10 tests failed (the address test of `3fff::1`, one 3 s processor-time limit, and 8 guide tests that failed only because the container had no `.git`). The module-generator job and the 15 selection jobs run the whole API suite, so the same tests fail them (read from the scripts, not reproduced). The Supabase image job's cause was NOT established. Which second test failed on GitHub is not known.

Changed: the address rules carry their own lists from IANA's registries, so they no longer depend on the patch release (`d792e6d0`); CI pins Python 3.12.13 and `pnpm verify` names the version it ran (`05c197bd`); a failed run names the failed tests on its page (`dd31de89`); processor-time limits stretch on a slow machine, and tests that a slow machine could fail no longer read its clock (below). CI on GitHub passes again since the merge ("After the merge").

## Tests that measured the machine

Besides CI's, readers found tests whose fixed elapsed-time limits a loaded machine reaches with nothing wrong. Each was repaired to prove the same thing without that dependency (the event itself, the waits handed to the sockets, a clock the test moves, or processor time that stretches on a slow machine), and each repair was mutation-checked: with the guarded behaviour broken, its test fails. One was also blind to the fault it was written for: a listing that gave every request the whole deadline passed its test. Another leaked into its neighbour: a lookup left behind released whatever lock the module held when it ended.

## The final runs

On `b0d0099a`, unless a row says otherwise. The first full runs were on `0fb9df2a`; the four commits between are repairs that the runs led to (below), one of them in the product. `local`, providers `mocked`.

| Run | Result |
|---|---|
| `pnpm verify` (Node 25.8.2; CI runs 24) | 27 passed, 1 skipped (secret scan: gitleaks is not installed here, see below), in 25 min. API tests 10,782 passed and 12 skipped (9 need a Stripe sandbox, 3 a Linux memory bound); web 3,023; scripts 682; factory 608; browser tests 78 passed and 16 skipped (signed in); the module generator and `init-template` passed |
| CI's api job in a container that stands for CI's runner: Ubuntu 24.04, Python 3.12.13 as CI now pins, Node 24, a shallow clone, linux/arm64, 4 CPUs, a PostgreSQL 17 of its own | 7 steps passed; API tests 10,785 passed, 9 skipped (Stripe sandbox) |
| The whole API suite in the same container on Ubuntu's own Python 3.12.3, which CI ran before the pin | 10,785 passed, 9 skipped (Stripe sandbox) |
| `pnpm test:supabase`, image `public.ecr.aws/supabase/postgres:17.6.1.106` | 2,433 passed, 10 skipped (they need a superuser) |
| `pnpm test:recipe` | Passed: every block of the worked example applies to a new module, and its checks pass |
| Secret scan, gitleaks 8.30.1 in a container with no network | No leak in the 266 commits since `61400d59`, in the whole history (1,288 commits), or in the files of the tree with this record. Run on `80787edf` |
| `pnpm db:restore-drill`, on `0fb9df2a`, on a throwaway database of its own, migrated and seeded | Passed, no mismatch |
| `pnpm test:vercel-build` (telemetry off), on `0fb9df2a` | 15 checks passed. Local packaging only; nothing was deployed |
| The whole API suite three times over, on `bee5518f` | 10,927 passed, 12 skipped, each time |

## After the final runs

| Repair | Why | Run on it |
|---|---|---|
| `75622f74`: a failed step in a copy of the repository says why, even under `pnpm -s`; a killed or silent program says how it ended | Found when the script tests were run with `-s` (below) | `pnpm test:scripts`: 683 passed. `pnpm test:new-module`: passed (typical, one-letter and longest module names; each module's own tests all ran) |
| `80787edf`: pypdf 7.3.1, the floor of the constraint | The lock still held 7.3.0, which cuts a font's whole character map before it counts it: a 24 KB PDF took about 800 MB and 24 s, stopped on Linux by the reader's memory limit and elsewhere only by its time limit. 7.3.1 (17 days old, no advisory) refuses it with 55 MB in 0.2 s. It had been old enough to install since 2026-12-23 ([the measurements then](2026-12-23-toolkit-pypdf.md)); 7.4.x is younger than 15 days | The reader's tests on Linux: 195 passed, the memory limit's included; with that limit removed, 3 of them fail. The new test of the map fails on 7.3.0. CI's api job in the container, Python 3.12.13 (its first run failed the guide test, the files guide still naming the old floor): 7 steps passed (10,785 passed, 9 skipped; `pip-audit`: no known vulnerability). The selection without files, static gates (`compose-quick`): passed, pypdf gone with the pack |

## After the merge

On 2026-12-25 the owner authorized it: `main` moved from `61400d59` to `b707dea9` by a fast-forward of `adv`, and was pushed.

| Check on `b707dea9`, on GitHub's runners (Ubuntu 24.04, x86-64), providers `mocked` | Result |
|---|---|
| [CI](https://github.com/yexin01/webapp-template/actions/runs/51857340121), first attempt, 17 minutes | 20 of 20 jobs passed: API, Web with the browser tests, the Supabase image, the deployment configuration, the secret scan, and the 15 selections |
| [CodeQL](https://github.com/yexin01/webapp-template/actions/runs/51857340056) | Passed. Its alerts need a sign-in and were not read |

The job logs were not read, so what failed the Supabase image job on `61400d59` is still NOT established. It passes on `b707dea9`.

## Each supported selection

Each run is `pnpm test:compose --selection <name> --install`: a copy trimmed to the selection, with every static gate, the API and web tests, a build, the script tests, the contract check and a module generated into it, on the head shown. The browser tests ran inside the run, or on the kept copy after it. `local`, providers `mocked`. Test counts are passes.

| Selection | Head | Result | API | Web | Browser |
|---|---|---|---|---|---|
| `core` | `bee5518f` | PASS (first failed on `0fb9df2a`, below) | 4,471 | 1,672 | 58, 10 skipped |
| `no-stripe` | `0fb9df2a` | PASS | 10,039 | 2,816 | 72, 10 skipped |
| `no-sentry` | `bee5518f` | PASS (first failed on `0fb9df2a`, below) | 10,507 | 2,804 | 78, 16 skipped |
| `no-posthog` | `bee5518f` | PASS | 10,612 | 2,944 | 78, 16 skipped |
| `no-resend` | `0fb9df2a` | PASS | 10,549 | 3,022 | 78, 16 skipped |
| `no-llm` | `bee5518f` | PASS | 8,420 | 2,553 | 74, 16 skipped |
| `no-scrape` | `2db30a89` | PASS | 9,844 | 2,962 | 76, 16 skipped |
| `no-files` | `bee5518f` | PASS | 9,635 | 2,738 | 74, 16 skipped |
| `no-rag` | `b0d0099a` | PASS (first failed on `bee5518f`, below) | 10,202 | 2,879 | 76, 16 skipped |
| `no-mcp` | `bee5518f` | PASS | 9,831 | 3,023 | 78, 16 skipped |
| `no-websearch` | `bee5518f` | PASS | 10,215 | 2,986 | 76, 16 skipped |
| `no-assistant` | `bee5518f` | PASS | 9,920 | 2,742 | 76, 16 skipped |
| `no-notifications` | `bee5518f` | PASS | 10,631 | 2,958 | 76, 16 skipped |
| `no-outgoing-webhooks` | `bee5518f` | PASS | 10,431 | 2,944 | 76, 16 skipped |
| `readme-example` | `bee5518f` | PASS | 5,294 | 2,097 | 64, 16 skipped |

After the last of these, `b0d0099a` changed the outbox and the files sweep, and two test files. The static gates of every selection, the module generator included, passed again on it (`compose-quick`, a one-off runner of the same setup steps that is not committed).

## Failures, and what was done about them

| Seen in | What failed | Cause | Repair |
|---|---|---|---|
| CI's api job in the runner image, `0fb9df2a` | 1 of 10,780 API tests | A test the review added numbered a model's quota by call. The two documents' events are handled side by side after a response, so both requests could go to one document | The model in the test answers one request per document (`8e56cddf`). With the first request held back, the old test fails and this one passes; with the repair it guards undone, it fails |
| Selections `core` and `no-sentry`, `0fb9df2a` | `ruff` | An import added by the review for a test that leaves with the Sentry pack did not leave with it | Marked as the pack's (`2db30a89`) |
| Integration tests with random delays before every outbox handler and in the model and webhook doubles (uncommitted), 3 rounds on `2db30a89` | 1 test, in 2 rounds; nothing else in 7,407 test runs | A test the review added assumed that one of three events gets the day's one model call; a budget is read before a call and counted after it (documented), so all three can | The test handles one event at a time (`bee5518f`); with the job ignoring what it has not finished, it still fails. Five more rounds of the knowledge base's tests with delays: 111 passed each |
| Selection `no-rag`, `bee5518f` | 1 outbox test | **The product.** A claim written as `UPDATE ... WHERE id IN (SELECT ... LIMIT n FOR UPDATE SKIP LOCKED)` may run its sub-select once per row, so one claim of one event leased several and handled one. The rest waited out the lease (15 minutes), counted a failed attempt, and could end dead without their handler ever running. The planner does this for a table its statistics show as nearly empty. On `main` since the outbox was written (`f0449c88`); the outbox area's review did not find it | Every claim is a materialized CTE: the outbox's two statements and the files sweep's two (`b0d0099a`). Tests force the plan and failed on the old statements; a guard fails any new write of locked rows outside such a CTE. The failed test failed again on the old statement with the statistics of a one-row table, and passes with the new one. An app already running from `main` should update, then look for `dead` events ([operations](../../docs/operations.md#outbox)) and replay those whose `last_error` says the lease expired |
| `pnpm -s test:scripts`, after `b0d0099a` | 1 script test: an offline lock that fails said nothing | `pnpm -s` passes its silence on to every pnpm below it, so a failed step in a copy of the repository had no words, and the compose tool could not name the cause or its remedy | The copy's environment drops the setting, and a program that is killed or silent says how it ended (`75622f74`). The test now runs as under `-s`, and fails without the repair |
| The restore drill's first run | Nothing, but it proved nothing: the tables were empty | The seed refuses to run without `APP_ENV`, as it should | Repeated with the data seeded (the row above) |

## Raised for the owner

The questions about the toolkit features are in [ADR-0009, "Open for the owner"](../adr/0009-toolkit-features.md#open-for-the-owner). The rest of the code raised these. None was decided; what stands follows each.

| Area | Question | What stands |
|---|---|---|
| Billing | Should a refund or a dispute end Pro? | It does not ([limitations](../../docs/limitations.md)) |
| Billing | Under Stripe's flexible billing mode, move to `cancel_at: min_period_end`? | `cancel_at_period_end`, which Stripe still honors |
| Billing | Should the reconciliation also end a deleted user's plan when the cancellation failed on every attempt? | An error is logged, and nothing else ends it |
| Billing and the other older integrations | A feature page to copy each by hand, as the toolkit features have? | `pnpm --silent pack:show <name>` lists its files and settings |
| Identity | With `CLERK_ALLOW_IMPERSONATION=true`, may an impersonator use Checkout and the Customer Portal? | They may; the setting is off by default |
| Identity | Move a merged user's data to the user who remains? | It stays with the deleted row ([operations](../../docs/operations.md)) |
| Agent access | Keep the three subdivision flags in tool results? AGT-07 removes the characters they are made of | Removed there, kept everywhere else |
| Agent access, checks | Log the client of a call refused before the dispatcher; say on a check card what a click will send or spend? | Neither |
| Operations | Alert when `drain-outbox` stops running? | [Operations](../../docs/operations.md) gives the query |
| Supply chain | A release-age limit for Python packages, as the JavaScript ones have? | None |
| Deployment | Vercel picks the patch release of Python | Log `sys.version` once after the first deployment |
| Tooling | A linter and formatter for `scripts/*.mjs`? It is a lint configuration change | None covers them |
| Factory | A `factory retry` before P3; the quick check `heavy` by default; the `limits.*` that no command reads | As built |
| Language models | A repair round for an answer cut at its token limit; Anthropic's beta refusal fallbacks | Neither |

## Not run, and not verified

- **No provider was called**: no language model, web search, page reader, file store, Clerk, Stripe, Resend, Sentry or PostHog. `pnpm verify:sandbox`, `E2E_SANDBOX=1 pnpm test:e2e`, `pnpm test:stripe-sandbox`, `pnpm setup:stripe` and `pnpm check:setup` in any `sandbox` mode: NOT RUN.
- On x86-64, only what CI runs on GitHub ("After the merge"). This record's own Linux runs were on arm64.
- A deployment: NOT RUN. So whether a running app lost events to the old claim, and the repaired claim on a hosted database or behind a pooler: NOT VERIFIED.
- The signed-in pages in a real browser, Safari, Firefox, a phone and a screen reader: NOT RUN.
- A load test: NOT RUN.
- A sandbox probe of the factory's fence with commands that change the machine was refused by the harness: NOT RUN.
- The outgoing webhooks' signature was accepted by the Standard Webhooks reference library for Python, run once by hand on this machine; the script is not committed.
- The unused Teredo and anycast blocks of the address lists, and what a real hosted connection pooler does with the settings: NOT VERIFIED.
