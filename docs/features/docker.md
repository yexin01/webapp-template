# Containers: run the app without Vercel

Images for the API and the web app, and a compose file that runs the whole app on one host with Docker: the database, the migrations, the API, the web app and the scheduled jobs. The pack is `docker` (aliases `self-host`, `container`). It has no API module, provider or mode: Vercel stays the deployment the template is built around, and this is a second way to run the same code.

Requirements: HOST-01 to HOST-08 ([specification §10.24](../../dev-docs/engineering-implementation-plan.md)). Verified `local` only, on a Mac (arm64) and on GitHub's runners (x86-64): no hosting platform was tried.

## What it does

- **Two images**, built from the repository: the API (Python 3.12, a bundle like Vercel's: no checkout, no `.env`) and the web app (`next build`, then `next start`). Each base image is pinned by digest, each runs as a numbered user that is not root, each has a health check.
- **A compose file** (`docker/compose.yaml`) that starts PostgreSQL 17 with pgvector, applies the migrations and lets the API's login in as a step that ends, then starts the API, the web app and the jobs.
- **One published port**, the web app's, on `127.0.0.1` unless you say otherwise. The API, the web app and the jobs share one network namespace, so the web app reaches the API at `http://127.0.0.1:8000` as on a development machine; the database is on a private network with no published port.
- **The crons of `vercel.json`**, on the same schedule, by calling each job's route with `CRON_SECRET`.
- **No default secret**: the stack does not start until you set them.

## Use it

### Settings

Copy the settings file, once: a second copy would overwrite what you set.

```bash
cp docker/.env.example docker/.env
```

Then set in `docker/.env`, which git ignores:

| Variable | What it is |
|---|---|
| `APP_ENV` | `preview` or `production`. A container is a deployment: `local` and `test` are refused. `production` needs `https` in `APP_BASE_URL`, and the modes `live` rather than `sandbox` or `mock` |
| `APP_BASE_URL` | The address browsers use. `http://localhost:3000` while you try it on this machine |
| `WEB_BIND`, `WEB_PORT` | Where the web app is published: `127.0.0.1` and `3000` |
| `POSTGRES_PASSWORD`, `API_DB_PASSWORD`, `CRON_SECRET` | Secrets you make: `openssl rand -hex 32` for each. `POSTGRES_PASSWORD` is set when the database is first made; changing it later does not change it in the database |
| `NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY`, `CLERK_SECRET_KEY` | From the Clerk Dashboard: a development instance with `APP_ENV=preview`, a production instance with `production` |
| the `*_MODE` variables | One for each integration the app keeps, as on any deployment (ENV-03): [deployment.md](../deployment.md#containers) |
| `DIAGNOSTICS_OPERATOR_IDS` | Optional: your Clerk user ID, to use `/integrations` and the operators' pages. A container is a deployment, so nobody is an operator until you list one (in `production` also set `DIAGNOSTICS_ENABLED=true`) |
| `COMPOSE_PROJECT_NAME` | Optional: the stack's name. Set it for a second copy on one host (below) |

Every other variable of the root `.env.example` may be added to `docker/.env`, and reaches the API. The web app's variables that are fixed at build time are build arguments ([deployment.md](../deployment.md#containers)): after changing one, build again.

`robots.txt`, `sitemap.xml`, the canonical addresses and the link card are written into the web image from `APP_ENV` and `APP_BASE_URL`, and only a `production` build lets search engines index: build again after changing either. <!-- pack:seo -->

Start it:

```bash
docker compose -f docker/compose.yaml up --build --wait
```

Open `http://localhost:3000`, and `http://localhost:3000/integrations` once your user ID is in `DIAGNOSTICS_OPERATOR_IDS`. Stop it with `docker compose -f docker/compose.yaml down`; `down -v` also deletes the database.

**Update** to a new version with the same command, after `git pull`: it builds, applies the migrations and replaces the containers. It replaces the changed containers before the migrations run, so the API, and the web app when its image changed, are down while they do. Should one fail, the API stays down until you fix it, or check out the previous commit and run the command again: migrations are backward compatible, so the old code runs on the newer schema.

A restart and an update let what runs end: the API has 90 seconds (`stop_grace_period`) to finish its requests and a job, which stops starting new work after 60. A job that is cut off keeps its lease for 15 minutes.

**Two copies on one host** (a staging stack beside production, say): the stack's name comes from `name:` in `docker/compose.yaml`, not from the folder, so a second copy started as above takes over the first one's containers **and database**. Give it a name of its own before its first start, `COMPOSE_PROJECT_NAME=<name>` in its `docker/.env` (or `-p <name>` on every command), and its own `WEB_PORT`.

Behind a company proxy, or with a certificate authority of your own, the build takes the usual `HTTP_PROXY`, `HTTPS_PROXY` and `NO_PROXY` variables, and the bundle named by `DOCKER_BUILD_CA_FILE`. The bundle is a build secret: no layer of an image holds it. Keep it in the project's folder, where git ignores every `*.pem` and no build copies one: Buildx 0.38 and later refuse a secret from outside it (`additional privileges requested`).

```bash
DOCKER_BUILD_CA_FILE="$PWD/company-ca.pem" docker compose -f docker/compose.yaml up --build --wait
```

To a build, `127.0.0.1` is the build's own. A proxy on this machine's loopback is `host.docker.internal` with Docker Desktop. On Linux let it listen on an address that containers reach; with Buildx before 0.38, `DOCKER_BUILD_NETWORK=host` reaches the loopback too, and later versions refuse that.

### Over HTTP

The API is reached through the web app, at the same origin: `GET /api/v1/health` (the process is up), `GET /api/v1/ready` (the database answers too), and every route of the OpenAPI document. A provider's webhook goes to `/api/v1/webhooks/<provider>` of your address, and the web app passes its bytes through unchanged.

The API's command line runs in the `api` container: `docker compose -f docker/compose.yaml exec api python -m app.cli check-config` checks the settings. A command that asks for `--allow-remote` on a hosted database asks for it here too, because the database is reached by its service name.

The job routes are there too, guarded by `CRON_SECRET` as on Vercel. To run a job now:

```bash
docker compose -f docker/compose.yaml exec jobs python /srv/scheduler.py --once drain-outbox
```

To see the schedule the scheduler runs:

```bash
docker compose -f docker/compose.yaml exec jobs python /srv/scheduler.py --list
```

The database, with psql:

```bash
docker compose -f docker/compose.yaml exec postgres psql -U postgres -d app
```

### From another module

A module does nothing for this pack. Its job runs here when its cron is in `vercel.json`, which the job registry's test already requires (`apps/api/tests/integration/test_outbox_jobs.py`). Its migrations are applied by the next start. A variable it adds reaches the API from `docker/.env`; one the web app reads at build time also needs an `ARG` and an `ENV` in `docker/web/Dockerfile` and a build argument in `docker/compose.yaml`. A mode it adds, and any setting that `.env.example` says a deployment needs, needs a way into the containers: a mode gets a line in `docker/.env.example`. `apps/api/tests/unit/test_docker_stack.py` checks all of it, and starts the API's settings loader on the stack's own files, without Docker.

### In the UI

Nothing: the app is the same.

### In front of it: TLS

The stack speaks plain HTTP on the loopback address. In production put a TLS proxy (nginx, Caddy, a load balancer) on the same host in front of `WEB_PORT`, forwarding everything to it, and set `APP_BASE_URL` to the public `https` address and `APP_ENV=production`. The web app sends `Strict-Transport-Security` already. The API reads no forwarded header for any decision, so the proxy needs no special setting. Do not publish the database or the API port.

## Take it elsewhere

The pack's files are not under `apps/`, so this list is short: `docker/`, `scripts/test-docker.mjs`, `scripts/lib/docker-stack.mjs` and its test, the dependency group `container` of `apps/api/pyproject.toml` (`uvicorn[standard]`, the server Vercel brings itself), the `test:docker` script and the CI job. Its tests, `test_docker_scheduler.py` and `test_docker_stack.py`, read those files where they are in this repository, so they stay with it. In a clone of the template, `pnpm --silent pack:show docker` prints the whole pack. <!-- pack:template -->

```take
```

Another application needs what the stack expects of it:

| What the stack expects | Where it is here | In another app |
|---|---|---|
| Liveness and readiness routes | `GET /api/v1/health`, `GET /api/v1/ready` (`kernel/http/routes.py`) | Add them, or change the health checks |
| Job routes that answer 200, and refuse with their status | `GET /api/v1/jobs/{name}` with `Authorization: Bearer <CRON_SECRET>`; a job that is running or ran a moment ago is a `DomainError` (409, 429) | Answer refusals as [the template does around every feature](README.md#what-the-template-does-around-every-feature); the scheduler reads only the status |
| Migrations as a command that ends | `python -m app.cli migrate` and `api-login` | Your own command in the `migrate` service |
| A web app that reaches its API through its own server | `next.config.ts` rewrites `/api/v1` to `API_ORIGIN` | Or give the browser one address with your proxy |
| A schedule in `vercel.json` | `crons` | Or another file with the same shape, given with `--crons` |

## How it works

- **The images.** `docker/api/Dockerfile` builds two: `api`, laid out as a deployed bundle (`/srv/index.py`, `/srv/app`), and `migrate`, laid out as a checkout (`apps/api`, `supabase/migrations`, the file that marks the root), with the same dependencies, installed from `uv.lock` by a `uv` whose wheel is pinned by hash. `docker/web/Dockerfile` installs from `pnpm-lock.yaml` with a `pnpm` whose tarball is pinned by hash, builds with `next build`, runs the bundle secret scan of the Vercel build, and copies the production dependencies, `.next`, `next.config.ts` and `src` into the image. Each build context lets in only what is listed (`Dockerfile.dockerignore`), so no `.env` file reaches a build.
- **The network.** The `app` service holds a network namespace and publishes the web port; it only sleeps. The API, the web app and the jobs join its namespace: the API listens on its loopback address alone, which the web app and the scheduler reach and nothing else does. The web app keeps the development default `API_ORIGIN`, so no rule of its configuration changes.
- **The database.** The `migrate` step joins the database's namespace and connects on `127.0.0.1`, the way the migration commands require of a database that is not named with `--allow-remote`. The API connects as `app_login`, which row-level security cannot be skipped by (DB-06), with its password in `PGPASSWORD`.
- **The jobs.** `docker/api/scheduler.py`, standard library only, reads the crons of `vercel.json` (the image holds it: there is no other copy) and, at each minute in UTC, calls the due routes on threads of their own. A minute that passed while it was not running is not run later. A clock set back by more than five minutes is followed, and the minutes it repeats run again, so a job may run twice; a smaller correction repeats none.
- **Health and recovery.** A container that loses its network, which happens when the `app` service restarts on its own, has no route left; its health check ends its process then, and the restart policy brings it back into the new namespace.

## Edge cases handled

| Case | Test |
|---|---|
| A secret missing stops the start | `test_the_stack_refuses_to_start_without_its_secrets` (`unit/test_docker_stack.py`); `pnpm test:docker` |
| `APP_ENV` unset, `local` or `test` | `pnpm test:docker` (both images) |
| `CRON_SECRET` shorter than the API accepts, or with spaces | `test_it_refuses_to_run_without_a_secret_the_api_would_accept`, `test_the_secrets_minimum_is_the_apis` (`unit/test_docker_scheduler.py`) |
| A job route answers with a redirect | `test_a_redirect_is_not_followed_so_the_secret_goes_nowhere_else` |
| A proxy in the scheduler's environment | `test_the_environments_proxy_is_not_used` |
| The machine slept across a job's minute | `test_a_minute_that_passed_while_asleep_is_not_run_later` |
| The clock is set back, a long way or a little | `test_a_clock_set_back_is_followed_instead_of_waited_for`, `test_a_small_correction_of_the_clock_repeats_no_job` |
| A job that is running or ran a moment ago | `test_a_job_that_does_not_answer_200_did_not_run` |
| A schedule the scheduler cannot read | `test_a_schedule_that_cannot_be_read_stops_the_start`, `test_every_cron_of_vercel_json_is_scheduled_as_written` |
| The API container gets the owner's password from `docker/.env` | `test_the_api_never_gets_the_database_owners_password` |
| The database or the API reachable from outside | `test_only_the_web_port_is_published_on_the_loopback_address_by_default`; `pnpm test:docker` |
| A setting that a deployment needs and the stack's files leave out | `test_the_api_starts_with_the_stacks_settings_file`, `test_the_api_starts_in_production_with_every_integration_off`, `test_every_setting_a_deployment_needs_reaches_the_container_that_reads_it` |
| A job that runs while the API is stopped | `test_a_stop_lets_a_running_job_end`; `pnpm test:docker` |
| A secret, a certificate, a proxy address or an `.env` file in an image | `pnpm test:docker`; its search: `scripts/tests/docker-stack.test.mjs` |
| Buildx refuses to read a file outside the project | `test_a_build_reads_no_file_outside_the_project_unless_told_to`; `pnpm test:docker` |
| A provider's webhook through the web app, body unchanged | `pnpm test:docker` |
| A restart of the whole stack, of the API, or of the service that holds the network | `pnpm test:docker`, `test_a_restart_of_the_stack_restarts_each_service_after_the_one_it_joins` |
| A build argument or a mode that the stack's files forget | `test_the_web_build_takes_every_setting_it_bakes_in_and_no_secret`, `test_the_stacks_settings_file_names_every_integration_mode` |
| Versions that drift from the rest of the repository | `test_the_api_image_runs_the_python_that_ci_runs` and its neighbours |

`pnpm test:docker` needs Docker with Compose, git, tar, Node and the network; it takes a few minutes and runs on a copy of the tracked files, so run `git add -A` first. It publishes on a free port from 4700 to 4799 (`DOCKER_TEST_PORT` picks one) and removes its containers, volumes, networks and images when it ends. Without Docker it says `SKIPPED` and exits 2.

It runs the stack with every integration that has one in its account-free mode, signs in with a session key of its own (`CLERK_JWT_KEY`), uses the app's features over HTTP, runs every job once and restarts the API while a job runs. It calls no provider: inside the stack `api.clerk.com` resolves to the loopback address, so an API key is made and a forged one refused, but no key is used.

## Extend it

- **Another service** (a proxy, a worker): add it to `docker/compose.yaml`, read-only with no capability, as the others; `test_docker_stack.py` holds the file to that.
- **A job on another schedule**: change `vercel.json`; a build copies it into the API image.
- **More API processes**: set `WEB_CONCURRENCY` in `docker/.env` (uvicorn reads it). Each process opens its own database pools: keep their sum below the database's `max_connections` ([operations.md](../operations.md)).
- **A managed database** instead of the `postgres` service: remove it and `migrate`'s network mode, give `migrate` a `MIGRATION_DATABASE_URL` and the API a `DATABASE_URL` for the `app_login` role, with TLS (`sslmode=verify-full`), and run the migrations with `--allow-remote` when you mean to.
- **A hosting platform** that runs containers: run the API and the web app where one network namespace holds both (a pod, a task) and route `/api/v1/*` to the API; or give the web app an `https` `API_ORIGIN` of the API and build it again. Run the migrations once before each release, and the jobs as the platform's scheduler or with this one.
- **Another architecture**: the pinned images and wheels exist for x86-64 and arm64; `docker compose build` builds for the host's.

## Limits and cost

- One host, one instance of each service, no replicas and no automatic certificates.
- The web image is about 1.2 GB and the API's about 370 MB: the web image holds the production dependencies of the app, Next.js's compiler among them.
- An image holds its pinned base and its locked packages until it is built again: nothing rebuilds it when a base image has a security fix. Dependabot proposes new versions of the bases and packages.
- The database connection stays on a private Docker network, unencrypted. Back up the `database` volume yourself ([operations.md](../operations.md)).
- `FILES_MODE=mock`, a mode for trying the app, keeps files in the API container's `/tmp`, which is memory: a restart of the API loses them while their records stay. Keep files with `sandbox` or `live` and a store. <!-- pack:files -->
- Whoever can use Docker on the host can read every secret of the containers.
- The images hold other people's software under their own licences, which apply to an image you hand to others: among them, under the GNU Lesser General Public License, the PostgreSQL driver psycopg in the API's image and the image library libvips in the web app's.
- The web image also holds the Sentry CLI, a tool of the build that is source-available, not open source (FSL-1.1-Apache-2.0: no competing use). <!-- pack:sentry -->

## What it does not do

No Kubernetes manifests, no cloud platform recipe, no TLS, no backups, no monitoring of its own, and no image published to a registry. Nothing about the Vercel deployment changes.

## Evidence

`local`, on a Mac (arm64) and on GitHub's runners (x86-64): `pnpm test:docker` and the unit tests above ([record](../../dev-docs/evidence/2026-12-26-joined-app-reviews.md#after-the-push)). <!-- pack:template -->
No hosting platform, TLS proxy or real Clerk instance was tried (`NOT VERIFIED`).
