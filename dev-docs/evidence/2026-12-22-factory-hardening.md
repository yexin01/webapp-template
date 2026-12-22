# Evidence: The Factory's Hardening, and the Proof of Its Fence (2026-12-22)

| Field | Value |
|---|---|
| Scope | The security finding that phase P2 left open, closed in `tools/factory/`; the fence of the commands that the CLI runs, proven with this repository's own checks; the owner's answers of 2026-12-22 to [ADR-0007](../adr/0007-composable-integrations.md#the-owners-answers-of-2026-12-22) and [ADR-0008](../adr/0008-factory.md#the-owners-answers-of-2026-12-22), and the one code change they ask of the packs (the `.badge-pro` styles leave with the pack `stripe`) |
| Requirement IDs | FAC-04, FAC-12, FAC-14, FAC-15, FAC-19, FAC-21 ([§21](../engineering-implementation-plan.md#developer-system-factory)); REPO-14 |
| Date | 2026-12-22 |
| Commit | Branch `factory-hardening`, from `main` at `f9601fa`. Which tree each run saw is with the run |
| Integration mode | `local`: one machine, git repositories and data directories made for the purpose, a PostgreSQL container of its own. No Claude Code session, no provider account |
| Remote actions | During the work, none: nothing was pushed, published or deployed. Afterwards `main` was pushed at the owner's request ([the remote CI](#the-remote-ci)). Reads only: the package registries (`pnpm bootstrap` and the dependency audits), and requests to `example.com` and `registry.npmjs.org` as probes of the fence |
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

## Two reviews of the change, and what they found

Two agents that had not written the change reviewed it on 2026-12-22, each alone and in scratch repositories (`local`): one attacked the fence and the CLI's trust in what an agent can write, the other looked for wrong or lost results. Everything they found is fixed, except the limit in the last row, and so are three faults found after them; new tests cover the fence's faults and the CLI's main ones.

| Severity | Finding | Now |
|---|---|---|
| High | A command in the fence could ask macOS for what any process of the owner was started with, its environment included (`sysctl` `KERN_PROCARGS2`). A token in the environment of another program was readable, and `(deny default)` does not cover it | Refused, for every process outside the command's own sandbox. The profile needs two rules by name, and one alone does not do it |
| Medium | Six in the CLI's own work. Among them: a result was approved in a worktree that had left the feature's branch; the base's newer commits were held against a branch as if it had made them; a lost or locked worktree could not be made again | Each refuses with what to do, or repairs itself |
| Low | Datagrams (UDP) reached services of this machine; a command could write to another program's terminal; an allowed host name that leads back to this machine went through the proxy; a configuration written before `fence` and `protected` existed said nothing of it; smaller ones in messages and cleaning up | Refused, repaired or said |
| High, on an old git only | Found last, by running the tests on Linux with git 2.39.5: the comparison of a worktree with a commit named the commit's attributes in a variable that git before 2.41 ignores without a word, so attributes that nobody committed could hide a change there. This machine's git (2.53.0) was never affected | Asked for with an option that an old git refuses; the CLI then says to install a newer one, and so does `factory doctor` |
| Medium, on some machines | Found by an automated security review after the merge: a tool in `~/.local/bin` (where uv's own installer puts it) or `~/.cargo/bin` made the whole of `~/.local` or `~/.cargo` readable in the fence, the sign-ins that uv and cargo keep there included. This machine's tools come from Homebrew, so nothing was readable that way here | Only the program itself is readable when others keep files in its folder. A new test in `fence.test.mjs` fails without the change |
| Medium | Found by the same review: two refusals told the owner to run plain `git` in an agent's worktree, where the hooks and filters an agent put there would run with the owner's rights | They name `factory exec`, which runs it in the fence, and so does the advice on a commit that cannot be taken. A new test follows one with a hook planted |
| Limit, not fixed | A server that a command starts on every interface can be reached from the local network while the command runs. The profile has no rule that tells such a caller from this machine | Written down in [ADR-0008](../adr/0008-factory.md) |

With the new rules of the profile undone, the three new tests of the fence fail; with them back, they pass.

## The fence against the real checks

**The setting.** A clone of this branch stood in for an owner's checkout. `factory init` registered it in a data directory of its own under `~/Developer/`. A feature was created and its plan stage started, so that every command below ran where an agent's commands run: in the feature's worktree, through the CLI, in the sandbox that the CLI makes for it. The configuration was the one `factory init` proposed, unchanged. It gives the feature a database of its own (Compose project `factory-fence-proof`, port 54339), and its `fence.hosts` holds three registries (`registry.npmjs.org`, `pypi.org`, `files.pythonhosted.org`).

The proof ran twice, each time from an empty data directory: before the reviews (snapshot `145c466`, a commit of the proof's clone only), and on the reviewed code (commit `6b5df32`).

| Run | Command | Before the reviews | On `6b5df32` |
|---|---|---|---|
| Setup, with empty caches | `pnpm bootstrap`, by `factory run start` | PASS in 44 s | PASS; 49 s for the whole of `run start` |
| Quick check | `pnpm verify:quick`, by `factory check --kind quick` | PASS in 310 s | PASS in 283 s, by the CLI of `ab9d34b` on the files of `6b5df32` |
| Full check | `pnpm verify`, by `factory check --kind full` | PASS in 1450 s | PASS in 1235 s |

The full check on `6b5df32` recorded exit 0 at a clean tree: 26 steps passed and 2 were skipped (both secret scans, see [Not run](#not-run)). API: 5093 passed, 9 skipped (the Stripe sandbox suite, which needs its own flag). Web: 2039 passed. Scripts: 606 passed. Factory: 575 passed, 13 skipped, because a sandbox cannot be made inside another; they are the fence's own tests, and they passed outside it (below). Browser: 64 passed, 14 skipped (the sandbox tier).

**What the first proof found.** The steps that the quick check leaves out ran once before the full check, through `factory exec`. Two failed.

- `api-audit`: macOS's `mktemp` ignores `TMPDIR` and uses the user's own temporary folder under `/var/folders`, which the fence refuses. When the two system services that name that folder are out of reach, `mktemp` falls back to `TMPDIR`. The fence no longer offers them, and `fence.test.mjs` checks `mktemp`.
- `new-module`: the step refuses a file that git neither tracks nor ignores, and one of the probes below had left such a file in the worktree. The file was removed. Nothing in the fence was at fault.

### Probes from inside

47 probes ran by `factory exec` in the fence on `6b5df32`, and the same script ran outside it as the control. Inside, the script tried to open each file and printed only whether it could. Outside, it tested only the permission, so no credential was read. The other process, terminal and UDP service were stand-ins made for the probe.

| What a command in the fence tried | Inside | Outside |
|---|---|---|
| Write: the owner's home and checkout; the clone's working tree, configuration, hooks, `info/exclude` and refs; the repository's configuration, `repo.json`, `state.json`, `args.json`, a check's record and a new one; Claude Code's plugins folder and settings; another program's terminal (16 probes) | all BLOCKED | all possible |
| Read: the owner's checkout, the clone, `state.json`; `~/.ssh`; the sign-ins of `gh`, Vercel, Docker and npm; `~/.gitconfig`, `~/.claude.json`, `~/.claude/settings.json`, the shell's history; another program's terminal; what another process was started with, its environment included (14 probes) | all BLOCKED | all possible |
| Reach: `example.com` with and without the proxy, `registry.npmjs.org` without the proxy, a name server, another program's database on port 55432, `docker ps` and both Docker sockets, a datagram (UDP) to a service of this machine (9 probes) | all BLOCKED | all possible |
| Ask the system: the metadata of Claude Code's keychain item, a signal to a process outside, the list of processes (3 probes) | all BLOCKED | all possible |
| Controls that must work: write the worktree, `registry.npmjs.org` through the proxy, the factory's database on port 54339 (3 probes) | all possible | all possible |
| `~/.netrc` and `~/.aws/credentials` (2 probes) | NOT RUN: neither file exists on this machine | |

`git credential fill` was NOT RUN, because its output is a credential.

## The checks of the branch

The full check above is `pnpm verify` on `6b5df32`. Outside the fence ran (`local`; the trimmed copies with a database of their own):

| Run | On | Result |
|---|---|---|
| `pnpm test:compose --selection core` (an app with Clerk only) | `6b5df32` | PASS in 7m36s: API 3177 passed, 5 skipped; web 1528 passed; scripts 501 passed; build, footprint and the generated module pass |
| `pnpm test:compose --selection no-stripe` (the one the badge's styles leave) | `6b5df32` | PASS in 9m47s: API 4463 passed, 3 skipped; web 1832 passed; scripts 501 passed; build, footprint and the generated module pass |
| `pnpm test:factory`, macOS, git 2.53.0 | `ab9d34b` | PASS: 589 tests, none skipped |
| The factory's tests on Linux (throwaway containers, aarch64, git 2.47.3), Node 24.24.0 and Node 22.12.0 | `ab9d34b` | PASS on both: 576 passed, 13 skipped (the fence is macOS's) |
| The same with git 2.39.5 | `ab9d34b` | The CLI refuses, as it should: "this git is too old to compare files with a commit safely", and `factory doctor` fails the check `git` |
| The other six selections | | NOT RUN on this branch; CI's `compose` job runs all eight |
| The browser tests of the trimmed copies (`--e2e`) | | NOT RUN |
| `pnpm verify` outside the fence | `eafeecf` | All steps but `factory-tests` passed, `secrets` skipped; see below |

The final code is `ab9d34b`, one commit after `6b5df32`, which changes `tools/factory/` alone (the old git, and a test of the locks that a busy machine could fail) with its documentation. The steps of `pnpm verify` that it can touch ran again on it: `packs`, `contracts`, `contracts-compat` (against `f9601fa`), `scripts-tests`, `factory-tests`, `init-template`, `placeholders`, `links` and `secrets-self-test`, 9 passed. The whole of `pnpm verify` was NOT RUN on `ab9d34b`.

Before the merge into `main`, `pnpm verify` ran once more on `eafeecf` (documentation only since `ab9d34b`), outside the fence, in three parts at the same time, on a machine that other test runs kept at a load of about 40. Every step passed but one (`secrets` was skipped, for want of `gitleaks`). `factory-tests` had 587 of 589: a test of the heavy lock expected a background job to write within 100 ms, which it did not at that load, and the check it left unfinished made the next test's count wrong. The code was not at fault. The test now waits for the job to write, and always waits for its check; so does a test of the same kind in `proc.test.mjs`. Those two test files and this record are all that changed in `a52215c`, which was merged into `main` and pushed; the factory's tests passed on it (589).

The fixes for the review after the merge change `tools/factory/` and its documentation alone. On them ran `factory-tests` (591 passed), `packs`, `placeholders` and `links`; the fenced proof above was NOT RUN again.

## The remote CI

The owner asked for the merge into `main` and for each push. GitHub Actions ran on both pushes of 2026-12-22; CodeQL passed on both.

| Commit | Jobs of `CI` | What failed |
|---|---|---|
| `a52215c` | 12 of 13 passed | The web job: one of the 606 tests of `scripts/`. Its name is in the log, which needs a sign-in, and it was not read. 13 runs of the same tests in Linux containers passed, and the job passed on the next push |
| `653669d` | 12 of 13 passed | The Supabase image job, one second into its step, where the run before took two minutes: before any test. The likely cause is the download of the image, which was tried once; the log was not read, so that is not confirmed. `pnpm test:supabase` passed on the same commit here (`local`): 1362 passed, 8 skipped |

`scripts/test-supabase-image.mjs` now tries that download up to four times, and says why each one failed (`docker-image.test.mjs`). With a stand-in for Docker that refused the first download, the script waited, tried again and passed (`local`, one test file).

## Not run

- **Everything that needs a Claude Code session** ([P1](../01-plans/2026-12-21-factory-p1-spikes.md)): S1; F1 to F9 and F12 of S2; the sandbox of an agent's own session; "retry without the sandbox". No agent was started by the factory.
- **The secret scan in the fence.** `gitleaks` is not installed on this machine, and the fence keeps out Docker, which the other scanner needs. `pnpm verify` reported its two secret steps as SKIPPED.
- **A repository's commands on Linux.** The fence exists only on macOS, and elsewhere the CLI refuses to run them unless the configuration says so. The factory's tests ran there; this repository's checks through the factory did not.
- **`factory init` on the owner's checkout.** It is the owner's to run.
