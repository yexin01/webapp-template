# ADR-0010 — The Integrations Round: More Packs, and a Repository Agents Can Take From

- **Status:** The request is the owner's (2026-12-25). What was built for it, and how, was handed over, so the choices below are **adopted by delegation** and `OPEN` until the owner confirms them (AGENTS.md rule 3; DEC-018 in the specification's register). [Open for the owner](#open-for-the-owner) lists what to confirm.
- **Date:** 2026-12-26
- **Decided by:** The owner asked for the round. Agents chose what to build and its details under the owner's delegation: for each, the most conservative option that still gives a feature that works on the first run, and nothing that a standing decision of the owner excludes.
- **Relates to:**
  - specification §3 (DEC-018), §6 (REPO-15 to REPO-20), §10.10 to §10.16, §13.2 (T-35 to T-43), §21;
  - the plan, [`01-plans/2026-12-26-integrations-round.md`](../01-plans/2026-12-26-integrations-round.md);
  - [ADR-0007](0007-composable-integrations.md), whose packs these are, and [ADR-0009](0009-toolkit-features.md), whose principles they follow (F1 item 4: a feature works on the first run; F3: written for agents that have never seen the repository; F4: plain HTTP behind ports, no framework).
- **Amends:** see each section; a section that changes an earlier requirement or decision says so in its first line.

## Context

On 2026-12-25 the owner wrote (quoted as written):

> "Review this application template with toolkits of any kind pre built and ready to be copied or built together as choosing different modules, and actually improve everything about it. […] Now I want every possible integration and optimization you can do. Especially considering all the integrations and functions any webapp should be able to provide. Search other mcp or toolkits or systems, and take inspiration from them when we can develop them."

> "This repository should be very easy to point to, to any ai coding agent, and it should be easily replicated, downloaded or so on, depending on what they need (which tool or which combo)"

> "After 2 adversarial reviews you can commit and push into main"

The template had been reviewed adversarially the same day ([the record](../evidence/2026-12-25-adversarial-review.md)), so this round adds rather than repairs: what other toolkits ship and this one lacked, and what makes the repository easier to take from.

Rules for reading this record:

- **Labels.** G1 to G12 name the choices; the items under each are numbered, so that each can be confirmed or reversed alone, as in "G3, item 2". The labels are not requirement IDs.
- **Evidence.** All evidence is `mocked` or `local`. No provider was called, and nothing was deployed. A confirmation records a decision, not a verification.
- **What did not change.** The behavior of every earlier integration, the tenancy and authorization rules for a session, and the owner's decisions of §3.

## G1 — What was chosen, and how

1. Two surveys, read on 2026-12-25, chose the work: what SaaS starter kits and backend platforms ship (API keys, a reader for the audit log, feature flags, an operators' console, a public site with what search engines read, containers to host the app oneself), and what makes a repository legible to coding agents and easy to take from (a machine-readable catalogue, a command that takes a feature, skills, a server that answers questions about the toolkit). Most of what the surveys say was read from search results and from the sources' own files on GitHub, not from the vendors' pages; nothing in this record rests on a claim about another product.
2. Every new feature is a pack (REPO-14): an app that leaves it out has no trace of it. None needs a new account, and none adds a dependency unless its section says so.
3. What a standing decision excludes was not built, in any form: [What was not built, on purpose](#what-was-not-built-on-purpose).
4. Two of the packs give operators something new (`flags`, `backoffice`). ADM-02 asks a register entry and approval for any operator capability: DEC-018 is the entry, and both use the operator policy that DEC-014 describes, unchanged.
5. One pack adds a way to authenticate (`api-keys`). AUTH-01 to AUTH-07 are unchanged for sessions; [G2](#g2--api-keys) says what a key is beside them.

## G2 — API keys

*(The `keys` lane fills this section.)*

## G3 — Reading the audit log

*(The `audit` lane fills this section.)*

## G4 — Feature flags

*(The `flags` lane fills this section.)*

## G5 — The operators' console

*(The `backoffice` lane fills this section.)*

## G6 — The public site

*(The `site` lane fills this section.)*

## G7 — Connectors: other systems' tools for the assistant

*(The `connectors` lane fills this section.)*

## G8 — Containers

*(The `docker` lane fills this section.)*

## G9 — The catalogue, `pack:take` and the toolkit's MCP server

*(The `agent-kit` lane fills this section.)*

## G10 — Skills, entry files and a dev container

Adds REPO-18 to REPO-20. For an agent that is pointed at the repository, whatever tool it runs in, and for a contributor who wants the toolchain without installing it.

1. **`AGENTS.md` stays the one source.** Two files only point to it, for tools that do not load it by themselves: `.gemini/settings.json` (`context.fileName`) and `.aider.conf.yml` (`read`). A test holds each to the pointer alone: no hook, command or server. No `CLAUDE.md`, `GEMINI.md`, `.cursor/rules/`, `.github/copilot-instructions.md` or the like ships: each would hide or outrank `AGENTS.md` in some agent, and a test fails on one. Not chosen: a short file per tool (more places to keep true). To reverse: add the file and its name to what the test allows.
2. **The skills are three**, in the Agent Skills format with `name` and `description` alone: `new-app`, `take-feature` and `add-module`. Each says when to use it, the few steps and commands, and where the documents are, and restates no rule. `new-app` and `take-feature` need the template and are its tooling; an app keeps `add-module`. To reverse: delete a skill, or move it between the two groups in `scripts/lib/packs.mjs`.
3. **`.claude/skills/` holds copies of `.agents/skills/`**, which a test holds equal. Not chosen: symbolic links. A checkout on Windows without link support turns a link into a file that holds a path, and a gate that copies the tracked files skips links (`scripts/test-vercel-build.mjs`). The cost: a change to a skill is made twice. To reverse: replace the copies with links and drop the comparison.
4. **`llms.txt` follows revision 2.1 of its proposal** (read 2026-12-26). It names the ways to take a feature and the commands for them, lists every guide and skill (a test fails on a guide it does not list), and calls its last section by what it holds: the revision gives the name `Optional` no meaning any more. The root `AGENTS.md` opens by sending an agent that wants to reuse a feature there. The app's `AGENTS.md` opens with its own counterpart, the features' index and `add-module`, because an app has no `llms.txt`.
5. **The footprint check reads `.gemini/` and "Gemini CLI" as a coding agent**, not as the language-model provider of the `llm` pack, so an app without that pack keeps the pointer. The cost: the check would not find the provider written in either of those two forms. To reverse: restore the pattern and give the pointer to the pack, which would leave such an app without it.
6. **The dev container is an Ubuntu base image with Node, uv and gitleaks copied from their own images**, every image pinned by digest, and pnpm at the version of `package.json`. A test holds the four versions to the repository's pins. Python is not in the image: `pnpm bootstrap` downloads 3.12.13 with uv, as on any machine. Not chosen: the dev container image for Node (larger, and on a Debian release where the Docker feature refuses its default packages). To reverse: change `.devcontainer/Dockerfile`.
7. **It has a Docker daemon of its own** (the `docker-in-docker` feature, pinned by version and digest), so that `pnpm db:up` works as it does on a machine. The cost: the container runs privileged, and the version of the engine inside is what the feature installs on the day of the build. Not chosen: mounting the host's Docker socket (control of the host's daemon, and paths that differ between the two), or a PostgreSQL service beside the container (a second definition of the database next to `docker-compose.yml`). To reverse: remove the feature and name a database some other way.
8. **It runs two commands of the repository and no others**: `CI=true pnpm bootstrap` when it is created (without `CI`, pnpm stops to ask before it replaces the `node_modules` of another machine, and nothing can answer) and `.devcontainer/database.sh` at every start, which waits for the daemon and runs `pnpm db:up`. Migrations and the commit hook stay a person's commands, as in the quick start.
9. **Dependabot proposes updates of the base image and of Node within its major**, each month. What follows another pin (Node's major, uv, gitleaks) is ignored there, and the test fails when one of them lags behind that pin. The feature's pin and pnpm's version move by hand, pnpm's with the test.

Questions for the owner:

- `.devcontainer/`, `.gemini/`, `.aider.conf.yml` and the skills say what runs on a contributor's machine or what an agent is told. `.github/CODEOWNERS` has no rule for them: add one (SEC-12)?

Residual: that each agent loads these files is its own behavior, read from its documentation or source and not tried (`NOT VERIFIED`). Where one of those tools has its folder trust on, its project file is read only in a folder its user trusts.

## G11 — The dependency refresh

*(The `deps` lane fills this section.)*

## G12 — Optimizations that a measurement justified

*(The `perf` lane fills this section.)*

## What was not built, on purpose

- **Account deletion and data export, an analytics consent banner.** Adopter-owned by DEC-004 and [limitations](../../docs/limitations.md#what-the-template-deliberately-does-not-do). The surveys list both as common.
- **An organization plan, seats, billing by use.** DEC-002 makes a subscription an individual's.
- **Email the product sends** (a digest, a notice by email, a waiting list that confirms an address). DEC-015 blocks any product email.
- **Tools that change something**, for the assistant or over MCP, with or without a confirmation. DEC-016 and DEC-017 keep them proposals.
- **Translations of the interface.** Every page and every test of the web app would change, and a static page cannot know the reader's language without a route per language: an architectural decision, proposed below.
- **A blog, a change log, an onboarding checklist, web push, a command palette.** Content or product choices of each adopter, or rare among the toolkits surveyed.

## Open for the owner

1. **Confirm or reverse each of G2 to G12**, item by item.
2. **The operator capabilities of G4 and G5** (ADM-02): confirm that operators may manage flags and read the console, under the policy of DEC-014.
3. **A second way to authenticate** (G2): confirm that the template ships API keys, on by default once the pack is kept.
4. **What was not built**: translations, account deletion and export, a consent banner, an organization plan, product email and tools that change something each need a decision of the owner before any work.
5. The questions the lanes raised are listed in their sections.
