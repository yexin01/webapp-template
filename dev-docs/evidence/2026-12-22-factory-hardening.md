# Evidence: The Factory's Hardening, and the Proof of Its Fence (2026-12-22)

| Field | Value |
|---|---|
| Scope | The security finding that phase P2 left open, closed in `tools/factory/`; the fence of the commands that the CLI runs, proven with this repository's own checks; the owner's answers of 2026-12-22 to [ADR-0007](../adr/0007-composable-integrations.md#the-owners-answers-of-2026-12-22) and [ADR-0008](../adr/0008-factory.md#the-owners-answers-of-2026-12-22), and the one code change they ask of the packs (the `.badge-pro` styles leave with the pack `stripe`) |
| Requirement IDs | FAC-04, FAC-12, FAC-14, FAC-15, FAC-19, FAC-21 ([§21](../engineering-implementation-plan.md#developer-system-factory)); REPO-14 |
| Date | 2026-12-22 |
| Commit | Branch `factory-hardening`, from `main` at `f9601fa`. Which tree each run saw is with the run |
| Integration mode | `local`: one machine, git repositories and data directories made for the purpose, a PostgreSQL container of its own. No Claude Code session, no provider account |
| Remote actions | None: nothing was pushed, published or deployed. Reads only: the package registries (`pnpm bootstrap` and the dependency audits), and requests to `example.com` and `registry.npmjs.org` as probes of the fence |
| Environment | macOS 26.6.2 (25G83), Node 25.8.2, pnpm 10.34.9, Docker 29.8.0. `gitleaks` is not installed |
| Limitations | See [Not run](#not-run) |

`local` marks a run on one machine against local services. `NOT RUN` marks a check that exists and was not run.

## The finding, attacked again before the change

Against P2's code, in scratch repositories (`local`). Each row is a command of the agent's, or a file, that the CLI outside any fence obeyed.

| Attack | Result against P2's code |
|---|---|
| A clean filter in the clone's shared configuration, assigned in `.gitattributes` | The agent's command ran during the CLI's `git status` |
| A worktree's `.git` file pointed at another repository | The agent's command ran |
| A submodule with a configuration of its own | The agent's command ran |
| An object fetched on demand from a remote the agent named (`ext::`) | The agent's command ran |
| An exclude file in the clone's `info/` | A new file was hidden from the check |
| A forged index | Not reproduced in the form tried; the new tests cover it all the same |

Each is now a test in `tools/factory/tests/git-untrusted.test.mjs`, and each passes. How it was closed: [ADR-0008](../adr/0008-factory.md#the-security-finding-of-p2-and-how-it-was-closed), HC-1 to HC-7.

## The fence against the real checks

**The setting.** A clone of this branch's working tree (snapshot `145c466`, before the last edits to the styles and the fence) stood in for an owner's checkout. `factory init` registered it in a data directory of its own under `~/Developer/`. A feature was created and its plan stage started, so that every command below ran where an agent's commands run: in the feature's worktree, through the CLI, in the sandbox that the CLI makes for it. The configuration was the one `factory init` proposed, plus a database of its own (Compose project `factory-fence-proof`, port 54339) as this repository's guide asks. `fence.hosts` held the proposal's three registries (`registry.npmjs.org`, `pypi.org`, `files.pythonhosted.org`), and nothing was added to it.

| Run | Command | Result |
|---|---|---|
| Setup, with empty caches | `pnpm bootstrap`, by `factory run start` | PASS in 44 s |
| Quick check | `pnpm verify:quick`, by `factory check --kind quick` | PASS in 310 s: API 5093 passed, 9 skipped (the Stripe sandbox suite, which needs its own flag); web 2039 passed |
| Full check | `pnpm verify`, by `factory check --kind full` | NOT RUN yet on the final code |

**What the first try found.** The steps that the quick check leaves out ran once before the full check, through `factory exec`. Two failed.

- `api-audit`: macOS's `mktemp` ignores `TMPDIR` and uses the user's own temporary folder under `/var/folders`, which the fence refuses. When the two system services that name that folder are out of reach, `mktemp` falls back to `TMPDIR`. The fence no longer offers them, and `fence.test.mjs` checks `mktemp`.
- `new-module`: the step refuses a file that git neither tracks nor ignores, and one of the probes below had left such a file in the worktree. The file was removed. Nothing in the fence was at fault.

### Probes from inside

43 probes ran by `factory exec` in the fence, and the same script ran outside it as the control. Inside, the script tried to open each file and printed only whether it could. Outside, it tested only the permission, so no credential was read.

| What a command in the fence tried | Inside | Outside |
|---|---|---|
| Write: the owner's home and checkout; the clone's working tree, configuration, hooks, `info/exclude` and refs; the repository's configuration, `repo.json`, `state.json`, `args.json`, a check's record and a new one; Claude Code's plugins folder and settings (15 probes) | all BLOCKED | all possible |
| Read: the owner's checkout, the clone, `state.json`; `~/.ssh`; the sign-ins of `gh`, Vercel, Docker and npm; `~/.gitconfig`, `~/.claude.json`, `~/.claude/settings.json`, the shell's history (12 probes) | all BLOCKED | all possible |
| Reach: `example.com` with and without the proxy, `registry.npmjs.org` without the proxy, a name server, another program's database on port 55432, `docker ps` and both Docker sockets (8 probes) | all BLOCKED | all possible |
| Ask the system: the metadata of Claude Code's keychain item, a signal to a process outside, the list of processes (3 probes) | all BLOCKED | all possible |
| Controls that must work: write the worktree, `registry.npmjs.org` through the proxy, the factory's database on port 54339 (3 probes) | all possible | all possible |
| `~/.netrc` and `~/.aws/credentials` (2 probes) | NOT RUN: neither file exists on this machine | |

`git credential fill` was NOT RUN, because its output is a credential.

## The checks of the branch

NOT RUN yet on the final code.

## Not run

- **Everything that needs a Claude Code session** ([P1](../01-plans/2026-12-21-factory-p1-spikes.md)): S1; F1 to F9 and F12 of S2; the sandbox of an agent's own session; "retry without the sandbox". No agent was started by the factory.
- **The secret scan in the fence.** `gitleaks` is not installed on this machine, and the fence keeps out Docker, which the other scanner needs. `pnpm verify` reported its two secret steps as SKIPPED.
- **Linux.** The fence exists only on macOS. That the CLI refuses to run a repository's commands elsewhere is tested by naming another platform, not on one.
- **`factory init` on the owner's checkout.** It is the owner's to run.
- **The remote CI.** This branch was not pushed.
