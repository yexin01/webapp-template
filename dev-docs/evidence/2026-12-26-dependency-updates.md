# Evidence: Open Branches and Dependency Updates (2026-12-26)

| Field | Value |
|---|---|
| Scope | Every branch, local and on GitHub, and the ten Dependabot pull requests open on 2026-12-26 |
| Why | The owner asked on 2026-12-26 to check every branch, merge into `main` the ones that are needed and close the others |
| Method | Each branch compared with `main` by its commits. For each update: the release notes, the package's age, and what the template reads of it. The updates were applied by hand on `adv`, not by merging Dependabot's branches, so that they were tested together |
| Environment | macOS 26.6 (Apple M5, 10 CPUs, 16 GB, shared with other work), Node 25.8.2, pnpm 10.34.9, uv 0.11.1, Python 3.12.13, PostgreSQL 17.12 with pgvector 0.8.7 |
| Integration mode | `local`, providers `mocked`. Nothing is `sandbox` or `live` |
| Remote actions | None while the checks ran. Afterwards, on the owner's word, `main` was pushed and three old branches were deleted ("After the push"). Reads only: GitHub's public API, the npm and PyPI registries |

`mocked`, `local` and `NOT RUN` mean what [the review's record](2026-12-25-adversarial-review.md#labels) says.

## The pull requests

A version is taken once it is 15 days old (SEC-04). A security release does not wait.

| Pull request | Update | Outcome |
|---|---|---|
| #42 | actions/setup-node 5.0.0 to 7.2.0 | Taken. From version 6 on it caches for npm only; the comments that explained the old behavior say so |
| #41, #29 | astral-sh/setup-uv 10.4.2, pnpm/action-setup 6.1.1 | Taken |
| #27 | github/codeql-action 4.39.7 (`init` and `analyze`) | Taken at 11 days old: a security release (GHSA-r4rr-x8p7-qv2x) |
| #43 | pydantic 2.14.4 | Taken |
| #44 | squawk-cli 2.75.0 | Taken |
| #48 | The npm group, 19 packages: Next 16.5.1, Clerk (`@clerk/nextjs` 7.12.4), Sentry 11.25.0, PostHog 1.458.3, Vitest 5.1.2, Playwright 1.65.2, Prettier 3.10.2 and others | Taken, with `@clerk/clerk-js` **6.50.2** in place of 6.50.1: the installed Clerk SDK was made with 6.50.2, and `next-config.test.ts` refuses an older one |
| #46 | mypy 2.5.0 | **Open.** 15 days old on 2026-12-31 |
| #50 | ruff 0.17.8 | **Open.** 15 days old on 2027-01-01 |
| #49 | stripe 17.2.0 | **Open, the owner's call.** It moves the Stripe API version to `2026-12-16.endive`. First `pnpm test:stripe-sandbox`, which needs a Stripe test key |

Two changes came with the npm group. The overrides for `@clerk/backend` and `@clerk/shared` are gone from `package.json`: the versions they held back are no longer in the tree. And viem 2.58.10 with ws 8.23.1 ends the advisory GHSA-37g9-w4hg-h9qr, which was in development packages only.

## What the updates change for the template

| Package | Read in its source | Consequence |
|---|---|---|
| `@clerk/backend` 3.37.0 | It imports an RSA key of any size. Up to 3.28 it could read only a 2048-bit one | None: both apps still take only the key as Clerk issues it (2048 bits). [Limitations](../../docs/limitations.md) says when to change that |
| `@clerk/backend` 3.37.0 | The rules on the `cat` header and on the handshake redirect | Unchanged, and the guides name the new version |
| `posthog-js` 1.458.3 | New options | Off by default. The properties that carry an address are still stripped of their query |
| `next` 16.5.1 | A new package, `@next/safe-image-optimization` 0.0.5 | Vercel's, MIT, published with an attestation |

## The branches

| Branch | What it holds | Outcome |
|---|---|---|
| `adv` (local) | The last record of the review, the check of the Claude setup, these updates | Merged into the local `main` by a fast-forward, then closed with its worktree |
| 19 branches `adv-*` (local) | The parts of the review of 2026-12-25. Nothing that `main` lacks | Closed |
| `r2` and 13 branches `r2-*` (local) | The second round of toolkits, still being built and checked by another session | Kept. That session merges them |
| `claude/template-readiness-audit` (GitHub) | Nothing that `main` lacks | Not needed. Deleted ("After the push") |
| `claude/dependency-updates`, `claude/deps-verified` (GitHub) | One commit each: earlier forms of `10dbdfe4`, which is in `main` | The same |
| Ten Dependabot branches (GitHub) | The pull requests above | Dependabot closes what `main` holds ("After the push") |

## Checks

`local`, providers `mocked`.

| Run | Result |
|---|---|
| `pnpm verify`, its 28 steps run in parts | 26 passed: web tests 3,023, scripts 683, factory 608, browser tests 78 with 16 skipped (signed in), the module generator, `init-template`, the build and the static checks among them. The API tests: the next row. `secrets` was SKIPPED (gitleaks is not installed on this machine); the scan below stands in for it |
| The API tests | 10,825 passed, 11 skipped, 2 failed: two guides still named the old Vitest. With the guides corrected, the whole suite passed in the module generator's copy of the tree, which adds three modules to it |
| The web tests, first run, on a machine with about five running programs for each processor | 2 of 3,023 failed. Both measured the clock. They measure processor time or wait longer now, and the second run passed |
| `pnpm test:compose --install`, selection `core` | PASS. API tests 4,475 passed, web tests 1,672 |
| The same, selection `no-llm` | PASS. API tests 8,426 passed, web tests 2,553 |
| `pnpm test:recipe` | Passed |
| `pnpm test:vercel-build`, telemetry off | 15 checks passed. Local packaging only; nothing was deployed |
| What the web server sends to Sentry, before and after: a production build of each, ten requests that carried a marker in the path, the query, a header and a cookie, and a stub in Sentry's place (a one-off script, not committed) | The same fields in both. No marker of a query, a header or a cookie arrived. The path arrived only where a route or a rewrite had matched it, as [ADR-0006](../adr/0006-owner-answers-round-adopted-decisions.md) has it |
| Secret scan of the commits since `b707dea9` and of the tree: gitleaks 8.30.1, the image the pre-commit hook pins, in a container with no network | No leak |
| Audits | No known vulnerability in the production packages of npm and PyPI, no malware; 74 advisories in development packages (75 before). Licenses: 151 npm and 41 PyPI packages allowed |

## After the push

On 2026-12-26 the owner was asked whether to push `main` and delete the three old branches on GitHub, and answered "continue". `main` went from `b707dea9` to `1004dc5f`. The last commits of the deleted branches: `91ad2917` (`claude/template-readiness-audit`), `31906280` (`claude/dependency-updates`) and `f81b9c5d` (`claude/deps-verified`).

| Check on `1004dc5f`, on GitHub's runners (Ubuntu 24.04, x86-64), providers `mocked` | Result |
|---|---|
| [CI](https://github.com/yexin01/webapp-template/actions/runs/51933203257), 23 minutes | **19 of 20 jobs passed**, so the new versions of the actions work on a runner. The selection `no-rag` failed in one API test, `test_the_spared_connection_is_counted_per_thread_and_in_work_run_unattributed` |
| [CodeQL](https://github.com/yexin01/webapp-template/actions/runs/51933203264) | Passed. Its alerts need a sign-in and were not read |

The API job and the 14 other selections passed the same test, and it has nothing to do with the knowledge base. Its weakness was its own: it set a wait to half a second to see it run out, and that wait covered what had to succeed as well, the opening of the first connection. With every new connection made 0.6 s slower, it fails here too. The job's log needs a sign-in and was not read, so a slow connection on the runner is the likely cause, not one that was seen.

Repaired in `ccf6613f`: only what must be refused gets the short wait. The test passes with connections 3 s slower, and still fails when any of the three rules it guards is broken. Twelve test files shorten a wait for a connection or hold a pool's connections. They were run with every new connection 0.6 s or 1.2 s slower: two more tests had the weakness, with one second, and are repaired too; the tests of database faults still need a connection within one second, which is what they test. The selection `no-rag`, run here as on GitHub (`pnpm test:compose --selection no-rag --install --e2e`): PASS, API tests 10,247, web tests 2,879, browser tests 76. It began before the last of the three tests was changed; that file and the other one passed afterwards, 81 tests. CI on the repair: passed on `0c59c79b`, with the second round of toolkit features on top ([its record](2026-12-26-toolkit-round-2.md#after-the-push)).

Dependabot closed #41, #42 and #48 within minutes. #27, #29, #43 and #44 are still open although `main` holds them: Dependabot closes such pull requests on its weekly run. #51 is new, eight npm updates that are 15 days old now.

## Not run

- `pnpm test:stripe-sandbox`, `pnpm verify:sandbox` and every check against a provider: NOT RUN.
