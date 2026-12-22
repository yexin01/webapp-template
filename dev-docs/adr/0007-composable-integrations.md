# ADR-0007 — Composable Integrations: an App Picks Its Tools

- **Status:** The direction is the owner's (2026-12-19), and the owner approved the design and asked for all of it to be built the same day. How it is built was handed over ("the best architecture we can provide"): the choices below are the design's and the builders', **adopted by delegation** and `OPEN` until the owner confirms them (AGENTS.md rule 3). On 2026-12-22 the owner confirmed two of them: an app may leave out Stripe and Resend ([C9](#c9--the-minimum-of-2026-11-04)), and every pack is kept by default ([C3](#c3--picking---with-once)). [Open for the owner](#open-for-the-owner) lists what to confirm and the questions the work raised.
- **Date:** 2026-12-21 (direction and design 2026-12-19; built 2026-12-19 to 2026-12-21)
- **Decided by:** The owner gave the direction and approved the design on 2026-12-19, and authorized the one-time rewrite of the migrations ([C5](#c5--migrations-a-pack-owns-whole-files-and-the-one-time-rewrite)). Agents chose the details under the owner's delegation: for each, the most conservative option that fits the direction. A choice that would change an integration's behavior was not made.
- **Relates to:**
  - specification §2 (the approved providers), §3 (DEC-015), REPO-07, REPO-13, the new REPO-14, MIG-01 and deviation D-005 (§18), §21 and §23;
  - the design, [`00-brainstorming/2026-12-19-composable-integrations-design.md`](../00-brainstorming/2026-12-19-composable-integrations-design.md), and its plan, [`01-plans/2026-12-19-composable-integrations.md`](../01-plans/2026-12-19-composable-integrations.md);
  - [`docs/architecture.md`, "Packs"](../../docs/architecture.md#packs) (how packs work) and the catalogue in the template's [`README.md`](../../README.md), "Choose your integrations".
- **Amends:** no earlier ADR. The specification gains REPO-14 and a note under §2; REPO-13 is amended; D-005 is the recorded exception to MIG-01. The decisions of ADR-0001 to ADR-0006 stand.

## Context

The repository is public. On 2026-12-19 the owner said (spoken; quoted as said):

> "I need you to make sure that this repository is easy to use for developers. Like example, this repository is public, so in a sense, any other developer can just ask, can you integrate feature X, like for example Stripe or I don't know Clerk, from this repository. And cover all edge cases."

> "So I want it to be like a modular set of tools, that anyone can decide which kind of tool they want in their application, and just say, look into this repository. For the best architecture composition, like you can mix up different tools, no? So that is the goal. Like this needs to be like an open source um, version for any web app, for most of the integration already there, and with the best architecture we can provide through developing this set of tools, that anyone can just say, okay, use this repository, build me an app, use Clerk, Stripe, and Sentry, whatever, no? That is the goal."

> "they should be able to set it up quickly, so even without mentioning each jon [job] for each tool, we should already have that sorted"

And, on the migrations:

> "yes, also you can re do any migration files, we never applied them and no one has used our repo for now"

Until then every app made from the template got every integration: `pnpm init-template` offered no choice, a setting could switch some integrations off but their code, dependencies, settings, tables and documentation stayed, billing could not be switched off in production (ENV-02 requires `BILLING_MODE=live`), and nothing proved that an app with fewer integrations works.

Rules for reading this record:

- **Labels.** C1 to C9 name the choices; the items under each are numbered so that each can be confirmed or reversed alone, as in "C4, item 3". The labels are not requirement IDs.
- **Evidence.** All evidence is `mocked` or `local`. No provider was contacted, nothing was pushed or deployed, and CI's new `compose` job has NOT RUN remotely. A confirmation records a decision, not a verification.
- **What did not change.** Every integration's behavior, limits and edge cases; each job's provider; the owner's decisions of §3. DEC-001, DEC-006, DEC-013, DEC-014 and DEC-015 stay `OPEN`.

## C1 — Subtractive packs

- **Context.** Three approaches were weighed (the design's table): subtractive packs, additive packs (a lean core and a patch or codemod per tool), and switches only (everything ships, modes turn tools off).
- **Built.** Subtractive packs. The template stays one complete app, developed and tested whole. Each optional tool's footprint is owned explicitly, and `pnpm init-template --with <names>` deletes what the developer did not pick.
- **Adopted by delegation (`OPEN`).**
  1. Subtractive packs over additive packs, because patches rot against a changing core and no complete app would be tested, and over switches, because an app would still carry every tool's code, dependencies, tables and documentation.
  2. In the template every test still runs; only a trimmed copy loses the tests of the tools it left out. No test was weakened, skipped or deleted to make a selection pass.
  3. The cost is a maintenance tax: every change to a tool keeps its markers right, and the footprint check ([C8](#c8--the-checks)) names the fix.

## C2 — The catalogue and the core

- **Built.** Six packs, each one tool for one job with its provider already chosen (`scripts/lib/packs.mjs`, `PACKS`):

  | Name | Alias | Job | Provider |
  |---|---|---|---|
  | `stripe` | `billing` | Free and Pro subscriptions | Stripe |
  | `sentry` | `errors` | Error monitoring | Sentry |
  | `posthog` | `analytics` | Product analytics | PostHog |
  | `resend` | `email` | Transactional email | Resend |
  | `llm` | | LLM connectivity check | Anthropic or OpenAI |
  | `mcp` | `agents` | Read-only access for AI agents | MCP with Clerk OAuth |

  The core, in every app: Clerk (sign-in, organizations, roles and permissions), PostgreSQL and Supabase (data, row-level security), the Next.js web app and the FastAPI API, the Vercel configuration, the Integrations page, and the projects module that `pnpm new:module` copies.
- **Adopted by delegation (`OPEN`).**
  1. The developer picks jobs, never providers: each job keeps the provider §2 approved ("even without mentioning each [job] for each tool, we should already have that sorted"). Swapping a provider is not offered.
  2. Clerk and PostgreSQL are not optional: everything else rests on them.
  3. Cross-cutting ports stay in the core with a no-op adapter: the API's `Analytics` port (`NoopAnalytics`) and `ErrorReporter` (`NoopErrorReporter`), the web app's `track()` and `lib/error-reporting.ts`. Modules keep calling them; without the pack they send nothing. Logging and its redaction are core. These ports also leave room to swap a provider later.
  4. The catalogue is in the README and AGENTS.md points at it: name, alias, job, provider, what the pack brings, and keys. `pnpm init-template --list` prints it without what each pack brings, which is the README's prose and not a field of the manifest. A test fails when the README's names, aliases, jobs, providers or keys differ from the manifest.

## C3 — Picking: `--with`, once

- **Built.** `pnpm init-template … --with <names>` keeps the named packs and removes the others. Names are case-insensitive and aliases count; the core names (`clerk`, `postgres`, `supabase`, `vercel`) and `none` are accepted and keep nothing more, so `--with clerk` keeps the core alone; an unknown name is refused with the catalogue. Without `--with`, every pack is kept, as before; the owner confirmed this default on 2026-12-22 ([C9](#c9--the-minimum-of-2026-11-04) quotes the answer).
- **Adopted by delegation (`OPEN`).**
  1. The selection is made on the first run only (REPO-13: a finished copy is never touched again). The same `--with` again changes nothing; another is refused, naming the recorded selection. Before anything is deleted, the new `AGENTS.md` records the selection (under "Integrations in this app": the tools kept and left out, the template's repository and commit, and how to add a tool back), so a run that stopped part-way is finished by the same command. A finished copy without the record takes its selection from the files the packs own.
  2. The record is in `AGENTS.md` only. The design also named the README, but the README is the adopter's to rewrite, and one record is the source a later run reads. With `--keep-template-material`, a run that removes integrations appends the record to the kept `AGENTS.md`.
  3. On a copy not renamed yet and without a record, a `--with` that keeps a pack whose files are all gone is refused: the run cannot bring them back.
  4. Adding a tool back is a guided copy (the pack's manifest entry, its files and its marked regions, from the recorded commit, then `pnpm verify`), not a command.

## C4 — Ownership and markers

- **Built.** The manifest names, for each pack, the paths it owns, its npm and Python dependencies, its edits to JSON files, the identifiers that find its code and text, and its keys. Shared files mark a pack's lines in their own comment syntax. `docs/architecture.md`, "Packs", describes the forms.
- **Adopted by delegation (`OPEN`).**
  1. Ownership in order of preference: whole files and folders, then marked regions. Never deletion by pattern. Mixed files were split so that a pack owns whole files where its tests could move with them.
  2. Markers: a block of whole lines (start and end), or a line form at the end of a single line (in code, or a Markdown table row or list item). A region inside the regions of several packs goes when any of them goes.
  3. A removal only deletes: shared code is shaped so that deleting a pack's lines leaves correct, formatted code (a pack appends itself to a list, adds a term to a sum, wraps on a line of its own), never an alternative that needs a replacement line.
  4. JSON files hold no comments: a pack's keys there are structured edits (`deleteKeys`, `deleteWhere`) of `package.json`, `vercel.json` and `packages/contracts/config-cases.json`, whose cases name their pack in a `pack` field. In `.env.example` the tag line above a variable gains `pack=<name>`, and the variable goes with its pack.
  5. An app keeps the markers of the packs it kept: they are comments, and they map each tool's footprint.
  6. Lint and format configuration (ESLint, Prettier, Ruff) holds no markers (AGENTS.md rule 7). It is the same in every app and allowlisted, so it may name a tool the app left out.
  7. The allowlist (`ALLOW`) names, each with its reason, the files that mention providers in every app: the specification, the ADRs, the evidence, the design and the plans (history), the secret-scan rules and their self-test, the generated files, the lint and format configuration, and the pack machinery. A file on the allowlist is never rewritten by a removal.
  8. CSS has no marker form. A style only a pack uses stays in every app: the Pro badge's rule in `apps/web/src/app/globals.css` (see [question 2.4](#open-for-the-owner)).

## C5 — Migrations: a pack owns whole files, and the one-time rewrite

- **Context.** The runner records each migration's SHA-256 and refuses an applied one whose bytes changed, and MIG-01 makes migrations immutable once merged. Markers in SQL would change a file's bytes in every app that removes a pack.
- **Answer.** Decided by the owner on 2026-12-19: "yes, also you can re do any migration files, we never applied them and no one has used our repo for now".
- **Built.** Deviation D-005 (§18): the billing statements of `20261014000001_core_schema.sql` moved, unchanged and in the same order, to the front of `20261014000003_billing_reconciliation.sql`, and comments in two core migrations that named an integration describe the mechanism instead. No migration was renumbered or renamed. A fresh database dumps byte-identical to the earlier files'. Removing a pack deletes its migration files; no core migration names a pack.
- **Adopted by delegation (`OPEN`).**
  1. Packs own whole migration files; a marked region in SQL, between statements, is the fallback the footprint check accepts, and none is used.
  2. The moved statements went into an existing billing migration rather than a renumbered file, because consecutive versions leave no slot and core files are never renumbered.
  3. A database that applied migrations whose files a removal then deleted is not refused: `pnpm db:migrate` warns, naming each applied version with no file and `pnpm db:reset --yes`, and goes on. The design had said it would be refused as modified; a warning is the less disruptive reading, because the remaining files are unchanged ([question 2.7](#open-for-the-owner)). A database that applied the migrations as they were before the rewrite is refused as modified, as for D-003; `pnpm db:reset --yes` fixes a local one. The docs say to run `init-template` before the first `pnpm db:migrate`.

## C6 — The flow after a removal

- **Built.** After it removes integrations, `init-template` brings the tree back in line, in order: `pnpm install --lockfile-only`, `uv lock` (in `apps/api`), `pnpm bootstrap`, `pnpm format`, and `pnpm contracts`. It turns each link to a removed file, or to a heading a removal deleted, into plain text, so `pnpm check:links` passes. `--dry-run` lists what would go; `--list` prints the catalogue.
- **Adopted by delegation (`OPEN`).**
  1. When a removal breaks the API document for a client (any change `pnpm contracts:compat` calls breaking: for example, an operation left it, or a parameter lost an enum value), the run raises `API_VERSION` in its leading non-zero component, so `pnpm contracts:compat` holds against the template's document (API-09).
  2. `--no-install` prints the commands instead of running them; a command that fails stops the run and names the commands that finish the job, with the removal and the record already written.
  3. The whole tree is formatted with `pnpm format`, rather than only the files a removal rewrote.
  4. The first run also removes the template's own tooling, an internal pack named `template` that `--with` never takes: the design notes and plans, the footprint check, the selection runs, their tests and scripts, CI's `compose` job, the README's catalogue and the `packs` step of `pnpm verify`. `--keep-template-material` keeps it.

## C7 — Supported selections

- **Built.** `SELECTIONS` in the manifest: `core` (no pack), `no-<name>` for each of the six packs (the other five kept), and `readme-example` (Clerk, Stripe and Sentry). With the template itself (every pack), they put every pair of packs in each of its four on/off states, where interactions between tools hide.
- **Adopted by delegation (`OPEN`).**
  1. These eight selections are the supported ones (REPO-14). Any other selection is accepted by `--with` and expected to work, but is not proven by CI.

## C8 — The checks

- **Built.**
  - `pnpm check:packs`, the footprint check: markers parse and name known packs, an SQL marker sits between statements, every owned path exists, a pack's identifiers appear only in its owned paths, the allowlist and its markers, every matching `.env.example` variable is tagged, every matching JSON file is one of the pack's edits, and every allowlist entry has a reason and a file. A failure names the file, the line, the pack and the fix. It is a quick step of `pnpm verify`, in the `web` job, so CI's web job runs it.
  - `pnpm test:compose`: on a fresh copy trimmed to a selection, as init delivers it, every gate: the API's lint, format, types, import boundaries and migration lint, the full API test suite on its own database, the web app's types, lint, format and tests, the links, the account-free build with the bundle scan, the browser tests (`--e2e`), the copy's own script tests, the contract's compatibility with the template's, the placeholders, `test:init-template`, and the footprint check that the packs left out are gone. Only then is a module generated: the lint, format and type gates run again with it, then its own tests. A test gate fails when no test passed. CI's `compose` job runs every preset, with the network (`--install`) and the browser tests.
  - `pnpm test:init-template` also checks that a copy without a pack has no trace of it (`scripts/check-packs.mjs --absent`).
- **Adopted by delegation (`OPEN`).**
  1. The footprint check on a trimmed copy audits only the packs left out; the kept packs are audited in the template by `pnpm check:packs`.
  2. The template pack's files and its regions may name every pack, since that tooling never reaches an app.
  3. `pnpm verify` does not run `pnpm test:compose`: eight copies take too long for a pre-push check. CI runs them in parallel.

## C9 — The minimum of 2026-11-04

- **Context.** §2 lists every provider as approved. On 2026-11-04 the owner named "the minimum" set of integrations: "The minimum is supabase, stripe, clerk, vercel, resend" (DEC-015).
- **Built.** The template still ships every approved provider, each the default and only provider for its job. What changes is that an app made from it may leave a job out, billing and email included. §2 says so in a note.
- **Confirmed by the owner on 2026-12-22**, answering whether an app may leave out Stripe and Resend, and what setup keeps by default: "yes apps can leave out Stripe and Resend, keep everything by default, but everything is still modular".
  1. Billing and email are optional packs, like the others: "the minimum" is what the template ships, not what every app must keep.

## Open for the owner

1. **Confirm or reverse the choices adopted by delegation**, item by item: C1 to C8. Until confirmed, each stays `OPEN` and stands as built. C9, and C3's default, were confirmed on 2026-12-22.
2. **Answer the questions the work raised.** What stands meanwhile follows each question. Questions 1 and 2 are answered; they keep their numbers.
   1. **The minimum (C9).** May an app leave out billing (Stripe) and email (Resend), which the owner called part of the minimum on 2026-11-04? **Answered on 2026-12-22: yes.** Nothing changes in what was built.
   2. **The default (C3).** Without `--with`, every pack is kept, as before. Should the default be the core alone, or the minimum? **Answered on 2026-12-22: keep everything.** Nothing changes in what was built.
   3. **Adding a tool back (C3, item 4).** It is a guided copy, documented in the record. Should it become a command, which the design left out as a non-goal?
   4. **CSS (C4, item 8).** The Pro badge's style stays in every app, unused without billing. Add a block marker form for CSS, or move the rule into a file billing owns?
   5. **The `compose` job (C8).** It runs eight selections, each a full set of gates on its own copy, for every pull request and every push to main. Should it be a required check (the GitHub settings are the owner's to apply, P-6), run on a schedule instead, or stay as it is?
   6. **The record (C3, item 2).** It is in `AGENTS.md` only. Should the README carry it too, as the design said?
   7. **Migrations whose files are gone (C5, item 3).** The approved design said a database that applied migrations a removal then deleted is refused as modified. As built, `pnpm db:migrate` warns, naming each such version and `pnpm db:reset --yes`, and applies the rest. Keep the warning, or refuse such a database?
   8. **A sentence about a group of packs (C4, item 2).** A marked region goes when any of its packs goes; no form keeps a region while any of its packs stays. So a shared sentence that introduces a group of packs' lines stays in every app, the core included, and is worded to read without them: the "Telemetry production" step in `docs/deployment.md` (D15), its row in `docs/setup.md`, the "Integration modes" header in `.env.example`, and the test events of `--send-test-events` in `apps/api/app/doctor.py`'s evidence record. Add an any-of marker form, so such a sentence goes with the last of its packs?
