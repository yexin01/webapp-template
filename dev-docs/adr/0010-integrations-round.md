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

A pack `site` (aliases `marketing`, `landing`, `seo`): what a visitor sees before signing in, and what search engines and link previews read. No API, table, provider or key; requirements SITE-01 to SITE-10, threat T-40, [the guide](../../docs/features/site.md).

1. **The public pages** are sections on the home page, `/terms`, `/privacy` and a footer that links the two. Their words are placeholders in square brackets about the adopter's product. A legal page says it is a placeholder and not legal advice while any of its text is one.
2. **`check:placeholders` covers all of that text**, the home page's sections and the one-sentence description as well as the legal pages: each would otherwise be published as written. So in an app that keeps the pack, `pnpm verify` fails at that step until the owner writes the text. An owner who wants only the legal pages held deletes two entries of `SITE_PLACEHOLDERS` (`scripts/lib/template.mjs`).
3. **The metadata files of the framework** (`app/robots.ts`, `sitemap.ts`, `manifest.ts`), not files of `public/`: they are built from `APP_BASE_URL`, which a file in `public/` cannot be. They are route handlers underneath, read no request, and are written once by `next build`; the rendering baseline's source check (no `route.*` file, no request-time API) and `pnpm build:check`'s prerender check pass unchanged. **The preview image is a file** (`app/opengraph-image.png`, plain shapes, no words), never drawn by code.
4. **Default deny for search engines, as for page access.** The root layout marks every page `noindex, nofollow`; a public page opts in with `indexedPage(path)`, and the sitemap is `PUBLIC_PAGES` without its sign-in flows. A test loads every page and layout, so a signed-in page added later cannot be listed. No `X-Robots-Tag` header: the pinned headers are unchanged.
5. **`robots.txt` disallows `/api/` only.** A crawler that is kept out of a signed-in page never reads that the page is `noindex`.
6. **The public origin is fixed at build time.** `next.config.ts` passes `APP_BASE_URL`'s origin to the app as `NEXT_PUBLIC_SITE_ORIGIN` (the only new name). Preview and production already require `APP_BASE_URL`; a preview deployment points at the address configured for it, not at its own.
7. **Not built:** a pricing page (prices live in Stripe, and a copy would drift), a blog, translations, `security.txt` (it expires and nothing would renew it), structured data, an installable web app (the manifest says `display: browser`).

**For the owner.** The home page's headline and first sentence are core and unchanged: with or without this pack they describe the template, so an adopter rewrites them by hand, and no check asks them to. Moving them into the placeholder check would mean changing the core home page.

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
