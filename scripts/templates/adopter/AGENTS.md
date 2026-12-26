# AGENTS.md

Here to reuse a feature of this app, or to add one? Start at [the features](docs/features/README.md): what each does and how to use or extend it. A new feature module starts with the skill `add-module` (`.agents/skills/add-module/SKILL.md`).

Instructions for AI coding agents and for contributors. Add this project's own conventions and decisions below.

<!-- adopter-agents -->

## Critical rules

1. **Never** push, publish, release, deploy, or change remote repository or service state (cloud projects, provider dashboards, DNS) without explicit authorization from the owner. Local commits are allowed.
2. **Never** expose, commit, print, log, or transmit secrets, credentials, or personal data. Tests and examples use obviously fake placeholders.
3. **Never** fabricate test results, measurements, security findings, or deployment evidence. Label integration evidence as `mocked`, `sandbox`, or `live`; a run on one machine against local services is `local`. Write `NOT RUN` for a check that exists and was not run.
4. **Never** weaken tests or disable required checks to get a passing result. Never bypass a hook (`--no-verify`).
5. Preserve unrelated work. Ask before destructive operations: deleting files or data you did not create, resetting a database, rewriting history.
6. Ask before security-sensitive, payment- or cost-related, or architectural decisions, and record the outcome as a short ADR in `dev-docs/adr/`.

## Where things are

- Architecture and module boundaries: [`docs/architecture.md`](docs/architecture.md) and the ADRs in [`dev-docs/adr/`](dev-docs/adr/) (ADR-0003: modular monolith). Add a feature module with `pnpm new:module <name>`; never hand-wire a module differently.
- Features this app has, with how to use or extend each: [`docs/features/README.md`](docs/features/README.md).
- Optional integrations (packs): this app's are listed under [Integrations in this app](#integrations-in-this-app); how a pack's files and `pack:<name>` markers work, and how to add one back: [`docs/architecture.md`](docs/architecture.md#packs).
- Integrations: [`docs/integrations.md`](docs/integrations.md). Operations: [`docs/operations.md`](docs/operations.md). Personal data: [`docs/data-inventory.md`](docs/data-inventory.md).
- Inherited reference: [`dev-docs/engineering-implementation-plan.md`](dev-docs/engineering-implementation-plan.md) is the specification this code was built against. Requirement IDs in code and tests (for example `ENV-02`) refer to it. Its open-decisions register, phase plan, and status describe the template's own history: they do not block work here.
- This project's verification evidence: [`dev-docs/evidence/`](dev-docs/evidence/README.md).

## Integrations in this app

<!-- integrations: written by pnpm init-template -->

## Verify before claiming anything works

```bash
pnpm db:up
pnpm verify
pnpm verify:quick
pnpm hooks:install
```

- `pnpm db:up` starts the local PostgreSQL: the API tests fail without a database. `pnpm verify` runs the checks of CI's api, web, and secrets jobs, in CI's order, and ends in a PASS/FAIL table (`pnpm test:vercel-build` and `pnpm test:supabase` cover two more of its jobs). `pnpm verify:quick` is for while you iterate: lint, format, types, and the API and web tests. `pnpm hooks:install`, once per clone, scans staged changes for secrets before each commit (Docker is enough without gitleaks).
- First-time setup, from clone to a running app, is in [`docs/setup.md`](docs/setup.md).
- `pnpm verify --help` lists its options and `pnpm verify --list` its steps. A step that cannot run (gitleaks not installed, no secret scanner for the self-test, no earlier contract to compare with, `--offline`) is reported as SKIPPED with the reason, never as PASS; `--no-db` skips the steps that need PostgreSQL, and the API tests still run, with the database tests not required. `pnpm verify` and `pnpm test:new-module` copy the files git tracks and stop at a file git neither tracks nor ignores: run `git add -A` after you create files (`pnpm new:module`).
- CI's `docker` job runs `pnpm test:docker`: it builds the container images and runs the stack (needs Docker and the network; `SKIPPED` without Docker). <!-- pack:docker -->
- `pnpm check:setup` checks the configuration and the integration probes without signing in; it contacts only the providers whose mode is `sandbox`. Commands that contact a provider or create objects in an account need the owner's authorization (rule 1):
  `pnpm verify:sandbox`, `E2E_SANDBOX=1 pnpm test:e2e` (it creates a Clerk test user), `pnpm check:setup --send-test-events`,
  `pnpm setup:stripe`, `pnpm test:stripe-sandbox`, <!-- pack:stripe -->
  `pnpm check:setup` with `FILES_MODE=sandbox` (it writes and deletes an object in the bucket), <!-- pack:files -->
  `pnpm check:setup` with `WEBSEARCH_MODE=sandbox` (it spends a search), <!-- pack:websearch -->
  `pnpm check:setup` with `RERANK_MODE=sandbox` (it spends a reranking call), <!-- pack:rerank -->
  `pnpm check:setup` with `OCR_MODE=sandbox` (it spends a page), <!-- pack:ocr -->
  `pnpm check:setup` with `SCHOLAR_MODE=sandbox` (it asks the index for one work), <!-- pack:scholar -->
  and anything with `--allow-remote`.
- A provider's MCP server or CLI (Clerk, Vercel, Supabase, or any other) is covered by the same rule: a tool that changes an account is an A3 step ([docs/setup.md](docs/setup.md#authorizations-only-the-owner-can-give)), and having it connected is not an authorization.
  Stripe's are among them. <!-- pack:stripe -->

Record results in `dev-docs/evidence/` (one file per run) and label each integration as mocked, local, sandbox, or live. `pnpm verify:sandbox` and `pnpm check:setup` print a record ready to paste. With sandbox keys in `.env`, the `/integrations` page runs a live check per service.
