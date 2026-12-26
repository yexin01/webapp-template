# AGENTS.md

<!-- pack:template:start -->
Here to reuse a feature of this repository, in a new app or in another codebase? Start at [`llms.txt`](llms.txt): it lists every feature and the ways to take one. The rules below are for work on the repository itself.

<!-- pack:template:end -->
The authoritative specification for this repository is
[`dev-docs/engineering-implementation-plan.md`](dev-docs/engineering-implementation-plan.md).
Read it before making changes. Do not restate its requirements in other files; link to it.

## Critical rules (a summary of §17; the specification governs)

1. **Never** push, publish, release, deploy, or modify remote repository or service state without explicit authorization from the owner. Local commits are allowed.
2. **Never** expose, commit, print, log, or transmit secrets, credentials, or personal data.
3. **Never** resolve an open decision (§3) on the owner's behalf or implement scope it blocks. Ask. A decision the owner delegated and an agent adopted stays `OPEN` ("adopted by delegation") until the owner confirms it: [ADR-0004](dev-docs/adr/0004-cycle-1-adopted-decisions.md), and the details of how the owner's answers of 2026-12-16 were built, [ADR-0006](dev-docs/adr/0006-owner-answers-round-adopted-decisions.md). The owner confirmed [ADR-0005](dev-docs/adr/0005-improvement-round-adopted-decisions.md) on 2026-12-12 and the choices that make the integrations selectable, [ADR-0007](dev-docs/adr/0007-composable-integrations.md), on 2026-12-22.
4. **Never** fabricate test results, measurements, security findings, or deployment evidence. Label integration evidence as `mocked`, `sandbox`, or `live`; a run on one machine against local services is `local` (§20). Write `NOT RUN` for a check that exists and was not run.
5. **Never** weaken tests or disable required checks to get a passing result. Never bypass a hook (`--no-verify`).
6. Preserve unrelated work. Ask before destructive operations.
7. Never edit lint or format configuration (ESLint, Prettier, Ruff) to make a check pass; hand the diff to the owner as a patch (as the web lint guards' wiring was, §23, next step 4, applied at the owner's request on 2026-12-16).
8. Update the documentation and the §21 matrix in the same change when requirements, architecture, threats or operations change; record assumptions and deviations.

## Where things are

- Open decisions register: §3. Decisions adopted by delegation: [`dev-docs/adr/0004-cycle-1-adopted-decisions.md`](dev-docs/adr/0004-cycle-1-adopted-decisions.md). Confirmed by the owner on 2026-12-12, with the owner's answers: [`dev-docs/adr/0005-improvement-round-adopted-decisions.md`](dev-docs/adr/0005-improvement-round-adopted-decisions.md). The owner's answers of 2026-12-16, and the details of what was built for them, adopted by delegation and `OPEN` until confirmed: [`dev-docs/adr/0006-owner-answers-round-adopted-decisions.md`](dev-docs/adr/0006-owner-answers-round-adopted-decisions.md)
- Architecture and boundaries: §4, [`docs/architecture.md`](docs/architecture.md), ADR-0003
- Integrations an app keeps (REPO-14, [ADR-0007](dev-docs/adr/0007-composable-integrations.md)): the catalogue of packs (name, job, provider, keys) is in [`README.md`](README.md#choose-your-integrations), and `pnpm init-template --list` prints it. To build an app with some of them, run the README's quick start with `--with <names>`. How packs work, and the footprint check that keeps them honest (`pnpm check:packs`, a step of `pnpm verify`; `pnpm test:compose` runs every gate on a trimmed copy): `docs/architecture.md`, "Packs"
- Features that exist, with how to use, extend or copy each: [`docs/features/README.md`](docs/features/README.md)
- The toolkit features (language models, web search, scraping, files, knowledge base, assistant, notifications, outgoing webhooks; requirements in §10 of the specification): [the design](dev-docs/00-brainstorming/2026-12-22-toolkit-features-design.md) and [the plan](dev-docs/01-plans/2026-12-22-toolkit-features.md). Their decisions, adopted by delegation and `OPEN` until the owner confirms them: [ADR-0009](dev-docs/adr/0009-toolkit-features.md) <!-- pack:template -->
- The toolkit features' second round (scholarly works, reranking, text operations, search over the app's own rows; requirements in §10.10 to §10.13 of the specification): [the design](dev-docs/00-brainstorming/2026-12-24-toolkit-round-2-design.md) and [the plan](dev-docs/01-plans/2026-12-24-toolkit-round-2.md). Their decisions, adopted by delegation and `OPEN` until the owner confirms them: [ADR-0010](dev-docs/adr/0010-toolkit-round-2.md) <!-- pack:template -->
- The integrations round of 2026-12-26 (the audit log's reader, the operators' console, the public site, connectors, containers, and what agents take from the repository; joined to the second round of toolkit features by its G13): [the plan](dev-docs/01-plans/2026-12-26-integrations-round.md). Its decisions, adopted by delegation and `OPEN` until the owner confirms them: [ADR-0011](dev-docs/adr/0011-integrations-round.md) <!-- pack:template -->
- Adding a feature module: `pnpm new:module <name>` (never hand-wire a module differently). The steps after it, including the `can` flags the UI reads, are in `docs/architecture.md` under "Adding a feature"
- Implementation phases and current status: §18, §23
- Vercel deployment proof (DEC-001, local only): [`proofs/dec-001/`](proofs/dec-001/README.md)
- Quality gates and evidence statuses: §19, §20
- Requirements traceability matrix: §21. Requirement IDs in code and tests (for example ENV-02) are defined in the specification.
- Agent access (MCP, DEC-016, decided by the owner on 2026-12-12, off by default and read-only): [ADR-0005](dev-docs/adr/0005-improvement-round-adopted-decisions.md) §1; adding a tool: `docs/architecture.md`, "Adding an agent tool" <!-- pack:mcp -->
- Web app: [`apps/web/AGENTS.md`](apps/web/AGENTS.md). First run: [`docs/setup.md`](docs/setup.md). Known gaps and owner-applied steps: [`docs/limitations.md`](docs/limitations.md). Conventions: [`CONTRIBUTING.md`](CONTRIBUTING.md)
- The factory (the autonomous development system; template-only): its requirements are [§24 of the specification](dev-docs/engineering-implementation-plan.md#24-developer-system-factory). [The design](dev-docs/00-brainstorming/2026-12-20-factory-design.md), [the roadmap](dev-docs/01-plans/2026-12-21-factory-roadmap.md), [`tools/factory/README.md`](tools/factory/README.md). Installing it: [`tools/factory/INSTALL.md`](tools/factory/INSTALL.md). Its decisions: [ADR-0008](dev-docs/adr/0008-factory.md), confirmed by the owner on 2026-12-22, the choices of its hardening (HC-1 to HC-11) included <!-- pack:template -->
- Evidence records: [`dev-docs/evidence/`](dev-docs/evidence/2026-12-19-composable-integrations.md) (latest: [the integrations round](dev-docs/evidence/2026-12-26-integrations-round.md), its two rounds of review and its final runs, before it was joined to [the second round of toolkit features](dev-docs/evidence/2026-12-26-toolkit-round-2.md), both on 2026-12-26; before them, [the check of the Claude and agent setup against the newest models](dev-docs/evidence/2026-12-26-claude-setup-audit.md) and [the open branches and dependency updates](dev-docs/evidence/2026-12-26-dependency-updates.md), both on 2026-12-26; before them, [the adversarial review of the whole repository](dev-docs/evidence/2026-12-25-adversarial-review.md) on 2026-12-25, [the toolkit features, their final runs](dev-docs/evidence/2026-12-23-toolkit-features.md) on 2026-12-23 (it links the record of each part), [the factory's hardening and the proof of its fence](dev-docs/evidence/2026-12-22-factory-hardening.md) on 2026-12-22, and the final runs of the composable integrations, every selection included, on 2026-12-21, [the factory's CLI core, phase P2](dev-docs/evidence/2026-12-21-factory-p2-cli-core.md), [what was built from the owner's answers of 2026-12-16](dev-docs/evidence/2026-12-16-owner-answers-round.md), [what was built from the owner's decisions of 2026-12-12](dev-docs/evidence/2026-12-12-owner-decisions-round.md), [the December 2026 improvement round](dev-docs/evidence/2026-12-11-improvement-round.md), [the first green remote CI and the Dependabot updates](dev-docs/evidence/2026-11-05-first-green-ci-and-dependency-updates.md), [the Resend email integration](dev-docs/evidence/2026-11-04-resend-integration.md), [the readiness audit and the first remote CI run](dev-docs/evidence/2026-11-02-readiness-audit.md), [the cycle 3 review and fix round 3](dev-docs/evidence/2026-10-31-cycle-3-fix-round-3.md), [round 1b, the cycle 2 review and fix round 2](dev-docs/evidence/2026-10-31-round-1b-cycle-2-fix-round-2.md), and [the cycle 1 fix round](dev-docs/evidence/2026-10-30-cycle-1-fix-round.md)) <!-- pack:template -->

## Verify before claiming anything works

```bash
pnpm db:up
pnpm verify
pnpm verify:quick
pnpm hooks:install
```

- `pnpm db:up` starts the local PostgreSQL: the API tests fail without a database. `pnpm verify` runs the checks of CI's api, web, and secrets jobs, in CI's order, and ends in a PASS/FAIL table. `pnpm verify:quick` is for while you iterate: lint, format, types, and the API and web tests. `pnpm hooks:install`, once per clone, scans staged changes for secrets before each commit (Docker is enough without gitleaks).
- `pnpm verify --help` lists its options and `pnpm verify --list` its steps. A step that cannot run (gitleaks not installed, no secret scanner for the self-test, no earlier contract to compare with, `--offline`) is reported as SKIPPED with the reason, never as PASS; `--no-db` skips the steps that need PostgreSQL, and the API tests still run, with the database tests not required. `pnpm verify` and `pnpm test:new-module` copy the files git tracks and stop at a file git neither tracks nor ignores: run `git add -A` after you create files (`pnpm new:module`; `pnpm init-template` stages the file it adds).
- The contract check (`pnpm contracts:compat`, a step of `pnpm verify`) compares `packages/contracts/openapi.json` with the merge base of HEAD and `CONTRACT_BASE`, else of HEAD and `origin/HEAD`, `origin/main` or `main`; a breaking change needs `API_VERSION` raised ([docs/architecture.md](docs/architecture.md#api-conventions)).
- The API tests run in parallel (pytest-xdist, at most 4 workers, one database each) in `pnpm test:api`, verify's `api-tests`, `pnpm test:new-module` and `pnpm test:supabase`. `PYTEST_XDIST_AUTO_NUM_WORKERS=2` lowers the count on a busy machine; `cd apps/api && uv run pytest -n 0 --require-db` runs them serially. One file while iterating: `cd apps/api && uv run pytest --require-db tests/unit/test_env_example.py` (without `--require-db` an unreachable database makes the database tests skip), or `pnpm --filter web exec vitest run src/rendering-baseline.test.ts`.
- CI's other jobs have their own commands: `pnpm test:vercel-build` (deployment configuration, needs network) and `pnpm test:supabase` (Supabase's Postgres image, needs Docker). `pnpm check:setup` checks the configuration and the integration probes without signing in.
- CI's `docker` job runs `pnpm test:docker`: it builds the container images and runs the stack (needs Docker and the network; `SKIPPED` without Docker). <!-- pack:docker -->
  `pnpm test:recipe` runs the worked example, `docs/features/worked-example.md`, in CI's web job: run it after a change to the generator, a list test or the guide (needs PostgreSQL). <!-- pack:template -->
- Test tiers: unit, integration, and contract tests run in `pnpm test`; every API response in a test session is checked against the OpenAPI document, and a full run also fails a status the document declares that no test answered. `pnpm test:e2e` is the account-free browser tier (public pages, mocked: clerk-js is blocked). The sandbox tier (`pnpm verify:sandbox`, or `E2E_SANDBOX=1 pnpm test:e2e`) needs provider keys in `.env`.
- Commands that contact a provider or create objects in an account need the owner's authorization (rule 1):
  `pnpm verify:sandbox`, `E2E_SANDBOX=1 pnpm test:e2e` (it creates a Clerk test user), `pnpm check:setup --send-test-events`,
  `pnpm setup:stripe`, `pnpm test:stripe-sandbox`, <!-- pack:stripe -->
  `pnpm check:setup` with `FILES_MODE=sandbox` (it writes and deletes an object in the bucket), <!-- pack:files -->
  `pnpm check:setup` with `WEBSEARCH_MODE=sandbox` (it spends a search), <!-- pack:websearch -->
  `pnpm check:setup` with `RERANK_MODE=sandbox` (it spends a reranking call), <!-- pack:rerank -->
  `pnpm check:setup` with `OCR_MODE=sandbox` (it spends a page), <!-- pack:ocr -->
  `pnpm check:setup` with `SCHOLAR_MODE=sandbox` (it asks the index for one work), <!-- pack:scholar -->
  and anything with `--allow-remote`. Plain `pnpm check:setup` contacts only the providers whose mode is `sandbox`.
- A provider's MCP server or CLI (Clerk, Vercel, Supabase, or any other) is covered by the same rule: a tool that changes an account is an A3 step ([docs/setup.md](docs/setup.md#authorizations-only-the-owner-can-give)), and having it connected is not an authorization.
  Stripe's are among them. <!-- pack:stripe -->
- Generated, never edited by hand: `packages/contracts/openapi.json` and `apps/web/src/lib/api/schema.d.ts` (`pnpm contracts`; `pnpm contracts:check` fails when they are stale), and `apps/api/uv.lock` (`pnpm api:lock`). A new setting needs a tagged line in `.env.example` ([docs/architecture.md](docs/architecture.md#settings)); `apps/api/tests/unit/test_env_example.py` names what is missing.

Record results in `dev-docs/evidence/` (one file per run) and label each integration as mocked, local, sandbox, or live. `pnpm verify:sandbox` and `pnpm check:setup` print a record ready to paste. With sandbox keys in `.env`, the `/integrations` page runs a live check per service. `scripts/templates/adopter/AGENTS.md` (the file `pnpm init-template` installs) must say the same about evidence labels, `NOT RUN`, bypassing hooks, the commands that need authorization, and the commands of "Verify before claiming anything works"; `scripts/tests/adopter-agents.test.mjs` fails when the two drift.
