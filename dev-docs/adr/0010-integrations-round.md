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

*(The `agent-entry` lane fills this section.)*

## G11 — The dependency refresh

The dependencies were brought up to date within SEC-04: every release taken had been published for 15 days (the cutoff was 2026-12-11). Nothing else changed. The versions before and after are in [the evidence record](../evidence/2026-12-26-integrations-round.md#the-dependency-refresh). Each item is one commit and can be reversed alone; the lockfile is then made again with `pnpm install` or `pnpm api:lock`.

1. **The web's test and lint tools:** Vitest 5.1.2, Prettier 3.10.2, axe 4.14.1 and the type packages.
2. **Next.js 16.5.1.**
3. **The Clerk packages**, the pinned `clerk-js` release that browsers load among them (6.50.2). `@clerk/backend` 3.38.0 reads a `CLERK_JWT_KEY` of any RSA size, which 3.28.0 did not. Both apps still accept only a 2048-bit key: the rule is unchanged, and the comments and documents that gave the old reader as its reason now say so.
4. **The Sentry web SDK 11.26.0.** Built with reporting on against a local sink, the old and the new version send the same spans and addresses; one more attribute, a release name, is there because the copy of the old tree had no commit to name.
5. **`posthog-js` 1.458.7.**
6. **Three development-only packages moved past their advisories** (`cross-spawn`, `parse5`, `glob`), each inside the range its dependents declare.
7. **The Python packages inside their declared ranges.** Two of the transitive ones are new majors: `cryptography` 51 and `python-dateutil` 4. ruff 0.17.7 reports a nested condition in a test helper, now one condition.
8. **Four Python ranges moved:** FastAPI 0.167, httpx 0.29, Uvicorn 0.56 and squawk 2.75. The OpenAPI document did not change, and FastAPI's new limits on a request's body are unset by default. `scripts/tests/uv-lock.test.mjs` names the new httpx range.
9. **pnpm 10.34.10**, which fixes a command injection on Windows (GHSA-ghv9-86vm-4v8m).
10. **The Vercel CLI 65.17.0**, with the builders it pins.

**Left, and why** (nothing here is a decision that these stay):

- **Playwright 1.64.1:** 1.66.0 is old enough, but its browser build could not be downloaded where this ran, so the browser tests could not prove it.
- **TypeScript 7 and ESLint 10:** the specification has them wait for the lint toolchain (§23).
- **stripe 16.0.1:** 16.1.0 changes the Stripe API version the SDK pins, which the specification leaves to the owner (§23); 17 is a major.
- **`sentry-sdk` 3 and `posthog` 8 (Python):** majors that change what is sent. The redaction and the data inventory would have to be proven again.
- **`jsdom` 31 and `jest-dom` 8:** majors of test tools, not tried.
- **`@types/node` 26:** the runtime is Node 24. **pnpm 11 and 12:** majors.
- **The Vercel CLI 66 and later:** majors. They ship the CLI as one native program with no dependencies, which would remove most of the 70 advisories left in development-only packages; the DEC-001 proof uses `vercel dev` and would have to be run again. 65.17.0 removes none of them.
- **GitHub Actions, the container images, uv 0.11.1 in CI and Python 3.12.13:** the Actions run only on GitHub; no newer pin of the others was proven here.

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
