# Evidence: Two Reviews of the Joined Application (2026-12-26)

| Field | Value |
|---|---|
| Scope | Two adversarial reviews of the application after the integrations round and the second round of toolkit features had become one, what they repaired, and the runs on the result. How the two rounds were joined, and what was left out, is [the record before this one](2026-12-26-rounds-merged.md) |
| Why | The owner asked on 2026-12-25 that every point be reviewed and tested and that two adversarial reviews come before a push to `main`, and on 2026-12-26 that all the work stand in one line on `main`, with none left in other branches |
| Method | Ten reviews, five in each round, by agents that had written none of what they read. Each had one question, a worktree and a branch of its own, showed a fault by running it, and repaired what was contained; what would change a decision was reported. The second round's reviewers had other questions than the first's. Each repair was taken over commit by commit, and the gates ran again on the result |
| Environment | One Linux container (x86-64, 4 CPUs, 15 GB), shared by up to six agents. Node 24.24.0, pnpm 10.34.10, uv 0.13.14, Python 3.12, PostgreSQL 17 with pgvector, Docker 29.10 with Compose 5.8.1, and with 2.38.2, the version of GitHub's runners, for the last check of the containers |
| Integration mode | `mocked` and `local`. **Nothing is `sandbox` or `live`: no provider was called** |
| Remote actions | Reads: this repository's branches and CI runs, package and container registries and their advisory services, and the release of Compose that GitHub's runners have. Then `main` was pushed, on the owner's word, and the old branch set to it. Nothing was deployed or published |

## Labels

- `mocked`: a test double or a stub stands in for the provider. It proves behavior against our model of the provider, never connectivity.
- `local`: a command run on one machine against local services. It is not `sandbox`.
- `NOT RUN`: a test or command exists and was not run. `NOT VERIFIED`: no sufficient evidence exists. Neither is PASS.

## How this came to `main`

`main` took the branch of the integrations round in four merges. The fourth (`5472de20`) brought what the first of these reviews had repaired, and a part of the second. What was left, 20 commits, most of them repairs of the second review, was then put on `main` one after the other, without a merge commit, each with its author and its date. The two lines that a tool had added to their messages were taken out, as before. The old branch held nothing more that `main` lacked, and was set to `main`.

## What changed

| Commit | What it does |
|---|---|
| `3496d092` | The worker's connections after a response are given in the order in which they were asked for. One account with a backlog of webhook deliveries could keep them from everyone else, and another user's file stayed unread until the daily job |
| `bf0684b2` | The pass after a response names at most 100 of the request's events in each claim. It had named them all each time, so an import of 10,000 rows held the pass for 398 seconds, and now for 51 |
| `bda8466c`, `45114387` | uv 0.13.14 wherever it is pinned: 0.11.1 has three advisories, and the audit had not looked at uv itself. A test holds the workflow with the database owner's password to the same pin |
| `3b0fbdf4`, `c8cc85b0`, `b6daf5a2` | The secret scan of the history reads what the resolution of a merge conflict added, and fails when git does. The first form of this repeated each branch's findings under the merge commit; the second does not, and an older git has a way of its own |
| `8d55960c` | The scan of the web bundle finds a secret that is JSON as a build writes it |
| `fb2c5499` | The image builds leave out logs and browser recordings, which git ignores because they can hold tokens |
| `40d22d17`, `93af6c89`, `db1758d5` | The commands of the documents can be pasted into a Mac's terminal: zsh passes a comment behind a command on as arguments, which stopped the quick start at its first command. A placeholder no longer opens a quote, and the block that turns a flag on for everyone says so first |
| `2de0b9d1` | The app's name for search engines is found in a Next.js app without a `src` folder |
| `5dfa5427`, `aeafa49f` | Two guides name the tables that the copied SQL reads |
| `d31936ac`, `d0cb8e2e`, `410aed08`, `f937aaf4` | A generated panel's heading is the module's name in words; a dry run of `init-template` says that nothing was written; the prompt for a new app says that `pnpm dev` needs Clerk's keys; the toolkit's MCP server finds a feature asked for by its name |
| `107644c3`, `d7f85e44`, `9f213fba`, `02e1713b`, `00c79027`, `8e2af3d1` | Every signed-in page places its heading and its cards alike, no word leaves its box on a phone, a select has the page's font, two notifications of one title sound different to a screen reader, and two errors say what could not be read |
| `5104b068`, `e7a9a614`, `2da35c88` | An adopter is told that the licence of their own code is theirs to choose and every file that names one, that the containers' check is one to require before a merge, and under which licences the images' other software stands |

The other commits are tests, for rules that could be taken out without any test noticing (review E), and sentences of the guides.

## The first review

| Area | Question | Findings (critical, high, medium, low) | Answer |
|---|---|---|---|
| A, the join | Is anything lost, doubled or half done between the two rounds, and is each repair since right? | 0, 0, 0, 2 | Nothing was lost or doubled. "Try again" on the API keys page and on the note about reading scans dropped the keyboard's focus (`94983e1f`). A database at the migrations of `0c59c79b` takes the three new ones in order |
| B, who may do what | Can anyone do or see something they should not? | 0, 0, 0, 1 | No: 153 routes as 16 callers, 43 routes with others' identifiers, the database without the application, the assistant, the search and MCP. A limitation understated what an impersonated session can do to a webhook endpoint, where impersonation is allowed (`d00f2460`). A doubt it left was a fault: a scan whose owner was deleted while it waited was still sent to the text recognizer (`8c42ed05`) |
| C, any combination | Does every combination of packs give an application that is whole, and nothing more? | 0, 0, 1, 6 | Yes, as far as it was run ([below](#combinations-that-ci-does-not-run)). On the branch it read, a list of expected handlers lacked the one that tells of a new API key, so one test failed in every new app with `api-keys`; on `main` the list had it from the start (`c08eab8a`). The others were an empty table and heading in the documents of a small app, guides that spoke of packs an app may lack, and two rules that no test held |
| D, the newcomer | Can an agent that knows nothing get what its user asked for, and is what it reads true? | 0, 0, 3, 6 | Yes, after the repairs. It made a research portal with ten packs and a module of its own and ran it in containers, took features into a FastAPI and a Next.js project that somebody else had written, and brought an app made from the template up to date with the guide's commands. The search pages did not build in a Next.js app without `src/` (`2de0b9d1`), and two guides did not name the tables that the copied SQL reads (`5dfa5427`, `aeafa49f`) |
| E, the tests | Would the tests notice if the joined code were wrong? | 0, 0, 5, 27 | Not always. 357 rules were taken out or weakened, one at a time: the tests noticed 299 and said nothing about 58. A test now holds 36 of those. 22 are left without one: numbers, wording and order, rules that a second layer holds too, and some that change nothing. The code was right wherever a test was added |

## The second review

| Area | Question | Findings (critical, high, medium, low) | Answer |
|---|---|---|---|
| F, load and failure | What happens when two things happen at once, when something stops half way, and when there is much more of it? | 0, 0, 1, 0 | One thing grew with the square of its size: the pass after a large import. With a million audit entries and 100,000 rows of each other kind, lists read a handful of buffers. A provider ten seconds slow made no other page wait. Bursts of 100 get some `503` where the documented bounds say so. What stops half way was read, not run |
| G, the screen | Is the whole application good for the person in front of it, as one product? | 0, 0, 0, 10 | Mostly. 23 signed-in pages at 320, 768 and 1280 pixels have one heading, pass axe and do not scroll sideways. Six small faults are repaired, four are written down in [the limitations](../../docs/limitations.md#follow-ups-in-the-code) |
| H, what is published | Is there anything in the repository, its history, its packages or its images that should not be public, or that harms whoever uses it? | 0, 0, 1, 7 | No secret and no personal data. The scan of the history had a gap, and three advisories stood against the pinned uv. Left as they are: two older versions of a plan name folders of the machine that the agents worked on |
| I, the repairs | Does each repair hold when it is attacked? | 0, 0, 2, 4 | Those of the running application do. Five others were half done or brought a fault of their own, and are repaired: the scan of the history, the step about the licence, the pin of uv in one workflow, and two blocks of commands. More than half were judged by reading the change and its test, not by an attack |
| J, an attacker with an account | What can a signed-in user with an organization, an API key and an agent get, break or make expensive? | 0, 0, 1, 1 | No way was found to another tenant's data, to a request at a private address, or past a spending budget; part of it was judged by reading. One account could starve the others of the worker's connections. Not repaired: the events of one account's large import make those of others wait, which the threat model (T-34) and the limitations say |

## Combinations that CI does not run

Review C, `local`; the counts are its own, on the branch from `87b5ebe4` on. CI runs every gate on thirty selections; these are others.

| What | Gates | Result |
|---|---|---|
| 71 selections: each of the 28 packs alone, 13 chosen by hand, 30 at random. Every pair of packs is together in at least one | footprint, no import of a removed package, the API's import, contract and web types made again, ruff, test collection, links, an empty database migrated and planned, the settings check, a start and `GET /api/v1/health`. No test and no type check | 71 PASS |
| each of the 28 packs in an app that keeps only it and what it requires | the tests the pack owns or has a part in, and the web types | 28 PASS (API 24,746 and web 8,497 tests, a file with parts of several packs counted once for each) |
| `clerk,app-search,first-steps,import-export` | every gate but `e2e` and `init-template` | PASS (API 5,521, web 2,063 and scripts 590 tests) |
| `clerk,api-keys,audit` | the same, without the module generator | PASS (API 5,082, web 1,897, scripts 590) |
| `clerk,mcp,audit,backoffice` | the same, without the scripts' tests | PASS (API 6,010, web 1,801) |
| `clerk,seo`; `clerk,site` | build and browser tests | PASS (70 and 66 passed, 10 skipped each) |
| `docker,nlp` | `pnpm test:docker` in the trimmed app | PASS, 65 checks |
| an app made from `main` (`0c59c79b`) with nine packs and a module of its own, brought to this tree by the guide's steps with four packs more | `verify:quick` | one conflict, which the guide's table names; API 11,256 passed and 2 failed, both the template's own and repaired since; web steps NOT RUN |

## The runs

All `local`, with every provider `mocked`, on 2026-12-26. "The line" is these commits on `b690d8b6`, before `main`'s fourth merge. What was pushed, `5861b7cd`, has the same application code. It differs from the line in eight files, by what that merge and the commits after it hold: the words of two guides, the README and two comments, the time limit of one web test, and a repair of the report of `init-template` with its test.

| What | On | Result |
|---|---|---|
| 24 steps of `pnpm verify`: format, lint and types of both apps, the web app's tests, build and browser tests, the tests of the scripts and of the factory, packs, contract, licences, advisories, links, `init-template`, and the secret scan of the whole history | the line, but for one line of an API test | PASS: 4,200 web tests; 126 browser tests, 16 skipped, which need Clerk; 869 tests of the scripts; 590 of the factory, 18 skipped |
| The whole API suite | the line before its last repair | **1 failed**, 18,345 passed, 9 skipped. The list of expected handlers had the one of a new API key twice, once under a name that `main` had changed. That line is out |
| The whole API suite again, the import contracts and the migrations | the line | PASS: 18,347 passed, 9 skipped |
| A module made by `pnpm new:module`: lint, types, import contracts, its own tests, and those that list every route, page and handler | the line | PASS: 382 API and 269 web tests |
| `pnpm test:docker` with Compose 2.38.2, built as GitHub's runners build | the line | PASS: 80 checks |
| 14 steps of `pnpm verify` again: format, lint, types, packs, contract, links, the tests of the scripts, `init-template`, and the secret scan of the whole history. With them every API test that reads a document or covers what the 20 commits change, and the web tests of the pages they change | `5861b7cd` | PASS: 870 tests of the scripts, 4,868 of the API, 404 of the web app |
| CI on GitHub | the commit that adds this record | `NOT RUN` when this was written: it runs with the push |

The `new-module` step of `pnpm verify` makes three modules and runs every test of both apps with them. Here one was made and the tests above were run; CI runs the whole step, as it does the thirty selections of packs, the API on Supabase's image, the Vercel configuration and the guide's worked example. [The record before this one](2026-12-26-rounds-merged.md#the-runs) has all of these on `face281b`, which lacks only the 20 commits.

## After the push

`main` was `ce1b9a9d` after the push and `a4053768` 22 minutes later, with the format of what `init-template` writes. CI ran on neither: each waited until a newer push took its place. On both it would have failed. A new test asks every signed-in page for its heading, and the page of the guide's worked example had none: `pnpm test:recipe`, run on another machine (macOS, `local`), failed on `a4053768`. `6687af9e` gives the page its heading.

| Check on `6687af9e`, on GitHub's runners (Ubuntu 24.04, x86-64), providers `mocked` | Result |
|---|---|
| [CI](https://github.com/yexin01/webapp-template/actions/runs/52014510317), 36 minutes | **36 of 36 jobs passed**: the API, Supabase's image, the web app with the module generator and the worked example, the deployment's configuration, the containers, the scan for secrets, and every gate on all 30 selections of packs |
| CodeQL | Passed. Its alerts need a sign-in and were not read |

The runner builds the container images for x86-64, as the machine of this record did. For arm64 they were built and checked on the Mac of [the record before this one](2026-12-26-rounds-merged.md#the-runs).

## What was not run

- **No provider was called**: `pnpm verify:sandbox`, `E2E_SANDBOX=1 pnpm test:e2e`, `pnpm test:stripe-sandbox`, `pnpm setup:stripe` and `pnpm check:setup` in any `sandbox` mode are `NOT RUN`. They need the owner's accounts and word (DEC-006).
- **A deployment**, on Vercel or of the containers on a host behind a TLS proxy: `NOT RUN`.
- **The signed-in pages against Clerk**: `NOT RUN`. Review G looked at them in Chromium with a stand-in for the sign-in. Safari, Firefox, a phone and a screen reader: `NOT RUN`.
- **Of review E**, 137 of the 171 changes prepared last: the rules of `scholar`, `rerank`, `nlp`, `first_steps`, `features/site` and `features/seo`, and 13 of 21 of `app_search`. Nothing is claimed about them.
- **Of review F**: a process or a connection stopped between two writes, a slow or absent database, a slow file store or tool server, a job run twice at once.
- **Of review G**: where the keyboard goes after a row is deleted, after a failed save and after "Load more"; going back, a second tab, a changed organization, a session that ends under a filled form.
- **Every gate on a combination of packs that CI does not run**, but for the three in the table above.
- **The local load runs** PERF-03, PERF-04 and PERF-06: `NOT RUN` again. The machine was shared.
