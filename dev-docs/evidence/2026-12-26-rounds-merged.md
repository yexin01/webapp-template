# Evidence: Two Rounds of Features Made One (2026-12-26)

| Field | Value |
|---|---|
| Scope | The integrations round ([its record](2026-12-26-integrations-round.md)) merged into `main`, which already held the second round of toolkit features ([its record](2026-12-26-toolkit-round-2.md)); what was written so that the two are one; a review of the seams; and the runs on the merged tree. The app now has 28 packs |
| Why | The owner asked on 2026-12-26 that everything the two rounds had built be published on one branch, `main`, with nothing in it twice |
| Method | The branch of the integrations round had taken in the second round before it ended, and that merge was the starting point. Three comparisons were then made of what each round had alone, and what either tree had lost was brought back, or is written down here as left out. The round went on while this was done, so its branch was merged three times more. Agents that had written none of it reviewed the seams. The runs are the commands of `pnpm verify` and of CI's jobs |
| Environment | macOS 26.6.2 (Apple M5, 10 CPUs, 16 GB, shared with other work), Node 25.8.2 (CI runs 24), pnpm 10.34.10, uv 0.11.1, Python 3.12.13, Docker 29.8.0 with Compose 5.5.1 and Buildx 0.37.1, PostgreSQL 17.12 with pgvector 0.8.7 from `pnpm db:up` at `127.0.0.1:54329` |
| Integration mode | `mocked` and `local`. **Nothing is `sandbox` or `live`: no provider's account was used.** A few requests with the placeholder keys of the template reached Clerk's API, which refused them ([below](#the-template-as-a-newcomer-finds-it)) |
| Remote actions | None while the checks ran. Reads only: this repository's branches on GitHub, package and container registries, and their advisory services. `main` was then pushed on the owner's word of 2026-12-26 ("just publish everything we did, all the new features etc. into 1 endpoint branch which is main"), three times: at `389052d3`, at `b690d8b6`, and at the commit that brings this record up to date |

## Labels

- `mocked`: a test double or a stub stands in for the provider. It proves behavior against our model of the provider, never connectivity.
- `local`: a command run on one machine against local services. It is not `sandbox`.
- `NOT RUN`: a test or command exists and was not run. `NOT VERIFIED`: no sufficient evidence exists. Neither is PASS.

## What both rounds had built

Where both rounds had built the same thing, the version that was already on `main` is kept: it is the one the published specification describes, and it decides less on the owner's behalf ([ADR-0011](../adr/0011-integrations-round.md#g13--two-rounds-at-once), G13). What went is not lost: it stays in the history at `50728e05`, where it was tested and reviewed twice.

| Built twice | Kept | Not in the tree |
|---|---|---|
| Keys for the app's own API | `api-keys` of the second round: a key only reads, and only on the routes that say so | The other `api-keys`: keys that write, with a scope for each permission; an administrator's view of the members' keys; an address that tells a key what it is; a job that deletes keys long expired |
| Feature flags | `feature-flags` of the second round: rules changed by an operator's command | `flags`: a page for operators, a contract that every app has, a rule that beats every target |
| What search engines read | `seo` of the second round: only the production deployment may be indexed | That half of `site`. Its other half (landing sections, legal pages, footer, web manifest) is the pack `site` |
| Text that a spreadsheet would run as a formula | One rule, `app/kernel/spreadsheet.py`, for the exported rows and the audit log | The audit log's own rule |
| Handing a file to the browser | `lib/save-file.ts` | The audit page's own way |
| The image pins that Dependabot reads | `scripts/pins/Dockerfile`, which Dependabot can update | `.github/pins/Dockerfile`, which it cannot |
| A pinned version of `glob` under Sentry's build plugin | Nothing: the plugin's own range now asks for the repaired version | The override `@sentry/bundler-plugins>glob` |
| After the first merge, on the keys that are kept: the bound on how many are signed in at once, the notice of a new key, the reference of the API | The ones written here (KEY-07, KEY-11, KEY-12), with what the others had and these lacked: more tests, and the chosen organization's ID beside the examples | The others' code and pages |

## The four merges

The integrations round's own commits are in the history of `main`, each as it was made, but for two lines that a tool had added to each message; the author of each is the owner.

| Commit | What it brought |
|---|---|
| `b6a8e1dc` | The round as it stood when the merging began: 371 commits |
| `f7debd79` | 57 more. Among them: the rule for provider addresses, held by the connectors too; no scan of a deleted owner sent to a provider; gates for bursts of reads; a build on Vercel without the relay that Sentry's SDK adds; the merged app walked in its containers; browser tests of what search engines read; a keyboard focus that stays on the page after "Try again"; a word search over the catalogue |
| `ff15b6db` | Nine more: the operators' console waits its turn as the other bursts do, and the local proof of DEC-001 runs again |
| `5472de20` | 75 more. Among them: a uv without known vulnerabilities in CI, the image and the dev container, and an audit that reads its version; a connection place after a response that goes to whoever waited longest; a scan of the history that reads what the resolution of a merge added; commands in the documents that can be pasted into a Mac's terminal; no empty table in an app that left packs out; and tests of some thirty rules that could have been taken out unseen |

## What was written for the merged tree

| Commit | What it does |
|---|---|
| `eeb4549f` | One rule against formulas and one way to save a file, as above. The containers' example settings name the modes of `scholar`, `rerank` and `ocr`, and the scan of the web bundle knows the form of the app's own keys |
| `d1ff4a5f` | A change of a flag's rule for one organization was an audit entry of that organization, so `audit` would have shown its administrators the name of a feature nobody had announced (T-35). It is now an entry of no organization |
| `acadd825` | The guide of `seo` names the DOM package that its tests need: the check of the guides, which the other round had made stricter, asks for it |
| `c08eab8a` | A person is told of a key made in their name (KEY-12) |
| `85ff076e` | That notice cannot be turned off, since whoever holds the open session would do so first (NTF-03). An automated security review of the commit before it had found this |
| `f5cd6ab1` | The page of what a key can call (KEY-11), fitted to the keys that are kept, which only read. An app where no operation takes a key still builds |
| `976de32e` | Requests with keys wait for their turn before they are signed in, on threads of their own, so that however many come, they refuse no request of a signed-in user (KEY-07) |
| `bda4aabb` | The audit log's page says that an operator may have made an entry that names no user |
| `ccc07e9e` | The operations, deployment and integrations guides cover the newer packs, and a test holds the table of log events to the code, both ways |
| `16abcd8c` | The guides, the README, the adopter's entry file and the specification say what the merged tree holds, and every section of a guide is one that the toolkit's MCP server serves |
| `3f6ca041` | One labelled select (`SelectField`) and one time element (`Instant`) in the web kit, where six places had written the first and three features the second, and a test that finds a page's own `<select>` |
| `1d5cfc94` | Git ignores the folder that a browser tool for agents keeps beside a project: it holds a token of that tool |
| `2cc7962d` | Four more places write a moment with that element, and the language models' usage writes its counts in English, as every other page does |
| `430a5e2d`, `4ea7141b` | What Clerk is asked for a key takes nothing from sessions: not their reads, their place in a read, their turn to ask again, nor the wait after a failure (KEY-05). A key that needs no lookup to be refused is refused before it waits (KEY-02) |
| `d8c17c49` | The lookup of a key makes that check itself too, as before `430a5e2d`: a copy of the pack, written by its guide, calls it alone |
| `b690d8b6` | The containers build with an up-to-date Docker ([below](#what-ci-found)) |
| `0b934885` | The report of a dry run of `init-template` is whole when it is read through a pipe, which had cut it after 64 KiB |
| `face281b` | The tests of the link card have the time limit of the other heavy ones: one ran over its five seconds on a busy machine |
| `2571659e` | The containers' guide says how a build reaches a proxy on the same machine. The setting it had named for that is one that an up-to-date Docker refuses. The separate session found this |

## The review of the seams

Two agents that had written none of the merged tree read it at `85ff076e`, each with one half: how the API, its data and its operators' documents fit, and how the web app, the packs and the guides do. A third read `976de32e`, which repairs their first finding, and a separate session read what followed from that, `430a5e2d` and `4ea7141b`. What they found, and what was done:

| | Finding | Done |
|---|---|---|
| High | Requests with keys took the threads and the connections of signed-in users: 40 connections with made-up keys, which cost no account, had 19 of 40 writes answered `503`, and 26 of 30 requests at once with one new key were refused. The integrations round had bounded this for its own keys, and the version that is kept had no bound | `976de32e`: they wait for a turn and are signed in on threads of their own. The same script afterwards: 40 of 40 writes, and every request of the burst |
| High | The memberships of a key's owner, read from Clerk, could take every read that a process may have in flight, and a signed-in user whose own had to be read got `503` | `430a5e2d`: such reads leave some to sessions, and no session waits for one |
| Medium | A read for a key that Clerk refused stopped the membership reads of every session for five seconds; and what keys left free was less than the three requests of one page | `4ea7141b`: a breaker for keys alone, and three reads left. Of the smallest setting, three, one stays with keys: documented |
| Medium | After `430a5e2d` a copy of the keys that was written by the pack's guide took a key on every route: the check of the route had moved out of the lookup, and the guide did not say so. Nothing was open in the app itself, which makes the check first | `d8c17c49`: the lookup refuses alone again, and two tests that travel with the copy hold it |
| Medium | An entry that an operator's command writes names no user, and the audit log's page showed it as "a removed user" | `bda4aabb`: "an operator, or a user since removed", and a test that reads the entries of a key through the log's routes |
| Medium | A copy of `seo` alone (`pnpm pack:take seo`) published a sitemap with the two legal pages of `site` | `16abcd8c`: the guide says to take them out |
| Medium | With `seo`, a search result shows the sentence under the home page's headline, and no check reads it | `16abcd8c`: said in the guide and in the list before a launch |
| Medium | The toolkit's MCP server had no name for a section of the feature flags' guide, so an agent that asked for the parts of the guide never saw it | `16abcd8c`: a part of a section it serves, and a test over every guide |
| Medium | Keys whose owner Clerk must be asked about are refused at once when no read is to spare, and one key gets no more than two sign-ins at a time, whatever its limit. With unusual pool sizes, many requests of real keys make sessions wait | Documented in the limitations, the operations guide and the pack's guide |
| Low | A key on a route that takes none, and a mistyped one, waited for a turn before the `401` that needs no lookup; and no test measured how long a turn is waited for | `430a5e2d` |
| Low | A key's miss used up its owner's claim to ask Clerk again, so their session got `404` in an organization they had just joined | `4ea7141b` |
| Low | The documents did not say what an organization's administrators read in the audit log about their members' keys, nor where the end of a personal key is found | `bda4aabb` |
| Low | The operations guide lacked five log events, three kinds of write, a leaked key and how long keys stay; the deployment guide the two settings of the keys | `ccc07e9e`, with a test that holds the log events to the code |
| Low | KEY-01 said that turning keys off stops them "at once"; the setting is read at the start. The guide said that Clerk is not asked without a secret key; only the tests run without one | `ccc07e9e`, `4ea7141b` |
| Low | A labelled select was written in six places, in three heights, and a time element three times | `3f6ca041`: both are made once in the web kit. The six were then looked at in Chromium at 1280 and 320 pixels, on a page made for that and thrown away |
| Low | ADR-0011 and ADR-0010 held statements that the merge had made untrue; the specification's table of the product lacked five packs; the entry files, the README and three limitations were behind | `16abcd8c`, and the commit of this record |
| Low | The operators' commands for dead events were not among those tested with the database down | `ccc07e9e` |
| Low | KEY-05 said that a read for a key keeps no session from one of its own. One that answered does, for 30 seconds, as a read for the session itself would: until then the owner gets `404` in an organization they have just joined and not switched to | The commit of this record: said in KEY-05, the limitations and the integrations guide |
| Low | The audit log's guide still said that an operator's rule of a flag for one organization is listed in that organization's log, which `d1ff4a5f` had ended | The commit of this record |

They found the rest sound, and ran for it: nine selections with packs of both rounds (21 static steps and 828 to 952 web tests each), `pack:take` for the 23 packs that have a guide, the toolkit's MCP server, 643 API tests at the seams, 305 of the scripts' and 293 of the API's unit tests; for the turns, 4,500 requests with random cancellations and timeouts, after which every place had come back.

Faults were planted in the two repairs of the reads, one at a time, and the tests noticed each: 8 of 8 in `430a5e2d`, 13 of 13 in `4ea7141b`. The separate session planted 23 of its own in the three repairs. 21 were noticed, and the other two change nothing that can happen in the app.

## The template as a newcomer finds it

The same separate session then followed the README and the guides, and nothing else, in a fresh clone of `ff15b6db`. It made four apps, started each and used it, without an account at any provider. The app with `api-keys` first ran with the placeholder keys that the template ships, and asked Clerk's API a few times with them: it was refused, and the app answered `503`. From then on stand-ins of its own answered for the providers.

| Packs asked for | What was done | What came of it |
|---|---|---|
| Clerk, Stripe, Sentry | The quick start | As written: without Clerk's keys `pnpm dev` stops with the message that the guide shows, and `pnpm dev:api` serves |
| `api-keys`, `audit`, `notifications` | The whole life of a key on a running API: made, used, refused where it should be, brought to its limit, revoked by the operator's command | As written, with the notice and the audit log's entries. No part of a key was in the log |
| `docker`, `backoffice` | The containers, the scheduler, `check-config`, the commands for dead events, the operators' console | As written: the stack was healthy after 112 seconds, and the console answered `404` until `DIAGNOSTICS_OPERATOR_IDS` named the user |
| `connectors`, `nlp`, `ocr` | The guide's examples; a picture uploaded and read in the background; the assistant, with two tool servers written for the test, one of each revision of the protocol that the pack speaks | As written: the example of the guide answered what the guide prints, the setup check said which two tools are not offered and why, and a tool not declared read-only was never called |

In all four, `pnpm init-template` took 31 to 41 seconds, `pnpm bootstrap` 3 to 5 and the database 8, and `pnpm check:setup` passed. What it stumbled over was cosmetic: a heading with nothing under it in the containers' example settings when no pack with a mode is chosen, and a second empty line in documents where a pack's lines were taken out. It ran neither `pnpm verify` in the four apps nor a browser signed in against Clerk.

It also made an app without `api-keys`: nothing about keys is left in the code that signs a user in, and the static checks pass.

## The runs

Every result but CI's is `local`, with every provider `mocked`. A run names the commit whose files it ran on. `face281b` holds the whole tree: after it only words were changed, in `2571659e` and in the commit that brings this record up to date.

| Check | Result | Files of |
|---|---|---|
| `pnpm verify`: `api-tests` | PASS: 18,342 passed, 11 skipped (9 of the Stripe sandbox suite, 2 that only Linux can run), 23m54s beside other runs | `face281b` |
| `pnpm verify`: `api-lint`, `api-format`, `api-imports`, `api-migrations`, `api-types`, `api-audit` | PASS | `face281b` |
| `pnpm verify`: `web-format`, `web-lint`, `web-types`, `web-tests` | PASS: 4,174 tests | `face281b` |
| `pnpm verify`: `contracts`, `contracts-compat` | PASS: no breaking change against `389052d3`, which had been compared with `0c59c79b`, the `main` before the merge, in the same way | `face281b` |
| `pnpm verify`: `packs`, `placeholders`, `links`, `scripts-tests`, and the API's tests of the feature guides | PASS: 868 tests of the scripts, 201 of the guides | the commit that brings this record up to date |
| `pnpm verify`: `build`, `audit-self-test`, `web-audit`, `licenses-self-test`, `licenses`, `secrets-self-test` | PASS | `face281b` |
| `pnpm verify`: `e2e` (account-free, Chromium, desktop and mobile) | PASS: 126 passed, 16 skipped (the sandbox tier) | `face281b` |
| `pnpm verify`: `init-template`, `factory-tests` | PASS: 608 factory tests | `face281b` |
| `pnpm verify`: `new-module` | PASS: the whole API and web suites with three generated modules in them, 24m28s | `face281b` |
| `pnpm verify`: `secrets` | SKIPPED: gitleaks is not installed. gitleaks 8.30.1 in a container without network read every commit after `0c59c79b`: no leak | the commit that brings this record up to date |
| `pnpm test:recipe` | PASS | `face281b` |
| `pnpm test:supabase` | PASS: 3,706 passed, 10 skipped, on `supabase/postgres:17.6.1.106` | `face281b` |
| `pnpm db:restore-drill`, from a copy of its script with only the names of the database and of the dump changed, on a scratch database with all 37 migrations, the seed and an API key | PASS: 31 tables, with their rows, owners, privileges and policies as they were | `d8c17c49` |
| `pnpm test:docker` | PASS: 80 checks; the stack was built, started, restarted and removed | `face281b` |
| The same on Docker Engine 28.0.4 with Compose 2.38.2 and Buildx 0.39.1, the versions of GitHub's runners, in a container | PASS: 78 checks (there two services are one image) | `b690d8b6` |
| `pnpm test:vercel-build` | PASS: 15 checks of the packaged output, on this machine; nothing was deployed | `face281b` |
| CI on GitHub, on Linux: 36 jobs | FAIL: 35 jobs passed, and the containers' failed ([below](#what-ci-found)) | `389052d3` |
| The same | Waiting for runners when this was written: Dependabot's pull requests of that evening were before it. `NOT RUN` until then | `b690d8b6` |
| `pnpm test:compose --selection core --e2e --install` | PASS, 27 steps: 4,726 API, 1,718 web, 58 browser and 590 script tests | `85ff076e` |
| `pnpm test:compose --selection no-api-keys --e2e --install` | PASS, 27 steps: 17,782 API, 3,965 web, 106 browser and 624 script tests | `85ff076e` |
| `pnpm test:compose --selection readme-example --e2e --install` | PASS, 27 steps: 5,549 API, 2,145 web, 64 browser and 609 script tests | `85ff076e` |
| `pnpm test:compose --selection no-notifications --e2e --install` | PASS, 27 steps: 17,995 API, 4,097 web, 108 browser and 625 script tests | `2cc7962d` |

Before the last merge, trimmed copies had a quick check on this machine: a copy is made as `pnpm test:compose` makes it, and that command's static steps, web tests, script tests, footprint, links and contract run on it. In place of the whole API suite it runs the tests of the architecture and of how the app is put together, and it leaves out the build, the browser tests and the generated module. 23 selections passed: `no-ocr`, `no-backoffice`, `no-connectors`, `no-nlp` and `no-docker` at `430a5e2d`; `core`, `readme-example`, `no-api-keys`, `no-seo`, `no-feature-flags`, `no-first-steps`, `no-import-export`, `no-mcp`, `no-audit`, `no-site`, `no-notifications`, `no-outgoing-webhooks`, `no-stripe`, `no-sentry`, `no-posthog`, `no-resend`, `no-llm` and `no-files` at `d8c17c49`. In `no-scrape` one web test ran over its time limit on the busy machine; alone it took a third of it, and `face281b` raises the limit. The other six did not have the quick check: by then CI had passed every gate on all 30.

Two runs failed on the way, and are repaired: the whole API suite on `eeb4549f` had one failure of 18,204, the guide of `seo` that `acadd825` corrects; and CI's containers job, which the next section is about.

## What CI found

CI ran this tree on Linux for the first time at `389052d3`, the commit that added this record. 35 of its 36 jobs passed: the API, Supabase's image, the web app, the deployment's configuration, the scan for secrets, and all 30 selections of packs with every gate. One failed: the containers' job, which had never run on GitHub before. It had two causes, and `b690d8b6` repairs both:

| Cause | Repair |
|---|---|
| Since version 0.38, Buildx refuses to read a build secret's file outside the project unless it is told that it may, and Compose does not tell it (2.38.2 and 5.5.1 were tried). `docker/compose.yaml` had `/dev/null` stand for "no extra certificates", so nobody with an up-to-date Docker could build the stack. The machine of these runs has Buildx 0.37.1, which does not ask | An empty file of the project, `docker/no-extra-ca`, stands for it. A unit test holds that, `pnpm test:docker` builds once without a bundle, and the guide says to keep a company's bundle in the project |
| With Docker 28 the jobs and the API are one image under one ID. The check of the stack lists the images by ID, kept the last name of each, and then did not find the API's | It keeps the first. The fault was the check's: the images were right |

Both were seen here, on the versions of GitHub's runners, before the repair and not after it.

CI on `b690d8b6`, with both repairs: [36 of 36 jobs passed](https://github.com/yexin01/webapp-template/actions/runs/52002484361), the containers' among them. CI on what came after it is in [the next record](2026-12-26-joined-app-reviews.md#after-the-push).

## What was not run

- The sandbox tier: `NOT RUN`. `pnpm verify:sandbox`, `E2E_SANDBOX=1 pnpm test:e2e` and the Stripe sandbox suite need the owner's provider accounts and word (DEC-006). So no page behind the sign-in was seen in a browser with a real session; the tests render those pages with a stub of the API.
- `pnpm test:compose`, every gate, for the selections not named with it above: `NOT RUN` on this machine. CI ran every gate on all 30, as the table says.
- CI on the commit that brings this record up to date: `NOT RUN` when this was written. It runs with the push.
- The local proof of DEC-001 on this machine: `NOT RUN`. The integrations round ran it again on Linux ([its record](2026-12-26-integrations-round.md)).
- Anything `live`: `NOT RUN`. Nothing was deployed.

## For whoever still has the old branch

The commits of the integrations round were written again before they entered `main`: two lines that a tool had added to each message were taken out, and every author is the owner's identity. Their files are the same, commit by commit. Do not merge the old branch (`claude/inspiring-wright-le1mp0`) again: Git would take its commits for new ones. Go on from `main`: what the branch held beyond the fourth merge was put there afterwards ([the next record](2026-12-26-joined-app-reviews.md#how-this-came-to-main)), and the branch on GitHub now is `main`.
