# Evidence: Dependabot's Open Pull Requests (2026-12-26)

| Field | Value |
|---|---|
| Scope | The ten pull requests of Dependabot that were open on the evening of 2026-12-26 (#29, #43, #46, #49, #50, #52, #53, #54, #55, #56), and #57, which followed #56 that night |
| Why | The owner asked on 2026-12-26 that they be worked through |
| Beside it | The owner had the Python image (#53, #54) and the npm group (#56) taken in another session at the same time, and that change reached `main` first ([its record](2026-12-26-python-and-web-updates.md)). Both had arrived at the same versions, the same lockfile and the same images. This record has what that one lacks: a rule for errors that repeat, tests in three files repaired that a slow connection failed or emptied, #57, and a trial of what has to wait |
| Method | For each: the age of the release, its notes, what changed in its source, what the template reads of it, and why its checks failed. What is not 15 days old was not installed (SEC-04). One exception: Supabase's image ran once in a container of its own, as a trial |
| Environment | One Linux container (x86-64, 4 CPUs, 15 GB). Node 24.24.0, pnpm 10.34.10, uv 0.13.14, Python 3.12.16, PostgreSQL 17 with pgvector, Docker 29.10. Playwright 1.66.0 drove Chromium revision 1243, the one on this machine; it comes with revision 1259, which CI downloads |
| Integration mode | `mocked` and `local`. **Nothing is `sandbox` or `live`: no provider was called** |
| Remote actions | Reads: this repository's pull requests and CI runs, the npm and PyPI registries, Docker Hub. On the owner's word, the push to `main` that carries this record. No comment on a pull request, and none merged |

`mocked`, `local` and `NOT RUN` mean what [the review's record](2026-12-25-adversarial-review.md#labels) says.

## The pull requests

| Pull request | Update | Outcome |
|---|---|---|
| #29, #43 | pnpm/action-setup 6.1.1, pydantic 2.14.4 | On `main` since the owner's update of the same day. Closed |
| #53, #54, #56 | Python 3.12.16, and the npm group | On `main` ([the other record](2026-12-26-python-and-web-updates.md)). Closed |
| #57 | `@clerk/nextjs` 7.15.0, `@clerk/backend` 3.39.0, `@clerk/clerk-js` 6.50.4, `@clerk/testing` 2.3.19 | **Taken here**, 15.0 days old. Resolved with pnpm, seven packages move, all of them Clerk's; Dependabot's own lockfile moves 33 more, which this update does not need. On the server two things changed: the middleware can publish APIs under `/.well-known/poppy.json`, which the app does not ask for, and Clerk's cookie that counts redirects is `Secure` on https. The rules that the guides describe read the same: the handshake's, the proxy for a `*.vercel.app` address, and that `@clerk/nextjs` reads no `CLERK_JWT_KEY` |
| #46 | mypy 2.5.0 | **Waits** until 2026-12-31 |
| #50 | ruff 0.17.8 | **Waits** until 2027-01-01 |
| #49 | stripe 17.2.0 | **Waits** until 2027-01-01, and for the owner's run of `pnpm test:stripe-sandbox`, which needs a Stripe test key: the release moves the Stripe API version to `2026-12-16.endive` |
| #55 | squawk-cli 2.76.0 | **Waits** until 2027-01-06, and needs a change in `.squawk.toml` and in the test that guards it ([below](#what-waits)) |
| #52 | Supabase's PostgreSQL image, 17.6.1.106 to 17.12.0.013 | **Waits** until 2027-01-07, and has to change four files, not one ([below](#what-waits)) |

## An error that repeats

The web SDK 11.27.0 of Sentry drops an error that repeats the one before it. The other record says why it did not before, and had an operator count in the server's log. Its rule goes further than that, though:

| Seen, with a stub in Sentry's place | The SDK's rule | The app's own (`apps/web/src/lib/sentry-repeats.ts`) |
|---|---|---|
| The same error, for as long as nothing else fails | One event, however long it lasts: a page that keeps failing looks repaired | One a minute, as for the API's log lines |
| Five equal errors in Chromium, the first report of which was lost | None arrived: an error counts as sent before it is | The second arrived |
| Three different failures with one and the same cause | One event: only the innermost cause is compared | Three: every cause is compared |
| The test on `/integrations`, pressed again | The page showed an event ID that Sentry never received | Each press is an error of its own |

The decision is [ADR-0011](../adr/0011-integrations-round.md), G11, item 14. An error thrown in the web proxy is no event in Sentry at all, and with tracing on its message is on the request's span; that is older, and `docs/limitations.md` says so now.

**Paths.** The filter that keeps a stranger's path out of the web proxy's transaction knew that transaction by its marks: an operation, a type or a name. For a method that the SDK has no name for (`PROPFIND`, `LOCK` and others) and for a refused `/_next/data/<anything>.json` none of them held, and the path was sent, with 11.26.0 as well. Nor did it know the two pages with which Next.js answers a failure: `/500`, when the API does not answer the web server, and `/_error`, for a path with a broken `%` escape, which the SDK made the transaction's name. There is one rule now: a request's transaction that names no route of the app sends no path. And the target of `OPTIONS *<anything>` is no longer taken for a part of the host, on the web server and in the API.

Seen on a production build with a stub in Sentry's place: of 21 requests that no route answers, each with a marker in its path, five left the marker in what "Sentry" got before the change, and none after it. A page and a route handler that fail keep their own route's name and path, as they should.

## Tests that failed at random

A failed check of #46 was not mypy's. 146 failed jobs of CI since 2026-12-25 were read for tests that fail without a cause in the change: there were three. Two had been repaired before (`a8b38b65`, `ccf6613f`). The third is repaired here: `test_api_keys_bursts.py` set the wait for a connection to one second, to see a key refused after it, and a signed-in request in the same test had to open its connection within that second too.

Eighteen test files of the API shorten that wait or fill the pool. They ran with every new connection 1.2 s slower: 382 tests passed and 12 failed. Ten of the twelve are the tests of database faults. Five of these test the wait for a connection itself and need one within the second. The other five test something else and had the short wait only from a shared helper: they have 10 s now. One, of the after-response dispatch, has two seconds, holds with connections 0.9 s slower, and is left. The last had a fault of its own and is repaired: `test_llm_usage.py` sent a crowd of requests away before it had gathered.

Some that passed were no better. Thirteen more cases of database faults expect a `503`, for a session that the server ended or for a commit that never completes. A connection that comes too late gives the same `503`, so with connections 1.2 s slower these passed even when the rule they test was taken out of the code. They get their connection first now, or have 10 s.

The repaired tests pass with connections 1.2 and 3 s slower, where only the five of the wait itself fail. They fail when their rule is broken, those thirteen with slow connections too; the one of the burst also when a key waits twice as long as it should.

## What waits

The checks of Dependabot's own branches, on GitHub's runners. None of these versions was installed here.

| Pull request | Checks of its newest commit | To do when it is old enough |
|---|---|---|
| #46, mypy | 38 of 40 passed. The two others failed for causes of `main` that are repaired since: the containers' check at that commit, and the random test above | Merge it once its checks are green again |
| #50, ruff | 39 of 40 passed; the containers' check failed for the same cause | The same |
| #49, stripe | 24 of 24 passed, on `main` of 2026-12-25 | `pnpm test:stripe-sandbox` first, and the checks again on today's `main` |
| #55, squawk-cli | 9 of 40 passed. A new rule, `dropping-foreign-key-constraint`, flags one statement of a merged migration, `20261031000070_billing_customer_relink.sql`, which cannot be edited (MIG-01) | The change below, which is the owner's to apply (`AGENTS.md`, rule 7). The checks pass with it and squawk 2.75.0; with 2.76.0 it is `NOT RUN`. 2.77.0 is out already and will take its place |
| #52, Supabase's image | 7 of 40 passed: a test holds the image to the places that use it, so no job ran on the new one | Move `scripts/pins/Dockerfile` and the default image of `scripts/test-supabase-image.mjs` together, and with them what `docs/limitations.md` and `docs-notes/db.md` say of the image. The script's comment has to change as well: it says that the image still has the crash on `GRANT … TO CURRENT_USER`, and the new one does not (tried); `test_migration_grants.py` keeps that rule. The template works on the new image: [the trial](#checks) |

For #55, in `.squawk.toml` at the end of `excluded_paths`, and in `apps/api/tests/unit/test_migration_lint.py`, which holds that list to the migrations written before the lint (`git apply` takes it):

```diff
diff --git a/.squawk.toml b/.squawk.toml
index efea6ed0..358c9409 100644
--- a/.squawk.toml
+++ b/.squawk.toml
@@ -29,3 +29,5 @@ excluded_paths = [
   "*20261015000005_membership_reconcile_rotation.sql",
   "*20261015000006_assert_runtime_roles.sql",
+  # Linted when it was written; a rule squawk got in 2.76.0 (dropping-foreign-key-constraint) flags it since.
+  "*20261031000070_billing_customer_relink.sql",  # pack:stripe
 ]
diff --git a/apps/api/tests/unit/test_migration_lint.py b/apps/api/tests/unit/test_migration_lint.py
index c98b88d0..a3b157c6 100644
--- a/apps/api/tests/unit/test_migration_lint.py
+++ b/apps/api/tests/unit/test_migration_lint.py
@@ -51,7 +51,13 @@ def test_a_reviewed_exception_passes_the_lint(planted: Path) -> None:
 
 
+# Linted when they were written, and flagged by a rule squawk got later: an applied migration takes no comment (MIG-01).
+FLAGGED_LATER = [
+    "20261031000070_billing_customer_relink.sql",  # pack:stripe
+]
+
+
 def test_only_migrations_from_before_the_lint_are_excluded() -> None:
-    """A new migration is never skipped by an exclusion pattern: the patterns name the old files exactly."""
+    """A new migration is never skipped by an exclusion pattern: the patterns name the files exactly."""
     excluded = [line.split('"')[1] for line in CONFIG.read_text(encoding="utf-8").splitlines() if '.sql"' in line]
     older = [m.path.name for m in migrations.discover() if int(m.version) < LINTED_FROM]
-    assert sorted(pattern.removeprefix("*") for pattern in excluded) == sorted(older)
+    assert sorted(pattern.removeprefix("*") for pattern in excluded) == sorted([*older, *FLAGGED_LATER])
```

For the owner to decide: Dependabot waits 15 days for npm packages only ([ADR-0006](../adr/0006-owner-answers-round-adopted-decisions.md), S1, item 6), and three days, its own default since July 2026, for everything else. So it proposes Python packages, actions and images that may not be taken yet, and a newer release takes their place before they may: five of these ten could not be taken for that reason. The same `cooldown` for `uv` and `github-actions` in `.github/dependabot.yml` would end that for packages and actions, whose security updates it does not hold back. For images it has a price: a build that only brings fixes would wait as well, and whether Dependabot sends security updates for images could not be read here (GitHub's documentation was out of reach).

## The two reviews

Two reviewers who had not written the change each got half of it: the rules for Sentry with the Clerk update, and the tests with this record and the specification. Before `main` moved, two others had reviewed the line that this one came from; what they found is in it.

| Review | Critical | High | Medium | Low |
|---|---|---|---|---|
| The rules for Sentry, and the Clerk update | 0 | 0 | 1 | 9 |
| The tests, this record and the specification | 0 | 0 | 1 | 8 |

Both mediums are above: the paths that `/500` and `/_error` still sent (the second reviewer found `/500` as well), and the thirteen tests that a slow connection emptied. All nineteen are repaired. Of the low ones, these changed what the code does:

- on the edge runtime a lost report counts as sent, because the SDK answers there before it has sent one: without that, no repeat would ever be held back;
- an event with neither a message nor an exception never counts as a repeat;
- a report that Sentry refuses counts as sent, or a wrong DSN would be asked again for every error. One that was lost, or that Sentry was too busy to take, does not.

The others corrected documents and tests: what a repeated error object does, which errors a server's output holds, versions, this record's counts, and a patch in it that `git apply` refused.

## Checks

All `local`, with every provider `mocked`.

| What | On | Result |
|---|---|---|
| `pnpm verify`, all 28 steps, in parts | `dee054e6`, a local commit: the change as reviewed and repaired. After it only this record changed | PASS: 18,353 API tests, 9 skipped; 4,241 web tests; 870 of the scripts; 590 of the factory, 18 skipped; 126 browser tests, 16 skipped (signed in); three generated modules. The browser tests first stopped at a port that a program of this session held, and passed once it was free |
| `pnpm test:supabase` on Supabase's newer image, `17.12.0.013` by digest: a trial, the pin did not move | `6687af9e` | PASS: 3,707 database tests passed, 10 skipped, which need a superuser; the migrations, the roles and the startup check as well |
| CI on GitHub | `3cd8b300`, the commit that adds this record (this row was filled in on 2026-12-27) | PASS, all 36 jobs ([run 52036423822](https://github.com/yexin01/webapp-template/actions/runs/52036423822)), and CodeQL |

## Not run

- `pnpm test:stripe-sandbox`, `pnpm verify:sandbox`, `E2E_SANDBOX=1 pnpm test:e2e` and every check against a provider: `NOT RUN`.
- The signed-in pages against Clerk with the new packages: `NOT RUN`. The browser tests that need it are among the 16 skipped.
- mypy 2.5.0, ruff 0.17.8, stripe 17.2.0 and squawk-cli 2.76.0 on this machine: `NOT RUN`, by SEC-04.
