# Contributing

<!-- template-only:start -->
Thanks for helping improve the template. Before changing behavior, read the engineering specification in [`dev-docs/engineering-implementation-plan.md`](dev-docs/engineering-implementation-plan.md). It is the source of truth for requirements, open decisions, and quality gates.
<!-- template-only:end -->

Requirement and decision IDs in code and tests (for example `ENV-02`) refer to the [engineering specification](dev-docs/engineering-implementation-plan.md); a project made from the template keeps it as inherited reference.

## Setup

Follow the [README quick start](README.md#quick-start). The full automated test suite runs without any external accounts:

```bash
pnpm bootstrap
pnpm hooks:install
pnpm db:up
pnpm verify
```

`pnpm hooks:install` is optional, once per clone: it scans staged changes for secrets before each commit. `pnpm db:up` starts the local PostgreSQL that the API tests fail without. While iterating, `pnpm verify:quick` is enough.

`pnpm verify` runs the checks of CI's api, web and secrets jobs, and ends in a table of what ran. A step that could not run (gitleaks not installed, no secret scanner for the self-test, no earlier contract to compare with, `--offline`, `--no-db`) shows as SKIPPED with the reason. `pnpm verify` also stops at a file git neither tracks nor ignores, because its generator check copies the tracked files: run `git add -A` after you create files. `pnpm verify:sandbox` runs the provider checks, needs your own sandbox keys, and creates objects in those accounts (a Clerk test user among them).
Its Stripe suite creates Stripe sandbox customers. <!-- pack:stripe -->

The API tests run in parallel (pytest-xdist, at most 4 workers, a database each) through `pnpm test:api` and `pnpm verify`. `PYTEST_XDIST_AUTO_NUM_WORKERS=2` lowers the count on a busy machine, `cd apps/api && uv run pytest -n 0 --require-db` runs them serially, and `uv run pytest <file>` on its own stays serial. A test that changes server-wide state (roles, settings) names what it creates uniquely, because other workers share the server.

## Ground rules

- **Small, focused changes.** Each pull request should be reviewable on its own and include tests.
- **Server-side authorization first.** Every new endpoint must:
  - depend on authentication;
  - declare what authorizes it (`dependencies=[requires(...)]`) and call the domain authorization policy in the use case;
  - declare its errors on its router (`responses=errors(...)`);
  - be covered by negative tests: cross-user, cross-tenant, and role.

  The route-manifest test fails if an endpoint is unprotected or does not meet its declaration in a context resolved for its path (TEN-02), startup refuses a declared permission that no module registers, and the API tests fail when a response differs from the OpenAPI document or, in a full run, when a status the document declares is answered by no test.
- **The server decides what the UI offers.** A list endpoint returns `can`, one boolean per action the UI shows. The web app never reads a Clerk role (`apps/web/src/no-client-roles.test.ts` fails if it does). A new page requires sign-in until it is listed in `apps/web/src/lib/page-access.ts`.
- **Respect module and layer boundaries.** The API is a modular monolith (ADR-0003): feature modules in `app/modules/` on a shared kernel in `app/kernel/`. Inside a module, `module.py` wires `routes.py` and `adapters.py` to `service.py`, which depends on `ports.py` and `domain.py`; the domain is framework-free. A module reaches another module only through its `api.py`, and the kernel never imports a module. Add a module with `pnpm new:module`. [docs/architecture.md](docs/architecture.md#module-anatomy) has the full rules; CI enforces them with `lint-imports` and the architecture tests. The web app holds no business logic, secrets, or direct database or provider access.
- **Contracts.** If you change API schemas, run `pnpm contracts` and commit the regenerated files, then `pnpm contracts:compat`: a change that breaks a client of the previous document raises `API_VERSION` in `apps/api/app/kernel/http/app.py` ([docs/architecture.md](docs/architecture.md#api-conventions)).
- **Migrations** are additive and immutable once merged, and linted by `pnpm api:lint` (squawk). Destructive changes need an expand → contract plan and explicit maintainer approval. Keep every new database object in schema `app`.
- **Never weaken tests or checks** to make CI pass, and never bypass a hook. Never commit secrets, real personal data, or production identifiers. Tests use synthetic data only.
- **Be honest about verification.** Label evidence as mocked, local, sandbox, or live, and write NOT RUN for a check that exists and was not run.
- **New infrastructure, providers, or architectural changes** need maintainer approval before implementation<!-- template-only:start -->, and an entry in the open decisions register<!-- template-only:end -->. Record the outcome as an ADR.

## Checks

Your pull request must pass the CI jobs. `pnpm verify` runs the first three on your machine; each of the others has a command of its own. The CodeQL workflow (`.github/workflows/codeql.yml`) runs on GitHub only.
In the template itself, the web job also runs `pnpm test:recipe`, the worked example of the recipes, and `pnpm test:demo`, every page opened signed in ([the demo](tools/demo/README.md)). `pnpm verify` runs neither. <!-- pack:template -->

- **API:** lint and format, import boundaries, migration lint, strict type checking, the tests with a database, and the dependency audit.
- **Web:** lint and format, strict type checking, unit tests, contract drift, contract compatibility with the base (a breaking change raises `info.version`), script tests, template initialization, placeholders, documentation links, the module generator check, the account-free build with its bundle secret scan, the dependency audit, the license check, and the account-free browser tests.
- **Secret scan:** the scanner's self-test, then gitleaks over the history.
- **Deployment configuration:** `vercel build` of the root `vercel.json` with no deployment (`pnpm test:vercel-build`).
- **Supabase image:** the migrations and database tests on Supabase's Postgres image (`pnpm test:supabase`, needs Docker).
- **Containers:** both images built, and the stack run from them (`pnpm test:docker`, needs Docker and the network). <!-- pack:docker -->
- **Selections:** every gate on a copy of the template trimmed to a selection of packs, one selection a job (`pnpm test:compose --selection <preset>`). <!-- pack:template -->

## Commit messages

Use concise, imperative summaries (for example, `fix(api): reject expired webhook signatures`). Reference requirement IDs or decision IDs where relevant.

## License

By contributing, you agree that your contributions are licensed under the [Apache License 2.0](LICENSE).
