# DEC-001 proof: Python API on Vercel (local part)

Disposable proof for [DEC-001](../../dev-docs/engineering-implementation-plan.md#dec-001--python-backend-on-vercel). It packages the real template with the Vercel CLI and exercises the packaged function **on this machine only**. Results are recorded in [`dev-docs/evidence/dec-001-vercel-python.md`](../../dev-docs/evidence/dec-001-vercel-python.md).

Nothing here is template code. Delete this folder once DEC-001 is resolved, together with the `dec001` tests in [`apps/api/tests/integration/test_perf_harness.py`](../../apps/api/tests/integration/test_perf_harness.py), which skip once the folder is gone. The root [`vercel.json`](../../vercel.json) that the proof builds is template code (topology B, adopted by delegation: [ADR-0004 §1](../../dev-docs/adr/0004-cycle-1-adopted-decisions.md)) and stays.

## Safety

- No Vercel project is linked, created, or deployed. `vercel build` and `vercel dev -L` run with an empty global configuration (`-Q`), and `run.sh` unsets `VERCEL_TOKEN`, `VERCEL_ORG_ID`, and `VERCEL_PROJECT_ID`, which the CLI would read from the environment regardless. So they hold no credentials. Vercel and Next.js telemetry and the update check are disabled for the run.
- The build installs packages from npm and PyPI, and Docker pulls the two pinned images. No other network access is needed.
- Every credential is generated for the run and is test-only: an RSA key pair for session tokens, and a cron secret.
  So is a Stripe webhook signing secret. <!-- pack:stripe -->
  They live in the work directory, never in the repository.
- No provider is contacted. The integrations are mocked or turned off, and the Clerk Backend API URL points at a closed loopback port.
- The proof uses its own database (`app_proof`) on the local PostgreSQL from `pnpm db:up`, and its own Docker network and containers (`dec001-*`). They are removed at the end, as are the generated keys. The work directory keeps the export and the results.
- The packaged runtime (`APP_ENV=preview`) logs in through PgBouncer as a role of its own, `dec001_login`: a member of `app_api` and `app_worker` like `app_login`, with a throwaway password. Preview refuses the schema owner as login role (DEC-008). The role is dropped at the end, and the developer's `app_login` is never touched. The local PgBouncer has no TLS, so the pooled URL says `sslmode=disable`; a non-local host otherwise gets `sslmode=require`.
- `run.sh` deletes and recreates its work directory only if that directory carries the marker file the script itself wrote. It refuses to start if one of its ports is in use.
- It tests the committed `HEAD`: after the export, every script and file comes from the export, not from the working tree.

## Run

```bash
pnpm db:up
proofs/dec-001/run.sh
```

It takes about 10 minutes, and less with `PROOF_COLD_RUNS=3` in front of the second command. It requires Docker (Docker Desktop, or Docker Engine on Linux), uv, pnpm, Node, and this checkout's dependencies (`pnpm bootstrap`), which hold the Vercel CLI it runs. Results go to `$TMPDIR/dec-001-proof/results/` (`summary.md` plus raw JSON); set `PROOF_WORK` to choose another directory. Every step asserts its results, so the run exits non-zero if any check fails.

The PgBouncer container joins the network of the database's own container and reaches it there, since PostgreSQL is published on `127.0.0.1` only. Steps 4 and 6 start the same job on the same database, and the job guard asks for a minute between two starts (SEC-09): the second waits for as long as the API's `429` says.

In step 4 the request over the body limit declares its length and sends only its first byte. The API refuses it by that length, before it reads the body, and the router of `vercel dev` loses most answers that come while it is still writing one: of 120 such requests with their whole body, 12 got the API's `413`, the others a `500` or a reset connection. Next.js's own rewrite, which local development and the containers use, passed on all of 120. Step 6 sends the whole body.

## What each step shows

| Step | What runs | What it shows | What it cannot show |
|---|---|---|---|
| 1. Export | `git archive HEAD`, which includes the root [`vercel.json`](../../vercel.json) (Vercel Services: `web` and `api` in one project) | The proof tests committed code, and the configuration file that ships | — |
| 3. Build | `vercel build`, without Vercel credentials | The monorepo builds as one Services project. Asserted: the API runtime is `python3.12` on x86_64; every native library is Linux x86-64 by its file header (Mach-O counts as macOS); no test files; under the documented 500 MB; the crons match the API's job registry. Bundle size, contents, and routes are recorded. Server-only values absent from the browser bundle | Build behavior on Vercel's build machines |
| 4. Local Services | `vercel dev -L` | `/api/v1/*` reaches the API and everything else reaches Next.js. Raw-body webhooks, cron route, auth rejections, and concurrent isolation through the local Services router | The production router, CDN, or Firewall |
| 5. Pooler | PgBouncer 1.24 in **transaction** mode, prepared statements off | Transaction-local settings do not follow a server connection to the next client. A session-level control does leak, which shows the check works | Supabase's own pooler (Supavisor) |
| 6. Packaged runtime | The packaged function in `public.ecr.aws/lambda/python` (Amazon Linux 2023, x86_64), started by Vercel's own runtime shim (`vc__handler__python` → `vercel_runtime`) through [`emulator.py`](emulator.py), a stand-in for the platform's IPC host | The bundle is self-contained and starts from a read-only `/var/task`. One instance serves concurrent requests without cross-request leakage. The instance stays within its pool bounds through the pooler. 503s within the documented bounds when the database hangs or goes down, and recovery without failed requests. Every request labeled as the platform would label it starts and ends exactly once in the runtime's IPC messages | Fluid Compute scheduling, instance freezing, platform limits (duration, payload, memory), and real network latency |
| 7. Cold starts | 10 fresh starts of the packaged function (x86_64, emulated where the machine is another), plus 10 of the source tree natively | The runtime's own `initDuration` breakdown and time to first response. A **relative** baseline only | Platform cold starts (bytecode caching, pre-warming, region) |

## What still needs an authorized preview deployment

These items stay `NOT VERIFIED` until the owner authorizes a preview deployment with sandbox credentials:

- cold starts and limits observed on the platform (duration, 4.5 MB payload, memory);
- behavior through the production router: raw body, headers, and preview URLs;
- Supabase pooler connection counts and latency;
- genuine Stripe sandbox webhook deliveries and retries; <!-- pack:stripe -->
- the job routes on the platform, called by hand with `Authorization: Bearer <CRON_SECRET>`;
- after-response outbox dispatch when the platform freezes the instance (deviation D-002).
- whether the Next.js proxy runs inside a service (the two-minute check below);
- that Vercel accepts the Services configuration on a real project (Services is Beta) and that the Services Framework Preset takes effect (whether the preset is required is an optional check: [deployment.md](../../docs/deployment.md#questions-the-first-preview-can-also-answer));
- which variables the web service's server processes can read (Vercel documents the environment variables of a project as shared by its services; the optional check in deployment.md observes whether the API's secrets reach the web service).

Vercel Cron itself invokes **production** deployments only, never previews. Verifying that it calls the job routes needs a production deployment, which is a separate authorization.

### First preview: the two-minute check

Whether the Next.js proxy (`apps/web/src/proxy.ts`, Clerk's `clerkMiddleware`) runs when the web app is a Vercel service is **NOT VERIFIED**: Vercel's Build Output API reference says "Middleware is not supported inside a service", while `vercel build` emits the proxy as a function. The sources are in [the DEC-001 record](../../dev-docs/evidence/dec-001-vercel-python.md#nextjs-proxy-under-services-not-verified). The web app has a second, client-side page gate for that reason, and the API authorizes every operation either way. Run this once on the first preview deployment, which needs the owner's authorization:

1. Signed out, run `curl -sI https://<preview>/dashboard`. If the preview is behind Deployment Protection, add `-H "x-vercel-protection-bypass: $VERCEL_AUTOMATION_BYPASS_SECRET"` (see the end of this file); without it Vercel answers `401` and the check says nothing.
2. Read the status line and the `location` header:
   - `307` with a `location` of `/sign-in?redirect_url=...`: the proxy ran inside the service. On a Clerk development instance a browser-like request (a GET that asks for `text/html`) gets Clerk's own handshake URL instead, which Clerk's middleware also produces; a plain `curl -sI` is a HEAD request and gets `/sign-in` (the rule was read in `@clerk/backend` 3.23.2, in 3.28.0, in 3.37.0, in 3.38.0, in 3.38.1 and again in 3.39.0, the version installed now; the platform's answer is NOT VERIFIED).
   - `200`: only the client page gate protects pages, and it redirects in the browser. This is acceptable.
   - Anything else (`401` from Vercel, `404`, `5xx`): fix that first.
3. Open the preview URL in a browser, sign in, and open `/dashboard`. Staying on `/dashboard` means the origins were derived correctly. The page "This address is not set up for sign-in." from the proxy (on a preview it names the origin), or a `401` from the API, which logs `clerk_azp_refused` with the origin, means the origin is not authorized: add it to `CLERK_AUTHORIZED_PARTIES` and redeploy. A preview on `*.vercel.app` needs Clerk development keys.
4. Record the result (`sandbox`, with the date, the commit, and which layer acted) under `dev-docs/evidence/`.

### Probing a preview

Not run yet: a preview deployment needs the owner's authorization. `proof.py probe` can check a deployment only if that deployment trusts the test-only values of one proof run. `proof.py env` generates them (`proof.json`, next to the generated key pair), and `run.sh` deletes them when it exits:

- session tokens signed with that run's RSA key, for the issuer `https://proof-dec-001.clerk.invalid` and the authorized party in `proof.json`'s `azp`, with Clerk's session category in their `cat` header, as the API requires (AUTH-01).
- the job route called with that run's `CRON_SECRET`.
- Stripe webhooks signed with its `STRIPE_WEBHOOK_SECRET`. <!-- pack:stripe -->

A preview with its own Clerk instance and secrets therefore fails `auth_rejections`, `cron_job_route`, and `concurrent_isolation` while it works correctly.
It fails `stripe_webhook_raw_body` too. <!-- pack:stripe -->
Such failures say nothing about the platform. To probe a preview, once the owner has authorized it:

1. Generate a key set by hand, in a directory outside the repository: `uv run --project apps/api --frozen python proofs/dec-001/proof.py env --out <dir>/proof.env --keys <dir>/keys --port 3910 --database-url postgresql://unused@127.0.0.1:1/unused`. The port only names the authorized party, and the database URL is not used: the preview keeps its own `DATABASE_URL`.
2. Deploy the preview from a dedicated proof branch. Set these values as Preview variables scoped to that branch only (Vercel lets a Preview variable apply to a single Git branch), never to all previews or to Production:
   - `CLERK_JWT_KEY`: the contents of `<dir>/keys/jwt-public.pem`, pasted as they are, on several lines (`proof.env` holds it on one line with `\n` escapes, which both apps accept too);
   - `NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY` (the API derives the token issuer from it), `CLERK_AUTHORIZED_PARTIES`, and `CRON_SECRET`: the values in `<dir>/proof.env`.
   - `STRIPE_WEBHOOK_SECRET`: the value in `<dir>/proof.env`. <!-- pack:stripe -->

   The API and the web build refuse a preview that lacks the next three items (the web build reads the origin variables when it is built, so set them before you deploy, and deploy again after changing either):
   - `APP_BASE_URL`: the origin the preview is opened at, for example the proof branch's stable branch URL. It is required on every preview.
   - The value of `CLERK_AUTHORIZED_PARTIES` above must list the proof's `azp` (the value in `proof.env`) **and** the origin of `APP_BASE_URL`, unless that origin is the deployment's own URL or its branch URL: on a preview deployment of a preview application (`APP_ENV=preview` and `VERCEL_ENV=preview`), `https://$VERCEL_URL` and `https://$VERCEL_BRANCH_URL` are added to the list automatically. Without the origin of `APP_BASE_URL` in the effective list, the API stops with "CLERK_AUTHORIZED_PARTIES must list the origin of APP_BASE_URL".
   - Every integration mode (each `*_MODE` variable of `.env.example`) and `APP_ENV=preview` come from the project's Preview variables; a preview without them does not start. `mock` and `disabled` are valid there.

   The rest of `proof.env` is for the local run only. While these values are set, that preview trusts only the proof's tokens and secrets: sign-in does not work on it.
   Genuine Stripe sandbox deliveries fail their signature check (`400 WEBHOOK_SIGNATURE_INVALID`), which is not the raw-body failure the proof rules out. <!-- pack:stripe -->
   Verify sign-in on a preview that has the sandbox values instead, or after removing the proof values.
   Verify genuine deliveries and retries the same way: the sandbox values include the Stripe endpoint's own signing secret. <!-- pack:stripe -->
   Afterwards, remove the variables and delete `<dir>`.
3. Run the probe from the repository root. The preview's database must be non-production with synthetic data only, because the probe creates users, projects, and other rows. The first line keeps the database's password off the command line:

   ```bash
   read -rs PGPASSWORD && export PGPASSWORD
   uv run --project apps/api --frozen python proofs/dec-001/proof.py probe --base-url https://<preview-host> \
     --label preview --web --proof-json <dir>/keys/proof.json --results <dir>/results \
     --admin-url postgresql://<user>@<direct-host>:5432/postgres --database <database> --max-db-clients <bound>
   ```

   `--admin-url` is required and must be a direct, not pooled, connection: `connection_bound` counts the client connections of `--database` through it during the concurrent burst, not counting the probe's own.
   The ledger check reads `app.billing_events` through it too, and replaces everything after the URL's last `/` with `--database`: put connection options such as `PGSSLMODE` in the environment, not in the URL. <!-- pack:stripe -->
   Leave out `--web` unless the preview serves the web app on the same host.

   **`connection_bound` is only indicative on a hosted database.** The bound was written for one local instance, the only client of its database. On a hosted or pooled database, every other client of `--database` counts too: other function instances, a pooler's server connections, and the provider's own services (on Supabase, they use the `postgres` database). There the check, and with it the probe's exit status, can fail on a deployment that works correctly. A `connection_bound` failure is then not a platform failure: record the observed count together with the bound you passed.

If the preview is behind Vercel Deployment Protection, export `VERCEL_AUTOMATION_BYPASS_SECRET` (the project's Protection Bypass for Automation secret, created with the owner's approval) first: every probe request then carries the `x-vercel-protection-bypass` header. The value is never printed or written to the results. Without it, a protected preview answers `/api/v1/health` with `401`, and the probe stops with a message naming Deployment Protection rather than reporting failed checks.
