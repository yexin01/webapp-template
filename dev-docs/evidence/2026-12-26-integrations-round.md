# Evidence: The Integrations Round (2026-12-26)

| Field | Value |
|---|---|
| Scope | *(the orchestrator fills this table after the final runs)* |
| Why | The owner asked on 2026-12-25 for every integration and function a web app should offer, and for a repository agents can take from ([ADR-0010](../adr/0010-integrations-round.md), DEC-018) |
| Method | |
| Environment | |
| Integration mode | `mocked` and `local`. **Nothing is `sandbox` or `live`: no provider was called** |
| Remote actions | |

## Labels

- `mocked`: a test double or a stub stands in for the provider. It proves behavior against our model of the provider, never connectivity.
- `local`: a command run on one machine against local services. It is not `sandbox`.
- `NOT RUN`: a test or command exists and was not run. `NOT VERIFIED`: no sufficient evidence exists. Neither is PASS.

## The baseline

`pnpm verify:quick` on `b707dea9` (`main`), before any lane started, on the machine of the lanes (Linux 6.18, 4 CPUs, 15 GB; Node 22.24.0, pnpm 10.34.9, uv 0.11.32, Python 3.12.13, Docker 29.10.2; PostgreSQL 17 with pgvector 0.8.7 from `pnpm db:up`): **PASS**, 11 steps in 7m02s (`local`). API: 10,785 passed, 9 skipped (the Stripe sandbox suite, which needs keys). Web: 3,023 passed in 102 files.

## The lanes

Each lane records the commands it ran on its own branch, with their last lines. The runs on the merged tree are under [The final runs](#the-final-runs).

### The `api-keys` pack

*(The `keys` lane fills this section.)*

### The `audit` pack

*(The `audit` lane fills this section.)*

### The `flags` pack

*(The `flags` lane fills this section.)*

### The `backoffice` pack

*(The `backoffice` lane fills this section.)*

### The `site` pack

On branch `lane/site`, on the machine of the lanes. `local`; where a browser or a component test stands in front of the app, the providers are `mocked`. No provider takes part in the pack.

| Command | On commit | Result |
|---|---|---|
| `pnpm build:check` | `964a853` | passed; 22 of 22 static pages generated, `/robots.txt`, `/sitemap.xml`, `/manifest.webmanifest`, `/opengraph-image.png`, `/terms` and `/privacy` among the prerendered |
| `playwright test site.spec.ts` (desktop and mobile) | `313bf97` | `14 passed (14.9s)`, on the Chromium build below. The spec changed in `b985b19`: that version is `NOT RUN` |
| `pnpm verify --skip e2e --keep-going` | `c751885` | **FAIL**, 3 steps (`web-tests`, `init-template`, `new-module`) in 35m42s; `e2e` and the secret scan (no `gitleaks`) `SKIPPED`. Causes: no accessibility scan counted the pack's feature folder; a test of the pack held the product's name; `test:init-template` wrote the site's text before it read the run's timestamps. Repaired in `b985b19` |
| `vitest run src/features/site src/app/public-pages.test.tsx src/a11y-states.test.tsx` | `b985b19` | `7 passed` files, `202 passed` tests; the same with the site's text written and one home page section deleted, then restored |
| `node --test` of `site-template`, `site-placeholders`, `packs`, `check-packs`, `compose`, `quick-start`, `show-pack`, `adopter-agents` | `b985b19` | `207` passed, `0` failed, `0` skipped |
| `pytest -n 0 tests/unit/test_feature_guides.py` | `b985b19` | `83 passed` |
| `pnpm check:packs`, `node scripts/check-doc-links.mjs` | `b985b19` | `footprint clean (1108 files, 3071 markers)`; every link resolves |
| Prettier and ESLint on the lane's web files; `tsc` on them alone (a temporary config with them and `vitest.setup.ts`) | `b985b19` | clean, clean, exit 0. A whole-tree ESLint and `tsc` of this commit: `NOT RUN` |

The full gates:

- `pnpm verify`: `NOT RUN` on the lane's own tree; run on the merged tree, see [The final runs](#the-final-runs). Its one run here, on an earlier commit, is in the table.
- `pnpm verify --only e2e`: `NOT RUN` on the lane's own tree; run on the merged tree, see The final runs.
- `pnpm test:compose --selection no-site`: `NOT RUN` on the lane's own tree; run on the merged tree, see The final runs.
- `pnpm test:init-template` since its repair: `NOT RUN` on the lane's own tree; run on the merged tree, see The final runs.

**The browser used.** Playwright 1.64.1 pins Chromium build 1248. The machine has 1243, and the session's network refuses `cdn.playwright.dev`. The browser tests ran on 1243, named to Playwright by symlinks outside the repository (`PLAYWRIGHT_BROWSERS_PATH`). Nothing was downloaded, and this is no evidence for 1248.

**Each check fails without its code** (planted, seen to fail, restored): the root layout without the pack's metadata; a new signed-in page, and a nested layout, that ask to be indexed; a legal page without `indexedPage`; `next.config.ts` without the public origin; a sitemap that keeps the sign-in flows; the home page without its sections; `check-placeholders` as at `b54ebf5`; a fragment left on the home page outside the markers; a real sentence in a legal page of the template.

**Without the pack.** Every web file and `.env.example` that carries the pack's marker is, with the marked lines taken out and formatted, byte for byte what it is at `b54ebf5`, the home page included. Of the other such files, `README.md` and `llms.txt` keep the pack's catalogue line (they go with the template), `check-placeholders.mjs` differs in one line (`process.exit(1)` is now `process.exitCode = 1`), and `test-init-template.mjs` has one check in a later place.

`NOT RUN`: a search engine or a link preview service reading the pages (it needs a deployment).

### The `connectors` pack

*(The `connectors` lane fills this section.)*

### The `docker` pack

*(The `docker` lane fills this section.)*

### The catalogue, `pack:take` and the toolkit's MCP server

*(The `agent-kit` lane fills this section.)*

### Skills, entry files and a dev container

*(The `agent-entry` lane fills this section.)*

### The dependency refresh

*(The `deps` lane fills this section.)*

### Optimizations that a measurement justified

*(The `perf` lane fills this section.)*

## The reviews

*(The orchestrator fills this section: what each adversarial review read, found and repaired.)*

## The final runs

*(The orchestrator fills this section.)*

## What was not run

*(The orchestrator fills this section.)*
