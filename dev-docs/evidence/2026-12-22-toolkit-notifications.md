# Evidence: the notifications pack (2026-12-22)

Scope: the pack `notifications` (NTF-01 to NTF-06, design §11 of the toolkit features, ADR-0009 F13), on branch `toolkit-notifications`, made from `a49859a`, with `toolkit` merged up to `21a8fbe`. Every result here is `local`: there is no provider. One machine (macOS), PostgreSQL 17 in Docker.

## Runs

The finished tree is `0a83425`; the commit that adds this record changes documents only. Since `dd18dee`, where the long runs were made, only one web test fixture and two planning documents changed: nothing of the API. `PYTEST_XDIST_AUTO_NUM_WORKERS=2`; `heavy` is the program's queue of two places.

| Command | Result |
|---|---|
| `heavy pnpm verify:quick` at `dd18dee` | API lint, format, import contracts, migration lint and types: PASS. API tests: 5507 passed, 9 skipped (the Stripe sandbox suite). Web format and lint: PASS. **Web types: FAIL**, so the web tests and the pack footprint did not run: a fixture of the accessibility states lacked the new `org_id`. Fixed in `612efd3`. |
| Through `heavy` at `0a83425`: `pnpm --filter web format:check`, `lint`, `typecheck`, `test`, and `pnpm check:packs` | All PASS. 2114 web tests passed; the footprint is clean (753 files, 1897 markers). |
| `heavy pnpm test:compose --selection no-notifications` at `dd18dee` | PASS. API tests 5462 passed, 12 skipped; web tests 2054 passed; script tests 528 passed; build PASS. The five operations of the pack leave with `API_VERSION` raised. Browser tests SKIPPED (not asked for). |
| `heavy python3 -I prove.py` at `612efd3` (a script of this lane, not committed: it takes every code block of the guide's "From a module of your own", applies it to a fresh copy of the tree made with `pnpm new:module digests`, and runs the guide's own commands) | 178 passed; Ruff clean. |
| `pnpm contracts:check`, `pnpm check:links` at `0a83425` | Up to date; every link resolves. |

## Earlier runs of this lane

- A full `pnpm verify` at `555775a` FAILED in the API tests (1 failed, 5385 passed, 9 skipped; the steps after them did not run): the pack counted its own-account routes as routes of a personal context, and `POST /notifications/read-all` and `PUT /notifications/preferences/{kind}` did not declare the `400` they answer to a body that is not UTF-8. Both are fixed in `80b7bde`.
- `cd apps/api && APP_ENV=test uv run python -m app.cli job prune-notifications`, at `555775a`, against a database of this lane with four seeded notifications: the read one of 91 days and the unread one of 366 days were deleted, the read one of 89 days and the unread one of 364 days stayed. The database was then dropped.
- Each guard taken out in turn, at `555775a`, the file restored after each: the lock per user, the strictly later `created_at`, the switch of a kind, the deleted-user check, the membership check, the bound of "mark all as read", the user and the membership in the select policy, and the column grant. Each of the nine made a test fail.
- The bell and the page, as rendered states from the component tests' tools with `globals.css` and the pack's CSS module, were looked at in the gstack browser at 1280 and 375 pixels, light and dark (dark by applying the media query's rules, not by the browser's colour scheme). This found "99+" covering the bell's icon, which was moved. The rows' workspace words came later and were not looked at this way.
- What the review found in the code was reproduced by tests that failed before the fixes: a cancellation that takes effect recorded no change of plan; a notice announced by the bell was lost when a mark was answered before the list was read; a failed read was not tried again; a notification named no organization.
- The review found that the guide's recipe ("From a module of your own") did not work as written: it imported an event it did not define and left out `WORKER_EVENT_TYPES`. Proving the corrected recipe in a copy of the tree showed two more faults, fixed too: `pnpm new:module reports` is refused, so the example is now `digests`; and a module with a handler fails a second pinned list (`test_composition_contributions.py`: the unit tier and the integration tests of events, jobs and contracts in that copy: 1 failed, 4256 passed), which the guide now names.

## Not run

- A browser signed in against Clerk: the bell and the page were never used in a running app by a signed-in person.
- `pnpm verify` on this tree (the controller runs it on `toolkit`). Of the steps it has beyond `verify:quick`, only the contract and link checks were run on the complete tree. The dependency audits, the licence checks, the script and factory tests, the template-initialization and generator checks, the build and the secret scan of the whole history were not; the trimmed copy above ran its own build, script tests and generator step.
- `pnpm test:compose` for any selection but `no-notifications`, and the browser tests (`--e2e`).
- A deployment, and Vercel Cron calling `prune-notifications`.
