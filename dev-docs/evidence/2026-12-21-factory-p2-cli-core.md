# Evidence: The Factory's CLI Core, Phase P2 (2026-12-21)

| Field | Value |
|---|---|
| Scope | Phase P2 of [the factory roadmap](../01-plans/2026-12-21-factory-roadmap.md): the `factory` command line's core in `tools/factory/`, wired into `pnpm verify`, template-only in adopters' copies. This record also covers the specification's new §24 and the rows of §21 that follow it, [ADR-0008](../adr/0008-factory.md), and the small edits to the guides, AGENTS.md and the plans that fit the factory into the repository. It also covers the fixes of the final review of P2's branch, in code and in those documents ([The final review's fixes](#the-final-reviews-fixes)). The plugin, the workflows, the conductor and the fence belong to later phases and are not here |
| Requirement IDs | FAC-01 to FAC-24 ([§24](../engineering-implementation-plan.md#24-developer-system-factory)); the status after P2 is the last table of [§21](../engineering-implementation-plan.md#developer-system-factory); SEC-12 (the code-owner path) |
| Status | Per §21: four requirements PASS (local), six PARTIAL, fourteen NOT VERIFIED. The checks of this record are under [Results](#results) |
| Date | 2026-12-21 |
| Commit | Two trees. **P2's tree:** the branch `factory` at `ea9e675`, the last commit of P2's code, with Task 11's documentation on it; the runs under [Results](#results) were made there. Documentation commits followed it: `1b21140` (this record, §24, §21, ADR-0008), `4aa6792` (AGENTS.md, README.md, `docs/setup.md`, `tools/factory/README.md`), `29b93ed` and `9063d3c` (ADR-0008 and this record); `git diff --stat ea9e675 9063d3c` lists nine Markdown files and no code (`local`). **The final tree:** the branch `factory` at the commit that adds this revision of the record, on top of the final review's code commits `cd16b3c` (the fixes) and `0985105` (comments only). What ran on it, under [The final review's fixes](#the-final-reviews-fixes): `pnpm test:factory` on macOS, the factory's tests on Linux under Node 24 and Node 22.12, five loops of three test files on one CPU, `pnpm verify --no-db --skip api-tests` (the API tests left out, so that the owner's database server is not used), and `pnpm check:links` and `pnpm check:placeholders` after the last edit of this record; the mutation checks of the new guards ran on the code of `cd16b3c`, which differs from the final tree's only in comments |
| Integration mode | `local`. One machine, temporary git repositories and data directories, the local Docker database, no Claude Code session, no provider account and no remote. Nothing was pushed |
| Remote actions | None. Nothing was pushed, published or deployed, and no remote repository or provider account was contacted. Reads only: the package registries (`pnpm bootstrap`, and the dependency audits of `pnpm verify`), the Debian package mirrors for `git` and `procps` in the Linux containers, and Docker Hub for the images `node:24-slim` (pulled by earlier tasks of P2) and `node:22.12-slim` (pulled by the final review's fixes) |
| Environment | See [Environment](#environment) |
| Commands | In each section below, as run |
| Artifact location | This record. The command output that is not pasted is not kept |
| Limitations | See [Not run](#not-run). P2's runs used Node 25 (macOS) and Node 24 (a Linux container); the final tree's factory tests also ran on Node 22.12, the engines floor, in a Linux container. No Claude Code behavior was exercised |

## Open security finding (found by a review, not fixed in P2)

Every agent worktree can write the shared clone's `.git/config` and hooks, and the CLI's own git calls obey them.

- **What was found.** A re-review of the stage runs (Task 9) set `remote.owner.uploadpack` in the clone's configuration, and it ran an arbitrary command during the CLI's own `git fetch`, in the CLI's environment, outside any agent's fence. `core.fsmonitor`, `core.hooksPath` (or a file in `.git/hooks`) and `url.*.insteadOf` act the same way. A security review of the final review's fixes found the same during the CLI's own `git status`, the read that judges a check's worktree: a clean or process filter (`filter.*`, assigned in `.gitattributes` or `info/attributes`) runs its command there, reproduced in scratch (`local`, [below](#the-security-reviews-four-routes)).
- **Label.** Found by a review, reproduced in scratch (`local`). Not fixed in P2: nothing here changes how the CLI's git reads the clone's local configuration, except for the output of the reads it parses (the configuration of the user and the repository does not change it), for replace refs and grafts, and for the reads that judge a check's worktree, which pin git's change detection (EC-40).
- **What closes it.** P1's spike S2's fence must keep agents from writing the clone's `.git/config`, `.git/hooks` and `.git/info/`, the data directory's files that only the CLI writes (the configuration files, `state.json`, `args.json` and the check records; agents write `<runDir>/returned.json` only) and `~/.claude/plugins/`, or agents get clones of their own (P4). S2's plan denies and probes each of these ([P1, Task 3](../01-plans/2026-12-21-factory-p1-spikes.md#task-3-s2b-the-fence)). No unattended run that does product work comes before that.
- **Where the CLI runs.** S2 also decides where the CLI runs and what confines the commands it runs in a worktree. Inside the sandbox, the deny rules above stop the `factory check` and `factory record` that an agent runs; outside it, setup, `services.up` and the checks are `sh -c` of files the branch holds, run with the CLI's rights, and `services.up` drives Docker. The configuration's integrity covers only the commands' text. The options are in [ADR-0008](../adr/0008-factory.md#the-security-finding-of-p2-and-how-it-was-closed).
- **A known gap of the same class.** The clone's `factory/next` is made from, and read as a base through, refs that any worktree can write.
  - `factory init` makes the branch from the clone's remote-tracking ref `refs/remotes/owner/<main>`, which a fetch redirected by `url.<decoy>.insteadOf` sets from another repository. The clone's main is brought to the owner's commit, and `factory/next` is not made at that commit. A reviewer reproduced it in scratch (`local`): main went to the owner's commit and `factory/next` to the decoy's. In a new clone, `git clone` has just set that ref from the owner's checkout, so this route needs an existing clone. A second route needs no configuration write: when the clone's main is already current, `factory init` does not fetch and makes the branch from `refs/remotes/owner/<main>` as it finds it, so an agent that moves that ref and deletes `factory/next` from its worktree gets `factory/next` at its own commit once the owner follows `factory doctor`'s fix, `factory init <checkout>`.
  - A feature whose base is not `owner/<branch>` (by default `factory/next`) takes the tip of that branch in the clone as its base commit (`baseSha`), which the check of a change under `.factory/` measures the feature's diff against. Only a base `owner/<branch>` is read from the owner's checkout.
  - Not fixed in P2, and no test plants a tip on `factory/next` or points the clone's owner remote at a decoy where it is made. Until P3 records a trusted tip of `factory/next`, such a feature takes the live tip, and the owner's morning review of `factory/next` is the gate. The closing steps are follow-ups 2 and 7 of ADR-0008, for P3.
- **Where it is recorded.** [ADR-0008, the open security finding](../adr/0008-factory.md#the-security-finding-of-p2-and-how-it-was-closed), with the related paths (the clone's refs, the data directory's files that only the CLI writes) and what a recorded check attests.

## Labels

- **`local`:** a run on one machine against local services (here: git repositories made in temporary folders, the data directory in a temporary folder, the Docker database on port 54329). It is never `sandbox` or `live`.
- **NOT RUN:** a check that exists and was not run in this task, under [Not run](#not-run).
- **PASS, PARTIAL, NOT VERIFIED** in §21 are the specification's own (§20).

## What was built

The factory's code is `tools/factory/`: a Node program, version 22.12 or newer, with no dependencies. `pnpm test:factory` runs its tests, and `pnpm verify` runs them as the step `factory-tests`. The commands, from `factory help` at the tree of this record:

| Command | What it does |
|---|---|
| `factory init` | Registers a repository: a clone of its own in the data directory, the branch `factory/next`, the remote `factory` in the checkout, the configuration and the missing stage folders. Idempotent, with `--dry-run` |
| `factory intake`, `factory intake validate` | Lists the specs, ideas and problems of an intake folder; checks one spec file |
| `factory feature create`, `factory status` | Queues a ready spec as a feature; lists every feature with its state and next step |
| `factory run start`, `factory check`, `factory record`, `factory answer`, `factory exec` | One stage run: its worktree, setup and arguments; the recorded quick or full check; the gated result; a parked feature's answers; a command in the feature's worktree |
| `factory lessons list`, `brief`, `merge` | The lessons store: listing, the ranked brief, and merging a retro's candidates |
| `factory lock` | Runs a command under a named lock |
| `factory doctor`, `factory shim` | Checks what the factory needs and prints the fix of each failure; writes the launcher that runs the installed plugin's CLI |

By area, in the order of the commits below:

- **The skeleton and the repository's fit (commits `5ba1902`, `cc9fd14`).** The command framework, the shared test helpers, the step `factory-tests` in `pnpm verify`, and the template-only handling: `pnpm init-template` removes `tools/factory/` (and `tools/` when it is then empty), drops the root script `test:factory`, and drops the code-owner rule of `/tools/factory/`. An adopter's `pnpm verify` has no `factory-tests` step.
- **The data directory, the store and the spec's front matter.** The layout under `FACTORY_HOME`, refused when synced or inside a repository; atomic writes; a front-matter subset that reads CRLF and a byte-order mark.
- **The configuration.** Defaults, the proposal read from a repository's files, validation, precedence between a committed file, the data directory's file and the proposal, and the environment commands run in.
- **Intake.** Ready-spec parsing and validation, and the scan of an intake folder.
- **Registration.** `factory init` and the git helpers: the clone of the main branch's history only, the remotes, stage folders, `--dry-run`.
- **Locks and recorded checks.** Named locks that survive reboots and the factory's own death, and checks recorded with their head, dirtiness, exit code and log; the heavy lock; a command's leftover processes stopped before its record.
- **Lessons.** The store's format, the ranked brief, merging with repeats counted and check proposals, retirement and the cap, and glob matching in linear time.
- **The state machine and the records.** The states, the transitions the CLI alone applies, tamper-evident digests of results, the feature records and their event log under a per-feature lock.
- **Stage runs.** Start (the worktree, setup, the spec commit, the stage's arguments), the recorded checks, the gated result and the answers to a parked feature's questions.
- **Doctor and the launcher.**
- **The repository's records (this task).** Specification §24 and the rows of §21, ADR-0008, this record, and the edits to the README, `docs/setup.md`, AGENTS.md, `tools/factory/README.md` and two plans (the clone command, the glob matcher, the record's shape, `passingCheckFor`'s signature and doctor's fixes changed in execution).
- **The final review's fixes.** A check's record attests more of its worktree (EC-40), the git identity's copy into the clone is a step of its own, and the hint for a broken committed configuration names `factory init`; the documents say what a record attests and hand S2 the fence's deny rules. See [The final review's fixes](#the-final-reviews-fixes).

The commits of P2 (`e16ddfb..ea9e675`), oldest first:

- `5ba1902` feat(factory): the CLI skeleton, its tests in pnpm verify, template-only in adopters' copies
- `cc9fd14` fix(factory): no trace of the factory's tests or code owners in adopters' copies
- `6cc022b` feat(factory): data directory layout, atomic store, spec front matter
- `ac8fe74` feat(factory): configuration defaults, proposal, validation and precedence
- `2947179` fix(factory): configuration only from the owner's trees, D8's park floor, refused env names
- `7c14d5e` fix(factory): configuration under the data directory only from the repository's clone
- `514ee27` fix(factory): containment by file identity, no links to the configuration, more refused env names
- `16af224` feat(factory): feature specs, intake scan and validation
- `c6ed918` fix(factory): criteria may put their punctuation inside the bold
- `2ce75f3` feat(factory): factory init registers a repository in a clone of its own
- `9b3a7ef` fix(factory): init reads the configuration the clone will hold; removeWorktree keeps uncommitted work unless forced
- `3b81b74` fix(factory): the clone holds only main's history; stage folders stay out of .git; git reads ignore user config; branches by full ref
- `c513e08` feat(factory): named locks and recorded checks
- `eb3d21b` fix(factory): locks survive host name changes, reboots and the factory's own death
- `3f93f7e` fix(factory): a check's leftovers are stopped before its record; one process supervisor
- `848852e` feat(factory): the lessons store, brief, merge and retirement
- `62c3309` fix(factory): lesson globs are matched in linear time
- `9800d29` fix(factory): lesson values that would not read back are refused
- `7f37c66` fix(factory): lesson values are checked as they are stored
- `f398460` feat(factory): feature states, tamper-evident digests, feature records
- `ff6df1d` feat(factory): stage runs: start, recorded checks, gated results, answers, exec
- `ab7835e` fix(factory): approvals rest on recorded commits; clone steps are locked; services.up has a timeout
- `f13b719` fix(factory): a feature's base commit is fixed in its record when its branch is made
- `e2ca7d6` fix(factory): a branch that is already there takes its base from the base's history, not its tip
- `95aaf20` fix(factory): plan starts over a broken plan.json; build refuses one and sends the owner to the branch
- `6c81dd0` fix(factory): the clone moves to the commits the owner's checkout has, never to what a remote gave
- `dbaf1ec` fix(factory): an approval is of one commit, which every gate judges and the record keeps
- `1bfe9f9` fix(factory): a check counts only for the command the configuration gives now, read under the clone's lock
- `e320219` test(factory): the check that waits for the test's word stops by itself, so a failing test leaves nothing running
- `fb88040` test(factory): HEAD moved to an older commit of the base while the gates run hides no change to .factory
- `5ae84b3` fix(factory): stale-lock takeovers go one at a time, a lock is read whole, a child's group keeps its lock
- `94a1531` feat(factory): factory doctor and the factory shim
- `ea9e675` fix(factory): doctor's fixes for the clone's owner and the factory remote work when pasted

`git diff --stat e16ddfb..ea9e675` (`local`, run in this task): 72 files changed, 18084 insertions(+), 13 deletions(-); under `tools/factory`: 64 files changed, 17853 insertions(+).

The security hardening that P2's reviews added is listed under [Security hardening](#security-hardening).

## The proposal for this repository (dry run)

This was the one time P2 touched the owner's checkout, and it only read it.

- **Command.** `FACTORY_HOME=$HOME/Developer/factory-data node tools/factory/bin/factory.mjs init ~/Documents/GitHub/webapp-template --dry-run --json`, run in the worktree. Exit status 0, nothing on standard error.
- **Before the run.** `~/Developer/factory-data` did not exist.
- **The owner's checkout, before and after.** Each hash is the SHA-1 of the command's output, `git -C ~/Documents/GitHub/webapp-template --no-optional-locks <command> | shasum`:

  | Command | Before | After | Lines |
  |---|---|---|---|
  | `status --porcelain=v1` | `da39a3ee5e6b4b0d3255bfef95601890afd80709` | `da39a3ee5e6b4b0d3255bfef95601890afd80709` | 0 (a clean tree: the hash of empty input) |
  | `remote -v` | `3db7beeafa7b2307d9a75ed1f06c7e81c8268f5a` | `3db7beeafa7b2307d9a75ed1f06c7e81c8268f5a` | 2 |
  | `for-each-ref` | `04c3a64b40d3aa0daf6280bfeb904c42d114b532` | `04c3a64b40d3aa0daf6280bfeb904c42d114b532` | 31 |

  Equal before and after (`local`). Nothing was written to the checkout, and no test was run there.
- **After the run.** `~/Developer/factory-data` still did not exist.

The output, with the home folder written as `~`:

```json
{
  "name": "webapp-template",
  "actions": [
    "clone ~/Documents/GitHub/webapp-template into ~/Developer/factory-data/repos/webapp-template/clone",
    "create branch factory/next at main",
    "add the remote factory (~/Developer/factory-data/repos/webapp-template/clone) to the checkout",
    "write the configuration ~/Developer/factory-data/repos/webapp-template/config.json (proposed from the checkout's files)",
    "write ~/Developer/factory-data/repos/webapp-template/repo.json"
  ],
  "config": {
    "name": "webapp-template",
    "stages": {
      "intake": "dev-docs/00-brainstorming",
      "plans": "dev-docs/01-plans",
      "ongoing": "dev-docs/02-ongoing",
      "finished": "dev-docs/03-finished",
      "archive": "dev-docs/04-archive"
    },
    "evidence": "dev-docs/evidence",
    "rules": [
      "AGENTS.md",
      "apps/web/AGENTS.md"
    ],
    "setup": [
      "pnpm bootstrap"
    ],
    "services": {
      "up": "pnpm db:up",
      "down": "pnpm db:down"
    },
    "env": {
      "COMPOSE_PROJECT_NAME": "factory-webapp-template",
      "COMPOSE_FILE": "docker-compose.yml:${repoHome}/compose.override.yml",
      "TEST_DATABASE_URL": "postgresql://postgres:postgres@127.0.0.1:54339/app"
    },
    "composeOverride": "services:\n  postgres:\n    ports: !override [\"127.0.0.1:54339:5432\"]\n",
    "checks": {
      "quick": "pnpm verify:quick",
      "full": "pnpm verify"
    },
    "heavy": [
      "pnpm verify",
      "pnpm test:e2e",
      "pnpm db:*"
    ],
    "park": [
      "open decision (specification §3)",
      "provider account or provider command (AGENTS.md)",
      "lint or format configuration",
      "push, publish or deploy",
      "new runtime dependency",
      "change to sign-in, roles or tenancy",
      "change to how billing behaves",
      "change to existing schema or data"
    ],
    "plugins": [],
    "limits": {
      "features": 2
    },
    "models": {},
    "timeouts": {
      "quick": 30,
      "full": 90
    },
    "push": false
  },
  "unchanged": false,
  "dryRun": true
}
```

This dry run ran at `ea9e675`. On the final tree, `factory init` lists the copy of the checkout's git identity into the clone as an action of its own, after the clone, when git gives the checkout an identity (the final review's M4). The dry run was not repeated: the final review's fixes were made without reading the owner's checkout. NOT RUN.

How it differs from the design's example configuration, which P2's rules change on purpose:

- **The same as the design's example:** `name`, `stages` (the folders `dev-docs/00-brainstorming` to `04-archive`, found because `dev-docs/00-brainstorming` exists), `evidence`, `rules` (`AGENTS.md` and `apps/web/AGENTS.md`: the proposal skips folders named `templates`, so the adopter's copy under `scripts/templates/` is not listed), `checks`, `heavy`, `park`, `limits` and `models`.
- **`setup`** is `["pnpm bootstrap"]` where the example has `["pnpm install --frozen-lockfile", "pnpm db:up"]`: the root script `bootstrap` installs both stacks, and starting the database moves to `services.up`.
- **`plugins`** is empty where the example has `["superpowers"]`.
- **The clone's own database:** `env` (a Compose project name, the Compose files with an override, and the test database URL) and `composeOverride` put the clone's database on port 54339, so it never meets the owner's on 54329. The URL holds the repository's fixed, local-only development credentials from `docker-compose.yml`.
- **Added by P2's configuration:** `services` (`up`, `down`), `timeouts` (30 minutes for the quick check, 90 for the full) and `push: false`.

## Environment

| | |
|---|---|
| Machine | macOS 26.6.2, aarch64 |
| Node, pnpm, git, uv | Node 25.8.2, pnpm 10.34.9, git 2.53.0, uv 0.11.1 |
| Docker | Docker 29.8.0, Compose v5.5.1 |
| The Linux images | `node:24-slim` (352MB), pulled by earlier tasks of P2 and still on this machine, for the Linux runs of the factory's tests and the one-CPU loops; and `node:22.12-slim` (344MB, `sha256:35531c52ce27`), pulled from Docker Hub by the final review's fixes for the run on Node 22.12. `docker rmi node:24-slim node:22.12-slim` removes them, if nothing else uses them |
| The database | The owner's checkout's PostgreSQL container, `webapp-template-postgres-1`, on `127.0.0.1:54329`, already running (up for 23 hours when this task began). `pnpm db:up` in this worktree stopped at "port is already allocated", so the tests used that database ([The database](#the-database)) |
| Bootstrap | `pnpm bootstrap` ran in this worktree before the checks: it had no `node_modules` or virtual environment. It downloads packages and contacts no provider account |

## Security hardening

P2's reviews found problems that a test written for the happy path did not. The rules they led to are in [ADR-0008](../adr/0008-factory.md) as EC-27 to EC-36, and EC-40 from the final review, and a test pins each rule: configuration read only from the owner's trees, the park floor that a configuration cannot lower, the refusal to run a change under `.factory/`, the environment's denylist, the clone's main and a base `owner/<branch>` taken from the owner's checkout (not `factory/next`, which is made from a ref the clone holds and is read as the default base from the clone, see the known gap above), replace refs and grafts ignored, the base commit and approvals in the feature record and the head and commands a passing check must name, the lock takeover guard, the clone's own lock, the glob matcher that replaced a regular-expression builder, and the worktree state a check records (flagged index entries count as dirty, git's change detection is pinned, and HEAD and the tracked files must be the same at the check's end as at its start). The tests are named in the Verification cells of §21, and their result is the step `factory-tests` below and the runs under [The final review's fixes](#the-final-reviews-fixes). A rule does not close every hole of its class. The finding that is not closed, and the known gap about `factory/next`, are under [Open security finding](#open-security-finding-found-by-a-review-not-fixed-in-p2). And a recorded check attests the worktree as it was while the check ran, not the commit it names: the tracked files at its start and at its end, the index entries flagged skip-worktree or assume-unchanged, and the pinned settings of those reads. Ignored files, such as `node_modules`, `.venv` and caches, are part of what ran and are not attested, and neither is a tracked file that another process changes during the run and restores before its end. The pins and the flags stop a change from being hidden by accident, not by an agent that writes the clone's git metadata or the worktree's index: a filter, `core.worktree`, an exclude file and a crafted index each make the record say clean ([the security review's four routes](#the-security-reviews-four-routes)). Attesting a commit needs a check that runs in a checkout the CLI makes, or a hash of the worktree's files against the commit's tree that trusts none of the clone's metadata (ADR-0008, follow-up 12), a choice for P3 or P4 that is the owner's.

## Results

All of the runs in this section were made in P2's Task 11, on the machine under [Environment](#environment), at P2's tree (`ea9e675`). The final tree's runs are under [The final review's fixes](#the-final-reviews-fixes). The tree had the documentation changes of this task staged (`git add -A`) when `pnpm verify` ran, because `pnpm verify` copies the files git tracks.

### The full gate (`pnpm verify`)

`pnpm verify` ran after `pnpm bootstrap`, in the background, from `git add -A`. The database it used is the one under [The database](#the-database). Exit status 0. The table is verify's own, copied from its output (`local`):

```text
verify: summary for commit ea9e675c7742 (working tree has uncommitted changes), Node 25.8.2, 2026-12-21
step                job      result   time   detail
------------------  -------  -------  -----  --------------------------------------------------------------------------
api-lint            api      PASS     0.5s
api-format          api      PASS     0.0s
api-imports         api      PASS     0.7s
api-migrations      api      PASS     0.6s
api-types           api      PASS     4.9s
api-tests           api      PASS     1m11s  5059 passed, 9 skipped, 81 warnings in 67.11s (0:01:07)
api-audit           api      PASS     4.6s
web-format          web      PASS     1.4s
web-lint            web      PASS     4.0s
web-types           web      PASS     2.9s
web-tests           web      PASS     9.0s   1997 passed (1997)
contracts           web      PASS     1.7s
contracts-compat    web      PASS     0.1s   OK against 8c22fa99b252: no breaking change (info.version 0.2.0 -> 0.2.0).
scripts-tests       web      PASS     7.5s   444 tests, 444 pass, 0 fail
factory-tests       web      PASS     34.1s  518 tests, 518 pass, 0 fail
init-template       web      PASS     13.2s
placeholders        web      PASS     0.2s
links               web      PASS     0.3s
new-module          web      PASS     2m20s
build               web      PASS     7.2s
audit-self-test     web      PASS     1.0s
web-audit           web      PASS     0.9s
licenses-self-test  web      PASS     0.1s
licenses            web      PASS     0.6s
e2e                 web      PASS     11.9s  14 skipped, 64 passed
secrets-self-test   secrets  PASS     0.7s
secrets             secrets  SKIPPED  0.0s   gitleaks is not installed (brew install gitleaks); CI scans on every push

verify: PASS - 26 passed; 1 skipped: secrets (gitleaks is not installed (brew install gitleaks); CI scans on every push) in 5m20s.
```

What the table says, in this task's own reading of it:

- **`factory-tests`: 518 tests, 518 pass, 0 fail**, on macOS with Node 25.8.2. It is the step that runs every test file of `tools/factory/tests/`, so every PASS cell of §21 that names a factory test file is covered by this line.
- **`scripts-tests`: 444 tests, 444 pass.** It includes the code-owner test (`scripts/tests/code-owners.test.mjs`), the test of verify's step list (`scripts/tests/verify.test.mjs`) and the adopter-AGENTS drift test.
- **`init-template` passes**, which is the end-to-end check that an adopter's copy loses `tools/factory/`, its root script and its code-owner rule and keeps no link to them.
- **`links` passes** on the tree that already held ADR-0008, the guide edits and an earlier draft of this record.
- **`secrets` was SKIPPED** by verify itself: gitleaks is not installed on this machine, and CI scans on every push. The scan itself is NOT RUN through verify. The pre-commit scan that runs before each commit uses Docker when gitleaks is missing.
- **The other steps are the repository's own** (the API, the web app, the contracts, the new-module generator, the build, the audits, the account-free end-to-end tier). They pass, and they say nothing about the factory beyond the fact that the factory did not break them.

### The factory's tests on Linux

`node --test tests/*.test.mjs` in a throwaway container (`docker run --rm`) from the image `node:24-slim`, on a copy of `tools/factory/` taken from this tree, with `git` and `procps` installed from the distribution's packages (`local`). Its environment: Linux aarch64 (the container of Docker on this Mac), Node v24.24.0, git 2.39.5.

```text
ℹ tests 518
ℹ suites 0
ℹ pass 518
ℹ fail 0
ℹ cancelled 0
ℹ skipped 0
ℹ todo 0
```

The container is gone (`--rm`). The image `node:24-slim` (352MB) was pulled by earlier tasks of P2, is still on this machine, and was not removed here.

### The links check

`pnpm check:links` ran after the last edit of this record and before the commits (`local`): exit status 0, "Every relative Markdown link and documentation pointer resolves." The same check is the step `links` of `pnpm verify` above, which passed on the tree that held an earlier draft of this record.

## The final review's fixes

The final review of P2's branch (`e16ddfb..9063d3c`) found no Critical problem and asked for fixes before the owner confirms ADR-0008: two Important (what a recorded check proves, and the fence's requirements that S2's plan lacked), seven Minor, and a few small items of its triage. An automated security review of the first code commit then named four routes the fixed check still misses. This section is what was done and what ran, all of it `local`.

### What changed

- **`cd16b3c` (code).**
  - A check's record (EC-40). `isDirty` counts an index entry flagged skip-worktree or assume-unchanged as dirty, and its reads pin git's change detection. `runCheck` reads HEAD and the tracked state again once the command has ended, as `headAtEnd` and `trackedChangedAtEnd`, and `passingCheckFor` counts a record only when both are as at its start. A record without the two fields does not count; the factory has never run outside tests, so none needs to move.
  - The git identity. `factory init` copies what the clone lacks of the checkout's `user.name` and `user.email` as a step of its own, which never overwrites a key the clone sets, so an `init` cut off after the clone is completed by the next one; a clone that `feature create` makes on demand gets the identity too.
  - The hint for a broken committed configuration says to commit the correction on the main branch and then run `factory init '<checkout>'` (quoted when the path needs it, as doctor's fixes are), which brings the clone up to it.
- **`0985105` (comments only).** `isDirty`, its pinned settings and the check records' header say what the dirty read does not catch. `git diff --stat cd16b3c 0985105`: 2 files changed, 19 insertions(+), 8 deletions(-), every changed line a comment.
- **The documents (the commit that adds this revision).** ADR-0008: the open finding says what a recorded check attests, where the CLI runs and what confines what it runs, the deny rules S2 must show, the filter route, and the second route of the `factory/next` gap; DC-18 is marked amended; EC-9, EC-12, EC-17 and EC-33 say no more than the code does; EC-40 is new; follow-ups 3 and 7 are sharpened and 8 to 12 are new; ADR-0005 is named as confirmed; "What runs" says where the commands write. §21: its introduction, and FAC-03, FAC-04, FAC-05, FAC-14 and FAC-18/19. §24: FAC-19 points at the amendment. P1's plan: S2's fence settings, a worktree as the agent's folder, a probe for each denied path, and the decision of where the CLI runs. P2's plan: three notes of what changed in execution. The roadmap's risk 2, and the design's pointer beside DC-18's source.

### The new tests

Thirteen, and one test of `checks.test.mjs` replaced by a stricter one ("head and dirty are the state when the check starts; an untracked file it writes changes nothing at its end, and the record counts", which keeps the old assertions and adds the state at the end):

- `checks.test.mjs`: "an index entry flagged skip-worktree or assume-unchanged makes a check dirty, whether its file changed or not"; "a check whose command commits, changes a tracked file or hides its change behind a flag does not count"; "a check that leaves its worktree where git cannot read a commit is recorded, with no state at its end, and does not count"; "each read of a check's worktree state, at its start and at its end, pins git's change detection"; "passingCheckFor counts a record only when HEAD and the tracked files were at its end as at its start".
- `git.test.mjs`: "isDirty counts an index entry flagged skip-worktree or assume-unchanged, and without untracked files sees only tracked ones"; "an fsmonitor hook in the repository's configuration neither hides a change from isDirty nor is run by it"; "a change with the old size and mtime is seen, whatever core.trustctime and core.checkStat say in the repository".
- `runs.test.mjs`: "a passing check whose command moved HEAD or left a tracked file changed counts for no approval"; "a committed configuration with problems is refused with a hint that names factory init, and following the hint unblocks the record".
- `init.test.mjs`: "factory init gives a registered clone back the identity it lacks, and never overwrites one the clone sets"; "a clone that a crash left before its identity was copied gets it from the next factory init"; "a clone that feature create makes on demand gets the checkout's git identity too".

### The factory's tests on macOS

`pnpm test:factory` at `0985105`, on the machine under [Environment](#environment) (Node 25.8.2, git 2.53.0): exit status 0, 531 tests, 531 pass, 0 fail, 0 cancelled, 0 skipped, in 35.4 s. The same at `cd16b3c`: 531 of 531, in 36.4 s.

### The factory's tests on Linux, under Node 24 and Node 22.12

`node --test "tests/*.test.mjs"` in throwaway containers (`docker run --rm`), on `git archive 0985105 tools/factory`, with `git` and `procps` installed from the distribution's packages. Linux aarch64 (Docker's virtual machine on this Mac), git 2.39.5 in both.

| Image | Node | Exit status | Tests | Pass | Fail | Cancelled | Skipped |
|---|---|---|---|---|---|---|---|
| `node:24-slim` | v24.24.0 | 0 | 531 | 531 | 0 | 0 | 0 |
| `node:22.12-slim` | v22.12.0 | 0 | 531 | 531 | 0 | 0 | 0 |

Node 22.12 prints its summary in TAP (`# tests 531`, `# pass 531`, `# fail 0`), its default when the output is not a terminal. The same two runs at `cd16b3c` gave the same counts.

### Five loops on one CPU

`node --test tests/locks.test.mjs tests/checks.test.mjs tests/features.test.mjs`, five times in one throwaway `node:24-slim` container started with `--cpus=1`, at `0985105`. `--cpus=1` limits the container to one CPU's worth of time; it still sees the machine's ten CPUs (`nproc` prints 10).

| Loop | Tests | Pass | Fail | Cancelled | Duration |
|---|---|---|---|---|---|
| 1 | 125 | 125 | 0 | 0 | 29.5 s |
| 2 | 125 | 125 | 0 | 0 | 30.1 s |
| 3 | 125 | 125 | 0 | 0 | 29.2 s |
| 4 | 125 | 125 | 0 | 0 | 29.0 s |
| 5 | 125 | 125 | 0 | 0 | 29.8 s |

No flake was seen. Five loops at `cd16b3c` gave 125 of 125 each as well.

### The mutation checks

Each new guard was undone alone, the whole suite run (531 tests), and the file put back; the files were compared with copies taken before the run. The code was that of `cd16b3c` (the run came just before the commit). Every mutant was caught:

| Mutant | Tests that failed |
|---|---|
| no check of flagged entries | 4 |
| `core.fsmonitor` not pinned | 2 |
| `core.untrackedCache` not pinned | 1 (the test of the arguments) |
| `core.trustctime` not pinned | 2 |
| `core.checkStat` not pinned | 2 |
| `core.ignoreStat` not pinned | 1 (the test of the arguments) |
| the `ls-files` read unpinned | 1 |
| the `status` read unpinned | 3 |
| `headAtEnd` not compared | 2 |
| `trackedChangedAtEnd` not compared | 3 |
| a record without the two fields counts | 2 |
| the read at the end counts files that are not tracked | 2 |
| no read at the end | 5 |
| an end that git cannot read throws instead of being recorded | 1 |
| `factory init` has no identity step | 3 |
| the identity overwrites the clone's own | 1 |
| a clone made on demand gets no identity | 1 |
| the old hint | 1 |
| the checkout's path not quoted in the hint | 1 |

Two pins, `core.untrackedCache` and `core.ignoreStat`, are caught only by the test that reads the arguments of each git call: no deterministic test makes either hide a change on its own (`ignoreStat` acts through the assume-unchanged flag, which the flag check catches).

### The security review's four routes

A security review of `cd16b3c` named four ways an agent that writes the clone's git metadata, or the worktree's index, makes `isDirty` say clean (ruling R80). Each was probed in scratch against `isDirty` as `cd16b3c` commits it, in a throwaway repository with the user's and the system's git configuration off (`local`):

| Route | What the probe did | `isDirty` |
|---|---|---|
| A clean filter | `filter.hide.clean` in the repository's configuration, assigned in `.git/info/attributes`, prints the committed text; the file is changed to other text of the same length | false, and the filter's command ran during `isDirty`'s own `status` |
| `core.worktree` | points at a clean copy of the tree; the file in the real tree is changed | false |
| `info/exclude` | names a file that is not tracked | false |
| A crafted index | the entry keeps HEAD's blob id with the stat data of the changed file, and the index's checksum is recomputed | false |

A change of size alone is seen even through a filter: git does not run the filter when the size it recorded differs. These routes are of the open finding's class, and the fixes leave them as they are (R80): the pins and the flags stop accidental hiding, and ADR-0008 records what a record does not attest and the follow-up that would (follow-up 12).

### The full gate on the final tree (`pnpm verify`)

`pnpm verify --no-db --skip api-tests` at `0985105`, in the background, with this revision of the documents staged, all but the lines that report this run, which were written from its output. Exit status 0, in 1m38s. The table is verify's own, copied from its output (`local`):

```text
verify: summary for commit 0985105bcfd6 (working tree has uncommitted changes), Node 25.8.2, 2026-12-21
step                job      result   time   detail
------------------  -------  -------  -----  --------------------------------------------------------------------------
api-lint            api      PASS     0.1s
api-format          api      PASS     0.0s
api-imports         api      PASS     0.1s
api-migrations      api      PASS     0.0s
api-types           api      PASS     0.5s
api-tests           api      SKIPPED  0.0s   left out with --skip
api-audit           api      PASS     3.2s
web-format          web      PASS     1.1s
web-lint            web      PASS     3.4s
web-types           web      PASS     2.8s
web-tests           web      PASS     8.2s   1997 passed (1997)
contracts           web      PASS     1.5s
contracts-compat    web      PASS     0.1s   OK against 8c22fa99b252: no breaking change (info.version 0.2.0 -> 0.2.0).
scripts-tests       web      PASS     6.2s   444 tests, 444 pass, 0 fail
factory-tests       web      PASS     37.1s  531 tests, 531 pass, 0 fail
init-template       web      PASS     13.8s
placeholders        web      PASS     0.2s
links               web      PASS     0.3s
new-module          web      SKIPPED  0.0s   --no-db: this step needs PostgreSQL
build               web      PASS     4.6s
audit-self-test     web      PASS     1.1s
web-audit           web      PASS     0.9s
licenses-self-test  web      PASS     0.0s
licenses            web      PASS     0.6s
e2e                 web      PASS     11.7s  14 skipped, 64 passed
secrets-self-test   secrets  PASS     0.6s
secrets             secrets  SKIPPED  0.0s   gitleaks is not installed (brew install gitleaks); CI scans on every push

verify: PASS - 24 passed; 3 skipped: api-tests (left out with --skip); new-module (--no-db: this step needs PostgreSQL); secrets (gitleaks is not installed (brew install gitleaks); CI scans on every push); database tests were not required (--no-db) in 1m38s.
```

What the table says, in this wave's own reading of it:

- **`factory-tests`: 531 tests, 531 pass, 0 fail**, the same count as the macOS run above.
- **`api-tests` was left out with `--skip api-tests`, so the API tests are NOT RUN on the final tree.** This wave was to run `pnpm verify --no-db` without using the owner's database server, and `--no-db` alone does not do both. Without `--require-db`, the API tests skip their database tests only when PostgreSQL is unreachable, and their default database (`apps/api/tests/conftest.py`, `127.0.0.1:54329`) is the owner's server, which was up. Setting `TEST_DATABASE_URL` to another address makes the database tests required, not skipped. Nothing the API tests run has changed since P2's tree, where the step passed (above): `git diff --name-only ea9e675 0985105` lists only Markdown files and files under `tools/factory/`.
- **`new-module` was SKIPPED** by `--no-db` (it needs PostgreSQL), and **`secrets`** because gitleaks is not installed. The pre-commit scan, which uses Docker when gitleaks is missing, ran before each commit of the fixes and found no leaks.
- **The owner's database server was not used.** The account-free `e2e` tier points its API at a database that nothing creates and makes no database calls (`apps/web/playwright.config.ts`). The server's log (`docker logs --since 20m webapp-template-postgres-1`, read just after the run) holds no line from the run's window, where PostgreSQL would have logged a connection to a database that does not exist as an error.

### The links and placeholders checks

`pnpm check:links` and `pnpm check:placeholders` ran after the last edit of this record and of the other documents, with all of them staged, before the documents' commit (`local`). Exit status 0 for both. `check:links` printed "Every relative Markdown link and documentation pointer resolves.", and `check:placeholders` "Template mode: placeholders are expected until init-template runs", naming the three files that hold them (`SECURITY.md`, `CODE_OF_CONDUCT.md` and `.github/CODEOWNERS`).

### Not run in the fixes

- **The database steps of `pnpm verify`, and the API tests.** `--no-db` skips `new-module`, by design: this worktree's database cannot start beside the owner's on port 54329, and the owner's database server is not used. The API tests were left out with `--skip api-tests`, because with `--no-db` alone their database tests would have run on the owner's server ([the full gate on the final tree](#the-full-gate-on-the-final-tree-pnpm-verify)). Both are SKIPPED in verify's table, with its reason, and the API tests are NOT RUN on the final tree.
- **The dry run against the owner's checkout.** Not repeated (above). NOT RUN.
- **The remote CI.** Nothing was pushed. NOT RUN.

## The database

`pnpm db:up` in this worktree stopped with "Bind for 127.0.0.1:54329 failed: port is already allocated". The cause was the owner's checkout's database, `webapp-template-postgres-1`, healthy and up for 23 hours on that port. It was not started, stopped or changed by this task, and the checkout's own tests were not run.

- The failed attempt left a container that never started (`webapp-template-factory-postgres-1`, status Created) and its network. `pnpm db:down` in this worktree removed both, and removes containers only.
- The empty volume `webapp-template-factory_pgdata`, created by that attempt, remains. Volumes are not removed in this task. The owner can remove it with `docker volume rm webapp-template-factory_pgdata` (it holds no data).
- The API tests of `pnpm verify` ran against the database on port 54329. They create and drop databases of their own for each worker, as in any run of the suite, and leave the owner's `app` database alone.
- The final review's fixes used no database. `pnpm verify --no-db --skip api-tests` left out the step that needs one and the API tests, whose database tests would otherwise have run on the owner's server, and the server's log holds no line from that run ([the full gate on the final tree](#the-full-gate-on-the-final-tree-pnpm-verify)).

## After the merge into main (2026-12-22)

`factory` (fda97e8) was merged into the local `main` (df31f3b, which holds the composable integrations) as 281d1b3. Every run below is `local`, on Node 25.8.2.

- **`pnpm verify`, in full, on the merged tree before its commit:** PASS, 27 passed and 1 SKIPPED (`secrets`: gitleaks is not installed; the pre-commit scan, through Docker, found no leaks). The API tests ran against the owner's local PostgreSQL: 5093 passed, 9 skipped. `factory-tests` 531 of 531, `scripts-tests` 605 of 605, `web-tests` 2039 of 2039, `e2e` 64 passed and 14 skipped. A first run had failed at `init-template`: its test did not expect `package.json` to lose the scripts of the template's own tooling, which `main` now removes too. The test was corrected, still comparing the whole file.
- **`pnpm test:compose --selection core`, an app without any optional integration, on 281d1b3:** FAIL, 1 of its 500 script tests. The test of the factory's step in `scripts/tests/verify.test.mjs` needed `tools/factory`, which an app does not have, so `pnpm test:scripts` would have failed in every app. The test now makes both cases in a scratch folder.
- **The same command with that correction:** PASS; `e2e` SKIPPED (no `--e2e`). The app's script tests: 500 of 500. In the template, `pnpm test:scripts` passes, 605 of 605. `pnpm verify` was not run in full again after this correction, which changes one test file.
- **The other selections of `pnpm test:compose`, and the remote CI, on the merged tree:** NOT RUN.

## Not run

Every item here exists and was not run in this task (AGENTS.md rule 4).

- **The remote CI.** Nothing was pushed: NOT RUN. The first remote run of the `api`, `web`, `secrets` and factory steps is the owner's to start.
- **Anything that needs Claude Code.** Plugin loading, skills, hooks, `claude -p` stage runs, the unattended loop, the fence and the watchdog belong to P1's spikes (S1, S2), P3 and P4. P1's spikes were not run in this task: NOT RUN.
- **A real registration.** `factory init` was run only as the dry run above, and `factory doctor` only in the tests (temporary folders and fake commands). Neither ran for real on this machine, and `~/Developer/factory-data` does not exist: NOT RUN. `factory init` is the owner's to run.
- **Node 22.12 for P2's tree.** P2's runs did not use the `engines` floor: NOT RUN at `ea9e675`. The final tree's factory tests did run on it (Node v22.12.0, 531 of 531, [below](#the-factorys-tests-on-linux-under-node-24-and-node-2212)).
- **`pnpm test:vercel-build`, `pnpm test:supabase`, `pnpm verify:sandbox`, `E2E_SANDBOX=1 pnpm test:e2e`, `pnpm check:setup --send-test-events`:** the first two are CI jobs outside `pnpm verify` (network, Docker image), and the others contact a provider account and need the owner's authorization. NOT RUN.
- **A merge, accept or reject of a feature, the unattended loop and the retro.** The commands, requirements FAC-02, FAC-06 to FAC-09, FAC-11, FAC-16 to FAC-20 and FAC-22 to FAC-24 are not built in P2, and §21 says NOT VERIFIED for them.
- **Any step that `pnpm verify` reports as SKIPPED** is NOT RUN, with the reason verify prints, in the table above.
