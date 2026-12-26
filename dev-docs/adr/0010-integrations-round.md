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

A new pack, `docker`: the app without Vercel. DEC-018 is the register entry that ARCH-09 asks for a new component (the scheduler, and the server of the image). Requirements HOST-01 to HOST-08, threat T-43. Nothing about the Vercel build changes, and no setting of the applications is added or relaxed.

1. **A container is a deployment.** The images take `APP_ENV` `preview` or `production` and nothing else. The API refuses `local`, or none, by itself in a bundle like its image; `test`, which it accepts in a bundle because Vercel's variables rule it out there, is refused by the image's start command; the web build refuses both. Alternative: let the stack run in `local` mode, with every integration mocked and no TLS rule. Reversing is small (two lines and their tests), and would ship developer affordances in something that looks like a deployment.
2. **Bases.** Debian trixie slim images of the Python and Node versions CI runs, and the development database image (pgvector 0.8.7 on PostgreSQL 17), each pinned by digest; `uv` and `pnpm` installed from files checked against a hash. Alternative: Alpine (other wheels and native packages than the ones tested) or distroless (no shell for the start guard and the checks). Reversing: the `FROM` lines and their tests.
3. **The API's server** is `uvicorn[standard]`, in a dependency group of its own (`container`, locked in `uv.lock`), at the development version: the Vercel function does not install it. Alternative: a runtime dependency, or gunicorn as a process manager. Reversing: small.
4. **One network namespace** for the API, the web app and the jobs, held by a service that only sleeps. The web app reaches the API at `http://127.0.0.1:8000`, as in development, the API listens nowhere else, and no rule of the web app is changed. Alternative: separate networks with `API_ORIGIN=http://api:8000`, which the web app refuses in production (an `API_ORIGIN` off the loopback address must be `https`). The cost is a failure mode: a restart of the holder alone leaves the others without a network, which their health checks repair by ending them.
5. **Migrations** run in a container that ends, in the database's namespace, connecting on `127.0.0.1`: the migration command's rule for a remote database (`--allow-remote`) is unchanged. Alternative: pass the flag. Reversing: small.
6. **Jobs** are run by a script of the standard library in the API image, which reads the crons of `vercel.json`, held in the image, and calls the routes with `CRON_SECRET`. There is no second copy of the schedule to drift, and no scheduler binary downloaded at build time. A minute that passed while it was not running is not run later, as on Vercel. Alternative: supercronic or ofelia (another pinned download), or `pg_cron` (not in the image, and it would call HTTP from the database). Reversing: small.
7. **No default secret.** The compose file requires the database passwords, `CRON_SECRET` and the Clerk keys; a missing one stops the start and names it. Alternative: generate them on the first start into a volume. Reversing: moderate (a step, a volume, how the operator reads them).
8. **One published port**, the web app's, on `127.0.0.1`; TLS and the proxy are the operator's. Alternative: ship a proxy with automatic certificates, which needs a domain and the certificate authority. Reversing: one service.
9. **The web image runs `next start`** with the production dependencies, not Next.js's standalone output, so `next.config.ts` and the Vercel build stay as their tests pin them. The image is about 1.2 GB. Alternative: the standalone output behind a variable of the build; the smaller size was not measured.
10. **A proxy and a company certificate authority** reach the build only when the environment sets them (`HTTP_PROXY` and the like, `DOCKER_BUILD_CA_FILE`, `DOCKER_BUILD_NETWORK`), the bundle as a build secret. Alternative: none for companies behind a proxy. No layer, setting or history of an image keeps any of them, which `pnpm test:docker` checks.
11. **Proof and upkeep:** `pnpm test:docker`, a CI job `docker`, and Dependabot entries for the base images. Alternative: build the images only on release. Reversing: the job.

## G9 — The catalogue, `pack:take` and the toolkit's MCP server

*(The `agent-kit` lane fills this section.)*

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
