# Setup

A linear guide from `git clone` to a running local app, a configured sandbox environment, and a first preview deployment. Do the parts in order; each ends with a command that says whether you are done.

1. [Part 1: Local, no accounts](#part-1-local-no-accounts). Tests, build and API run with no account and no key.
2. [Part 2: Sandbox accounts and keys](#part-2-sandbox-accounts-and-keys). The web app needs a free Clerk account; every other provider is optional.
3. [Part 3: First preview deployment](#part-3-first-preview-deployment). Summary; the detail is in [deployment.md](deployment.md).

Reference material is elsewhere: what each provider does and how it fails is in [integrations.md](integrations.md); every variable is in [`.env.example`](../.env.example); procedures after launch are in [operations.md](operations.md); what is not verified is in [limitations.md](limitations.md).

## Manual-steps checklist

Everything in this guide is a command, except the steps below. Only a person can do these: create an account, copy a key, change a dashboard-only setting, or authorize a change to a remote service. Everything else is automated: the template renames itself, creates `.env`, migrates the database, and verifies each integration.
With billing, it also creates the Stripe product and prices and starts the Stripe listener. <!-- pack:stripe -->
The commands that change a provider account or a hosted database also need the owner's authorization (A3).

Each row has an ID. The step in the guide that does it carries a bold tag made of `YOU` and the same ID. `pnpm test:scripts`, which `pnpm verify` and CI run, fails and names the ID when a row has no tag, a tag has no row, or an ID appears twice on either side (`scripts/tests/manual-steps.test.mjs`). It compares IDs, not wording.

### Needed to run locally

| ID | Step | Guide |
|---|---|---|
| L1 | Install Node.js, pnpm, uv and Docker. No account, no key | [Prerequisites](#prerequisites) |

### Needed for sandbox

| ID | Step | You get | Guide |
|---|---|---|---|
| S1 | Create a Clerk account and an application; use its Development instance | A Clerk instance | [Clerk](#clerk) |
| S2 | Enable Organizations with **Membership optional** | The personal workspace appears | [Clerk](#clerk) |
| S3 | Copy the publishable and secret key into `.env` | `NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY`, `CLERK_SECRET_KEY`; `pnpm dev` starts | [Clerk](#clerk) |
| S12 | Decide whether users may delete their own account (Clerk: User & authentication > User model) | Self-deletion on or off, as you decide. A deletion takes effect in the app only once the Clerk webhook (D12) reaches the API; a local sandbox has no such webhook | [Clerk](#clerk) |
| S4 | Create a Stripe sandbox and put its `sk_test_` key in `.env` | `STRIPE_SECRET_KEY` | [Stripe](#stripe) | <!-- pack:stripe -->
| S5 | Save the Customer Portal settings and turn off bank debits in the Stripe Dashboard (test mode) | The portal check passes; Pro is not granted before funds arrive | [Stripe](#stripe) | <!-- pack:stripe -->
| S6 | Set Billing > Revenue recovery > Retries to cancel or mark unpaid | Pro does not last forever on `past_due` | [Stripe](#stripe) | <!-- pack:stripe -->
| S7 | Install the Stripe CLI, or copy the signing secret of a webhook destination from the Stripe Dashboard into `.env` | `pnpm dev` starts with sandbox billing; the CLI also gives it local webhooks | [Stripe](#stripe) | <!-- pack:stripe -->
| S8 | Optional: create a Supabase project and copy its two pooler strings | A hosted database | [Supabase](#supabase-optional-hosted-database) |
| S9 | Create a PostHog project; copy the project token; enable "Discard client IP data" | `NEXT_PUBLIC_POSTHOG_KEY` | [PostHog](#posthog) | <!-- pack:posthog -->
| S10 | Create the Sentry project(s); copy the DSNs; enable "Prevent storing of IP addresses" | `SENTRY_DSN`, `NEXT_PUBLIC_SENTRY_DSN` | [Sentry](#sentry) | <!-- pack:sentry -->
| S11 | Set `LLM_MODE=disabled`, or create a provider key with a spending limit | `LLM_*` | [LLM provider](#llm-provider) | <!-- pack:llm -->
| S13 | Optional: create a Resend account, verify your sending domain, and create an API key | `RESEND_API_KEY`, `EMAIL_FROM`, `EMAIL_MODE=sandbox` | [Resend](#resend) | <!-- pack:resend -->
| S14 | Optional: create a search provider key (Tavily, Brave or Exa) with a spending limit | `WEBSEARCH_API_KEY`, `WEBSEARCH_PROVIDER`, `WEBSEARCH_MODE=sandbox` | [Web search](#web-search) | <!-- pack:websearch -->
| S15 | Optional: to read real web pages, set `SCRAPE_MODE=sandbox` (no account); for pages drawn by JavaScript, create a Firecrawl key with a spending limit | `SCRAPE_MODE`, `SCRAPE_PROVIDER`, `SCRAPE_API_KEY` | [Reading web pages](#reading-web-pages) | <!-- pack:scrape -->
| S16 | Optional: create a private bucket of an S3-compatible store, a key for it, and a CORS rule for your web app's origin | `FILES_S3_*`, `NEXT_PUBLIC_FILES_ORIGIN`, `FILES_MODE=sandbox` | [File store](#file-store) | <!-- pack:files -->
| S17 | Optional: to send webhooks for real, set `OUTGOING_WEBHOOKS_MODE=sandbox` and a signing key | `OUTGOING_WEBHOOKS_MODE`, `OUTGOING_WEBHOOKS_SIGNING_KEY` | [Sending webhooks](#sending-webhooks) | <!-- pack:outgoing-webhooks -->
| S18 | Optional: create a reranking provider key (Cohere, Voyage or Jina) with a spending limit, or name a server of your own | `RERANK_API_KEY`, `RERANK_PROVIDER`, `RERANK_MODE=sandbox` | [Reranking](#reranking) | <!-- pack:rerank -->
| S19 | Optional: to search a real scholarly index, set `SCHOLAR_MODE=sandbox` (no account); for an allowance of your own, create a key at OpenAlex or Semantic Scholar, or give Crossref a contact address | `SCHOLAR_MODE`, `SCHOLAR_PROVIDER`, `SCHOLAR_API_KEY`, `SCHOLAR_CONTACT_EMAIL` | [Scholarly works](#scholarly-works) | <!-- pack:scholar -->
| S20 | Optional: to read real scans, create a Mistral key with a spending limit | `OCR_API_KEY`, `OCR_MODE=sandbox` | [Reading scans](#reading-scans) | <!-- pack:ocr -->
| S21 | Optional: for tools of other systems, name each server and the tools the assistant may use of it, and make a token at each that can do no more than those tools need | `CONNECTORS_SERVERS`, `CONNECTORS_TOKENS`, `CONNECTORS_MODE=sandbox` | [Tools of other systems](#tools-of-other-systems) | <!-- pack:connectors -->

### Needed to deploy

| ID | Step | Guide |
|---|---|---|
| D1 | Create the Vercel project from the Git repository | [Set up Vercel](deployment.md#set-up-vercel) |
| D2 | Select the Services Framework Preset; keep access to system environment variables enabled | [Set up Vercel](deployment.md#set-up-vercel) |
| D3 | Set the function region to your database's region | [Set up Vercel](deployment.md#set-up-vercel) |
| D4 | Add the environment variables for Preview and Production | [Variables](deployment.md#variables-which-service-reads-what) |
| D5 | Decide Deployment Protection; create two bypass secrets, one for webhook URLs and one for tools | [Set up Vercel](deployment.md#set-up-vercel) |
| D6 | Choose the Vercel plan (Hobby is non-commercial) | [Set up Vercel](deployment.md#set-up-vercel) |
| D7 | Add the platform rate-limit rule | [Set up Vercel](deployment.md#set-up-vercel) |
| D8 | Create the GitHub Environments and their `MIGRATION_DATABASE_URL` secret | [Set up GitHub](deployment.md#set-up-github) |
| D9 | Create the branch ruleset with the required checks | [Owner steps that change GitHub settings](#owner-steps-that-change-github-settings) |
| D10 | Turn on push protection and private vulnerability reporting | [Owner steps that change GitHub settings](#owner-steps-that-change-github-settings) |
| D11 | Decide on CodeQL (a license for private repositories) | [Set up GitHub](deployment.md#set-up-github) |
| D12 | Create the webhook endpoints of each deployed environment: Clerk's, and those of the integrations you use | [Preview deployments](deployment.md#preview-deployments) |
| D13 | Set up the Clerk production instance (domain, DNS, certificates, OAuth, Paths, webhook, live keys) | [Clerk production instance](deployment.md#clerk-production-instance) |
| D14 | Repeat the Stripe setup in live mode | [Stripe live mode](deployment.md#stripe-live-mode) | <!-- pack:stripe -->
| D15 | Create the production projects of the telemetry providers the app includes, if any | [Telemetry production](deployment.md#telemetry-production) |
| D16 | Put your Clerk user ID in `DIAGNOSTICS_OPERATOR_IDS` | [Verify the first preview](deployment.md#verify-the-first-preview) |
| D17 | Make the adopter decisions (contacts, the licence of your own code, data policy, backups, performance targets) | [Before you launch](deployment.md#before-you-launch) |
| D18 | Verify the production sending domain in Resend and create a production key, or set `EMAIL_MODE=disabled` | [Resend production](deployment.md#resend-production) | <!-- pack:resend -->
| D19 | If the app sends webhooks, set the production signing key and mode, and run `drain-outbox` often enough for retries; else set `OUTGOING_WEBHOOKS_MODE=disabled` | [Webhooks production](deployment.md#webhooks-production) | <!-- pack:outgoing-webhooks -->
| D20 | If the app takes uploads, create the production bucket, its key and its CORS rule; else set `FILES_MODE=disabled` | [File store production](deployment.md#file-store-production) | <!-- pack:files -->
| D21 | If the app calls a language model, create a production key with a spending limit; else set `LLM_MODE=disabled` | [Language model production](deployment.md#language-model-production) | <!-- pack:llm -->
| D22 | If the app searches the web, create a production key with a spending limit; else set `WEBSEARCH_MODE=disabled` | [Web search production](deployment.md#web-search-production) | <!-- pack:websearch -->
| D23 | If the app reads web pages, set the production mode and your user agent, and for Firecrawl a production key with a spending limit; else set `SCRAPE_MODE=disabled` | [Web page reading production](deployment.md#web-page-reading-production) | <!-- pack:scrape -->
| D24 | If the app reranks, create a production key with a spending limit; else set `RERANK_MODE=disabled` | [Reranking production](deployment.md#reranking-production) | <!-- pack:rerank -->
| D25 | If the app searches scholarly works, set the production mode and what the chosen index asks for (a key at OpenAlex or Semantic Scholar, a contact address at Crossref); else set `SCHOLAR_MODE=disabled` | [Scholarly works production](deployment.md#scholarly-works-production) | <!-- pack:scholar -->
| D26 | If the app reads scans, create a production key with a spending limit and tell your users where their files go; else set `OCR_MODE=disabled` | [Reading scans production](deployment.md#reading-scans-production) | <!-- pack:ocr -->
| D27 | If the assistant uses tools of other systems, set the production servers, tokens and `CONNECTORS_MODE=live`; else set `CONNECTORS_MODE=disabled` | [Tools of other systems in production](deployment.md#tools-of-other-systems-in-production) | <!-- pack:connectors -->

### Authorizations only the owner can give

| ID | Step | Guide |
|---|---|---|
| A1 | Push to a remote repository, or change its settings | [Authorizations](deployment.md#authorizations) |
| A2 | The first preview deployment, with sandbox credentials | [Authorizations](deployment.md#authorizations) |
| A3 | Commands that change a provider account or a hosted database (`--send-test-events`, `pnpm check:setup` where one of its checks writes or spends, `E2E_SANDBOX=1 pnpm test:e2e`, which creates a user in your Clerk development instance, `pnpm verify:sandbox`, which runs it, the commands of the integrations you use, `--allow-remote`, the Database migrate workflow), or the same actions through a provider's MCP server or CLI | [Authorizations](deployment.md#authorizations) |
| A4 | A production release | [Authorizations](deployment.md#authorizations) |
| A5 | Live verification in production | [Authorizations](deployment.md#authorizations) |

An agent working in this repository must not do an A step on its own (AGENTS.md rule 1). In Parts 1 to 3, a command that needs one says so.

#### Owner steps that change GitHub settings

These steps change settings of the repository on GitHub (A1). The owner applies them, and no agent does (answered by the owner on 2026-12-16, [ADR-0006](../dev-docs/adr/0006-owner-answers-round-adopted-decisions.md)). They are D9 and D10 of the checklist above. Each starts on the repository's main page on GitHub, at **Settings**.

1. **Secret scanning push protection** (D10, [GitHub: push protection](https://docs.github.com/en/code-security/secret-scanning/enabling-secret-scanning-features/enabling-push-protection-for-your-repository)). In the "Security and quality" section of the sidebar, click **Advanced Security**. Push protection requires Secret Protection: if it is not enabled, click **Enable** to the right of "Secret Protection". Then, in the "Secret Protection" section, click **Enable** to the right of "Push protection".
2. **Private vulnerability reporting** (D10, [GitHub: private vulnerability reporting](https://docs.github.com/en/code-security/security-advisories/working-with-repository-security-advisories/configuring-private-vulnerability-reporting-for-a-repository)). On the same **Advanced Security** page, click **Enable** to the right of "Private vulnerability reporting". GitHub offers it to the owners and administrators of public repositories. `SECURITY.md` names it as a good reporting channel, once it is enabled.
3. **A branch ruleset that requires the checks and, with a second maintainer, the code owners' review** (D9, [GitHub: rulesets](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/creating-rulesets-for-a-repository)):
   1. In the sidebar, under "Code, planning, and automation", click **Rulesets**, then **New ruleset** > **New branch ruleset**.
   2. Enter a ruleset name, and set "Enforcement status" to **Active** (the default is Disabled). Under "Target branches", add a target: the default branch. Leave the bypass list empty unless someone must be able to skip the rules.
   3. Select "Require status checks before merging", and add these checks, which are the job names in `ci.yml`: `API — lint, types, tests, audit`, `API — Supabase Postgres image`, `Web — lint, types, tests, build, e2e`, `Deployment configuration — vercel build, no deployment`, `Secret scan`.
      With containers, also `Containers — build the images and run the stack`. <!-- pack:docker -->
   4. Select "Require a pull request before merging". Its option "Require review from Code Owners" makes the owners that `pnpm init-template --code-owners` wrote into `.github/CODEOWNERS` approve changes to the migrations, the workflows and the scripts CI runs, the dependency files and the security configuration (SEC-12). GitHub's documentation says that with it on, "any pull request that modifies content with a code owner must be approved by that code owner". GitHub does not let the author of a pull request approve it (GitHub's documented behavior, NOT VERIFIED here). With a single maintainer, leave the option off; once a second maintainer exists, edit the ruleset and turn it on.
   5. Click **Create**.

Nothing in the template changes these settings.

---

## Part 1: Local, no accounts

You get: dependencies installed, a migrated local database, a passing test suite, an account-free production build, and a running API. The web app itself needs the Clerk keys of Part 2: [why](#what-the-placeholder-clerk-keys-do).
To see it before you have any, run `pnpm demo` in a clone of the template: the whole app, signed in, with sample data and a stand-in for Clerk ([the demo](../tools/demo/README.md)). <!-- pack:template -->

### Prerequisites

**[YOU L1]** Install:

| Tool | Version | Where it is pinned | Check |
|---|---|---|---|
| Node.js | 24 LTS recommended; 22.12 or newer works | `.nvmrc` (`24`), `engines.node` in `package.json` (`>=22.12`) | `node --version` |
| pnpm | 10.34.10 | `packageManager` in `package.json`; `.npmrc` makes pnpm 9.7 or later run it | `pnpm --version` in the repository |
| [uv](https://docs.astral.sh/uv/) | 0.13.6 or newer (CI uses 0.13.14): an older one cannot download the Python release of the next line, and one before 0.13.4 has known vulnerabilities | `.github/workflows/ci.yml` | `uv --version` |
| Python | 3.12 (`>=3.12,<3.13`); `pnpm api:sync` installs 3.12.16, the release CI runs (uv downloads it when missing) | `requires-python` in `apps/api/pyproject.toml`, `apps/api/.python-version`; the release in `api:sync` (`package.json`), each workflow's `setup-uv` step, and `CI_PYTHON` (`scripts/lib/verify.mjs`) | After `pnpm bootstrap`: `cd apps/api && uv run python --version` |
| Docker | Recent; runs the local PostgreSQL 17 container | `docker-compose.yml` | `docker compose version` |
| git | Any recent version | | `git --version` |

- `.python-version` says only `3.12`: the deployment platform reads it too, documents major.minor there, and runs its own 3.12 release. Developers and CI share one patch release because the standard library's answers can differ between releases; `pnpm verify` names the interpreter it ran on. To move to another release, change the four places above together (tests name them). Where uv cannot download it, `cd apps/api && uv sync --locked` uses an installed 3.12.
- Any pnpm from 9.7 on works: `.npmrc` makes it download the pinned release (10.34.10) once, into pnpm's home folder, and hand every command in the repository to it. `pnpm --version` in the repository prints `10.34.10`; your global pnpm does not change. Without pnpm: on Node 24 and earlier, `corepack enable` (Corepack reads `packageManager`). Node 25 and later no longer distribute Corepack ([Node.js 25.0.0 release notes](https://nodejs.org/en/blog/release/v25.0.0)): run `npm install -g pnpm@10.34.10`, or `npm install -g corepack` first.
- pnpm installs no dependency version younger than 15 days (`minimumReleaseAge` in `pnpm-workspace.yaml`, SEC-04; decided by the owner on 2026-12-16), and runs no dependency's install script unless `pnpm.onlyBuiltDependencies` in `package.json` allows it (it allows none).
- Optional, installed when you reach the step that needs them: Playwright's Chromium for the end-to-end tests (`pnpm --filter web exec playwright install chromium`), and `gitleaks` for the pre-commit hook (the hook falls back to a pinned container image when Docker is running).
  With billing, the Stripe CLI (S7) too. <!-- pack:stripe -->
- macOS and Linux. On Windows use WSL, or run `pnpm dev:api` and `pnpm dev:web` in two terminals.

### Steps

1. **Get the code.**

   ```bash
   git clone <repository-url> your-product && cd your-product
   ```

   The template's `<repository-url>` is `https://github.com/yexin01/webapp-template.git`. <!-- pack:template -->
   Success: the folder holds `package.json`, `apps/`, `docs/`.

2. **Rename the template.** Run this once, before your own changes:

   ```bash
   pnpm init-template --name "Your Product" --slug your-product \
     --security-contact security@your-product.example \
     --conduct-contact conduct@your-product.example \
     --code-owners "@your-org/your-team"
   ```

   Add `--db-port <port>` to move the local PostgreSQL port (to run several projects side by side). Add `--dry-run` to list what would change.

   Add `--with <names>` to keep only the integrations your app needs: the core (sign-in and organizations, the database, the web app and the API) stays, and each optional integration you do not name is removed with its code, dependencies, settings, migrations, tests and documentation. `pnpm init-template --list` prints the names, and [architecture.md](architecture.md#packs) says how the removal works. Choose now: the first run makes the choice and records it in `AGENTS.md`, the same `--with` again changes nothing, and another is refused. A run that would delete a folder holding a file git neither tracks nor ignores, or a change that is not committed, changes nothing and names them; a run in a checkout git cannot read changes nothing either. After a removal the run relocks the dependencies, installs them, formats the code (`pnpm format`) and regenerates the API contract; `--no-install` prints those commands instead. These take a while, and the run names them before it starts them: if it is stopped among them (a command timeout, Ctrl-C), run those commands yourself, because running `init-template` again does not. Run this step before step 4: a removal deletes the migrations of the integrations left out, and a database that applied them keeps their versions ([Troubleshooting](#troubleshooting)).

   `--code-owners` names who must review changes to the migrations, the workflows and the scripts CI runs, the dependency manifests and lockfiles, and the security configuration (`.github/CODEOWNERS` lists the paths): one or more owners separated by single spaces, each a GitHub user (`@name`; an Enterprise Managed User's login ends in an underscore and the enterprise's short code, as in `@mona-cat_octo`), a team (`@org/team-slug`) or an email address. `pnpm init-template` checks only the form of each owner. Whether GitHub accepts an owner, an Enterprise Managed User's login included, is GitHub's verdict, and nothing in the template asks GitHub for it. Once the file is on GitHub, open `.github/CODEOWNERS` there: GitHub highlights the errors it finds, and skips a line whose syntax is invalid. The REST API lists the errors GitHub detects in the file: `GET /repos/{owner}/{repo}/codeowners/errors`, for the default branch unless `ref` names another branch, tag or commit ([GitHub: about code owners](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/about-code-owners), [list CODEOWNERS errors](https://docs.github.com/en/rest/repos/repos#list-codeowners-errors)). A code owner needs write access to the repository, and a team must be visible and have write access. An Enterprise Managed User cannot be named by an email address. The review is required only once a branch ruleset asks for it ([D9](#owner-steps-that-change-github-settings)).

   Success: it prints a JSON report with `"envCreated": true`. It renamed the product, filled in `SECURITY.md`, `CODE_OF_CONDUCT.md` and `.github/CODEOWNERS`, named the Docker Compose project after the slug, created `.env` from `.env.example` (no credential is copied), and removed the template's own records (`proofs/`, `docs-notes/`, the template's evidence files) and the factory's code (`tools/factory/`, and `tools/` when nothing else is left in it). The specification and the ADRs stay as inherited reference. Pass `--keep-template-material` to keep the removed records.
   The words that describe the template are yours to replace: the first lines of `README.md`, the headline and the sentence under it in `apps/web/src/app/page.tsx`, and the description in `apps/web/src/app/layout.tsx`.
   With the public site, its text is yours to write too: `pnpm check:placeholders`, a step of `pnpm verify`, names the files and fails until you have ([Public site](features/site.md#write-your-text)). <!-- pack:site -->

   The rename adds one file, `dev-docs/evidence/README.md`, and stages it (`git add`), because `pnpm verify` stops, naming the file, at any file git does not track yet: its generator check works on a copy of the files git tracks. Commit when you like.

   Otherwise: the error names the option and its rule (a name of up to 60 characters; a lowercase slug; both contacts and the code owners while the placeholders remain). Re-running with the same values changes nothing; re-running with different values is refused. To try the template without renaming it, run `cp .env.example .env` instead of this step, and so too in a new clone of an app that was already made with it: the app is named, and a clone has no `.env`.

3. **Install dependencies.**

   ```bash
   pnpm bootstrap
   ```

   On a clone that pnpm 9 installed (made before 2026-12-16, when the template moved to pnpm 10), delete `node_modules` and `apps/web/node_modules` once first (`rm -rf node_modules apps/web/node_modules`), then run `pnpm bootstrap`. pnpm 10 keeps its packages in a new store and no longer links eslint and prettier into the root `node_modules`, and installing over pnpm 9's `node_modules` keeps pnpm 9's links there: a mixed tree.

   Success: it ends without an error, and `apps/api/.venv` exists. It installs the JavaScript packages from the lockfile (`pnpm install --frozen-lockfile`) and the Python packages with `uv sync --locked`, which also fails when `apps/api/pyproject.toml` has moved past `apps/api/uv.lock`. Otherwise: a version error, or a lockfile-format error from pnpm, means a prerequisite is older than required. After you edit a dependency, a frozen install fails until its lockfile is updated: run `pnpm install` (`pnpm-lock.yaml`) or `pnpm api:lock` (`apps/api/uv.lock`; uv's message says `uv lock`, which must run in `apps/api`), then commit the lockfile. Do not edit the lockfiles by hand.

4. **Start the database and apply the migrations.**

   ```bash
   pnpm db:up
   pnpm db:migrate
   ```

   Success: `pnpm db:up` returns once the container is healthy. `pnpm db:migrate` prints `{"applied": [...]}` with the versions it applied; a second run prints `{"applied": []}`. The database listens on the port in `docker-compose.yml`, which is also in `DATABASE_URL`.

   Had this database running from an earlier version of the template? Its volume has a new name (`pgdata-glibc`), so the database starts empty: run `pnpm db:migrate` again. The old data is still in the volume `<folder>_pgdata`, which `docker volume ls` lists and `docker volume rm <folder>_pgdata` removes, with everything in it.

   Otherwise: if Docker is not running, start it. If the port is taken, run step 2 again with the same `--name` and `--slug` and a `--db-port <port>`: it moves the port in `docker-compose.yml`, `.env.example` and the test defaults (the API tests, the browser tests, the performance server and CI), and does not touch your `.env`, so change the port in its `DATABASE_URL` yourself. If you skipped step 2, edit the port in `docker-compose.yml` and `DATABASE_URL`, and export `TEST_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:<port>/app` in the shell that runs `pnpm test` and `pnpm verify`: the tests use the port in `DEFAULT_TEST_DATABASE_URL` (`apps/api/tests/conftest.py`) and would create their `app_test_*` databases on any server that listens there.

   Optional: `pnpm db:seed --yes` loads deterministic synthetic rows. They are fixtures, not Clerk accounts: signing in creates your own user row, so the seeded users and organizations never appear in the app. `pnpm db:reset --yes` drops the schema `app` and the migration ledger, re-applies the migrations and seeds; objects a migration creates outside `app` survive it. Both refuse unless `APP_ENV` is `local` or `test` and the database is local; `pnpm db:reset` deletes local data, so ask first if it is not yours.

5. **Optional: scan commits for secrets.** `pnpm hooks:install` points git at `scripts/git-hooks`. Its pre-commit hook runs gitleaks on the staged changes with the CI rules (`.gitleaks.toml`), using `gitleaks` on your PATH, else a pinned container image when Docker is running, else it refuses the commit and says so. Undo with `git config --unset core.hooksPath`. Without gitleaks, `pnpm verify`'s self-test of the secret scan uses the same image, offline and only when Docker already has it (it never pulls it), and is skipped otherwise.

6. **Check the setup.**

   ```bash
   pnpm check:setup
   ```

   Success: exit status 0. It validates the configuration, then prints a result per integration, the outbox insert policy check, an evidence block, and "Manual steps still needed". With the shipped values the database and the outbox insert policies pass and everything else is skipped. It names Clerk as not configured: a warning here, a stop for `pnpm dev`. Nothing is sent to a provider in `mock` or `disabled` mode.

   Otherwise: it lists each problem by variable name, never its value. Edit `.env` and run it again. The API does not reload `.env`: restart `pnpm dev` after every edit.

7. **Run the checks.**

   ```bash
   pnpm verify:quick
   ```

   Success: it ends with a table in which no step failed (lint, format, types, API tests against the database, web tests). Otherwise: its preflight prints the fix command for a missing tool, dependency or database (`pnpm db:up`).

8. **Run the API.**

   ```bash
   pnpm dev:api
   ```

   In another terminal: `curl -s http://127.0.0.1:8000/api/v1/health` answers `{"status":"ok"}`, and `curl -s http://127.0.0.1:8000/api/v1/ready` answers `{"status":"ready","checks":{"database":"ok"}}`. The OpenAPI document is at `/api/v1/openapi.json`. Stop it with Ctrl-C.

### What the placeholder Clerk keys do

`.env.example` ships a Clerk key pair that is well formed and fake: the publishable key names the host `clerk.not-configured-yet.invalid`, a reserved domain nobody can register, so it can never match a real instance, and the secret key is `sk_test_clerk_not_configured_yet`. With it:

- The builds, the tests, the API and `pnpm check:setup` work with no account. The API reports "Clerk: mock, Not configured".
- `pnpm dev` stops before it starts anything: "Clerk is not configured ... The web app cannot load a page without a Clerk instance". Reason: with a development publishable key, Clerk's middleware sends every page request to Clerk's Frontend API first, and the placeholder's host cannot be reached. So no page of the web app, and no sign-in, is available until you paste real keys (Part 2, Clerk).
- Production refuses it: both apps reject a `pk_test_` key when `APP_ENV=production`.

### You are done with Part 1 when

`pnpm check:setup` exits 0 and `pnpm verify:quick` ends without a failed step. For the checks of CI's api, web and secrets jobs (add the account-free end-to-end tests in a browser, the production build, the audits and the secret scan), install Chromium once, run `git add -A` (step 2), and run `pnpm verify`; it takes several minutes, and a step that cannot run (gitleaks not installed, or no scanner for the secret scan's self-test) is reported as skipped. CI's other jobs have their own commands, among them `pnpm test:vercel-build` (the deployment configuration) and `pnpm test:supabase` (Supabase's PostgreSQL image, needs Docker); the CodeQL scan runs only on GitHub. `pnpm verify --help` lists its options.
CI's `docker` job runs `pnpm test:docker`: it builds the container images and runs the stack (needs Docker and the network). <!-- pack:docker -->
In the template itself, CI's web job also runs `pnpm test:recipe` and `pnpm test:demo`, which `pnpm verify` does not. <!-- pack:template -->

### An agent on a new machine or in a sandbox

The rules are in `AGENTS.md`. `.gemini/settings.json` (read by Gemini CLI, in a folder you trust) and `.aider.conf.yml` (read by Aider, started at the repository's root) only point to it; an agent that reads `AGENTS.md` needs no file of its own.

**With the dev container** (`.devcontainer/`, for an editor or a hosted workspace that opens dev containers): Node, pnpm, uv, gitleaks and a Docker daemon of its own are there. When it is created it runs `pnpm bootstrap`, with which uv downloads Python 3.12.16, and at every start it runs `pnpm db:up`. On a folder where you had installed already, the first run replaces `node_modules` and `apps/api/.venv` with the container's: run `pnpm bootstrap` again on your own machine afterwards. Then, where you have no `.env` (no clone has one), make it with `cp .env.example .env`, and run `pnpm db:migrate`, and `pnpm hooks:install` once. It runs privileged, for its Docker daemon, and it runs those commands of the repository when you open it: open only code you trust. Where the app is served at another address than `http://localhost:3000`, set `APP_BASE_URL` to the address the browser shows, or sign-in loops (`.env.example`).

**Without it**, in this order:

1. A Docker daemon: `docker info` fails where none runs. Start Docker; on a Linux machine with no service manager, `sudo dockerd >/tmp/dockerd.log 2>&1 &`. Behind a proxy, the daemon needs the proxy's variables too.
2. `pnpm bootstrap`, with the tools of [Prerequisites](#prerequisites).
3. Where you have no `.env` (no clone has one), make it: `cp .env.example .env`, which copies no credential. Then `pnpm db:up`, and `pnpm db:migrate`.
4. Fetch the scanner the commit hook runs, so that it can scan, and `pnpm verify` can test it (it never fetches one):

   ```bash
   docker pull "$(sed -n 's/^GITLEAKS_IMAGE="\(.*\)"$/\1/p' scripts/git-hooks/pre-commit)"
   ```

5. `pnpm hooks:install`.

Then run one gate at a time: `pnpm verify`, `pnpm test:init-template` and the like are heavy, and two runs in one checkout share its build folders. On a small machine, `PYTEST_XDIST_AUTO_NUM_WORKERS=2` lowers the number of the API tests' workers. None of this needs an account or a key; [the checklist](#manual-steps-checklist) has what does.

### Optional: connect a coding agent to the dev server

This repository ships no MCP client configuration, on purpose: a project file can start a server without asking in non-interactive agent runs, and each client trusts it differently. `.mcp.json`, `.vscode/mcp.json` and `.cursor/mcp.json` are ignored by git; keep servers in your own client configuration.

- **Next.js's endpoint.** `next dev` can serve Next.js's own MCP endpoint, `/_next/mcp`, that gives a coding agent the dev server's routes, errors and logs (guide: `apps/web/node_modules/next/dist/docs/01-app/02-guides/mcp.md`, present once dependencies are installed). It is off in this template: it asks for no sign-in, and `next dev` listens on every network interface, so anyone who can reach port 3000 could use it. To turn it on, set `NEXT_DEV_MCP_ENABLED=true` in `.env`, on a machine whose port 3000 no other machine can reach, and restart `pnpm dev`. It takes `true` or `false`: any other value stops `next dev`, `next build` and `next start`, naming the variable. `next build` and `next start` never serve the endpoint.
- **The `next-devtools-mcp` bridge.** It talks to that endpoint, so turn it on first. Look up the current version (`npm view next-devtools-mcp version`) and pin it:

  ```bash
  claude mcp add --env NEXT_TELEMETRY_DISABLED=1 --transport stdio next-devtools -- npx -y next-devtools-mcp@<version>
  ```

  `claude mcp add` stores the server for you alone; `--scope project` would write `.mcp.json`. Other clients take the same command, arguments and environment in their user-level configuration. Never use `@latest`, the form the package's README shows: it runs whatever was published last, at every client start (a pin does not cover the package's own range dependencies). The bridge sends anonymous usage counts unless `NEXT_TELEMETRY_DISABLED=1` is set, as above.
- **Provider and database servers.** A server for Clerk, Vercel, Supabase or any other provider can change your account: connecting one is an owner-only step ([A3](#authorizations-only-the-owner-can-give)), and having it connected is not an authorization. Do not point a database MCP server at `DATABASE_URL`: the local role is the superuser, and no role in this repository is both read-only and tenant-safe.

---

## Part 2: Sandbox accounts and keys

Use test or development accounts only. Do the providers you want; Clerk is the one `pnpm dev` needs. After each provider, run `pnpm check:setup` and read its row. Commands marked **(A3)** change a provider account or a hosted database: run them yourself, or give the owner's go-ahead to an agent.

### Clerk

Sign-in, sessions and organizations. Use a **development** instance for everything in this part.

1. **[YOU S1]** Create an account and an application at [dashboard.clerk.com](https://dashboard.clerk.com). Work in its Development instance.
2. **[YOU S2]** Enable Organizations with **Membership optional**. In the Clerk Dashboard open the **Organization settings** page, select **Enable Organizations**, choose **Membership optional**, then **Enable**. If Organizations is already enabled with Membership required, open **Organization settings** and select **Membership optional**. Keep the creator role **Admin** (`org:admin`): the API maps it to admin and every other role to member.

   Why this is not optional: Clerk's default for applications created since 2025-08-22 is **Membership required**. Every session then stays `pending` until the user picks an organization, the API answers `401`, and the template's personal workspace (and personal Pro plan) never appears; the sandbox end-to-end run stops at its first step. Membership optional turns on Personal Accounts ([Clerk: configure Organizations](https://clerk.com/docs/guides/organizations/configure)). Applications created before 2025-08-22 do not show the Membership required setting.

   If you start `pnpm dev` first, Clerk may prompt you in the app to enable Organizations ([Clerk changelog](https://clerk.com/changelog/2025-11-24-enable-organizations-prompt)). Make sure its personal-accounts toggle is on. The command-line route, after `clerk auth login`, is `npx clerk@latest enable orgs` without `--force-selection` (`--force-selection` means membership required); NOT VERIFIED here.
3. **[YOU S3]** In the Dashboard open **API keys** and copy the two keys into `.env`:

   ```
   NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY=pk_test_...
   CLERK_SECRET_KEY=sk_test_...
   ```

   Do not use Clerk's keyless mode: the API verifies tokens against the issuer in the publishable key and reads memberships with the secret key, so both keys are required.
4. **[YOU S12]** Decide whether users may delete their own account. In the Dashboard open **User & authentication**, find the **User model** section, and set **Allow users to delete their accounts** as you want it ([Clerk: sign-up and sign-in options](https://clerk.com/docs/guides/configure/auth-strategies/sign-up-sign-in-options)). The template's header shows Clerk's `<UserButton />`, whose profile offers deletion when this is on; Clerk does not state the setting's default (NOT VERIFIED), and you can delete a user in the Dashboard whatever it says. However a user is deleted, the template handles it once Clerk reports `user.deleted`: the API revokes the user's memberships, marks the user so that a token they still hold is refused, and records `identity.user_deleted`. That needs the Clerk webhook endpoint (D12), which only a deployed environment has: the API learns of a deletion nowhere else.
   Billing then expires the user's open Checkout Sessions and asks Stripe to end each of the user's subscriptions at the end of the period they paid for (one still awaiting its first payment is cancelled at once; `BILLING_ON_USER_DELETED`, default `cancel_at_period_end`; `log` only reports it). In a local sandbox a deleted user's subscription keeps renewing until you end it in the Stripe Dashboard. A restricted Stripe key needs write access to Subscriptions for it, or set `BILLING_ON_USER_DELETED=log`. <!-- pack:stripe -->
   Refunds, deleting data and exports are your deletion policy (DEC-004), not the template's ([operations.md](operations.md#a-user-deleted-in-clerk), [data-inventory.md](data-inventory.md#adopter-decision-checklist)).
5. Start the apps.

   ```bash
   pnpm dev
   ```

   Success: the API on `:8000` and the web app on `:3000`, with the line "dev: the API is up. Web: http://localhost:3000". Open http://localhost:3000, sign up, then open `/dashboard`: the heading is "Personal workspace" with an empty project list. `/integrations` shows each service's mode.
   `/billing` shows the Free plan. <!-- pack:stripe -->

   Otherwise: the preflight lists the problem by variable name and nothing starts. "This address is not set up for sign-in." or `401` after signing in: open the app at the origin in `APP_BASE_URL`; see [Troubleshooting](#troubleshooting).
6. Check: `pnpm check:setup` shows Clerk with the secret key accepted ("no session token was verified"). With the app running, select **Run all server checks** on `/integrations`: with a session, the Clerk check shows the session token verified. With `APP_ENV=local` and no operators listed, any signed-in user may use the page.

The membership webhook (instant removal of a member's access) needs a public URL, so it belongs to a deployed environment ([D12](deployment.md#preview-deployments)). Locally, memberships are re-verified every 300 s.

<!-- pack:stripe:start -->
### Stripe

Billing with Free and Pro. Use a Stripe **sandbox** (test mode).

1. **[YOU S4]** Create a Stripe account and a sandbox. Put the sandbox secret key from Stripe's API keys page in `.env` as `STRIPE_SECRET_KEY=sk_test_...`. It must be an unrestricted `sk_test_` key for the next command. `APP_ENV` must be `local` (the default in `.env`).
2. **(A3)** Create the Pro product and its two prices:

   ```bash
   pnpm setup:stripe --currency usd --monthly 900 --yearly 9000
   ```

   Amounts are in minor units (900 is 9.00 in USD): pick your own; all three flags are required. Success: it prints `Product prod_pro: created` or `already exists`, one line per price (`Price pro_monthly: price_... (created)`), then the lines to set. It is safe to re-run: it finds the prices by lookup key and creates only what is missing. It stops with nothing created if a price it finds differs in amount, currency, interval or state (Stripe prices cannot be edited), or if the two prices belong to different products. It never writes `.env` and never prints your key.
3. Paste the printed lines into `.env`: `BILLING_MODE=sandbox` and the three IDs, `STRIPE_PRICE_PRO_MONTHLY=price_...`, `STRIPE_PRICE_PRO_YEARLY=price_...` and `STRIPE_PRODUCT_PRO=prod_...`. The product is the one both prices belong to: any monthly or yearly price of it grants Pro. If you made the prices in the Dashboard instead, use the ID of their product.
4. **[YOU S5]** Save the Customer Portal in the Stripe Dashboard, in test mode: **Settings > Billing > Customer portal**. Turn on: updating payment methods, viewing invoices, cancellation at the end of the billing period, and switching between exactly the two Pro prices. The template reads the portal and never changes it; `pnpm setup:stripe` and the `/integrations` Stripe check list what is missing. Then open **Settings > Payment methods** (the Dashboard's payment methods page: "Only payment methods that you enabled can be shown to your customers", [Stripe: dynamic payment methods](https://docs.stripe.com/payments/payment-methods/dynamic-payment-methods)) and turn off the bank debits and bank transfers (SEPA, ACH, BECS, Bacs and the like): Pro follows a subscription's status, and a bank debit reads `active` before the funds arrive ([limitations](limitations.md#known-limits-by-area)). Checkout already offers cards only; which methods the portal's payment-method update offers is NOT VERIFIED, so do not leave a delayed method on.
5. **[YOU S6]** In the Dashboard open **Billing > Revenue recovery > Retries** and set what happens when all retries fail to cancel the subscription or mark it unpaid. Leaving it past due would keep Pro indefinitely (DEC-010).
6. **[YOU S7]** Install the [Stripe CLI](https://docs.stripe.com/stripe-cli). `pnpm dev` then runs `stripe listen --forward-to http://127.0.0.1:8000/api/v1/webhooks/stripe` for you, and gives the API the signing secret for that run only (it is never written to `.env`), when `BILLING_MODE=sandbox`, the key is an `sk_test_` key and the CLI is installed. You need no `stripe login`. Without the CLI, sandbox billing needs a `STRIPE_WEBHOOK_SECRET` in `.env` (the next step): with it `pnpm dev` prints one line and goes on without a listener, and a test checkout stays Free until `pnpm billing:reconcile`; without it `pnpm dev` stops and lists `STRIPE_WEBHOOK_SECRET is required and must start with whsec_`.
7. Commands that load the full API configuration without `pnpm dev` (`pnpm billing:reconcile`, `cd apps/api && uv run python -m app.cli job <name>`, and `pnpm verify:sandbox`, whose browser part starts the API from `.env`) read `STRIPE_WEBHOOK_SECRET` from `.env`, and refuse to start without a `whsec_...` value once `BILLING_MODE` is `sandbox`. Put one there once, by either route:
   - With the CLI: run `stripe login`, then `stripe listen --print-secret`, and copy the `whsec_...` it prints.
   - Without the CLI: in the Stripe Dashboard, in your sandbox, open **Workbench** and its **Webhooks** tab and select **Create an event destination**. Select **Your account**, choose the payload format **Snapshot** and any event type, select **Continue**, select **Webhook endpoint** as the destination type, select **Continue**, and enter an HTTPS **Endpoint URL**. On the settings page, select **Reveal secret** and copy the `whsec_...` ([Stripe: webhooks](https://docs.stripe.com/webhooks), read 2026-10-31; the labels are from that page, not seen in a Dashboard: NOT VERIFIED). Stripe documents that a registered endpoint must be a publicly accessible HTTPS URL, so use the URL you will deploy to, or any HTTPS URL you control. Stripe cannot deliver to your machine, so local webhooks still need the CLI (step 6); this secret only lets the commands above start.
8. Restart `pnpm dev`. Check: `pnpm check:setup` shows the Stripe row Passed for the two prices, their product, reading subscriptions and the portal. Open `/billing`, upgrade with a [Stripe test card](https://docs.stripe.com/testing), and confirm the plan becomes Pro within a few seconds. Cancel at period end in the portal. If the plan stays Free, see [Troubleshooting](#troubleshooting).
9. **(A3)** Automated end to end: `pnpm test:stripe-sandbox` runs the lifecycle against your sandbox (customers, test clocks, subscriptions are created and deleted). It needs the unrestricted key, the two prices and the product. `pnpm verify:sandbox` runs it as a part.

A restricted `rk_test_` key runs the app but not `setup:stripe` or the sandbox suite; its permissions are in [integrations.md](integrations.md#stripe).

<!-- pack:stripe:end -->
### Supabase (optional hosted database)

Use it when you want a hosted sandbox or preview database. The local Docker database needs no account. Connection details and failure modes: [integrations.md](integrations.md#supabase-and-postgresql).

1. **[YOU S8]** In Supabase create a **non-production** project. Choose a region near where the API will run, and use the same region for the preview and production projects (a project's region cannot be changed later). In the project, click **Connect** at the top of the page and copy two strings, replacing the password placeholder with the database password, percent-encoded ([Supabase: connecting to Postgres](https://supabase.com/docs/guides/database/connecting-to-postgres)):
   - **Session pooler** (port `5432`, user `postgres.<project-ref>`): for migrations. It works from IPv4-only networks. The direct connection is IPv6-only unless the project has the IPv4 add-on.
   - **Transaction pooler** (port `6543`): for the running API.
2. **(A3)** Apply the migrations. This also creates the `app_login` role, which cannot log in yet:

   ```bash
   MIGRATION_DATABASE_URL='<session pooler string>' pnpm db:migrate --allow-remote
   ```

   Success: `{"applied": [...]}`. Otherwise: "cannot connect" from an IPv4 network means you used the direct string.
3. **(A3)** Give `app_login` a password:

   ```bash
   MIGRATION_DATABASE_URL='<session pooler string>' pnpm db:api-login --allow-remote
   ```

   Type a new password of 16 or more characters twice (or set `API_DB_PASSWORD` for one non-interactive run; never put it in `.env`). Success: `{"login_role": "app_login", "login": true}`, and a line saying where `DATABASE_URL` goes. Re-running rotates the password.
4. Set `DATABASE_URL` in `.env` to the Transaction pooler string with the user `app_login.<project-ref>` and that password. Never use the `postgres` URL there: outside local development the API refuses a login role that could skip row-level security. The browser part of `pnpm verify:sandbox` runs only against a local `DATABASE_URL`, because it writes test rows: with this hosted URL in `.env` that part is BLOCKED and the command exits 1. Keep the local URL in `.env` while you run it, or run `pnpm verify:sandbox --skip e2e`, which leaves the browser tests NOT VERIFIED.
5. Check: `pnpm check:setup` shows PostgreSQL Passed.

Apply migrations only with `pnpm db:migrate`. Never run `supabase db push` or `supabase db reset`, and do not connect Supabase Branching to this repository: they keep a second migration ledger and bypass the runner's checks.

<!-- pack:posthog:start -->
### PostHog

Product analytics, optional.

1. **[YOU S9]** Create a **separate** PostHog project for non-production data. Copy its project token (`phc_...`, in Project settings) into `NEXT_PUBLIC_POSTHOG_KEY`; never use a personal (`phx_`) or secret (`phs_`) key. Set `NEXT_PUBLIC_POSTHOG_HOST` to `https://us.i.posthog.com` or `https://eu.i.posthog.com`, and `ANALYTICS_MODE=sandbox`. In the project settings enable **Discard client IP data** ([data-inventory.md](data-inventory.md#external-services)).
2. Restart `pnpm dev` (the web values are fixed when the web app starts or builds).
3. **(A3)** Check: `pnpm check:setup --send-test-events` sends one `integration_test_sent` event. Look it up in PostHog.

<!-- pack:posthog:end -->
<!-- pack:sentry:start -->
### Sentry

Error monitoring, optional.

1. **[YOU S10]** Create two Sentry projects (the API, and the web app), or one with separate environments. Copy the DSNs into `SENTRY_DSN` (API) and `NEXT_PUBLIC_SENTRY_DSN` (web), and set `ERROR_REPORTING_MODE=sandbox`. In both projects enable **Prevent storing of IP addresses** ([data-inventory.md](data-inventory.md#external-services)).
2. Restart `pnpm dev`.
3. **(A3)** Check: `pnpm check:setup --send-test-events` sends one synthetic `IntegrationTestError`; the Sentry row shows the event ID.

Source maps upload only from a build with Sentry's build variables, which is a Vercel setting ([deployment.md](deployment.md#variables-which-service-reads-what)).

<!-- pack:sentry:end -->
<!-- pack:llm:start -->
### LLM provider

Language models for the app's features, optional ([features/llm.md](features/llm.md)).

1. **[YOU S11]** Choose. With no LLM, set `LLM_MODE=disabled`: it needs no key, is valid in every environment, the check answers "not configured" and a feature that needs a model says so. Otherwise create an API key at the provider and **set a spending limit there**, then set `LLM_PROVIDER` (`anthropic`, `openai`, `gemini`, `mistral` or `openai_compatible`), `LLM_API_KEY`, `LLM_MODEL` (a model ID your key can use; [Claude's](features/llm.md#claude-models)), and `LLM_MODE=sandbox`. For search (embeddings) with Anthropic, name `LLM_EMBEDDING_PROVIDER` and its key too. A model on your own machine or a gateway: [features/llm.md](features/llm.md#a-model-on-your-own-machine-ollama).
2. Check: `pnpm check:setup` retrieves the chat model's metadata and generates no tokens. It does not try the embedding settings: the first embedding does.

<!-- pack:llm:end -->
<!-- pack:assistant:start -->
### Assistant

Optional. With `LLM_MODE=mock`, the default, it needs no account: run the app, sign in and open `/assistant` ("What time is it?" shows a call of a tool). With a provider (S11), each message goes to it with the conversation and what the tools return ([features/assistant.md](features/assistant.md)).

<!-- pack:assistant:end -->
<!-- pack:nlp:start -->
### Text tools

Optional. With `LLM_MODE=mock`, the default, they need no account: run the app, sign in and open `/text-tools`. Each tab answers in the mock's own words, and Redact asks no model at all. With a provider (S11), each text goes to it with its labels and its fields ([features/nlp.md](features/nlp.md)).

<!-- pack:nlp:end -->
<!-- pack:connectors:start -->
### Tools of other systems

Optional. With `CONNECTORS_MODE=mock`, the default, the assistant has two made-up tools of a built-in server ("What are the office hours?" calls one). For servers of your own:

1. **[YOU S21]** Name each server, its address and the tools the assistant may use in `CONNECTORS_SERVERS`, put its token in `CONNECTORS_TOKENS`, and set `CONNECTORS_MODE=sandbox` in `.env` ([features/connectors.md](features/connectors.md#settings) has the form). A tool is offered only if its server also declares it read-only. Name only tools whose every answer any user of any organization may read: the server gets the same token for all of them and is not told who asks.
2. Check: `pnpm check:setup` asks each server for its tools and says which listed ones are offered. It calls none. Then ask the assistant something one of them answers.

<!-- pack:connectors:end -->
<!-- pack:files:start -->
### File store

Optional: without it, `FILES_MODE=mock` keeps files in a folder on this machine.

1. **[YOU S16]** Create a private bucket, a key that can put, get, delete and list it, and, where the store has the setting, a CORS rule that lets your web app's origin `PUT` to it: the steps for AWS, Cloudflare R2 and Supabase Storage (MinIO for local tries only) are in [features/files.md](features/files.md#set-up-a-store). Then set in `.env` (`FILES_S3_REGION`: `auto` for R2, else the bucket's region on AWS or the project's on Supabase):

   ```
   FILES_MODE=sandbox
   FILES_S3_ENDPOINT=https://...
   FILES_S3_REGION=auto
   FILES_S3_BUCKET=...
   FILES_S3_ACCESS_KEY_ID=...
   FILES_S3_SECRET_ACCESS_KEY=...
   NEXT_PUBLIC_FILES_ORIGIN=https://...
   ```

2. Check: **(A3)** `pnpm check:setup` writes, copies, reads and deletes one small object in the bucket, and follows a download address of it; while `FILES_MODE=sandbox`, every later run does it again. Then upload a file on `/files` and download it: the browser must save it, not open it.

<!-- pack:files:end -->
<!-- pack:resend:start -->
### Resend

Transactional email, optional. The template sends no product email of its own: the module gives your features a tested way to send one, and the check shows that the key, the sending domain and a send work ([integrations.md](integrations.md#resend)).

1. **[YOU S13]** Create an account at [resend.com](https://resend.com). On the **Domains** page select **Add Domain** and add a domain you control (a subdomain such as `mail.example.com` keeps your root domain's reputation apart). Add the DNS records Resend lists for it (SPF and DKIM: `TXT`, and `MX` or `CNAME`) at your DNS provider, exactly as shown, and verify the domain ([Resend: domains](https://resend.com/docs/dashboard/domains/introduction)). Then create an API key for this environment ([Resend: API keys](https://resend.com/docs/dashboard/api-keys/introduction)). A key with full access lets the check read the domain's status; a key with sending access only, which can be limited to the domain, sends but cannot read it, and the check says so. The labels of the key page are taken from Resend's documentation, not seen in a dashboard (NOT VERIFIED).
2. Put the values in `.env`:

   ```
   EMAIL_MODE=sandbox
   RESEND_API_KEY=re_...
   EMAIL_FROM=Example <noreply@mail.example.com>
   ```

   In sandbox mode the API sends only to Resend's test addresses (`delivered@resend.dev` and the others on `resend.dev`) and to the addresses or `@domains` listed in `EMAIL_SANDBOX_RECIPIENTS`; any other recipient is refused before Resend sees it, so a copy of real data never emails the people in it. Test emails count toward the account's quota. `onboarding@resend.dev`, the sender a new account starts with, delivers only to your Resend account's own address: the check fails with `testing_domain` until `EMAIL_FROM` is on your verified domain, and `EMAIL_MODE=live` refuses it at startup.
3. Check: `pnpm check:setup` reads the domain and sends nothing; the Resend row is Passed when the domain is verified for sending. **(A3)** `pnpm check:setup --send-test-events` also sends one email to `delivered@resend.dev`, which reaches no person, and so does the Resend check on `/integrations`. The reference it shows is Resend's ID of the email, which is listed under **Emails** in the Resend dashboard.

<!-- pack:resend:end -->
<!-- pack:rag:start -->
### The knowledge base

Optional. With `LLM_MODE=mock`, the default, `/knowledge` adds, searches and answers with models that run inside the API and need no key ([features/rag.md](features/rag.md)).

1. It needs PostgreSQL with `vector` 0.8 or later. The migrations install it where they may: the local database and Supabase have it. On plain PostgreSQL, a superuser runs `CREATE EXTENSION vector` once, before the migrations.
2. For real search, set up an embedding model, and for real answers a language model, as [the guide](features/rag.md#settings) lists them. Every document's text, with its title, and every question then go to that provider.
3. A document is processed after the request that adds it, and a step that fails is tried again by the job `drain-outbox`, once a day as shipped. Schedule it more often if your plan allows ([operations.md](operations.md#scheduled-jobs)).
4. Check: open `/knowledge`, add a text, wait until it says Ready, and search for a word of it.

<!-- pack:rag:end -->
<!-- pack:websearch:start -->
### Web search

Optional: without it, `WEBSEARCH_MODE=mock` answers with made-up results.

1. **[YOU S14]** Create an account and an API key at one of [Tavily](https://docs.tavily.com), [Brave](https://api-dashboard.search.brave.com) or [Exa](https://exa.ai/docs), and **set a spending limit there**. Then set `WEBSEARCH_PROVIDER` (`tavily`, `brave` or `exa`), `WEBSEARCH_API_KEY` and `WEBSEARCH_MODE=sandbox` in `.env`.
2. Check: **(A3)** `pnpm check:setup` searches for the word `example` once, which costs one search; while `WEBSEARCH_MODE=sandbox`, every later run spends one too. Then search on `/web-search`. The provider receives every query ([features/websearch.md](features/websearch.md)).

<!-- pack:websearch:end -->
<!-- pack:scrape:start -->
### Reading web pages

Optional. In `mock` mode, the default, `/scrape` serves made-up pages and requests nothing ([features/scrape.md](features/scrape.md)).

1. **[YOU S15]** To read real pages, set `SCRAPE_MODE=sandbox` in `.env`: the API fetches the page itself, with no account. Set `SCRAPE_USER_AGENT` to a name of your product (`MyProduct/1.0`): sites see it, and their `robots.txt` rules are matched by the part before `/`. For pages that draw themselves with JavaScript, create a key at [Firecrawl](https://docs.firecrawl.dev), **set a spending limit there**, and set `SCRAPE_PROVIDER=firecrawl` and `SCRAPE_API_KEY`. Firecrawl then receives every address read.
2. Check: open `/scrape` and read a page. With Firecrawl, `pnpm check:setup` also asks for the account's credits, which costs nothing.

<!-- pack:scrape:end -->
<!-- pack:outgoing-webhooks:start -->
### Sending webhooks

Optional. In `mock` mode, the default, `/webhooks` records each delivery and sends nothing ([features/outgoing-webhooks.md](features/outgoing-webhooks.md)).

1. **[YOU S17]** To send for real, set `OUTGOING_WEBHOOKS_MODE=sandbox` and `OUTGOING_WEBHOOKS_SIGNING_KEY` (`openssl rand -hex 32`) in `.env`. The address you register must be public: a server on your own machine is refused.
2. Check: open `/webhooks`, add the address, choose **Send test**, and see the delivery under **Deliveries**. A failed one is tried again by `cd apps/api && uv run python -m app.cli job drain-outbox` once it is due.

<!-- pack:outgoing-webhooks:end -->
<!-- pack:rerank:start -->
### Reranking

Optional: without it, `RERANK_MODE=mock` orders the passages you give `/rerank` by the words they share with the question.

1. **[YOU S18]** Create an account and an API key at one of [Cohere](https://docs.cohere.com/docs/rerank), [Voyage](https://docs.voyageai.com/docs/reranker) or [Jina](https://jina.ai/reranker), and **set a spending limit there**, where it has one. Then set `RERANK_PROVIDER` (`cohere`, `voyage` or `jina`), `RERANK_API_KEY` and `RERANK_MODE=sandbox` in `.env`. For a server of your own, set `RERANK_PROVIDER=compatible` and `RERANK_BASE_URL` instead ([which servers](features/rerank.md#a-server-of-your-own)).
2. Check: **(A3)** `pnpm check:setup` asks which of two sentences answers a question, once, which costs one call; while `RERANK_MODE=sandbox`, every later run spends one too. Then rank a few passages on `/rerank`. The provider receives the question and the passages ([features/rerank.md](features/rerank.md)).
3. With the knowledge base, each search that finds two passages or more is then one call too, and its query and those passages go to the provider: `RERANK_KNOWLEDGE=false` keeps its searches as they are ([features/rerank.md](features/rerank.md#in-the-knowledge-base)). <!-- pack:rag -->

<!-- pack:rerank:end -->
<!-- pack:scholar:start -->
### Scholarly works

Optional. In `mock` mode, the default, `/scholar` finds made-up works and calls nothing ([features/scholar.md](features/scholar.md)).

1. **[YOU S19]** To search a real index, set `SCHOLAR_MODE=sandbox` and `SCHOLAR_PROVIDER` (`openalex`, `crossref` or `semantic_scholar`) in `.env`. No account is needed to try one: each index answers a caller it does not know, out of an allowance that caller shares with others, so searches can be refused at busy times. For an allowance of your own, create a free key at [OpenAlex](https://help.openalex.org/api/authentication) or ask [Semantic Scholar](https://www.semanticscholar.org/product/api) for one, and set `SCHOLAR_API_KEY`; for [Crossref](https://www.crossref.org/documentation/retrieve-metadata/rest-api/), set `SCHOLAR_CONTACT_EMAIL` to an address of yours that Crossref may write to, which it then receives with every request.
2. Check: **(A3)** `pnpm check:setup` looks one work up by its DOI, which counts against the index's allowance; while `SCHOLAR_MODE=sandbox`, every later run does too. Then search on `/scholar`. The index receives every query and every DOI ([features/scholar.md](features/scholar.md)).

<!-- pack:scholar:end -->
<!-- pack:ocr:start -->
### Reading scans

Optional. In `mock` mode, the default, an uploaded scan becomes text that says no provider read it ([features/ocr.md](features/ocr.md)).

1. **[YOU S20]** Create an account and an API key at [Mistral](https://console.mistral.ai), and **set a spending limit there**. Then set `OCR_API_KEY` and `OCR_MODE=sandbox` in `.env`.
2. Check: **(A3)** `pnpm check:setup` shows the recognizer a picture of one word, which costs one page; while `OCR_MODE=sandbox`, every later run spends one too. Then upload a scanned PDF or a picture on `/files`. The provider receives the whole file ([features/ocr.md](features/ocr.md)).

<!-- pack:ocr:end -->
### You are done with Part 2 when

**(A3)** this command

```bash
pnpm verify:sandbox
```

ends with no `FAIL` and no `BLOCKED` and shows `PASS` for each part you configured. It runs its parts, each only when its keys are there: `pnpm check:setup` and the signed-in browser tests (`E2E_SANDBOX=1 pnpm test:e2e`, which create a Clerk test user `e2e+clerk_test@example.com` in your development instance and need a local `DATABASE_URL` and Chromium; a hosted `DATABASE_URL` from S8 makes that part BLOCKED).
With billing, it also runs `pnpm test:stripe-sandbox`, which creates and deletes customers, test clocks and subscriptions in your Stripe sandbox. <!-- pack:stripe -->
A part without keys is `SKIPPED` and stays NOT VERIFIED. It ends with an evidence record: paste it into a new file under `dev-docs/evidence/` (spec §20). If sign-up restrictions in your Clerk instance block `+clerk_test` addresses, relax them (the Restrictions setting; label not re-checked). Also open `/integrations` and select **Run all server checks**; each configured service must be Passed.

---

## Part 3: First preview deployment

Summary; every step, setting and check is in [deployment.md](deployment.md). The shipped topology is one Vercel project with Vercel Services (web and API together), which has **not** been verified on the platform: the first preview is where that is checked.

The first deployment needs `APP_BASE_URL`, and the webhook endpoints (Clerk's, and those of the integrations you use) need the URL of a deployment, which does not exist until the first one. So there are two passes: the first deploys with the integrations mocked or disabled and creates no endpoint, the second adds the endpoints at the real URL ([why, and the details](deployment.md#the-first-preview-in-order)).

1. Put the repository on a Git host and push it (A1). Create your own repository there and point `origin` at it first (`git remote -v` shows where your clone came from).
2. Create the Vercel project and its settings: root directory, Framework Preset **Services**, function region, Deployment Protection, plan (D1 to D3, D5, D6).
3. Create the preview database and run the **Database migrate** workflow for `preview`, then `pnpm db:api-login` (D8, A3; [Hosted database and migrations](deployment.md#hosted-database-and-migrations)).
4. Work out the branch URL, `https://<project-name>-git-<branch-name>-<scope-slug>.vercel.app` ([how, and its limits](deployment.md#the-first-preview-in-order)), and add the Preview variables of the first pass (D4, D16; [the map](deployment.md#variables-which-service-reads-what)): `APP_BASE_URL` set to that URL, `DATABASE_URL` with the `app_login` role, the Clerk development keys, every `*_MODE` variable set to `disabled`, and your Clerk user ID in `DIAGNOSTICS_OPERATOR_IDS`.
   `BILLING_MODE` has no `disabled`: set it to `mock`. <!-- pack:stripe -->
5. Authorize the first preview deployment (A2). Read the deployment's URLs on the project's Overview or Deployments tab: if its branch URL differs from `APP_BASE_URL`, correct `APP_BASE_URL` and redeploy.
6. Run checks 1 to 4, 7 and 8 of [Verify the first preview](deployment.md#verify-the-first-preview). The first takes two minutes: `curl -sI https://<preview-host>/dashboard` signed out (add `-H "x-vercel-protection-bypass: <secret>"` if the preview is protected). A `307` to `/sign-in?redirect_url=...` means the Next.js proxy ran inside the service (a browser-like request on a development instance is sent to Clerk's handshake URL instead, which also comes from the proxy: [check 1](deployment.md#verify-the-first-preview)). A `200` means only the page gate in the browser protects pages; the API authorizes every operation either way. Whether the proxy runs under Services is **NOT VERIFIED** until you do this. Then sign in: the dashboard must show "No projects yet", which also shows that a protected preview lets the app's own API calls through.
7. Second pass: create the webhook endpoints at the real URL (D12). Add the Clerk endpoint's signing secret and the variables of each integration you use.
   For billing: `BILLING_MODE=sandbox`, the Stripe variables, and the Stripe endpoint's signing secret. <!-- pack:stripe -->
   Redeploy, and run checks 4 to 6 again.

You are done with Part 3 when checks 1 to 8 under [Verify the first preview](deployment.md#verify-the-first-preview) pass and you have recorded the results as `sandbox` evidence. Production is a separate sequence ([deployment.md](deployment.md#production)).

Without Vercel, the app runs in containers on a host of your own: [features/docker.md](features/docker.md). <!-- pack:docker -->

---

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `Invalid configuration: ...` when the API starts | `pnpm check:setup` lists the variables by name. Edit `.env`, restart `pnpm dev` |
| `pnpm dev` stops with "Clerk is not configured" | Paste your Clerk development keys (S3) |
| `pnpm build` fails naming `NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY` | `.env` is missing or the key is empty: run step 2 (it creates `.env`) or `cp .env.example .env`. The placeholder pair in `.env.example` builds; a build you deploy needs your own keys. `pnpm build:check` needs neither |
| `pnpm test` or `pnpm verify` stops with "The database tests are required here", or a bare `uv run pytest` skips them ("PostgreSQL is not available") | `pnpm db:up`; or set `TEST_DATABASE_URL` to a **local** server. `pnpm verify --no-db` is the explicit exception |
| `pnpm bootstrap` or `pnpm api:sync` stops with "No interpreter found for Python 3.12" and a release number | Your uv is older than that Python release. Update uv the way you installed it (`brew upgrade uv`, `uv self update`) and run the command again ([Prerequisites](#prerequisites)) |
| `/api/v1/*` returns 500 in the browser | The API is not running or stopped at start. Look for `Invalid configuration` in the `pnpm dev` output; run `pnpm check:setup`; fix `.env`; restart `pnpm dev` (the API does not reload `.env`) |
| Every sign-in asks you to create an organization, or there is no "Personal workspace" | Membership required: set **Membership optional** (S2) |
| "This address is not set up for sign-in." (403), or `401` from the API after signing in | Open the app at the origin in `APP_BASE_URL` (`localhost` is not `127.0.0.1`), or add the origin to `CLERK_AUTHORIZED_PARTIES` and restart or redeploy (outside production the page names the origin to add). The API logs `clerk_azp_refused` with the origin. A token that is not a session token logs `clerk_token_refused` with its cause instead (`token_category_missing`: the token has no `cat` header, which Clerk's session tokens carry) |
| The preview's build fails with `APP_BASE_URL is required when APP_ENV=preview`, or its function logs show `Invalid configuration` | A variable of the Preview scope is missing, and the message names it. For the first deployment set `APP_BASE_URL` to the branch URL and mock or disable the integrations, so no webhook endpoint is needed yet ([the first preview](deployment.md#the-first-preview-in-order)) |
| On a protected preview, signing in works but every panel says "Something went wrong" | Vercel answered the app's `/api/v1` calls with `401`: the cookie that proves your Vercel session did not travel with them. The client sends same-origin cookies, which should carry it (NOT VERIFIED on a deployment). To test in a browser meanwhile, open the preview once with `?x-vercel-protection-bypass=<the tools secret>&x-vercel-set-bypass-cookie=true`, or change the protection ([Deployment Protection](deployment.md#preview-details)) |
| Organization pages return `404` | You are not a member, or `CLERK_SECRET_KEY` belongs to another Clerk instance than the publishable key. A `503` "Organization directory is unavailable" means Clerk is unreachable or rejected the key |
| Upgrade succeeded but the plan is still Free | Webhooks are not reaching the API: install the Stripe CLI (S7), or fix the deployed endpoint (payload format **Snapshot**). The billing page re-reads once; `pnpm billing:reconcile` repairs the rest | <!-- pack:stripe -->
| "Integrations page: diagnostics are not available" | Add your Clerk user ID to `DIAGNOSTICS_OPERATOR_IDS`, or use `APP_ENV=local`. In production also set `DIAGNOSTICS_ENABLED=true` |
| A check is "Skipped" | That integration is in `mock` or `disabled` mode: set it to `sandbox` in `.env` |
| `pnpm verify:sandbox` or `E2E_SANDBOX=1 pnpm test:e2e` stops "pending ... choose-organization" | Membership required: set **Membership optional** (S2) |
| `corepack: command not found` | Node 25 and later: `npm install -g pnpm@10.34.10`, or `npm install -g corepack` |
| `pnpm --version` in the repository prints 9.x or older | Your pnpm is older than 9.7, or `.npmrc` is missing: install pnpm 10.34.10 ([Prerequisites](#prerequisites)) |
| `ERR_PNPM_NO_MATURE_MATCHING_VERSION` ... does not meet the minimumReleaseAge constraint | The version asked for is younger than 15 days (`minimumReleaseAge` in `pnpm-workspace.yaml`, SEC-04). Ask for an older one, or wait. A security fix that cannot wait goes into `minimumReleaseAgeExclude` as `name@version`, with its reason, recorded as a decision |
| `pnpm install` warns `Ignored build scripts: <name>@<version>` | A dependency has an install script nobody decided about (pnpm 10 runs none by default). Decide: add it to `pnpm.ignoredBuiltDependencies`, or, if it must run, to `pnpm.onlyBuiltDependencies`, with its reason in `scripts/tests/install-scripts.test.mjs` |
| `401` on every request after a user was deleted in Clerk; the API logs `identity_refused` with cause `user_deleted` | The user was deleted: their remaining tokens are refused (AUTH-07). Sign in as a user that exists |
| The migration cannot connect to Supabase | The direct host is IPv6-only: use the Session pooler string |
| `Migration ... was modified after being applied` | A local database that applied an earlier version of a migration (migrations were rewritten twice before any release, on 2026-10-30 and 2026-12-21: deviations D-003 and D-005 of the specification): `pnpm db:reset --yes` (deletes local data; ask first if it is not yours) |
| `pnpm db:migrate` warns `public.app_schema_migrations has versions with no migration file here` | The database applied migrations whose files are gone: it was migrated before `pnpm init-template --with` removed an integration, or the checkout is older than the database. The other migrations still apply. `pnpm db:reset --yes` rebuilds a local database from the files here (deletes local data; ask first if it is not yours) |
| `Migration ...: line endings changed since it was applied` | A tool rewrote the file's line endings; the text is the same. Restore the ones the message names ([operations.md](operations.md#migrations)) |
| `pnpm verify` or `pnpm test:new-module` stops with "1 file is not in git yet (...)" | The generator check copies the files git tracks, and a file is not tracked yet (`pnpm new:module` adds some; `pnpm init-template` stages its own): `git add -A`, or delete or ignore the file |
