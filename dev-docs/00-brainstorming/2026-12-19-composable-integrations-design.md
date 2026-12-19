# Composable integrations: pick the tools, get a clean app

Design, 2026-12-19. Status: approved by the owner on 2026-12-19, with their answer on migrations (see Database). Written for the engineer who plans and builds it.

The authoritative specification is [`dev-docs/engineering-implementation-plan.md`](../engineering-implementation-plan.md); this document adds to it and restates none of it.

## Why

The repository is public. The owner wants it to be the open-source starting point for any web app (owner, 2026-12-19):

- A developer, or the coding agent they work with, says "use this repository, build me an app with Clerk, Stripe and Sentry", and gets an app with exactly those tools, built on this repository's architecture and keeping the edge cases the template already handles.
- Each job already has its provider (sign-in: Clerk, billing: Stripe, errors: Sentry, and so on). The developer chooses which jobs their app needs, never which provider does a job: "even without mentioning each job for each tool, we should already have that sorted."
- Setting it up is quick.

Today every app gets every integration. [`pnpm init-template`](../../scripts/init-template.mjs) offers no choice. A setting can switch off email, the LLM check, PostHog and Sentry, but their code, dependencies, settings, tables and documentation stay. Stripe cannot be switched off: production requires `BILLING_MODE=live` (spec ENV-02). No check proves that an app with fewer integrations works.

## Goals

1. **One command picks the tools.** `pnpm init-template … --with clerk,stripe,sentry` produces the core plus those tools, and nothing of the others: no code, dependency, migration, table, setting, route, page, job, cron, test, CI step or documentation section.
2. **Defaults are sorted.** Each job has one provider, already wired. Without `--with`, every tool is kept, as today.
3. **Quick setup.** In the trimmed app, `.env`, `pnpm check:setup`, the Integrations page, the setup checklist and the guides name only the chosen tools, so the developer creates accounts and keys for those alone.
4. **Agents find it.** The catalogue (job, provider, name, what it brings, the keys it needs) and the command are in the README and AGENTS.md, and `pnpm init-template --list` prints the catalogue.
5. **Every supported selection works.** CI proves it, with selections that put every pair of tools in all four on/off states.
6. **It stays true.** A check fails when a tool's code or text appears outside the places marked as that tool's, naming the file, the line and the tool.

## Non-goals

- Swapping providers (another sign-in service than Clerk, Paddle instead of Stripe). Each job keeps its provider (owner, 2026-12-19). The design leaves room for it later: analytics and error reporting keep a provider-neutral port in the core.
- A command that adds a tool back to an app after the app was created. The manifest and the markers make that a guided copy from this repository, documented for agents, not a command.
- Making Clerk or PostgreSQL optional: they are the core everything else rests on.
- Changing what any integration does: its behavior, limits and edge cases stay as they are.
- Running anything against provider accounts (AGENTS.md rule 1). Evidence stays `mocked` or `local`.

## Anti-goals (a failure even if it works)

- A test weakened, skipped or deleted in the template to make a selection pass. In the template every test still runs; only a trimmed copy loses the tests of the tools it left out.
- A trimmed app that builds but carries remnants: an environment variable, a link, a cron that calls a missing route, a table no code uses, a CSP origin of a removed provider.
- Markers that go stale silently as the template changes.
- A hand-edited generated file (the OpenAPI document, the TypeScript types, the lockfiles).
- Removal that guesses from patterns instead of following explicit ownership.

## Approaches considered

| | Subtractive packs (chosen) | Additive packs | Switches only |
|---|---|---|---|
| How | The template stays one complete app. Each tool's footprint is owned explicitly: its own files, plus marked regions in shared files. `init-template --with` deletes what was not chosen, and CI proves each selection | A lean core; each tool is a folder plus a patch or codemod that wires it in (`pnpm add-integration stripe`) | Everything ships; add `BILLING_MODE=disabled`; `init-template` writes the modes |
| For | The complete app stays the thing that is developed and tested, so no coverage is lost. Removal is deterministic and reviewable, and extends the `template-only` markers `init-template` already strips. The markers map each tool's footprint, which also guides porting a tool elsewhere or adding it back | Lean by default; adding a tool later is natural | Smallest change |
| Against | A maintenance tax: every change to a tool keeps its markers right (the check names the fix). Many files gain marker comments: billing alone is mentioned in about 195 files outside its folders | Patches rot against a changing core; no complete app is tested; every cross-cutting test must be split into core and pack parts, a rewrite of the suite that puts coverage at risk | The app still carries every tool's code, dependencies, tables and docs, and an agent reading it still sees Stripe everywhere: not "the tools they want" |

The owner handed over the how ("the best architecture we can provide"). The choice is recorded as adopted by delegation (see Documentation).

## Design

### The catalogue

**Core, always included:** Clerk (sign-in, organizations, roles and permissions), PostgreSQL / Supabase (data, row-level security), the Next.js web app and the FastAPI API, the Vercel configuration, the Integrations page (diagnostics), and the projects module, the example feature that `pnpm new:module` copies.

**Packs, each kept unless left out.** A pack is one optional tool:

| Name | Alias | Job | Provider | Brings |
|---|---|---|---|---|
| `stripe` | `billing` | Free and Pro subscriptions | Stripe | The billing module and its webhook; `/billing`, `/billing/success`, `/pro`; the plan badge and paywall; the `reconcile-billing` job and cron; `setup:stripe`, `billing:reconcile`, `test:stripe-sandbox`; the billing tables |
| `sentry` | `errors` | Error monitoring | Sentry | The Sentry adapters of the API and the web app, the build plugin and source maps, the instrumentation files, its settings and CSP origins |
| `posthog` | `analytics` | Product analytics | PostHog | The PostHog adapters, the browser SDK, its settings and CSP origins |
| `resend` | `email` | Transactional email | Resend | The email module (port, adapter, mock, check) |
| `llm` | | LLM connectivity check | Anthropic or OpenAI | The llm module and the dashboard card |
| `mcp` | `agents` | Read-only access for AI agents | MCP, with Clerk OAuth | The mcp module, Clerk access-token verification, the agent tools of the modules and of the module generator |

- `--with` takes pack names and aliases, plus the core names `clerk`, `postgres`, `supabase` and `vercel`, which are accepted and change nothing. `--with clerk` (or `--with none`) keeps the core alone. An unknown name is refused with the catalogue. Without `--with`, every pack is kept.
- A pack holds what makes it a tool and nothing more. Cross-cutting ports stay in the core with a no-op adapter: the API's `Analytics` port (`NoopAnalytics`) and error reporter (`NoopErrorReporter`), and the web app's `track()` (`lib/analytics.ts`) and error reporting (`lib/error-reporting.ts`). Modules keep calling them; without the pack they send nothing. Logging and its redaction are core.

### Ownership

- One manifest describes every pack (for example `scripts/lib/packs.mjs`): name, alias, job, provider; the files and folders it owns, wherever they are (`identity/adapters/clerk_access_tokens.py` belongs to `mcp`); its npm and Python dependencies; its structured edits to files that cannot hold comments (JSON: the `package.json` scripts and dependencies, the `vercel.json` cron, the cases of `packages/contracts/config-cases.json`); the identifier patterns the check looks for; and the keys and setup steps it needs, for the catalogue.
- Ownership, in order of preference: (1) whole files and folders, (2) marked regions in shared files. Never deletion by pattern. Splitting a mixed file so that a pack owns whole files is encouraged, as long as no test is weakened.
- Markers use each file's comment syntax: a block `pack:<name>:start` … `pack:<name>:end`, and a line form (`pack:<name>` at the end of the line) for single lines a block cannot surround, such as Markdown table rows and list items. Migrations normally hold none (see Database). A region inside the regions of several packs goes when any of them goes.
- `.env.example` needs no new markers: the tag line already above each variable gains `pack=<name>`, and the variable goes with its pack. The tag parsers (`apps/api/tests/unit/test_env_example.py`, `apps/web/src/lib/env-example-parity.test.ts`) learn the key, and the file's legend explains it.
- Kept packs keep their markers in the app: they are comments, and they document the footprint. The footprint check is template material and is not copied.
- Lint and format configuration (ESLint, Prettier, Ruff) gets no markers: agents do not edit it (AGENTS.md rule 7). The footprint check allowlists it. If a trimmed app's configuration must change, a structured edit in the manifest does it in the new app, or the change goes to the owner as a patch.

### Database

- A new app has applied no migration yet, so removal can delete migration files before any database sees them.
- **Packs own whole migration files** (owner, 2026-12-19: "you can re do any migration files, we never applied them and no one has used our repo for now"). The runner records the SHA-256 of each file's bytes and refuses an applied migration whose bytes changed (`apps/api/app/kernel/infrastructure/migrations.py`), and MIG-01 makes migrations immutable once merged. No database has applied these files, so they are rewritten once, before any release:
  - A pack's statements in shared migrations move into migration files the pack owns. For billing, that means the tables, grants and policies `20261014000001_core_schema` creates. Its existing files (`20261014000003_billing_reconciliation`, `20261030000020_billing_checkout_sessions`, `20261031000070_billing_customer_relink`) are already its own. Core migrations hold no pack statement, and comments that describe a pack's use (`20261212000100_narrower_runtime_privileges`) move with it or name it generically.
  - Removing a pack deletes its migration files. There are no markers in SQL, the runner's checksum stays byte-exact, and MIG-01's rule is unchanged.
  - The rewrite is recorded in §18 as a one-time deviation authorized by the owner, like D-003, and MIG-01 names it. Statements move verbatim, in the same order, so the final schema of the complete template is unchanged; the database tests, the migration grant tests and the restore drill prove it.
  - If a statement cannot move without changing what it does, a marked region (block form, whole lines, between statements) is the fallback, and the footprint check refuses any other form in SQL.
- A database that applied migrations before `init-template` removed some is refused as modified; `pnpm db:reset --yes` fixes a local one. The quick start already runs `init-template` before `db:migrate`, and the docs say why.

### The flow

- `pnpm init-template … --with <names>` renames as today, removes the packs left out, then brings the tree back to a consistent state. It relocks (`pnpm install --lockfile-only`, `uv lock`) so the lockfiles lose only the removed packages, installs (`pnpm bootstrap`), and regenerates the contracts (`pnpm contracts`). If one of these steps fails (no network), it stops and names the commands that finish the job.
- The selection is made on the first run. A finished copy is never touched again (REPO-13), so a later run with another selection is refused, naming the selection recorded, and a later run with the same one changes nothing (REPO-07).
- When removal takes operations out of the API document, the engine raises the leading component of `API_VERSION`, so `pnpm contracts:compat` holds against the template's document as API-09 requires.
- `--dry-run` prints the selection and what would go: paths, marked regions per file, dependencies, structured edits.
- `--list` prints the catalogue.
- The selection is recorded in the generated AGENTS.md section ([`scripts/templates/adopter/AGENTS.md`](../../scripts/templates/adopter/AGENTS.md)) and the README: the tools included, the tools left out, the template repository (from the clone's `origin`) and commit they came from, and how to add one back by copying its manifest entries and marked regions.
- The README quick start keeps its five steps. The only change is the optional `--with`.

### Documentation

- README: a "Choose your integrations" section beside the quick start, with the catalogue, the command, and one sentence addressed to agents.
- The template's AGENTS.md: where the catalogue is, and the command an agent runs to build an app from the template.
- Every guide (`docs/*.md`, `SECURITY.md`, `CONTRIBUTING.md`, `perf/`) marks each pack's sections, rows and sentences. `pnpm check:links` on each selection catches a link left pointing at a removed section.
- [`docs/architecture.md`](../../docs/architecture.md) gains "Packs": what a pack is, the ownership rules, the markers, how to extend a pack or add one, and the check.
- The specification gains the requirement (a REPO entry: selectable integrations, and each supported selection passes the gates) with its §21 row and its §23 status (AGENTS.md rule 8). ADR-0007 records the owner's direction of 2026-12-19 and the choices of this design, adopted by delegation and `OPEN` until the owner confirms them (AGENTS.md rule 3).
- For the ADR: §2 lists every provider as approved, and on 2026-11-04 the owner called Stripe and Resend part of "the minimum" (DEC-015). The template still ships all of them. What changes is that an app made from it may leave a job out.
- `dev-docs/00-brainstorming/` and `dev-docs/01-plans/` (this document and its plan) become template material that `init-template` does not copy.

### The checks

1. **Footprint check** (fast; a step of `pnpm verify` and of CI). Each pack's identifier patterns appear only in the paths it owns and inside its markers; markers are balanced and name known packs; every manifest path exists. An allowlist names, each with its reason, the files that mention a provider and stay in every app: for example `.gitleaks.toml`, whose rules catch a leaked Stripe key whatever the app uses, and the specification, the ADRs and the evidence, which describe history. A failure names the file, the line, the pack and the fix.
2. **Selection runs** (`pnpm test:compose`, a CI job with one matrix entry per selection; `--with <names>` runs any selection locally). On a copy built the way `pnpm test:new-module` builds its copies, apply the selection and run: lint (web, API, import contracts, migration lint), types, the full API test suite on a fresh database (its contract coverage included), the web tests, `contracts:check`, `check:links`, the account-free build with the bundle scan (`build:check`), a module generated by `pnpm new:module` passing its own tests, the account-free e2e tier, and the footprint check confirming that nothing of a removed pack is left. At least one selection relocks and installs from scratch, so that path is proven too; where the network allows, one runs `pnpm test:vercel-build`.
3. **Selections:** every pack (the template's own CI), no pack (core only), each pack left out alone (six), and the README's example (Clerk, Stripe and Sentry). Together they put every pair of packs in all four on/off states, which is where interactions between tools hide.
4. `pnpm test:init-template` keeps its checks and also runs with the core-only selection.

## Left to the builder

- Exact pack boundaries inside shared code: which scrubbing helpers are Sentry's and which serve the logs; how the agent-tool machinery (`apps/api/app/kernel/http/agent_tools.py`, `build_tools`) moves into the `mcp` pack; which CSP origins belong to which pack; whether modules generated after init carry markers.
- The engine's structure, the identifier patterns, the allowlist entries (each with its reason), and how `init-template` sequences relocking, installing and regenerating.
- Which mixed files to split into whole pack-owned files.
- The CI matrix layout and caching.
- The order of work. A suggestion: the manifest, the engine and the footprint check first; the migration rewrite next; then the packs from the smallest footprint (`resend`, `llm`, `mcp`, `posthog`, `sentry`, `stripe`); then the selection runs and CI; the documentation, the specification and the ADR last.

## Reference: today's footprint

Tracked files that mention each pack outside its own folders, counted on 2026-12-19 with each pack's main identifiers (lockfiles, evidence, `proofs/` and `docs-notes/` excluded; the specification and ADRs are included and would be allowlisted):

| Pack | Files outside its folders | Largest areas |
|---|---|---|
| `stripe` | 195 | API tests 69, web source 41, scripts 26, guides 7, specification and ADRs 7, migrations 5 |
| `sentry` | 99 | web source 29, API tests 21, scripts 10, API kernel 8 |
| `posthog` | 89 | web source 26, API tests 17, scripts 12, API kernel 6 |
| `llm` | 84 | API tests 29, web source 14, API kernel 7 |
| `mcp` | 52 | API tests 16, guides 7, web source 5, generator templates 4 |
| `resend` | 28 | guides 7, API tests 6, scripts 6 |
