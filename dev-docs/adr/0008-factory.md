# ADR-0008 — The Factory: the Owner's Decisions D1 to D10, and the Calls Adopted by Delegation in Designing It and Building Its CLI Core

- **Status:** The owner's decisions D1 to D10 are decided. Everything under [Adopted by delegation](#adopted-by-delegation) is the design's and P2's calls and the rulings made while building P2. It is adopted and stands as built, and it stays `OPEN` until the owner confirms it (AGENTS.md rule 3). [Open for the owner](#open-for-the-owner) lists what to confirm. One finding is open and not fixed: [read it first](#open-security-finding-not-fixed-in-p2).
- **Date:** 2026-12-21
- **Decided by:** The owner gave D1 to D10 on 2026-12-20 and approved the design on 2026-12-21. The calls the design marks as its own, P2's calls, and the execution rulings were made by agents under the owner's delegation: for each, the option that fits the design and is the most conservative. No call settles an open decision of §3.
- **Relates to:**
  - specification [§24](../engineering-implementation-plan.md#24-developer-system-factory) (the requirements FAC-01 to FAC-24), [§21](../engineering-implementation-plan.md#developer-system-factory) (their status), §17 and §20;
  - [the design](../00-brainstorming/2026-12-20-factory-design.md), [the roadmap](../01-plans/2026-12-21-factory-roadmap.md) and the plans of [P1](../01-plans/2026-12-21-factory-p1-spikes.md), [P2](../01-plans/2026-12-21-factory-p2-cli-core.md) and [P3](../01-plans/2026-12-21-factory-p3-stages-on-demand.md);
  - [`tools/factory/README.md`](../../tools/factory/README.md);
  - [`evidence/2026-12-21-factory-p2-cli-core.md`](../evidence/2026-12-21-factory-p2-cli-core.md) (what was built, and its checks);
  - ADR-0004, ADR-0005 and ADR-0006, which record the other decisions that await the owner's confirmation.
- **Amends:** nothing. The decisions of ADR-0001 to ADR-0006 stand.

## Open security finding (not fixed in P2)

Every agent worktree can write the shared clone's `.git/config` and hooks, and the CLI's own git calls obey them.

- **What a review found.** The re-review of the first fix round of the stage runs (Task 9) set `remote.owner.uploadpack` in the clone's configuration. It ran an arbitrary command during the CLI's own `git fetch`, in the CLI's environment and outside any agent's fence.
- **The same class.** `core.fsmonitor`, `core.hooksPath` or a file in `.git/hooks`, and `url.*.insteadOf` act the same way: the CLI's git runs them during `status`, `merge`, `worktree add`, the spec commit and the move to ongoing. The CLI neutralises replace refs and grafts (EC-32) and the configuration of the user and the repository for the reads it parses (EC-12), and nothing else of the clone's local configuration.
- **Label.** Found by a review, reproduced in scratch (`local`). It is not fixed in P2.
- **What closes it.** P1's spike S2 must show a fence that keeps agents from writing the clone's `.git/config`, `.git/hooks` and `info/`; or the agents get clones of their own, which is P4's work. No unattended run that does product work comes before that (design, build order step 4).
- **Related and also open for P1 S2 and P4.** Every worktree can write the clone's refs (`factory/next`, `refs/remotes/owner/*`, `refs/replace`) and `info/grafts`. The CLI trusts none of them for a decision of security (EC-31 to EC-33). The fence must also keep agents from writing the configuration files and the check records in the data directory, which the CLI's gates trust (EC-27).

## Context

[The design](../00-brainstorming/2026-12-20-factory-design.md) describes an autonomous development system that this repository offers next to the web app skeleton: the owner writes ideas down and answers an interview, and agents plan, build, check, review and merge each feature into a local branch, `factory/next`, for the owner's review each morning. The owner approved it on 2026-12-21. [The roadmap](../01-plans/2026-12-21-factory-roadmap.md) orders its build into phases P1 to P7.

P2, the first phase to land code, is the `factory` command line's core in `tools/factory/`: the data directory, the configuration, the intake of specs, registration, locks, recorded checks, lessons, the state machine of a feature and its stage runs, and `factory doctor`. It is template-only. The specification gains §24, the requirements for the whole design, and a table in §21 that says which ones P2 verified.

Rules for reading this record:

- **Labels.**
  - D1 to D10 are the owner's decisions, in the design's own numbering.
  - DC-n are the calls the design marks as its own, in the order of its list "Calls I made, for the owner to check".
  - PC-n are the calls P2's plan made.
  - EC-n are the rulings made while building P2. Each says what the owner or the next phase sees, the file list or an interface that differs from the plan, or a security property. They are numbered so that each can be confirmed or reversed alone, as in "EC-10". Reversing one is a normal change, and the item names the code that carries it.
  - None is a requirement identifier.
- **Evidence.** All of it is `local`. No Claude Code session, provider account or remote was involved, and nothing was pushed. The spikes of P1 have not run. What an item calls NOT RUN or NOT VERIFIED stays so; a confirmation records a decision, not a verification.
- **The number.** The highest ADR on `main` and on the `composable-integrations` branch is 0006, read through git references without checking that branch out. That branch's plan reserves 0007, so this record is 0008. If that branch drops its ADR, the gap stays.

## Decisions by the owner

Decided. Dates are those of the design; times are given where it gives them.

| | Decision | Date |
|---|---|---|
| D1 | Build the factory in this repository, as an additional tool. The repository provides the web app skeleton, the multi-agent system and the autonomous development system, each usable alone, and any agent with access to it can set them up in any repository, new or old. It replaces "a standalone tool in its own repository". | 2026-12-20, 23:27 |
| D2 | A finished feature merges automatically into a local integration branch, `factory/next`. Each morning the owner reviews the batch and moves `main` forward. Push and pull requests stay off. | 2026-12-20 |
| D3 | It runs 24/7 until 99% of the quota is used. | 2026-12-20 |
| D4 | Guess small, stop for big: decide and log what is cheap to undo; park the feature and notify the owner when the answer would change what gets built or touches auth, payments, database migrations or deleting data (D8 narrows that list). Other features keep running. | 2026-12-20 |
| D5 | Architecture B: one conductor Claude session that runs saved workflows and is kept going by `/loop`. | 2026-12-20 |
| D6 | Claude Code runs it; any agent can install it. | 2026-12-20, 23:38 |
| D7 | The design is the handoff, approved before any code. | 2026-12-20; approved 2026-12-21 |
| D8 | Of auth, payments and migrations, only risky changes park: a change to existing schema or data, a change to sign-in, roles or tenancy, and a change to how billing behaves. What is new and additive is decided and logged. | 2026-12-20, 23:59 |
| D9 | "The multi-agent system" means both: the stages on demand (v1) and the repository-wide improvement program (right after v1). | 2026-12-20, 23:59 |
| D10 | A sandbox is required: unattended runs happen only inside a fence. If the Bash sandbox cannot run the repository's checks, a separate macOS user for the factory comes first. | 2026-12-20, 23:59 |

## Adopted by delegation

`OPEN` until the owner confirms them.

### The design's calls (DC)

These are the design's "Calls I made, for the owner to check". P2 built none of the loop, the plugin or the fence yet; those are the calls the later phases carry out, and P2's code follows the ones about data, configuration, models and limits.

1. **DC-1, location.** The source lives in `tools/factory/`, with the marketplace manifest at the repository's root. Runtime data lives under `~/Developer/factory-data/`, outside iCloud and outside every repository.
2. **DC-2, packaging.** A Claude Code plugin plus a Node command line.
3. **DC-3, installing.** By reference through the plugin marketplace. Adopters' apps carry no copy, `pnpm init-template` treats the factory as template-only, and `--with factory` registers a new app instead of copying the factory into it.
4. **DC-4, "multi-agent system".** Read as the factory's stages used on demand (`/factory:plan`, `/factory:review`, `/factory:run`, `/factory:retro`). "Autonomous development system" is those plus the 24/7 conductor.
5. **DC-5, the conductor.** One for each repository, in a clone the factory owns, started without the owner's user settings and plugins.
6. **DC-6, the host.** An interactive session inside GNU screen is preferred over `claude --bg`; spike S1 decides.
7. **DC-7, configuration and lessons.** In the data directory by default, so a repository needs no change to start; a committed `.factory/` is optional and takes precedence.
8. **DC-8, models.** The design's table: Sonnet 5.5 for the conductor, builders and fixers; Opus 5.5 for the planner, reviewers and retro, and for verifiers at maximum effort.
9. **DC-9, parallel work.** Two features and one heavy job at a time; within one feature, tasks run one after another in v1.
10. **DC-10, rounds.** Plan review, three rounds. Review, up to five, ending after two dry rounds. Fixes, two attempts in build and three in verify.
11. **DC-11, the park list.** A new runtime dependency parks, in addition to D4's list.
12. **DC-12, restarts.** The conductor restarts about every 12 hours.
13. **DC-13, conflicts.** A conflict with the owner's own commits parks; no agent resolves it.
14. **DC-14, product mode in v1.** Built late, with its own acceptance criterion. Until composable-integrations lands it creates apps with every integration kept, then uses `--with`.
15. **DC-15, reject.** Rejecting a feature also reverts the features that depend on it.
16. **DC-16, the morning review.** Named `/factory:morning`, so that `/factory:review` can be the on-demand review.
17. **DC-17, the improvement program's topics for this repository.** The nine topics of the December 2026 program: architecture, API, security, auth, data, web, operations, quality and MCP.
18. **DC-18, the fence.** Writes go only to the clone, the worktrees, the data directory and temporary folders. The network reaches only registries and the local database. The owner's credentials are out of reach. In the fallback, a `factory` macOS user signs in with a long-lived subscription token.

### P2's own calls (PC)

1. **PC-1, the data directory.** `FACTORY_HOME` defaults to `~/Developer/factory-data`. A relative path, a folder a cloud service syncs (checked by path and by the file-provider attribute, through links) and a folder inside a git work tree are refused. (`lib/paths.mjs`)
2. **PC-2, models.** The models are named by their full IDs (`claude-sonnet-5-5`, `claude-opus-5-5` and `claude-haiku-5-5`), and a `runner` role exists for an agent that only runs a CLI command (Haiku, low effort). The defaults are the design's table; a repository's configuration may override each role. (`lib/config.mjs`)
3. **PC-3, the digest.** A stage result carries an FNV-1a digest (32 bits, over the UTF-16 code units of the result's JSON text) of what its workflow produced, and the CLI refuses a result that does not match. P3's workflows inline the same function. It guards against a result changed after its workflow produced it; it is not a signature, and anything able to write the result can also compute it. (`lib/digest.mjs`)
4. **PC-4, approval.** A stage counts as approved only when the CLI itself recorded a passing check of the commit approved. Which kinds of check count: quick or full for build, full for verify. (`lib/checks.mjs`, `lib/runs.mjs`)
5. **PC-5, the lessons file.** One Markdown file with a header line, `<!-- factory-lessons v1 retros: <n> -->`, and a `## L-0007: <title>` section for each lesson, with fixed bullets (what, why, rule, detect, tags, globs, evidence, count, last seen, last retro, status, and optionally a check). The brief holds at most 15, a lesson seen three times gets a proposed check, a lesson unseen for 20 retros retires, and the active store is capped at 100. (`lib/lessons.mjs`)
6. **PC-6, stage folders.** When a repository's configuration names none, the default stage folders are `docs/factory/00-intake` to `04-archive` and the evidence folder `docs/factory/evidence`. When `dev-docs/00-brainstorming` exists, as it does here, the proposal uses `dev-docs/00-brainstorming` to `04-archive` and `dev-docs/evidence`.

### P2 execution calls (EC)

#### Intake, configuration and the proposal

1. **EC-1, precedence.** A repository's configuration comes from the first source that exists and never from several layered: the clone's committed `.factory/config.json`, else the data directory's file, else the proposal read from the repository's files. It is laid over fixed defaults: push off, the default park list, timeouts of 30 minutes for quick and 90 for full checks, two features, and nothing else set. Objects merge and arrays replace, so a partial file works and a key left out stays out. (`lib/config.mjs`)
2. **EC-2, rules.** The proposal's `rules` skips folders named `templates`, `fixtures` or `examples`, besides `node_modules`, `.git` and dot folders. This repository's proposal lists `AGENTS.md` and `apps/web/AGENTS.md`, not the adopter's copy of the file under `scripts/templates/`. A real rules file in such a folder needs `--set`.
3. **EC-3, npm.** A repository with a `package.json` and no lockfile gets the setup `npm install`, because `npm ci` fails without one.
4. **EC-4, criteria.** A criterion line may put its punctuation inside the bold (`**AC-1:**`), the common Markdown form, as well as outside it. Every form the plan's pattern accepted still matches. (`lib/intake.mjs`)

#### Registration and the clone

5. **EC-5, an unregistered checkout.** `factory feature create` on a checkout that is not registered stores an entry with `registered: false` and makes the clone then, and prints a notice every time that the repository is not registered and its configuration is a proposal. `listRepos` lists registered repositories only. A checkout whose derived name another checkout holds is refused before anything is written, so one repository's registration is never replaced by another's. (`lib/repos.mjs`, `lib/commands/feature.mjs`)
6. **EC-6, the owner's git data.** `factory init` writes nothing in the checkout's `.git` except the `factory` remote. Every git read there uses `--no-optional-locks`. The stored checkout path is the real path of its top level.
7. **EC-7, the committed configuration.** Before any write, and with `--dry-run` too, `init` refuses when the checkout's working-tree `.factory/config.json` and the one committed on the main branch disagree (one present without the other, or different bytes). The clone is made from the main branch, so the configuration `init` validates must be the one the clone will hold.
8. **EC-8, worktree removal.** `removeWorktree` refuses a worktree with uncommitted or untracked changes unless it is forced, because losing an agent's uncommitted work should be a choice. No P2 command calls it.
9. **EC-9, branches and tags.** A main branch name, detected or given, must pass `git check-ref-format` and may not start with `-`. Every git command names a branch by its full ref and puts `--end-of-options` before revisions, because a short name resolves to a tag before a branch. The checkout's `factory` remote is added with `--no-tags`, and `init` sets that on an existing one, so a tag made in the clone never reaches the owner's checkout through a fetch.
10. **EC-10, the clone's contents.** The clone is made with `git --no-optional-locks clone --no-local --single-branch --origin owner --branch <main> -- <checkout> <clone>`. Only the main branch's committed history reaches it, so nothing staged and then reset, stashed, on another branch or unreachable in the checkout can be read in the clone. This replaces the plans' `git clone --no-hardlinks`, which copied every object (a deviation from the plans of P1 and P2, noted in both). The first clone of a large repository is slower, and a feature that reviews the owner's branch fetches it explicitly.
11. **EC-11, stage folders and `.git`.** A stage path with a `.git` segment, in any letter case, is refused by the configuration's validation. A stage whose nearest existing real path lies inside the checkout's git directories, through any link, is refused before `init` writes anything.
12. **EC-12, git reads.** Every git read whose output the CLI parses is independent of the user's and the repository's configuration: `status --porcelain --untracked-files=normal --ignore-submodules=none`, `log --no-show-signature --no-color`, `diff --no-relative --no-ext-diff --no-color`, with `-z` where paths are parsed. The tests run them under a hostile global configuration. (`lib/git.mjs`)
13. **EC-13, the clone's main.** On an existing clone, `init` and every stage start fetch the owner's main branch and fast-forward the clone's main, its working tree included, because that working tree is where the committed configuration is read. A clone main that cannot fast-forward is an error. The commit it moves to is the one the owner's checkout has (EC-31).

#### Locks, checks and processes

14. **EC-14, machine and boot.** A lock's record also holds a machine ID (a random UUID kept once in `<data directory>/machine-id`, never a hardware identifier) and the boot ID (Linux `boot_id`; macOS `kern.bootsessionuuid`; null where unavailable). A holder on this machine from another boot is stale without a pid check, because its processes ended at the reboot and pids are reused. A holder whose host name changed but whose machine ID is ours is judged by its pid. A data directory used by two machines at once is unsupported. (`lib/locks.mjs`)
15. **EC-15, children and signals.** The record lists the processes the holder started under the lock. A holder is stale only when its own pid and every recorded child, as a process group, are gone, so an orphaned check keeps its lock and two heavy checks never overlap. `factory lock` and a recorded check pass SIGINT, SIGTERM and SIGHUP on to the child's process group, wait out the grace period, release the lock, and exit with 128 plus the signal number; the check is recorded as failed with that signal.
16. **EC-16, leftovers.** When a check's shell ends, what is left of its process group is stopped (SIGTERM, then SIGKILL after the grace period) before the record is written and the lock released. The record's status follows the shell's own exit status. A check that depends on a background process outliving it loses it.
17. **EC-17, one supervisor.** One helper, `lib/proc.mjs` (a file the plan did not list), supervises the processes of checks, `factory lock`, `factory exec` and `services.up`; none repeats its steps.
18. **EC-18, `factory exec`.** It needs the feature's worktree but not an active run. It passes the child's output through to the CLI's own streams, reads no input, and exits with the child's status (128 plus the signal number when killed). (`lib/commands/exec.mjs`)
19. **EC-19, `services.up`.** It runs in a process group of its own, through the same helper, with the timeout of the check it comes before (`timeouts.quick` or `timeouts.full` minutes; `exec` uses the quick one). It leaves the services it started running when it returns in time. On a timeout the group is stopped, and the check or `exec` fails and gives the log's path, so a start that never returns cannot hold a stage forever.

#### Lessons

20. **EC-20, idempotence.** Merging is idempotent for each feature. A candidate whose evidence entry (`<feature id>#<evidence key>`) already exists anywhere in its store is skipped: it bumps no lesson and adds none. A re-run, or a retry after the first store was written and the second failed, changes nothing already written.
21. **EC-21, committed lessons.** A committed lessons store (the clone's `.factory/lessons.md`) is read and never written by `factory lessons merge`. A merge whose input holds repository-scope candidates, while the repository's store is committed, is refused before anything is written; the hint says committed lessons change on a branch the owner reviews. Global and data-directory merges work. Until P3 decides the route, a repository that commits its lessons gains no repository-scope lessons automatically.
22. **EC-22, merge input.** `factory lessons merge` reads JSON from a file or standard input: `{candidates: [...]}`, the shape of P3's extractor result, or a bare array. It checks every candidate before taking a lock or writing. Each value is trimmed, then refused when a line terminator remains inside, when the text is not well-formed, or when a required value is empty. A failure names the candidate's index and field and writes nothing. A value that did not read back would corrupt the store for every later reader, so P3 must hand over one-line text.
23. **EC-23, the commands.** For each store that receives candidates, under its lock: read, merge, retire and one atomic write; the thresholds and the cap come from the global configuration, and "today" is the UTC date of the command's clock. `lessons brief` ranks the repository's and the global lessons together, each tagged with its scope, the repository's first on a full tie. `lessons list` lists one store, all statuses. A repository root that exists and is not the repository's clone is an error. A stage's arguments reuse the same loading, and `lessons.ids` holds the names the brief prints (`L-0004`, `L-0002 (global)`), because the two stores' IDs collide and P3 counts repeats by the name a reviewer reports.
24. **EC-24, retros.** A retro is counted where a merge touched the store, not for every feature: a feature whose retro brings a store nothing does not count there. In a store that rarely receives candidates, lessons retire later than after 20 features; the cap still bounds it.

#### Records and stage runs

25. **EC-25, kinds and answers.** A record of kind review may start only the review stage, and a record of kind feature never reaches `reviewed`. `factory answer` takes `{answers: [{questionId: "Q-1", answer: "..."}]}`, the shape P3's skills write.
26. **EC-26, plan.json.** The plan stage never reads `plan.json`, so it can start over a broken one (the plan stage is where a bad plan is put right). Build needs it: a `plan.json` that is missing, is not a plan or is a link refuses build's start and sends the owner to the branch. Verify, review, retro and merge take the plan's files as paths when it reads as a plan, else the spec's paths, since they use it only to rank lessons.

#### Security hardening that P2's reviews added

Most were found by a review of P2's code, an automated security review among them, and reproduced in scratch (`local`) before they were ruled; the clone lock (EC-35) came from an implementer's report of concurrent starts. A test pins each one. They concern what an agent can write in the shared clone and its worktrees, and what the CLI's gates may trust; [the open finding](#open-security-finding-not-fixed-in-p2) is the path that stays.

27. **EC-27, configuration only from the owner's trees.** The configuration, which decides what passes a check, is read only from the owner's checkout or the repository's clone, never from a worktree. A `root` inside the data directory, other than the clone itself, is refused; the test is by file identity (device and inode), so letter case, Unicode normalisation and links cannot get around it. The committed file is read only when `.factory` is a real folder and `config.json` a real file, through the resolved root. (`lib/config.mjs`)
28. **EC-28, D8's floor.** A configuration may add to the park list but may not drop D8's three items: a change to existing schema or data, to sign-in, roles or tenancy, and to how billing behaves.
29. **EC-29, the factory's own configuration.** Recording an approved result is refused for a feature (a review record is exempt) whose branch changes anything under `.factory/`: the pathspec ignores letter case, so a link or `.FACTORY/` counts too. The factory's configuration is the owner's, so such a change parks. A feature that must change it always parks.
30. **EC-30, the environment of commands.** `env` in a configuration may not set a name that is not an identifier or that changes how commands, interpreters, git or Docker load: `PATH`, `HOME`, `IFS`, `NODE_OPTIONS`, `PYTHONPATH`, the `LD_`, `DYLD_`, `GIT_`, `DOCKER_`, `npm_config_`, `XDG_`, `YARN_`, `COREPACK_` and `UV_` prefixes, and a list of others, compared without regard to case. One test serves the validation and the function that applies `env`, which throws a `FactoryError` naming the variable. The list is hygiene and never complete: the boundary is EC-27 and the fence. An allowlist was rejected, because it would refuse ordinary settings such as `CI`, `PORT` and `E2E_DATABASE_URL`.
31. **EC-31, commits come from the owner's checkout.** `init` and every stage start read the commit they bring the clone to in the owner's checkout (where no agent writes), fetch it, check that the clone holds it, and fast-forward to that ID. A remote-tracking ref in the clone is never read back for a decision, because every worktree can write it. A test points the clone's owner remote at a decoy repository.
32. **EC-32, replace refs and grafts.** Every git call of the CLI runs with `GIT_NO_REPLACE_OBJECTS=1` and `GIT_GRAFT_FILE=/dev/null`, so a replace ref or a graft written in the shared clone cannot change what the CLI's diff and merge-base show. A test hides a `.factory` change behind a replace ref and the approval still refuses it. (`lib/git.mjs`)
33. **EC-33, the base commit and the approved commit.**
    - The feature's base commit is fixed once, when its branch is made at the first start, and kept as `baseSha` in the feature's record: null until then, written only by the CLI under the feature lock. Every later use reads the record: the check of EC-29, the stage arguments' `git.baseSha`, and build's done tasks. `args.json` is the agents' copy of a run's arguments and is never read back for a decision. An approval for a record with no `baseSha` is refused.
    - When the feature's branch is already there at the first start, its base is the merge-base of the branch's tip and the resolved base commit, never the tip; a branch with no history in common with the base refuses the start. Commits another agent planted on the branch become part of the feature's diff, where the check of EC-29 and the reviews see them.
    - An approval resolves the worktree's HEAD once, to a commit ID, and every gate judges that commit. The approved result stores it in the record as `approved[<stage>]`, a map from stage to the commit last approved there, written only by the CLI under the feature lock. P3's merge merges exactly that commit and runs EC-29's check on it again, never a branch ref.
    - `passingCheckFor` takes the commit to judge and the configuration's check commands, and counts a passing record only when its command is the one the configuration now gives for its kind; the configuration is read under the clone lock (EC-35). A check run under another command counts for no approval.
34. **EC-34, lock takeovers.** A takeover of a stale lock goes through a guard folder (`<name>.lock.guard`) and re-reads the lock's token under it, so a live lock is never moved aside and two processes never hold one lock; a dead guard is moved to a name of its token. A reader retries a lock folder that exists with no record yet. An investigation of a flaky test reproduced two holders of one lock when several processes took over a stale one at once. The stale folders it keeps (`.stale-*`, `.guard.stale-*`) are never removed; a cleanup belongs to P4's operations. (`lib/locks.mjs`)
35. **EC-35, the clone lock.** The steps that write the clone's shared state run under the lock `clone-<repo>` (a wait of up to 10 minutes, since a fetch or a checkout can take minutes): a stage start's fetch, fast-forward, branch and worktree; `init`'s clone steps; and a feature's on-demand clone. A check, `exec` and `record` read the committed configuration under it, for the read only. The conductor starts features of one repository in parallel, and the clone's refs and main working tree are shared.
36. **EC-36, glob matching.** `matchGlob(glob, path)` replaces the plan's `globToRegExp` (a deviation from the P2 plan, noted there). No regular expression is built from a glob: the match is a wildcard match with one backtrack point, linear in pattern times text. A review reproduced the cost of the regular expression, which grew about tenfold for each `*` (about two seconds at six stars against 60 characters), and lessons' globs come from agents' candidates and from a repository's committed lessons. A hung brief would stop the conductor before every stage. A trailing `**` needs one or more segments below it.

#### Doctor, the launcher and adopters' copies

37. **EC-37, doctor.** It reads its probes from the context (default: `process.versions.node`, a search of `PATH`, argument-array subprocesses with a 15-second limit, `CLAUDE_CONFIG_DIR` else `~/.claude`) and puts every fix in the check's `fix` text, quoted so that a path with a space or an apostrophe pastes. The Claude Code sign-in check reads only whether it is signed in and the subscription type, and no output or error text of `claude` reaches any output. The plugin check takes the first, sorted `factory@*` key of `installed_plugins.json`. Doctor writes nothing. The fix for a clone whose `owner` remote points elsewhere is `git -C '<clone>' remote set-url owner '<checkout>'` (a missing clone keeps `factory init`, which refuses a clone of another checkout); for a missing remote it is `git -C '<checkout>' remote add --no-tags factory '<clone>'`, which also satisfies EC-9 (the plan's text, without `--no-tags`, predates it). (`lib/doctor.mjs`)
38. **EC-38, the launcher.** `factory shim` writes `#!/bin/sh` and the marker line `# factory shim v1`; it resolves the installed plugin's `bin/factory.mjs` at each run, with the config folder passed as an argument and never inside the script's JavaScript, or, with `--dev`, runs the CLI that wrote it. It refuses to overwrite a link, a file that is not regular, and a file without the marker, and writes by temporary file, mode 755 and rename.
39. **EC-39, adopters' copies.** `pnpm verify` lists the step `factory-tests` only when `tools/factory` exists, and `pnpm init-template` drops the root script `test:factory`, because an adopter's copy that kept the step would report it PASS with no test. `.github/CODEOWNERS` gains the rule `/tools/factory/` (CI runs that code through `pnpm verify`, the reason SEC-12 names `scripts/`); `init-template` drops a rule whose target it removed. The rule for `.claude-plugin/` comes with P3, which adds that folder; the guides name `tools/factory/` only. (`scripts/lib/template.mjs`, `scripts/lib/verify.mjs`, `scripts/init-template.mjs`)

## Consequences

- **The specification.** §24 holds FAC-01 to FAC-24 for the whole design, and a new table at the end of §21 holds their status after P2: four PASS (local), six PARTIAL and fourteen NOT VERIFIED. Each later phase moves its own rows. The SEC-12 row counts 15 code-owner paths now. §0.4 lists the design, the plans, `tools/factory/` and this record.
- **What runs.** `pnpm verify` gains the step `factory-tests` (which also runs in CI's web job). Nothing of the factory writes anywhere until the owner runs `factory init` for a repository, and that command writes in the owner's checkout the `factory` remote and any missing stage folders, and creates the data directory. Nothing pushes. No command of P2 contacts a provider account.
- **What stays open.** DEC-001, DEC-006, DEC-013, DEC-014 and DEC-015 stay `OPEN`, and so do the sections of ADR-0004 and ADR-0006. The items above stay `OPEN` too; the owner confirms them, or reverses any one, as a normal change.
- **Costs the items carry.** A feature that must change `.factory/` always parks (EC-29). D8's three parked changes cannot be configured away (EC-28). A first clone of a large repository is slower (EC-10). A repository that commits its lessons gains none automatically until P3 settles the route (EC-21). A check that relies on a background process outliving it loses it (EC-16). The digest guards against accident, not against an agent that writes results (PC-3).
- **Follow-ups the later phases carry.**
  1. P1 S2 and P4: the fence and the shared clone (see [the open finding](#open-security-finding-not-fixed-in-p2)).
  2. P3: the merge stage merges exactly `approved[<stage>]`, runs EC-29's check on it again, and keeps the last `factory/next` tip the factory wrote, so that it refuses to merge, or alerts the owner, when the branch moved otherwise. A branch based on another branch of the owner's is fetched where the branch is made, and P3 fetches what it reads.
  3. P3: lesson text comes from agents' candidates and enters later agents' briefs. P3 bounds what a lesson may say (no rule that weakens a check) or shows new lessons in the morning review.
  4. P3: `factory exec` takes no heavy lock, so an agent's heavy command can overlap another feature's heavy check; P3 decides whether it should. The plugin check of `factory doctor` does not yet look for `<installPath>/bin/factory.mjs`, as the launcher does. `tools/factory/INSTALL.md`, which `doctor` and the launcher name, is created in P3. `createFeature` takes a ready spec only; P3's review start extends it.
  5. P4: the factory's own commits run under the owner's global git configuration, which may sign commits or run hooks; P4 decides with the owner what they do.
  6. P4: a watchdog for a check orphaned by a kill, and a cleanup of the lock records of EC-34.
- **Numbering.** This record is 0008 because the `composable-integrations` branch plans 0007.

## Open for the owner

1. **Confirm or reverse the items adopted by delegation**, one by one: DC-1 to DC-18, PC-1 to PC-6 and EC-1 to EC-39. Until confirmed, each stays `OPEN` and stands as built.
2. **The route for the open security finding** is settled when P1's spike S2 reports (roadmap, checkpoint 1): a fence that keeps agents from writing the shared clone's git configuration, or clones of their own for each agent (P4). If S2 rules the sandbox out, the fallback fence needs the owner's admin rights once. None is built, and nothing unattended runs before one is.
3. **Decide whether the factory's own commits sign and which hooks run** (follow-up 5), before P4's first unattended night.
4. **Owner steps that are not decisions.**
   - The factory has not run against the owner's checkout. `factory init` for this repository is the owner's to run: it creates the data directory, adds the `factory` remote to the checkout and creates any missing stage folders. [The evidence record](../evidence/2026-12-21-factory-p2-cli-core.md#the-proposal-for-this-repository-dry-run) holds the read-only proposal.
   - The tests ran on Node 25 (macOS) and Node 24 (Linux, in a throwaway container); none ran on Node 22.12, the engines floor.
   - The Linux runs pulled the image `node:24-slim`; `docker rmi node:24-slim` removes it, if nothing else uses it.
