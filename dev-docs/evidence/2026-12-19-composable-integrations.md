# Evidence: Composable Integrations, the Final Runs (2026-12-21)

| Field | Value |
|---|---|
| Scope | The work that makes the template's optional integrations selectable (REPO-14, [ADR-0007](../adr/0007-composable-integrations.md)), on the local branch `composable-integrations`: 29 commits on `main` at `8c22fa9`, from 2026-12-19 to 2026-12-21, 304 files (+16916/-7246). This record holds the final runs, all on 2026-12-21 between 22:19 and 23:14 (UTC+1). They ran on `c0c3763`, the branch's last commit at the time of those runs, with a clean working tree, except these: one run of the DEC-001 proof on `main`'s `8c22fa9`, two more on this record's first commit `60ffa9b`, whose code is `c0c3763`'s, and [this record's own checks](#this-records-own-checks). The record's [last section](#after-the-final-reviews-fix-wave-2026-12-22) holds later runs, after the final review's fix wave, on `89950bb` (2026-12-22). After the runs came this record, pointers to it in the specification (D-005, the §21 rows of MIG-01 and REPO-14, and §23's list of records) and a line in `AGENTS.md`, which change text only |
| Why | The work's last step: every gate on the complete template, every supported selection with the browser tests, and the checks that the work changed but had not run since |
| Method | Each command ran once, one at a time: never two test suites or two selection runs at once. The test counts were compared with the complete template's. For that, copies trimmed by `pnpm init-template --with` (no install, no generated module) had their API tests collected and their web tests run, so the tests each pack takes are counted by file. These copies were then deleted. A failure was not rerun unless it was a known flake, and none was, with one exception: the DEC-001 proof ran twice more, to tell a flake from a regression ([below](#the-dec-001-proof)) |
| Environment | macOS (arm64, 10 CPUs), Node 25.8.2, pnpm 10.34.9, uv 0.11.1, the API's Python 3.12.13 virtual environment, Docker 29.8.0. PostgreSQL 17.11 from `pnpm db:up` at `127.0.0.1:54329`. Supabase's image `public.ecr.aws/supabase/postgres:17.6.1.106`, already present. The pinned Vercel CLI 65.9.0 for `vercel build`. gitleaks not installed; its pinned image is present in Docker. No `.env` in the working tree |
| Integration mode | `mocked` (test doubles, locally generated key pairs and loopback stubs for every provider; clerk-js blocked in the browser tests) and `local` (commands on this machine, against local services). **Nothing is `sandbox` or `live`: no provider was contacted.** |
| Remote actions | None. Nothing was pushed, deployed or published, and nothing on GitHub changed. Reads only: the package registries (the installs and locks of `--install`, the dependency audits' advisory services, and the installs inside `vercel build`). One `vercel --version` of the globally installed CLI (59.17.0, not the pinned one), to note the versions, ran without `VERCEL_TELEMETRY_DISABLED=1`, so it may have sent an anonymous usage event. No credential and no project were involved. Every other Vercel command ran with telemetry off |

## Labels

- `mocked`: a test double stands in for the provider. It proves behavior against our model of the provider, never connectivity.
- `local`: a command run on one machine against local services. It is not `sandbox`.
- `NOT RUN`: a test or command exists and was not run. `NOT VERIFIED`: no sufficient evidence exists. Neither is PASS.

## Results

### The complete template

| Check | Command | Result | Label |
|---|---|---|---|
| Full gate | `pnpm db:up && pnpm verify` | **PASS**: 26 steps passed, 1 skipped (`secrets`: gitleaks is not installed), in 4 min 47 s.<br>- API: 5092 passed, 9 skipped (the Stripe sandbox suite, which needs keys), 81 warnings ([below](#warnings)). "Checked that every (operation, status) pair of packages/contracts/openapi.json was answered by a test: 128 pairs." mypy: no issues in 115 files. Import contracts: 8 kept. squawk: no issues in 15 files.<br>- Web: 77 files, 2039 passed.<br>- Footprint check (`packs`): passed.<br>- Scripts: 595 passed.<br>- Contract compatibility: OK against the merge base `8c22fa9`, no breaking change (`info.version` stays 0.2.0).<br>- Template initialization (`init-template`): passed in 24 s.<br>- Generated modules (`new-module`): passed in 2 min 21 s.<br>- Build: 9 static pages, and the bundle scan found none of 8 server-only values.<br>- API audit: no known vulnerabilities. Web audit: no known vulnerability in 277 production package versions of 270 packages, and no malware; 74 advisories in development-only packages reported, not failing.<br>- Licenses: 147 npm and 40 PyPI packages; the evaluator's self-test, 42 cases.<br>- End-to-end: 64 passed, 14 skipped (the signed-in sandbox specs).<br>- Secret scanner self-test: 64 samples flagged, 96 quiet | `local`, `mocked` |

### Each supported selection

`pnpm test:compose --selection <preset> --e2e --install`, for each preset of `SELECTIONS` in turn (`scripts/lib/packs.mjs`), with `--keep` on `no-mcp` only. `--install` locks and installs from the registries, because the offline lock lacks some package metadata. Every preset passed all 27 gates: copy, init, lock, install, format, module, contracts, commit, api-lint, api-format, api-types, api-imports, api-migrations, api-tests, module-tests, web-types, web-lint, web-format, web-tests, links, footprint, build, e2e, scripts-tests, contracts-compat, placeholders, init-template. The eight runs took 19 min 20 s together. The CI job `compose` has no measured duration, so these local times are the only figure for its `timeout-minutes`.

| Selection | Packs kept | Time | Contract | API passed, skipped (warnings) | Web | End-to-end passed, skipped | Scripts | The generated module's own tests (API, web) |
|---|---|---|---|---|---|---|---|---|
| The complete template (`pnpm verify`, above) | all six | — | 0.2.0 | 5092, 9 (81) | 2039 | 64, 14 | 595 | — |
| `core` | none | 1 min 54 s | 0.3.0: 10 operations went, 11 breaking changes acknowledged | 3219, 5 (5) | 1562 | 58, 8 | 495 | 36, 34 |
| `no-stripe` | sentry, posthog, resend, llm, mcp | 2 min 11 s | 0.3.0: 9 operations went, 10 breaking changes | 4506, 3 (5) | 1866 | 58, 8 | 495 | 37, 34 |
| `no-sentry` | stripe, posthog, resend, llm, mcp | 2 min 29 s | 0.3.0: the value `error_reporting` left the diagnostics key, 1 breaking change | 4955, 12 (80) | 1863 | 64, 14 | 512 | 37, 34 |
| `no-posthog` | stripe, sentry, resend, llm, mcp | 2 min 34 s | 0.3.0: the value `analytics` left the key, 1 breaking change | 5073, 12 (81) | 1997 | 64, 14 | 512 | 37, 34 |
| `no-resend` | stripe, sentry, posthog, llm, mcp | 2 min 33 s | 0.3.0: the value `email` left the key, 1 breaking change | 5039, 12 (81) | 2073 | 64, 14 | 512 | 37, 34 |
| `no-llm` | stripe, sentry, posthog, resend, mcp | 2 min 35 s | 0.3.0: `run_llm_check` went, 2 breaking changes | 5030, 12 (81) | 2054 | 64, 14 | 512 | 37, 34 |
| `no-mcp` | stripe, sentry, posthog, resend, llm | 2 min 35 s | 0.2.0: the contract did not break | 4276, 12 (81) | 2073 | 64, 14 | 512 | 36, 34 |
| `readme-example` | stripe, sentry | 2 min 27 s | 0.3.0: `run_llm_check` went, 2 breaking changes | 4019, 12 (81) | 1978 | 64, 14 | 512 | 36, 34 |

All `local`, `mocked`.

### Why the counts differ

A copy's suites hold the complete template's tests, less those of the packs it removed, plus the tests of the module that `pnpm new:module` generates in each copy.

**API.** The template collects 5101 tests (5092 passed and 9 skipped). The generated module adds 36 tests of its own, 37 when `mcp` is kept (its agent tool), and 7 cases of the architecture and row-level security sweeps: 43 or 44. Removing a pack alone takes:

| Pack | From the files it owns | From its marked regions in other test files | Together |
|---|---|---|---|
| stripe | 606 in 23 files (9 of them the sandbox suite) | 30: `test_events.py` 5, `test_sentry_tracing.py` 4, `test_thread_budget.py` 4, `test_request_scope.py` 3, `test_rls.py` 2, `test_platform_config.py` 2, and one each in 10 other files | 636 |
| sentry | 162 in 11 files | 16: `test_telemetry_wire.py` 6, `test_config_cases.py` 4, `test_redaction.py` 2, `test_platform_config.py` 2, `test_config.py` 1, `test_doctor.py` 1 | 178 |
| posthog | 48 in 3 files | 12: `test_config_cases.py` 8, `test_platform_config.py` 2, `test_config.py` 2 | 60 |
| resend | 89 in 2 files | 5: `test_platform_config.py` 2, and one each in `test_doctor.py`, `test_composition_contributions.py`, `test_modules.py` | 94 |
| llm | 95 in 6 files | 8: `test_composition_contributions.py` 2, `test_platform_config.py` 2, `test_thread_budget.py` 2, `test_modules.py` 1, `test_perf_harness.py` 1 | 103 |
| mcp | 850 in 9 files | 6: `test_composition_contributions.py` 5, `test_modules.py` 1 | 856 |

Each preset adds up, for example `no-mcp`: 5101 - 856 + 43 = 4288 = 4276 passed + 12 skipped. `readme-example` removes four packs: 60 + 94 + 103 + 856 = 1113, and 5101 - 1113 + 43 = 4031 = 4019 + 12. `core` removes 1920, seven fewer than the six packs alone (1927): a few tests sit in the marked regions of two packs. 5101 - 1920 + 43 = 3224 = 3219 + 5. The `no-mcp` copy ran 5066 → 4250 when its pack was finished; the same removal gives 5092 → 4276 now.

**Web.** The generated module adds 34 tests in every copy. Removing a pack alone takes:

| Pack | From the files it owns | From its marked regions | Together |
|---|---|---|---|
| stripe | 110 in 5 files (the billing feature's tests) | 97: `lib/api/client.test.ts` 37, `a11y-states.test.tsx` 30, `lib/env.server.test.ts` 7, `ui/site-header.test.tsx` 4, and 19 in 9 other files | 207 |
| sentry | 180 in 9 files | 30: `sdk-loading.test.ts` 11, `lib/env.server.test.ts` 6, `a11y-states.test.tsx` 4, `next-config.test.ts` 4, `lib/env-cases.test.ts` 4, `lib/env-example-parity.test.ts` 1 | 210 |
| posthog | 29 in 11 files | 47: `sdk-loading.test.ts` 16, `lib/env.server.test.ts` 13, `lib/csp.test.ts` 8, `lib/env-cases.test.ts` 8, `a11y-states.test.tsx` 2 | 76 |
| resend, mcp | none: neither has web code | none | 0 |
| llm | 10 in 1 file | 9: `a11y-states.test.tsx` 8, `features/workspace/workspace.test.tsx` 1 | 19 |

For example `no-stripe`: 2039 - 207 + 34 = 1866. `core` removes 511 (one fewer than the packs alone): 2039 - 511 + 34 = 1562.

**End-to-end.** Without `stripe`, 6 fewer pass and 6 fewer skip, in each of the two browser projects (desktop and mobile): `billing.spec.ts`, which stripe owns, has 3 signed-in sandbox tests, and `http.spec.ts` checks 3 protected pages that stripe marks (`/billing`, `/pro`, `/billing/success`).

**Scripts.** Every copy loses the template's own tooling: `check-packs.test.mjs` (62 tests) and `compose.test.mjs` (20), and the test of `verify.test.mjs` that checks the `packs` step, in a template-marked region: 595 → 512. Without `stripe`, also `dev-stripe.test.mjs` (8) and 9 tests in stripe-marked regions: 495.

### Warnings

The template's 81 API warnings are two warnings from dependencies, none from this repository's code:

- 5 `StarletteDeprecationWarning` ("Using `httpx` with `starlette.testclient` is deprecated"), raised when FastAPI's `fastapi/testclient.py` is imported. A parallel run counts it 5 times, a serial one once.
- 76 `DeprecationWarning` from httpx (`httpx/_models.py:408`, "Use 'content=<...>' to upload raw bytes/text content"): 48 in `test_stripe_adapter.py`, 27 in `test_stripe_setup.py`, 1 in `test_server_error_reporting.py`. Stripe's SDK (16.0.1) raises it: its `HTTPXClient` passes the encoded form body to httpx as `data=`. The repository only chooses that client (`stripe.HTTPXClient` in the billing adapters). Turning the warning into an error makes the SDK's call fail inside the adapter, which reports `stripe_error`.

So a copy with stripe and sentry has 81. `no-sentry` has 80, because the one in `test_server_error_reporting.py` goes with sentry's file. Without stripe, 5 remain (`core`, `no-stripe`). The generated module's own run has 1, the Starlette one.

### Skips

- **The template: 9.** The Stripe sandbox suite (`tests/sandbox/test_stripe_lifecycle.py`), which runs with `STRIPE_SANDBOX_TESTS=1` (`pnpm test:stripe-sandbox`).
- **Every copy: 3 more.** The DEC-001 proof's tests in `test_perf_harness.py` skip with "proofs/dec-001 was deleted", because `pnpm init-template` removes `proofs/` with the template's records. So a copy with stripe skips 12, the 9 and the 3. A rerun of the `no-mcp` copy's API suite with `-rs` listed exactly these 12.
- **Without stripe: 3** (`no-stripe`), the sandbox suite having gone with its pack.
- **`core`: 5.** The 3 and two cases of `test_platform_config.py::test_a_deployment_names_every_integration_mode` (`[preview-NOTSET]`, `[production-NOTSET]`). With no integration left there is no integration mode to name: the test's parameter list is empty, and pytest reports an empty parameter set as skipped.
- **End-to-end:** the 14 skipped in the template are the signed-in sandbox specs, which need keys. Without stripe, 8 remain.

### The other checks

| Check | Command | Result | Label |
|---|---|---|---|
| Generated modules in a copy without mcp | `pnpm test:new-module` in the copy that `test:compose --selection no-mcp --keep` kept | **PASS** in 2 min 21 s: "new:module check passed: ... the whole API suite (including RLS and the contract sweep) and the web lint, types, format and test suite, and each module's own tests, run alone, all ran." It had not run before in a copy without the MCP pack. The copy was deleted afterwards | `local` |
| Restore drill | A copy of the drill script of `pnpm db:restore-drill`, outside the repository, unchanged except for two constants: `DB`, so that it reads a database of this run, `t13_drill`, migrated with the 23 migrations and seeded (`seed --yes`), instead of `app` (see [Not run](#not-run)), and `root`, the repository's folder, which the script takes from its own location and the copy names by its absolute path | **PASS**: `"mismatches": []`, `"rls_flags_match": true`, 14 tables, the seeded rows (users 2, organizations 2, memberships 3, projects 4) restored into a fresh `postgres:17.11-alpine` container with no network. 5 s. The container and the dump were removed, and the database dropped | `local` |
| [Schema dump comparison](#the-schema-dump-comparison) | below | **Byte-identical** | `local` |
| Deployment configuration | `pnpm test:vercel-build` (no token; telemetry off) | ok in 28 s: `vercel build` (CLI 65.9.0) of a copy of the 682 tracked files. 15 output checks passed, among them `web_build_runs_bundle_scan` and `bundle_scan_passed_in_build` (19 values compared). The scan after the build found none of 19 server-only values. The function bundle is 75.3 MiB, with 23 native libraries, all Linux x86-64. Nothing was deployed | `local` |
| [The DEC-001 proof](#the-dec-001-proof) | `proofs/dec-001/run.sh`, four runs | **FAIL** in each, at step 6 of 7 (three runs) or step 4 (one run). Step 6 fails on `main` too, at the job guard's spacing. Step 4 failed in 1 of the 4 runs and passed in 2 of the 3 runs of this branch's code, and no change of this work touches what steps 4 and 6 send or check. So neither failure is traced to this work, though one failure in four runs does not show that step 4's is a flake: below | `local` |
| Supabase's image | `pnpm test:supabase` | **PASS** in 49 s on `public.ecr.aws/supabase/postgres:17.6.1.106`. All 11 structural checks passed: the first run applied every migration and the second none; the runtime, login and lock owner roles have no unsafe attribute; `lock_my_membership` is owned by `app_membership_lock`. API database tests: 1362 passed, 8 skipped (they need a superuser, which that image's administrator is not), 5 warnings (the Starlette one) | `local` |
| The minimatch override | A copy trimmed to `no-sentry`, relocked (`pnpm install --lockfile-only`) | `package.json` keeps `minimatch@>=11.0.0 <=11.0.10` ([ADR-0005 §23](../adr/0005-improvement-round-adopted-decisions.md)) in a core file. The lockfile resolves minimatch 3.1.5, 5.1.9, 10.1.1 and 10.2.6, no 11, and no glob 14 and no `@sentry/` package. In the template only glob 14.0.6, a dependency of `@sentry/bundler-plugins`, uses minimatch 11.0.10. So in an app without sentry the override pins nothing | `local` |

#### The DEC-001 proof

`proofs/dec-001/run.sh` builds the committed tree with `vercel build`, serves it with `vercel dev -L` (step 4), and probes the packaged function behind PgBouncer (step 6). Its README says it runs on this machine only, with no Vercel account; it sets `VERCEL_TELEMETRY_DISABLED=1` for its own Vercel commands, and runs 3 and 4 also had it in their environment. Each run used a work folder of its own, and after each, no proof container, network, database (`app_proof`) or role (`dec001_login`) was left and its ports were free.

| Run | Tree | Started | Result | Label |
|---|---|---|---|---|
| 1 | `c0c3763` | 22:56:20 | **FAIL** in 37 s, at step 4. Steps 1 to 3 passed, with the build's 7 checks (`python3.12`, x86_64, 75.3 MiB, 23 Linux x86-64 libraries, no test files, the crons equal to the job registry; the bundle scan found none of 11 values). In step 4, 8 checks passed, then `body_limit` failed: a 1,500,012-byte `POST /api/v1/projects` got `500`. The API's own log shows that it answered `413 Request Entity Too Large`. The next request got "Connection reset by peer", and the run stopped | `local` |
| 2 | `8c22fa9` (`main`), in a temporary worktree | 22:59:18 | **FAIL** in 43 s, at step 6. Step 4 passed all 13 checks, `body_limit` included (`413`), and step 5 (PgBouncer in transaction mode) passed. In step 6, 11 of 12 checks passed and `cron_job_route` got `429` with the cron secret | `local` |
| 3 | `60ffa9b` (this record's commit: its code is `c0c3763`'s) | 23:11:37 | **FAIL** in 61 s, at step 6, as run 2: steps 1 to 5 passed, `body_limit` included (`413`), and in step 6 `cron_job_route` got `429` | `local` |
| 4 | `60ffa9b` | 23:12:38 | **FAIL** in 61 s, at step 6, exactly as run 3. 31 checks passed | `local` |

Step 7 (the cold starts) ran in none of them: the script stops after a step whose checks fail. A first attempt of run 2 stopped at step 2, because its worktree's folder name gave `docker compose` another project, whose PostgreSQL could not bind the port; the container, network and volume it created were removed, and run 2 ran from a folder named like the repository.

**What this work changed in the proof.** `proofs/dec-001/proof.py` differs from `main` in comments, in pack markers at the ends of lines and around the Stripe webhook checks, and in one call to `build_container` spread over three lines with the same arguments. No change touches what steps 4 and 6 send or check. The API's HTTP layer (`apps/api/app/kernel/http/`) differs in comments and in where `tag_transaction` is imported from.

**The `429` of step 6 is the proof's, in both trees.** Since 2026-10-31 a job started over HTTP runs no sooner than `JOB_MIN_SPACING_SECONDS` (60 s by default) after its previous start, counted in PostgreSQL across instances (`apps/api/app/kernel/application/job_guard.py`, SEC-09). Step 4 and step 6 probe the same database, and both start `prune-expired` with the secret. The packaged function logged `job_refused` with the reason `too_soon` for `prune-expired`, then answered `429`: 40 s after run 2 began, 52 s after run 3 began and 57 s after run 4 began, so less than 60 s after step 4's start of the job. The proof last passed at `966d3b3` (2026-10-14), before the guard existed. Where steps 4 to 6 take longer than 60 s, this check would pass.

**The `500` of step 4 looks timing-dependent.** It happened in one of four runs, and the other two runs of the same code passed the check. What was observed: the API's `413` in its own log, the client's `500`, and the reset of the router's next connection. The API answers a declared `Content-Length` above its limit (1,000,000 bytes by default) with `413` before it reads the body (`BodySizeLimitMiddleware`), so it answers while the 1.5 MB may still be on its way. A server that answered without reading the body cannot reuse the connection and closes it. If `vercel dev`'s local router is still writing the body then, it can fail the request with `500` instead of passing the `413` on, and which comes first is a race. The router logged nothing, so this explanation is inferred, not observed.

#### The schema dump comparison

D-005 moved the billing statements of the core schema into the billing migration. This check shows that the move changes no schema.

- **Databases:** `t13_dump_main`, migrated with the migrations and the migration runner of `main` (`8c22fa9`, from a temporary worktree), and `t13_dump_head`, migrated with this branch's (`c0c3763`). Both created for this run and dropped after it.
- **Dump:** `pg_dump --schema-only --no-owner --schema=app --schema=public --restrict-key=<fixed>` with the container's pg_dump 17.11. The key is fixed because pg_dump 17.6 and later otherwise writes a random `\restrict` key into every dump.
- **Result:** each run applied 23 migrations. `diff` exit 0. Both dumps are 1361 lines with the same SHA-256 (`86070c0c84e58c74c893a88dcd3432cec798252909857c8b1483f67fe628c056`). The hash depends on the restrict key, so it differs from an earlier comparison's.
- **The ledger** (`public.app_schema_migrations`) has the same 23 versions. The checksums differ for the four rewritten files only: `20261014000001`, `20261014000003`, `20261212000100` and `20261216000100`. Each ledger's checksums are the SHA-256 of its tree's files. So a database migrated with the earlier files reports `20261014000001_core_schema.sql` as modified after being applied, as D-005's risk says.

### Flakes seen during the work

Three tests failed once during the work and passed when run again. None of them failed in these runs. The one failed run repeated here is the DEC-001 proof's, twice ([above](#the-dec-001-proof)).

- **`test_membership_guards.py::test_a_stalled_older_read_cannot_overwrite_a_newer_one`** failed once under `-n 4` load and passed 3 of 3 alone. It stalls an older read of a user's memberships inside its transaction while a newer one queues behind the user's row lock, so its outcome depends on timing. Here it passed in `pnpm verify`, in the eight copies' API suites, in `test:new-module`, in the `no-mcp` rerun and in `pnpm test:supabase`.
- **`scripts/tests/compose.test.mjs:168`** failed under `pnpm -s`, because the silent log level reaches a child pnpm. Here `pnpm test:scripts` ran without `-s` (verify's `scripts-tests`, 595 passed). The test belongs to the template's tooling, so a copy does not run it.
- **`apps/web/src/features/billing/billing-panel-redirect.test.tsx`** timed out (5 s) once under a selection run's load and passed on the rerun. Here it passed in `pnpm verify` and in the six copies that keep stripe (stripe owns it).

### Runs that the work's earlier steps did not record

- **`pnpm test:init-template`** failed on the work's own trees from the moment the posthog pack owned its files until the documentation step fixed it: the check's fixture had not deleted posthog's owned paths. It passed here, in `pnpm verify`'s `init-template` step and again in [this record's own checks](#this-records-own-checks).
- **`pnpm test:vercel-build`** and **`proofs/dec-001/run.sh`** had not run since the stripe pack changed `scripts/check_vercel_build.py`, `scripts/test-vercel-build.mjs` and `proofs/dec-001/proof.py`. The first passes. The proof fails in both trees: three runs at step 6, at the job guard's spacing, and one at step 4, which 2 of the 3 runs of this branch's code passed ([above](#the-dec-001-proof)).

### Found during the runs

- `scripts/tests/tracked-copy.test.mjs` leaves an empty folder (`vercel-build-*`, with empty `repo/` and `no-credentials/`) in the system's temporary folder each time it runs. It runs `scripts/test-vercel-build.mjs` in a copy without `.git`, which stops as the test expects and keeps its work folder, because it keeps it after any failure. The twelve folders that these runs left were deleted.

### This record's own checks

These ran on the staged record and pointers: before the record's first commit, and again after the runs 3 and 4 of the DEC-001 proof were added.

| Check | Command | Result | Label |
|---|---|---|---|
| Documentation gates | `node scripts/verify.mjs --only links --only placeholders --only packs --only scripts-tests --only init-template` | **PASS** both times: 5 steps, in 45.1 s and 44.4 s. Scripts: 595 passed. Template initialization: an initialized copy keeps its links resolving once the template's records, this one included, are removed | `local` |
| Links and footprint | `pnpm check:links`; `pnpm check:packs` | "Every relative Markdown link and documentation pointer resolves", the anchors this record adds and cites included. "packs: footprint clean (627 files, 1795 markers)" | `local` |
| Secret scan and personal data | `sh scripts/git-hooks/pre-commit` (the pinned gitleaks image v8.30.1, over the staged change); the added lines searched for home-directory, temporary and scratch paths, the owner's name and user name, e-mail addresses, and invisible or bidirectional characters | No leaks found, and no match | `local` |

`pnpm init-template` deletes every file in `dev-docs/evidence/` except its README (`scripts/init-template.mjs`), and the footprint check allows the folder for every pack. So this record needs no pack markers.

## Not run

- **`pnpm db:restore-drill` itself: NOT RUN.** It always reads the database `app`. In the shared local container `app` holds no migrations and is not this run's to migrate: migrating it with this branch's files would make `pnpm db:migrate` refuse it on `main`, because four checksums changed (D-005). The drill's script ran against a database of this run instead (above).
- **The DEC-001 proof's step 7 (the cold starts): NOT RUN** in any run, because step 6 failed first.
- **The history scan.** `pnpm verify`'s `secrets` step was SKIPPED, because gitleaks is not installed. The scanner's self-test passed, and the pre-commit hook scanned the staged change with the pinned image.
- **Every check against a provider: NOT RUN.** Each needs provider keys and the owner's authorization (AGENTS.md rule 1):
  - `pnpm setup:stripe`;
  - `pnpm verify:sandbox`;
  - `E2E_SANDBOX=1 pnpm test:e2e` (the 14 specs that the end-to-end tier skipped);
  - `pnpm test:stripe-sandbox` (the 9 tests that the API suite skipped);
  - `pnpm check:setup --send-test-events`;
  - anything with `--allow-remote`.

  Plain `pnpm check:setup`, which contacts only the providers whose mode is `sandbox`: NOT RUN, because the worktree has no `.env` (these runs neither create nor read one), so it had no configuration of the owner's to check.
- **Remote CI: NOT RUN**, because nothing was pushed. That includes the new `compose` job, whose matrix is the eight presets above.
- **`pnpm test:compose` without `--install`: NOT RUN.** Offline, the lock lacks some package metadata, and that step fails and names `--install`.
- **Other checks: NOT RUN.**
  - `pnpm test:coverage`: it is neither a step of `pnpm verify` nor a CI job, and these runs were the checks of `pnpm verify`, of the `compose` job and of the jobs above. Its tests ran in them; its coverage figures were not measured.
  - The performance harness (PERF-03, PERF-04, PERF-06): k6 is not installed on this machine. The harness's own tests (`test_perf_harness.py`) ran in the API suite.
  - Node 24, which CI uses (`.nvmrc`): this machine has Node 25.8.2, and every run here used it.
  - Python 3.13 and 3.14, which Vercel lists as supported (specification §3, DEC-001): the API pins 3.12 (`requires-python = ">=3.12,<3.13"`, `apps/api/.python-version`), which CI's `uv` reads too, so it cannot be installed on either without changing the pin.
- **NOT VERIFIED without a deployment:** everything that [the DEC-001 record](dec-001-vercel-python.md) and the 2026-12-16 record's [Not run](2026-12-16-owner-answers-round.md#not-run) list as needing one. Nothing was deployed.

## Left for the owner

- Nothing of ADR-0007 any more: the owner confirmed its choices and answered its questions on 2026-12-22 ([the answers](../adr/0007-composable-integrations.md#the-owners-answers-of-2026-12-22)).
- The DEC-001 proof fails on `main` and on this branch at step 6, because its two probes start the same job within the job guard's 60 s ([above](#the-dec-001-proof)). In one of the four runs it failed earlier, at step 4 (a `500` where the API logged `413`); 2 of the 3 runs of this branch's code passed that check, and no change of this work touches what it sends or checks, so that failure is not traced to this work, but one run in four does not rule it out. It is local evidence only; repairing it is a change to the proof, not an owner decision.

## After the final review's fix wave (2026-12-22)

The branch's final review asked for twelve fixes. They are in `89950bb` (2026-12-22, 28 files, on `c3eeeae`). The script tests, the initialization test, the footprint and link checks and the secret scan ran on the staged change that became `89950bb`. The rest ran on `89950bb` with a clean working tree, from 00:23 to 00:52 (UTC+1). All ran one at a time. Before the fixes, the runs above ran on `c0c3763` and stay as run.

### What changed

- **The API tests' count floors fit every app.** Eleven floors, in six test files, over the API's surface (operations, secured operations, declared 401s, 422s and (operation, status) pairs, permissions, served routes, and routes of each context) were fixed numbers. They failed in `core` (run: 10 failed, below); by the counts measured in each selection they would fail in every app without stripe. `pnpm test:compose` hid it, because it generated a module before its gates, and the module's routes made up the difference. Each floor now reads `apps/api/tests/api_surface.py`: the core's counts and, in a marked block each, what stripe and llm add (the other packs add none). Each floor in the complete template is what it was.
- **`pnpm test:compose` runs every gate on the app as init delivers it.** It generates a module only after those gates. Then the lint, format and type gates run again over the copy with the module, and the module's own tests run last. A test gate fails when its runner reports no test passed. With `--e2e`, a missing Chromium fails the browser tests instead of skipping them.
- **`pnpm init-template` refuses a repeated `--with`.** It used to keep the last value. An unknown option, or names separated by spaces, now prints the usage with exit 2 instead of a stack trace. A consistency step whose command cannot start is named with the reason. The comparison of the regenerated contract fails loudly on any error but a document the check has no rule for.
- **The footprint check reads the root `AGENTS.md`'s record**, so the packs a copy left out count as absent. This matters for a copy that kept the template's material, whose check used to fail with 70 problems. It also refuses a repeated `--absent`.
- **The bundle scan keeps the key shapes of every provider in every app.** Only the names of the server-only settings go with their packs.
- **Four shared sentences read correctly without the packs they introduce:** the "Telemetry production" step and its D15 row, the "Integration modes" header of `.env.example`, and the test events of the diagnostics record. ADR-0007's question 2.8 asked whether to add a marker form for such a sentence; [the owner's answer of 2026-12-22](../adr/0007-composable-integrations.md#the-owners-answers-of-2026-12-22) is no.
- **The corrections in the record above:** what the DEC-001 runs support, the restore drill's two changed constants, the documentation gates' times, and the reasons of [Not run](#not-run).

### Before and after

| Check | Before (`c3eeeae`) | After (`89950bb`) | Label |
|---|---|---|---|
| `pnpm test:api` in an untouched `core` copy (`init-template --with clerk` with its install, no module) | **FAIL** in 46 s: 10 failed, 3166 passed, 5 skipped. All ten were count floors: 10 ≥ 15 secured operations, 14 ≥ 20 operations (three tests), 3 ≥ 5 permissions, 7 ≥ 10 operations that declare 422, 15 ≥ 20 served routes, 75 ≥ 100 pairs, 3 ≥ 4 organization routes (and, behind it, 5 ≥ 8 personal routes), 10 ≥ 15 declared 401s | **PASS** in 45 s: 3177 passed, 5 skipped (the 3176 plus one new test), 75 pairs answered | `local` |
| `pnpm test:api` in an untouched `no-stripe` copy | NOT RUN at `c3eeeae`. Its counts were collected instead (15 operations, 11 secured, 81 pairs), below every floor named above | **PASS** in 52 s: 4463 passed, 3 skipped, 81 pairs answered | `local` |

### The runs

| Check | Command | Result | Label |
|---|---|---|---|
| Full gate | `pnpm db:up && pnpm verify` | **PASS**: 26 steps passed, 1 skipped (`secrets`: gitleaks is not installed), in 4 min 40 s.<br>- API: 5093 passed (one more test than above), 9 skipped, 81 warnings; 128 pairs.<br>- Web: 2039 passed. Scripts: 601 passed (6 more tests).<br>- End-to-end: 64 passed, 14 skipped. `new-module`: 2 min 18 s.<br>- Contract compatibility: OK against `8c22fa9` | `local` |
| Each supported selection | `pnpm test:compose --e2e --install` (all eight presets in one run) | **PASS**: 8 selections passed, each all 27 steps, in 19 min 18 s (00:33:09 to 00:52:27); [below](#the-selections-after-the-fix-wave) | `local`, `mocked` |
| Script tests | `node --test` on `packs.test.mjs`, `check-packs.test.mjs` and `compose.test.mjs`; `pnpm test:scripts` | 63, 64 and 23 passed; 601 of 601 | `local` |
| Initialization | `pnpm test:init-template` | **PASS** in 25 s | `local` |
| Footprint and links | `pnpm check:packs`; `pnpm check:links` | "packs: footprint clean (628 files, 1791 markers)"; every link resolves | `local` |
| Secret scan and personal data | `sh scripts/git-hooks/pre-commit` (the gitleaks image v8.30.1, over the staged change); the added lines searched for paths, names, e-mail addresses and invisible characters | No leaks found, and no match | `local` |

#### The selections after the fix wave

Each selection passed all 27 steps of the new order: copy, init, lock, install, format, contracts, commit; the 18 gates of the app as init delivers it (the API's lint, format, types, import boundaries, migration lint and whole suite; the web app's types, lint, format and tests; links, footprint, build, end-to-end, the copy's script tests, contract compatibility, placeholders, `init-template`); then `module` (the module generated, the contract exported, the eight static gates again) and `module-tests`.

| Selection | Time | API passed, skipped (warnings), as delivered | Web | End-to-end passed, skipped | Scripts | The generated module's own tests (API, web) |
|---|---|---|---|---|---|---|
| `core` | 1 min 57 s | 3177, 5 (5) | 1528 | 58, 8 | 496 | 36, 34 |
| `no-stripe` | 2 min 15 s | 4463, 3 (5) | 1832 | 58, 8 | 496 | 37, 34 |
| `no-sentry` | 2 min 28 s | 4912, 12 (80) | 1829 | 64, 14 | 513 | 37, 34 |
| `no-posthog` | 2 min 30 s | 5030, 12 (81) | 1963 | 64, 14 | 513 | 37, 34 |
| `no-resend` | 2 min 33 s | 4996, 12 (81) | 2039 | 64, 14 | 513 | 37, 34 |
| `no-llm` | 2 min 34 s | 4987, 12 (81) | 2020 | 64, 14 | 513 | 37, 34 |
| `no-mcp` | 2 min 34 s | 4234, 12 (81) | 2039 | 64, 14 | 513 | 36, 34 |
| `readme-example` | 2 min 27 s | 3977, 12 (81) | 1944 | 64, 14 | 513 | 36, 34 |

All `local`, `mocked`. Each count follows from the [earlier run's](#each-supported-selection). The API and web suites no longer hold the generated module's tests (43 or 44 in the API, 34 on the web), because they now run before it is generated. The API gains the one new test, and the scripts gain one (`packs.test.mjs`, which every copy keeps). For example, `core`'s API: 3219 − 43 + 1 = 3177. The contract of each copy is as before: `API_VERSION` 0.3.0, except `no-mcp`, 0.2.0.

### Not run after the fix wave

- **`pnpm test:supabase`, `pnpm test:vercel-build` and the DEC-001 proof: NOT RUN again.** The fix wave changes no migration, no Vercel configuration and nothing the proof sends or checks. The bundle scan that `vercel build` runs ran in `pnpm verify`'s `build` step and in each selection's build gate.
- Everything [Not run](#not-run) lists, for the same reasons.
