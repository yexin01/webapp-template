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

**Amends ADM-01 in two places:** reading the console writes no audit entry (item 6), and the entry of `outbox retry` names no actor and no request ID (item 5). The requirements are BKO-01 to BKO-08 ([specification §10.13](../engineering-implementation-plan.md)); the threat is T-39.

1. **A pack of its own.** `backoffice` (aliases `ops`, `operations`, `admin`): a module, four `GET` routes and the page `/backoffice`. It requires no other pack, has no provider, key or setting, and adds no dependency. *Weighed:* a section of the Integrations page, whose module every app keeps; a pack must be removable. *Reversing:* delete the pack (`pnpm init-template` does).
2. **Who.** The operator policy of DEC-014, unchanged: `404` to everyone else, decided before any input is judged. No setting of its own, so `DIAGNOSTICS_ENABLED` turns the diagnostics and the console on and off together, and `DIAGNOSTICS_OPERATOR_IDS` names the operators of both. *Weighed:* a `BACKOFFICE_ENABLED` setting or a list of its own. *Reversing:* one setting and one condition in the route dependency and in the web's header link.
3. **What a failure is.** The console never shows `app.outbox.last_error`. It shows a class (`handler_failed`, `lease_expired`, `unknown_event_type`, `attempts_exhausted`, `other`), read by matching the dispatcher's own messages whole, and of a list of handlers only the names this release registers for the event's type. Of a job's exception it keeps the class's name and an application error's code, both identifiers, never the message. *Weighed:* showing `last_error` as it is, which this release writes without any such text today, and which an adopter's change could fill with it. *Reversing:* one function and one field.
4. **Counts are capped.** At most 10,000 events of each state are counted, in one statement of four bounded index reads; a state that reaches the cap says so, its total reads "or more", each type's share of it is a lower bound, and a type whose events of it all lie beyond the cap is not listed. The age of the oldest pending event stays exact. Migration `20261226000400` adds `outbox_status_age_idx` for the pending and the dead. *Weighed:* exact counts, which read the whole table on every visit; counters kept by triggers, which cost every write. *Reversing:* a constant; or a counter table and its migration.
5. **Retrying stays on the command line.** `python -m app.cli outbox dead` and `outbox retry` (at most 100 IDs; `--allow-remote` for a database that is not local) are for whoever holds the database. A retried event is pending, due at once, with no attempt made and no last error, and every handler of it runs again. Each is audited as `outbox:retry` (target `outbox_event`) and logged; nobody is signed in there, so the entry has no actor. *Weighed:* a button on the page, which would be a write over HTTP by an operator, needing its own approval under ADM-02. *Reversing:* a route with the same operator check, which would give the entry its actor.
6. **Reading is not audited**, as the report of the Integrations page is not, and a refused caller leaves no entry either. ADM-01 asks a record of each operation of operator tooling; a read changes nothing and shows no tenant's data. *Weighed:* an entry for each read, which grows the audit log with every reload, and the log is kept without limit. *Reversing:* one call in each route.
7. **How each job last ran.** A port of the kernel (`JobRecorder`, `app/kernel/jobs.py`) hears of each run's start and end, over HTTP or from the command line; the pack keeps one row per job in `app.job_outcomes`. A record that cannot be written is logged and the run goes on; a later start is never overwritten by an earlier run that ends late; a run with no end after 15 minutes (the guard's lease) reads as unfinished. *Weighed:* a history of runs, which needs pruning; columns on `app.job_runs`, which is the HTTP guard's lease and knows nothing of the command line. *Reversing:* a table of runs and a job that prunes it; the port stays.
8. **Which migrations were applied.** The ledger stays private to every runtime role. `app.applied_migrations()`, `SECURITY DEFINER` and owned by a new role without login, `app_ledger_reader`, returns its versions and times (the newest 1,000), and only `app_worker` may call it. The restore procedure knows the role and the function. *Weighed:* a grant on the ledger to `app_worker`, simpler and wider. *Reversing:* drop the function and the role; grant the two columns instead.
9. **A deployed bundle cannot tell what is pending.** It holds the API's package and no `supabase/` folder, so the console shows what the database applied and says that the files are not there. *Weighed:* a generated list of versions inside the package, one more generated file to keep in step. *Reversing:* a generator, a drift check and a line in `CheckoutMigrations`.

**For the owner:** (a) confirm that operators may read the console under the policy of DEC-014 (ADM-02, DEC-018); (b) should each read of the console be audited after all (item 6); (c) is an audit entry with no actor acceptable for `outbox retry`, or should the command ask who runs it (item 5); (d) should a deployment also be able to tell which migrations are pending (item 9)?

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
