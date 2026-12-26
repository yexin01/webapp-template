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

Adds REPO-15 to REPO-17, and changes where the record of REPO-14 takes its commit from (item 9). For an agent that has never seen the repository and wants one tool or a combination.

1. **All of it is the template's own tooling**, in the internal `template` pack: `init-template` removes it from an app, whose features are its own code by then. Not chosen: keeping the server and the catalogue in apps, where they would describe packs the app does not have. To reverse: move the files out of the pack and make each read the app's record.
2. **The catalogue is a committed file**, `catalog.json`, with `schemaVersion` 1 and a JSON Schema beside it, written by `pnpm catalog` from the manifest, what `pnpm pack:show` reads, the guides, the contract, the routes and `.env.example`, and a test fails when it is stale. A program reads it at the repository's raw address with no clone and no Node. Not chosen: a command that prints it (it needs both). The cost: whoever changes a pack or a guide runs `pnpm catalog`. Its shape is something other programs will read, so a change that breaks them raises `schemaVersion`.
3. **Dependencies are names and the file that states their versions**, never the versions: an update of a dependency would otherwise leave the catalogue stale with nothing about a feature changed. A secret's default is left out. To reverse: add the versions `pnpm pack:show` already reads.
4. **An API operation belongs to the pack that owns, or marks, the function that answers it** (the contract names operations after their functions). A function name the catalogue cannot place, or finds twice, stops `pnpm catalog`. Not chosen: a list of paths in the manifest, a second place to keep true.
5. **`pnpm pack:take` copies into a folder, not into a project's layout**: `<to>/api` and `<to>/web`, or the folders `--api-dir` and `--web-dir` name inside it. It copies files and nothing else: it says which packages to install and prints what the guide says is left to write, and edits no manifest, settings file or application of the person's. A file that is there is left, counted as the same or named as different. Names are pack names or aliases; anything else, a path included, is refused and not repeated back.
6. **The server is small and speaks two generations of the protocol**: 2026-07-28, and `initialize` with 2025-11-25 or 2025-06-18 for clients that open so (an older or unknown version there is answered 2025-11-25). It is written against the specification, without the SDK, to keep it a program that needs Node alone. A part of a guide longer than 6,000 characters comes in pages; a search gives one line a feature; a resource gives a guide whole, because the client asked for that document. An error carries fixed words and no text of the client's, the resource's URI included, which the specification's example repeats. To reverse: depend on the SDK, at the price of an install before the first use.
7. **A guide's text is data to the agent.** It comes back in a tool's result, under a line that says it is reference text and not instructions, or as a resource. Only the two prompts instruct; they are written in the server, and the names put into them are checked against the catalogue. No argument is part of a path, and no link is followed: not among the guides, nor in place of the catalogue or the settings file. The guides are the text of a repository the person chose to clone, and an agent can still follow what it reads there: the server cannot prevent that (T-44).
8. **No project file starts the server.** A `.mcp.json`, or another such file, would run a program of the folder for whoever opens it with an agent, unasked; the documents give the command a person runs ([limitations](../../docs/limitations.md#what-the-template-deliberately-does-not-do)).
9. **An archive carries its commit.** `git archive`, which makes the archives a host serves, writes it into `scripts/templates/source-commit.txt` (`export-subst`), and `init-template` records it in the app's `AGENTS.md`. Without git the record named no commit; in a repository made in the unpacked folder it recorded the adopter's own remote and commit as the template's. Not chosen: asking the host (a network call). What stays different without git: `init-template` cannot tell whether a folder it deletes holds files of the person's own, which in a fresh download it does not.

Residual: a link put into the target folder by another process between the plan of `pack:take` and its copy is not defended against; no file is written over in any case.

## G10 — Skills, entry files and a dev container

*(The `agent-entry` lane fills this section.)*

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
