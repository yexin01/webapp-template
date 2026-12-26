# Deployment

How the template is meant to run on Vercel and Supabase: what ships, which variable goes where, how to bring up a first preview, how to verify it, and how to go to production. Day-two procedures (rotation, migrations, incidents, backups) are in [operations.md](operations.md). The steps that need a person carry **[YOU]** with an ID; [setup.md](setup.md#manual-steps-checklist) lists them all in order.

> **NOT VERIFIED on the platform.** The configuration below is built and tested on a development machine with the pinned Vercel CLI (`pnpm test:vercel-build`, local packaging evidence only). Nothing has been deployed to Vercel, and no Vercel, Supabase or GitHub account was contacted. Vercel Services is in Beta. The assumptions that only a first preview deployment can confirm are listed in [limitations.md](limitations.md#assumptions-not-verified); the first preview checks are in [Verify the first preview](#verify-the-first-preview).

Deploying, promoting, and changing hosting or Git settings are remote actions: each needs the repository owner's authorization ([Authorizations](#authorizations)).

## What ships

**One Vercel project with Vercel Services** (DEC-001, adopted by delegation of the owner and reversible; the alternative is two projects, one for the web app and one for the API, which is not shipped; [ADR-0004](../dev-docs/adr/0004-cycle-1-adopted-decisions.md) records the choice). The root `vercel.json` declares:

- `services.web`: the Next.js app in `apps/web`. Its build command runs the web app's `build` script, then the bundle secret scan (`node ../../scripts/check-bundle-secrets.mjs`, ENV-07): a server-only value or a secret-shaped string in the browser bundle, a prerendered page or `apps/web/public/` fails the build, and the log names the variable or pattern and the file, never the value. The scan compares the values the build has (under Services, every project variable).
- `services.api`: the FastAPI app in `apps/api` (entrypoint `index.py`, Python 3.12, x86_64), with `excludeFiles` keeping `tests/` and tool caches out of the bundle, and one function region.
- Rewrites, in order: `/api/v1/(.*)` to the `api` service, then `/(.*)` to `web`. The platform is meant to send `/api/v1/*` to the API before Next.js sees it, so the web app's own `/api/v1` rewrite and `API_ORIGIN` are not used (NOT VERIFIED until the first preview).
- The crons ([operations.md](operations.md#scheduled-jobs)). Keep them in the root file: Vercel's pages do not say where crons go under Services, and in an exploratory local build a cron list in a service's own `vercel.json` was not registered ([DEC-001 record](../dev-docs/evidence/dec-001-vercel-python.md#services-topology-facts-2026-10-30)).

Other pieces: the GitHub workflow `db-migrate.yml` ([migrations](#hosted-database-and-migrations)), and the CI jobs in `.github/workflows/ci.yml`, which include `deploy-config` (`vercel build` with the pinned CLI, no deployment).

Sources: [Vercel Services](https://vercel.com/docs/services), [configuration reference](https://vercel.com/docs/services/config-reference), [routing](https://vercel.com/docs/services/routing). Services is available in Beta on all plans. Vercel's Python guide says "Set the project's Root Directory to the repository root and select the Services framework preset", and for the command line "run `vercel project update --framework services`" ([Vercel: Python backend with Services](https://vercel.com/kb/guide/python-backend-on-vercel), updated 2026-10-15). It does not say what happens without the preset, so whether the `services` key is used without it is NOT VERIFIED. Select the preset (D2).

**Plan.** The Hobby plan is for non-commercial, personal use only ([Vercel: Hobby](https://vercel.com/docs/plans/hobby)); it also allows one WAF rate-limit rule, daily cron jobs only, and Vercel may fire a daily cron anywhere within the scheduled hour ([cron accuracy](https://vercel.com/docs/cron-jobs/manage-cron-jobs#cron-jobs-accuracy)). A commercial launch needs the Pro plan: your cost decision.

## Environments

| Environment | `APP_ENV` | Database | Modes | Keys |
|---|---|---|---|---|
| Local | `local` | Docker PostgreSQL (`pnpm db:up`) or a non-production Supabase project | `mock`, `sandbox` | Developer keys only |
| Test | `test` | Ephemeral database created by the test suite. No `.env` is read | `mock` | None |
| Vercel Preview | `preview` | Isolated non-production database with synthetic data | `mock`, `sandbox`, `disabled` ([allowed per variable](integrations.md#modes)) | Sandbox and Clerk development keys |
| Vercel Production | `production` | Production database | `live`, or `disabled` where the integration is optional ([per variable](integrations.md#modes)) | Live keys. Startup rejects `mock` and `sandbox` |

- **`APP_ENV` on Vercel.** Leave it unset: it is taken from `VERCEL_ENV` (`production`, `preview`; `development` is `local`). A value that contradicts the platform is refused: `production` on a Preview deployment, or `local` / `test` on a Preview or Production one. Both the API (at start) and the web build (when `VERCEL=1`) refuse a deployment with neither `APP_ENV` nor `VERCEL_ENV`, so keep **Enable access to System Environment Variables** checked (Project Settings > Environment Variables; [Vercel: system environment variables](https://vercel.com/docs/environment-variables/system-environment-variables)). Vercel gave every new project these variables by default in 2020 ([changelog](https://vercel.com/changelog/system-environment-variables-are-now-available-by-default)); the current default is NOT VERIFIED, so look at the box.
- **A staging or pre-launch project** may set `APP_ENV=preview` on the Production scope.
- **Explicit modes.** In Preview and Production, set every integration's `*_MODE` variable; none defaults there.
- **Never** import the local `.env` into a Vercel project (`APP_ENV=local` is refused). Put production values only in the Production scope. Live keys are refused unless `APP_ENV=production`, and test keys are refused in production.

## Variables: which service reads what

Vercel gives a deployment's build and its functions the project's variables for the chosen scopes ([Vercel: environment variables](https://vercel.com/docs/environment-variables/managing-environment-variables)). Under Services every project variable reaches both services, and there is no per-service setting. The Development scope is not used by this template: local runs read the root `.env`.

**A change to a variable applies only to new deployments: redeploy after every change.** On Vercel a redeploy rebuilds the web app, which also refreshes the values the web build fixes (marked *baked* below). Opening the app at an origin that `APP_BASE_URL` and `CLERK_AUTHORIZED_PARTIES` do not name answers "This address is not set up for sign-in." (outside production it names the origin to add); the API logs `clerk_azp_refused` with the origin to add. The same names are tagged variable by variable in [`.env.example`](../.env.example).

**Shared-environment consequence.** The web service's server processes receive the API's secrets, such as `DATABASE_URL`, `CLERK_WEBHOOK_SIGNING_SECRET` and `CRON_SECRET`.
With billing, `STRIPE_SECRET_KEY` and `STRIPE_WEBHOOK_SECRET` too. <!-- pack:stripe -->
The API function receives the web build's `SENTRY_AUTH_TOKEN`. <!-- pack:sentry -->
The web app's code reads only its own variables (the local `.env` loader filters the rest), so "the web app holds no server secrets" (FE-02) holds in the code but not at the environment level. Mitigations: keep API-only secrets few; never put `MIGRATION_DATABASE_URL` or `API_DB_PASSWORD` in the Vercel project; and `pnpm test:vercel-build` builds the web service with canary values for every server-only variable and fails if one reaches the browser bundle. Every Vercel build of the web service runs the same scan, with the project's values, after `next build`, and fails on a finding ([What ships](#what-ships); NOT VERIFIED on the platform until the first preview). Accepting this is part of choosing the single-project topology.

Legend: **web** = the Next.js service, **api** = the Python service. *Baked* = fixed when the web app is built. *Secret* = store as a secret variable; *public* = shipped in the browser bundle.

**Core**

| Variable | Read by | Kind | Preview | Production |
|---|---|---|---|---|
| `APP_ENV` | web, api; baked | config | Unset | Unset (`preview` for staging) |
| `APP_BASE_URL` | web, api; baked | config | Required: the stable preview URL you test on ([Preview deployments](#preview-deployments)) | Required: the production origin, `https` |
| `CLERK_AUTHORIZED_PARTIES` | web, api; baked | config | Optional; the deployment's URL and branch URL are added | Every origin that serves the app (apex and `www` if both do) |
| `API_ORIGIN` | web build | config | Leave unset | Leave unset |
| `NEXT_DEV_MCP_ENABLED` | web (`next dev` only) | config | Leave unset | Leave unset |
| `DATABASE_URL` | api | secret | Preview database, `app_login`, transaction pooler | Production database, `app_login`, transaction pooler |

**Clerk**

| Variable | Read by | Kind | Preview | Production |
|---|---|---|---|---|
| `NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY` (API alias `CLERK_PUBLISHABLE_KEY`) | web, api; baked | public | `pk_test_` of the development instance | `pk_live_` of the production instance |
| `CLERK_SECRET_KEY` | web (proxy; required at build on Vercel), api | secret | `sk_test_` | `sk_live_` |
| `CLERK_JWT_KEY` | web (proxy), api; baked | config | Empty | Empty, or the production instance's PEM |
| `CLERK_WEBHOOK_SIGNING_SECRET` | api | secret | The Preview endpoint's secret | The Production endpoint's secret |
| `CLERK_ALLOW_IMPERSONATION` | api | config | Leave unset | Leave unset |

<!-- pack:stripe:start -->
**Stripe**

| Variable | Read by | Kind | Preview | Production |
|---|---|---|---|---|
| `BILLING_MODE` | api | config | `sandbox` (or `mock`) | `live` |
| `STRIPE_SECRET_KEY` | api | secret | `sk_test_` / `rk_test_` | `sk_live_` / `rk_live_` |
| `STRIPE_WEBHOOK_SECRET` | api | secret | The Preview endpoint's secret | The Production endpoint's secret |
| `STRIPE_PRICE_PRO_MONTHLY`, `STRIPE_PRICE_PRO_YEARLY` | api | config | Sandbox price IDs | Live price IDs |
| `STRIPE_PRODUCT_PRO` | api | config | Sandbox product ID | Live product ID |
| `STRIPE_CUSTOM_DOMAIN` | web, api; baked | config | Unset | Optional, live mode only |
| `BILLING_RECONCILE_APPLY` | api | config | Leave unset (the job applies Stripe's state) | Leave unset; `false` makes the job only report |
| `BILLING_ON_USER_DELETED` | api | config | Leave unset (a deleted user's subscription is set to end at the period's end) | Leave unset; `log` only reports it |

<!-- pack:stripe:end -->
<!-- pack:resend:start -->
**Email (Resend)**

| Variable | Read by | Kind | Preview | Production |
|---|---|---|---|---|
| `EMAIL_MODE` | api | config | `disabled`, `mock` or `sandbox` | `disabled` or `live` |
| `RESEND_API_KEY` | api | secret | With `sandbox`: a key for Preview | With `live`: a key for Production |
| `EMAIL_FROM` | api | config | With `sandbox`: an address on a domain verified in Resend | With `live`: an address on your verified domain (`resend.dev` is refused) |
| `EMAIL_SANDBOX_RECIPIENTS` | api | config | Optional: addresses or `@domains` that may receive email besides Resend's test addresses | Leave unset (live mode sends to anyone) |

<!-- pack:resend:end -->
<!-- pack:llm:start -->
**LLM**

| Variable | Read by | Kind | Preview | Production |
|---|---|---|---|---|
| `LLM_MODE` | api | config | `disabled`, `mock` or `sandbox` | `disabled` or `live` |
| `LLM_PROVIDER`, `LLM_MODEL` | api | config | With `sandbox` | With `live` |
| `LLM_EFFORT` | api | config | Optional, with `LLM_PROVIDER=anthropic` only | The same |
| `LLM_API_KEY` | api | secret | With `sandbox` | With `live` |
| `LLM_BASE_URL` | api | config | Required for `openai_compatible`, else optional | The same |
| `LLM_EMBEDDING_PROVIDER`, `LLM_EMBEDDING_MODEL`, `LLM_EMBEDDING_BASE_URL` | api | config | Optional: where vectors come from | The same |
| `LLM_EMBEDDING_API_KEY` | api | secret | When vectors have a key of their own | The same |
| `LLM_TOKENS_PER_USER_PER_DAY`, `LLM_TOKENS_GLOBAL_PER_DAY` | api | config | Optional | What you are prepared to pay for in a day |

<!-- pack:llm:end -->
<!-- pack:rag:start -->
**Knowledge base** (no key of its own: the models are the LLM's)

| Variable | Read by | Kind | Preview | Production |
|---|---|---|---|---|
| `RAG_SEARCHES_PER_USER_PER_MINUTE`, `RAG_MAX_DOCUMENTS_PER_OWNER`, `RAG_ANSWER_MIN_SIMILARITY` | api | config | Optional | Optional |
| `RAG_MAX_CONCURRENT_SEARCHES`, `RAG_MAX_CONCURRENT_ANSWERS` | api | config | Optional | Optional |
| `RAG_MAX_CONCURRENT_PAGES` | api | config | Optional | Optional | <!-- pack:scrape -->

The migration installs the PostgreSQL extension `vector` where it is missing ([features/rag.md](features/rag.md)).

<!-- pack:rag:end -->
<!-- pack:assistant:start -->
**Assistant**

| Variable | Read by | Kind | Preview | Production |
|---|---|---|---|---|
| `ASSISTANT_INSTRUCTIONS`, `ASSISTANT_MAX_STEPS`, `ASSISTANT_RUN_SECONDS`, `ASSISTANT_RUNS_PER_USER_PER_MINUTE`, `ASSISTANT_MAX_CONCURRENT_RUNS` | api | config | Optional | Optional |

An answer is one request that stays open while it is written, for up to `ASSISTANT_RUN_SECONDS`: keep that under the API function's maximum duration (the root `vercel.json` sets none, so the platform's default, 300 s). That Vercel passes the stream on as it is written is NOT VERIFIED.

<!-- pack:assistant:end -->
<!-- pack:nlp:start -->
**Text tools** (no key of their own: the model is the LLM's)

| Variable | Read by | Kind | Preview | Production |
|---|---|---|---|---|
| `NLP_RUN_SECONDS`, `NLP_CALLS_PER_USER_PER_MINUTE`, `NLP_MAX_CONCURRENT_RUNS` | api | config | Optional | Optional |

An operation is one request that stays open while the model answers, for up to `NLP_RUN_SECONDS` (80 s as shipped): keep that under the API function's maximum duration (the root `vercel.json` sets none, so the platform's default, 300 s) and under the 90 s the browser waits.

<!-- pack:nlp:end -->
<!-- pack:connectors:start -->
**Tools of other systems**

| Variable | Read by | Kind | Preview | Production |
|---|---|---|---|---|
| `CONNECTORS_MODE` | api | config | `disabled`, `mock` or `sandbox` | `disabled` or `live` |
| `CONNECTORS_SERVERS` | api | config | With `sandbox` | With `live` |
| `CONNECTORS_TOKENS` | api | secret | Where a server wants a token | Where a server wants a token |
| `CONNECTORS_TIMEOUT_SECONDS`, `CONNECTORS_LISTING_TIMEOUT_SECONDS`, `CONNECTORS_CALLS_PER_USER_PER_MINUTE`, `CONNECTORS_CALLS_PER_USER_PER_DAY`, `CONNECTORS_MAX_CONCURRENT_CALLS` | api | config | Optional | Optional |

<!-- pack:connectors:end -->
<!-- pack:websearch:start -->
**Web search**

| Variable | Read by | Kind | Preview | Production |
|---|---|---|---|---|
| `WEBSEARCH_MODE` | api | config | `disabled`, `mock` or `sandbox` | `disabled` or `live` |
| `WEBSEARCH_PROVIDER` | api | config | With `sandbox` | With `live` |
| `WEBSEARCH_API_KEY` | api | secret | With `sandbox` | With `live` |

<!-- pack:websearch:end -->
<!-- pack:scrape:start -->
**Web page reading**

| Variable | Read by | Kind | Preview | Production |
|---|---|---|---|---|
| `SCRAPE_MODE` | api | config | `disabled`, `mock` or `sandbox` | `disabled` or `live` |
| `SCRAPE_PROVIDER` | api | config | Optional: `direct` (the default) or `firecrawl` | The same |
| `SCRAPE_API_KEY` | api | secret | With `firecrawl` and `sandbox`: a key for Preview | With `firecrawl` and `live`: a key for Production |
| `SCRAPE_USER_AGENT` | api | config | Optional: a name of your product | Your product's name, so that a site can tell who reads it |

<!-- pack:scrape:end -->
<!-- pack:files:start -->
**File store**

| Variable | Read by | Kind | Preview | Production |
|---|---|---|---|---|
| `FILES_MODE` | api, web | config, baked | `disabled` or `sandbox` | `disabled` or `live` |
| `FILES_S3_ENDPOINT`, `FILES_S3_BUCKET` | api | config | With `sandbox` | With `live` |
| `FILES_S3_REGION` | api | config | With `sandbox`: the store's region, which AWS and Supabase need (`auto`, the default, is R2's) | With `live`: the same |
| `FILES_S3_ACCESS_KEY_ID`, `FILES_S3_SECRET_ACCESS_KEY` | api | secret | With `sandbox` | With `live` |
| `NEXT_PUBLIC_FILES_ORIGIN` | web | public, baked | With `sandbox` | With `live` |

`mock` keeps files on the instance's disk, which a serverless function does not keep: a deployment uses `sandbox`, `live` or `disabled`. The CORS rule of the bucket names the deployment's origin ([features/files.md](features/files.md#set-up-a-store)).

<!-- pack:files:end -->
<!-- pack:outgoing-webhooks:start -->
**Outgoing webhooks**

| Variable | Read by | Kind | Preview | Production |
|---|---|---|---|---|
| `OUTGOING_WEBHOOKS_MODE` | api | config | `disabled`, `mock` or `sandbox` | `disabled` or `live` |
| `OUTGOING_WEBHOOKS_SIGNING_KEY` | api | secret | With `sandbox`: a key for Preview | With `live`: a key for Production, never the Preview one |

<!-- pack:outgoing-webhooks:end -->
<!-- pack:rerank:start -->
**Reranking**

| Variable | Read by | Kind | Preview | Production |
|---|---|---|---|---|
| `RERANK_MODE` | api | config | `disabled`, `mock` or `sandbox` | `disabled` or `live` |
| `RERANK_PROVIDER` | api | config | With `sandbox` | With `live` |
| `RERANK_API_KEY` | api | secret | With `sandbox`, unless a server of your own asks for none | With `live`, the same |
| `RERANK_BASE_URL` | api | config | With `RERANK_PROVIDER=compatible`: your server's `https` address | The same |
| `RERANK_MODEL`, `RERANK_TIMEOUT_SECONDS`, `RERANK_MAX_DOCUMENT_CHARACTERS`, `RERANK_CALLS_PER_USER_PER_MINUTE`, `RERANK_CALLS_PER_USER_PER_DAY`, `RERANK_CALLS_GLOBAL_PER_DAY`, `RERANK_MAX_CONCURRENT_CALLS` | api | config | Optional | Optional |
| `RERANK_KNOWLEDGE` | api | config | Optional: `false` leaves the knowledge base's searches in their own order | The same | <!-- pack:rag -->

<!-- pack:rerank:end -->
<!-- pack:scholar:start -->
**Scholarly works**

| Variable | Read by | Kind | Preview | Production |
|---|---|---|---|---|
| `SCHOLAR_MODE` | api | config | `disabled`, `mock` or `sandbox` | `disabled` or `live` |
| `SCHOLAR_PROVIDER` | api | config | Optional: `openalex` (the default), `crossref` or `semantic_scholar` | The same |
| `SCHOLAR_API_KEY` | api | secret | Optional with `sandbox` | With `live` and `openalex` or `semantic_scholar` |
| `SCHOLAR_CONTACT_EMAIL` | api | secret | Optional with `sandbox`: Crossref alone is sent it | With `live` and `crossref`, unless a key is set |

<!-- pack:scholar:end -->
<!-- pack:ocr:start -->
**Reading scans**

| Variable | Read by | Kind | Preview | Production |
|---|---|---|---|---|
| `OCR_MODE` | api | config | `disabled`, `mock` or `sandbox` | `disabled` or `live` |
| `OCR_PROVIDER` | api | config | With `sandbox` | With `live` |
| `OCR_API_KEY` | api | secret | With `sandbox` | With `live` |
| `OCR_MODEL`, `OCR_TIMEOUT_SECONDS`, `OCR_MAX_PAGES_PER_FILE`, `OCR_MAX_CONCURRENT_CALLS`, `OCR_PAGES_PER_USER_PER_DAY`, `OCR_PAGES_GLOBAL_PER_DAY` | api | config | Optional | Optional |

<!-- pack:ocr:end -->
<!-- pack:posthog:start -->
**Analytics**

| Variable | Read by | Kind | Preview | Production |
|---|---|---|---|---|
| `ANALYTICS_MODE` | web, api; baked | config | `disabled` or `sandbox` | `disabled` or `live` |
| `NEXT_PUBLIC_POSTHOG_KEY` (API alias `POSTHOG_PROJECT_API_KEY`) | web, api; baked | public | Preview project token | Production project token |
| `NEXT_PUBLIC_POSTHOG_HOST` (API alias `POSTHOG_HOST`) | web, api; baked | public | Optional | Optional |

<!-- pack:posthog:end -->
<!-- pack:sentry:start -->
**Error monitoring**

| Variable | Read by | Kind | Preview | Production |
|---|---|---|---|---|
| `ERROR_REPORTING_MODE` | web, api; baked | config | `disabled` or `sandbox` | `disabled` or `live` |
| `SENTRY_DSN` | api | config | API project DSN | API project DSN |
| `NEXT_PUBLIC_SENTRY_DSN` | web; baked | public | Web project DSN | Web project DSN |
| `SENTRY_TRACES_SAMPLE_RATE` | web, api | config | Optional | Optional |
| `SENTRY_RELEASE` (alias `VERCEL_GIT_COMMIT_SHA`, set by Vercel) | api | config | Leave unset | Leave unset |
| `SENTRY_AUTH_TOKEN`, `SENTRY_ORG`, `SENTRY_PROJECT` | web build | secret, config, config | Optional | Source maps upload only with all that apply ([Sentry](integrations.md#sentry)) |

<!-- pack:sentry:end -->
**Operations**

| Variable | Read by | Kind | Preview | Production |
|---|---|---|---|---|
| `DIAGNOSTICS_ENABLED` | api | config | Unset (on) | Unset (off), or `true` temporarily |
| `DIAGNOSTICS_OPERATOR_IDS` | api | config | Your user ID in the development instance | Your user ID in the production instance (IDs differ per instance) |
| `CRON_SECRET` | api | secret | Optional, to call job routes by hand | Required for the crons: at least 32 characters, `openssl rand -hex 32`. Vercel sends it only from the Production scope |
| `WRITES_PER_USER_PER_MINUTE` | api | config | Leave unset (60) | Leave unset (60) |
| `JOB_MIN_SPACING_SECONDS` | api | config | Leave unset (60) | Leave unset (60); lower it only for a schedule of a minute or less |
| `API_KEYS_ENABLED` | api | config | Leave unset (off: no token is a key), or `true` to try them | Leave unset, or `true` once `CLERK_WEBHOOK_SIGNING_SECRET` is set: the API refuses to start with keys on and without it ([API keys](features/api-keys.md#settings)) | <!-- pack:api-keys -->
| `API_KEYS_REQUESTS_PER_KEY_PER_MINUTE` | api | config | Leave unset (60) | Leave unset (60) | <!-- pack:api-keys -->
| `MCP_ENABLED` | api | config | Leave unset (off: the MCP endpoint answers `404`) | Leave unset; `true` only once every condition in [MCP clients](integrations.md#mcp-clients-optional) holds | <!-- pack:mcp -->
| Other tuning (the "Advanced" section of `.env.example`) | api | config | Leave unset | Leave unset |

Never in the Vercel project: `MIGRATION_DATABASE_URL` and `API_DB_PASSWORD` (the migration credential lives in a GitHub Environment secret), and the `E2E_*` variables. Set by Vercel, never by you: `VERCEL`, `VERCEL_ENV`, `VERCEL_URL`, `VERCEL_BRANCH_URL`, `VERCEL_GIT_COMMIT_SHA`, and `VERCEL_AUTOMATION_BYPASS_SECRET` when a bypass secret exists.

How many entries an environment needs depends on the integrations the app kept: one per variable of the table above that the scope takes, so Preview and Production together need about twice as many as one scope. Optional and dashboard-only (plan availability not confirmed): the team security policy "Separate Production Secret Values", which forces different secret values in Production and Preview.

## Set up Vercel

Each step is a person's; none can be automated from this repository.

1. **[YOU D1]** Create the Vercel project from the Git repository, with Root Directory set to the repository root. Needs the repository on a Git host ([Authorizations](#authorizations), A1).
2. **[YOU D2]** Select the **Services** framework preset: in the project's Build and Deployment settings ([Vercel: project settings](https://vercel.com/docs/project-configuration/project-settings), where the framework settings live), or with `vercel project update --framework services` from a directory linked to the project. Then, in Project Settings > Environment Variables, keep **Enable access to System Environment Variables** checked. Vercel says to select the preset and does not say what happens without it ([What ships](#what-ships)).
3. **[YOU D3]** Set the function region to the region of your database. Read the region from the pooled `DATABASE_URL` host (`aws-<n>-<region>.pooler.supabase.com`), find the Vercel region below, and set `services.api.functions["index.py"].regions` in `vercel.json` to that one value (an agent can make the edit and commit). Preview and Production share one value, so create both Supabase projects in the same region (a project's region cannot be changed later). The shipped `iad1` fits `us-east-1` only; a mismatch costs about one network round trip per database statement of every API request. `apps/api/tests/unit/test_vercel_config.py` rejects an unknown code or more than one.

   | Supabase / AWS | Vercel | Supabase / AWS | Vercel |
   |---|---|---|---|
   | us-east-1 | iad1 | eu-west-3 | cdg1 |
   | us-east-2 | cle1 | eu-central-1 | fra1 |
   | us-west-1 | sfo1 | eu-central-2 | fra1 (no Zurich region) |
   | us-west-2 | pdx1 | eu-north-1 | arn1 |
   | ca-central-1 | yul1 | ap-south-1 | bom1 |
   | eu-west-1 | dub1 | ap-southeast-1 | sin1 |
   | eu-west-2 | lhr1 | ap-northeast-1 | hnd1 |
   | sa-east-1 | gru1 | ap-northeast-2 | icn1 |
   | ap-southeast-2 | syd1 | | |

   These are the nearest Vercel regions, chosen by the template's maintainers ([Vercel: regions](https://vercel.com/docs/regions)). Only the API service has a region setting: the web service keeps Vercel's default region, because it never queries the database. Whether the function runs in the configured region is NOT VERIFIED (the build output only carries the field).
4. **[YOU D4]** Add the environment variables for Preview and for Production from the [map](#variables-which-service-reads-what), pasting values from each provider's dashboard (sandbox values in Preview, live values in Production). Generate `CRON_SECRET` with `openssl rand -hex 32` and set it in Production. Mark every secret as a secret variable. Redeploy after the last change.
5. **[YOU D5]** Decide Deployment Protection. Open Settings > Deployment Protection and read what it covers: "Deployment Protection requires authentication for all requests", and its scope decides which URLs: Standard Protection "Protects all deployments except production domains", All Deployments protects every URL ([Vercel: Deployment Protection](https://vercel.com/docs/deployment-protection), updated 2026-09-15). Whether a new project starts with protection on is NOT VERIFIED here. Where a preview is protected, a visitor must be signed in to Vercel, and a provider cannot reach it: no provider (Clerk among them) can deliver webhooks until you create a Protection Bypass for Automation secret and put it in the endpoint URLs ([Preview deployments](#preview-deployments)). Production access is your decision.
6. **[YOU D6]** Choose the plan: Pro for a commercial product (see above).
7. **[YOU D7]** Add the platform rate-limit rule (DEC-011), the coarse per-IP layer. In the project, open **Firewall**, select **Configure**, then **+ New Rule**. Add **If** conditions (all must be true): the request path starts with `/api/v1/`, does not start with `/api/v1/webhooks/`, and does not start with `/api/v1/jobs/`. **Then** **Rate Limit**, fixed window, key **IP**, time window 60 s, request limit 300 (a starting point: it is not measured, tune it to your traffic), first with the **Log** action, then the default **429**. **Save Rule**, **Review Changes**, **Publish**. The first time, Vercel asks you to review its **Rate Limiting Pricing** dialog. Hobby allows one such rule per project, and counters are kept per region ([Vercel: WAF rate limiting](https://vercel.com/docs/vercel-firewall/vercel-waf/rate-limiting), checked 2026-10-31). Never put webhook or job paths behind a rate limit or challenge: providers (Clerk among them) deliver from shared addresses, and throttling them causes retries.

   With your authorization an agent can stage the same rule with the Vercel CLI, from a directory linked to the project (`vercel link`; [`vercel firewall`](https://vercel.com/docs/cli/firewall), checked 2026-10-31). A staged rule is a draft that changes nothing until published:

   ```bash
   vercel firewall rules add "API per-IP limit" \
     --condition '{"type":"path","op":"pre","value":"/api/v1/"}' \
     --condition '{"type":"path","op":"pre","value":"/api/v1/webhooks/","neg":true}' \
     --condition '{"type":"path","op":"pre","value":"/api/v1/jobs/","neg":true}' \
     --action rate_limit --rate-limit-window 60 --rate-limit-requests 300 --rate-limit-keys ip \
     --rate-limit-action log --yes
   vercel firewall diff
   ```

   Read the diff, then publish it yourself (`vercel firewall publish --yes`), watch the logged traffic, and switch the rule to refusing with `vercel firewall rules update "API per-IP limit" --rate-limit-action rate_limit --yes`, `vercel firewall diff`, and another `publish`. `vercel firewall discard --yes` drops a draft. The pinned `vercel@65.2.0` lists these flags in its `--help` (local; no account was contacted); its `firewall rules` subcommands are `list`, `inspect`, `add`, `update`, `enable`, `disable`, `remove` and `move`, and there is no `edit`. NOT VERIFIED: the dashboard's wording for the negated path conditions, that the CLI's `rate_limit` action answers 429 as the dashboard's default does, and the rule's effect on a deployment.

   The application limits per signed-in user and per job as well ([operations.md](operations.md#limits)): this rule is for floods that carry no valid session.

## Set up GitHub

Applying these settings is a remote change: it needs the owner's authorization ([Authorizations](#authorizations)). Once authorized, an agent can apply them with `gh api`, apart from D9 and D10: the owner applies those (answered by the owner on 2026-12-16).

1. **[YOU D8]** In Settings > Environments, create `preview` and `production`. On each, add the secret `MIGRATION_DATABASE_URL`: the migration role's Supabase **Session pooler** string (`postgresql://postgres.<project-ref>:<url-encoded password>@<pooler-host>:5432/postgres`; copy the host from the project's Connect dialog: its `aws-<n>` part is not the region and differs between projects, "you can't work out your host from your region", [Supabase: connecting to Postgres](https://supabase.com/docs/guides/database/connecting-to-postgres)). Direct connections are IPv6-only without the IPv4 add-on, and GitHub-hosted runners are IPv4-only. Preview and production hold different credentials. On `production`, add yourself as a required reviewer and allow deployments from the default branch only. Create the secret on the Environment only, never as a repository or organization secret of the same name: an Environment's secrets "are only available to workflow jobs that use the environment" and only after its rules (required reviewers) pass, while a repository secret is not subject to those rules, so any workflow of the repository could read it ([GitHub: environments](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments)). The workflow never prints the value, but GitHub masks only the exact string, so an error message may show the host. Environments for private repositories need GitHub Pro or Team, and some environment features are limited for private repositories ([GitHub: environments](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments)); without required reviewers, the click on "Run workflow" is the only gate: restrict who has write access.
2. **[YOU D9]** Create a branch ruleset for the default branch. It requires the checks of `ci.yml` and a pull request. Once a second maintainer exists, it also requires the review of the code owners that `pnpm init-template --code-owners` wrote into `.github/CODEOWNERS` (SEC-12). The owner applies it (answered by the owner on 2026-12-16, [ADR-0006](../dev-docs/adr/0006-owner-answers-round-adopted-decisions.md)). The exact steps, with the names of the checks, are in [setup.md: Owner steps that change GitHub settings](setup.md#owner-steps-that-change-github-settings).
3. **[YOU D10]** Turn on secret scanning push protection and private vulnerability reporting. The owner applies them, with the exact steps in [the same section of setup.md](setup.md#owner-steps-that-change-github-settings). `SECURITY.md` names private vulnerability reporting as a good reporting channel, once it is enabled.
4. **[YOU D11]** Decide on CodeQL. "If you want to use code scanning on private repositories, you need a GitHub Code Security license" ([GitHub: code scanning](https://docs.github.com/en/code-security/code-scanning/introduction-to-code-scanning/about-code-scanning)). Without it the CodeQL workflow (`.github/workflows/codeql.yml`, checks `Analyze (python)`, `Analyze (javascript-typescript)`, `Analyze (actions)`) cannot report in a private repository (NOT VERIFIED here): buy the license, or remove the workflow from your copy. Do not make its checks required until they pass. The Secret scan job needs no license: it runs the pinned gitleaks command line.

Optional: a Vercel Deployment Check on the production project that waits for the "migrate (production)" run. It is not built: a dispatched workflow reports no commit status by itself.

## Hosted database and migrations

1. Create one Supabase project for Preview and one for Production, in the same region ([setup.md](setup.md#supabase-optional-hosted-database)).
2. **Apply migrations** with the GitHub workflow **Database migrate** (Actions > Database migrate > Run workflow; choose `preview` or `production`, the GitHub Environment whose `MIGRATION_DATABASE_URL` names the database). It runs `pnpm db:migrate --allow-remote`. It is manual only and runs only from the default branch; for production it waits for the reviewer you set. Run it after the code that needs the migrations is merged and before that code is promoted. Never apply an unmerged branch's migrations to a shared database (once a later version is recorded, every earlier-numbered migration is refused), and never migrate in the Vercel build step. Needs authorization A3.
3. **Create the runtime login.** From a machine with the Session pooler string: `MIGRATION_DATABASE_URL='<session pooler string>' pnpm db:api-login --allow-remote`, typing a new password (16 or more characters) twice. It prints the `DATABASE_URL` to use: the Transaction pooler string (port `6543`, not the `5432` you connected with) with the user `app_login.<project-ref>`. Set it in the Vercel scope of that environment and redeploy. Never put the `postgres` URL in Vercel: in Preview and Production the API refuses it.
4. Order for a first environment: migrate, then `db:api-login`, then `DATABASE_URL`, then deploy. After restoring a dump into a new server, run `db:api-login` again: a dump holds no role passwords.

Migrations follow expand, deploy, contract ([operations.md](operations.md#database)).

## Preview deployments

### The first preview, in order

The first deployment needs things that depend on each other. `APP_BASE_URL` is required in Preview (the API will not start and the web build fails without it). The webhook endpoints (Clerk's, and those of the integrations you use) need the URL of a deployment. The Clerk signing secret is optional (without it memberships are re-verified every 300 s).
With `BILLING_MODE=sandbox` the API will not start without the Stripe endpoint's signing secret, and nothing in the code needs the Stripe endpoint when `BILLING_MODE=mock`. <!-- pack:stripe -->
So the first pass deploys with the integrations mocked or disabled, and the second pass adds the endpoints at the real URL. By the code's rules neither pass leaves a deployment that refuses to start; none of this has run on Vercel.

1. **Work out the branch URL.** Vercel builds it as `<project-name>-git-<branch-name>-<scope-slug>.vercel.app`, where the scope slug is the slug (not the name) of the account or team that owns the project, and it "won't change if you push new commits to the branch" ([Vercel: generated URLs](https://vercel.com/docs/deployments/generated-urls), updated 2026-09-08). Vercel truncates a label longer than 63 characters and may shorten a project name that resembles a domain, so a long project or branch name gives another URL; how it writes a branch name that contains `/` is not on that page (NOT VERIFIED). Use a short project name and a plain branch name.
2. **Set the Preview variables of the first pass** ([the map](#variables-which-service-reads-what)): `APP_BASE_URL` (`https://` and the URL from step 1), `DATABASE_URL` (the `app_login` string, [Hosted database](#hosted-database-and-migrations)), the Clerk development keys, every `*_MODE` variable set to `disabled`, and your Clerk user ID in `DIAGNOSTICS_OPERATOR_IDS` (D16: the development instance is the one you signed up in for Part 2, so the ID is on its Users page already).
   `BILLING_MODE` has no `disabled`: set it to `mock`. <!-- pack:stripe -->
3. **Deploy (A2).** Read the deployment's URLs on the project's Overview or Deployments tab, or on the command line when the build has completed ([Vercel: generated URLs](https://vercel.com/docs/deployments/generated-urls)). The one that matches the pattern above is the branch URL. If it differs from `APP_BASE_URL`, correct `APP_BASE_URL` and redeploy. A wrong value should not break this pass: on a Preview deployment the API and the web proxy also trust the deployment's own URL and its branch URL for sign-in (that `VERCEL_URL` and `VERCEL_BRANCH_URL` reach the web build is NOT VERIFIED; check 2 shows it). It breaks what is built from `APP_BASE_URL`, such as the API's CORS origin.
   With billing, Stripe's return URLs too. <!-- pack:stripe -->
   Then run checks 1 to 4, 7 and 8 of [Verify the first preview](#verify-the-first-preview).
4. **Add the endpoints at the real URL (D12) and the second pass.** Create the Clerk endpoint, and the endpoints of the integrations you use (below). Set `CLERK_WEBHOOK_SIGNING_SECRET` and the variables of each integration you use in the Preview scope.
   For billing: create the Stripe event destination, and set `BILLING_MODE=sandbox`, `STRIPE_SECRET_KEY`, the two prices, `STRIPE_PRODUCT_PRO` and `STRIPE_WEBHOOK_SECRET`. <!-- pack:stripe -->
   Then redeploy: a variable change reaches only new deployments, and the web values are fixed at build. Run checks 4 to 6 again.

If you trust the URL of step 1, you can create the endpoints first, set every variable, and deploy once. The endpoints then fail their deliveries (and the providers retry them) until the deployment is up. The two passes cost one redeploy and cannot leave a deployment that refuses to start.

### Preview details

- **Stable URL.** Each branch has a stable URL, exposed as `VERCEL_BRANCH_URL` ([Vercel: system environment variables](https://vercel.com/docs/environment-variables/system-environment-variables)); each deployment also has its own `VERCEL_URL`. On a Preview deployment of a preview application the API and the web proxy trust both for sign-in automatically. They are not used for anything else.
- **`APP_BASE_URL`** is one value for the Preview scope. Set it to the stable URL of the branch you test on. The API's CORS origin uses it.
  So do Stripe's redirect URLs, so test billing on the deployment at that URL. <!-- pack:stripe -->
  The canonical addresses of a preview name it too; a preview is never indexed ([features/seo.md](features/seo.md)). <!-- pack:seo -->
- **Clerk keys.** Previews on `*.vercel.app` use the Clerk development instance, and live keys are refused outside production. Clerk's Vercel guide says "You will also need a domain that you own, as you cannot use a `*.vercel.app` domain for production" ([Clerk: deploy to Vercel](https://clerk.com/docs/guides/development/deployment/vercel)). The installed Clerk SDK (`@clerk/shared` 4.53.3, `proxy.mjs`; `@clerk/nextjs` 7.15.0) also contains an automatic proxy for production keys on a `*.vercel.app` production URL, which Clerk's pages do not describe and this template neither uses nor tests. Production needs your own domain (D13).
- **[YOU D12]** Create the webhook endpoints of each deployed environment, starting with Preview: a Clerk endpoint (five events), pointing at that environment's own URL, with its own signing secret in `CLERK_WEBHOOK_SIGNING_SECRET` of that scope; then redeploy.
  With billing, a Stripe event destination too (payload **Snapshot**, 14 events), with its own signing secret in `STRIPE_WEBHOOK_SECRET`. <!-- pack:stripe -->
  Production's endpoints are created in [Production](#production). The events and settings: [integrations.md](integrations.md).
- **Deployment Protection.** "Deployment Protection requires authentication for all requests" ([Vercel: Deployment Protection](https://vercel.com/docs/deployment-protection)), so on a protected preview:
  - **The browser** needs a Vercel session that may see the preview. The app's own `/api/v1` calls are same-origin and the client sends the page's cookies with them (`credentials: "same-origin"`; the API reads none: API-04), which is what Vercel documents for client-side requests: "use relative paths in the fetch call to target the current domain. This automatically includes the user's authentication cookie for protected URLs". Without that cookie Vercel answers `401` before the API and every panel fails. That this works on a deployment is NOT VERIFIED until the dashboard lists projects (check 2).
  - **`curl` and other tools** send the header `x-vercel-protection-bypass: <secret>` (the header is Vercel's recommended method).
  - **Webhooks** cannot send a header, so the secret goes in the endpoint URL (see "Webhooks to a protected preview" below).
  - **Create two bypass secrets**, one for the webhook URLs and one for your tools (Vercel allows several per project, and you choose which one becomes `VERCEL_AUTOMATION_BYPASS_SECRET`, which `perf/` reads: pick the tools secret). Each secret opens "Deployment Protection on all deployments in a project until the secret is revoked", so one that sits in a webhook URL in a provider's dashboard (Clerk's, for one) opens every protected deployment of the project to whoever reads it there, and revoking it must not break your tools ([Vercel: Protection Bypass for Automation](https://vercel.com/docs/deployment-protection/methods-to-bypass-deployment-protection/protection-bypass-automation), updated 2026-09-16).
- **Webhooks to a protected preview.** Vercel's bypass for tools that cannot set headers is a query parameter: `https://<stable-url>/api/v1/webhooks/clerk?x-vercel-protection-bypass=<secret>`. Treat the secret as a credential and regenerate it if it leaks. Regenerating or deleting it "will invalidate previous deployments": redeploy and update the URLs. The API does not log or report query strings. NOT VERIFIED: that the providers (Clerk among them) accept an endpoint URL with a query string.
- **HSTS is per host.** The web app sends `Strict-Transport-Security: max-age=63072000` on its responses in production builds, with no `includeSubDomains` and no `preload` ([ADR-0004 §24](../dev-docs/adr/0004-cycle-1-adopted-decisions.md)); the API adds none (`apps/api/app/kernel/http/middleware.py`). The browser keeps the policy for the host, and the API shares the application's host, so it covers `/api/v1` requests once a page has set it. A browser that has never loaded a page of the host gets no policy from an API response. Whether Vercel adds HSTS on its own is NOT VERIFIED.
- **Crons never run on previews** (Vercel calls the production deployment). To check a job route on a preview, set `CRON_SECRET` in the Preview scope and call it with `Authorization: Bearer <CRON_SECRET>`: that checks the route, not the scheduler.
- **Callback URLs**

  | Provider | URL |
  |---|---|
  | Clerk webhook | `<stable-url>/api/v1/webhooks/clerk`, with the bypass parameter if protected. Events and secret: [integrations.md](integrations.md#clerk) |
  | Stripe webhook | `<stable-url>/api/v1/webhooks/stripe`, payload **Snapshot**, with the bypass parameter if protected | <!-- pack:stripe -->
  | Stripe redirects | Built from `APP_BASE_URL` ([integrations.md](integrations.md#callback-url-summary)) | <!-- pack:stripe -->
  | Clerk sign-in and sign-up paths | The app sets `/sign-in` and `/sign-up` in code. The Clerk dashboard `Paths` setting only affects links Clerk sends (invitations, email links) |

## Verify the first preview

Run these on the first preview deployment you authorize (A2), with sandbox credentials: checks 1 to 4, 7 and 8 after the first pass (the integrations mocked or disabled), checks 5 and 6, and check 4 again, after the second ([The first preview, in order](#the-first-preview-in-order)). Record the results as `sandbox` evidence under `dev-docs/evidence/` (spec §20), and say which providers were mocked.

1. **Does the proxy run inside the service?** This is the 2-minute check. Signed out, request a protected page:

   ```bash
   curl -sI https://<preview-host>/dashboard
   ```

   - `307`: the Next.js proxy ran inside the Services web service. `curl -sI` sends a HEAD request, and the proxy answers it with `location: /sign-in?redirect_url=...`, to which Clerk's middleware adds the header `x-clerk-auth-status: signed-out`. On a Clerk development instance (a preview uses one), a GET that asks for `text/html` and carries no `__clerk_db_jwt` cookie, as a browser navigation does, is sent to Clerk's handshake first (`location: https://<clerk-frontend-api>/v1/client/handshake?...`, `x-clerk-auth-status: handshake`); `curl -s -o /dev/null -D - -H 'Accept: text/html' https://<preview-host>/dashboard` shows it. Either redirect came from the proxy. Seen on a local production build (`next start`, the placeholder Clerk pair, `local`) and read in `@clerk/backend` 3.23.2, in 3.28.0, in 3.37.0, in 3.38.0, in 3.38.1 and again in 3.39.0, the version installed now (`isRequestEligibleForHandshake`); the account-free browser tests check the `307` and its `location` on every run (`apps/web/e2e/http.spec.ts`). That the platform answers the same way is NOT VERIFIED until this check runs.
   - `200`: the proxy did not run; only the page gate in the browser protects pages (it redirects once the page loads). The API authorizes every operation either way, so this affects redirects only. Vercel documents that middleware is not supported inside a service; a local build shows the proxy emitted as a Node.js function, and which holds on the platform is NOT VERIFIED until now.
   - `401` or an HTML page from Vercel: Deployment Protection answered. Add `-H "x-vercel-protection-bypass: <the tools secret>"` ([Deployment Protection](#preview-details)).
2. **Sign in** on the preview URL (in a browser that is signed in to Vercel, if the preview is protected) and open `/dashboard`. Staying there means `VERCEL_URL` reached the web build and the derived origins match. The page "This address is not set up for sign-in." means they do not: add the URL to `CLERK_AUTHORIZED_PARTIES` and redeploy. Then read the Projects panel: it must show "No projects yet" and the create form, not "Something went wrong". Every panel loads its data from `/api/v1`, and a protected preview answers those requests with `401` unless the browser sends Vercel's cookie. Staying on `/dashboard` proves the sign-in only; the empty project list is the first proof that the cookie travels with the API calls. A working sign-in also shows that the web service reads the variables it needs (`NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY`, `CLERK_SECRET_KEY`, `APP_BASE_URL`, `VERCEL_URL`).
3. **API routing.** `curl -s https://<preview-host>/api/v1/health` answers `{"status":"ok"}` and `/api/v1/ready` answers `{"status":"ready","checks":{"database":"ok"}}`. This confirms the platform sends `/api/v1/*` to the API ahead of the catch-all. A `503` from `/ready` with `/health` up means the database cannot be reached, or the Database migrate run (step 7) has not been done for this environment.
4. **The `/integrations` page.** **[YOU D16]** Your Clerk user ID must be in `DIAGNOSTICS_OPERATOR_IDS` in the Preview scope (the first pass sets it; add it and redeploy if it is missing): nobody is an operator outside local development until you are listed. Find the ID in the Clerk Dashboard on the Users page ([Clerk: user profile](https://clerk.com/docs/guides/dashboard/user-profile)); it starts with `user_`. Then sign in, open `/integrations` and select **Run all server checks**. The PostgreSQL row must be Passed with the `app_login` role.
   After the second pass the Stripe row must be Passed too. <!-- pack:stripe -->
5. **Webhooks.** Send a test event from the Clerk endpoint and check the delivery shows `2xx`.
   Confirm the Stripe destination the same way. <!-- pack:stripe -->
   A raw body must reach the API unchanged, or signatures fail.
6. **Telemetry and test messages.** Run the telemetry checks on `/integrations` and confirm each event arrives in its provider's dashboard.
   With `EMAIL_MODE=sandbox`, the Resend check sends one email to `delivered@resend.dev`: find it under Emails in the Resend dashboard. <!-- pack:resend -->
   <!-- pack:stripe:start -->
   Then start a checkout on an otherwise idle deployment and confirm `checkout_started` arrives in PostHog. <!-- pack:posthog -->
   <!-- pack:stripe:end -->
   Whether the instance stays alive long enough after the response for queued events to be sent is NOT VERIFIED on Vercel.
7. **Migrations.** The Database migrate run for `preview` succeeded.
8. **Region, limits and the bundle scan.** Compare the function's region with the configuration, and record cold start, duration and bundle size against Vercel's limits (the local bundle was 75.3 MiB on 2026-12-16; the documented limit is 500 MB). The web service's build log shows `Running "pnpm run build && node ../../scripts/check-bundle-secrets.mjs"`, and after the build `No server-only values (N checked) or secret-shaped strings found in the browser bundle or prerendered pages.`, with N greater than 0 once the first pass has set the Preview variables. A build that fails with `Cannot find module` naming `scripts/check-bundle-secrets.mjs` means the platform's service build does not have the repository around `apps/web`: remove `buildCommand` from `services.web` in `vercel.json` (the scan then runs only in `pnpm test:vercel-build`), and record it.
9. **Production only, later:** the crons register from the root file and call the routes on a production deployment; after-response work completes; Instant Rollback restores web, API and cron definitions together.

### Questions the first preview can also answer

None is needed to run the template, and none is part of "done" for Part 3. The first two change the project's settings or deploy a scratch branch, so they need the owner's authorization ([Authorizations](#authorizations)); the third has its own approval, the run plan.

- **Is the Services Framework Preset required?** Vercel's pages say to select it and do not say what happens without it ([What ships](#what-ships)). After check 3 has passed, set the project's Framework Preset to another value in the Build and Deployment settings, redeploy the same commit, and run check 3 again. `{"status":"ok"}` means the `services` key is used without the preset. A failed build, a `404` or an HTML page means the preset matters. Select the Services preset again (D2) and redeploy. Which other values the setting offers is NOT VERIFIED here.
- **Does the web service receive the API's secrets?** Vercel documents that a project's variables go to every service ([Variables](#variables-which-service-reads-what)), and a working sign-in (check 2) shows that the web service reads the ones it needs. To observe the rest, deploy a scratch branch, never merged, whose web app returns only whether `process.env.DATABASE_URL` is set, not its value; read the answer, then delete the branch. `true` confirms the shared-environment consequence; `false` removes it.
- **Performance on the preview.** A run against a deployed target needs an approved run plan, `PERF_ALLOW_REMOTE=1` and synthetic session tokens ([perf/README.md](../perf/README.md#safety-rules), [run-plan-template.md](../perf/run-plan-template.md)). Local numbers are not deployment performance.

## Production

Go-live is a sequence of steps that need your accounts. Do them in this order; the DNS lead time (up to 48 hours) means starting step 1 early.

### Clerk production instance

**[YOU D13]** A production instance needs a domain you own ([Clerk: deploy to production](https://clerk.com/docs/guides/development/deployment/production), [Clerk: Vercel](https://clerk.com/docs/guides/development/deployment/vercel)).

1. Add the domain to the Vercel project and set `APP_BASE_URL` (Production) to its `https` origin.
   It is also the address that search engines and shared links are given ([features/seo.md](features/seo.md)). <!-- pack:seo -->
2. In the Clerk Dashboard, create the production instance from the development instance's settings (Clerk copies most of them). Check afterwards that Organizations is enabled with **Membership optional** ([setup.md](setup.md#clerk)), and that **Allow users to delete their accounts** is set as you decided in S12 (settings are per instance, and what Clerk copies is not listed here). Clerk also documents a guided command, `npx clerk@latest deploy` (NOT VERIFIED here).
3. Add exactly the DNS records the Domains page shows. Propagation can take up to 48 hours. On Cloudflare, set the record for the Frontend API subdomain to "DNS only" so it is not proxied. When every record verifies, a **Deploy certificates** button appears: select it. To check propagation from a terminal, query a record with `dig +short CNAME <name>` (the Frontend API record is usually `clerk.<your-domain>`; the Domains page shows the exact names).
4. Re-enter what does not copy over: "SSO connections, Integrations, and Paths settings do not copy over". Set Paths so sign-in and sign-up live on your application domain at `/sign-in` and `/sign-up`. Create your own OAuth client ID and secret for each social provider you enable ("In production, these are not secure and you will need to provide your own").
5. Create the production webhook endpoint: `https://<your-domain>/api/v1/webhooks/clerk`, with the five events in [integrations.md](integrations.md#clerk), and put its signing secret in `CLERK_WEBHOOK_SIGNING_SECRET` (Production). Without it, membership revocation falls back to the 300 s bound.
6. Set in the Production scope: `NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY` (`pk_live_`), `CLERK_SECRET_KEY` (`sk_live_`), `CLERK_AUTHORIZED_PARTIES` (every production origin), `CLERK_WEBHOOK_SIGNING_SECRET`, and `CLERK_JWT_KEY` empty or the production instance's PEM (a development PEM fails every token). Previews keep the development keys. Redeploy: the publishable key, `CLERK_JWT_KEY` and the CSP are fixed at build time. Never write production keys into a repository `.env`.
7. Sign up in production, and put that user ID in `DIAGNOSTICS_OPERATOR_IDS` (user IDs differ per instance).

<!-- pack:stripe:start -->
### Stripe live mode

**[YOU D14]** Stripe keeps test-mode and live-mode objects apart ([Stripe: keys](https://docs.stripe.com/keys#test-live-modes)). Repeat in live mode what you did in the sandbox: create the Pro product with a monthly and a yearly recurring price in one currency in the Dashboard (`pnpm setup:stripe` refuses live keys); save the Customer Portal configuration and turn off bank debits and bank transfers under Settings > Payment methods; set the Retries rule ([setup.md](setup.md#stripe), S5 and S6); create the Snapshot event destination for the production URL with the 14 events ([integrations.md](integrations.md#stripe)); then set the live key, the two live price IDs, the ID of the live product (`STRIPE_PRODUCT_PRO`; copying a sandbox product to live mode makes a separate product with its own ID, [Stripe: manage products and prices](https://docs.stripe.com/products-prices/manage-prices)) and that destination's secret in the Production scope with `BILLING_MODE=live`. An optional custom domain: `STRIPE_CUSTOM_DOMAIN`. Run a real, small payment and refund it before launch.

<!-- pack:stripe:end -->
### Telemetry production

**[YOU D15]** For each telemetry provider listed here, if any: create its production projects, set their keys in the Production scope with its mode `live`, and apply its IP settings.

- PostHog: a production project ([setup.md](setup.md#posthog)). <!-- pack:posthog -->
- Sentry: projects for production (or Sentry environments) ([setup.md](setup.md#sentry)). Optional source maps: the three Sentry build variables. <!-- pack:sentry -->

<!-- pack:resend:start -->
### Resend production

**[YOU D18]** If the app sends email, verify the production sending domain in Resend, a domain of yours ([setup.md](setup.md#resend)), and create an API key for Production: sending access limited to that domain is enough to send, and the `/integrations` check then cannot read the domain's status. Set `EMAIL_MODE=live`, `RESEND_API_KEY` and `EMAIL_FROM` in the Production scope; startup refuses an `EMAIL_FROM` on `resend.dev` in live mode. If it sends none, set `EMAIL_MODE=disabled`. Bounces and complaints are not received: the template has no Resend webhook ([integrations.md](integrations.md#resend)).

<!-- pack:resend:end -->
<!-- pack:outgoing-webhooks:start -->
### Webhooks production

**[YOU D19]** If the app sends webhooks, set `OUTGOING_WEBHOOKS_MODE=live` and `OUTGOING_WEBHOOKS_SIGNING_KEY` in the Production scope. Keep the key: a new one changes every endpoint's secret. A failed delivery is tried again only by `drain-outbox`, which the shipped `vercel.json` runs once a day, and one not arrived in 72 hours is given up: run it every minute if your plan allows ([operations.md](operations.md#scheduled-jobs)). That matters for a receiver that never fails, too: one that needs more than a second to answer loses most of a burst at the daily drain, given up unsent. If the app sends none, set `OUTGOING_WEBHOOKS_MODE=disabled`.

<!-- pack:outgoing-webhooks:end -->
<!-- pack:files:start -->
### File store production

**[YOU D20]** If the app takes uploads, give Production a private bucket of its own, a key for it and a CORS rule that names the production origin, as in [set up a store](features/files.md#set-up-a-store). Set `FILES_MODE=live`, the `FILES_S3_*` variables and `NEXT_PUBLIC_FILES_ORIGIN` in the Production scope, and redeploy: the mode and the origin are fixed at build time. Else set `FILES_MODE=disabled`.

<!-- pack:files:end -->
<!-- pack:llm:start -->
### Language model production

**[YOU D21]** If the app calls a model, create a key for Production, with a spending limit where the provider has one, and set `LLM_MODE=live`, `LLM_PROVIDER`, `LLM_API_KEY` and the model in the Production scope ([settings](features/llm.md#settings)); the day's budgets count tokens, not money ([limits and cost](features/llm.md#limits-and-cost)). Else set `LLM_MODE=disabled`.
A knowledge base also needs an embedding model, or it can neither add nor search. `openai`, `gemini` and `mistral` bring one as `LLM_PROVIDER`; with `anthropic`, the default, set `LLM_EMBEDDING_PROVIDER` to one of the three and `LLM_EMBEDDING_API_KEY` to its key ([settings](features/rag.md#settings)). <!-- pack:rag -->

<!-- pack:llm:end -->
<!-- pack:websearch:start -->
### Web search production

**[YOU D22]** If the app searches the web, create a key for Production at the provider, with a spending limit where it has one, and set `WEBSEARCH_MODE=live`, `WEBSEARCH_PROVIDER` and `WEBSEARCH_API_KEY` in the Production scope ([settings](features/websearch.md#settings)). Else set `WEBSEARCH_MODE=disabled`.

<!-- pack:websearch:end -->
<!-- pack:connectors:start -->
### Tools of other systems in production

**[YOU D27]** If the assistant uses tools of other systems, set `CONNECTORS_SERVERS` to the production servers (each `url` is `https`), `CONNECTORS_TOKENS` to tokens made for this deployment that can do no more than the listed tools need and read nothing that some user may not (every user of every organization calls with them), and `CONNECTORS_MODE=live`; else set `CONNECTORS_MODE=disabled`. Then run the check of "Tools of other systems" on `/integrations`.

<!-- pack:connectors:end -->
<!-- pack:scrape:start -->
### Web page reading production

**[YOU D23]** If the app reads web pages, set `SCRAPE_MODE=live` in the Production scope, and `SCRAPE_USER_AGENT` to your product's name; for pages drawn by JavaScript, also `SCRAPE_PROVIDER=firecrawl` and a Firecrawl key for Production with a spending limit ([settings](features/scrape.md#settings)). Else set `SCRAPE_MODE=disabled`.

<!-- pack:scrape:end -->
<!-- pack:rerank:start -->
### Reranking production

**[YOU D24]** If the app reranks, create a key for Production at the provider, with a spending limit where it has one, and set `RERANK_MODE=live`, `RERANK_PROVIDER` and `RERANK_API_KEY` in the Production scope ([settings](features/rerank.md#settings)); a server of your own needs `RERANK_BASE_URL` with an `https` address. Else set `RERANK_MODE=disabled`.
With a knowledge base, `live` also sends every query searched there and the passages found first to that provider; `RERANK_KNOWLEDGE=false` keeps reranking for the rest of the app only. <!-- pack:rag -->

<!-- pack:rerank:end -->
<!-- pack:scholar:start -->
### Scholarly works production

**[YOU D25]** If the app searches scholarly works, set `SCHOLAR_MODE=live` and `SCHOLAR_PROVIDER` in the Production scope, with what the chosen index asks for: at OpenAlex or Semantic Scholar a key for Production, as `SCHOLAR_API_KEY`; at Crossref an address of yours that it may write to, as `SCHOLAR_CONTACT_EMAIL` (or a Metadata Plus key). Startup refuses `live` without it and names the setting ([settings](features/scholar.md#settings)). Else set `SCHOLAR_MODE=disabled`.

<!-- pack:scholar:end -->
<!-- pack:ocr:start -->
### Reading scans production

**[YOU D26]** If the app reads scans, create a key for Production at Mistral, with a spending limit, and set `OCR_MODE=live` and `OCR_API_KEY` in the Production scope ([settings](features/ocr.md#settings)). Every scanned PDF and picture that users upload then goes to Mistral: tell them so, and ask for zero data retention if your users' files call for it. Else set `OCR_MODE=disabled`.

<!-- pack:ocr:end -->
### Live verification

After go-live, with the owner's authorization (A5): set `DIAGNOSTICS_ENABLED=true` temporarily, run these, turn diagnostics off again, and record the result as `live` evidence:

- the Clerk check on `/integrations`
- the Stripe check on `/integrations` <!-- pack:stripe -->
- the Resend check, with email on: one email to `delivered@resend.dev` <!-- pack:resend -->
- the S3-compatible store check on `/integrations`, with uploads on: it writes, copies, reads and deletes a small object; it does not try the CORS rule, so upload one file on `/files` too <!-- pack:files -->
- the LLM provider check on `/integrations`, with a model on: it reads the chat model's metadata and generates nothing <!-- pack:llm -->
- with a knowledge base, one document added on `/knowledge`: no check tries the embedding settings <!-- pack:rag -->
- the Web search check on `/integrations`, with search on: one search for `example`, which your plan counts <!-- pack:websearch -->
- the Firecrawl check on `/integrations`, with `SCRAPE_PROVIDER=firecrawl`: it asks for the account's credits and reads no page <!-- pack:scrape -->
- the Reranking check on `/integrations`, with reranking on: one call about two sentences, which your plan counts <!-- pack:rerank -->
- the Scholarly works check on `/integrations`, with scholarly works on: one lookup of a fixed DOI, which the index's allowance counts <!-- pack:scholar -->
- `/robots.txt`, `/sitemap.xml` and `/opengraph-image/card.png`, fetched without signing in: the first two name your domain, the third is the card ([features/seo.md](features/seo.md)) <!-- pack:seo -->
- the Reading scans check on `/integrations`, with reading on: one page, which your plan counts <!-- pack:ocr -->
- the membership-removal procedure ([integrations.md](integrations.md#checking-an-integration))

<!-- pack:docker:start -->
## Containers

The app also runs without Vercel, in containers on one host: `docker/compose.yaml` with the images of `docker/api/` and `docker/web/` ([how to use it](features/docker.md)). Vercel stays the deployment this guide describes; nothing about its build changes.

**Verified:** `local` only, on a Mac with Docker (arm64) and on GitHub's runners (x86-64): `pnpm test:docker`, which CI's `docker` job runs, builds the images, starts the stack and checks it. **NOT VERIFIED:** any hosting platform, a TLS proxy in front, a real Clerk instance, and a host reboot.

**The rules of a deployment hold without Vercel's variables.** A container is a deployment: `APP_ENV` is `preview` or `production` (the API image refuses `local` and `test`, and the web image is not built for them), every `*_MODE` is named, `production` needs an `https` `APP_BASE_URL` and refuses the modes `mock` and `sandbox`, and `preview` refuses `live`. `VERCEL_ENV` is not set, so nothing is compared with it, and no deployment URL is added to the authorized origins: list every origin that serves the app in `CLERK_AUTHORIZED_PARTIES` when there is more than `APP_BASE_URL`'s.

**TLS and the proxy in front.** The web app is published on `127.0.0.1` (`WEB_BIND`, `WEB_PORT`) and speaks plain HTTP. Put a TLS proxy on the same host in front of it, forward every path to it, and set `APP_BASE_URL` to the public `https` address. The API reads no forwarded header for a decision. Provider webhooks go to `https://<your-host>/api/v1/webhooks/<provider>`.

**Variables** (`docker/.env`; the root `.env.example` says what each one of an integration is for):

| Variable | Used by | Note |
|---|---|---|
| `APP_ENV`, `APP_BASE_URL` | every service; fixed into the web image | Required |
| `WEB_BIND`, `WEB_PORT` | compose | `127.0.0.1`, `3000` |
| `POSTGRES_PASSWORD` | the database, the migrations | Required; `openssl rand -hex 32`. Never given to the API |
| `API_DB_PASSWORD` | the migrations (sets the `app_login` password), the API | Required, at least 16 characters |
| `CRON_SECRET` | the API, the jobs | Required, at least 32 characters |
| `NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY`, `CLERK_SECRET_KEY` | web and API | Required. `CLERK_SECRET_KEY` reaches the web app when it runs, never the image |
| `CLERK_AUTHORIZED_PARTIES`, `CLERK_JWT_KEY` | web (fixed into the image), API | Optional |
| `STRIPE_CUSTOM_DOMAIN` | web (fixed into the image), API | Optional, live mode only | <!-- pack:stripe -->
| `FILES_MODE`, `NEXT_PUBLIC_FILES_ORIGIN` | web (fixed into the image), API | `sandbox` or `live` needs an S3-compatible store; `mock` is a development mode | <!-- pack:files -->
| `ANALYTICS_MODE`, `NEXT_PUBLIC_POSTHOG_KEY`, `NEXT_PUBLIC_POSTHOG_HOST` | web (fixed into the image), API | | <!-- pack:posthog -->
| `ERROR_REPORTING_MODE`, `NEXT_PUBLIC_SENTRY_DSN`, `SENTRY_TRACES_SAMPLE_RATE` | web (fixed into the image), API | The build uploads no source maps | <!-- pack:sentry -->
| `DOCKER_BUILD_CA_FILE`, `DOCKER_BUILD_NETWORK`, `HTTP_PROXY`, `HTTPS_PROXY`, `NO_PROXY` | the build | Only behind a proxy or a certificate authority of your own ([features/docker.md](features/docker.md#use-it)); set them in the shell, not in `docker/.env` |

`DATABASE_URL`, `MIGRATION_DATABASE_URL` and `UVICORN_HOST` are set by the compose file, and `API_ORIGIN` stays unset: the web app reaches the API on the loopback address of the network they share. A change to a value fixed into the web image needs `docker compose -f docker/compose.yaml up --build`.

`robots.txt`, `sitemap.xml`, the canonical addresses and the link card are among what is fixed: they are written when the image is built, from `APP_ENV` and `APP_BASE_URL`, and only a `production` build lets search engines index. <!-- pack:seo -->

<!-- pack:docker:end -->
## Rollback

- **Code and crons.** Use Vercel's Instant Rollback to the previous deployment ([Vercel: Instant Rollback](https://vercel.com/docs/instant-rollback)). It restores the cron definitions of that deployment and keeps the project's "Disable Cron Jobs" setting. Under Services the web service, the API and the crons are one deployment and revert together (NOT VERIFIED on the platform). Because migrations are backward compatible, the previous release runs against the current schema.
- **Schema.** There is no automatic down-migration in shared environments. Fix forward with a new migration.
- **Variables.** A variable change applies to new deployments only, so reverting one means changing it back and redeploying.

## Authorizations

Only the owner can give these; an agent never does them on its own initiative.

1. **[YOU A1]** Push to a remote repository, and any other change to remote repository state (settings, rulesets). The GitHub settings of D9 and D10 are such changes: the owner applies them (answered by the owner on 2026-12-16), with the exact steps in [setup.md](setup.md#owner-steps-that-change-github-settings).
2. **[YOU A2]** The first preview deployment, with sandbox credentials. Then run [Verify the first preview](#verify-the-first-preview).
3. **[YOU A3]** Commands that change a provider account or a hosted database:
   `pnpm check:setup --send-test-events`, `E2E_SANDBOX=1 pnpm test:e2e` (it creates a user in your Clerk development instance),
   `pnpm setup:stripe`, `pnpm test:stripe-sandbox`, <!-- pack:stripe -->
   `pnpm check:setup` with `FILES_MODE=sandbox` (it writes and deletes an object), <!-- pack:files -->
   `pnpm check:setup` with `WEBSEARCH_MODE=sandbox` (it spends a search), <!-- pack:websearch -->
   `pnpm check:setup` with `RERANK_MODE=sandbox` (it spends a reranking call), <!-- pack:rerank -->
   `pnpm check:setup` with `SCHOLAR_MODE=sandbox` (it asks the index for one work), <!-- pack:scholar -->
   `pnpm check:setup` with `OCR_MODE=sandbox` (it reads one page), <!-- pack:ocr -->
   `pnpm verify:sandbox` (it runs the sandbox suites), `pnpm db:migrate --allow-remote`, `pnpm db:api-login --allow-remote`, and the Database migrate workflow.
4. **[YOU A4]** A production release: deploying or promoting to production, and approving the production migration run.
5. **[YOU A5]** Live verification in production ([above](#live-verification)).

## Before you launch

The template leaves these decisions to each adopter ([ADR-0002](../dev-docs/adr/0002-organization-entitlements-contacts-adopter-decisions.md)). **[YOU D17]** Make and record them.

1. Security and conduct contacts, and the code owners: `pnpm init-template` asks for them, and CI fails while placeholders remain.
   The public site's words too: the home page's headline and sections, and both legal pages ([Public site](features/site.md#write-your-text)). <!-- pack:site -->
   The home page's headline and the sentence under it, which search results show, are the template's until you write them, and no check reads the sentence ([before the launch](features/seo.md#a-project-that-is-not-launched-yet)). <!-- pack:seo -->
2. The licence of your own code. The template's code stays under the Apache License 2.0, so keep `LICENSE`. What you write is yours to license as you like, or not at all, but `package.json`, `apps/web/package.json`, `apps/api/pyproject.toml`, `README.md` and `CONTRIBUTING.md` say Apache-2.0 until you change them, and so does the API's published document, from `apps/api/app/kernel/http/app.py`. A test holds that last one to `pyproject.toml`: change the two together, then run `pnpm contracts`. For code that nobody else may use, the name to give both is `LicenseRef-Proprietary`.
3. Data retention, deletion, export, and analytics consent: [data-inventory.md](data-inventory.md#adopter-decision-checklist). This includes account deletion: whether users may delete their own account in Clerk (S12 in [setup.md](setup.md#clerk)), and what you do about a deleted user's data. The template refuses the user's remaining tokens and keeps their data ([operations.md](operations.md#a-user-deleted-in-clerk)).
   With billing, it also expires the user's open Checkout Sessions and ends the user's subscription at the period's end. <!-- pack:stripe -->
4. Backup objectives, plus a timed hosted restore test: [operations.md](operations.md#backup-and-restore).
5. Performance targets, from your own preview baseline: [perf/run-plan-template.md](../perf/run-plan-template.md).
6. Sandbox verification of every integration you use: [integrations.md](integrations.md#status-of-each-integration).
7. The plan (Hobby is non-commercial) and the Clerk production instance.
   With billing, Stripe live mode (above). <!-- pack:stripe -->
