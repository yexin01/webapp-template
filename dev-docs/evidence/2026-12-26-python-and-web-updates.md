# Evidence: Python 3.12.16 and the Web Packages That Turned 15 Days Old (2026-12-26)

| Field | Value |
|---|---|
| Scope | The Python release the template runs on, and the npm versions that were too young for the refresh earlier that day |
| Why | The pull requests Dependabot opened after the refresh: #53 and #54 (the Python image) and #56 (npm) |
| Method | Applied by hand on one tree and tested together, not by merging Dependabot's branches: #53 and #54 move the image alone, and the tests hold every place that names the release to one value. For each package: the release notes, the difference between the two installed versions, and what the template reads of it |
| Environment | macOS 26.6.2 (Apple M5, 10 CPUs, 16 GB, shared with other work), Node 25.8.2, pnpm 10.34.10, uv 0.13.14, Python 3.12.16 (uv's build), PostgreSQL 17.12 with pgvector 0.8.7 |
| Integration mode | `local`, providers `mocked`. Nothing is `sandbox` or `live` |
| Remote actions | None. Reads only: GitHub, the npm, PyPI and Docker registries |

`mocked`, `local` and `NOT RUN` mean what [the review's record](2026-12-25-adversarial-review.md#labels) says.

## Python 3.12.13 to 3.12.16

3.12.14 to 3.12.16 are security releases (2026-08-12, 2026-10-01 and 2026-10-25). What they repair in the parts of the standard library the API uses:

| Repaired | Where the API uses it | Could it be reached? |
|---|---|---|
| libexpat, 2.7.4 in the image of 3.12.13 and 2.9.0 in that of 3.12.16: 26 published vulnerabilities, 23 of them in the library | Files (Office, OpenDocument, EPUB) and sitemaps | One changed a text. In a UTF-16 part, half of a character pair took the next character with it: "price ?100 euro" was read with another sign in place of "?1". The file is now refused as damaged. The slow inputs need a document type, which both readers refuse at its first word: measured, no time. No harm was shown from the others |
| `unicodedata.normalize`: time that grew with the square of a run of combining marks (160,000 marks: 10.7 s, now 0.005 s) | Searches, DOIs, citation keys, the assistant's addresses | No: each text is held to its bound, or its runs of marks shortened, before it is normalized |
| `zipfile`: a small member compressed with bzip2 or LZMA could fill the memory | Files | No: the reader takes only stored and deflated members |
| `html.parser`: slow on a tag that never ends, fed in pieces | Files, scraped pages | No: a page's unfinished tag is bounded, and a file is read whole, within its time bound |

So the reason is not a hole that was open. It is that this parser reads strangers' files, and a release with 23 known vulnerabilities in it should not.

What it asks of a developer: uv 0.13.6 or newer, once. An older one stops at `pnpm bootstrap` with "No interpreter found for Python 3.12.16" and says to update uv (seen with 0.11.1). `apps/api/.python-version` still says `3.12`, so the deployment platform's own release is as it was.

## The npm versions

| Package | From | To | Published | What changes for the template |
|---|---|---|---|---|
| `@sentry/nextjs` | 11.26.0 | 11.27.0 | 2026-12-11 | Two things, below |
| `@clerk/nextjs` | 7.13.0 | 7.14.0 | 2026-12-11 | Nothing it uses: new preview components. The automatic proxy, the handshake's rule and the import of a key are the same lines as before |
| `@clerk/clerk-js`, `@clerk/backend`, `@clerk/testing` | 6.50.2, 3.38.0, 2.3.17 | 6.50.3, 3.38.1, 2.3.18 | 2026-12-11 | An accessible name for the QR code of an authenticator app |
| `posthog-js` | 1.458.7 | 1.458.9 | 2026-12-11 | Nothing it uses |
| `@playwright/test` | 1.65.2 | 1.66.0 | 2026-12-10 | A newer Chromium for the browser tests, fetched once with `pnpm --filter web exec playwright install chromium`; `pnpm verify` stops and says so |

**The Sentry SDK names the proxy's transaction after a route.** `middleware GET` is now `middleware GET /sign-in/[[...sign-in]]` when the path fits a route of the app. It is the route's pattern, never the path. The rule that keeps paths out of that transaction knew it by three marks, the exact name among them. The SDK's operation, another of the three, still caught it, so no path was sent; the name's form is brought up to date all the same, and `Next.request` is added, the request Next.js puts around a proxy that runs apart from the page (`apps/web/src/sentry.unmatched.ts`).

Seen in a production build whose reports went to a stub on this machine: ten requests, each with a marker of its own in the path, the query, a header and a cookie. The proxy's transactions were named `middleware GET`, `middleware GET /dashboard`, `middleware GET /sign-in/[[...sign-in]]` and the like. No marker of a query, a header or a cookie was sent, and a path only with two of them, one that a page answered and one forwarded to the API, in the same places as with 11.25.0.

**The Sentry SDK drops an error that repeats the last one.** It was meant to before. It compared with an event that this app's own hooks had changed since, so it never found a repeat between two requests. Three tests of the web app found it: each raised the same error. An operator therefore counts in the web server's log, not in Sentry, as for the API ([operations](../../docs/operations.md#incident-response)).

## The license check

Its exception for `tzdata` is gone, and with it the remark each run made that the exception matched nothing. The package was installed on Windows only, so its license could not be read elsewhere. Since python-dateutil 4.0.0, taken in the refresh earlier that day, it is installed everywhere, and its license (Apache-2.0) is read like any other. The owner has one exception less to review (the plan's §23, step 5).

## Not taken

A version is taken once it is 15 days old (SEC-04).

| Pull request | Update | Why not |
|---|---|---|
| #55 | squawk 2.76.0 | Published on 2026-12-22 |
| #52 | `supabase/postgres` 17.12.0.013 (the test image) | Published on 2026-12-23 |
| #46, #50 | mypy 2.5.0, ruff 0.17.8 | 15 days old on 2026-12-31 and 2027-01-01 |
| #49 | stripe 17.2.0 | The owner's call: first `pnpm test:stripe-sandbox`, which needs a Stripe test key |

## Checks

`local`, providers `mocked`, on Python 3.12.16. The long runs were made with this change on `ce1b9a9d`. `main` moved on by two small commits meanwhile, to `6687af9e`. What those touch ran again on top of them: the rows that say so.

| Run | Result |
|---|---|
| `pnpm verify`, its 28 steps run in parts | 27 passed: API tests 18,345 with 11 skipped (9 need a Stripe sandbox, 2 need Linux), web tests 4,208, scripts 870, factory 608, browser tests 126 with 16 skipped (signed in), the module generator, `init-template`, the build and the static checks among them. The contract has no breaking change. `secrets` was SKIPPED (gitleaks is not installed on this machine); the scan below stands in for it |
| On `6687af9e` again: the steps `web-format`, `packs`, `contracts`, `contracts-compat`, `scripts-tests`, `init-template`, `placeholders` and `links` | 8 passed |
| On `6687af9e`: `pnpm test:recipe` | Passed |
| On `6687af9e`: `pnpm test:compose --selection core --e2e --install` | PASS. API tests 4,733 passed, 8 skipped; web tests 1,746; browser tests 58, with 10 skipped |
| `pnpm test:docker` | 80 checks passed, with the images built on Python 3.12.16, for arm64 |
| `pnpm test:supabase` | 3,707 passed, 10 skipped |
| `pnpm test:vercel-build` | 15 checks passed. Local packaging only; nothing was deployed |
| The README's quick start in a new copy with every pack, with uv 0.13.14 | `init-template`, `bootstrap` (it fetched Python 3.12.16), `db:up`, `db:migrate` and `check:setup` passed. `pnpm dev` stopped and asked for Clerk's keys, as the guide says |
| Audits | No known vulnerability in the production packages of npm and PyPI, no malware; 69 advisories in development packages (74 before). Licenses: 151 npm and 40 PyPI packages allowed |
| Secret scan of these commits and of the tree: gitleaks 8.30.1, the image the pre-commit hook pins, in a container with no network | No leak |

## Not run

- GitHub's CI on this change, and with it every other selection of packs: NOT RUN. It starts with the push.
- Every check against a provider, `pnpm test:stripe-sandbox` and `pnpm verify:sandbox` among them: NOT RUN.
- The proxy on Vercel, where Next.js would put its request around it: read in Next.js 16.5.1 and tested through the real SDK with a request of that shape, NOT VERIFIED on a deployment.
