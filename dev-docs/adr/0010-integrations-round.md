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

The assistant uses tools of other systems through the Model Context Protocol (the `connectors` pack, CONN-01 to CONN-10). It extends the kernel's contract for the assistant's tools, which changes how AST-03 and AST-05 are read (§10.15), and adds one line to the chat of the `assistant` pack (item 15).

1. **A tool is offered only if the operator listed it by name and its server declares it read-only.** The list is the control; the declaration, which a server can make falsely, only narrows it. Alternative: every read-only tool of a named server, which lets a tool added later reach the model unseen. Reversing: a form of the setting that names all, and a few lines; the cost is what an operator no longer reads.
2. **Servers are settings, not rows.** Nothing a user types adds one, which keeps to DEC-017. Alternative: a page where a user or an organization adds a server, with addresses from users (so `PublicHttp`), tokens stored encrypted and a consent per tenant. Reversing: a table with row-level security, a page and those rules, a large change.
3. **The revision 2026-07-28, and the handshake of 2025-11-25 and 2025-06-18 for a server that refuses it** (read on 2026-12-26 from the specification's repository). Alternative: the current revision alone, which servers not yet moved to it would refuse, or the older one alone. Reversing: the fallback is one path of the client; removing it removes its tests.
4. **What of the protocol is left out:** no stream opened to listen on, none resumed, no request of a server's answered (no capability is declared), an answer that asks for input is a failure, no authorization flow (a fixed token or none), no redirect, no proxy of the environment. A session that an older server gives lives for one operation and is ended. What the current revision asks is built: an argument that a server marks with `x-mcp-header` is sent as a header too, and a mark the protocol does not allow keeps the tool out. Alternative for each thing left out: build it. The one most likely to be asked for is OAuth, which needs a token store, a consent page and refresh. Reversing: additions to the adapter behind the `ToolServer` port, OAuth apart.
5. **Nothing is kept between operations.** Each run lists the tools, and each call lists them again before it calls. Alternative: listings cached for minutes, faster and cheaper for the server, but the check that a tool is unchanged would be against old data, and the round builds no cache without a record of its own. Reversing: a bounded cache in the service and a rule for when it is dropped.
6. **A tool that changed since it was offered is not called** (its description, its input schema and its read-only declaration are compared). Alternative: call it while it is still declared read-only. Reversing: one comparison.
7. **Names are `remote_<server>_<tool>`; two that would be one are both left out.** No tool of the application begins so. Alternative: number the second, so that which tool a name means would depend on the order a server lists them. Reversing: a few lines.
8. **What a server says of a tool is bounded and checked.** The description is cleaned, cut to 1,000 characters and preceded by a sentence that says whose words it is. A schema with `$ref` or recursion, with alternatives beside its top-level object or an argument name a model's provider may refuse (so that one server's tool cannot make a provider refuse every request; no provider was asked), deeper than 10, over 8,000 characters or 1,000 values, whose smallest argument would hold more than 1,000 items or characters (nested lists multiply their minimums), with characters that hide text, or not of an object keeps the tool out. The mock model, which builds example arguments, now reads a schema that says `true` for any value (the `llm` pack). Alternative: resolve references, with a bound on what they expand to. Reversing: a resolver and its bounds.
9. **The kernel's `ModelTool` takes a JSON schema of its own (`parameters`), says whether its result teaches addresses (`teaches_addresses`), and a module may contribute a source asked at each run (`Contribution.model_tool_sources`).** The assistant's tools as they were are unchanged. Alternative: build a Pydantic model from a server's schema, which loses what it cannot express, or have the assistant know the pack. Reversing: the three fields are unused without the pack and small to remove.
10. **No result of these tools teaches the assistant an address, and none is listed as a source.** The assistant's own tools promise that a result repeats no argument; nobody can promise that for someone else's. Alternative: cut from a result what repeats an argument, which no comparison can do against an encoding, or trust a named server's results, an operator's choice per server. Reversing: one flag, set from a server's configuration.
11. **Bounds:** 10 calls a minute and 200 a day for a user, 4 in flight per instance, 10 s a call, 1,000,000 bytes an answer, 18,000 characters a result, 8,000 bytes of arguments; `connector:use` for every role. The calls run on the thread of the run that makes them, so the pack reserves no request thread and needs no threads of its own. Alternative: no limit of the application, the server's own being left to do it. Reversing: settings.
12. **At most 5 servers and 20 listed tools.** Each tool's description and schema go to the model with every call of every run. Alternative: more, or a choice of tools per conversation. Reversing: two constants, or a page.
13. **`mock` has a built-in server with two tools whose answers are made up** (`office_hours`, `service_status`), in the process, with no socket; neither repeats an argument. Alternative: `disabled` by default, and nothing to see on a first run (ENV-02). Reversing: a default.
14. **The client is written on `httpcore`**, with no dependency added. Alternative: the protocol's Python SDK, a new dependency with an event loop of its own. Reversing: another adapter of the port.
15. **The chat says where a conversation starts that the answers come from an AI model and can be wrong** (the `assistant` pack, its own commit; nothing of `connectors` depends on it). Alternative: a consent step before the first message, or a setting. Reversing: a string and its test.
16. **The footprint check passes an allow-list entry whose files an absent pack owns**, since the removal deletes them: the client of this pack has to say the protocol's name, which is the `mcp` pack's word, in an app without that pack. Alternative: avoid the word in code that speaks the protocol. Reversing: two lines of `check-packs.mjs` and the entries.
17. **A module with no endpoints has no `routes.py`**: the import contract's `routes` layer is optional, and an architecture test holds that a router is made only in `routes.py`. Alternative: an empty `routes.py` in this module. Reversing: add the file and make the layer mandatory again.

**Not verified:** no server outside this machine has been called (DEC-006). The client is written from the specification and tested against servers that the tests play.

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
