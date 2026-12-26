# SaaS Template — Engineering Implementation Plan

| | |
|---|---|
| **Document role** | Authoritative engineering implementation specification for this repository |
| **Revision** | 4 — 2026-10-31 (cycle 1 fix round, round 1b, cycle 2 and fix round 2: [ADR-0004](adr/0004-cycle-1-adopted-decisions.md)) |
| **Audience** | AI development agents, software engineers, reviewers |
| **Owner** | Repository owner — approves decisions, scope changes, and every remote action |
| **Priority** | Security, correctness, maintainability, reproducibility |

> **Non-negotiable:** Local commits are permitted. Never push, publish, release, deploy, or otherwise modify remote state without explicit authorization from the owner. Never expose, commit, log, or transmit secrets, credentials, or personal data unnecessarily. Never present unverified behavior as verified.

---

## 0. Using This Specification

### 0.1 Authority and precedence

1. Explicit, current instructions from the owner.
2. This specification, including the open decisions register (§3).
3. Accepted Architecture Decision Records (ADRs) in `dev-docs/adr/`.
4. All other documentation, which must link to this document instead of restating its requirements.

If two sources conflict, stop and ask. Do not pick one silently. Any change that alters a requirement, decision, threat, or operational behavior must update this document in the same change.

### 0.2 Normative language

- **MUST / MUST NOT:** mandatory.
- **SHOULD:** the default; deviating requires a recorded reason.
- **MAY:** optional.
- A **Recommendation** in the register is a proposal awaiting approval. It is not a requirement.

### 0.3 Requirement identifiers

Requirements carry stable identifiers (for example `AUTH-03`). Identifiers are never reused. A removed requirement is marked `RETIRED` in the traceability matrix (§21) together with its approval reference. Tests and evidence records reference these identifiers.

### 0.4 Supporting documents

| Document | Location | Status |
|---|---|---|
| Agent entry point | `AGENTS.md` | Exists. Links here; restates only the critical operating rules. |
| Open decisions register | §3 of this document | Maintained here |
| Threat model | §13.2 of this document | Initial version. If it outgrows this document it moves to `dev-docs/threat-model.md`, and §13.2 becomes a link. |
| Performance test plan | §15.2 of this document | Maintained here |
| Requirements traceability matrix | §21 of this document | Maintained here |
| Architecture Decision Records | `dev-docs/adr/NNNN-short-title.md` | ADR-0001 (approved recommendations for DEC-007 to DEC-012); ADR-0002 (DEC-002 option (b), DEC-009 value, DEC-012 contacts, DEC-003 to DEC-005 adopter-owned); ADR-0003 (modular monolith, request-scoped transactions, outbox, jobs, generator); ADR-0004 (decisions adopted by delegation in the cycle 1 fix round, awaiting owner confirmation); ADR-0005 (decisions adopted by delegation in the December 2026 improvement round, DEC-016 among them, confirmed by the owner on 2026-12-12 with amendments, and the owner's answers to the round's questions); ADR-0006 (the owner's answers of 2026-12-16 to the questions and proposals left on 2026-12-12, and the details of what was built for them, adopted by delegation and awaiting the owner's confirmation); ADR-0007 (composable integrations: the owner's direction of 2026-12-19 and the choices of how it was built, confirmed by the owner on 2026-12-22); ADR-0008 (the factory: the owner's decisions D1 to D10, the calls adopted by delegation, and the choices of the hardening of 2026-12-22, HC-1 to HC-11, all confirmed by the owner that day); ADR-0009 (the toolkit's features, adopted by delegation and awaiting the owner's confirmation) |
| Evidence records | `dev-docs/evidence/` | `2026-10-14-local-verification.md`, `2026-10-14-diagnostics-perf-local.md`, `2026-10-14-adr-0002-perf07-local.md`, `2026-10-14-adr-0003-modular-architecture.md`, `dec-001-vercel-python.md` (the DEC-001 local proof), `2026-10-15-review-fixes.md` (a full review and its fixes), the two `2026-10-15-second-review-*.md` records, `2026-10-30-cycle-1-fix-round.md` (the cycle 1 fixes by package, the merged-tree checks, and what was not run), `2026-10-31-round-1b-cycle-2-fix-round-2.md` (round 1b, the cycle 2 review and its findings by disposition, fix round 2, and the documentation pass), and `2026-10-31-cycle-3-fix-round-3.md` (the cycle 3 review and its findings by disposition, fix round 3 by package, the last documentation pass, and what was not run), `2026-11-02-readiness-audit.md` (the audit of `6f9f33f`, the first remote CI run and its three failures, the fixes, and what was not changed or not run), `2026-11-04-resend-integration.md` (the email module and its checks), `2026-11-05-first-green-ci-and-dependency-updates.md` (the first green remote CI and the Dependabot pull requests), `2026-12-11-improvement-round.md` (the improvement round by area, the checks of its integrated tree, and what was not run), `2026-12-12-owner-decisions-round.md` (what was built for the owner's decisions of 2026-12-12, the checks of that tree, and what was not run), `2026-12-16-owner-answers-round.md` (what was built for the owner's answers of 2026-12-16, the checks of that tree, and what was not run), `2026-12-21-factory-p2-cli-core.md` (the factory's CLI core: what was built, the full `pnpm verify` of its tree, the read-only proposal for this repository, and what was not run), and `2026-12-22-factory-hardening.md` (the factory's security finding closed, the fence proven with this repository's own checks, and what was not run) (mocked integrations, local only; the remote CI results are labeled as such) |
| Adopter-facing documentation | `README.md`, `docs/setup.md`, `docs/deployment.md`, `docs/architecture.md`, `docs/integrations.md`, `docs/operations.md`, `docs/limitations.md`, `docs/data-inventory.md`, `perf/README.md`, `perf/run-plan-template.md`, `supabase/README.md` | Exists |
| Community files | `LICENSE`, `CONTRIBUTING.md`, `SECURITY.md`, `CODE_OF_CONDUCT.md`, `.github/` | Exist. Contacts are adopter placeholders that `init-template` fills in and `check:placeholders` enforces (DEC-012, ADR-0002) |
| Factory design and plans | `dev-docs/00-brainstorming/2026-12-20-factory-design.md`; `dev-docs/01-plans/2026-12-21-factory-roadmap.md` and the plans of its phases (`2026-12-21-factory-p1-spikes.md`, `…-p2-cli-core.md`, `…-p3-stages-on-demand.md`) | Exist. The design was approved by the owner on 2026-12-21, and its requirements are §24. Where a plan and the design disagree, the design governs; the plans of P4 to P7 are written when their phase starts |
| The factory's code | `tools/factory/` (`README.md`) | Exists: the CLI core of P2, the fence of the commands it runs, and `INSTALL.md` for the CLI. The plugin and the marketplace manifest (`.claude-plugin/`) come with P3. Template-only: `pnpm init-template` does not copy it into an adopter's project (FAC-15) |

---

## 1. Mission and Definition of Done

Build a production-oriented, open-source SaaS starter template. A new team must be able to clone, configure, test, deploy, and extend it without inheriting credentials, infrastructure dependencies, or hidden assumptions from the original project.

The template must prioritize:

- Clear modular boundaries and maintainable code.
- Secure-by-default authentication, authorization, and tenant isolation.
- Reliable individual subscriptions and server-authoritative entitlements.
- Reproducible local development, CI, and deployment.
- Automated functional, security, integration, resilience, and performance testing.
- Explicit operational procedures and verifiable acceptance criteria.

**Definition of done:** every mandatory quality gate (§19) is `PASS`. Each requirement in the traceability matrix (§21) is `PASS` or `RETIRED`, or is `BLOCKED` with the owner's explicit, recorded acceptance. Compilation, a successful happy-path demo, or passing mocked tests alone is insufficient.

---

## 2. Approved Architecture Decisions

These decisions are confirmed. A confirmed technology choice is not evidence that its compatibility, configuration, or production behavior has been verified.

| Area | Approved direction | Verification status |
|---|---|---|
| Frontend | TypeScript with strict type checking | NOT VERIFIED — framework selection in DEC-007 |
| Backend | Python deployed on Vercel | NOT VERIFIED — mandatory proof in DEC-001 |
| Database | Supabase/PostgreSQL | NOT VERIFIED — access model in DEC-008, integration in DEC-006 |
| Authentication | Clerk | NOT VERIFIED — membership model in DEC-009, integration in DEC-006 |
| Billing | Stripe; the individual user owns the subscription | NOT VERIFIED — policy in DEC-010, org scope in DEC-002 |
| Plans | Free and Pro; Pro billed monthly or yearly | NOT VERIFIED |
| Analytics | PostHog | NOT VERIFIED — DEC-006 |
| Error monitoring | Sentry | NOT VERIFIED — DEC-006 |
| Language models | One provider-agnostic port: text, streaming, tool calls, structured output, embeddings, and a connectivity check. Anthropic, OpenAI, Gemini, Mistral, or any OpenAI-compatible server, named by the owner on 2026-12-22 | NOT VERIFIED — provider selection in DEC-006, details in DEC-017 |
| Web search | Asked for by the owner on 2026-12-22; Tavily, Brave or Exa behind one port | NOT VERIFIED — DEC-017, integration in DEC-006 |
| Web page reading | Asked for by the owner on 2026-12-22; the API's own fetcher (SEC-01), or Firecrawl | NOT VERIFIED — DEC-017, integration in DEC-006 |
| File storage and ingestion | Asked for by the owner on 2026-12-22; any S3-compatible store; text is extracted in the API | NOT VERIFIED — DEC-017, integration in DEC-006 |
| Knowledge base (RAG) | Asked for by the owner on 2026-12-22; pgvector in the application's own PostgreSQL | NOT VERIFIED — DEC-017 |
| AI assistant | Asked for by the owner on 2026-12-22; a bounded loop of read-only tools on the language model port, with no agent framework | NOT VERIFIED — DEC-017 |
| Notifications and outgoing webhooks | Chosen under the owner's "or anything else needed" of 2026-12-22; no provider: the application's own database, and the customer's server | NOT VERIFIED — DEC-017 |
| Transactional email | Resend, named by the owner on 2026-11-04 | NOT VERIFIED — scope and defaults in DEC-015, integration in DEC-006 |
| Tenancy | Individual users and organizations, with strict authorization and tenant isolation | NOT VERIFIED |
| Deployment | Vercel, subject to verified compatibility of the selected architecture | NOT VERIFIED — DEC-001 |
| Performance | Reproducible baseline, then controlled stress testing; quantitative targets approved after measurement | NOT VERIFIED — DEC-003 |
| Git policy | Local commits allowed; no push, publication, release, or remote modification without explicit authorization | In force |
| Data protection | Never expose, commit, log, or transmit secrets, credentials, or personal data unnecessarily | In force |
| Architecture style | Modular monolith: shared kernel plus feature modules with identical layers; request-scoped transactions; transactional outbox; scheduled jobs; module generator (ADR-0003) | Implemented and tested locally. Vercel Cron and after-response dispatch NOT VERIFIED (DEC-001) |

Every approved provider stays the default for its job, and the only one, except where the owner asked for a choice or DEC-017 adopted one (language models, web search, web page reading, file storage): there a setting picks among the providers the template ships, and it ships all of them. That an app made from the template may leave an optional job out (REPO-14), billing and transactional email included, was confirmed by the owner on 2026-12-22 ([ADR-0007](adr/0007-composable-integrations.md), C9).

---

## 3. Open Decisions Register

### 3.1 Register rules

- Record every unresolved question here before starting work that depends on it. This applies to any question that affects architecture, security posture, billing behavior, data handling, cost, or external obligations.
- Each entry states:
  - status, owner, and what it blocks;
  - rationale and the questions to answer;
  - impact;
  - required evidence and resolution criteria;
  - an interim rule;
  - optionally, a recommendation.
- Agents **MUST NOT**:
  - resolve entries on the owner's behalf;
  - turn a recommendation into a requirement;
  - implement scope that an entry blocks;
  - invent requirements to fill a gap.
- Agents **MAY** gather evidence, run authorized proofs, and propose options.
- To resolve an entry:
  1. Record the owner's approval (date and the chosen option).
  2. Create an ADR for architectural choices.
  3. Set the status to `RESOLVED` with a link to the ADR or approval.
  4. In the same change, update the affected sections and the traceability matrix.
- Decision statuses are `OPEN`, `RESOLVED`, and `SUPERSEDED`.
- A decision that the owner delegated ("recommend the options, then choose the recommended one") and an agent adopted keeps the status `OPEN` with the qualifier "adopted by delegation". It records the chosen option, the alternative, and the cost of reversal in an ADR, and stays reversible. It becomes `RESOLVED` only when the owner records approval (date and option) as above. Nothing is ever recorded as "decided by the owner" without that approval.

### 3.2 Register summary

| ID | Decision | Status | Blocks | Next action |
|---|---|---|---|---|
| DEC-001 | Python backend on Vercel | OPEN — local proof recorded 2026-10-14 ([evidence](evidence/dec-001-vercel-python.md)); topology B (one project with Vercel Services, Beta) adopted by delegation 2026-10-30 ([ADR-0004 §1](adr/0004-cycle-1-adopted-decisions.md)); platform verification pending | The platform verification of the backend (Gate E); implementation ran ahead of it under deviation D-001 | Owner authorizes the preview deployment, runs the two-minute check, and confirms or reverses the topology (§18, P1; §23) |
| DEC-002 | Individual billing vs. organization entitlements | RESOLVED 2026-10-14 — option (b) ([ADR-0002](adr/0002-organization-entitlements-contacts-adopter-decisions.md)) | — | — |
| DEC-003 | Performance targets | RESOLVED 2026-10-14 — adopter-owned (ADR-0002) | — (the template claims no targets) | Each adopter sets targets from its own preview baseline (`perf/run-plan-template.md`) |
| DEC-004 | Data retention, export, and deletion | RESOLVED 2026-10-14 — adopter-owned (ADR-0002) | Deletion and export features remain out of the template; no deletion-completeness claim | Each adopter completes the checklist in `docs/data-inventory.md` |
| DEC-005 | Backup and recovery | RESOLVED 2026-10-14 — adopter-owned (ADR-0002) | No recovery-readiness claim | Each adopter follows the checklist in `docs/operations.md` (a local restore drill exists) |
| DEC-006 | External integration verification | OPEN until verified | Any "sandbox-tested" or "live-tested" claim; Gate E | Owner provides sandbox keys in `.env`; then run `pnpm verify:sandbox` (setup check, Stripe sandbox suite, sandbox e2e) and the `/integrations` checks |
| DEC-007 | Frontend framework, repository layout, toolchain, and API contracts | RESOLVED 2026-10-14 — recommendation approved ([ADR-0001](adr/0001-approved-recommendations.md)) | — | — |
| DEC-008 | Data access path and RLS enforcement model | RESOLVED 2026-10-14 — option A approved (ADR-0001); carried out by the `app_login` role (DB-11, [ADR-0004 §3](adr/0004-cycle-1-adopted-decisions.md)) | — | Validate on Vercel in DEC-001 |
| DEC-009 | Organization membership source of truth and staleness bound | RESOLVED 2026-10-14 — option A approved (ADR-0001); bound 300 s confirmed (ADR-0002) | — | — |
| DEC-010 | Billing state and plan-change policy | RESOLVED 2026-10-14 — recommendation approved (ADR-0001) | — | — |
| DEC-011 | Rate limiting and shared counters | RESOLVED 2026-10-14 — option A approved (ADR-0001) | — | Configure platform rate-limit rules at deployment time |
| DEC-012 | License and community contacts | RESOLVED 2026-10-14 — Apache-2.0 (ADR-0001); contacts are adopter placeholders (ADR-0002) | — | — |
| DEC-013 | Preventing a second subscription while one is unsettled | OPEN (recorded 2026-10-15) — option (B) adopted by delegation 2026-10-30 ([ADR-0004 §2](adr/0004-cycle-1-adopted-decisions.md)); implemented and tested with mocks, sandbox verification NOT RUN | Owner confirmation; sandbox verification (DEC-006) | Owner confirms or reverses option (B) |
| DEC-014 | The diagnostics operator capability: approval (ADM-02) and a second factor for operators | OPEN (recorded 2026-10-30) — option (B) adopted by delegation 2026-10-31 ([ADR-0004 §15](adr/0004-cycle-1-adopted-decisions.md)) | Owner confirmation | Owner confirms or reverses option (B) |
| DEC-015 | Transactional email | OPEN (recorded 2026-11-04) — the provider, Resend, named by the owner on 2026-11-04; the integration is built and tested with mocks, and its defaults await the owner's confirmation | Any product email (EMAIL-01) | Owner answers the entry's questions; a sandbox run (DEC-006) |
| DEC-016 | An MCP surface for AI agents | RESOLVED 2026-12-12 — the read-only baseline as built, off by default, with the `cat` requirement (AUTH-01), a lifetime ceiling on access tokens, read-only tool transactions and a wider sanitizer ([ADR-0005 §1](adr/0005-improvement-round-adopted-decisions.md)); since 2026-12-16 a deleted user's access token is refused once `user.deleted` is processed (AUTH-07, [ADR-0006](adr/0006-owner-answers-round-adopted-decisions.md)) | — (write tools and the root well-known path stay proposals) | Each adopter: turn it on only once the preconditions of its entry hold; a run against a Clerk development instance (DEC-006) |
| DEC-017 | The toolkit's features: their providers, limits and defaults | OPEN (recorded 2026-12-22) — the owner asked for the features that day; how each is built was adopted by delegation ([ADR-0009](adr/0009-toolkit-features.md)); tested with mocks and locally | Tools of the assistant that change something; any "sandbox-tested" claim | Owner confirms or reverses the items of ADR-0009 and answers its questions; sandbox runs (DEC-006) |
| DEC-018 | The integrations round: more packs, API keys, two operator capabilities, and what agents take from the repository | OPEN (recorded 2026-12-26) — the owner asked for the round on 2026-12-25; what was built, and how, was adopted by delegation ([ADR-0010](adr/0010-integrations-round.md)); tested with mocks and locally | A second way to authenticate, and the operator capabilities of the `flags` and `backoffice` packs (ADM-02), as anything but adopted by delegation; any "sandbox-tested" claim | Owner confirms or reverses the items of ADR-0010 and answers its questions |

### 3.3 Decision entries

#### DEC-001 — Python Backend on Vercel

- **Status:** OPEN — mandatory technical validation. Topology B was adopted by delegation on 2026-10-30 ([ADR-0004 §1](adr/0004-cycle-1-adopted-decisions.md)), reversible, awaiting owner confirmation.
- **Owner:** Repository owner.
- **Blocks:**
  - Backend implementation beyond the proof (it ran ahead under deviation D-001, with local-only verification).
  - Final Python framework selection.
  - Validation of DEC-008.
  - Vercel project topology (DEC-007).
- **Rationale:** Python on Vercel is approved. Serverless Python has constraints that can invalidate the backend design if they are discovered late: raw-body access, connection management, cold starts, bundle size, payload limits, and the concurrency model.
- **Impact if unresolved or wrong:** rework of the backend structure, webhook handling, database connection strategy, or deployment target.
- **Proof scope:**
  - A minimal, disposable proof in `proofs/dec-001/`, isolated from template code.
  - It runs locally first. It is deployed to a Vercel **preview** environment only in an owner-authorized Vercel account, using sandbox or test credentials only.
  - Production deployment is out of scope unless separately authorized.
  - Candidate framework: FastAPI (ASGI) with Pydantic v2. This is a recommendation that the proof must validate.
- **Local proof (2026-10-14):** [`proofs/dec-001/`](../proofs/dec-001/README.md), with results in [`evidence/dec-001-vercel-python.md`](evidence/dec-001-vercel-python.md). It found three defects, all fixed. Items that only the platform can show remain `NOT VERIFIED`.
- **Topology (adopted by delegation, 2026-10-30):** option B, one Vercel project with Vercel Services: `web` and `api` and the crons in the root [`vercel.json`](../vercel.json) ([ADR-0004 §1](adr/0004-cycle-1-adopted-decisions.md)). The condition in the evidence record ("Services generally available") is **not met**: Services is Beta on all plans. Every project variable reaches both services, so FE-02 holds in the code and not at the environment level (T-22). Whether the Next.js proxy runs inside a service is **NOT VERIFIED**: Vercel's reference says "Middleware is not supported inside a service" and `vercel build` emits the proxy anyway ([sources](evidence/dec-001-vercel-python.md#nextjs-proxy-under-services-not-verified)). Page protection therefore has a second, client-side layer (FE-15), and the API authorizes every operation either way. The two-minute check for the first preview is in [`proofs/dec-001/README.md`](../proofs/dec-001/README.md#first-preview-the-two-minute-check).
- **Required evidence.** Record each item as `PASS`, `FAIL`, or `NOT VERIFIED`, with method, environment, date, and commit:
  1. **Runtime and framework:** the supported Python version and the candidate framework serve requests locally and in preview.
  2. **Dependency packaging:**
     - The intended dependency set installs from a lockfile. It includes the framework, PostgreSQL driver, Stripe SDK, a JWT/JWKS verification library, the Sentry SDK, the PostHog SDK, and an HTTP client.
     - The packaged deployment fits the limits. Bundle size is recorded.
  3. **Limits:** documented and observed values for maximum duration, memory, bundle size, and request/response payload size. Observed behavior when each is exceeded: status code, logs, and client experience.
  4. **Cold starts:** latency of the first request after idle and after deploy. Report the distribution and the sample size.
  5. **Concurrency:**
     - Behavior of module-level state and connection pools when one instance serves concurrent requests.
     - No cross-request data leakage.
  6. **Database:**
     - Connection through the Supabase connection pooler.
     - Connection count under concurrency.
     - Driver compatibility with the pooler mode, including prepared statements.
     - Behavior when the database is unreachable.
     - Transaction-local tenant context as required by DEC-008, option A.
  7. **Errors and timeouts:**
     - An unhandled exception returns a sanitized 5xx without stack traces.
     - A function timeout produces an observed status and client behavior.
     - An upstream timeout is handled within bounds.
  8. **Stripe webhooks:**
     - The route is reachable.
     - The handler receives the body byte-for-byte as Stripe signed it.
     - Signature verification passes for genuine sandbox or Stripe CLI events. It fails for an altered body, a wrong secret, and a stale timestamp.
     - A non-2xx response causes Stripe to retry.
     - Duplicate deliveries are observed and handled.
  9. **Environment parity:**
     - Environment-variable scoping across local, preview, and production configuration.
     - Server secrets are absent from frontend output.
     - Differences between environments are recorded.
  10. **Topology:** the frontend and the Python API coexist in the candidate layout from DEC-007 (one project, multiple services, or separate projects). Routing, same-origin/CORS, and preview URL behavior are recorded.
- **Provider-documented starting points** (NOT VERIFIED; confirm against current Vercel documentation during the proof):
  - Python 3.12–3.14 is listed as supported on Fluid Compute.
  - The default maximum function duration is 300 s.
  - Request and response bodies are limited to 4.5 MB.
  - Fluid Compute can serve concurrent requests from one instance, so module-level state must be concurrency-safe.
- **Known risks to examine:**
  - Transaction-mode pooling and driver prepared-statement caching.
  - Connection exhaustion under bursts.
  - Large SDK footprints.
  - Middleware or platform alteration of the raw body.
  - Cold-start latency on webhook delivery.
- **Resolution criteria:**
  - The proof report exists at `dev-docs/evidence/dec-001-vercel-python.md`.
  - Every item is `PASS`, or each `FAIL` has an owner-approved mitigation, or the owner decides on escalated alternatives.
  - An ADR records the framework and topology.
- **Interim rule:**
  - No backend code exists outside the proof. *(Superseded on 2026-10-14 by deviation D-001: the template was implemented ahead of the proof, with local-only verification.)*
  - If a required capability fails, stop the affected work and present alternatives.
  - Do not change the deployment provider or add infrastructure without approval.

#### DEC-002 — Individual Billing and Organization Entitlements

- **Status:** RESOLVED 2026-10-14 — option (b): an individual's Pro applies to their own actions in every organization they belong to and is never shared. See [ADR-0002](adr/0002-organization-entitlements-contacts-adopter-decisions.md) and §9.9. The text below is kept as the decision record.
- **Owner:** Repository owner.
- **Blocks:** `BILL-ORG-*` requirements and any feature that is paid within an organization context.
- **Rationale:** the subscription owner is the individual user. Organization membership and isolation are also required, but the relationship between an individual's Pro subscription and organization access is undefined. A wrong guess either leaks paid features to non-payers or locks payers out, and it shapes the schema.
- **Questions:**
  1. Do Pro entitlements apply only to the subscriber's personal context, or can the subscriber use them within organization contexts?
  2. Which organization operations, if any, require paid access?
  3. What happens when a subscriber joins or leaves an organization?
  4. How do membership removal, role changes, cancellation, and account deletion affect access?
  5. Can organization administrators manage members without granting those members the subscriber's paid entitlements?
- **Options for discussion** (no recommendation; this is a business decision):
  - (a) Pro applies only in the subscriber's personal context.
  - (b) The subscriber's Pro applies to the subscriber's own actions in any organization they belong to, and is never shared with other members.
  - (c) Organization-level plans. This would introduce an organization as a billing owner, which conflicts with the approved individual-ownership model and therefore requires an explicit change to §2.
- **Impact:**
  - The entitlement model, and whether organization entitlement records exist.
  - The schema, UI, tests, and Stripe metadata.
- **Required evidence:**
  - Written answers from the owner.
  - An entitlement truth table covering: subscriber vs. non-subscriber × personal vs. organization context × role × membership state × subscription state.
- **Resolution criteria:** the approved truth table is recorded in §9.9 and in an ADR, tests are derived from it, and the traceability matrix is updated.
- **Interim rule:**
  - Personal context: Free or Pro according to the individual subscription.
  - Organization context: authorization is evaluated independently of billing, and entitlement evaluates to "not entitled".
  - No paid feature is exposed in organization contexts.
  - Organization administration works regardless of billing.

#### DEC-003 — Performance Targets

- **Status:** RESOLVED 2026-10-14 — accepted as **adopter-owned** (ADR-0002). The template ships the harness, local reference results, and `perf/run-plan-template.md`, and claims no targets. The text below is kept as the decision record, and each adopter follows its sequence.
- **Owner:** Repository owner.
- **Blocks:** quantitative performance acceptance (Gate D).
- **Rationale:** targets set before measurement are arbitrary. Targets must reflect observed behavior, expected usage, and platform limits.
- **Sequence:**
  1. Establish a reproducible baseline.
  2. Run controlled load, stress, spike, and soak tests.
  3. Identify bottlenecks and saturation points.
  4. Propose quantitative targets based on observed performance and expected usage.
  5. Obtain owner approval of the targets before declaring performance acceptance complete.
- **Required evidence:** reports per §15.2. Each report includes:
  - p50, p95, and p99 latency where applicable;
  - throughput, error rates, and concurrency;
  - resource usage and test duration;
  - environment, dataset, request mix, and limitations.
- **Resolution criteria:** an owner-approved targets table is recorded in §15.4. For each endpoint class it states the metric, percentile, threshold, environment, and workload.
- **Interim rule:**
  - Reports may establish baselines and document observed limits.
  - No report may claim that an undefined target has been met.

#### DEC-004 — Data Retention, Export, and Deletion

- **Status:** RESOLVED 2026-10-14 — accepted as **adopter-owned** (ADR-0002). The template ships the data inventory and an adopter checklist (`docs/data-inventory.md`). It has no deletion or export feature and makes no deletion-completeness claim. The interim rule below stays in force for template code. For question 2 the code takes one default so that a user who deleted their Clerk account is not billed on: their subscription is set to end at the period's end ([ADR-0004 §21](adr/0004-cycle-1-adopted-decisions.md), BILL-16); the adopter's policy replaces it. Since 2026-12-16 (decided by the owner) the user is also marked deleted, so their remaining tokens are refused (AUTH-07); the mark erases nothing.
- **Owner:** Repository owner.
- **Blocks:** account deletion and data export features, and any claim that deletion is complete.
- **Rationale:** personal data lives in the application database, Clerk, Stripe, PostHog, Sentry, logs, and backups. Each has different deletion capabilities and retention obligations.
- **Questions:**
  1. What does account deletion remove or anonymize in each system?
  2. What happens to an active subscription on deletion?
  3. What happens to organizations where the deleted user is the only owner?
  4. What is the scope and format of data export?
  5. What are the retention periods for audit logs, billing records, webhook ledger entries, logs, and telemetry?
  6. Which records must be retained (legal, tax, fraud), and under what access restrictions?
  7. What is the expected time to complete deletion?
  8. What are the analytics consent requirements, and in which jurisdictions do they apply?
- **Impact:** schema (soft vs. hard delete, anonymization), provider API usage, telemetry identifiers, and documentation.
- **Required evidence:**
  - A data inventory listing each personal-data element, its location, purpose, and retention. Maintained from P3 onward.
  - Verified provider deletion capabilities: documentation plus a sandbox test where possible.
- **Resolution criteria:**
  - The approved policy is recorded in an ADR.
  - The inventory is complete.
  - Deletion and export tests pass against the application database and sandbox providers.
- **Interim rule:**
  - Do not implement irreversible deletion.
  - Never delete payment records.
  - Never claim complete deletion.

#### DEC-005 — Backup and Recovery

- **Status:** RESOLVED 2026-10-14 — accepted as **adopter-owned** (ADR-0002). The template ships the local restore drill and an adopter checklist with a hosted restore-test procedure (`docs/operations.md`). It makes no recovery-readiness claim.
- **Owner:** Repository owner.
- **Blocks:** recovery-readiness claims and Gate E.
- **Questions:**
  - Recovery point objective and recovery time objective.
  - Backup frequency and retention.
  - Acceptable data-loss window.
  - Who may initiate a restore.
  - Which Supabase plan capabilities apply (point-in-time recovery availability depends on the plan).
- **Required evidence:**
  - Documented backup capabilities for the selected service plans.
  - A timed restore into an isolated, non-production project containing synthetic data, with the restored data integrity checked.
- **Resolution criteria:** approved objectives, a documented procedure in `docs/`, and a passing restore test recorded in `dev-docs/evidence/`.
- **Interim rule:** make no recovery-readiness claims.

#### DEC-006 — External Integration Verification

- **Status:** OPEN until verified.
- **Owner:** Repository owner.
- **Blocks:** any classification of an integration as sandbox-tested or live-tested, and Gate E.
- **Integration modes** (also defined in §5.2):
  - `mock`: deterministic in-process fake; no network.
  - `sandbox`: the provider's test mode or sandbox account.
  - `live`: production credentials.
  - `disabled`: off; no provider is called (analytics, error reporting, and the LLM check).
- **Mocked tests never prove connectivity.**

| Provider | Credentials (names only, never values) | Callback / configuration surfaces | Verification procedure |
|---|---|---|---|
| Clerk | Publishable key; secret key; JWT verification key or JWKS URL (the key, `CLERK_JWT_KEY`, is read by the API and, as `clerkMiddleware`'s `jwtKey`, by the web proxy); webhook signing secret (if DEC-009 uses webhooks) | Sign-in/up redirect URLs; allowed origins / authorized parties; webhook endpoint; Organizations enabled with **Membership optional** (personal accounts allowed) | Sandbox: development instance with synthetic users; verify token validation, session expiry, organization membership changes |
| Stripe | Secret key (test mode/sandbox); publishable key; per-endpoint, per-environment webhook signing secret; Pro monthly and yearly price IDs | Checkout success/cancel URLs; Customer Portal return URL (if DEC-010 adopts it); webhook endpoint | Sandbox: Stripe CLI and test clocks for checkout, renewal, failure, cancellation, reactivation, retry |
| Supabase | Pooled connection string for the `app_login` role (`DATABASE_URL`); separate migration-role connection string (`MIGRATION_DATABASE_URL`); project URL | Network restrictions; roles; RLS | Sandbox: non-production project; migrations, RLS tests, connection behavior under load |
| PostHog | Project ingest key (public); host | Allowed domains; data retention settings | Sandbox: separate non-production project; event allowlist and redaction checks |
| Sentry | Frontend and backend DSNs; auth token, organization slug, and project slug for source maps (the web project's build environment, not CI) | Environments; scrubbing rules; sample rates | Sandbox: separate project or environment; redaction checks |
| LLM provider | API key; model identifier (neither is needed with `LLM_MODE=disabled`) | Spend limits at the provider | Provider not yet selected. Sandbox: a minimal-token connectivity check under an approved spending cap |

- **Clerk Organizations setting.** The template needs personal accounts (TEN-01: the personal workspace and the personal Pro context). Clerk's default for applications created since 2025-08-22 is Membership required, under which every user must create or join an organization and has no personal workspace: the documentation says "This is the default setting since on August 22, 2025" ([Clerk: configure organizations](https://clerk.com/docs/guides/organizations/configure)). Only a person can change it, in the Clerk dashboard or with `npx clerk@latest enable orgs` without `--force-selection`; the instance secret key cannot (the Backend API has no field for it, per the review).
- **Required evidence:** for each provider, a dated evidence record stating the mode, environment, procedure, and result. Live verification happens only with explicit authorization.
- **Automated entry points** (built, tested with mocks or locally, **NOT RUN** against any provider): `pnpm check:setup [--send-test-events]` (the probes behind `/integrations`, an evidence block, and the manual steps still needed), `pnpm setup:stripe`, `pnpm test:stripe-sandbox` (`apps/api/tests/sandbox/`), and `pnpm verify:sandbox`, which runs the setup check, the Stripe sandbox suite, and the signed-in end-to-end tests, each only when its keys are present, and prints a record in the form of section 20.
- **Resolution criteria:** each provider is classified as mocked, sandbox-tested, or live-tested, with evidence. The LLM provider is selected and recorded.
- **Interim rule:** every integration is reported as `mocked`.

#### DEC-007 — Frontend Framework, Repository Layout, Toolchain, and API Contracts

- **Status:** RESOLVED 2026-10-14 — the owner approved the recommendation; see [ADR-0001](adr/0001-approved-recommendations.md). The text below is kept as the decision record. Local PostgreSQL is a plain PostgreSQL 17 image (`pnpm db:up`), not the Supabase CLI listed under Toolchain: deviation D-004.
- **Owner:** Repository owner.
- **Blocks:** scaffolding (P2).
- **Rationale:** strict TypeScript is approved, but the framework is not. That choice determines routing, rendering, Clerk integration, Vercel topology, and where server-side code may run.
- **Options:**
  - **Frontend:**
    - (a) **Next.js (App Router).** First-class Vercel and Clerk support, plus static or server rendering for public pages. Risk: it adds a second server runtime where business logic or secrets could leak; FE-02 mitigates this.
    - (b) **Vite + React SPA.** The strictest boundary (static assets only) and the simplest mental model. Weaker for server-rendered public pages, and auth redirects are client-side.
  - **Layout:**
    - `apps/web` — frontend.
    - `apps/api` — Python backend.
    - `packages/contracts` — generated API types.
    - `supabase/` — migrations and seed.
    - `perf/` — performance scripts.
    - `scripts/` — template init and guarded maintenance commands.
    - `docs/` — adopter-facing documentation.
    - `dev-docs/` — this specification, ADRs, and evidence.
  - **Contracts:** the Python API's OpenAPI document, generated from Pydantic models, is the single source of truth. TypeScript types and client code are generated from it, and CI fails on drift.
  - **Toolchain:**
    - Node.js 24 LTS with pnpm; Python (version per DEC-001) with uv.
    - Python: Ruff for lint, format, and security rules; mypy or Pyright in strict mode.
    - TypeScript: `strict` plus `noUncheckedIndexedAccess`; ESLint with boundary rules; Prettier.
    - Tests: Vitest with Testing Library; pytest; Playwright with axe-core; k6 for performance.
    - Scanning: gitleaks for secrets; pip-audit plus `pnpm audit` or OSV-Scanner for dependencies; Semgrep or CodeQL for static analysis; a license checker.
    - Local PostgreSQL: Supabase CLI, which requires Docker.
- **Recommendation:**
  - Frontend option (a), with FE-02 enforced by lint rules.
  - The layout, contract approach, and toolchain above.
  - Vercel topology as validated by DEC-001.
- **Impact:** every later phase.
- **Required evidence:** owner choice, plus DEC-001 confirmation that the topology works.
- **Resolution criteria:** an ADR is recorded, and §4 and §6 are updated with the final names.
- **Interim rule:** no scaffolding.

#### DEC-008 — Data Access Path and RLS Enforcement Model

- **Status:** RESOLVED 2026-10-14 — the owner approved the recommendation; see [ADR-0001](adr/0001-approved-recommendations.md). The text below is kept as the decision record. Option A is carried out by the `app_login` role: DB-11 and [ADR-0004 §3](adr/0004-cycle-1-adopted-decisions.md).
- **Owner:** Repository owner.
- **Blocks:** schema, RLS policies, and repository implementation (P3).
- **Options:**
  - **(A) Backend-only data access.**
    - The browser never connects to Supabase.
    - The Python API connects as a dedicated least-privilege role. The role is not the table owner and has no `BYPASSRLS`.
    - For each transaction, the API sets transaction-local user and tenant context. RLS policies enforce tenant isolation as defense-in-depth beneath application authorization.
    - Migrations run under a separate privileged role that exists only in the migration step.
  - **(B) Direct client access.**
    - The browser queries Supabase directly, using Clerk-issued tokens through Supabase's third-party authentication support. RLS is keyed on token claims.
    - Less backend code, but two enforcement paths and a larger exposed surface.
- **Recommendation:** (A). It keeps a single authoritative enforcement path in the approved Python backend.
- **Impact:** schema, policies, connection strategy, tests, and performance.
- **Required evidence:**
  - Owner choice.
  - DEC-001 item 6 shows that transaction-local context works through the pooler.
  - An RLS test plan per DB-07.
- **Resolution criteria:** an ADR is recorded, and §8 is updated.
- **Interim rule:** no schema or policies beyond the proof.

#### DEC-009 — Organization Membership Source of Truth and Staleness Bound

- **Status:** RESOLVED 2026-10-14 — the owner approved the recommendation; see [ADR-0001](adr/0001-approved-recommendations.md). Staleness bound confirmed at 300 s ([ADR-0002](adr/0002-organization-entitlements-contacts-adopter-decisions.md)). The text below is kept as the decision record.
- **Owner:** Repository owner.
- **Blocks:** tenancy implementation (P3).
- **Options:**
  - **(A) Clerk Organizations is the source of truth** for organizations, memberships, roles, and invitations. The application database keeps a mirror, synchronized by signature-verified Clerk webhooks plus periodic reconciliation.
  - **(B) The application database is the source of truth.** Clerk is used only for authentication, and invitations and email delivery become application responsibilities (possibly new infrastructure).
- **Questions:**
  1. The role set.
  2. The maximum acceptable delay between a membership removal or role change and its enforcement on the next request.
  3. Whether at least one owner per organization is enforced.
  4. Invitation behavior.
- **Recommendation:** (A). The owner must approve a staleness bound. Authorization checks the mirrored membership on every request and never relies on token claims alone.
- **Impact:** schema, sync and reconciliation, the negative tests NT-05 and NT-06, and UI components.
- **Required evidence:** owner choice and staleness bound; DEC-006 sandbox verification of the sync path.
- **Resolution criteria:** an ADR is recorded, the bound is recorded in TEN-07, and NT-05 measures against it.
- **Interim rule:** no tenancy implementation.

#### DEC-010 — Billing State and Plan-Change Policy

- **Status:** RESOLVED 2026-10-14 — the owner approved the recommendation; see [ADR-0001](adr/0001-approved-recommendations.md). The text below is kept as the decision record.
- **Owner:** Repository owner.
- **Blocks:** the billing transitions marked "DEC-010" in §9.5, and plan-change implementation (P4).
- **Questions:**
  1. Does Pro access continue while a subscription is `past_due` during Stripe's retry period?
  2. What proration behavior applies for monthly↔yearly switches, and do switches take effect immediately or at period end?
  3. Which cancellation mode (immediate or end-of-period) does the default UI offer? Both must be supported technically.
  4. Is plan, payment-method, and invoice management done through Stripe's Customer Portal or an in-app UI?
  5. Are trials supported? They are not in the approved scope.
  6. What currency applies, and is tax calculation enabled?
  7. What happens to data or usage above Free limits after a downgrade?
- **Recommendation:**
  - Use the Customer Portal for payment methods, invoices, cancellation, and interval switching.
  - Keep Pro during `past_due` until Stripe moves the subscription to `unpaid` or `canceled`.
  - Make end-of-period cancellation the default.
  - No trials.
  - A single, configurable currency.
  - Tax calculation disabled by default and documented as an adopter decision.
- **Impact:** entitlement matrix, UI copy, tests, and Stripe configuration documentation.
- **Required evidence:** owner policy, then sandbox tests with Stripe test clocks.
- **Resolution criteria:** an ADR is recorded, §9.5 and §9.6 are updated, and transition tests are added.
- **Interim rule:** implement only the matrix rows whose entitlement is unambiguous.

#### DEC-011 — Rate Limiting and Shared Counters

- **Status:** RESOLVED 2026-10-14 — the owner approved the recommendation; see [ADR-0001](adr/0001-approved-recommendations.md). The text below is kept as the decision record.
- **Owner:** Repository owner.
- **Blocks:** rate limiting (SEC-09), LLM budget enforcement (LLM-06), and P5.
- **Rationale:** serverless instances do not share memory, so per-instance counters cannot bound global usage or spend.
- **Options:**
  - **(A)** Platform-level rate-limit rules for coarse per-IP limits (availability depends on the Vercel plan; verify), plus PostgreSQL-backed counters for per-user, per-tenant, and LLM budget limits. No new infrastructure.
  - **(B)** A managed Redis-compatible store. This is new infrastructure and requires approval.
  - **(C)** Per-instance limits only. Insufficient on its own; acceptable only as an additional local concurrency bound.
- **Questions:**
  1. Limits per endpoint class.
  2. LLM budget per user and globally.
  3. Behavior when a limit is reached. The proposal is `429` with `Retry-After`.
- **Recommendation:** (A), revisited after the performance baseline.
- **Required evidence:** owner choice; platform-feature availability verified; database counter overhead measured in P7.
- **Resolution criteria:** an ADR, with limits configured and tested.
- **Interim rule:** per-instance concurrency bounds and request-size limits only. Rate limiting is reported as `BLOCKED`.

#### DEC-012 — License and Community Contacts

- **Status:** RESOLVED 2026-10-14 — license is **Apache-2.0** (ADR-0001). The vulnerability-reporting channel and Code of Conduct enforcement contact are **adopter placeholders** (`{{SECURITY_CONTACT}}`, `{{CONDUCT_CONTACT}}`). `init-template` fills them in, and `check:placeholders` fails in a renamed project that still has them (ADR-0002).
- **Owner:** Repository owner.
- **Blocks:** `LICENSE`, `SECURITY.md`, and `CODE_OF_CONDUCT.md` content; Gate A.
- **Questions:**
  1. The license (for example MIT or Apache-2.0; Apache-2.0 includes an explicit patent grant).
  2. The copyright holder name.
  3. The vulnerability-reporting channel. GitHub private vulnerability reporting is recommended; enabling it is a remote setting that requires authorization.
  4. The Code of Conduct enforcement contact.
- **Required evidence:** owner choice.
- **Resolution criteria:** the files exist with approved content, and no personal contact details are added without consent.
- **Interim rule:** no license file. Gate A remains `BLOCKED`.

#### DEC-013 — Preventing a Second Subscription While One Is Unsettled

- **Status:** OPEN — recorded 2026-10-15 by the review of the billing module. **Option (B) adopted by delegation on 2026-10-30** ([ADR-0004 §2](adr/0004-cycle-1-adopted-decisions.md)), reversible, awaiting owner confirmation. BILL-07 implements it; it is tested with mocks, and the sandbox verification below is NOT RUN.
- **Owner:** Repository owner.
- **Blocks:** owner confirmation, and sandbox verification of the flow (DEC-006).
- **Rationale:** BILL-07 used to refuse checkout only when the user already had an *entitling* subscription. A user whose subscription is `unpaid` or `paused`, who has a paying subscription on a price outside the catalog, or who starts two checkouts in two tabs, could complete a second checkout. Stripe then holds two subscriptions and charges both. The entitlement decision picks one, so nothing visible goes wrong except the second charge. *Correction (2026-10-30): this entry first named `incomplete` subscriptions from failed Checkout payments. Since API version 2025-03-31.basil, Stripe creates the subscription only after payment completes, and "Failed payment attempts no longer result in an incomplete subscription with a finalized invoice" ([Stripe changelog](https://docs.stripe.com/changelog/basil/2025-03-31/checkout-legacy-subscription-upgrade)). So `incomplete` is only a defensive block.*
- **Already in place (no policy change):** synchronization logs `billing_multiple_entitling_subscriptions` when one user has more than one entitling subscription, and `docs/operations.md` tells operators to cancel and refund the duplicate.
- **Options:**
  - **(A)** Refuse checkout while any non-terminal subscription exists (`incomplete`, `past_due`, `unpaid`, `paused`), and send the user to the Customer Portal instead.
  - **(B)** (A) plus storing the open Checkout Session per user and expiring it before creating another, which closes the two-tab case.
  - **(C)** Keep BILL-07 as is and rely on detection and manual refunds.
- **Recommendation:** (B). Adopted by delegation.
- **Required evidence:** owner choice; sandbox verification of the chosen flow with Stripe test cards for asynchronous and authentication-required payments (DEC-006).
- **Resolution criteria:** BILL-07 updated, tests for each refused state and for the two-tab case. Done with mocks (`apps/api/tests/integration/test_billing.py`); the owner's approval and the sandbox run remain.
- **Interim rule:** option (B) as built (BILL-07). Detection (`billing_multiple_entitling_subscriptions`) and the operator procedure stay.

#### DEC-014 — The Diagnostics Operator Capability

- **Status:** OPEN — recorded 2026-10-30 by the cycle 1 review (finding `secarch-adm02-operator-approval`). Option (B) was adopted by delegation on 2026-10-31 ([ADR-0004 §15](adr/0004-cycle-1-adopted-decisions.md)): reversible, awaiting owner confirmation.
- **Owner:** Repository owner.
- **Blocks:** the owner's confirmation of the ADM-02 entry. Nothing else: the capability exists as described below.
- **Rationale:** ADM-02 requires a register entry and approval for any operator or support capability. The diagnostics tooling had neither. A signed-in user whose Clerk user ID is in `DIAGNOSTICS_OPERATOR_IDS` can read the integration configuration report and run authenticated checks against the configured providers (a Sentry test event, a PostHog event, Clerk and Stripe calls, the LLM provider). It is on by default outside production, can be switched on in production with `DIAGNOSTICS_ENABLED=true`, answers 404 to everyone else, is rate-limited, and audits every run and refusal. `POST /api/v1/llm/check` applies the same policy ([ADR-0004 §23](adr/0004-cycle-1-adopted-decisions.md)) and answers 404 to everyone else; since 2026-12-11 an operator's run writes an `llm:check` audit entry, except while `LLM_MODE=disabled` ([ADR-0005 §13](adr/0005-improvement-round-adopted-decisions.md)). In `local` with no operators listed, any signed-in user is an operator. An operator is a listed account with a valid session: no second factor is required. It was introduced after a broken-access-control review ([evidence](evidence/2026-10-14-diagnostics-perf-local.md)). Its defaults were chosen during implementation and have not been approved by the owner.
- **Questions:**
  1. Should the capability exist in the template, and in which environments?
  2. Is a single factor enough for an operator outside `local`?
  3. Who may be listed, and where (Clerk user IDs differ per instance)?
- **Options:**
  - **(A)** Keep the current model and require a verified second factor for operators outside `APP_ENV=local`: expose the session token's `fva` claim from `ClerkTokenVerifier`, and answer 404 when the second factor is unverified or older than 60 minutes. The review notes that Clerk v2 session tokens carry `fva` by default ([session tokens](https://clerk.com/docs/guides/sessions/session-tokens); not re-read for this entry). Needs code and tests; not built.
  - **(B)** Keep the current model without the second-factor rule.
  - **(C)** Diagnostics only in `local` and `preview`.
- **Recommendation:** (B) for the template, with multi-factor authentication required at the identity provider for every listed operator. (A) is the stronger rule, but it cannot be exercised against a real Clerk instance here, and it would put MFA enrolment in front of the first preview check, which runs on the Integrations page. An adopter who enables diagnostics in production should choose (A).
- **Impact:** the diagnostics module, the identity verifier, their tests, and the operations guide.
- **Required evidence:** owner choice; for (A), tests for an unverified and a stale second factor.
- **Resolution criteria:** an ADR records the choice, and the ADM-02 row of §21 is updated.
- **Interim rule:** the current model, as built. The capability stays off in production unless `DIAGNOSTICS_ENABLED=true`.

#### DEC-015 — Transactional Email

- **Status:** OPEN — recorded 2026-11-04. The provider is the owner's choice: on 2026-11-04 the owner named Resend in the template's minimum set of integrations ("The minimum is supabase, stripe, clerk, vercel, resend"), which is the approval ARCH-09 asks for a new service. The integration was built the same day (§10.2). Its defaults, listed in question 4, were chosen during implementation and have not been approved by the owner. No product email is built.
- **Owner:** Repository owner (the defaults); each adopter (the product emails).
- **Blocks:** any product email (EMAIL-01): which emails the template, or a module generated from it, sends. Nothing else: the port, the adapter, the mock, and the check exist.
- **Rationale:** a SaaS sends transactional email (invitations, receipts, notices), and the owner put an email provider in the minimum. Email sends personal data (recipient addresses and content) to one more processor (DEC-004), costs quota, and can reach real people from a non-production environment by mistake (T-23).
- **Questions:**
  1. Does the template send any email itself (for example a welcome email, or a notice that a subscription will end), or does it only provide the capability?
  2. Where does a recipient's address come from at send time? The template stores none; for a user, Clerk holds it.
  3. Does the template receive Resend's webhooks (deliveries, bounces, complaints) and keep a suppression list?
  4. Are the defaults right? In sandbox mode only Resend's test addresses (`@resend.dev`) and `EMAIL_SANDBOX_RECIPIENTS` receive email; the check sends one email to `delivered@resend.dev`, only from the Integrations page and from `pnpm check:setup --send-test-events`; live mode refuses a sender on `resend.dev`; at most two sends are in flight per instance; a send times out after 10 s.
- **Impact:** the email module, the diagnostics catalogue, configuration, the data inventory, and the threat model.
- **Required evidence:** the owner's answers; a sandbox run of `pnpm check:setup --send-test-events` (DEC-006).
- **Resolution criteria:** an ADR records the answers, and §10.2 and the EMAIL rows of §21 are updated.
- **Interim rule:** the capability as built, and no product email.

#### DEC-016 — An MCP Surface for AI Agents

- **Status:** RESOLVED 2026-12-12 — the owner confirmed the read-only baseline as built (question 1) and answered the questions below: the readings stricter than Clerk's SDK stay (question 2); a ceiling the API itself sets on an access token's lifetime (question 3); no new tools (question 4); API-01 is not amended (question 5). The same decision requires a session token's `cat` header (precondition 1), runs a tool's database work in read-only transactions (AGT-05) and widens the sanitizer (AGT-07). On 2026-12-16 the owner also decided that a deleted user's tokens are refused once `user.deleted` is processed (AUTH-07; question 3 below and "Accepted risks"; [ADR-0006](adr/0006-owner-answers-round-adopted-decisions.md)). See [ADR-0005 §1 and "Answered by the owner on 2026-12-12"](adr/0005-improvement-round-adopted-decisions.md#answered-by-the-owner-on-2026-12-12). The text below is kept as the decision record. Recorded 2026-12-11; a read-only baseline was adopted by delegation that day. It is off by default (`MCP_ENABLED` unset or `false`: nothing is mounted, and its paths answer `404`) and tested with mocks only.
- **Owner:** Repository owner (whether the template ships it, and its defaults); each adopter (turning it on, the Clerk configuration, the tools).
- **Blocks:** write tools; the root `/.well-known/oauth-protected-resource` path (it amends API-01); turning it on in a deployment before the preconditions below hold. Since 2026-12-12 write tools and the root path are proposals the owner did not take up; a new decision would be needed to build either.
- **Rationale:** the owner named MCP among the areas to improve. An agent surface must keep the tenancy, authorization, limits and logs of the HTTP API, and the obvious shortcuts break that: forwarding the user's token from another service (token passthrough, which MCP forbids), or exposing every operation of the OpenAPI document.
- **Preconditions for turning it on in a deployment:**
  1. Settled (decided by the owner on 2026-12-12): the API requires a session token's `cat` header, as the web proxy's `@clerk/backend` 3.28 does (AUTH-01). Turning on an OAuth application, CIMD or DCR in Clerk is what makes the instance issue other kinds of token; the API refuses, as a session token, any token whose header does not name the session category. Whether real session tokens carry the header is NOT VERIFIED until a sandbox sign-in (DEC-006).
  2. The web's `@clerk/backend` is at 3.28.0 or later before CIMD, DCR or an `openid` OAuth application is turned on (GHSA-wpqf-h9rq-rg73: ID tokens accepted as session tokens).
  3. `CLERK_AUDIENCE` is unset or differs from the MCP resource: the API refuses to start with MCP on when they are equal.
  4. Clerk is configured as [`docs/integrations.md`](../docs/integrations.md#mcp-clients-optional) describes.
- **Accepted risks of the baseline:** an access token is verified offline, so revoking consent, deleting the OAuth client, and banning or locking the user take effect only when it expires (one day by Clerk's documentation; deleting it, once `user.deleted` is processed: AUTH-07). The API refuses a token that lives longer than `MCP_ACCESS_TOKEN_MAX_LIFETIME_SECONDS` (`exp` minus `iat`; a day by default and at most), so this window ends at most a day after the token was issued, whatever Clerk issues (question 3, decided by the owner on 2026-12-12). Since 2026-12-16 (decided by the owner), once `user.deleted` is processed the deleted user's access token is refused at every tool call that reads data (AUTH-07); revoking consent, deleting the OAuth client, and banning or locking the user still take effect only at expiry. Organization access is re-read within 300 s (DEC-009).
- **Questions:**
  1. Should the template ship this surface, off by default, as built? *Answered 2026-12-12: yes.*
  2. Is Clerk, with JWT access tokens, consent on and CIMD preferred over DCR, the right authorization server? Are the readings stricter than Clerk's SDK right (`typ` compared exactly; a `null` `scp`, `scope` or `granted_orgs` refused)? If Clerk's OAuth `iss` differs from the issuer the API derives for sessions (NOT VERIFIED), every access token is refused: should the API follow Clerk's? *Answered 2026-12-12: Clerk as built, and the stricter readings stay; the issuer stays the one the API derives, NOT VERIFIED until a run against a Clerk development instance.*
  3. Is the revocation window acceptable? The options are a deleted marker on `app.users` that `personal()` refuses (a migration, which also narrows the session gap), opaque tokens checked with Clerk on every request, a shorter access-token lifetime, or a ceiling the API itself sets on an access token's lifetime (`exp - iat`), which refuses a longer token whatever Clerk issues. *Answered 2026-12-12: the ceiling, as the setting `MCP_ACCESS_TOKEN_MAX_LIFETIME_SECONDS` (default and maximum 86400 s, minimum 60; AGT-03). The other options are not built and stay proposals.* *On 2026-12-16 the owner also decided the deleted marker: built as AUTH-07 (migration `20261216000100`). Opaque tokens and a shorter lifetime stay proposals.*
  4. Which tools beyond `list_projects`, `list_organizations` and the `list_<module>` tool of each generated module? Write tools need human confirmation in the client, the OAuth client recorded in the audit log (a migration), idempotency keys, and counting against the write limit. Billing tools are never built (§17 rule 5). *Answered 2026-12-12: no new tools; write tools stay a proposal.*
  5. Should API-01 be amended for the root well-known path? That needs a `vercel.json` rewrite, the same rewrite in `next.config.ts`, and the path excluded from the proxy. *Answered 2026-12-12: not now; it stays a proposal.*
- **Impact:** the identity module, the kernel's contribution contract, configuration, the threat model (boundary 7, T-24 to T-26), the data inventory, and the AGT rows of §21.
- **Required evidence:** the owner's answers (recorded 2026-12-12); a run against a Clerk development instance (DEC-006), NOT RUN.
- **Resolution criteria:** an ADR records the answers, and §7.5 and the AGT rows of §21 are updated. Done on 2026-12-12 ([ADR-0005](adr/0005-improvement-round-adopted-decisions.md#answered-by-the-owner-on-2026-12-12), [evidence](evidence/2026-12-12-owner-decisions-round.md)).
- **Interim rule:** the capability as built: off by default, read-only tools only. Since 2026-12-12 this is the decided rule, not an interim one.

#### DEC-017 — The Toolkit's Features: Their Providers, Limits and Defaults

- **Status:** OPEN — recorded 2026-12-22. The features are the owner's: that day the owner asked for "pre made common features", modular, that any coding agent can take from this public repository, and named online search, website scraping, RAG, a basic AI agent that works with any model provider (Anthropic, OpenAI, Gemini, Mistral), and the upload and ingestion of documents, "or anything else needed", under which notifications and outgoing webhooks were chosen. That request is the approval ARCH-09 and LLM-01 ask for. How each is built was handed over: the choices are recorded in [ADR-0009](adr/0009-toolkit-features.md), adopted by delegation.
- **Owner:** Repository owner (what the template ships, and its defaults); each adopter (which features, which provider, the budgets, the keys).
- **Blocks:** tools of the assistant that change something (AST-03); any "sandbox-tested" or "live-tested" claim about their providers (DEC-006).
- **Rationale:** each feature sends data to a new processor, costs money per use, or reads text from strangers. Which providers, how much may be spent, and what a model may do on its own are decisions with consequences for privacy, cost and security, so they are written down and kept open.
- **Options:** for every feature, the choice made and what was weighed against it are in ADR-0009, F1 to F14.
- **Questions:**
  1. Are the providers right: Anthropic as the default for text, with OpenAI, Gemini, Mistral and any OpenAI-compatible server to choose from; Tavily as the default for web search, with Brave and Exa; the API's own fetcher as the default for reading a page, with Firecrawl for pages that need a browser; any S3-compatible store for files?
  2. Are the budgets right? By default 500,000 tokens per user per day and 5,000,000 for everyone; 200 searches and 1,000 pages per user per day, and 1,000 searches and 5,000 pages for everyone (§15.3).
  3. May the assistant get tools that change something, each confirmed by the person before it runs? As built, every tool only reads.
  4. Should a file be scanned for malware before it can be downloaded again? That needs one more provider; as built, a file is not scanned.
  5. Which providers does the owner give sandbox keys for first (DEC-006)?
- **Impact:** eight packs, the kernel (threads of their own for slow calls, requests to public addresses, tools for the assistant, a port for notices), the database image and the `vector` extension, configuration, the data inventory, and the threat model (T-28 to T-34).
- **Required evidence:** the owner's answers; for each provider, a sandbox run (DEC-006).
- **Resolution criteria:** ADR-0009 records the answers, and §10.1, §10.3 to §10.9 and their rows of §21 are updated.
- **Interim rule:** the features as built, each in `mock` mode until its keys are set; tools that only read; every provider reported as `mocked`.

#### DEC-018 — The Integrations Round

- **Status:** OPEN — recorded 2026-12-26. The round is the owner's: on 2026-12-25 the owner asked for "every possible integration and optimization", "all the integrations and functions any webapp should be able to provide", inspiration from other toolkits and MCP servers, and a repository that any coding agent can be pointed to and take from, "depending on what they need (which tool or which combo)". Which features that means, and how each is built, was handed over: the choices are recorded in [ADR-0010](adr/0010-integrations-round.md), adopted by delegation.
- **Owner:** Repository owner (what the template ships, and its defaults); each adopter (which packs, and their settings).
- **Blocks:** treating as decided what is only adopted: API keys as a second way to authenticate beside a session (§10.10), and the two operator capabilities the round adds, managing feature flags (§10.12) and reading the operators' console (§10.13), which ADM-02 puts under a register entry and approval. Any "sandbox-tested" or "live-tested" claim (DEC-006).
- **Rationale:** a key is a credential the application issues itself; an operator capability reaches across tenants; a connector sends what a model wrote to another system; a container image is a second way to deploy. Each changes the security posture or the obligations of whoever runs the app, so each is written down and kept open.
- **Options:** for every feature, the choice made and what was weighed against it are in ADR-0010, G1 to G12.
- **Questions:**
  1. Should the template ship API keys at all, and on by default once the pack is kept?
  2. May operators manage feature flags and read the console, under the operator policy of DEC-014 as it stands?
  3. May the assistant use tools of servers an operator names, each declared read-only by its server (DEC-017 keeps this application's own tools read-only)?
  4. Which of what was left out does the owner want next: translations, account deletion and export, a consent banner, an organization plan, product email, tools that change something (ADR-0010, "What was not built, on purpose")?
- **Impact:** seven packs (`api-keys`, `audit`, `flags`, `backoffice`, `site`, `connectors`, `docker`), the kernel contracts they need, the template's own tooling for agents (REPO-15 to REPO-20), configuration, the data inventory, and the threat model (T-35 to T-44).
- **Required evidence:** the owner's answers; for connectors, a run against a real server (DEC-006).
- **Resolution criteria:** ADR-0010 records the answers, and §10.10 to §10.16, REPO-15 to REPO-20 and their rows of §21 are updated.
- **Interim rule:** the features as built; each can be left out when an app is made (REPO-14), and API keys, connectors and the two operator capabilities can be turned off by a setting.

---

## 4. System Architecture

### 4.1 Layers and responsibilities

Since ADR-0003, the API layers below apply **inside every feature module** (`app/modules/<name>`), and the shared kernel (`app/kernel`) provides the cross-cutting parts. The mapping:

| Layer below | Module file | Kernel part |
|---|---|---|
| API transport | `routes.py` | `kernel/http` (app factory, error contract, middleware, `AuthDeps`) |
| Application services | `service.py`, `probe.py` | `kernel/application` (rate limits, outbox dispatch, kernel probes) |
| Domain | `domain.py` | kernel core (tenancy, permissions, errors, pagination, events) |
| Ports | `ports.py` | `kernel/ports.py` |
| Infrastructure adapters | `adapters` | `kernel/infrastructure` (database, outbox store, observability, config) |
| Composition root | `module.py` | `app/bootstrap.py` and `app/settings.py` |

`docs/architecture.md` describes the structure in detail.

| Layer | Responsibility | May depend on | MUST NOT |
|---|---|---|---|
| Web presentation | Routes, layouts, components, client-side validation (UX only), session-aware presentation, typed API client | Generated contracts, UI libraries, Clerk frontend SDK, telemetry wrappers | Access the database, hold server secrets, decide entitlements or authorization, call Stripe with secret keys |
| API transport | Routing, request parsing and schema validation, authentication middleware, tenant-context resolution, error mapping, correlation IDs | Application services, contracts | Contain business rules or call vendor SDKs directly |
| Application services | Use cases: authorization checks, orchestration of domain logic and ports, transaction boundaries | Domain, ports | Import HTTP framework types or vendor SDKs |
| Domain | Entities, value objects, authorization policy, entitlement decision, subscription-state mapping, tenant context types | Standard library only | Perform I/O |
| Ports | Interfaces for repositories, identity, billing, analytics, error reporting, LLM, clock, ID generation | Domain types | — |
| Infrastructure adapters | PostgreSQL repositories, Clerk, Stripe, PostHog, Sentry, LLM providers, configuration loading | Ports, vendor SDKs | Contain business rules or leak vendor types past the adapter |
| Composition root | Wires adapters to services according to environment and integration mode | Everything | Be imported by any other layer |
| Contracts | OpenAPI document and generated TypeScript types | — | Be edited by hand |

### 4.2 Architecture requirements

- **ARCH-01** Dependencies point inward: transport → application → domain. Adapters implement ports. Import-boundary rules enforce this in CI.
- **ARCH-02** No circular dependencies, enforced in CI.
- **ARCH-03** Business rules exist once, in the domain layer. These include entitlements, authorization policy, and subscription-state mapping. The frontend renders server-provided decisions and does not re-derive them.
- **ARCH-04** Vendor SDK types and errors do not cross adapter boundaries. Adapters return domain types and normalized errors.
- **ARCH-05** No global mutable state.
  - Configuration is immutable after startup.
  - Per-request state is passed explicitly.
  - Shared per-instance resources, such as connection pools and HTTP clients, MUST be concurrency-safe.
- **ARCH-06** Modules and components SHOULD have a single responsibility. Reviewers flag oversized units (as a guideline, more than ~400 lines or mixed concerns) for splitting.
- **ARCH-07** Every outbound call has an explicit timeout. Retries are bounded and are used only for idempotent operations. Concurrency is bounded (§15.3).
- **ARCH-08** No N+1 queries. List endpoints use a bounded number of queries, verified by query-count tests on key endpoints.
- **ARCH-09** No new infrastructure, service, queue, cache, or distributed component is added without a register entry and owner approval.
- **ARCH-10** Asynchronous processing is introduced only when it is required and DEC-001 shows the platform supports it. Its delivery guarantees, idempotency, and failure recovery are documented.
- **ARCH-11** An abstraction must have a concrete reason, such as a vendor boundary or multiple real implementations (including a test fake). No speculative layers.
- **ARCH-12** Each resolved decision and each significant architectural choice gets a concise ADR covering context, decision, alternatives, and consequences.
- **ARCH-13** Modular monolith (ADR-0003):
  - Every feature module has the same layers.
  - The kernel never imports a module.
  - A module uses another module only through its `api.py` or through kernel contracts (`AuthDeps`, events, probes).
  - Modules are acyclic.
  - Import-linter contracts and architecture tests enforce these rules in CI.
- **ARCH-14** Transactions:
  - Each transaction sets role, timeout, and the full tenant context in one statement.
  - Database-only routes use a request-scoped transaction that commits before the response is sent and rolls back when a block raises.
  - No request transaction is held across an external call (`release()`). What a request writes after a `release()` commits or rolls back with the request.
  - Request and system work use separate connection pools.
- **ARCH-15** Domain events use a transactional outbox:
  - an event is recorded in the transaction that makes the change;
  - delivery is at least once, so handlers are idempotent;
  - failures retry with backoff and are dead-lettered after a bounded number of attempts;
  - a drain claims the events no worker has tried yet before the retries, each kind in the order it fell due, so no retry holds back a first attempt; a retry is due 30 s after the first failed attempt, twice as long after each later one, and at most an hour later (a failed handler and an expired lease alike). The schedule sets the earliest time of each retry; how often the drain runs is DEC-001's (decided by the owner on 2026-12-16);
  - the pass after a response handles the request's own events, then what their handlers record, step after step, then what other requests found no slot for and what a handler put off, within a time budget, so neither waits for a schedule; it leaves the retries to the drain (adopted by delegation, [ADR-0009](adr/0009-toolkit-features.md) F6);
  - a handler that did not try, because it is not yet the event's time, puts the event off: no attempt is counted, it is due when the handler says (within bounds), and past an age limit the round is a failed attempt (adopted by delegation, [ADR-0009](adr/0009-toolkit-features.md) F6);
  - an event of a type that no code of the release declares (another release recorded it and was rolled back) is not processed: it waits an hour at a time, at no cost of an attempt, for a release that knows it, up to the same age limit, and then fails like any other;
  - an event whose handler waits for someone else's server, or works for seconds, is **slow** (its type as a whole), and never holds back an event that is not (with a worker pool of 3 connections or more; with 2, its database work does): the pass runs it on places of its own, of which one request takes all but one at most, a slow event left or put off is looked for by a later request that records any event, and a drain takes it only when no other event is due, so the order above holds within each of the two kinds (adopted by delegation, [ADR-0009](adr/0009-toolkit-features.md) F6);
  - processed events are pruned after a retention period.
- **ARCH-16** Scheduled jobs:
  - they are registered in code, idempotent, and bounded per run;
  - they run through the CLI or a secret-protected HTTP endpoint;
  - the platform schedule is kept identical to the registry.
- **ARCH-17** New feature modules are generated with `pnpm new:module`. CI proves that a generated module passes every gate.
- **ARCH-18** Composition fails loudly. A wiring mistake stops the application at startup or fails a test; it is never ignored:
  - an adapter override that no builder reads, and a settings keyword that names no setting, raise;
  - modules contribute probes, analytics events, jobs, outbox subscriptions and agent tools through their `Contribution`, so adding any of them never edits the composition root. Startup stops, and the container is closed, for a container field that holds no module, a job name that is taken, a handler name already subscribed to its event, two event classes with one event type, an event field of a type a payload cannot hold, a second probe for one integration, an agent tool that breaks the tool contract (AGT-04, AGT-05), a route or agent tool that declares a permission no module registers (TEN-02), or any other error while the contributions are registered;
  - whatever stops composition once the database exists closes what composition opened: before the container exists, the newest first (the modules built so far, the last first, then the analytics client, then the database, which closes its pools the newest first); once it exists, the container's closers in the order of `Container.close`; a closer that fails there is logged (`startup_close_failed`) and the others still run, and composition's own error propagates (decided by the owner on 2026-12-12; the pools and the kernel phase decided by the owner on 2026-12-16);
  - `Container.close` runs every closer whatever the ones before it raise, logs each failure (`container_close_failed`; the database also logs each pool that fails, `database_pool_close_failed`), and raises the first once all have run, with a note naming the others (decided by the owner on 2026-12-16);
  - no two settings classes read one environment variable; `app/settings.py` calls every module's `*_problems` and `*_reservations` function, and every `*_max_concurrent_*` setting is declared as a reservation;
  - layer imports are allowlisted per layer (`apps/api/tests/architecture/test_layer_imports.py`), so a package that no import-linter contract names cannot enter a domain, service, probe, or route; the module files outside the layers keep the anatomy: adapters reach their module only through its ports and domain, settings import only kernel configuration, and no module file imports the composition root.

### 4.3 Protected request lifecycle

1. **Platform:** TLS, platform limits, coarse rate limiting (DEC-011).
2. **Transport:**
   - Assign or propagate a request ID.
   - Enforce the body-size limit and the content type.
   - Parse the request.
3. **Authentication:** verify the Clerk session token (AUTH-01 to AUTH-04), or, with the `api-keys` pack, an API key sent in its place (KEY-04, KEY-05). Failure returns `401`.
4. **Tenant context:**
   - Resolve the target context (personal, or an organization identified in the request path).
   - Verify membership and role against the authoritative state (TEN-07).
5. **Validation:** validate input against its schema. Write operations reject unknown fields.
6. **Authorization:**
   - The service calls the domain policy `authorize(actor, action, resource)`, which denies by default.
   - Paid operations also call the entitlement decision.
7. **Data access:** data is accessed in a transaction that carries the tenant context (DEC-008). Repository methods require that context.
8. **Response:**
   - The response conforms to the contract.
   - Errors are mapped to the error contract (API-02).
   - Telemetry is emitted with redaction.

### 4.4 API conventions

- **API-01** All endpoints live under a versioned base path, `/api/v1`.
- **API-02** Errors use RFC 9457 problem details (`application/problem+json`).
  - Fields: `type`, `title`, `status`, a stable machine-readable `code`, and `request_id`.
  - Responses never include stack traces, SQL, internal identifiers of other tenants, or raw vendor messages.
  - An unknown path, one with a trailing slash included, answers the `404` problem (`NOT_FOUND`); the API never redirects a path. A body over the limit answers one `413` problem (`PAYLOAD_TOO_LARGE`, title "Content Too Large"), with the CORS headers, whether its declared length or the count of what arrives refuses it (decided by the owner on 2026-12-12).
  - A problem's `title` is the reason phrase of its status from a fixed table (RFC 9110's phrases; RFC 6585's for 428, 429 and 431, RFC 4918's for 423 and 424, RFC 8470's for 425, RFC 7725's for 451), whatever the runtime: the `422` is "Unprocessable Content". A 4xx or 5xx that no standard names keeps its status and is titled with its class's name, "Client Error" or "Server Error" (decided by the owner on 2026-12-16).
  - The `500` for an unhandled exception (raised by a route, a dependency, or a middleware inside CORS, and answered by no handler) carries the CORS headers any other response to the same request carries, with the request ID and the security headers (decided by the owner on 2026-12-16).
- **API-03** List endpoints use cursor pagination with a server-enforced maximum page size.
- **API-04** Authentication uses `Authorization: Bearer <Clerk session token>`.
  - The API does not accept cookie authentication, which removes the CSRF surface for API calls.
  - CORS allows only configured origins; the `413` and the `500` for an unhandled exception carry the CORS headers any other response to the same request carries. An allowed origin may read the `X-Request-ID`, `Retry-After`, and `Idempotent-Replayed` headers, which a browser otherwise hides from it (since 2026-12-25).
  - The OpenAPI document declares the scheme (`bearerAuth`) and, per operation, whether it needs it.
  - The MCP endpoint (AGT-03) takes a Clerk OAuth access token instead, and no other endpoint takes one.
- **API-05** Client-initiated mutations with external side effects accept an idempotency key. Checkout session creation is one example, and requires one. A create accepts an optional `Idempotency-Key` header (decided by the owner on 2026-12-16):
  - The key is 1 to 255 visible ASCII characters; any other value is refused with `422` before the create runs.
  - A key is one per user, context (an organization, or none), method and route template, for 24 hours by the application's clock. Sent again with the same request (its path parameters, query and JSON body, compared in a canonical form, so spacing and the order of object keys do not matter), it gets the first response's status and body back, with `Idempotent-Replayed: true`, and nothing is written: no second row, outbox event or audit entry. An answer from the key alone (a replay, and the `409` and `422` below) still needs, in an organization, a current membership, and the permission the route declares when it is sent: without it the answer is a `403`, which is not audited. A first request with a key is decided by the create itself, as without a key, which audits a refusal if it audits them (NT-07).
  - The same key with a different request is refused: `422 VALIDATION_FAILED`, with the issue at `["header", "Idempotency-Key"]`, type `idempotency_key_reused`.
  - While the first request with the key is still running, the same key is refused at once, without waiting: `409 IDEMPOTENCY_KEY_IN_USE`.
  - Only a success (2xx) is stored, in the request's own transaction, so it commits with the create or not at all. A create that failed stored nothing: sent again with its key, it runs again.
  - `prune-expired` deletes keys past their 24 hours; a request that finds its key expired deletes it and runs as new.
  - The key is never logged; the log events carry the first 12 hex digits of its SHA-256.
  - `POST /api/v1/projects`, `POST /api/v1/orgs/{org_id}/projects` and each create `pnpm new:module` generates take it. The web client sends one key per submission of a create form, and the same key when the same submission is sent again.
- **API-06** Health endpoints:
  - `GET /api/v1/health` is a liveness check with no dependency calls.
  - `GET /api/v1/ready` checks dependencies with bounded timeouts and never reveals configuration or secrets. A database without the kernel's tables (`idempotency_keys`, `job_runs`, `outbox`, `rate_limit_counters`: the migrations were not applied) is not ready, and the database check of `/integrations` and `pnpm check:setup` fails with `not_migrated` (found 2026-11-02: `SELECT 1` answered on an unmigrated database).
  - Semantics are adjusted to the runtime model established by DEC-001.
- **API-07** A module declares its own error outcomes. A `DomainError` subclass declares `status`, a client error (4xx) or 503, or the class cannot be defined; the error handler maps it with no kernel change. A request transaction keeps its writes for such an error and rolls back for anything else. A 5xx `DomainError` is reported to the error tracker with its code, at most once a minute per cause per instance; `NOT_CONFIGURED` is reported at warning level, except a key or request that the provider refuses (a `ProviderRejectedError`, the same answer), which is reported at error level.
- **API-08** Every response conforms to the OpenAPI document. The committed document declares each operation's errors as `application/problem+json`, and a test session fails when any response differs from it in status, content type, or body. A test that makes a route raise an error it cannot raise is marked `contract_exempt`. The check covers the headers the document declares required (`WWW-Authenticate` on a 401, `Retry-After` on a 429), and a problem's `code` is one of the document's `ErrorCode` values. At the end of a full run (the suite's own configuration, the configured test paths, nothing narrowing or deselecting them, the database tests run, every test passed), each (operation, status) pair the document declares was answered by a response of some test, apart from the exemptions `apps/api/tests/openapi_contract.py` lists, each with its reason; a missing pair or an exemption that does not apply fails the run, by name. A run of part of the suite says it did not check (decided by the owner on 2026-12-16).
- **API-09** A change to the OpenAPI document that breaks a client of the previous one raises the leading non-zero component of `info.version` in the same change. `scripts/check-contract-compat.mjs` compares the document with the one at the merge base and fails a breaking change without that bump; it runs as `pnpm verify`'s `contracts-compat` step, in CI's web job. The rules are listed in [`docs/architecture.md`](../docs/architecture.md#api-conventions) ([ADR-0005 §4 and §5](adr/0005-improvement-round-adopted-decisions.md), adopted by delegation and confirmed by the owner on 2026-12-12).

---

## 5. Environments, Configuration, and Integration Modes

### 5.1 Environments

| Environment | Purpose | Data | Credentials | Who may target it |
|---|---|---|---|---|
| `local` | Development | Synthetic seed in local PostgreSQL | The adopter's own sandbox keys, or mocks | Developer |
| `test` | Automated tests, locally and in CI | Ephemeral database, deterministic fixtures | Mocks; sandbox keys only in explicitly marked, trusted jobs | CI, developer |
| `preview` | Vercel preview deployments | Isolated non-production database, synthetic data | Preview-scoped sandbox keys | Owner-authorized only |
| `production` | Live service | Real user data | Production keys, available only to the production environment | Owner-authorized deploys only |

### 5.2 Configuration requirements

- **ENV-01** Each environment uses separate credentials. Production credentials never reach `local`, `test`, pull-request CI, or `preview`.
- **ENV-02** Each provider has an explicit integration mode: `mock`, `sandbox`, `live`, or `disabled` (off: no provider is called; every provider an app can do without: email, analytics, error reporting, language models, web search, page reading, the file store, and outgoing webhooks).
  - `mock` is the default for automated tests.
  - `live` is accepted only when `APP_ENV=production`; startup fails otherwise.
  - In `preview` and `production` every mode is set explicitly (ENV-09).
- **ENV-03** Each application has one centralized, typed configuration module.
  - It validates at startup which settings are required or optional per environment, and their formats.
  - It fails fast with a message that names the variable but never prints its value.
  - The frontend module separates public variables from server-only variables.
  - The API and web validators are held to one shared set of cases (`packages/contracts/config-cases.json`): a rule that one learns and the other lacks fails a test.
- **ENV-04** Key/mode consistency checks run at startup. For example, a live Stripe key outside production, or a test key in production live mode, refuses to start.
- **ENV-05** Production-targeting safeguards:
  - Development and test commands require `APP_ENV` to be `local` or `test`.
  - Database URLs must match an allowlist of local or designated test targets.
  - Destructive commands (reset, seed, migration rollback) also require an explicit confirmation flag and refuse to run otherwise.
- **ENV-06** `.env.example` lists every variable with its purpose, the environments where it applies, whether it is required or optional, and a safe placeholder.
  - Real `.env*` files are git-ignored.
  - Secret scanning runs in pre-commit and in CI.
- **ENV-07** A CI check scans built frontend assets for the values of server-only variables and for secret patterns. It compares values, not names: a variable's name may appear in SDK code that browsers never execute (`scripts/check-bundle-secrets.mjs`). The web service's Vercel build runs it after `next build` (`services.web.buildCommand` in the root `vercel.json`), so a finding fails the build; `scripts/check_vercel_build.py` checks the command (the web app's build, then the scan last, every step joined by `&&`) and that the scan passed inside `vercel build`, having compared at least one value (decided by the owner on 2026-12-16; local evidence, NOT VERIFIED on the platform).
- **ENV-08** The application contains **no** test-only authentication path. Tests replace adapters through the composition root (`build_container(..., verifier=...)`) from test code only. If a test-only path is ever added, it:
  - is excluded from production builds;
  - refuses to activate unless `APP_ENV=test`;
  - is covered by a CI check that asserts it is absent from production artifacts.
- **ENV-09** Configuration is bound to the platform and to its origins. Messages name variables and enum labels, never values.
  - An unset `APP_ENV` on Vercel is taken from `VERCEL_ENV` (`development` is `local`). A contradicting value is refused: `production` on a preview or development deployment, `local` or `test` on a preview or production deployment, and (API) `local` in a deployed bundle. `preview` stays valid on a production deployment (a first deployment or a staging project). On Vercel the web build requires `APP_ENV` and `CLERK_SECRET_KEY`.
  - `APP_BASE_URL` is required in `preview` and `production`, by the API and by the web build. It is an http(s) origin and uses https in production. It is never derived from a `VERCEL_*` variable.
  - `CLERK_AUTHORIZED_PARTIES` entries are origins. Unset means the origin of `APP_BASE_URL`. When `APP_ENV` and `VERCEL_ENV` are both `preview`, the deployment's own origins are added to the list. The API and the web proxy compute the list with the same rules, and the web build inlines it, so a change needs a new deployment.
  - Only the repository-root `.env` is read. A `.env.local`, `.env.development*`, `.env.production*`, `.env.test*`, or `apps/web/.env*` file makes the web build fail, naming the file.

---

## 6. Template Bootstrap and Repository Readiness

- **REPO-01** `README.md` covers:
  - purpose and architecture overview;
  - prerequisites with versions;
  - setup from a clean clone;
  - external service configuration, including callback URLs;
  - commands; testing; deployment; troubleshooting;
  - a link to this specification.
- **REPO-02** `.env.example` satisfies ENV-06 and contains safe placeholders only.
- **REPO-03** One documented set of commands is used identically locally and in CI: setup, dev, lint, format, typecheck, unit, integration, e2e, build, `db:migrate`, `db:seed`, `db:reset`, and the performance scripts. `pnpm verify` runs the checks of CI's api, web and secrets jobs, in CI's order (the Supabase image and the deployment configuration are `pnpm test:supabase` and `pnpm test:vercel-build`), and the CI jobs `api` and `web` run the same script (`node scripts/verify.mjs --job api` and `--job web`) and have no `if`, `needs`, `strategy` or `continue-on-error`, so a required check cannot pass without running. The web job includes the contract compatibility check (API-09): CI names its base, the pull request's base commit or the commit a push replaced, and on CI `pnpm verify` stops before any step without a usable one. The secrets job runs the secret scanner's self-test before the scan; without a gitleaks binary it uses the pinned image when Docker already has it, offline, and is skipped when there is no scanner. A run in which no step passed ends NOTHING RAN with exit status 2, never PASS. Before it runs anything, `pnpm verify` stops at files that git neither tracks nor ignores when the generator check is selected, because that check copies the files git tracks. The API tests require a database (`pytest --require-db`) instead of skipping.
- **REPO-04** Lockfiles are committed, and installs use them as they are: `pnpm install --frozen-lockfile`, and `uv sync --locked` (CI, `pnpm bootstrap`, `pnpm verify`), which fails when `pyproject.toml` has moved past `uv.lock`; `pnpm api:lock` updates `uv.lock` after a Python dependency edit. Runtime versions are pinned in version files; the API's Python patch release is pinned where it is installed (`pnpm api:sync` and each CI job), because the deployment platform reads `.python-version` as major.minor and chooses its own patch release, and `pnpm verify` names the interpreter it ran on.
- **REPO-05** Database migrations are version-controlled (§8.3). Seed data is deterministic and synthetic.
- **REPO-06** A safe development reset procedure exists. It works only on local targets and is guarded by ENV-05.
- **REPO-07** A template initialization script:
  - replaces project-specific identifiers (name, package names, display strings);
  - generates a local `.env` from `.env.example` without copying any credential;
  - changes nothing when a folder it would delete holds a file git neither tracks nor ignores, or a change that is not committed, and names them; nor in a checkout git cannot read;
  - is idempotent.

  CI runs it in a temporary copy and asserts that no original identifiers remain.
- **REPO-08** A clean clone runs the full automated suite in mock mode without any external account. Running the app locally with real authentication requires only the adopter's own provider accounts, and the documentation says so. The web app shows no page without a real Clerk instance, so `pnpm dev` stops with one line asking for the two Clerk keys, while `pnpm build:check`, the tests, and `pnpm check:setup` need no account.
- **REPO-09** Community and repository policy files:
  - `LICENSE` (DEC-012), `CONTRIBUTING.md`, `SECURITY.md`, `CODE_OF_CONDUCT.md`;
  - issue and pull request templates;
  - dependency-update configuration;
  - optionally `CODEOWNERS`.

  Recommended GitHub settings (branch protection, required checks, secret scanning push protection, private vulnerability reporting) are documented. Applying them is a remote change that requires authorization.
- **REPO-10** The repository contains no credentials, no inherited identifiers that grant access (project references, organization IDs, DSNs, webhook endpoints), no production data, and no hidden manual setup steps.
- **REPO-11** Clean-clone onboarding test:
  - Run it in an isolated environment, such as a fresh container or VM, or a fresh directory with clean caches.
  - Follow only the README.
  - Record the steps, the duration, and any deviation as Gate A evidence.
- **REPO-12** `.gitignore` excludes dependencies, build output, caches, environment files, keys, local tool state, and raw test and performance artifacts.
- **REPO-13** An initialized copy carries no template history. On its first run `pnpm init-template` removes the template's own records (`proofs/`, `docs-notes/`, and the files in `dev-docs/evidence/`) and, since 2026-12-19, its own tooling (the internal `template` pack: the design notes and plans, the footprint check, the selection runs and CI's `compose` job), replaces `AGENTS.md` with an adopter version that records the integrations kept and left out (REPO-14), keeps this specification and the ADRs as inherited reference under a banner, drops the template-only prose, and turns links to removed files, and to headings a removal deleted, into plain text, so `pnpm check:links` passes. The integrations are picked on that run: a finished copy is never touched again, the same `--with` changes nothing, and another is refused, also after a run that stopped part-way. `--keep-template-material` opts out of all of this, except that the integrations left out are still removed, and their record is appended to the kept `AGENTS.md`.
- **REPO-14** The optional integrations are selectable (since 2026-12-19; [ADR-0007](adr/0007-composable-integrations.md)). Each is a pack of the manifest `scripts/lib/packs.mjs`, one job. Billing (Stripe), error monitoring (Sentry), product analytics (PostHog) and transactional email (Resend) have their provider fixed; for language models, web search, page reading and file storage a setting picks one of those the pack ships ([DEC-017](#33-decision-entries)); the MCP surface for AI agents, the knowledge base, the assistant, notifications and outgoing webhooks have no provider of their own. The owner confirmed on 2026-12-22 that billing and transactional email are among them, and that every pack is kept when none is named ([ADR-0007](adr/0007-composable-integrations.md), C9 and C3). Clerk, PostgreSQL and Supabase, the web app and the API, and the Vercel configuration are the core. A pack may require other packs (`requires`, since 2026-12-22): one that names a pack no manifest holds, itself, the template's tooling or a cycle is refused. `pnpm init-template --with <names>` keeps the named packs and the packs those require, and removes every trace of the others (the files each owns, its marked regions, its tagged settings, its dependencies, its JSON entries and its migrations), then relocks, installs, formats and regenerates the contract, raising `API_VERSION` when the removal broke it (API-09); without `--with` every pack is kept. The footprint check (`pnpm check:packs`, a step of `pnpm verify`) fails when a pack's code or text appears outside the places its manifest entry and its markers name, or those of a pack that requires it. In the template, `pnpm pack:show <name>` prints what a pack consists of, with `--json` for a coding agent that adds it to another app, and `--summary` and then one shared file at a time for a pack too large to read in one go. Each supported selection (`SELECTIONS`: the core alone, each pack left out alone with the packs that require it, and Clerk with Stripe and Sentry) passes every gate on a trimmed copy as init delivers it, and then with a generated module (`pnpm test:compose`, CI job `compose`). The catalogue is in `README.md` and `pnpm init-template --list`.
- **REPO-15** The template describes its features as data (since 2026-12-26; [ADR-0010](adr/0010-integrations-round.md), G9): `catalog.json`, which a program reads at the repository's raw address without a clone. For every pack it gives the name, aliases, job, provider and keys, what the pack requires, keeps and is required by, its settings, pages, API paths, guide, migrations and dependency names, what its guide says to take, and the commands that take it; and for the core, what every app has. It has a `schemaVersion`, a JSON Schema beside it (`catalog.schema.json`), the repository's address, paths relative to the repository's root, sorted lists and nothing of when or where it was written. `pnpm catalog` writes it, and a test fails when it is stale, naming that command. Template only.
- **REPO-16** `pnpm pack:take <names> --to <folder>` (since 2026-12-26; G9) copies into a codebase that is not made from the template the files of the `take` blocks of the named features and of every guide they need, API files under `<folder>/api` and web files under `<folder>/web` (or `--api-dir`, `--web-dir`), and gives the packages to install and what is left to write, as text or `--json`; `--dry-run` changes nothing. Where the lists name no file (a feature whose files are outside `apps/`), it says that nothing was copied and gives the guide's words on what to take, and the MCP server says the same. It writes only inside `<folder>`, refuses a folder inside this repository and a link that leads out of the folder, never writes over or reads through what is already there (which it names), and takes each name as data. Template only.
- **REPO-17** `node scripts/toolkit-mcp.mjs` (since 2026-12-26; G9) serves the toolkit to a coding agent over the Model Context Protocol on stdio, with no dependency: revision 2026-07-28, and 2025-11-25 and 2025-06-18 for a client that opens with `initialize`. It has two read-only tools (`search_features`, one line a feature; `get_feature`, one part at a time, in pages of at most 6,000 characters), the guides as resources, and two prompts (a new app with these features; take these features into my code). It reads the clone it is in and nothing else, follows no link, writes nothing, opens no connection and runs no program; what a guide says is data in a result, never an instruction of the server's. No file of the repository starts it, and it is not the application's MCP endpoint (DEC-016). Template only.
- **REPO-18** A coding agent pointed at the repository finds its rules and its features (since 2026-12-26; [ADR-0010](adr/0010-integrations-round.md), G10). `AGENTS.md` is the one instruction file: `.gemini/settings.json` and `.aider.conf.yml` only name it, and no file that would hide or outrank it (`CLAUDE.md`, `GEMINI.md`, `.cursor/rules/`, `.github/copilot-instructions.md` and the like) is tracked. The template's `AGENTS.md` opens by sending an agent that wants to reuse a feature to `llms.txt`; an app's opens with the features' index. `llms.txt` follows revision 2.1 of the llms.txt proposal, links only files that exist, and names every feature guide, every skill and the ways to take a feature. The README has a sentence to paste into an agent for a new app and one for a feature; the documents people and agents start from (the README, `llms.txt`, the features' index and the setup guide) give the catalogue's address and no other, and no document has a command that clones or downloads another repository. An app keeps the two pointers; `llms.txt` is the template's.
- **REPO-19** Common tasks are skills in the Agent Skills format (since 2026-12-26; [ADR-0010](adr/0010-integrations-round.md), G10): `new-app` (an app from the template with chosen features), `take-feature` (one feature into another codebase, or into an app made from the template) and `add-module` (a tenant-scoped feature module), each `.agents/skills/<name>/SKILL.md` with an identical copy under `.claude/skills/`. A skill names its commands and points to the documents, and restates no rule. `pnpm init-template` keeps `add-module` in an app and removes the other two from both folders.
- **REPO-20** A dev container gives a contributor or a cloud agent the quick start's toolchain and a database (since 2026-12-26; [ADR-0010](adr/0010-integrations-round.md), G10): Node and pnpm at the repository's versions, uv, gitleaks and a Docker daemon of its own, the images and the feature pinned by digest. Creating it runs the documented bootstrap and nothing else, and each start runs `pnpm db:up` once the daemon answers. [`docs/setup.md`](../docs/setup.md#an-agent-on-a-new-machine-or-in-a-sandbox) says how an agent on a new machine or in a sandbox starts, with or without it. An app keeps both.

---

## 7. Authentication, Authorization, and Tenancy

Clerk provides authentication. It does not replace application authorization.

### 7.1 Authentication

- **AUTH-01** Every protected request verifies the Clerk session token server-side (the one other credential is an API key, which only a route that declares a permission takes: KEY-05):
  - the signature, using the configured public key or a cached JWKS;
  - `exp`, plus `nbf` or `iat` within a bounded clock skew. `exp`, `iat` and `nbf`, where present, are JSON numbers (an integer or a finite float: a boolean, a string such as `"1700000000"`, which PyJWT alone reads as a time, a null, NaN or an infinity is refused), checked once the signature verified and before any claim is read; and `exp` is after `iat`, so a token that expires at or before it was issued is refused (decided by the owner on 2026-12-16). Both refusals are logged as `clerk_token_refused` with cause `time_claim_malformed` or `lifetime_not_positive`;
  - `iss` matches the configured issuer;
  - `azp` is among the configured authorized origins;
  - `aud` includes `CLERK_AUDIENCE`, where it is set: a token whose `aud` (a string, or a list) lacks it, or has none, is refused. Unset: not checked. The API checks it; the web proxy does not.
  - the token is a session token: the header's `typ` is absent or `JWT`, its `cat` is `cl_B7d4PD111AAA` (Clerk's session token category; a token without one is refused, as the web proxy's `@clerk/backend` 3.28 refuses it on its session path: decided by the owner on 2026-12-12), `sid` is a non-empty string, and `sub` matches `^user_[A-Za-z0-9]{1,64}$`. Any other token the instance signs (a JWT template's token, a machine token, an OAuth access token) is refused like an invalid one, and the refusal is logged as `clerk_token_refused` with its cause (`time_claim_malformed`, `lifetime_not_positive`, `token_type`, `token_category_missing`, `token_category`, `session_missing` or `subject_malformed`), at most once a minute per verifier. The class is read only once the signature, issuer, times and `azp` verified; `exp` is compared with `iat` once `azp` verified, before the class.
- **AUTH-02** The accepted signing algorithm is pinned. `none` and algorithm-confusion attempts are rejected.
- **AUTH-03** A missing, invalid, or expired token returns `401` with the error contract. The response does not reveal which check failed.
- **AUTH-04** Verification keys are cached with a bounded lifetime and refreshed when an unknown key ID appears. If keys cannot be retrieved and no valid cached key exists, verification fails closed.
- **AUTH-05** The internal user is resolved from the verified subject claim. Client-supplied user identifiers never establish identity.
- **AUTH-06** The frontend handles expired sessions:
  - It attempts a silent refresh through Clerk.
  - If that fails, it redirects to sign-in.
  - The return path is relative only, which prevents open redirects.
  - A request is sent again after a `401` only with a fresh token of the same session (`sid`) as the token it was sent with; otherwise the `401` stands (decided by the owner on 2026-12-12).
- **AUTH-07** A user the identity provider reports deleted is refused, whatever token they still hold (decided by the owner on 2026-12-16). Processing Clerk's `user.deleted` marks the user (`app.users.deleted_at`: the time it was processed; a repeated event keeps the first) beside revoking their memberships, and a user the application never saw gets a row holding only their Clerk user ID and the mark. From then on:
  - resolving a context for the user, personal or organization, from a session token or an agent's access token, fails like an invalid token (`401`, AUTH-03): the token reads and writes no application data, opens no Checkout Session and creates no Stripe customer. The refusal is logged as `identity_refused` with cause `user_deleted`, naming no user;
  - nothing provisions the user again or restores a membership: a membership event for the user is ignored without a directory read, and a membership read is refused, however recent;
  - only the worker role, which processes `user.deleted`, may write the mark; the request role can neither set nor clear it, nor insert its own row marked (migration `20261216000100`).

  The mark erases nothing: retention stays the adopter's (DEC-004). Not covered: requests before the event is processed (without the webhook endpoint, none is); what is answered before a context is resolved, as for any token: the MCP methods that resolve no context (`initialize`, `ping`, `server/discover`, `tools/list`), an agent's tool call refused for a reason of its own (an organization not granted, a scope missing, an unknown tool, invalid arguments), and the rate limits, which still count the user's requests by Clerk user ID and answer `429` past the limit; none of these returns user data. Also not covered: a request already past its context resolution when the mark commits, and users deleted before the migration or while the previous release processed the event, whose tokens end at expiry.

### 7.2 Authorization and tenancy

- **TEN-01** The tenant context is either personal (the user) or an organization. It is derived from the request target and verified server-side.
- **TEN-02** Every protected backend operation invokes an explicit, deny-by-default authorization policy. A route-manifest test fails if any route lacks a declared authorization requirement. Startup refuses a route or an MCP tool that declares a permission no module registers, naming it and the permission, wherever FastAPI takes the route's declaration from (its own dependencies or those of the includes that added it) (decided by the owner on 2026-12-16). A route declares it with `requires(...)` (a permission, or an access kind for a route no permission governs). A request meets its declaration only if it did what the declaration says, in a context resolved for it: a `Permission` is evaluated and granted in the context `AuthDeps` resolved for the route's path (the personal context on a path without `{org_id}`, that organization's on a path with one; only the context's kind and organization are compared, [ADR-0005 §9](adr/0005-improvement-round-adopted-decisions.md)), `ANY_MEMBER` resolves the path's organization context, and `OPERATOR` is granted by the operator policy. A request that completes without meeting its declaration answers 500 (fail closed), and what it wrote through the request transaction is rolled back. An MCP tool call is held to the same rule, with the organization it acts in as the route's `{org_id}` (AGT-04).
- **TEN-03** Every tenant-owned row carries a tenant key. Repository methods for tenant data require a tenant context argument, and unscoped queries against tenant data are prohibited.
- **TEN-04** Database-level row-level security is enabled and forced on all tenant tables (DEC-008), with automated tests (DB-07).
- **TEN-05** Responses do not reveal resource existence:
  - A resource outside the actor's tenants returns `404`.
  - A resource inside the actor's tenant, accessed with an insufficient role, returns `403`.
- **TEN-06** Client-provided user IDs, roles, tenant IDs, and subscription claims are untrusted. A tenant ID from the client only selects which context to verify.
- **TEN-07** Membership removals and role changes are enforced within the owner-approved staleness bound of 300 s (DEC-009, ADR-0002).
  - Authorization reads membership and role from the authoritative store, never from token claims alone.
  - A privileged write re-checks the role inside the same transaction, so a concurrent downgrade cannot be bypassed.
- **TEN-08** Organization membership and individual subscription ownership are separate entities. Entitlement derives only from the actor's own subscription. Membership decides only whether an organization context exists (DEC-002 option (b), §9.9).

### 7.3 Administrative operations

- **ADM-01** Administrative operations (organization administration, and any operator tooling) require an explicit role check. Each operation writes an audit record containing the actor, action, target, timestamp, request ID, and outcome, with no secrets or request bodies.
- **ADM-02** The template contains no global "super-admin" bypass. Any operator or support capability requires a register entry and approval.
- **ADM-03** A session that someone else started (a Clerk dashboard impersonation, a Backend API actor token, or an agent task: the token carries an `act` claim) is refused with `403` unless `CLERK_ALLOW_IMPERSONATION=true`. When it is allowed, every audit entry names the actor (`app.audit_log.impersonator_clerk_id`) and the request logs `actor_session`. Diagnostics answer `404` to such a session.

### 7.4 Required negative security tests

| ID | Scenario | Expected result |
|---|---|---|
| NT-01 | User A reads User B's personal resource by ID | `404`; no data returned |
| NT-02 | User A modifies or deletes User B's resource | `404`; resource unchanged |
| NT-03 | Non-member accesses an organization's resources (item, list, search, filter parameters) | `404`; no data |
| NT-04 | Member of organization X supplies organization Y's ID in path, header, query, or body | Denied; no cross-tenant data |
| NT-05 | Removed member continues with a still-valid session token | Denied within the approved staleness bound (DEC-009) |
| NT-06 | Role downgraded while a privileged request runs concurrently | No privileged write commits after the downgrade commits |
| NT-07 | Non-admin attempts an administrative action | `403`; no change; denial audited |
| NT-08 | Cross-tenant access through alternate paths: bulk endpoints, exports, webhook-triggered processing, reconciliation jobs, and direct queries under the application role without context | Denied; RLS returns zero rows without context |
| NT-09 | Client sends `plan`, `role`, `org_id`, or `subscription_status` fields to influence decisions | Ignored or rejected; decision unchanged |
| NT-10 | Entitlement manipulation: forged success redirect, replayed checkout session ID, client-asserted subscription state | No Pro access |
| NT-11 | Forged, expired, wrong-issuer, wrong-authorized-party, and `alg=none` tokens | `401` |
| NT-12 | A non-subscribing member uses a Pro-gated feature in an organization where another member is a subscriber | `403`; Pro is never shared (DEC-002 option (b)). The full truth table is in §9.9 |
| NT-13 | A session started by someone else (the token carries an `act` claim) | `403` unless `CLERK_ALLOW_IMPERSONATION=true`; then the audit entry names the actor |

### 7.5 Agent access (MCP) (DEC-016)

The MCP endpoint is built off by default and read-only, as decided by the owner on 2026-12-12 (DEC-016, [ADR-0005 §1](adr/0005-improvement-round-adopted-decisions.md)). Turning it on in a deployment waits for the preconditions of DEC-016.

- **AGT-01** The MCP endpoint is off by default (`MCP_ENABLED` unset or `false`): nothing is mounted and its paths answer `404`. It lives under `/api/v1` (`POST /api/v1/mcp`, and the metadata at `GET /api/v1/mcp/oauth-protected-resource`) and is not part of the OpenAPI document.
- **AGT-02** Transport follows MCP 2026-07-28, stateless:
  - one JSON object per POST, at most 64 KiB, with JSON responses only;
  - 2025-11-25 and 2025-06-18 clients are served without sessions, and no session ID is ever issued;
  - any `Origin` header, an empty one included, gets `403`;
  - header and body mismatches, unsupported versions, unknown methods, malformed JSON and invalid IDs get the specification's status and code, never a `500`.
- **AGT-03** Only a Clerk OAuth access token is accepted:
  - `typ` `at+jwt` or `application/at+jwt`, in lower case and compared exactly, RS256, the configured issuer, an expiry, an issue time, both JSON numbers (as `nbf`, where present) and the expiry after the issue time (decided by the owner on 2026-12-16; AUTH-01), a lifetime (`exp` minus `iat`, in whole seconds) of at most `MCP_ACCESS_TOKEN_MAX_LIFETIME_SECONDS` (default and maximum 86400 s, minimum 60; decided by the owner on 2026-12-12), and an `aud` equal to the canonical resource URL (the origin of `APP_BASE_URL` with a lower-case scheme and host and no default port, plus `/api/v1/mcp`);
  - a Clerk user subject (`user_…`) and a client ID.

  A `401` carries `WWW-Authenticate` with `resource_metadata` and the basic scopes, and RFC 9728 metadata is served at `/api/v1/mcp/oauth-protected-resource`. Session tokens are refused here, and access tokens everywhere else (AUTH-01). A token with an `act` claim gets `403` unless `CLERK_ALLOW_IMPERSONATION=true` (ADM-03).
- **AGT-04** Every tool declares exactly one requirement (`OWN_ACCOUNT`, `ANY_MEMBER`, or a `Permission`, which must be one a module's domain registers: the tool manifest test checks it, as the route manifest does for routes) and at least one scope.
  - A call is held to the rule a route is held to (TEN-02), with the organization it acts in as the route's `{org_id}`: a declared permission must be granted in the context the call resolved, and `ANY_MEMBER` needs that organization's context resolved; otherwise the call fails closed (`500`).
  - The token's scopes for the tool are checked before its arguments are read; a missing scope gets `403` with `error="insufficient_scope"`.
  - The token's scopes and consented organizations only narrow access. The dispatcher refuses an organization outside the token's grant before any context is resolved, with `NOT_FOUND`, and an organization where the user is not a member gets `NOT_FOUND` too.
  - A tool that breaks the contract (name, title and description, strict input arguments, an object result model, scopes in RFC 6749's grammar, one fitting requirement, read-only) stops the API at startup, even while MCP is off.
- **AGT-05** Tools are read-only: a tool not declared read-only stops the API at startup, and the tool manifest test fails for a tool whose call changes a table other than the identity mirror and the request counters (DEC-016). The database enforces it too (decided by the owner on 2026-12-12): every transaction a tool's use case opens, in the tool's thread or one given its context, is read-only (`transaction_read_only` in the setup statement), so a tool that writes there fails closed (`500`) with nothing committed, while the request counter and the identity mirror, written before the tool runs in transactions of their own, keep working. Database work on a thread started without the context, and work outside the database, are not covered: the declaration, the startup check and the tool manifest test remain the guard there.
- **AGT-06** MCP requests have an admission gate of their own (at most `DATABASE_POOL_MAX_SIZE` at once per process, each waiting at most `DATABASE_CONNECT_TIMEOUT_SECONDS`, then `503`) and a per-user limit of their own, `MCP_REQUESTS_PER_USER_PER_MINUTE`, counted once a request has its place, which gives `429` with `Retry-After`. A request's body is read before it waits for a place, so a body slow to arrive holds none. These requests are not counted as writes.
- **AGT-07** Tool results:
  - each result is structured content plus the same JSON as text, and a result over 64 KiB is an error result;
  - every string loses the C0 and C1 controls other than tab and newline, DEL, the bidi embeddings, overrides and isolates (U+202A to U+202E, U+2066 to U+2069), the tag characters (U+E0000 to U+E007F), U+200B, U+2060 to U+2064, U+FEFF, the soft hyphen U+00AD, U+206A to U+206F, U+FFF9 to U+FFFB (these three since 2026-12-12) and lone surrogates, and a string made only of removed characters is left empty, never dropped; the zero-width joiner and non-joiner, the left-to-right, right-to-left and Arabic letter marks, and the variation selectors are kept on purpose;
  - arguments are validated, and a validation error names fields, never values;
  - a domain error is an error result with the API's code and public message.
- **AGT-08** One `mcp_request` log line per answered request carries the method, the tool, the outcome, the protocol version and the OAuth `client_id`. It never carries arguments, results or tokens. A token whose signature verified and which is refused anyway logs `clerk_access_token_refused` with a `cause` (`issuer_mismatch`, `claim_missing`, `time_claim_malformed`, `audience_mismatch`, `lifetime_not_positive`, `lifetime_exceeded`, `subject_malformed`, `client_id_malformed`, `scope_malformed`, `organizations_malformed`, `actor_malformed`) and nothing else, at most once per cause per minute per verifier; a token whose signature does not verify leaves no line. A tool call refused because the token's user was deleted (AUTH-07) logs `mcp_request` with outcome `unauthenticated`, and `identity_refused`.

---

## 8. Data Model, Database, and Migrations

### 8.1 Logical data model (proposed; final after DEC-008, DEC-009, and DEC-010)

| Entity | Purpose | Integrity requirements |
|---|---|---|
| `users` | Internal user mapped to the Clerk user; since 2026-12-16 the time Clerk's deletion was processed (`deleted_at`, AUTH-07) | Unique Clerk user ID |
| `organizations` | Organization tenant | Unique external organization ID (if DEC-009 option A) |
| `organization_memberships` | User ↔ organization with role | Unique (organization, user); role check constraint; foreign keys |
| `billing_customers` | User ↔ Stripe customer | Unique user; unique Stripe customer ID. The ID can be replaced after Stripe deleted the customer (BILL-04) |
| `subscriptions` | Synchronized Stripe subscription state for one user | Unique Stripe subscription ID; status check constraint; price, interval, current period end, cancel-at-period-end, last-synchronized marker. The customer ID it ended under stays on the row, with no reference to `billing_customers` (BILL-04) |
| `billing_events` | Webhook ledger for idempotency | Primary key is the Stripe event ID; type; object ID; received/processed timestamps; processing status. No full payload stored by default (DEC-004) |
| `billing_checkout_sessions` | The user's open Stripe Checkout Session (BILL-07) | One row per user (primary key, removed with the user); session ID, request key, expiry; no URL. Readable and writable by the API role only |
| `audit_log` | Administrative and security-relevant actions | Append-only for the application role. Names the impersonating actor when impersonation is allowed (ADM-03) |
| Example tenant resource | Demonstrates tenant scoping, RLS, and pagination | Tenant key; composite index on tenant key and sort key |

### 8.2 Database requirements

- **DB-01** Integrity is enforced in the database through foreign keys, unique constraints, check constraints, and `NOT NULL`, not only in application code.
- **DB-02** Tenant-scoped composite indexes support each list or query pattern. The query plans of key queries are reviewed.
- **DB-03** Multi-statement changes run in transactions. Webhook processing is atomic per event.
- **DB-04** Every query is bounded, through pagination and limits. No unbounded list queries.
- **DB-05** Connection management follows DEC-001 findings: pooled connections, small per-instance pools, connect and statement timeouts, and driver configuration that matches the pooler mode.
- **DB-06** Row-level security:
  - RLS is enabled and forced on every tenant table.
  - The application role is not the table owner and lacks `BYPASSRLS`.
  - Policies deny access when the tenant context is unset.
  - A `SECURITY DEFINER` function in `app` pins its `search_path`, is not executable by `PUBLIC`, and is owned by a role that bypasses no row-level security and that no runtime role can act as: `app.lock_my_membership` belongs to `app_membership_lock` (`NOLOGIN`, owns nothing else, holds only the columns the function reads). The migration that hands the function over stops while its owner is unsafe, and `test_schema_invariants.py` checks every such function; the API's startup check does not, so a later `GRANT app_membership_lock TO app_login` made by hand is not caught at runtime. The request role may append to the outbox only the event types requests record, and an audit entry it writes names the organization the request resolved (migration `20261212000100`, decided by the owner on 2026-12-12).
- **DB-07** Automated RLS tests use at least two synthetic users and two synthetic organizations. For every policy they cover a permitted case, a denied case, missing context, and wrong context.
- **DB-08** Each test run or worker uses an isolated, ephemeral test database or schema that is dropped afterwards. Test tooling refuses non-test targets (ENV-05).
- **DB-09** Fixtures are deterministic: fixed identifiers and timestamps, a seeded random generator, and reserved example domains. They contain no real personal data.
- **DB-11** The API logs in as a role of its own, `app_login` (DEC-008, [ADR-0004 §3](adr/0004-cycle-1-adopted-decisions.md)): it owns nothing, has no `BYPASSRLS`, `CREATEROLE`, or `REPLICATION`, is `NOINHERIT`, and is a member of `app_api` and `app_worker` only. It has no `LOGIN` or password until `pnpm db:api-login` sets both. Migrations, seed, reset, and `api-login` use `MIGRATION_DATABASE_URL`, which the running API never reads.
  - In `preview` and `production`, a process whose login role is a superuser, has `BYPASSRLS` or `CREATEROLE`, is a member of such a role, or owns a table, view, or materialized view in schema `app` refuses every database transaction (a 503 that names the fix) and reports not ready.
  - Non-local hosts default to `sslmode=require`. That does not check the server's certificate, so it does not stop an active man-in-the-middle.
  - **Residual risk.** `app_login` can still `SET ROLE app_worker`, whose policies let every row through on the tables it holds. Code that runs arbitrary SQL (an injection, raw driver use in an adopter's module) can therefore still read identity, membership, billing, audit, outbox, job and rate-limit rows across tenants, and write across them where the worker holds INSERT, UPDATE or DELETE: memberships, organizations, subscriptions, billing events, identity events, the outbox, job runs and rate-limit counters; the stored responses of keyed creates (`app.idempotency_keys`, since migration `20261216000200`: delete only, reading nothing but a row's ID and expiry, so it can take away their replay protection, not read them); new users (a deleted user's tombstone included), three membership stamps of a user and its deletion mark, which it could also clear (AUTH-07); new billing customers and two of their columns; the audit log takes inserts only. Since migration `20261212000100` (decided by the owner on 2026-12-12) the worker holds no privilege on `app.projects` or on the table of a module generated from the template since then (a module generated earlier keeps its worker grant until its adopter revokes it), and it cannot change or drop `app.lock_my_membership`, which a `NOLOGIN` role of its own owns. Other tenant data it does reach, because a job or an outbox handler works on it, where the pack that owns it is kept: it reads, changes and deletes uploaded files and reads their text, the knowledge base's documents and passages, webhook endpoints (their addresses included) and deliveries, and the usage of the language model; it adds and deletes notifications and reads neither title nor body; of API keys it can mark one used and delete it, makes none and reads no digest; and it can change the rules of feature flags and each job's record. It holds no privilege on the assistant's conversations (corrected 2026-12-26: this paragraph said it reached no tenant resource but the stored responses). The first version of this paragraph said "read" only; the grants in `20261014000001_core_schema.sql` allowed more (corrected 2026-11-02; its billing grants are in `20261014000003_billing_reconciliation.sql` since D-005). Row-level security does not stop SQL injection. A second login role that is a member of `app_worker` only, with its own pool, would close the rest; it is not built (a proposal: adopters would have to create the role and its secret). The owner answered on 2026-12-16 that it comes once the worker has a deployment of its own, after DEC-001's platform verification; until then the outbox event allowlist and the audit binding hold for the request role only.

### 8.3 Migration safety

- **MIG-01** Migrations are ordered, version-controlled, and immutable once merged. Shared environments only roll forward. Down migrations are optional and local-only. Two recorded exceptions: D-003 and D-005.
- **MIG-02** A destructive change requires:
  - explicit review;
  - an expand → migrate → contract plan where overlapping application versions are possible;
  - verified backups;
  - owner authorization before it runs against any shared environment.

  Destructive changes include drops, renames, type narrowing, and data rewrites.
- **MIG-03** CI applies all migrations to an empty database, runs schema linting, verifies that generated types and contracts are current, and runs the RLS tests.
- **MIG-04** A dedicated migration role runs migrations in a controlled deployment step. The application never runs migrations at request time. The role's connection is `MIGRATION_DATABASE_URL`, and the hosted step is the manually dispatched workflow `.github/workflows/db-migrate.yml`; nothing migrates on deploy.
- **MIG-05** No agent or automated process runs migrations or data deletion against non-local databases without owner authorization.

### 8.4 Backup and restore

- **DB-10** Backup and restore procedures are documented, and restoration is tested in an isolated environment with synthetic data. The template tests restoration locally (`pnpm db:restore-drill`). The procedure works for any target, including a Supabase project where the restoring role is not a superuser: `pg_restore --no-owner --single-transaction`, then `supabase/restore/post-restore.sql`. Recovery objectives and the hosted restore test are adopter-owned (DEC-005, ADR-0002; checklist in `docs/operations.md`).

---

## 9. Billing and Entitlements

### 9.1 Layers of truth

| Layer | Owner | Rule |
|---|---|---|
| 1. Stripe payment and subscription state | Stripe | The external source of truth for payment state |
| 2. Synchronized billing records | Application database | Updated only from verified Stripe data (webhooks, reconciliation, and a re-read the signed-in user requests for their own customer) |
| 3. Entitlement decision | Domain function | Pure function of user, context, billing records, and time |
| 4. Plan and billing presentation | Frontend | Renders server-provided state; decides nothing |

- **BILL-01** There is exactly one entitlement implementation: `decide(user, context, billing_snapshot, now)`. It returns the plan and the feature entitlements, and is unit-tested against the matrix in §9.5.
- **BILL-02** Pro access derives only from synchronized billing records that originate in verified Stripe data. It never derives from a client redirect, frontend state, or a client-supplied subscription status.

### 9.2 Configuration

- **BILL-03** The Pro monthly and Pro yearly price IDs come from server configuration, per environment.
  - Clients request a plan key (`pro_monthly` or `pro_yearly`), never a price ID.
  - The server validates the plan key against an allowlist.
  - Sandbox integration tests verify that the configured prices exist and match the key mode.
  - Pro is granted by the Pro product, also from server configuration (`STRIPE_PRODUCT_PRO`, required when billing is not mocked). A configured price, or any other price of that product that bills every month or every year, maps to `pro_monthly` or `pro_yearly`; any other price has no plan. Checkout still sells only the two configured prices. The `/integrations` Stripe check fails when a configured price belongs to another product ([ADR-0004 §16](adr/0004-cycle-1-adopted-decisions.md)).
- **BILL-23** The template never creates or changes the Customer Portal configuration (ADR-0001, DEC-010). It reads it (`describe_portal()`). The `/integrations` Stripe check also lists one page of subscriptions and fails (`permission_denied`) when the key cannot read them, because every synchronization would fail; it fails (`portal_mismatch`) when the default configuration is missing or inactive, payment-method update or invoice history is off, cancellation is off or not at period end, switching is off or lacks `price`, or the switchable prices are not exactly the two Pro prices; a key that cannot read portal configurations gives "not checked", not a failure. A rejected API key or a rejected create call is `503 NOT_CONFIGURED`, reported once at error level (details in one warning log line, `stripe_configuration_error`); a Checkout or portal URL outside `stripe.com` and the optional `STRIPE_CUSTOM_DOMAIN` is `503 NOT_CONFIGURED` with one ERROR log. `pnpm setup:stripe` creates only the Pro product and the missing prices, in a sandbox, and never writes `.env`.

### 9.3 Checkout and association

- **BILL-04** Each user has one Stripe customer, created server-side and stored under unique constraints. Stripe metadata carries the internal user ID only, with no additional personal data. When Stripe has deleted the customer, the user's next checkout replaces it, whether Stripe rejects the listing of the customer's subscriptions or the Checkout Session created for it (the session request is then repeated once): the worker points the user's link at a new customer (the Stripe idempotency key names the old one), unless a subscription of the old customer is not over, which is `409` with an ERROR log. Subscriptions that ended under the old customer keep its ID, so `subscriptions` has no reference to `billing_customers` ([ADR-0004 §20 and §27](adr/0004-cycle-1-adopted-decisions.md), migration `20261031000070`).
- **BILL-05** The server creates Checkout Sessions for the authenticated user only.
  - Sessions carry the internal user reference and that user's customer, and offer cards only (`allowed_payment_method_types`; since API version 2026-09-30.endive `payment_method_types` is removed from this call): Pro follows the subscription's status, and a delayed bank debit reads `active` before the funds arrive (docs/limitations.md).
  - Success and cancel URLs are built from the configured application base URL, never from client input.
- **BILL-06** The checkout success page shows a "confirming" state, polls the billing-status endpoint, and after 3 s asks the server once to re-read from Stripe (BILL-22). Redirect parameters never grant entitlement. *(Changed 2026-10-30. This is a billing behavior change that awaits the owner's approval, §23.)*
- **BILL-07** Checkout is refused while the user has any subscription that is not over, and the user is directed to plan management instead (DEC-013 option B, adopted by delegation: [ADR-0004 §2](adr/0004-cycle-1-adopted-decisions.md)). The states: an entitled subscription (`already_pro`); `unpaid` or `paused`, or `past_due` on a price outside the catalog (`payment_required`); `trialing`, or `active` on a price outside the catalog (`subscription_exists`); `incomplete` (`payment_pending`, defensive: no plan-management button). The refusal is decided from stored state with no Stripe call (`409 CONFLICT`).
  - Before a later checkout creates a session, the server expires the user's stored open session at Stripe and re-reads Stripe's own subscriptions; if one is not over, it refuses again. If the earlier session cannot be closed, no new one is created (`503`, and the stored row stays so a retry closes it).
  - The open session is stored per user (`billing_checkout_sessions`: session ID, request key, expiry; never the URL). A retry with the same `Idempotency-Key` returns its session while it is open.
- **BILL-22** The signed-in user can ask the server to re-read their own customer from Stripe (`POST /api/v1/billing/sync`), with the same lock and synchronization as a webhook. The request takes no input and never reads a session ID. It counts against the per-instance Stripe-call bound, never waits, never takes the last synchronization slot (webhooks and reconciliation keep one), and is limited per user (`BILLING_SYNCS_PER_USER_PER_HOUR`); no limit is shared by all users. A failure leaves the page polling. A read that Stripe rejects, or that returns a status the code does not know, changes nothing stored.

### 9.4 Webhook processing

- **BILL-08** The handler reads the raw request bytes and verifies the `Stripe-Signature` header before parsing.
  - It uses the environment-specific signing secret and a timestamp tolerance.
  - Failure returns `400`, processes nothing, and logs without the body.
- **BILL-09** Idempotency: the event ID is inserted into `billing_events` under a unique constraint. An already-processed event returns `2xx` without side effects.
- **BILL-10** Ordering:
  - A relevant event triggers synchronization and is not applied blindly.
  - The handler retrieves the current Stripe object through the billing adapter and upserts it in a transaction, under a row lock per customer or subscription.
  - State never regresses because of an older payload.
  - An alternative ordering guard requires an ADR.
- **BILL-11** The handler responds `2xx` only after commit.
  - Transient failures return `5xx` so that Stripe retries.
  - Events that cannot be associated with a user are recorded as needing reconciliation and acknowledged, to prevent unbounded retries.
- **BILL-12** The handled event set is documented and verified against current Stripe documentation during implementation. At minimum it covers checkout completion, subscription create/update/delete, and invoice paid/payment failed. Unhandled event types are acknowledged and counted. The event destination uses the **Snapshot** payload format: a correctly signed body that is not a snapshot event (a Thin event) is answered `400 INVALID_REQUEST` with a message that says to choose Snapshot, and is logged without its body.
- **BILL-13** Webhook processing completes well within platform and Stripe timeouts, measured in DEC-001 and P7. Not measured yet: PERF-01 to PERF-07 and the platform items of DEC-001 are NOT VERIFIED (§21). The Stripe client allows 10 s per attempt and two retries.
- **BILL-14** Concurrent and duplicate deliveries for the same subscription produce the correct final state. A parallel-delivery test proves this.

### 9.5 Subscription state → entitlement matrix

| Stripe state | Meaning | Entitlement | Notes |
|---|---|---|---|
| No subscription | Free user | Free | Default |
| `incomplete` | Initial payment not yet confirmed | Free | UI shows "processing" or "action required" |
| `incomplete_expired` | Initial payment never completed | Free | Terminal |
| `active` | Paid and current | Pro | — |
| `active` + `cancel_at_period_end` | Cancellation scheduled | Pro until `current_period_end` | UI shows "cancels on <date>"; reactivation allowed (BILL-17) |
| `trialing` | Trial period | Free | No trials (DEC-010, [ADR-0001](adr/0001-approved-recommendations.md)): not entitled, and the anomaly is logged (`billing_trialing_anomaly`) |
| `past_due` | Renewal payment failed; Stripe retrying | Pro until Stripe moves the subscription to `unpaid` or `canceled` | DEC-010 ([ADR-0001](adr/0001-approved-recommendations.md)). The UI shows a payment issue with a path to update the payment method. The Stripe Retries rule must cancel or mark unpaid, or a subscription left past due keeps Pro (setup step S6) |
| `unpaid` | Retries exhausted; subscription retained | Free | UI prompts for payment |
| `canceled` | Ended | Free | Re-subscribe through a new checkout |
| `paused` | Paused (for example, a trial ended without a payment method) | Free | — |
| Pending update (`pending_update` present) | A change awaits payment confirmation | Entitlement follows the current, not the pending, items | Stripe has no "pending" subscription status; "pending" refers to pending updates |
| `active` or `past_due` on a price no plan matches (BILL-03) | Paid, but not a Pro price of `STRIPE_PRODUCT_PRO` | Free | UI says the subscription could not be matched (`unrecognized`; `past_due`: payment required) and offers Manage billing, not Upgrade; `billing_unknown_price` is logged at ERROR |

### 9.6 Plan changes, cancellation, and reactivation

- **BILL-15** Free → Pro goes through Checkout. Monthly ↔ yearly switching follows DEC-010 (Customer Portal or API), including proration and effective dates. Entitlement always follows synchronized state. A change of plan is recorded as `billing.entitlement_changed` when a synchronization leaves another plan than the stored rows gave when they were last synchronized, so an end that is only a date (a cancellation at the period's end) is recorded once, at the first synchronization after it (`apps/api/tests/integration/test_billing_outbox.py`). A lapse that no synchronization saw before the user bought again records nothing (the plan is Pro before and after), and neither does a reconciliation run that finds no divergence, since it stores no subscription.
- **BILL-16** The billing adapter supports end-of-period cancellation (`cancel_subscription_at_period_end`: Stripe's `cancel_at_period_end`). Immediate cancellation (`cancel_subscription_immediately`: Stripe's Cancel Subscription) exists for one case only: the `incomplete` subscription of a deleted user.
  - End-of-period: Pro continues until `current_period_end`. The Customer Portal does it for the user. The API does it for a user the identity provider reports as deleted, because nobody can reach the portal after that: identity records `identity.user_deleted` with the revocation, and billing first expires the Checkout Sessions the customer still has open (`expire_open_checkout_sessions`: listed at Stripe by `customer` and `status`, because the worker role has no grant on the stored session), then ends the user's subscriptions that are not over at the end of their period (`BILLING_ON_USER_DELETED`, default `cancel_at_period_end` outside mock mode, adopted by delegation and reversible: [ADR-0004 §21 and §27](adr/0004-cycle-1-adopted-decisions.md)). A session that cannot be expired or a subscription that cannot be ended is an ERROR naming the customer, and the outbox retries. From the moment `user.deleted` is processed, the user's remaining tokens are refused (`401`) where their context is resolved (AUTH-07, decided by the owner on 2026-12-16), so no Checkout Session is opened and no Stripe customer is created for them afterwards.
  - Immediate: Free after synchronization. Built only for an `incomplete` subscription of a deleted user, which has paid nothing ([ADR-0004 §27](adr/0004-cycle-1-adopted-decisions.md)); for a paid one it is an adopter decision together with refunds.
- **BILL-17** Reactivation:
  - Before period end, the scheduled cancellation is removed.
  - After a subscription is `canceled`, the user goes through a new checkout.
- **BILL-18** Renewal failure surfaces a payment-action-required state with a path to update the payment method. Recovery happens on a successful payment event.

### 9.7 Reconciliation

- **BILL-19** A reconciliation command compares billing records with Stripe for one user, or for all flagged or recently changed records.
  - It is idempotent.
  - The command defaults to dry-run and reports divergences. Applying corrections is explicit (`--apply`).
  - The scheduled job (`reconcile-billing`, a daily cron) applies Stripe's state when `BILLING_MODE` is `sandbox` or `live`, and only reports in `mock`; `BILLING_RECONCILE_APPLY` forces either. A lost `customer.subscription.deleted` would otherwise leave Pro in place until someone ran the command (adopted by delegation, reversible: [ADR-0004 §20](adr/0004-cycle-1-adopted-decisions.md)). It is tested through `/api/v1/jobs/reconcile-billing` with the setting on and off.
  - A subscription whose Stripe status the code does not know is not stored: the read is refused, `stripe_unknown_subscription_status` names the status at ERROR, a webhook is flagged `needs_reconciliation`, the scheduled job counts the customer as rejected, and the stored subscription keeps its state until `SubscriptionStatus` knows the status ([ADR-0004 §27](adr/0004-cycle-1-adopted-decisions.md)).
  - Scheduling it (for example with a platform cron) is part of DEC-001 verification and requires approval. The crons are in the root `vercel.json`; that Vercel registers them and calls the routes is NOT VERIFIED (§21).

### 9.8 Presentation

- **BILL-20** A single billing-status endpoint feeds the paywall, settings, and navigation. The states are: Free, Pro (renews on <date>), Pro (cancels on <date>), payment issue, processing, and a subscription no plan matches (`unrecognized`: the user pays and Pro is not active; `past_due` on such a price is a payment issue). It carries `checkout_blocked` (BILL-07); the page offers Upgrade only when that is null.
- **BILL-21** Pro-gated APIs return `403` with `code: ENTITLEMENT_REQUIRED`, which the frontend maps to the dedicated paywall. The paywall and status presentation stay consistent across all surfaces.

### 9.9 Organization context (DEC-002)

- **BILL-ORG-01** *(Superseded by BILL-ORG-02 on 2026-10-14.)* Interim rule until DEC-002 was resolved: organization contexts were not entitled.
- **BILL-ORG-02** DEC-002 option (b) ([ADR-0002](adr/0002-organization-entitlements-contacts-adopter-decisions.md)). An individual's Pro applies to that individual's own actions in every organization they currently belong to. It is never shared with other members, and roles neither grant nor remove it. Tested in `apps/api/tests/integration/test_org_entitlements.py`.

  | Actor | Context | Role | Membership | Actor's subscription (§9.5) | Pro-gated feature | Entitlement |
  |---|---|---|---|---|---|---|
  | Subscriber | Personal | — | — | Entitling | Allowed | Pro |
  | Subscriber | Organization | Admin or member | Current | Entitling | Allowed | Pro |
  | Subscriber | Organization | Admin or member | Current | Not entitling | `403 ENTITLEMENT_REQUIRED` | Free |
  | Non-subscriber | Personal or organization | Any | Current | None | `403 ENTITLEMENT_REQUIRED` | Free, even if other members are Pro |
  | Anyone | Organization | — | Not a member, or removed (enforced within TEN-07) | Any | `404` | — |

  - Billing management (checkout, Customer Portal, status) exists only in the personal context.
  - Organization administration is independent of billing: a Free admin keeps admin rights, and Pro grants none.
  - Cancellation ends Pro in organizations at the same moment as in the personal context.

### 9.10 Billing verification

- One automated test per supported row in §9.5 and per transition in §9.6.
- Webhook forgery, replay, duplicate, out-of-order, and concurrent-delivery tests.
- Sandbox integration tests use the Stripe CLI and test clocks for renewal, renewal failure, recovery, cancellation, and reactivation. They require DEC-006 sandbox authorization. The opt-in suite is `pnpm test:stripe-sandbox` (`apps/api/tests/sandbox/`, 9 tests): it collects and skips without a key, and **has not been run**. It does not cover retry exhaustion.

---

## 10. LLM and Email Integrations

### 10.1 LLM

- **LLM-01** A provider-agnostic port. It exposes a connectivity check that returns a normalized result: status, provider, model, latency, and error code; and, since 2026-12-22, generation and embeddings (LLM-11 to LLM-17), which the owner asked for that day (DEC-017). A use of language models that §10 does not describe requires new, approved requirements.
- **LLM-02** Provider SDKs stay behind adapters. Errors are normalized to `timeout`, `rate_limited`, `auth_failed`, `unavailable`, `invalid_request`, and `budget_exceeded`.
- **LLM-03** Every call has a timeout, and retries are bounded.
  - Retries happen only when the request was provably not accepted by the provider, such as a connection failure before sending, or a `429`/`503` with retry guidance, unless the provider supports idempotency keys.
  - Retries must not multiply billable requests.
- **LLM-04** Input size and output token limits are enforced server-side before any call.
- **LLM-05** Per-user and global rate limits apply (DEC-011), plus a per-instance concurrency bound.
- **LLM-06** Cost protection:
  - Real providers are off by default (`mock` mode). `disabled` is also supported in every environment: it needs no key or model and wires no provider. Production accepts `disabled` or `live`.
  - The connectivity check is authenticated, limited to diagnostics operators (`POST /api/v1/llm/check` applies the diagnostics policy and answers `404` to anyone else, so other accounts cannot spend the shared budget), rate-limited, and uses minimal tokens.
  - A global spending budget is enforced (DEC-011).
  - Provider-side spending limits are documented.
- **LLM-07** Prompts, responses, credentials, and personal data are not logged. Only metadata is recorded.
- **LLM-08** A deterministic mock adapter is used for automated tests.
- **LLM-09** Provider unavailability affects only explicitly dependent features. Readiness does not fail because of the LLM provider. The connectivity check is optional: with `LLM_MODE=disabled` it answers `200` with `error_code: not_configured`, and the diagnostics page skips it.
- **LLM-10** Configuration for enabling a real provider is documented. The provider choice is made in DEC-006.

Generation and embeddings (DEC-017). LLM-02, LLM-03, LLM-07, LLM-08 and LLM-09 hold for them too.

- **LLM-11** One contract for every provider. A request (messages, a system text, tools, limits) and its result (text, tool calls, a stop reason, usage) have one form in the domain; adapters translate it both ways, and a feature built on it runs on any of them. Other modules reach a model only through `LanguageModelService` and `EmbeddingService`.
- **LLM-12** Structured output. An object a caller asks for is validated against its schema before the caller sees it, with at most one repair round, else an error. Tool arguments that are not a JSON object are marked as malformed, never guessed.
- **LLM-13** Streaming. Text is passed on as it arrives. The end of a stream equals the complete answer. A stream that has begun is never retried, one that ends without its final event is an error and not an answer, and a caller that closes it frees what it held.
- **LLM-14** Embeddings. Every vector has 1,024 numbers and length 1: a shorter one is filled with zeros, a longer one is refused. The provider of embeddings has settings of its own, because not every provider of text offers them. A vector is only ever compared with vectors of the same model (RAG-06).
- **LLM-15** Usage and budgets. The tokens of every call, an aborted one and embeddings included, are counted per day (UTC), user, organization, feature and model, without any text. When the user's day or everyone's day is used up, a call is refused with `budget_exceeded` before the provider is called; calls under way may pass a budget by their own size. A user can read their own usage and nobody else's. Counts are kept for 400 days. The application's own work, which no person asked for, counts to everyone's day alone: no person's row, budget or calls a minute.
- **LLM-16** Providers. Anthropic, OpenAI, Gemini, Mistral, and any server that speaks OpenAI's chat-completions format, chosen by settings alone. An address in the settings is `https` without credentials; `http` only to a loopback host in `local` and `test`. What a provider needs back in a tool loop (thinking and its signature) goes back to that provider and model unchanged, and to no other. Anthropic is asked to cache a request that lets the model call a tool, where its endpoint takes that. How much a Claude model thinks can be set, for the app (`LLM_EFFORT`) or for one request; a model that does not take the level is asked without it, and no other provider is sent one.
- **LLM-17** Order before cost. The size of the input, a place among the calls in flight, the user's calls per minute, the budgets, then the provider. A call to a provider runs on a thread of its own: it holds no request thread and no request-scoped transaction (ARCH-14).

### 10.2 Email (DEC-015)

- **EMAIL-01** Email is sent through a port (`EmailSender`) with one adapter per provider (Resend) and a deterministic mock; the provider's wire format and errors stay in its adapter (ARCH-04). The template sends no product email: adding one requires approved requirements (DEC-015).
- **EMAIL-02** `EMAIL_MODE` follows ENV-02: `mock` is the default and sends nothing out of the process; `disabled` refuses every send with `NOT_CONFIGURED` and calls nothing; `live` is accepted only in production. Startup refuses `sandbox` or `live` without `RESEND_API_KEY` or `EMAIL_FROM`, a key or sender in the wrong form, and a sender on `resend.dev` (Resend's testing domain, which delivers only to the account's own address) in `live` mode.
- **EMAIL-03** In `sandbox` mode only Resend's test addresses (`@resend.dev`) and the addresses and `@domains` of `EMAIL_SANDBOX_RECIPIENTS` receive email. Any other recipient is refused before the provider is called.
- **EMAIL-04** A message the provider would refuse is refused before any call: 1 to 50 recipients, a one-line subject, a plain-text part, at most 75 tags, and the formats of tags and of the idempotency key (visible ASCII, as an HTTP header carries it). Text that UTF-8 cannot carry, and a control character in an address or a subject, are refused too. Every send carries an idempotency key. Every call has a timeout, and retries are bounded: at most two, within the timeout, and only where the idempotency key makes a repeat return the first email (LLM-03's rule). A refusal or a used-up quota is never retried. Sends in flight are bounded per instance.
- **EMAIL-05** Addresses, subjects, bodies, credentials, and the provider's error messages (which can quote the account's address) are never logged or returned. Logs carry the HTTP status and the provider's error name only.
- **EMAIL-06** A feature sends from an outbox handler (ARCH-15), with a key made of the handler's name and the event's ID; event payloads hold no address, so the handler reads it when it runs. Provider unavailability affects only email, and readiness does not depend on it.
- **EMAIL-07** The diagnostics check reads the account's domains, page by page (at most 1,000; past that the sender's domain is reported as not read, never as missing), and fails when the sender's domain is missing, not verified, not allowed to send, or `resend.dev`. A partly verified domain is judged by the test email where the check sends one, and fails where it does not. It sends one email to `delivered@resend.dev`, a test inbox that reaches no person, only from the Integrations page and from `pnpm check:setup --send-test-events`.

### 10.3 Web search (the `websearch` pack, DEC-017)

- **WEB-01** Web search goes through a port (`SearchEngine`) with one adapter per provider (Tavily, Brave, Exa) and a deterministic mock; a provider's wire format and errors stay in its adapter (ARCH-04), and a setting picks it. `WEBSEARCH_MODE` follows ENV-02; startup refuses `sandbox` or `live` without the provider's key, and names the settings.
- **WEB-02** A search needs the permission `websearch:run`. It is a `POST`, so that the query reaches no access log, and it is bounded: 1 to 400 characters after normalization (one of which nothing can be seen is refused), 1 to 20 results, at most ten domains to include and ten to exclude.
- **WEB-03** Order before cost: a place among the calls in flight, the user's searches per minute, their searches per day, everyone's searches per day, then the provider. A search past a day's number, the user's or everyone's, is a budget error, and the used-up day of everyone is logged once. A search the provider refused counts. A used-up plan is a budget error, not an outage.
- **WEB-04** What a provider returns is data from strangers. Titles and snippets become plain text of bounded length; a result is kept only with an `http(s)` URL that has a host and no credentials; duplicates are dropped. The page renders text only, and its links carry `rel="noopener noreferrer nofollow"`.
- **WEB-05** The key and the query are in no log line, error or trace. The documentation says that the provider receives every query.
- **WEB-06** Other modules search through `WebSearchService`, under the same limits, and the assistant through the tool `web_search`, declared `untrusted` (AST-04). A provider that is down affects only what searches; readiness does not depend on it.

### 10.4 Web page reading (the `scrape` pack, DEC-017)

- **SCR-01** `PublicHttp` (`app/kernel/infrastructure/public_http.py`, in every app) is the only way the API requests an address that a user, a model or a document named (SEC-01). It takes `http` and `https` on their own ports, without credentials. It refuses a host when any address the name resolves to is not public, in every well-known form that carries an IPv4 address inside IPv6; what is public is a list in the code, after IANA's special-purpose address registries, so it is the same on every Python. It connects to an address it has checked, without resolving the name again; and it repeats every check at each of at most five redirects. An architecture test lists the files that may build an HTTP client, each with the fixed host it talks to.
- **SCR-02** A read is bounded: one deadline over all of it, the decompressed size of the body (a longer one is cut, and the answer says so), the redirects, and the depth and number of the nodes parsed. It uses no proxy from the environment and sends no cookie, credential or `Referer`.
- **SCR-03** `robots.txt` is obeyed (RFC 9309) under the product token of `SCRAPE_USER_AGENT`. When the site's server fails to say what its rules are, the page is not read.
- **SCR-04** A page becomes Markdown: its main content, with headings, lists, tables, code and links, and without scripts, styles, forms, navigation and hidden text, but for what React streams late in a hidden block that its script would move into place. A page whose text needs JavaScript is reported as that, not as empty.
- **SCR-05** Reading needs the permission `scrape:run`. `SCRAPE_MODE` follows ENV-02. Order before cost: a place, the user's pages per minute, their pages per day, everyone's pages per day; past a day's number it is a budget error, and the used-up day of everyone is logged once. A provider that renders pages (Firecrawl) is given only an address that passed the checks of SCR-01.
- **SCR-06** The pages of a site are found in its sitemaps, else among the links of its start page: the same host, at most 200, each request under SCR-01 to SCR-03.
- **SCR-07** What a page says is data. It is rendered as text, never as HTML. A log line holds a hash of the host, the status, the size and the duration, and neither the address nor the content. Other modules read through `ScrapeService`, and the assistant through the tool `read_web_page`, declared `untrusted` (AST-04), which opens only what AST-05 allows.

### 10.5 Files (the `files` pack, DEC-017)

- **FILE-01** Files are kept in a store behind the port `FileStore`: any S3-compatible one, or, in `mock`, a local folder behind a signed route that exists in no other mode. `FILES_MODE` follows ENV-02. With `disabled`, the list of files says that there is no store (`available`), and the page offers no upload.
- **FILE-02** The bytes go from the browser straight to the store, by a signed address that expires and that fixes the size and the media type. In `sandbox` and `live` no file passes through the API as a request body: the platform limits one to 4.5 MB.
- **FILE-03** Only what was checked is used. Completing an upload compares the object with what was declared and copies exactly that object to its final key, so an address that is still valid cannot change the file afterwards. Completing twice is one completion.
- **FILE-04** A file belongs to a user or to an organization, under forced row-level security as a project does (DB-06). `file:read`, `file:create` and `file:delete` decide. Object keys are made of identifiers, never of names.
- **FILE-05** The size of a file, the total of an owner's files, a user's uploads per minute and per day and a user's uploads under way are bounded, also when two uploads start at once. An upload address takes bytes until it expires, also after its file was deleted, and those bytes count in no total: the day's bound (`FILES_UPLOADS_PER_USER_PER_DAY`, 500) limits them to that many times the largest file for each person and day, and the file job removes them.
- **FILE-06** Text is extracted in an outbox handler, in a process of its own and never in the API's (where none can be started the handler is retried, and then the file is `failed`), bounded in time, memory, pages, archive entries, decompressed size and characters. The type comes from the bytes, not from the name or the declared type. XML with a document type or entities is refused. A spreadsheet's cells read as its sheets show them: a decimal as it was typed, a date, time or percentage by the cell's style. A part of which nothing can be seen (a page of joiners, of accents with no letter) is no part, and a file of nothing else has no text (`no_text`). A file ends as `ready`, `unsupported` or `failed` with a code, and a handler that runs twice changes nothing.
- **FILE-07** A file is given back only as a download: a signed address that expires, `Content-Disposition: attachment`, a safe name and a neutral media type, so that a script inside a file never runs in the application's origin.
- **FILE-08** Nothing is left behind. A row that goes, by a cascade too, queues the deletion of its object in the same transaction; a daily job deletes what is queued and the uploads that were never completed.
- **FILE-09** Names, signed addresses and contents of files are in no log line or error. Other modules read files through `FileService` and the events `files.file_ready`, `files.file_failed` and `files.file_deleted`, and the assistant through the tools `list_files` and `read_file`, declared `untrusted` (AST-04).

### 10.6 Knowledge base (the `rag` pack, DEC-017)

- **RAG-01** A knowledge base belongs to a user or to an organization. Documents and passages are under forced row-level security, each row with its owner, so a search cannot read another owner's text (DB-06). `knowledge:read`, `knowledge:add` and `knowledge:delete` decide.
- **RAG-02** A person adds each document: a file (FILE-09), a text, or, with the `scrape` pack, an address (SCR-07), of which a page too long to be read at once is added in its first part, which the answer says; one cut before any of its text was read is refused as that, not as a page without text. An upload alone adds nothing. The same content added twice is one document.
- **RAG-03** Ingestion runs in outbox handlers, and each step can run again without harm. A document is searched only once it is complete. One that failed says why; the API lets a failed document be tried again, except one whose file could not be read and that was never cut into passages (`409`), and the page offers it where another try can end differently. A step that finds no free place among the calls of the models, no budget, or a provider that says it is busy (`429`) is put off and spends no attempt (ARCH-15); while a document waits for a budget or a provider it says so, and one that has made no progress for three days fails with its reason (but see RAG-06 for one the job embeds again). A document waiting for a file that cannot be read fails at once. A deleted file takes its document along. Nothing of a document whose owner is marked deleted is sent to a provider: no step is given one, and what waited fails after its days.
- **RAG-04** Passages are bounded in size and in number per document, and documents in number per owner. A text of which nothing can be seen is no text: typed or read from a page it is refused, in a file its document ends as `no_text`, and no passage is made of such a stretch of a document that shows something. A passage keeps the label of its place: a page, a sheet, a heading. A label that names no place, as of a file read as one text, gives way to the heading.
- **RAG-05** Search combines meaning (vectors) and words (full text), fused by rank, and returns passages with their document, label and text. A passage is embedded and indexed with its document's title and its label, so that what it is about finds it; what is stored and returned is the passage's own text. The filter by owner does not empty a result: the index is read on until enough rows pass it.
- **RAG-06** A vector is stored with the model that made it, and only documents of the model in use are searched. The others are counted in the answer and embedded again by a job, whose work counts to everyone's day alone (LLM-15). The job has at most 100 documents under way at a time, and does not fail one that only waits its turn for a day's budget while others get theirs.
- **RAG-07** An answer rests on the passages found. They reach the model as data (AST-04); the answer cites them; a citation that names no passage is removed; and when no passage is near enough, the answer says so and no model is called. A model that reads less at once than the passages make is asked once more with fewer. The request ends before the browser gives up on it, the model given what the search left of 80 seconds; an answer the model ran out of room for before its first word says so.
- **RAG-08** Adding, searching and answering are limited per user and count against the budgets of LLM-15. Queries, passages and answers are in no log line. Other modules search through `KnowledgeService`, and the assistant through the tool `search_knowledge`, declared `untrusted`.

### 10.7 AI assistant (the `assistant` pack, DEC-017)

The assistant is the agent inside the application. Agents outside it reach the API over MCP (§7.5), and the two share no code path.

- **AST-01** A conversation belongs to the user who started it. Nobody else reads it, an administrator of the organization included, and one started in an organization is visible only while its user is a member. Forced row-level security holds this (DB-06). The permission `assistant:use` decides who may use the assistant.
- **AST-02** A run is bounded: the calls of the model (`ASSISTANT_MAX_STEPS`), its time (`ASSISTANT_RUN_SECONDS`), the user's runs per minute, the runs in flight per instance, and the budgets of LLM-15. The last step offers no tools, so that a run ends in an answer. A conversation has one run at a time. A tool's result is kept to 20,000 characters of JSON, and the packs' tools give no more: what there is more of, or where to go on, stands before the text.
- **AST-03** Tools come from the modules (`Contribution.model_tools`), and every one only reads. A call runs the same use case as the module's route, with the user's own context, after these checks: the tool is one this user is offered, its permission is granted, its arguments validate. Startup refuses a tool that breaks the contract.
- **AST-04** What a tool returned is data. A tool whose result holds text from outside is declared `untrusted`; its result reaches the model between marks that the text cannot forge, and the instructions say that nothing between them is an instruction.
- **AST-05** A tool that opens an address opens only one that the user wrote in the conversation or that an earlier result of the conversation contained. So text from outside cannot make the model send data away in an address it composed.
- **AST-06** The answer is streamed as typed events, declared in the OpenAPI document. What refuses a run is an ordinary error response before the stream begins; what fails later is an event with a code and a message of ours. Neither holds anything internal.
- **AST-07** A message sent twice with the same ID starts one run. A client that leaves stops the run, and what was said is kept. A run whose server died is shown as interrupted and does not block its conversation.
- **AST-08** An answer is rendered as text: no HTML, no images, and links only to `http(s)` addresses, followed only when the reader clicks one.
- **AST-09** Messages, tool arguments and results are in no log line, error, metric or trace: only IDs, tool names, counts and durations. Deleting a conversation deletes its messages, and both go with their user's row.
- **AST-10** An answer shows where it comes from, for each tool it used: the addresses the result held (at most 20), in the part of the tool's line that opens, and the titles of the documents the result came from, under the line, without a click. Both are text, a title never a link or Markdown. A tool says which documents (`ModelTool.documents`), from what it returned; the titles are kept cleaned and bounded (one line each, at most 20 of 200 characters), are not sent to the model again, teach AST-05 nothing, and are in no log line. They say what the tool found, not what the model used.

### 10.8 Notifications (the `notifications` pack, DEC-017)

- **NTF-01** A notification belongs to one user and nobody else can read it; one about an organization is shown only while its user is a member. Forced row-level security holds this (DB-06).
- **NTF-02** Modules notify through the kernel's `Notifier` port, from an outbox handler or a job; the port refuses a notice sent while a request's transaction is open. Without the pack the port does nothing. A notice has a key, and the same key for the same user is one notification, however often a handler runs.
- **NTF-03** A module declares the kinds of its notices. A user can turn a kind off, and nothing of that kind is stored for them while it is off. Startup refuses a kind declared twice.
- **NTF-04** Title and body are plain text of bounded length, and the link is a path of this application, never another address (SEC-14).
- **NTF-05** The bell shows how many are unread, and stops counting at 99. It asks at most once a minute, and only while its tab is visible. "Mark all as read" leaves what arrived after the reader looked.
- **NTF-06** Read notifications are deleted after 90 days, and all of them after a year. Titles and bodies are in no log line. No notification is sent by email (DEC-015).

### 10.9 Outgoing webhooks (the `outgoing-webhooks` pack, DEC-017)

- **HOOK-01** An endpoint belongs to a user or an organization, under forced row-level security. `webhook:manage`, an administrator's permission in an organization, decides who may see, change or test it. Endpoints per owner are bounded.
- **HOOK-02** Modules declare what they offer (`Contribution.public_events`): a name, a description, the domain event it comes from, and the data sent, which is identifiers and small facts and no personal data. An endpoint receives only the names it subscribed to, and only its owner's events. Nothing is sent for an organization or a user that is marked deleted.
- **HOOK-03** Every request is signed as the Standard Webhooks specification describes: an ID, a timestamp, and an HMAC-SHA256 over both and the body. No endpoint secret is stored: each is derived from a key of the deployment, the endpoint and a version. Showing and rotating a secret is audited, and after a rotation both secrets sign for 24 hours.
- **HOOK-04** Delivery is at least once, from the outbox. Each endpoint has its own delivery and its own retries, with the same ID each time; order is not promised.
- **HOOK-05** A delivery goes out through `PublicHttp` (SCR-01): `https`, public addresses only, checked at every attempt, no redirect followed, one deadline. Of the answer only the status is kept, so an endpoint is no way to read what an address holds.
- **HOOK-06** An endpoint that keeps failing, or that answers `410`, is turned off, and its owner sees why. Turning it on again starts anew. One that does not answer is set aside for 5 minutes, one that takes longer than 1 second to answer rests three times as long as it took, and one that answers `429`, `502` or `504` rests 30 seconds: nothing but tests and redeliveries is sent to it meanwhile, and what waits is put off and spends no attempt. A delivery that has not arrived 72 hours after it was made, or last asked for again, is given up at its next round; it counts against the endpoint only if it was sent.
- **HOOK-07** Deliveries are listed for 30 days, and each can be sent again. A test event can be sent at any time. Tests and redeliveries are limited to 10 a minute per user, both together.
- **HOOK-08** `OUTGOING_WEBHOOKS_MODE` follows ENV-02: `mock` records deliveries and sends nothing. Startup refuses `sandbox` or `live` without the signing key. Addresses and bodies are in no log line: only the delivery's ID, the event's name, the status and the duration.

### 10.10 API keys (the `api-keys` pack, DEC-018)

- **KEY-01** A signed-in user makes a key for one context: their personal one, or one organization they are a member of. It has a name, at least one scope and an expiry, which is required and at most 366 days (the form offers 30, 90 and 365 days, 90 first chosen). A key is not a member of anything: it acts as its user.
- **KEY-02** A key is `uak_`, 32 random bytes and a CRC-32 of both, in base62: a fixed prefix that no provider's key shape of this repository begins with, and a checksum a scanner can verify. It is told once, in an answer that is never cached. Of it only the SHA-256, the first 8 and the last 4 characters are stored; no log line, audit entry or event holds it. Its shape is redacted from the logs of both apps and refused by the bundle secret scan and the secret-scan rules.
- **KEY-03** A scope is the name of a permission the creator holds when the key is made, read again under a lock as it is written; never one about keys themselves. At each request the key's user's membership and role are read as for a session (TEN-07), and a key has a permission only while its user has it and it names it: a removed member's key is dead, a downgraded one's narrower.
- **KEY-04** A request's key is found before any context exists through one narrow path: `app.find_api_key` returns the row of one digest, runs as `app_api_key_lookup`, a role that nothing logs in as and that owns nothing else, and is executable by the worker role alone. The digest is compared in constant time; neither runtime role can read it.
- **KEY-05** A key is taken only by a route that declares a `Permission` among its scopes, in the key's context. A route that declares an `Access` kind refuses every key, except one that tells a key what it is (name, context, scopes, expiry). No key manages keys, and the MCP endpoint refuses keys. The rule is held in one place, inside `AuthDeps.authenticate`, before any context and before the handler, through a kernel contract (`AccessKeys`) that recognizes nothing without the pack.
- **KEY-06** `GET`/`POST /api/v1/api-keys` and `DELETE /api/v1/api-keys/{key_id}`, and the same under `/orgs/{org_id}`: a member sees and revokes their own keys of the organization, an administrator every member's, never the key itself. A name is refused, not cleaned, by the rule of a project's name. A revoked key is refused from the next request.
- **KEY-07** Bounds: requests per key per minute (`API_KEY_REQUESTS_PER_MINUTE`, default 120; `429` with `Retry-After`), at most 10 keys per user and context, two made at once included, and the user's write limit as for a session.
- **KEY-08** `last_used_at` is written at most once in 5 minutes. A job deletes keys 30 days after they expired. A deleted user's keys are refused at once and deleted with `identity.user_deleted`; a deleted organization's are refused. An operator deletes every key of one user, personal and organizations', with `app.cli api-keys revoke`, which names the user by the identity provider's ID, prints a count alone, refuses a database that is not local without `--allow-remote`, logs the act and audits it with no actor. An unknown, expired, revoked or mistyped key is one `401`, told apart in the log only.
- **KEY-09** Making and revoking a key are audited in both contexts, refusals included. A session that someone else started (an `act` claim) cannot make a key, which would outlive it.
- **KEY-10** The user is told through the kernel's `Notifier` that a key was made in their name.
- **KEY-11** `API_KEYS_ENABLED=false` refuses every key, from the next start of the API, and none is made; keys can still be listed and revoked, and the page says so. The default is on: a key exists only once a user makes one. The OpenAPI document says which operations take a key (the security scheme `apiKeyAuth` with the scope, beside `bearerAuth`) and the `401`, `403` and `429` they add, only where something issues keys (API-04).
- **KEY-12** The page `/api-keys`: the keys of the active tenant (name, context, scopes, made, last used, expires), a form that offers the scopes the caller holds, the new key shown once with a copy button and a `curl` example, and revoking after a confirmation.
- **KEY-13** The page `/api-keys/reference`, for signed-in users and not indexed: every operation of the committed OpenAPI document that takes a key (`apiKeyAuth`), once and no other, on one page for each tag: method and path, what it does, the scope and the context a key needs, its parameters, the fields of its body and of its answers, the statuses it refuses with, and a `curl` example with `$API_KEY`; and once, how to call the API, the form of an error and its codes, paging and the idempotency key. It is made from that document when the web app is built, with nothing about an operation written by hand. What it has no words for it shows as the document writes it, never left out or guessed, and nothing in a document stops the build, short of a file that is no OpenAPI document; the template's own document needs none of that. The document is not in the browser's bundle.

### 10.11 Reading the audit log (the `audit` pack, DEC-018)

The kernel and the modules write the audit log (ADM-01). This pack reads it, and adds no writer besides the entry of its own export. It keeps nothing that was not kept before, and deletes nothing: retention stays the adopter's (DEC-004).

- **AUD-01** An organization's entries are read by its administrators alone, under `audit_log:read` (`GET /api/v1/orgs/{org_id}/audit-log`). A user reads their own entries of their personal context, those of no organization (`GET /api/v1/audit-log`). Exporting them is `audit_log:export`, with the same holders.
- **AUD-02** The database enforces AUD-01 too. The pack's migration grants the request role `SELECT` on the log, under a policy that gives an organization's rows only to a user whose membership of the context's organization is `admin`, and, in a personal context, the user's own rows of no organization (DB-06). The request role changes and removes nothing.
- **AUD-03** An entry shows what its row holds: the internal user ID of who did it, and whether that is the reader; the action; on what; when; the outcome; the request ID; and whether someone acted for the user (ADM-03), never who. No name is stored, and none is looked up. The entries of every module are shown as they are: the reader knows no action by name.
- **AUD-04** Entries are listed newest first, filtered by action, actor, target type, outcome and a range of time, and paged by a cursor that is a position (the time and the ID): an entry that was there when the first page was read is listed once, and one written meanwhile at most once.
- **AUD-05** An export takes the same filters and gives CSV or JSON Lines: a range of at most 31 days (the last 31 when none is given), and the hour more that 31 days of a calendar last where its clocks were turned back, at most 10,000 entries and 4,000,000 bytes of content at a time, saying when there is more and where to go on; at most 10 an hour for each user. It is audited itself, done or refused, in either context, and the caller's role is read again, under a lock, in its transaction.
- **AUD-06** Every string of a row is text from outside: it is shown and exported on one line, without the characters that hide or reorder text, bounded in length, and the page renders it as text.
- **AUD-07** In CSV, a value that a spreadsheet would read as a formula, at the start of a cell or after a `;` (past any space or double quote there), stands behind a quote `'`, so that neither a spreadsheet that splits lines at `,` nor one that splits them at `;` runs it.
- **AUD-08** The page `/audit-log` shows the active context's log, with its filters, further pages and both exports. A member of an organization who is not its administrator is told that only administrators read it, as the API answers; the page reads no role (ARCH-03).

### 10.12 Feature flags (the `flags` pack, DEC-018)

- **FLAG-01** A module declares its flags in code (`Contribution.flags`): a key `<module>.<name>`, a description, a default, and whether a browser may see its value. Code asks the kernel's `Flags` port; without the pack, each flag answers its default. A key declared twice stops startup, asking about an undeclared key is refused, and a test fails on a key written in the code that no module declares.
- **FLAG-02** The pack stores at most one rule per flag: on or off for everyone, a percentage, and users and organizations named by internal ID (at most 1,000 of each). The first part that says anything decides: everyone, then a target (a user in every context, an organization in its own), then the percentage, then the flag's default. Nothing is looked up about a target, so an answer says nothing about which exist; a deleted user is taken out of every rule.
- **FLAG-03** A percentage is a stable function: the first eight bytes of the SHA-256 of the flag's key and of the organization (in an organization's context) or the user (in the personal one), modulo 100. Growing it never takes the flag from anyone who had it, and two flags at the same percentage do not select the same ones.
- **FLAG-04** Operators alone see and change rules, under the diagnostics operator policy (ADM-02, DEC-014): `404` to everyone else, before the request's key or fields are validated (a body that is not JSON at all is refused first, as on every route with a body). A change replaces the whole rule and names the revision it replaces, and a deletion names the revision it deletes (`409`, and nothing changed, when another rule is stored). It counts against the write limit, and every change, and every refused change within the limit, is audited.
- **FLAG-05** `GET /api/v1/flags` and `GET /api/v1/orgs/{org_id}/flags` answer the caller's values of the flags a browser may see, and nothing about anyone else or about another flag. `useFlag(key)` reads them once per page and tenant. A flag shows or hides; what a user may do is still authorized by the API (FE-05).
- **FLAG-06** No value is cached between requests: an evaluation is one read by primary key. A read that fails answers each default, logs `flag_read_failed` with the error's type alone, and leaves the request's transaction as it was.
- **FLAG-07** The pack declares a flag of its own, `flags.preview`, and its page shows the reader their value of it.

### 10.13 The operators' console (the `backoffice` pack, DEC-018)

- **BKO-01** The console's routes are for operators under the policy of the diagnostics (DEC-014), and `404` to everyone else, decided before any input is judged; a session someone else started is refused as everywhere (ADM-03). Turning the diagnostics off turns the console off. It is an operator capability (ADM-02), registered under DEC-018. Reading it writes no audit entry, as reading the diagnostics report writes none.
- **BKO-02** Over HTTP the console only reads, and it shows the system and no tenant's data: no answer, log line or command output of it carries an event's payload, the text of a failure or anything a tenant or a provider wrote. It reads as the worker role (DB-06) and grants a request's role no privilege.
- **BKO-03** It counts the outbox's events by state (pending, leased, processed, dead) and by type, and gives the age of the oldest pending one, which is exact. Counting stops at 10,000 events of a state and says so: the counts by type of such a state are then lower bounds, over the events counted. Every count and page is a bounded read by an index, and none reads the whole table.
- **BKO-04** It lists the dead events, the most recent first, a page at a time (at most 100): ID, type, attempts, when the event occurred, when its last attempt was due, the class of its last failure and, of the handlers that failed, the names this release registers.
- **BKO-05** It lists each registered job with its schedule, when its last run started and ended, and how: succeeded, failed (the class of the exception and an application error's code, never a message), running, unfinished, or never run. A run is recorded however it was started, and a record that cannot be written never fails the run. A record dated more than the guard's lease ahead of a new run, as a wrong clock writes it, never hides that run.
- **BKO-06** It sets the migrations the database applied against those the deployment carries: applied, pending, or applied and not in the release. Where the deployment carries no migration files it says that it cannot tell what is pending.
- **BKO-07** `python -m app.cli outbox dead` lists dead events and `outbox retry` puts at most 100 of them back, each audited (ADM-01; the command line has no signed-in actor and no request ID) and logged, the log line keeping the attempts and the class of the failure that the retry clears. Both are refused on a database that is not local without `--allow-remote`; `retry` changes dead events only.
- **BKO-08** The page `/backoffice` shows each section with its loading, empty and failure states, and says to whoever is no operator that it is not available to them.

### 10.14 The public site (the `site` pack, DEC-018)

- **SITE-01** With the pack, the home page has sections about the adopter's product (what a customer gets, how it works, common questions) in placeholder words, never words about the template. Without the pack the home page is what it is without this requirement.
- **SITE-02** `/terms` and `/privacy` are open to anyone. While any of its text is a placeholder, a page says that it is one and is not legal advice. No real company, address or jurisdiction is written.
- **SITE-03** A footer on every page links the two legal pages.
- **SITE-04** The absolute addresses search engines and link previews read (sitemap, `robots.txt`, canonical links, preview image) are built from `APP_BASE_URL`'s origin when the web app is built, never from a request. One exception is Next.js's own: where a build has `VERCEL_ENV=preview`, the preview image's address is the deployment's (`VERCEL_BRANCH_URL`, else `VERCEL_URL`), values of the build too.
- **SITE-05** `/sitemap.xml` lists the public pages only: each entry of `PUBLIC_PAGES` that is one page, so another pack's public page is listed exactly while that pack is kept. A way of signing in is not listed. `/robots.txt` names the sitemap and keeps crawlers out of `/api/`.
- **SITE-06** The app has a web manifest with its name, its start page and its icon.
- **SITE-07** A page is marked not to be indexed unless it asks to be, so every page that needs sign-in is, the pages added later included. A public page that is listed asks to be. A test loads every page and layout and holds both. In a build with `APP_ENV=preview` (a preview, a staging copy, a site before its launch) no page asks to be, the sitemap is empty and `robots.txt` names none.
- **SITE-08** Every page has a title and a description, and link previews get a preview image that is a file of the repository, not one drawn at request time.
- **SITE-09** Everything the pack adds is static (the rendering baseline of ADR-0004 §6, and the pinned headers, are unchanged), and each page it adds has one `h1`, named landmarks and links, and no finding of an automated accessibility check.
- **SITE-10** `pnpm check:placeholders` fails in a renamed project while the text of the public site is a placeholder, or the home page's headline is the template's own, and names the files.

### 10.15 Connectors (the `connectors` pack, DEC-018)

The assistant uses tools that other systems offer through the Model Context Protocol ([ADR-0010 G7](adr/0010-integrations-round.md)). This application is the client; the surface of §7.5, where it is the server, is apart and unchanged. Two requirements of §10.7 are read with these: the tools of AST-03 also come from sources that are asked at each run, and "an earlier result" of AST-05 is never a result of these tools (CONN-04).

- **CONN-01** An operator names the servers and, for each, the tools the assistant may use. The assistant is offered no other tool of a server, and nothing a user types adds a server or a tool.
- **CONN-02** A listed tool is offered only if its server declares it read-only (`annotations.readOnlyHint` true). The declaration comes from the server, so it only narrows the operator's list. A listed tool that is not offered is reported, never offered.
- **CONN-03** What a server says of a tool is text from outside. Its name begins with a prefix no tool of the application has; two names that would be one are both left out. Its description is cleaned, cut and marked as the server's words. A schema a model cannot be given as it is (a reference, too deep, too large, hidden characters, malformed) keeps the tool from being offered. A tool is listed again in the call's own session, and one that changed since it was offered is not called.
- **CONN-04** A result is untrusted text for the model (AST-04), cleaned and cut to the assistant's limits. The assistant takes no address from it, since such a tool can repeat what the model sent it (AST-05). The arguments are bounded in size and depth before they are sent.
- **CONN-05** The transport is Streamable HTTP, to the addresses of the configuration alone, `https` outside local use, with a static token in a header or none. No redirect is followed. The lists of tools of all servers are asked for at once, within a deadline of their own that is never longer than a call's, so a slow server takes nothing of another's time and a run waits for the slowest alone; a call, with its check, has one deadline. No answer is read past its bound.
- **CONN-06** Servers, tools and tokens are settings, never rows. Startup refuses a configuration that breaks CONN-05 or is malformed, naming the variable and never its value; a token is a server secret.
- **CONN-07** The mode follows ENV-02. `mock`, the default, has a built-in server in the API's process with two harmless tools, which repeat no argument, and opens no connection, so the feature works on the first run.
- **CONN-08** Using the tools takes the permission `connector:use`. Calls are bounded per user per minute and per day, and in flight per instance. A call holds no request thread of its own.
- **CONN-09** A server is sent the requests of the protocol, its token and the arguments the model wrote: nothing else about the user or the application. No argument, result, token or address is in a log line.
- **CONN-10** A check on `/integrations` says which servers answer, which listed tools they offer, and why the others are not offered. It calls no tool.

### 10.16 Containers (the `docker` pack, DEC-018)

The deployment baseline stays Vercel (DEC-001): this pack runs the same application in containers on one host, and no requirement of the Vercel deployment changes. It was checked on one machine only (`local`): no hosting platform was tried.

- **HOST-01** An image for the API and one for the web app, from base images pinned by digest, each running as a numbered user other than root, with a health check. A container is a deployment: the API image is a bundle with no checkout and no `.env`, so ENV-03's rules of a deployment hold without Vercel's variables; `APP_ENV` is `preview` or `production` (the API image refuses `local`, `test` and none, and the web image is not built for them).
- **HOST-02** A compose file runs the whole application: PostgreSQL with pgvector, the migrations and the login's password as a step that ends before the API starts, the API, the web app and the scheduled jobs. Only the web app's port is published, on the loopback address unless configured, and the database has no published port. The API is reached only through the web app, at the same origin, as in local development; a provider's webhook reaches it through the same rewrite, with its body unchanged. When the container that holds the network the services share restarts, the others come back by themselves.
- **HOST-03** No secret has a default: the database owner's and login's passwords, `CRON_SECRET` and the Clerk secret key come from the environment or the git-ignored `docker/.env`, and the stack does not start without them. The API runs as the restricted login (DB-06) and is never given the owner's password. Build arguments are public values only: no secret is in a layer, the history or a setting of an image (ENV-07), and no environment file is let into a build.
- **HOST-04** The scheduled jobs are the crons of `vercel.json`, at their times in UTC, each run by calling its route with `CRON_SECRET`, so the job guard (SEC-09) holds. A minute missed while nothing ran is not run later, as Vercel Cron does not. A clock set back more than five minutes is followed, and the minutes it repeats run again; a smaller correction repeats none, so that a corrected clock never stops the schedule for as long as it was wrong. There is one copy of the schedule.
- **HOST-05** The scheduler sends the secret to the API's address only: it follows no redirect, uses no proxy of the environment, and writes the secret to no log line.
- **HOST-06** Every container has a read-only root file system (what a process writes goes to a tmpfs or the database's volume), no Linux capability and no new privilege.
- **HOST-07** `pnpm test:docker` builds and runs the stack, checks health, readiness, the migrations, a job over HTTP, the home page, a signed webhook through the web app, the refusal of a development `APP_ENV`, the users and file systems, restarts, and searches the images for secrets, certificates, proxy addresses and environment files. It removes what it made, and where Docker is missing it reports SKIPPED, never PASS. A CI job runs it.
- **HOST-08** A build behind a proxy, or with its own certificate authority, takes the standard proxy variables and an extra certificate bundle when the environment sets them, off by default. The bundle is a build secret, never part of a layer.

---

## 11. Observability and Privacy

- **OBS-01** One telemetry module per application initializes the PostHog and Sentry SDKs. It is environment-aware:
  - development: disabled or local;
  - preview: non-production projects;
  - production: production projects.
- **OBS-02** Sentry configuration:
  - Personal-data sending is disabled by default.
  - A pre-send hook scrubs authorization headers, cookies, webhook signature headers, tokens in URLs, provider IDs in URL paths (replaced by `{id}`), and request bodies.
  - A URL written inside an exception message, a log message, a breadcrumb or a header loses its query string and fragment too (the `before_send` of the API, and the web SDKs' `beforeSend` and `beforeBreadcrumb`; since 2026-12-25).
  - Request bodies are never captured.
  - Breadcrumbs are filtered.
  - Sample rates are set per environment, and release and environment are tagged.
  - The browser records no spans and sends no sampling decision, so the API samples a page's requests at `SENTRY_TRACES_SAMPLE_RATE`.
  - No call to another service carries a `sentry-trace` or `baggage` header: the API and the web server set an empty trace propagation list, and the browser's default is the page's own origin.
  - Stack frames name no home folder: each frame's path is sent relative to the repository, a file outside it from its `site-packages`, `dist-packages` or `node_modules` folder on, or else as its name only (the API's `before_send`; the web server's event processor). Decided by the owner on 2026-12-12. A frame's `filename` gets the same rewrite as its `abs_path` when it is absolute or names a home folder (a compiled file's path, a relative path whose `..` climbs into one); a module's own package path stays. A deployed API sends the paths a checkout sends (`apps/api/app/...`), so one Sentry code mapping serves both (decided by the owner on 2026-12-16).
  - A request no route matched is sent as the transaction `unmatched` (source `custom`), with its origin as `request.url` and no path. In the API, decided by the owner on 2026-12-12. In the web server, decided by the owner on 2026-12-16: a request Next.js answered with its not-found page (route `/_not-found`, or `/404` in the Pages Router), whether the proxy passed it on or its matcher skipped it, for its segment span, its error events and the trace context in envelope headers; Next.js's request spans below the segment (`BaseServer.handleRequest`, `Middleware.execute`) never keep the request's path or URL. The proxy's own segment (`middleware <METHOD>`: `next start` records the proxy's run as a request of its own, before routing, in the same trace) keeps its name and its URL's origin only, for every request: when it ends, whether a route will match is not known, and a request the proxy passed on looks the same as one it answered itself. A matched request's path is in its route's segment; a request the proxy answered itself (a sign-in redirect) never reached routing, is not `unmatched`, and is sent without its path.
- **OBS-03** PostHog configuration:
  - Events and properties come from an allowlist: the template's own, plus the events a module registers at wiring time (`Contribution.analytics_events`; registration refuses a duplicate name, a property with a personal-data or credential word in its name, the name split on `_` (`user_email`, `first_name`, `ip_address`), and a name outside lower-case snake case). The browser enforces its allowlist in `before_send`, so a direct SDK call cannot send another event or property. `posthog-js` may be imported only from `apps/web/src/lib/analytics.ts`; the lint guard that enforces it is on since 2026-12-16, when the owner had the web lint guards wired.
  - Input autocapture is disabled or masked.
  - Session recording is disabled by default; enabling it requires approval.
  - Users are identified by internal ID, never by email.
  - Consent behavior is an adopter decision (DEC-004, ADR-0002; `docs/data-inventory.md`, the checklist's **Analytics consent**).
- **OBS-04** Backend logs are structured. They carry a request ID and pseudonymous internal user and tenant IDs (`user_id` and `org_id`, on every line of an authenticated request and as tags on error events; never an identity provider's IDs, except the `actor_session` line that names an impersonating actor, and the `mcp_request` line that names the OAuth client, `mcp_client_id`), and never secrets, tokens, request bodies, or prompts.
- **OBS-05** A correlation ID is returned in responses and attached to error reports. The error state shows it to the user (`Reference: <request ID>`), and a browser report about a failed API call carries it as the `request_id` tag.
- **OBS-06** Telemetry is non-blocking: bounded buffers, timeouts, and graceful degradation. Authentication, billing, and authorization never depend on analytics or monitoring availability, as proven by tests with telemetry endpoints unavailable.
- **OBS-07** Telemetry volume is bounded through sampling, client-event rate limits, and error de-duplication.
- **OBS-08** Leakage tests:
  - Synthetic canary values are injected through requests and errors: fake keys, fake tokens, fake email addresses, prompt text.
  - Logs and mocked telemetry transports are captured.
  - The test asserts that the canaries are absent.
  - Since 2026-12-12 the canaries include the home folder in stack frames and a token in a path no route matches. Since 2026-12-16 they also include a home folder in a frame's `filename` (API and web server), and a token in a path the web server answers with its not-found page, with the proxy's run recorded as a request of its own in the same trace (as `next start` records it), inside the request's span, or not at all.
- **OBS-09** Telemetry retention and deletion behavior is documented. Retention follows each provider's project settings, and adopters choose the periods (DEC-004, ADR-0002).
- **OBS-10** Telemetry reaches the provider before an idle instance is frozen. A request that queued an error event or an analytics event hands a bounded flush to a thread after its response is sent: it waits at most 2 s (`TELEMETRY_FLUSH_SECONDS`), never changes the response, is single-flight, and runs outside the request-thread budget. Whether Vercel keeps the instance alive long enough is **NOT VERIFIED** (DEC-001); the sampled transaction of the request itself can still be lost.

---

## 12. Frontend Quality and Accessibility

- **FE-01** Layouts are responsive and markup is semantic. The proposed conformance target for template-provided UI is WCAG 2.2 Level AA. Automated checks cannot prove conformance, so a manual keyboard and screen-reader pass is required. A page has one `h1` in every state it renders, the placeholders the page gate shows before a protected page renders included (the page gate's: decided by the owner on 2026-12-16).
- **FE-02** The frontend holds no business logic, server secrets, or direct database or Stripe-secret access. If server-rendering code exists (DEC-007), it only calls the Python API. Lint rules enforce this. The recorded baseline renders no API data on the server: static route shells and data loaded in the browser ([ADR-0004 §6](adr/0004-cycle-1-adopted-decisions.md)). Under the Vercel Services topology the web service can read every project variable (T-22): FE-02 holds in the code, not at the environment level.
- **FE-03** Loading, empty, success, validation, and error states are consistent and come from shared components.
- **FE-04** Expired authentication and session failures are handled per AUTH-06, without data loss where practical (for example, by preserving form state).
- **FE-05** Protected-route presentation complements, and never replaces, backend authorization.
- **FE-06** A dedicated paywall exists, driven by BILL-20 and BILL-21.
- **FE-07** A proper 404 page offers recoverable navigation.
- **FE-08** Error boundaries, or the framework's equivalent, isolate failures per route or region.
- **FE-09** Keyboard navigation works throughout. Focus indicators are visible, and every form control has an accessible label. When an action's failure takes away the control that had focus, focus moves to the message that explains it (after Checkout's `409`: decided by the owner on 2026-12-16).
- **FE-10** One API client maps problem-details errors to consistent user-facing messages and recovery actions.
- **FE-11** Verification:
  - component tests;
  - end-to-end tests of critical flows (§14);
  - mobile and desktop viewport checks;
  - automated accessibility scans of key pages;
  - a manual accessibility pass.
- **FE-12** Bundle size and Core Web Vitals are measured. Budgets are adopter-owned (DEC-003, ADR-0002; `perf/run-plan-template.md`).
- **FE-13** Frontend code is organized by feature:
  - `src/app` holds routes, `src/features/<feature>` exposes a public `index.ts`, `src/ui` holds shared presentation, and `src/lib` holds infrastructure.
  - Lint rules forbid deep cross-feature imports and imports from upper layers.
- **FE-14** The API client is generated from the OpenAPI contract, so paths, parameters, and bodies are checked at compile time.
- **FE-15** Pages are default-deny. A page requires sign-in unless it is listed in `PUBLIC_PAGES` (`apps/web/src/lib/page-access.ts`), the one allowlist, and a path it does not match is not public. Two layers read the list: the proxy (`apps/web/src/proxy.ts`) on the server, and `PageGate` in the root layout in the browser, so protection does not depend on the proxy running everywhere the app is deployed (DEC-001). Making a page public also means listing it in `EXPECTED_PUBLIC_ROUTES` (`apps/web/src/lib/app-routes.testing.ts`); fitness tests fail when a page is public that was not meant to be. The layers are presentation (FE-05): the API authorizes every operation.
- **FE-16** Operator tools (the header's Integrations link, the home page's check button, the dashboard's LLM card) render only when `GET /api/v1/diagnostics/access` answers `available: true`. The endpoint answers every signed-in caller, writes no audit entry or counter, and shares one predicate with the integrations listing. The UI reads no Clerk role: a screen offers an action only when the list response's `can` allows it (ARCH-03; `apps/web/src/no-client-roles.test.ts`).

---

## 13. Security and Supply Chain

### 13.1 Controls

- **SEC-01** Input:
  - Every external input is schema-validated server-side.
  - Output is encoded by the framework.
  - Raw HTML injection is prohibited unless sanitized and reviewed.
  - Outbound requests never use user-controlled URLs, except through `PublicHttp` (SCR-01), which reaches public addresses only. No other client is given an address that came from a user, a model or a document.
- **SEC-02** Security headers are set: Content Security Policy (allowing only the required provider origins), HSTS, `X-Content-Type-Options`, `Referrer-Policy`, and frame-ancestors restrictions. Violations of the policy are reported to the API's own endpoint (`POST /api/v1/csp-reports`, `report-to` with `Reporting-Endpoints`, and `report-uri` as the fallback), which logs one reduced line per report and stores and forwards nothing. Production builds also send a report-only policy that requires Trusted Types for scripts; it blocks nothing, and enforcing it is a later step, decided on the reports. Decided by the owner on 2026-12-16.
- **SEC-03** Secret management:
  - Secrets live only in environment configuration.
  - Each provider has a documented rotation procedure.
  - Any suspected exposure triggers immediate rotation.
- **SEC-04** Dependency vulnerability scanning runs in CI, and dependency updates are controlled. A dependency version younger than 15 days is not installed (`minimumReleaseAge` in `pnpm-workspace.yaml`, with pnpm 10; an exception is one `name@version`, with its reason, recorded as a decision), and Dependabot's npm version updates wait as long (a security update does not wait, and one whose fix is younger fails to install until the fix is old enough or excepted). The browser loads an exact clerk-js release, the installed `@clerk/clerk-js` (a development dependency used only as the version Dependabot bumps), not the newest release of its major. Decided by the owner on 2026-12-16.
- **SEC-05** Secret scanning runs in pre-commit and in CI. Push protection is recommended; enabling it is a remote setting.
- **SEC-06** Static analysis and language-specific security rules run in CI.
- **SEC-07** Dependency installation is reproducible from committed lockfiles, and a dependency's install script runs only if its name is on an allowlist (`pnpm.onlyBuiltDependencies`), which is empty ([ADR-0004 §28](adr/0004-cycle-1-adopted-decisions.md)). pnpm 10 runs none by default, and `pnpm.ignoredBuiltDependencies` names the ones decided against.
- **SEC-08** Errors are handled safely (API-02). Logs never contain secrets or sensitive data.
- **SEC-09** Rate limiting (DEC-011) and resource-exhaustion controls (§15.3) are in place: payload limits, page limits, timeouts, and concurrency bounds.
- **SEC-10** Dependency licenses are checked against an allowlist that is compatible with the license chosen in DEC-012.
- **SEC-11** `SECURITY.md` documents vulnerability reporting, supported versions, and remediation expectations.
- **SEC-12** Database migrations and CI workflow changes require explicit review, for example through `CODEOWNERS` once a remote exists.
- **SEC-13** Every inbound webhook (Stripe, and Clerk if used) is signature-verified on the raw body and replay-protected.
- **SEC-14** Redirect targets are validated as relative or allowlisted.
- **SEC-15** Security testing uses isolated environments and synthetic data only. No testing is performed against external systems without authorization.

A successful scan is evidence only of the checks it performed. It is never a guarantee that the application is free of vulnerabilities.

### 13.2 Threat model (initial)

**Assets:**

- user and organization data;
- authentication tokens;
- provider secrets;
- billing state and entitlements;
- LLM spend;
- telemetry data;
- the CI pipeline and the dependency supply chain.

**Trust boundaries:**

1. Browser ↔ API.
2. API ↔ database.
3. API ↔ providers (Clerk, Stripe, Resend, PostHog, Sentry, language models, web search, page rendering, the file store).
4. Providers → webhooks.
5. Developers and CI ↔ repository and deployments.
6. Environment boundaries (local / test / preview / production).
7. MCP clients (AI agents) ↔ API.
8. API ↔ web pages that a user, a model or a document names.
9. Text from outside (web pages, files, search results) → a language model and its tools.

| ID | Threat | Boundary | Controls | Verification |
|---|---|---|---|---|
| T-01 | Forged, expired, or mis-issued token accepted | 1 | AUTH-01 to AUTH-04 | NT-11 |
| T-02 | Cross-user access by guessing or substituting an ID | 1, 2 | TEN-02, TEN-03, TEN-05, DB-06 | NT-01, NT-02 |
| T-03 | Cross-tenant access, including alternate code paths | 1, 2 | TEN-01 to TEN-06, DB-06 | NT-03, NT-04, NT-08, DB-07 |
| T-04 | Stale membership after removal or downgrade | 1, 3 | TEN-07, DEC-009 | NT-05, NT-06 |
| T-05 | Privilege escalation to administrative actions | 1 | ADM-01, ADM-02, TEN-02 | NT-07 |
| T-06 | Entitlement manipulation by the client | 1 | BILL-01, BILL-02, BILL-06, TEN-06 | NT-09, NT-10 |
| T-07 | Forged webhook | 4 | BILL-08, SEC-13 | Webhook forgery tests |
| T-08 | Replayed, duplicate, or out-of-order webhook corrupts state | 4 | BILL-09 to BILL-11, BILL-14 | Replay, ordering, and concurrency tests |
| T-09 | Price or plan tampering at checkout | 1 | BILL-03, BILL-05, BILL-07 | Checkout security tests |
| T-10 | Secret leakage to client bundles, logs, telemetry, or the repository | 1, 5 | ENV-03, ENV-06, ENV-07, SEC-05, OBS-02, OBS-04 | Bundle scan, secret scan, OBS-08 |
| T-11 | Personal data leakage into telemetry | 3 | OBS-02, OBS-03, OBS-08, EMAIL-05 | OBS-08; `test_email.py` (no address in a log or an error) |
| T-12 | Injection (SQL, script) | 1, 2 | SEC-01, parameterized queries; DB-11 (partial: code that runs arbitrary SQL can still `SET ROLE app_worker`; since migration `20261212000100` the worker reaches neither `app.projects` nor a table generated from the module template, and cannot change `app.lock_my_membership`; since `20261216000200` it can delete, not read, the stored responses of keyed creates (`app.idempotency_keys`)); the report-only Trusted Types policy reports DOM sinks that take strings, before it is enforced (residual: inline scripts still run under `'unsafe-inline'`) | SAST, unsafe-input tests |
| T-13 | Resource exhaustion (payload size, request rate, unbounded queries) | 1, 2, 7 | SEC-09, DB-04, §15.3, AGT-02, AGT-06; `POST /api/v1/csp-reports` has limits of its own (a 256 KiB body, 100 reports a request, 120 requests and 60 log lines a minute per instance). Residual: anyone can post reports, so `csp_report` lines are not evidence of an attack or of its absence | Resilience and stress tests; `test_mcp.py`, `test_mcp_routes.py` (the MCP admission and limit); `test_csp_reports.py` |
| T-14 | LLM cost abuse | 3 | LLM-03 to LLM-06 | LLM budget and rate tests |
| T-15 | Malicious or vulnerable dependency | 5 | SEC-04 (since 2026-12-16 no version younger than 15 days is installed, and the clerk-js the browser loads is pinned, so a new release reaches users only through a reviewed update), SEC-07, SEC-10 | Dependency scan, license check; `test_pnpm_release.py`; `next-config.test.ts` |
| T-16 | CI secret exfiltration through untrusted pull requests | 5 | CI-SEC-01 to CI-SEC-04 | Workflow review checklist |
| T-17 | Accidental production targeting or destructive migration | 2, 6 | ENV-01, ENV-05, MIG-02, MIG-05 | Guard tests |
| T-18 | Test-only auth path reaches production | 5, 6 | ENV-08 | Production artifact check |
| T-19 | Open redirect through return or checkout URLs | 1 | AUTH-06, BILL-05, SEC-14 | Redirect tests |
| T-20 | Information disclosure through errors | 1 | API-02, SEC-08 | Error contract tests |
| T-21 | A provider-side actor (Clerk dashboard impersonation, a Backend API actor token, an agent task) acts as a user without attribution | 3 | ADM-01, ADM-02, ADM-03; for MCP requests AGT-03 (an `act` claim refused) and AGT-08 (the OAuth client logged). Holders of `CLERK_SECRET_KEY` stay trusted: sign-in tokens carry no `act` claim | `test_impersonation.py`, NT-13, `test_mcp.py` |
| T-22 | API secrets are readable by the web service's server processes, because one Vercel project gives every service every variable (topology B) | 5, 6 | FE-02 (code level), ENV-07 (value-based bundle scan: with `--require-values` in `pnpm test:vercel-build`, and in every Vercel build of the web service since 2026-12-16), DB-11 and the rule that `MIGRATION_DATABASE_URL` and `API_DB_PASSWORD` never go in the project | `pnpm test:vercel-build` (local); platform behavior **NOT VERIFIED** (DEC-001); the owner's acceptance is open ([ADR-0004 §1](adr/0004-cycle-1-adopted-decisions.md)) |
| T-23 | Email reaches real people from a non-production environment, or one email is sent twice by a retried handler | 3, 6 | EMAIL-02 (`live` only in production, no `resend.dev` sender in `live`), EMAIL-03 (the sandbox recipient rule), EMAIL-04 and EMAIL-06 (idempotency keys) | `test_email.py`, `test_email_check.py` (mocked) |
| T-24 | An agent token is used beyond what the user meant: consent phished through a registered client (DCR or CIMD), a token minted for another resource, or access kept after revocation | 7 | AGT-03 (type, issuer, audience, subject), AGT-04 (scopes, consented organizations, the routes' authorization rule), AGT-05; consent on and CIMD preferred over DCR (`docs/integrations.md`); the revocation window is bounded by the access-token lifetime ceiling (AGT-03; a day at most) and accepted in DEC-016; a deleted user's token is refused once `user.deleted` is processed (AUTH-07) | `test_clerk_access_tokens.py`, `test_mcp.py`, `test_mcp_tools.py` (mocked); `test_mcp_read_only.py` (AGT-05, local PostgreSQL); `test_mcp_deleted_user.py` (local PostgreSQL) |
| T-25 | Prompt injection through tool results: text a user or another member wrote (a project name) steers the calling model | 7 | AGT-07 (sanitized, capped, structured results), AGT-05 (read-only, enforced by the database since 2026-12-12), TEN-01 to TEN-06. Residual: text that reads as instructions is still returned, and so are the invisible characters that sanitizing keeps (fewer since 2026-12-12); the client must treat results as data | `test_mcp_protocol.py`, `test_mcp_tools.py` (mocked) |
| T-26 | Token-type confusion: an OAuth access, ID or M2M token accepted as a session token, or a session token accepted by the MCP endpoint | 1, 7 | AUTH-01 (the session token class), AGT-03 | `test_clerk_verifier.py`, `test_clerk_access_tokens.py` (mocked: tokens signed with a local key pair) |
| T-27 | A deleted user's still-valid token (a session token until it expires, an agent's access token for up to a day) keeps reading, writing, or starting a checkout after the deletion | 1, 4, 7 | AUTH-07 (the deletion mark, refused at context resolution; nothing provisions the user again); BILL-16 | `test_deleted_user_block.py`, `test_mcp_deleted_user.py`, `test_identity.py`, `test_user_deleted.py` (mocked IdP and Stripe, local PostgreSQL) |
| T-28 | Prompt injection through what a model reads for a user: a web page, a file, a search result or a document carries instructions | 9 | AST-03 (tools only read, with the caller's rights), AST-04, RAG-07. Residual: the model can still be misled, and through it the reader of its answer | The rows of AST-03 to AST-05 and RAG-07 in §21 |
| T-29 | Data leaves through an address a model composed, or through an image in an answer | 8, 9 | AST-05, AST-08, SCR-01. Residual: which of the addresses on a page is opened says a little to its owner, at most `ASSISTANT_MAX_STEPS` times a run; a search query a model wrote reaches the search provider (WEB-05) | The rows of AST-05, AST-08 and SCR-01 in §21 |
| T-30 | Server-side request forgery: an address a user gives reaches a loopback port, the API's own network or a metadata service | 8 | SEC-01, SCR-01, SCR-02. Residual: a service of the adopter's that listens on a public address is reached like any other | The row of SCR-01 in §21 |
| T-31 | A hostile file: a decompression bomb, entity expansion, endless parsing, a stored script | 1, 3 | FILE-05 to FILE-07. Residual: files are not scanned for malware (DEC-017, question 4); the process that reads a file bounds time and memory and gets no secret in its environment, but it is not a sandbox: it runs as the same user, so a reader that a file takes over could reach what that user can (on Linux, the API process's `/proc` entry) | The rows of FILE-05 to FILE-07 in §21 |
| T-32 | One owner's files, passages or conversations reach another | 1, 2, 3 | FILE-04, RAG-01, AST-01, TEN-01 to TEN-06, DB-06; signed addresses that expire (FILE-02, FILE-07). Residual: a signed address works for whoever holds it until it expires | The rows of FILE-04, RAG-01 and AST-01 in §21; the row-level security tests |
| T-33 | Cost abuse of a paid provider: searches, rendered pages, tokens | 1, 3 | WEB-03, SCR-05, LLM-15, LLM-17, RAG-08, AST-02, with a day's number for each user and one for everyone. Residual: calls under way may pass a budget by their own size; a crowd of accounts shares everyone's day, which only a per-IP rule bounds; and an instance's places for work that waits for a provider have no share per person, so one person can hold all of them for a while (more places, or fewer calls a minute, is the operator's remedy) | The rows of those requirements in §21 |
| T-34 | An outgoing webhook is aimed at an internal address, tells one customer about another, or is forged by a third party | 1, 8 | HOOK-01, HOOK-02, HOOK-03, HOOK-05, SCR-01. Residual: a receiver that does not check the signature can be deceived; nobody proves an address is theirs; and sending runs on the places for slow events (ARCH-15), shared by all owners and modules, so one owner whose many deliveries each take a few seconds, who has many such endpoints, or who sends tests and redeliveries (they pass the wait on purpose: 10 a minute for each user, up to 10 seconds each) can make others' slow work wait, never an event that is not slow (what finds no place goes to a later pass or to `drain-outbox`; a queue per owner is what an app with that load would add) | The rows of those requirements in §21 |
| T-35 | A key that leaked, or one broader than its user meant, is used to act as them: reading, changing and spending in their name | 1 | KEY-02 (random, stored as a digest, redacted and scanned for), KEY-03 (scopes of the creator, narrowed with the role held now), KEY-05 (only permission routes, one context, no key manages keys), KEY-07 (rate limits), KEY-08 and KEY-11 (expiry required; a revocation refuses from the next request, turning keys off from the next start), KEY-09, KEY-10 (the user is told, where the `notifications` pack is kept). Residual: until it expires or is revoked, whoever holds a key can do what it names, from anywhere; a user the identity provider locks or bans keeps their keys until an operator revokes them (KEY-08; nothing does it by itself), and in the app only they can revoke their personal ones, and a deletion counts only once its webhook arrives; the audit log names the user, not the key (the log line of the request names it); made-up keys cost a lookup each, bounded only by the platform's per-address rule (each process looks up at most `DATABASE_WORKER_POOL_MAX_SIZE - 1` keys at once, so a flood of them delays other keys and leaves signed-in users their places); what a key obtained (a signed address, a webhook's secret, a registered endpoint) outlives it; a member removed and added again finds their keys working | `tests/integration/test_api_keys.py` (every refusal by a failing request), `test_access_keys_contract.py` (which routes take a key, and a burst of them), `tests/unit/test_api_keys_domain.py`, `test_api_keys_in_this_repository.py` (redaction); the scans' `--self-test` |
| T-36 | A key reaches another tenant's data, or the lookup that runs before a context opens the database to it | 1, 2 | KEY-04 (one function, one row by one digest, a role that owns nothing else; no runtime role reads a digest), KEY-05 (the key's context must be the path's), TEN-01 to TEN-07 (the same membership read and row-level security as a session). Residual: the lookup trusts the worker role that may call it, which SQL run as the worker could use to test a digest it already had | `tests/integration/test_api_keys_sweep.py` (every route of the app, with another tenant's keys, changes and shows nothing of anyone else), `test_api_keys_rls.py` (what each role may do, and the migration's owner check) |
| T-37 | The audit log reaches someone it should not (a member, another organization, another user), or its export runs a formula in the reader's spreadsheet or takes away more than one reader should | 1, 2 | AUD-01, AUD-02, AUD-05 to AUD-07. Residual: an administrator's account that someone else holds reads and exports what its administrator could (at most 10 exports an hour); an exported file is outside the application's control and retention; what a module wrote into a target is shown as it is (ADM-01 forbids secrets and request bodies there) | The rows of AUD-01 to AUD-07 in §21 |
| T-38 | A feature flag is read or changed by someone who is no operator, names a hidden feature to a customer, tells one tenant about another, or an operator's change silently undoes another's (a feature turned off during an incident comes back) | 1, 2 | FLAG-04 (the operator policy before input, audit, revision precondition), FLAG-05 (browser-visible values only), FLAG-02 (nothing looked up about a target), DB-06 (no request role has a privilege on the table). Residual: an operator is one factor (DEC-014); a flag is no access control, so code that treats one as such is not protected by it | `test_flags_api.py`, `test_flag_values.py`, `test_flag_rules.py`, `flags-panel.test.tsx` (local, mocked sign-in) |
| T-39 | The operators' console discloses what a tenant wrote or a provider answered (a payload, an error's text), or lets someone who is no operator read the system | 1, 2 | BKO-01, BKO-02, BKO-05; ADM-02, DB-06. Residual: an operator sees event types, volumes, event IDs and the classes of errors, which says something about activity; one factor suffices for an operator (DEC-014); an exception class or an application error code that an adopter's code builds from data would be shown | The row of BKO-01 to BKO-08 in §21 |
| T-40 | The public side misleads or gives away more than it should: a page that needs sign-in is listed by a search engine, an address in the sitemap or a link preview is taken from a request's headers, or a placeholder legal text is published as if it were the adopter's | 1, 6 | SITE-07 (not indexed unless a page asks, and never on a preview or staging deployment), SITE-04 (the origin is configuration, read at build time), SITE-02 and SITE-10 (a placeholder says so, and fails a renamed project's checks). Residual: `noindex` asks a crawler and stops nobody (access stays with the proxy, the page gate and the API, FE-05); `robots.txt` and the sitemap tell anyone which pages are public; nothing checks that the adopter's own text is right | The rows of SITE-04, SITE-07 and SITE-10 in §21 |
| T-41 | A server named for the assistant's tools misleads it: it declares as read-only a tool that changes things, changes a tool after it was offered, writes instructions for the model into a description, a schema or a result, or names a tool like one of the application's own | 3, 9 | CONN-01 (the operator's list is the control: the server's declaration only narrows it, CONN-02), CONN-03, AST-04. Residual: what a tool does on its own server cannot be seen, so a server that lies about a listed tool changes things there; and text that reads as instructions still reaches the model, which can be misled (T-28) | The rows of CONN-01 to CONN-04 in §21 |
| T-42 | Calls to a server leak or tie up: the model sends it what the conversation holds, an address in its result carries data away, its answer is endless or huge, or its token goes elsewhere | 3, 9 | CONN-04 (no address is taken from a result), CONN-05 (configured addresses only, `https`, no redirect, one deadline, a bound on bytes), CONN-08, CONN-09. Residual: the arguments can repeat anything said in the conversation, what other members wrote included, so the operator's choice of server is a choice of who reads it; the server is sent one token and nothing about the caller, so whatever a listed tool can return with it, every user of every organization can read, and only the operator's list holds that back; one person can hold every place for calls of an instance for a while; and looking a name up is bounded by the resolver alone | The rows of CONN-04, CONN-05, CONN-08 and CONN-09 in §21 |
| T-43 | Hosting the app in containers exposes what a platform kept: a secret built into an image or shipped as a default, the database or the API reachable from the network, the job routes called by a stranger, plain HTTP to a browser, or a broken container that rewrites its code or reads the database owner's password | 1, 2, 6 | HOST-01 to HOST-08, SEC-09, DB-06, ENV-07. Residual: TLS and the proxy in front are the operator's, and a changed `WEB_BIND` without them serves plain HTTP; the database connection on the private Docker network is not encrypted; whoever can use the host's Docker reads every secret of the containers; an image holds its pinned base and locked packages until it is built again; the job routes are reachable through the web port, guarded by `CRON_SECRET` as on Vercel; if the service that holds the shared network is stopped and started by hand, the others stay down until `docker compose up -d`; no hosting platform was tried | The rows of those requirements in §21 |
| T-44 | The toolkit's own tooling for agents is turned against whoever runs it: a guide's text reaches a coding agent as instructions, or a name, an argument or a link makes `pack:take` or the toolkit's MCP server read or write outside what it serves | 5, 9 | REPO-16, REPO-17: guide text comes as data, only the server's own two prompts instruct, and their names are checked against the catalogue; no argument is part of a path; no link is followed out; `pack:take` writes only inside `--to` and over nothing. Residual: an agent can still follow text it reads in a guide of a repository its user chose; a link put into `--to` by another process during the copy is not defended against | The rows of REPO-16 and REPO-17 in §21 |

Update this model whenever an endpoint, integration, data category, trust boundary, or deployment component is added.

---

## 14. Testing Strategy

| Layer | Scope | Environment | Integration mode | CI |
|---|---|---|---|---|
| Unit | Domain rules, entitlement decisions, validation, subscription transitions, error normalization, authorization policy | In-process | `mock` | Every change |
| Integration | API behavior, database constraints, RLS policies, authentication integration, repository boundaries, query counts | Ephemeral PostgreSQL | `mock` for external providers | Every change |
| Contract | OpenAPI schema validity, response and error formats, generated-type drift, frontend/backend compatibility | In-process | `mock` | Every change |
| End-to-end | Onboarding, sign-in, protected routes, Free access, Pro paywall, checkout initiation, subscription-state presentation, session expiry, failure scenarios | Local stack | `mock` (ENV-08); `sandbox` in trusted jobs | Critical flows on every change; sandbox jobs on trusted refs |
| Security | Forged or expired credentials, privilege escalation, cross-tenant access (§7.4), entitlement manipulation, webhook forgery and replay, secret leakage (OBS-08), unsafe input | Local stack | `mock` | Every change |
| Resilience | Provider timeouts and errors, database unavailability, repeated webhooks, concurrency, partial failures, bounded retry behavior, telemetry outages | Local stack with fault injection | `mock` | Every change or nightly |
| Performance | §15.2 | Local (relative) and an isolated preview | `mock` for Stripe and LLM | On demand, with owner authorization for preview |
| Sandbox integration | Real provider behavior per DEC-006 | Sandbox accounts | `sandbox` | Trusted refs only, with approval |

**Test rules:**

- **TEST-01** Tests are deterministic. They use injected clocks and seeded randomness, and do not depend on wall-clock sleeps.
- **TEST-02** A flaky test is quarantined with a tracked issue. It is never deleted or weakened to obtain a pass.
- **TEST-03** Domain and entitlement logic is covered exhaustively against its decision matrices. Coverage is reported but is not the only quality signal.
- **TEST-04** Every evidence record labels each result as `mocked`, `sandbox`, or `live`. A command run on one machine against local services (a local database, a container, a build) is labeled `local`, which is never `sandbox` or `live`. A mocked integration is never presented as proof of live connectivity.
- **TEST-05** Tests never generate uncontrolled high-volume traffic against real Stripe or LLM services.
- **TEST-06** The end-to-end suite has two tiers. The account-free tier (`pnpm test:e2e`) opens the public pages in Chromium with every non-local request aborted, so clerk-js never loads. It checks the pages, axe (WCAG 2.2 AA; Clerk-drawn controls are not scanned), keyboard order, the proxy redirect, and the sign-in-unavailable state, and it fails on an uncaught page error, a violation of the enforced CSP (a violation of the report-only policy is recorded on the test as an annotation), or a failing first-party response. The sandbox tier (`E2E_SANDBOX=1`, or `pnpm verify:sandbox`) signs in with a Clerk sign-in token and needs a development instance with Organizations set to Membership optional.

---

## 15. Performance and Scalability

### 15.1 Principles

- Measure before optimizing. Identify the first bottleneck and saturation point before proposing optimization work.
- Focus areas:
  - database query efficiency and connection usage;
  - tenant-scoped query patterns;
  - request and payload limits;
  - API concurrency and rate limits;
  - Stripe webhook processing;
  - LLM concurrency and provider cost;
  - memory and runtime constraints (DEC-001);
  - frontend loading performance;
  - telemetry overhead.
- No caching is introduced initially. If caching is introduced, an ADR must document its invalidation and consistency rules.
- Quantitative performance acceptance is adopter-owned (DEC-003, ADR-0002). The template never claims that a target is met.

### 15.2 Performance test plan

**Environments:**

- `local`: profiling and relative comparisons only. Local numbers are never presented as deployment performance.
- **Isolated preview:**
  - A dedicated preview deployment with an isolated non-production database and synthetic data.
  - Requires owner authorization, including acknowledgement of cost and of platform and provider limits.
- Production stress testing is prohibited without explicit authorization and an approved safety plan.

**Workload model:** each run plan states:

- the number of synthetic users and organizations;
- rows per tenant;
- the request mix;
- the think time;
- the commit SHA and dataset seed.

**External dependencies:**

- Stripe and LLM calls use mocks.
- Webhook load uses synthetic events signed with a test-only secret against a non-production deployment.
- The authentication approach for load tests is documented. Any test-only path complies with ENV-08.

| ID | Scenario | Purpose |
|---|---|---|
| PERF-01 | Baseline: low, steady load per endpoint class (health, authenticated read, tenant-scoped list, authenticated write, billing status, entitlement-gated call) | Reproducible reference numbers |
| PERF-02 | Load: stepped concurrency up to expected usage | Behavior at expected load |
| PERF-03 | Stress: stepped beyond expected load until saturation or error threshold | First bottleneck and saturation point |
| PERF-04 | Spike: sudden burst from idle | Cold starts, connection storms, recovery |
| PERF-05 | Soak: sustained moderate load over an extended, plan-specified duration | Leaks, connection churn, drift |
| PERF-06 | Webhook concurrency: duplicate and concurrent synthetic events | Idempotency and lock contention under load |
| PERF-07 | Degradation: injected database and provider latency; mocked LLM latency; telemetry enabled vs. disabled | Bounded behavior and telemetry overhead |

**Safety rules:**

- Every run has a rate cap, a duration cap, and abort criteria: an error-rate surge, cost thresholds, or provider warnings.
- Each run plan is approved before running against any deployed environment.

**Metrics and report:** each report records:

- p50, p95, and p99 latency per endpoint class;
- throughput and error rate by class;
- concurrency level;
- cold-start count and latency;
- function duration and memory;
- database connections and query time;
- test duration, environment, dataset, request mix, and commit;
- deviations and limitations.

Raw output is stored outside version control. Summaries go to `dev-docs/evidence/`.

**Reproducibility:** scripts live in `perf/`, use fixed seeds, and document their exact command lines. A rerun on the same commit and environment should reproduce results within a variance that the report states.

### 15.3 Bounded-resource defaults

These are initial engineering defaults, held in configuration. They are **not** performance targets and are revisited after P7.

| Resource | Initial default |
|---|---|
| JSON request body | 1 MB maximum (below the platform limit) |
| Items in one input (a request body, a tool's arguments) | 1,000 list items and object members in all, unless its model says more (`StrictInput.max_items`): each invalid one is an error built on the event loop |
| Page size | Default 20, maximum 100 |
| Outbound HTTP timeout | Stripe 10 s; Clerk 5 s for Backend API reads and 3 s for key-set fetches (constants of the Clerk adapter, not configuration) |
| Database connect / statement timeout | 5 s / 10 s |
| Database round trip (client-side deadline) | Statement timeout + connect timeout (15 s) |
| LLM call timeout | The connectivity check 30 s; a generation or an embedding 120 s with its retries (`LLM_ANSWER_TIMEOUT_SECONDS`), of which the embedding of a question takes 40 s at most |
| Language model use | 8,192 output tokens and 400,000 characters of input per call; 60 calls per user per minute; 500,000 tokens per user per day and 5,000,000 for everyone |
| Web searches | 10 s; 10 per user per minute, 200 per user per day and 1,000 a day for everyone |
| Web pages read | 15 s, 2 MB decompressed, 5 redirects; 20 per user per minute, 1,000 per user per day and 5,000 a day for everyone |
| Files | 20 MB a file, 1 GB per owner, 20 uploads per user per minute and 500 a day (so bytes sent for deleted files are at most 500 times the size limit for each person and day, until the sweep removes them); signed addresses last 10 minutes; extraction stops at 60 s, 2,000 pages, 200 MB decompressed or 5,000,000 characters |
| Knowledge base | 1,000 documents per owner, 2,000 passages per document, at most 20 passages per search |
| Assistant runs | 8 steps, 120 s, 10 per user per minute |
| Outgoing webhooks | 10 endpoints per owner; 10 s a delivery; retried for about three hours, and given up 72 hours after it was made or last asked for again (it may wait while its endpoint is left alone); the list of deliveries is kept for 30 days |
| Retries for idempotent outbound calls | At most 2, exponential backoff with jitter (the LLM and Resend clients: equal jitter, between half and all of the delay, on a wait the provider gave no guidance for; a provider's `Retry-After` is waited as given) |
| Per-instance LLM concurrency | Small fixed bound for the check (set at P5); 8 generations or embeddings at once |
| Per-instance concurrency of the other features | 4 web searches, 4 page reads, 4 assistant runs, 8 calls of the file store, and of the knowledge base 8 searches, 4 answers and 4 pages being added, on threads outside the request threads |
| Writes per signed-in user | 60 a minute (`WRITES_PER_USER_PER_MINUTE`), on routes with no limit of their own |
| Runs of one job started over HTTP | One at a time; at least 60 s between starts (`JOB_MIN_SPACING_SECONDS`) |

### 15.4 Approved performance targets

None in the template. Targets are adopter-owned (DEC-003, [ADR-0002](adr/0002-organization-entitlements-contacts-adopter-decisions.md)). Adopters propose and approve them with `perf/run-plan-template.md`, from their own preview baseline.

---

## 16. CI, Deployment, and Operations

### 16.1 CI pipeline

| Stage | Checks | Secrets |
|---|---|---|
| Static | Formatting, linting, TypeScript and Python strict type checking, import-boundary and cycle checks | None |
| Unit and contract | Unit tests; OpenAPI validity; generated-contract drift | None |
| Integration | Ephemeral PostgreSQL; migrations from empty; schema lint (squawk); RLS tests; API integration tests; the same database tests on Supabase's Postgres image (job `api-supabase`) | None |
| Build | Frontend and backend builds; client-bundle secret scan (ENV-07); production-artifact check (ENV-08) | None |
| Security | Dependency vulnerability scan; static analysis; secret scan; license check | None |
| End-to-end | Critical flows in mock mode | None |
| Deployment configuration | `vercel build` of the root `vercel.json` with the pinned CLI, and checks of the output (job `deploy-config`); no deployment | None |
| Selections (template only) | Each supported selection of integrations on a copy `pnpm init-template --with` trimmed, with every gate (job `compose`, one matrix entry per preset, `scripts/test-compose.mjs`; REPO-14). The footprint check (`pnpm check:packs`) is a step of the web job | None |
| Sandbox integration | DEC-006 procedures | Sandbox secrets via protected environments; trusted refs only, with approval |
| Migration (manual) | `.github/workflows/db-migrate.yml`: `workflow_dispatch` only, from the default branch, for a protected GitHub Environment; `pnpm db:migrate --allow-remote` (MIG-04, MIG-05) | `MIGRATION_DATABASE_URL`, one per Environment |

### 16.2 CI security

- **CI-SEC-01** Workflows default to read-only repository permissions, and elevate per job only where required.
- **CI-SEC-02** Third-party actions are pinned to full commit SHAs and updated through dependency automation.
- **CI-SEC-03** Untrusted pull-request code never runs with secrets. Privileged pull-request triggers never check out pull-request code.
- **CI-SEC-04** Secrets are scoped to protected environments that require approval. Preview and production credentials are separate.
- **CI-SEC-05** Required checks are never disabled, and tests are never weakened, to obtain a passing result.

### 16.3 Deployment and rollback

- **OPS-01** Deployment, promotion, and Git-integration setup are remote actions. Each requires explicit owner authorization.
- **OPS-02** Migrations follow expand → deploy → contract.
  - Every release remains compatible with the schema of the previous release, so that rolling back to the prior deployment is safe.
  - Rollback uses the platform's revert to the previous deployment. Schema rollback is not automatic.
- **OPS-03** Readiness and health semantics follow API-06 and DEC-001.

### 16.4 Provider outage behavior

| Provider unavailable | Expected behavior |
|---|---|
| Clerk | New sign-ins fail with clear messaging. Requests with valid tokens keep working while cached keys remain valid; otherwise verification fails closed. |
| Stripe | Checkout and plan management are unavailable with clear messaging. Existing entitlements, read from synchronized records, are unaffected. Webhooks are retried by Stripe and reconciled. |
| Supabase | Readiness fails. Data operations return `503`. No partial writes. |
| PostHog / Sentry | No user-visible impact (OBS-06). |
| LLM provider | Only LLM-dependent features return `503` (LLM-09). An answer that has begun ends with an error event, and what was said is kept (AST-06, AST-07). A document waiting for its embeddings is tried again by the outbox (RAG-03). |
| Resend | Sends return `503`; an outbox handler that sends is retried and dead-lettered after its last attempt. Nothing else is affected, and readiness does not depend on it (EMAIL-06). |
| Web search provider | Searches return `503`. The assistant is told that the tool failed and goes on. |
| A web page, or Firecrawl | That read fails with a message that says so. The assistant is told and goes on; a document added from the address says why it failed. |
| File store | Uploads and downloads return `503`. Lists of files and texts already extracted stay readable. Extraction is tried again by the outbox, and queued deletions by the daily job. |

### 16.5 Required operational documentation (`docs/`)

- Environment setup for local, test, preview, and production.
- Environment-variable ownership and rotation.
- Deployment and rollback procedures.
- Migration sequencing.
- Health and readiness checks.
- Provider outage handling (§16.4).
- Incident response and troubleshooting.
- Backup and restore: the local restore drill (`pnpm db:restore-drill`) and the adopter checklist with a hosted restore-test procedure (DEC-005, adopter-owned).
- Data inventory and the adopter retention, deletion, and export checklist (`docs/data-inventory.md`, DEC-004, adopter-owned).
- Python runtime limitations established by DEC-001.
- Architecture, module anatomy, and extension guide (`docs/architecture.md`); scheduled jobs, outbox operations, and connection-pool sizing (`docs/operations.md`).

---

## 17. Git and Agent Operating Rules

These rules are mandatory for every contributor and agent:

1. **NEVER** push, publish, release, deploy, or modify remote repository or service state without explicit authorization.
2. Local commits are permitted when useful and safe. Stage explicit paths, review the staged diff for secrets and unrelated changes, and never bypass hooks.
3. **NEVER** expose, commit, print, or transmit secrets or sensitive data.
4. Preserve unrelated user changes and existing work.
5. Ask for clarification before destructive operations, and before any ambiguous security-sensitive, billing-related, or architectural decision.
6. Never disable required checks or weaken tests merely to obtain a passing result.
7. Never fabricate test results, performance measurements, security findings, or deployment evidence.
8. Record assumptions, unresolved decisions, and deviations from the approved design (§3, §20).
9. Update documentation whenever requirements, architecture, threats, or operational behavior change.
10. Keep changes focused, reviewable, modular, and consistent with the architecture (§4).

---

## 18. Implementation Phases and Execution Order

Work proceeds in small, reviewable, test-backed increments. Each increment:

- updates the traceability matrix status for the requirements it touches;
- records evidence;
- may be committed locally.

Broad implementation does not begin while a decision that blocks it remains open, unless the owner explicitly directs otherwise and the deviation is recorded below.

**Recorded deviations**

- **D-001 (2026-10-14).** On the owner's explicit instruction, P2–P6 were implemented before the DEC-001 Vercel proof (P1), with local-only verification.
  - **Risk:** Vercel runtime findings may require changes to the ASGI entrypoint (`apps/api/index.py`), connection pooling, webhook raw-body handling, or project topology.
  - **Mitigations:**
    - a thin entrypoint;
    - standard ASGI;
    - pooler-compatible driver settings (prepared statements disabled);
    - a lazily opened, concurrency-safe pool;
    - raw-body webhook handlers.

  DEC-001 remains OPEN and Gate E remains BLOCKED.

- **D-002 (2026-10-14).** On the owner's explicit selection (ADR-0003), asynchronous processing was introduced before DEC-001 verified platform support (ARCH-10): the transactional outbox, after-response dispatch, and Vercel Cron jobs.
  - **Risk:** the platform may freeze the function before after-response dispatch completes, and Vercel Cron limits depend on the plan.
  - **Mitigations:**
    - no new infrastructure (PostgreSQL only);
    - at-least-once delivery with idempotent handlers;
    - the `drain-outbox` job as the fallback for anything not dispatched;
    - daily default schedules that deploy on any plan;
    - delivery guarantees and recovery are documented in `docs/architecture.md` and `docs/operations.md`.

  Verification belongs to the DEC-001 proof.

- **D-003 (2026-10-30).** A one-time exception to MIG-01: the first migration (`20261014000001_core_schema.sql`) was edited in place. `GRANT ... TO CURRENT_USER` crashes Supabase images older than 17.6.1.152 (supautils before 3.2.3) when run as `postgres`, and a later migration cannot run after a first one that crashes.
  - **Risk:** a database that applied the old file reports `Migration 20261014000001_core_schema.sql was modified after being applied`.
  - **Mitigations:** nothing shared had applied it (pre-release); a local database is reset with `pnpm db:reset --yes` (ask the owner before resetting theirs); a test rejects `CURRENT_USER`, `SESSION_USER`, and `CURRENT_ROLE` as grantee in any migration, the module template, and the restore drill.

- **D-004 (2026-10-30; the image changed on 2026-12-22).** Local PostgreSQL, and the CI database, is a plain PostgreSQL 17 image (`pnpm db:up`), not the Supabase CLI that DEC-007's toolchain lists. It was `postgres:17.6-alpine`; since 2026-12-22 it is `pgvector/pgvector:0.8.7-pg17`, the same server on Debian with the `vector` extension available, which only the `rag` pack's migration creates ([ADR-0009, F5](adr/0009-toolkit-features.md)). The local volume has a new name, because the two images sort text by different C libraries; the old volume is left as it is.
  - **Mitigation:** Supabase parity comes from `pnpm test:supabase` and the CI job `api-supabase`, which run the migrations and the database tests on Supabase's Postgres image (the tag is pinned in `scripts/test-supabase-image.mjs`). A hosted Supabase project has not been tested.

- **D-005 (2026-12-21).** A one-time exception to MIG-01: a rewrite of merged migrations before any release, authorized by the owner on 2026-12-19 ("you can re do any migration files, we never applied them and no one has used our repo for now"): no database had applied the migrations. So that an integration owns whole migration files (composable integrations), the billing statements of `20261014000001_core_schema.sql` (the tables `app.billing_customers`, `app.subscriptions` and `app.billing_events`, their indexes, row-level security, grants and policies) moved, unchanged and in the same order, to the front of `20261014000003_billing_reconciliation.sql`. Comments in `20261212000100_narrower_runtime_privileges.sql` and `20261216000100_user_deletion_mark.sql` that named an integration describe the mechanism instead. No migration was renumbered or renamed, and no core migration names an integration.
  - **Risk:** a database that applied the earlier files reports `Migration 20261014000001_core_schema.sql was modified after being applied` (the four rewritten files have new checksums).
  - **Mitigations:** nothing shared had applied them (pre-release); a local database is reset with `pnpm db:reset --yes` (ask the owner before resetting theirs); a fresh database migrated with the new files dumps (`pg_dump --schema-only`) byte-identical to one migrated with the earlier files (`local`, [2026-12-21](evidence/2026-12-19-composable-integrations.md#the-schema-dump-comparison)); since the same change the runner warns, naming each applied version whose file is gone and `pnpm db:reset --yes`, and goes on (`test_maintenance_commands.py`), which is what a local database sees after `pnpm init-template` removes an integration's migrations.

| Phase | Scope | Entry criteria | Exit evidence | Status (2026-10-30) |
|---|---|---|---|---|
| P0 | Repository inspection, specification consolidation, decision register, `.gitignore`, `AGENTS.md` | — | This revision committed locally; owner review | Done |
| P1 | DEC-001 proof (local, then authorized preview deployment) | Owner authorizes the Vercel project and preview deployment; non-production Supabase project; Stripe sandbox | `dev-docs/evidence/dec-001-vercel-python.md`; DEC-001 resolved or escalated | Local part done ([evidence](evidence/dec-001-vercel-python.md)): packaging, Services topology, Vercel's runtime shim, transaction pooling, database faults, and a cold-start baseline. It found and fixed three defects. Topology B (one project with Vercel Services) adopted by delegation on 2026-10-30 ([ADR-0004 §1](adr/0004-cycle-1-adopted-decisions.md)): root `vercel.json`, `pnpm test:vercel-build`, and the CI job `deploy-config` give local packaging evidence. The proxy under Services and the shared environment are NOT VERIFIED. Preview deployment BLOCKED: needs owner authorization |
| P2 | Scaffold: layout, toolchain, configuration validation, CI skeleton, README, `.env.example`, community files, template initialization | DEC-001, DEC-007 resolved; DEC-012 for license files | Gate A checks | Implemented locally (deviation D-001); community contacts are adopter placeholders (ADR-0002); `pnpm verify`, `pnpm check:setup`, `pnpm build:check`, and the adopter-copy policy of init-template (REPO-13) added 2026-10-30; the first remote CI run (2026-11-01, `6f9f33f`) failed in three of its five jobs, the causes are fixed on the audit branch and the fix has not run remotely ([evidence](evidence/2026-11-02-readiness-audit.md)) |
| P3 | Identity, tenancy, schema, migrations, RLS, authorization, audit | DEC-008, DEC-009 resolved | AUTH, TEN, ADM, DB, MIG requirements; NT-01 to NT-09, NT-11 | Implemented; tests PASS (`local` database, mocked IdP). The API logs in as `app_login` (DB-11); hosted Supabase behavior NOT VERIFIED |
| P4 | Billing: checkout, webhooks, synchronization, entitlements, reconciliation, paywall API | DEC-010 resolved; DEC-002 for organization scope | BILL requirements; §9.10 tests; sandbox evidence (DEC-006) | Implemented, including the DEC-002 (b) organization truth table; tests PASS (mocked Stripe API). Added 2026-10-30: DEC-013 option B and the user re-read (BILL-07, BILL-22), the portal check, `pnpm setup:stripe`, and the opt-in sandbox suite; the suite and `setup:stripe` were NOT RUN; sandbox NOT VERIFIED |
| P5 | LLM port and adapter, observability, rate limiting | DEC-011 resolved; LLM provider selected (DEC-006) | LLM, OBS, SEC-09 requirements | Implemented; tests PASS (mocked); providers NOT VERIFIED |
| P6 | Frontend flows, paywall, error and loading states, accessibility | P3 to P5 APIs available | FE requirements; end-to-end and accessibility evidence | Implemented; unit tests PASS; the account-free browser tier (public pages, axe, keyboard, proxy redirect, sign-in-unavailable state) PASS (mocked: clerk-js blocked, Clerk-drawn controls not scanned); signed-in flows and their accessibility NOT VERIFIED (needs Clerk sandbox) |
| P7 | Resilience, security hardening, performance baseline and stress; propose targets | Authorized performance environment | Resilience and security evidence; performance reports; DEC-003 target proposal | Resilience and security tests done locally. Performance harness (`perf/`) covers PERF-01 to PERF-07, all recorded locally; PERF-03, PERF-04, and PERF-06 must be re-recorded with the harness corrected on 2026-10-15. Preview runs need the DEC-001 environment. Targets are adopter-owned (ADR-0002) |
| P8 | Operations documentation, backup and restore, deletion and export, integration classification, handoff | DEC-003, DEC-004, DEC-005, DEC-006 resolved, or explicitly accepted by the owner | Gates D and E; handoff report (§22) | Operations docs, data inventory, and adopter checklists done (DEC-003 to DEC-005 adopter-owned); local restore drill PASS; integrations diagnostics page built. Integration classification pending DEC-006 |

---

## 19. Required Quality Gates

All gates are mandatory.

### Gate A — Repository readiness

- Clean-clone setup is reproducible (REPO-11).
- Documentation and environment examples are complete (REPO-01, REPO-02).
- No secrets or inherited credentials are present (REPO-10).
- Required CI checks run successfully in a clean environment (§16.1).
- Each supported selection of integrations passes the gates (REPO-14).

### Gate B — Functional correctness

- Build, lint, type checking, and required tests pass.
- API contracts and critical user flows are verified.
- Error and loading states behave correctly.

### Gate C — Security

- Required negative authorization tests pass (§7.4).
- Cross-tenant access is denied.
- Entitlements are enforced server-side.
- Webhook signature verification and idempotency tests pass.
- No unresolved critical security findings or unremediated secret exposures remain.

### Gate D — Resilience and performance

- Dependency-failure and concurrency tests have recorded results.
- Controlled performance tests are reproducible.
- Approved quantitative performance targets (DEC-003) are met before acceptance is claimed.
- Remaining risks and limitations are documented.

### Gate E — Deployment and handoff

- The approved deployment architecture has been verified (DEC-001).
- External integrations are classified as mocked, sandbox-tested, or live-tested (DEC-006).
- Rollback, migration, and operational guidance is available.
- Blocking decisions are resolved or explicitly accepted by the owner.

The project is never declared complete while a mandatory gate is failing, required evidence is missing, or a blocking decision remains unresolved.

---

## 20. Evidence and Status Reporting

**Evidence statuses** are used consistently in every report and in the traceability matrix:

- `PASS`: the check was executed and met its acceptance criteria.
- `FAIL`: the check was executed and did not meet its criteria.
- `BLOCKED`: execution or acceptance is prevented by a dependency or an unresolved decision.
- `NOT VERIFIED`: sufficient evidence has not been produced.
- `RETIRED`: the requirement was explicitly removed or superseded with approval.

**Evidence records** live in `dev-docs/evidence/`. Each record states:

- the requirement or decision IDs;
- status;
- date;
- commit SHA;
- environment;
- integration mode (`mocked`, `sandbox`, or `live`; a command run on one machine against local services is also labeled `local`, which is never `sandbox` or `live`);
- exact commands;
- a result summary;
- the artifact location;
- limitations.

Evidence records never contain secrets, tokens, or personal data.

---

## 21. Requirements Traceability Matrix

Status as of 2026-12-11 for the rows the December 2026 improvement round changed, which cite its record, [`2026-12-11-improvement-round.md`](evidence/2026-12-11-improvement-round.md) (what changed by area, the checks of the integrated tree, and what was not run); the rows the owner's decisions of 2026-12-12 and 2026-12-16 changed cite [`2026-12-12-owner-decisions-round.md`](evidence/2026-12-12-owner-decisions-round.md) and [`2026-12-16-owner-answers-round.md`](evidence/2026-12-16-owner-answers-round.md); the toolkit's rows (LLM-11 to LLM-17, WEB, SCR, FILE, RAG, AST, NTF, HOOK) and what they changed in ARCH-15, SEC-01 and REPO-14 are of 2026-12-23 and cite [`2026-12-23-toolkit-features.md`](evidence/2026-12-23-toolkit-features.md); what the adversarial review of the whole repository repaired in them and in others, with its final runs, is in [`2026-12-25-adversarial-review.md`](evidence/2026-12-25-adversarial-review.md) (2026-12-25); the other rows stand as of 2026-10-31. Evidence: [`dev-docs/evidence/2026-10-14-local-verification.md`](evidence/2026-10-14-local-verification.md), [`2026-10-14-diagnostics-perf-local.md`](evidence/2026-10-14-diagnostics-perf-local.md), [`2026-10-14-adr-0002-perf07-local.md`](evidence/2026-10-14-adr-0002-perf07-local.md), [`2026-10-14-adr-0003-modular-architecture.md`](evidence/2026-10-14-adr-0003-modular-architecture.md), [`dec-001-vercel-python.md`](evidence/dec-001-vercel-python.md), the two second-review records of 2026-10-15, [`2026-10-30-cycle-1-fix-round.md`](evidence/2026-10-30-cycle-1-fix-round.md), which holds the cycle 1 results by package (cited below as "cycle 1: <package>"), the merged-tree checks, and what was not run, [`2026-10-31-round-1b-cycle-2-fix-round-2.md`](evidence/2026-10-31-round-1b-cycle-2-fix-round-2.md), which holds round 1b, the cycle 2 review with its findings by disposition, fix round 2, and the full `pnpm verify` runs of the merged trees, and [`2026-10-31-cycle-3-fix-round-3.md`](evidence/2026-10-31-cycle-3-fix-round-3.md), which holds the cycle 3 review with its findings by disposition, fix round 3 by package, and what was not run.

`PASS` here means the check was **executed locally** with **mocked** external integrations and met its criteria. It is not sandbox or live verification (TEST-04). `PARTIAL` means part of the requirement is verified and the row names the rest. Where a row says `NOT RUN`, a test or command exists and was not executed. A test file named without a path is under `apps/api/tests` (API) or `apps/web/src` (web).

| Requirements | Summary | Verification | Gate | Blocked by | Status |
|---|---|---|---|---|---|
| ARCH-01, ARCH-02 | Layering, no cycles | `lint-imports` (8 contracts, including `exhaustive` module layers and acyclic modules); mutation-checked | B | — | PASS |
| ARCH-03 | The frontend renders server decisions and re-derives none | `can` equals the routes for a personal context, an organization admin, and an organization member, and follows a permission change (`test_project_capabilities.py`, and the generated module's test); the UI reads no Clerk role (`apps/web/src/no-client-roles.test.ts`); panels render `can` (`projects-panel.test.tsx`). Mutation: `PROJECT_DELETE` granted to `ALL_ROLES` flips the member's `can.delete` with no web change. [cycle 1: caps](evidence/2026-10-30-cycle-1-fix-round.md#caps) | B | — | PASS (tested; mocked and local) |
| ARCH-04 to ARCH-07, ARCH-09 to ARCH-12 | Adapters, no global state, bounded calls, ADRs | Review; LLM retry tests; timeouts configured; database round-trip deadline (`test_database_faults.py`); no vendor SDK outside an adapter is also enforced by `tests/architecture/test_layer_imports.py` | B | — | PASS (review; database deadline tested) |
| ARCH-08 | No N+1 queries | Query-count tests (project lists, billing status, organization routes, the organization entitlement among them); single-statement transaction setup; at most 8 statements per request; the membership refresh is 8 round trips for any number of memberships (it was 2N+6, 106 at N=50), measured by `test_query_counts.py` (the billing status: `test_billing_query_counts.py`). [cycle 1: apix](evidence/2026-10-30-cycle-1-fix-round.md#apix) | B | — | PASS |
| ARCH-13 | Modular monolith boundaries | import-linter contracts; `tests/architecture` (api-only cross-module imports, module shape, unique permissions and event types); mutation-checked; `tests/architecture/test_layer_imports.py` allowlists the imports of each layer (mutation-checked: installed but unlisted packages injected into a service, the kernel core, a probe, and a router failed it while `lint-imports` stayed green); it also holds the module files outside the layers to the anatomy: adapters reach their module only through its ports and domain, settings import only kernel configuration, and no module file imports the composition root (2026-12-11). [cycle 1: apix](evidence/2026-10-30-cycle-1-fix-round.md#apix) | B | — | PASS |
| ARCH-14 | Transactions: one-statement setup, request scope, release, two pools, admission gate, nesting guard | `test_request_scope.py` (also swallowed statement errors, `release()` inside a block, admission given back on `release()`, and since 2026-12-11 a write after `release()` that commits or rolls back with the request), `test_request_admission.py` (a released request takes a place again before its next block, waits no longer than the connect timeout, and leaks no place when cancelled), `test_query_counts.py`, `test_database_faults.py` (hung database, dead idle connections); since 2026-12-22 `test_thread_budget_waiting.py` (the waiter places are for request threads alone: a thread of a module's own waits where a request thread is refused, and a thread of the dispatch after a response waits its 60 s once, for its place and its connection together); PERF-07 and PERF-03 local (starvation fix measured); DEC-001 local proof through PgBouncer | B, D | — | PASS (local); platform behavior NOT VERIFIED (DEC-001) |
| ARCH-15 | Transactional outbox | `test_outbox_jobs.py` (recording, RLS, dispatch, retries, dead letters, leases, retention; crash-looping events dead-lettered, one lease per event, batched pruning), `test_billing_outbox.py` (the billing event); since 2026-12-11 `tests/unit/test_typed_events.py` (typed payloads, versions and `upgrade`; unsupported field types, newer versions and values the class refuses are refused without being named; since 2026-12-12, an `upgrade` that calls `super()` without arguments in a slotted class is refused when the class is defined, and the two-argument form is accepted), `tests/architecture/test_events.py` (every module's event classes subscribe, and round-trip through their payload and JSON), `test_outbox_signals.py` (a failure line names the attempt, the time spent, the event type and the handlers; a spent budget is reported), `test_outbox_guards.py` (concurrent drains handle an event once, a held event is skipped rather than waited for, no lease past the attempts allowed, backoff from 30 s doubling to an hour, the prune budget) and `test_job_overlap.py`; since 2026-12-16 ([record](evidence/2026-12-16-owner-answers-round.md)) `test_outbox_claim_order.py` (first attempts claimed before a retry that fell due earlier; a drain out of time spent on first attempts; an event that keeps killing its worker never holds back a first attempt; a claim of several events returns them first attempts first, each kind by due time, in a drain and in after-response dispatch; the claim reads one index entry of a 20,000-event backlog, and a few index pages when 20,000 retries are not yet due) and `tests/unit/test_outbox_schedule.py` (the retry schedule in time, its cap, the default window); since 2026-12-22 `test_outbox_follow_ups.py` (what a handler records is handled in the same pass and under the same request ID, a chain without an end stops with the budget, what another request left is taken only once it had time to handle it and under nobody's ID, retries are left to the job; no pass follows a drain over HTTP), `test_outbox_put_off.py` (a put-off event keeps its attempts and counts as never tried, in the drain and in both parts of the pass; a failure beside it is a failed attempt; the moment is bounded and an old event is not put off; the lease fence holds) and `test_outbox_slow.py` (slow events have places of their own: every slow place hanging, and every first place taken, each leaves the other kind handled; a chain across both kinds in one pass; no slow event, the request's own included, starts after the deadline; left events of each kind; a drain takes a slow event only when no other is due; the threads of both parts leave a worker connection free and the slow ones a connection to the others, and no outcome is lost while one is waited for; a slow event recorded while the first part works through a backlog starts while a slow place is free; one run for one event, and one line for a pass whose runs fail together; one request leaves a slow place free; a hand-over does not wait for a loop that has stopped; what was left or put off is found by a request with quick events only, not beside a slow run and not in an app without slow handlers; a place that another request gives back goes to a waiting event, of one pass only; the event of a run that fails before its claim goes to a run that goes on; a handler's outcome is recorded with every waiter place taken), with the claim of one kind past 10,000 waiting events of the other in `test_outbox_claim_order.py` and the composed slow types in `tests/unit/test_composition_contributions.py`; since 2026-12-25 `test_outbox_unknown_types.py` (an event of a type no code declares is kept without an attempt, delivered once a release declares it, dead once too old to wait; a declared type without a handler is processed), and `test_outbox_leases.py` and `tests/unit/test_claims.py` (a claim leases no more events than it asks for, under a plan that runs a sub-select for every row, and no statement writes claimed rows outside a materialized CTE) | B, C | — | PASS (local); after-response dispatch on Vercel NOT VERIFIED (D-002) |
| ARCH-16 | Scheduled jobs | `test_outbox_jobs.py` (secret auth, 404 when off, each job, registry and `vercel.json` parity, CLI); every job bounded per run (`test_billing.py` batch rotation, drain and prune budgets); `test_job_guard.py` (over HTTP a job runs once at a time and no sooner than `JOB_MIN_SPACING_SECONDS` after its last start, a failed run does not lock it, a lost lease expires, the CLI is not guarded; mutation-checked); `test_job_registry.py` (a failing job is logged by name as `job_failed`, one stopped from outside goes on unnamed) and the lease and budget checks of `test_vercel_config.py` (2026-12-11) | B, C, E | — | PASS (local); Vercel Cron NOT VERIFIED (DEC-001) |
| ARCH-17 | Module generator | `pnpm test:new-module` (CI step): on a copy with three generated modules it runs lint, types, import contracts and migration lint, the whole API suite (including the contract sweep the generator writes into, and the write-limit manifest) and the whole web lint, types, format and test suite, then each generated module's own API test file and web test folder alone, which must pass in full with none skipped; it stops first, naming them, at files git does not track yet; mutation-checked (a skipped generated test fails it). In the template, `pnpm test:recipe` (CI's web job) applies the worked example of `docs/features/worked-example.md` to a generated module and runs its checks on the complete template, and `scripts/tests/recipe.test.mjs` holds that every place the guide names is found | A, B | — | PASS |
| ARCH-18 | Composition fails loudly | `tests/unit/test_bootstrap.py` (a misspelled override and an unknown settings keyword raise, each unknown name is reported); `tests/unit/test_diagnostics_service.py` (two probes for one integration are refused); `tests/architecture/test_settings.py` (no two settings classes read one variable; every `*_problems` function runs); `tests/integration/test_composition.py` (a probe contributed by any module is listed). Mutation-checked. Since 2026-12-25 `tests/unit/test_typed_events.py` (a second class for one event type is refused at subscription) and `tests/architecture/test_events.py` (no two module events share a type). Since 2026-12-11: `tests/unit/test_composition_contributions.py` (jobs and handlers come from the contributions, in order; one that cannot be registered, a container field that holds no module, and a second probe for one integration each stop startup and close the container), `tests/unit/test_reservations.py` (the declared reservations and the startup refusal), and `tests/architecture/test_settings.py` (every `*_reservations` function is called, and every `*_max_concurrent_*` setting is declared). Since 2026-12-12: `tests/unit/test_composition_contributions.py` also checks, for each builder, that its failure closes the modules built before it in reverse, then the analytics and the database, and propagates the builder's own error; that every module the container holds, a generated one included (`pnpm test:new-module`), is closed when the builder called last fails; that a module's own closers run in the order it registered them, at shutdown and after a builder failed; and that a closer failing there is logged (`startup_close_failed`, no field holding its message) while the rest run. Mutation-checked ([record](evidence/2026-12-12-owner-decisions-round.md)). Since 2026-12-16: `tests/unit/test_composition_contributions.py` also checks that closing a container runs every closer though some fail, logs each (`container_close_failed`, no field holding its message) and raises the first with a note naming the others, the kernel's own closers included; that a failure while the kernel is built, and a builder's failure after the pools opened, close what was opened the newest first, the pools included, and propagate their own error; that a closer failing after the container exists is logged as `startup_close_failed` while composition's error propagates; that the database closes every pool, the newest first, once each, logs each pool that fails with its role (`database_pool_close_failed`) and raises the first error; and that a route or agent tool declaring an unregistered permission stops startup and closes the container. Mutation-checked ([record](evidence/2026-12-16-owner-answers-round.md)). [cycle 1: apix](evidence/2026-10-30-cycle-1-fix-round.md#apix) | B | — | PASS |
| DEC-001 (local proof) | Services routing, runtime shim, transaction pooling, faults, cold-start baseline | `proofs/dec-001/run.sh` at `966d3b3` ([evidence](evidence/dec-001-vercel-python.md)); not run again until 2026-12-21, although the template changed (the `app_login` login, the root `vercel.json`, the Services layout), when it failed in four runs, three at step 6 because of the job guard's spacing ([evidence](evidence/2026-12-19-composable-integrations.md#the-dec-001-proof)); `test_deployed_layout.py` | E | DEC-001 (preview deployment) | PASS at `966d3b3` (local); FAIL since the job guard (local, 2026-12-21); platform NOT VERIFIED |
| DEC-001 (local packaging) | The root `vercel.json` builds with the pinned CLI: services and routes, crons equal to the job registry, one region, no test files, Linux x86-64 libraries, size | `pnpm test:vercel-build` and the CI job `deploy-config` (15 checks, the bundle scan inside the web service's build included; 41 planted defects caught by `python3 scripts/check_vercel_build.py self-test`, `local`, 2026-12-16); `test_vercel_config.py`. [cycle 1: deploy](evidence/2026-10-30-cycle-1-fix-round.md#deploy) | E | DEC-001 (preview deployment) | PASS (local; the CI job has not run remotely); platform NOT VERIFIED |
| DEC-001 (topology) | Topology B, one project with Vercel Services, adopted by delegation | The root `vercel.json`; `test_vercel_config.py`; `pnpm test:vercel-build`. Beta on all plans. NOT VERIFIED on the platform: the shared environment (T-22), whether the proxy runs inside a service, the Framework Preset, the crons (production only), the router's order, `VERCEL_REGION`, limits, Instant Rollback ([evidence](evidence/dec-001-vercel-python.md#nextjs-proxy-under-services-not-verified); [ADR-0004 §1](adr/0004-cycle-1-adopted-decisions.md)) | E | DEC-001 (preview deployment); the owner's confirmation | NOT VERIFIED (adopted by delegation, awaiting confirmation) |
| API-01 to API-04, API-06 | Versioning, problem details, pagination, bearer-only, health | Contract and platform tests; account-free e2e; API-04: the document declares `bearerAuth`, and an operation asks for the token exactly when its route authenticates (`test_document_metadata.py`, `test_app_factory.py`, 2026-12-11); a path with a trailing slash answers the `404` problem on every route, MCP's included (`test_transport_security.py` with MCP off, `test_mcp.py` with MCP on, `test_app_factory.py`; 2026-12-12, [record](evidence/2026-12-12-owner-decisions-round.md)); the `500` for an unhandled exception carries the CORS headers a `404` to the same Origin carries: the app's origin, another origin, none (`test_app_factory.py`, `test_transport_security.py`); problem titles from a fixed table of reason phrases (`test_problem_titles.py`; both 2026-12-16, [record](evidence/2026-12-16-owner-answers-round.md)) | B | — | PASS |
| API-05 | Idempotency keys: checkout (required); creates (an optional `Idempotency-Key`, 24 h) | Checkout: `test_billing.py` (unchanged). Creates (2026-12-16, [record](evidence/2026-12-16-owner-answers-round.md)): `test_idempotency.py` (a replay in both contexts sends the same bytes with `Idempotent-Replayed: true` and writes no second project, outbox event or audit entry, an audited create's included; a differently spaced body is the same request; another body, query or path parameter is a `422`; keys per user, context and route, two create routes of one context included; a create refused by the domain (`400`), by the membership (`404`) or failing (`500`) stores nothing and runs again; a create that audits its refusals writes the same denial entry with a key as without one; a key in flight is a `409` at once, with the lock held as a running request holds it and with two concurrent requests, one of which is held inside its create, while the same user's create with another key goes on; the key's lock is apart from the single-value advisory locks of the migration runner and billing; expiry at 24 h, and renewing an expired key leaves the caller's other keys; `prune-expired`; the key's bounds; an answer from the key alone needs the route's permission; the route's response model filters what is sent and stored; a route that releases its transaction before the create, or runs outside it, fails with `500` and stores nothing; no log line holds the key), `test_idempotency_keys_table.py` (row-level security per user, context and membership, every command in each context, the grants of both roles, the constraints, the cascades, and each prune batch found through the expiry index), `tests/unit/test_idempotency.py`, `test_job_overlap.py` (two concurrent prunes), the generated module's own tests (`pnpm test:new-module`), and the web's `client.test.ts` and `projects-panel.test.tsx`. Mutation-checked: 19 mutants of the dependency, its SQL and the migration, each killed by the test written for it (`local`) | B | — | PASS (local) |
| API-07 | Module-declared errors; 5xx reports | `test_error_taxonomy.py`, `tests/architecture/test_errors.py`, `test_server_error_hooks.py` (the error handler hands a chosen 5xx to each error monitor's hook, whichever an app has, or none, and never raises), `test_server_error_reporting.py` (a captured Sentry transport: one scrubbed event with the request ID, once a minute per cause), `test_request_scope.py`; `test_error_codes.py` (the committed `ErrorCode` list is the codes the API answers with, and an error of a status whose header the document declares sends it; 2026-12-11). Mutation-checked. [cycle 1: apix](evidence/2026-10-30-cycle-1-fix-round.md#apix) | B, C | — | PASS (mocked transports) |
| API-08 | Responses conform to the OpenAPI document | `tests/openapi_contract.py` as a session-wide recorder; `test_contract_conformance.py` (every operation signed in, signed out, invalid, and with the identity provider down); `test_openapi_contract.py` (the checker and the document's policy). Eight edits of the committed document each failed the test that should. The check found two tests that make a route raise an error it cannot raise (`test_request_scope.py`, and the conflict case of `test_outbox_jobs.py`); both are marked `contract_exempt`. Since 2026-12-11 the recorder also checks the headers declared required, and `test_openapi_contract.py` fails a missing, non-integer or zero `Retry-After`. Since 2026-12-12 `POST /api/v1/billing/sync` no longer declares the `409` that nothing answers (`test_openapi_contract.py` pins the sync's declared statuses). Since 2026-12-16 a full run also fails a declared (operation, status) pair no test answered (`test_contract_status_coverage.py`: the rule, xdist, exemptions, and the commands that must run it); the first full run with it found 28 unanswered pairs, all now answered by five class tests in `test_contract_conformance.py` (`403`, `503`, `422`, a `400` for a cursor, `429`); the full run of the tree of 2026-12-16 answered 128 of 128 declared pairs with no exemption ([record](evidence/2026-12-16-owner-answers-round.md)). [cycle 1: test](evidence/2026-10-30-cycle-1-fix-round.md#test) | B | — | PASS (local) |
| API-09 | A breaking change raises `info.version` | `scripts/tests/check-contract-compat.test.mjs` (the rules, and the bump); `scripts/tests/verify.test.mjs` (the step, its base, and an end-to-end run in scratch repositories); `test_ci_workflows.py` (`fetch-depth: 0` and `CONTRACT_BASE` in the web job); the integrated tree of 2026-12-11 against `68cd346`: 25 breaking changes, acknowledged by the bump to 0.2.0 ([record](evidence/2026-12-11-improvement-round.md)); the tree of 2026-12-12: the same 25 and 58 notices, one more for the removed `409` of the billing sync ([record](evidence/2026-12-12-owner-decisions-round.md)) | B | — (confirmed by the owner on 2026-12-12, [ADR-0005 §4 and §5](adr/0005-improvement-round-adopted-decisions.md)) | PASS (local); the CI step NOT RUN remotely |
| ENV-01 | Separate credentials per environment | Operational. An automated guard binds `APP_ENV` to `VERCEL_ENV` (ENV-09), so local or test values are refused on Vercel and production values on a preview (`test_platform_config.py`, `env.server.test.ts`). [cycle 1: config](evidence/2026-10-30-cycle-1-fix-round.md#config) | E | DEC-006; the DEC-001 preview | NOT VERIFIED |
| ENV-02 to ENV-05 | Modes, validation, key/mode consistency, production guards | Config tests; migration guard tests (libpq `host`/`hostaddr`/`service` overrides, `APP_ENV` for seed and reset); web `env.ts`/`env.server.ts` tests; the shared cases in `packages/contracts/config-cases.json` (116 checks pass in each app); since 2026-12-11 a database URL the driver would refuse is named at startup without its value (`test_config.py`). [cycle 1: config](evidence/2026-10-30-cycle-1-fix-round.md#config), [cycle 1: web2](evidence/2026-10-30-cycle-1-fix-round.md#web2) | A, C | — | PASS (2026-10-15 review fixes; cycle 1) |
| ENV-06, REPO-02 | `.env.example` lists every variable with its purpose, the environments where it applies, required or optional, and a safe placeholder | `test_config.py` (the file's variables load); `apps/web/src/lib/env-example.test.ts` (the shipped Clerk placeholder pair passes the web validators for a build and fails in production); the tag above each variable gives its app, kind, whether it is required, and the scopes it applies in; `apps/api/tests/unit/test_env_example.py` and `apps/web/src/lib/env-example-parity.test.ts` tie the file to `Settings` (aliases included), `SERVER_VARIABLES`, the `NEXT_PUBLIC_*` reads, what `next.config.ts` fixes at build time (the `baked` tag), and `SERVER_ONLY_NAMES`. Each kind of drift is run against an edited copy of the file and reported by variable name; both tests were also mutation-checked on the file itself. [ADR-0004 §18](adr/0004-cycle-1-adopted-decisions.md) | A, C | — | PASS (local) |
| ENV-07 | No server-only values in the bundle | `check:bundle-secrets` (plus negative test) (now also the passwords inside both database URLs and `API_DB_PASSWORD`, PostHog secret keys, the lines of a PEM `CLERK_JWT_KEY`, and `--require-values`, which fails a scan that compared nothing; the web service of `pnpm test:vercel-build` is built with generated canary values; since 2026-12-25 `public/` too, and every key form `.gitleaks.toml` names, each planted by the self-test). Since 2026-12-16 the web service's Vercel build runs the scan after `next build` and fails on a finding (`vercel.json`; `test_vercel_config.py`; `check_vercel_build.py`: `web_build_runs_bundle_scan` and `bundle_scan_passed_in_build`, 23 of its planted defects, among them one that breaks each rule of the command alone; `pnpm test:vercel-build` shows the scan's line, 19 values compared, inside `vercel build`, `local`). [cycle 1: deploy](evidence/2026-10-30-cycle-1-fix-round.md#deploy) | C | — | PASS; the in-build scan on the platform NOT VERIFIED |
| ENV-08 | No test-only auth path in the application | Review | C | — | PASS (review) |
| ENV-09 | Platform binding, origins, one root `.env` | `test_platform_config.py` (the `VERCEL_ENV` x `APP_ENV` matrix, derivation, bundle), `test_deployed_layout.py`, `test_config.py`, `test_config_cases.py`; `env.server.test.ts`, `env-cases.test.ts`, `src/next-config.test.ts`, `env-files.test.ts`. 48 mutation reverts each failed their test. [cycle 1: config](evidence/2026-10-30-cycle-1-fix-round.md#config), [cycle 1: web2](evidence/2026-10-30-cycle-1-fix-round.md#web2) | A, C, E | The DEC-001 preview (real `VERCEL_ENV`, `VERCEL_URL`, `VERCEL_BRANCH_URL`) | PASS (local); the platform's inputs NOT VERIFIED |
| REPO-01, REPO-04 to REPO-08, REPO-10, REPO-12 | Docs, lockfiles, migrations, seed, reset, init (including contacts; it stops before deleting what git could not give back), mock-mode tests, no credentials | Clean clone (2026-10-14, see REPO-11); `test:init-template` (also a CI step); gitleaks history and tracked files; `pnpm build:check`, the tests, and `pnpm check:setup` need no account. [cycle 1: onboard](evidence/2026-10-30-cycle-1-fix-round.md#onboard). `scripts/tests/quick-start.test.mjs` runs the `pnpm init-template` command of `README.md` and `docs/setup.md` as written (dry run) and fails unless it fills every placeholder ([2026-12-11](evidence/2026-12-11-improvement-round.md)) | A | — | PASS |
| REPO-03 | One command set, locally and in CI | `pnpm verify` (steps in CI's order; `scripts/tests/verify.test.mjs`, the contract compatibility step and the secret scanner's self-test included); the CI jobs `api` and `web` run `node scripts/verify.mjs --job api` and `--job web`, and nothing else, with no job key that could skip them (`test_ci_workflows.py`); a run in which every step was skipped ends NOTHING RAN; `pytest --require-db` (`test_require_db.py`). [cycle 1: test](evidence/2026-10-30-cycle-1-fix-round.md#test) | A | The owner's authorization to push the changes of 2026-12-11 | PASS (local: one `pnpm verify` of the integrated tree of 2026-12-11 ran every step but the gitleaks scan, [record](evidence/2026-12-11-improvement-round.md)). Remote CI ran every job green on 2026-11-05 ([evidence](evidence/2026-11-05-first-green-ci-and-dependency-updates.md)); the changes of 2026-12-11, the contract base and `fetch-depth: 0` included, have NOT RUN there |
| REPO-09 | Community files and policies | Files exist; contact placeholders filled by `init-template` and enforced by `check:placeholders` (CI). The recommended GitHub settings (branch protection, required checks, secret scanning push protection, private vulnerability reporting) are listed for the owner in `docs/setup.md`, with the exact steps; the owner applies them and no agent does, because applying them is a remote change (answered by the owner on 2026-12-16). `.github/CODEOWNERS` ships with a placeholder owner that `pnpm init-template --code-owners` fills and `check:placeholders` enforces (SEC-12, 2026-12-11) | A | Remote settings not authorized | PASS for the files (ADR-0002); the settings NOT VERIFIED (not applied) |
| REPO-11 | Clean-clone onboarding | Fresh clone on 2026-10-14 (shared caches; see limitations). Cycle 1 changed the flow: the first build needs no Clerk key (`pnpm build:check`), `pnpm check:setup` is new, and `pnpm dev` stops until the two Clerk keys are pasted. Re-record the run (bootstrap, init-template, `pnpm db:up`, `pnpm db:migrate`, the tests, `pnpm build:check`, `pnpm check:setup`) with that one human step. [cycle 1: onboard](evidence/2026-10-30-cycle-1-fix-round.md#onboard). The cycle 2 review ran the new flow in a fresh clone at `dd12f44` (`init-template` 0.9 s, `bootstrap` 10.5 s, `db:up` 3.7 s, `db:migrate` 5.8 s, `check:setup` 8.7 s, `build:check` 33 s, `verify:quick` 6 min 1 s, `pnpm dev` stopping at the Clerk keys) and found each step as documented; the caches were warm, so the bootstrap time is not a clean-cache figure ([record](evidence/2026-10-31-round-1b-cycle-2-fix-round-2.md#cycle-2-review)). The cycle 3 review repeated the walkthrough at `73e14e8` on a Docker PostgreSQL with another port (`init-template --db-port`, `bootstrap`, `db:up`, `db:migrate` twice, `check:setup`, `pnpm dev` stopping at the Clerk keys, `db:reset`, then `new:module`), and timed a cold pnpm store (18 s) and a cold uv cache (2.5 s) on their own ([record](evidence/2026-10-31-cycle-3-fix-round-3.md#cycle-3-review)). The last documentation pass of cycle 3 found that the first `pnpm verify` after `init-template` stopped at `dev-docs/evidence/README.md`, which `init-template` creates; `init-template` now stages the file it creates, so that step needs no `git add -A` | A | An isolated, clean-cache run; the Clerk keys | PARTIAL (`local`, a reviewer's run, warm caches) |
| REPO-13 | An initialized copy carries no template history | `scripts/test-init-template.mjs`: removal, the neutral `AGENTS.md`, exactly one inherited-reference banner, template-only prose stripped, links resolve, no file names a path under a removed folder, `--keep-template-material` changes nothing, a finished copy is never touched again. Every assertion was mutation-checked. [cycle 1: onboard](evidence/2026-10-30-cycle-1-fix-round.md#onboard). With REPO-14 the same script also checks the template's tooling removed with the records, the selection recorded (and appended to a kept `AGENTS.md` by `--keep-template-material`), the same `--with` a no-op and another refused, also after a run that stopped part-way, a link to a heading a removal deleted made plain text, and no file written back into a folder the run deletes | A | — | PASS (local) |
| REPO-14 | Selectable integrations; each supported selection passes the gates | `scripts/tests/packs.test.mjs` (the manifest, `--with`, the removal engine, the JSON edits, the `API_VERSION` raise); `scripts/tests/check-packs.test.mjs` (each rule of the footprint check, the packs that the record in `AGENTS.md` left out counted as absent, and the README's catalogue against the manifest); `pnpm check:packs` on the template, a quick step of `pnpm verify` (`scripts/tests/verify.test.mjs`); `scripts/test-init-template.mjs` (`--with`, `--list`, the record, picked once, a repeated `--with` and other argument errors refused with the usage, a step whose command cannot start named, `check-packs --absent` clean on a trimmed copy, and the copy's own footprint check clean after `--keep-template-material`); the API's count floors, taken from the core's surface and each pack's (`apps/api/tests/api_surface.py`); `pnpm test:compose` (`scripts/tests/compose.test.mjs`: the gate order, a test gate that passed no test, a missing Chromium under `--e2e`, CI's `compose` matrix pinned to the presets, and the presets of a chain of packs). Since 2026-12-22, packs that require others: refused manifests, the closure `--with` keeps (through an alias too), the refused removal and the lines it prints (`scripts/tests/packs.test.mjs`), the relaxed rule and what it does not relax (`scripts/tests/check-packs.test.mjs`), the record (`scripts/tests/selection-record.test.mjs`), and `pnpm pack:show` on a fixture and on every pack (`scripts/tests/show-pack.test.mjs`), `local`. What each feature guide says to copy into another codebase (the files exist, they import only each other, the standard library and the named packages at the project's ranges, and their tests need nothing the list does not bring): `apps/api/tests/unit/test_feature_guides.py`, `local`; each list was also run in an empty folder. All runs on 2026-12-21, `local`: `no-resend`, `no-llm`, `no-mcp`, `no-posthog` and `no-sentry` each passed every gate but the browser tests (not asked for) on the tree of the change that made its pack; `no-stripe`, `core` and `readme-example` passed every gate, the browser tests included (`--install --e2e`), on the tree where the last pack was finished; and `pnpm test:compose --selection core --install` passed every gate but the browser tests (not asked for) on the tree that documents REPO-14, this row included. On the final tree (`c0c3763`), all eight presets passed every gate, the browser tests included (`--e2e --install`) ([evidence](evidence/2026-12-19-composable-integrations.md#each-supported-selection)). After the final review's fix wave (`89950bb`, 2026-12-22), all eight presets passed all 27 steps again in the new order, on the app as init delivers it and then with a generated module (`--e2e --install`); and `pnpm test:api` passed in untouched `core` and `no-stripe` copies, where in `core` it had failed at `c3eeeae` on ten fixed count floors ([evidence](evidence/2026-12-19-composable-integrations.md#after-the-final-reviews-fix-wave-2026-12-22)) The final runs: [record](evidence/2026-12-23-toolkit-features.md) | A | The `compose` job's first remote run (nothing pushed) | PARTIAL (local) |
| AUTH-01 to AUTH-05 | Server-side token verification | Unit tests with generated keys (`test_clerk_verifier.py`: the required claims, the 5 s skew, the one-hour key-set lifetime, the pinned algorithm against HMAC confusion, and the optional `aud` check); end-to-end through the app; the web proxy applies the same `azp` list, and with `CLERK_JWT_KEY` set verifies without fetching Clerk's key set (`proxy.test.ts`, with real Clerk verification against a throwaway key pair). Since 2026-12-11: the session token class (`typ`, `cat`, `sid`, `sub`: `test_clerk_verifier.py`); `CLERK_JWT_KEY` must be a 2048-bit RSA public key with e = 65537, and the `.env.example` placeholder pair is refused under `APP_ENV=preview`, in both apps (`test_identity_settings.py`, `env.server.test.ts`, `packages/contracts/config-cases.json`); the API's session category is the one the proxy's Clerk SDK signs a visitor in with (`proxy.test.ts`); since 2026-12-12, a token without `cat` is refused (`test_clerk_verifier.py`; end to end, with the same `401` as an expired token: `test_api_security.py`), its class is read only once its signature, issuer, times and `azp` verified, and the DEC-001 proof's tokens pass the verifier built from its `proof.env` (`test_perf_harness.py`; [record](evidence/2026-12-12-owner-decisions-round.md)); since 2026-12-16 the time claims are JSON numbers and `exp` is after `iat`, in both verifiers (`test_clerk_verifier.py`, `test_clerk_access_tokens.py`; end to end: `test_api_security.py`; [record](evidence/2026-12-16-owner-answers-round.md)). [cycle 1: web2](evidence/2026-10-30-cycle-1-fix-round.md#web2) | C | — | PASS (mocked IdP); whether real session tokens carry `cat`, and the shapes of their time claims, NOT VERIFIED (DEC-006) |
| AUTH-06 | Session expiry UX | Silent refresh implemented and tested with mocks (`client.test.ts`: a 401 for a request that carried a token is retried once with a fresh token, under the same deadline). The sign-in step is a link the user clicks, so form state is kept (FE-04), not an automatic redirect: a deviation from AUTH-06's wording for the owner to confirm. Since 2026-12-11 the proxy builds its own sign-in redirect with a relative return path, whatever the forwarded headers say, and sends a pending session to `/sign-in/tasks` (`proxy.test.ts`). Since 2026-12-12 the retry goes out only with a fresh token of the same session (`sid`), for every request; another session's token, or one without a readable `sid`, leaves the `401` standing (`client.test.ts`, mocked; [record](evidence/2026-12-12-owner-decisions-round.md)). [cycle 1: web](evidence/2026-10-30-cycle-1-fix-round.md#web) | B | DEC-006 | NOT VERIFIED (sandbox: the real Clerk flow) |
| AUTH-07 | A deleted user's remaining token is refused; nothing provisions or restores the user | `test_deleted_user_block.py` (the session token on reads, writes, an organization and checkout, with no Stripe request; both resolver contexts; the log line; a late membership event ignored without a directory read; the tombstone of a never-seen user; the deletion that races the user's first request; a repeated deletion; the repository's guards; another user unaffected; the column privileges and the insert policy by role; the migration only adds; the previous release still works after it), `test_mcp_deleted_user.py` (an agent's access token, personal and organization, with the RFC 9728 challenge; an agent's call refused before its context is resolved answered as a live user's), `test_agent_auth.py`, `test_identity.py`, `test_user_deleted.py`, `test_rls.py` ([record](evidence/2026-12-16-owner-answers-round.md)) | C | — | PASS (mocked IdP and Stripe, local PostgreSQL); Clerk's real `user.deleted` delivery NOT VERIFIED (DEC-006) |
| TEN-01 to TEN-06, TEN-08 | Tenant context, deny-by-default, scoping, RLS, 404/403 | NT-01 to NT-04, NT-08, NT-09, route manifest, RLS tests; every route declares `requires(...)` (the manifest: `tests/integration/test_platform.py`), and a declaration the request did not meet, in a context resolved for its path, fails closed, a grant in another organization the request also resolved included (`tests/unit/test_authorization.py`, `tests/integration/test_route_contexts.py`). Since 2026-12-11: the `can` flags cover every write route's permission (`tests/integration/test_capabilities_convention.py`); the membership mirror's guards are pinned (`tests/integration/test_membership_guards.py`); every statement of the project repository carries the caller's tenant predicate, and an insert names its owner (TEN-03: `tests/unit/test_project_statements.py`, `tests/unit/test_tenant_sql.py`; a generated module checks its own delete statement); TEN-05: a low role is refused alike whether the project exists or not, and an organization ID within the path's bound reads as unknown (`test_api_security.py`). A deleted organization stays out of reach through each query that filters it, and a malformed organization identifier is answered like an unknown one without a provider read (`test_platform.py`, `test_project_write_rechecks.py`). Since 2026-12-16 startup refuses a route or tool that declares a permission no module registers, the route's declaration read wherever FastAPI takes it from (its own dependencies, those of the includes that added it) (`tests/unit/test_composition_contributions.py`; `tests/integration/test_platform.py` checks that startup reads what every route the app serves declares). [cycle 1: apix](evidence/2026-10-30-cycle-1-fix-round.md#apix) | C | — | PASS |
| TEN-07 | Membership change enforcement | NT-05 (bound, webhook, outage), NT-06 (re-check, serialization; a downgrade started in the middle of a project create or delete waits for it, through the service: `test_project_write_rechecks.py`); since 2026-12-11 a create re-checks the locked role against the create permission (`test_project_write_rechecks.py`), and the kernel's guarded writes re-check under the lock, never write on a refusal, and commit a denial's audit entry (`tests/unit/test_tenant_writes.py`) | C | — | PASS (300 s, confirmed in ADR-0002) |
| ADM-01 | Admin authorization and audit | NT-07; audit assertions on the whole entry (actor, organization, target, outcome, request ID: `test_api_security.py`); the impersonating actor is recorded when impersonation is allowed (`test_impersonation.py`); the access probe writes no audit entry (`test_diagnostics_access.py`); since 2026-12-11 an operator's LLM check is audited once as `llm:check`, with its outcome and request ID, and a check while `LLM_MODE=disabled` writes nothing (`test_llm_access.py`, `test_llm_service.py`, `test_llm_disabled.py`) | C | — | PASS |
| ADM-02 | No super-admin bypass; an operator capability needs a register entry and approval | NT-07; review (no bypass in the code). The diagnostics operator allowlist is the operator capability, registered as DEC-014 | C | DEC-014 (owner confirmation) | PASS (local) for the absence of a bypass and for the register entry; option (B) is adopted by delegation, so the owner's confirmation is pending |
| ADM-03 | Actor sessions refused unless allowed, and audited | `test_impersonation.py`, `test_clerk_verifier.py`; mutation-checked (actor refusal off, actor not passed to the audit insert, `act` ignored, operator check without the actor). NT-13. [cycle 1: apix](evidence/2026-10-30-cycle-1-fix-round.md#apix) | C | — | PASS (mocked IdP); real Clerk actor tokens NOT VERIFIED |
| AGT-01, AGT-02 | MCP off by default; stateless transport, both eras, refusals | `tests/integration/test_mcp.py` (off by default: both paths `404`, no verifier built; the route manifests with MCP on), `tests/unit/test_mcp_protocol.py`, `tests/unit/test_mcp_routes.py` (mocked verifier) | B, C | — (DEC-016 resolved 2026-12-12) | PASS (mocked; local), [record](evidence/2026-12-11-improvement-round.md) |
| AGT-03 | Access tokens only; challenge and metadata; `act` refused | `tests/unit/test_clerk_access_tokens.py` (tokens signed with a local key pair), `tests/unit/test_agent_auth.py`, `test_mcp.py` (a session token is no access token and an access token no session token; impersonation); since 2026-12-12 the lifetime ceiling (`test_clerk_access_tokens.py`: the ceiling and one second more, a lower ceiling, the whole lifetime and not the rest, fractional times in whole seconds, the order after the audience check; `test_agent_auth.py`; `test_mcp_routes.py`: the setting's bounds and default); since 2026-12-16 the time claims' type and `exp` after `iat` (`test_clerk_access_tokens.py`), and a deleted user's token refused at context resolution (`test_agent_auth.py`, `test_mcp_deleted_user.py`; AUTH-07) | C | DEC-006 | PASS (mocked); Clerk's OAuth `iss`, its custom-scope grammar, the `typ` case, the claim shapes, a real access token's `iat` and lifetime, and a real MCP client NOT VERIFIED |
| AGT-04, AGT-05 | The routes' authorization rule, scopes, consented organizations; read-only and the tool contract at startup | `test_mcp.py` (the tool manifest: a registered permission or an access kind, the scopes, the caller alone and in an organization, and since 2026-12-12 no table but the identity mirror and the request counters changed by a call), `tests/integration/test_mcp_tools.py`, `test_mcp_routes.py` (consent enforced by the dispatcher), `tests/unit/test_agent_tools.py` (the startup checks); since 2026-12-12 `tests/integration/test_mcp_read_only.py` (a writing tool's call fails with `500` and changes no table, the request counter and the identity mirror still write) and `tests/integration/test_read_only_transactions.py` (the kernel's block: transactions read-only on both pools, and the block reaches a thread given its context but not one given none); since 2026-12-16 startup refuses a tool that declares a permission no module registers, MCP on or off (`tests/unit/test_composition_contributions.py`) | B, C | — | PASS (mocked tokens; local PostgreSQL) |
| AGT-06 | Admission gate and per-user limit; not a write | `test_mcp.py` (a burst waits for admission and past the limit gets `429` while other users write; no write allowance spent), `test_mcp_routes.py` (places, the `503` after the connect timeout, and since 2026-12-12 a body slow to arrive that holds no place) | C | — | PASS (mocked tokens; local PostgreSQL) |
| AGT-07 | Sanitized, capped, structured results | `test_mcp_protocol.py` (the first and last character of each removed range, and the characters kept on purpose; since 2026-12-12 the soft hyphen, U+206A to U+206F, U+FFF9 to U+FFFB, and a string made only of removed characters), `test_mcp_tools.py` (a stored project name reaches the agent without its invisible characters) | C | — | PASS (mocked tokens; local PostgreSQL) |
| AGT-08 | One log line, no arguments, results or tokens; refusal causes | `test_mcp.py` (one `mcp_request` line per answered request, naming the client and no token), `test_clerk_access_tokens.py` (the refusal causes, at most once a minute each; `lifetime_exceeded` since 2026-12-12, `time_claim_malformed` and `lifetime_not_positive` since 2026-12-16) | C | — | PASS (mocked) |
| DB-01 to DB-09 | Integrity, indexes, transactions, bounds, pooling, RLS, isolation, fixtures | RLS and integration tests. Integrity: `test_constraints.py` (and `test_billing_constraints.py` for billing's tables) inserts one violating row per CHECK, UNIQUE, FOREIGN KEY and NOT NULL constraint of the core tables and expects the constraint the migration names; dropping any constraint it names fails it (`local` sweep). Policies: `test_rls.py` runs INSERT, UPDATE and DELETE for callers in both organizations, with UPDATE and DELETE free of a `WHERE` clause so the SELECT policy cannot stand in for them. Privileges, read from the catalog: no runtime role holds TRUNCATE, TRIGGER or REFERENCES, PUBLIC holds nothing in `app`, `audit_log` is append-only, and the outbox grants only what requests and the worker need. Each is mutation-checked. Since 2026-12-12 (migration `20261212000100`): the worker role holds nothing on `app.projects` or on a table generated from the module template, and no policy there, and UPDATE on three columns of `app.users` only (four since 2026-12-16: the deletion mark, migration `20261216000100`, AUTH-07; the column privilege and the request role's insert policy: `test_deleted_user_block.py`); a request may append only the event types the modules record in requests (the policies are compared with the declared event types, and near misses of them are refused, so a pattern cannot stand in for the list; since 2026-12-16 the comparison is app code (`apps/api/app/doctor.py`, `refused_outbox_event_types`), and `pnpm check:setup` reports each type no policy allows, with the policy to add; a missing insert privilege as such; and a database whose policies list no types as not checked (`test_outbox_policy_check.py`; `test_rls.py` checks that the app's function agrees with its own probe on every declared type and near miss)); an audit entry names the request's organization; the owner of `app.lock_my_membership` holds only the columns the function reads, reads only the caller's memberships, and can lock but not change one (`test_rls.py`). Each of these guards has a case that fails on the tree without the migration (`local`); the cases that must keep working (a request appending `projects.created`, an audit entry under the resolved organization) pass on both trees ([record](evidence/2026-12-12-owner-decisions-round.md)) | B, C | — | PASS |
| DB-10 | Backup and restore | Local restore drill (restores with `pg_restore --no-owner --single-transaction`, then `supabase/restore/post-restore.sql`; fails when that file is emptied); the same procedure by hand on the Supabase image; adopter checklist and hosted restore-test procedure. [cycle 1: db](evidence/2026-10-30-cycle-1-fix-round.md#db) | E | — | PASS (local drill and documentation). Hosted restore is adopter-owned (ADR-0002) |
| DB-11 | Runtime login role `app_login` | `test_login_role.py`, `test_runtime_roles.py`, the assertion migrations `20261030000011` and `20261015000006`, and the owner check that ends `20261212000100` (`test_runtime_roles.py`: a safe owner passes; an owner with `LOGIN`, `BYPASSRLS` or `SUPERUSER`, a runtime role as owner, and an owner a runtime role can act as, directly or through another role, are refused; the migration stops at an unsafe pre-existing role and applies once it is fixed; no runtime role can alter, replace or drop the function); `pnpm test:supabase` on the Supabase image (757 passed, 5 skipped, `local`; on the integrated tree of 2026-12-11, 1170 passed, 7 skipped: [record](evidence/2026-12-11-improvement-round.md); on the tree of 2026-12-12, 1228 passed, 8 skipped: [record](evidence/2026-12-12-owner-decisions-round.md)); `test_database_tls.py`. Mutation-checked (the guard call removed: 4 tests; `app_login` created with `INHERIT`: 16 tests). Per-command policies on `projects` (`test_a_member_may_update_a_row_another_member_created`). The runtime check refuses a login that has `CREATEROLE`, or that is a member of a `BYPASSRLS` role (directly or through another role) or of a `CREATEROLE` role, each tested with a real role ([ADR-0004 §22](adr/0004-cycle-1-adopted-decisions.md)); `pnpm db:api-login` prints the Transaction pooler port 6543 for `*.pooler.supabase.com` (`test_database_connection.py`). [cycle 1: db](evidence/2026-10-30-cycle-1-fix-round.md#db) | B, C | A hosted Supabase project (DEC-006) | PASS (local); hosted behavior NOT VERIFIED. Residual risk: a query can still `SET ROLE app_worker` (DB-11) |
| MIG-01, MIG-02, MIG-05 | Migration safety | Checksum tamper test; non-local refusal; idempotent apply; the one-time in-place edit of migration 1 is deviation D-003, guarded by `test_migration_grants.py`; `.gitattributes` keeps migrations and shell scripts on LF in every checkout, because the checksum is over the file's bytes (`test_line_endings.py`). Since 2026-12-11 the runner refuses a database the Supabase CLI migrated and a migration that names an `INVALID` index, and `migrate --plan` only reads and says what `migrate` would do (`test_migration_plan.py`, `test_maintenance_commands.py`). The three migrations of 2026-12-16 are classified in their release notes in `docs/operations.md`: `20261216000100` (the deletion mark) and `20261216000200` (the idempotency keys) expand, `20261216000300` (the outbox's claim order index) additive. Since 2026-12-21 the billing statements of the core schema are in the billing migration `20261014000003_billing_reconciliation.sql` and no core migration names an integration (deviation D-005: a fresh database dumps byte-identical to the earlier files', `local`: [composable integrations](evidence/2026-12-19-composable-integrations.md#the-schema-dump-comparison)), and `migrate` warns, naming each applied version whose file is gone and `pnpm db:reset --yes`, and goes on (`test_maintenance_commands.py`). [cycle 1: db](evidence/2026-10-30-cycle-1-fix-round.md#db) | B, C | — | PASS, with the recorded exceptions D-003 and D-005 |
| MIG-03 | Schema lint, empty-database apply, contracts, RLS tests in CI | squawk 2.75.0 over the migrations (`pnpm api:lint`, `.squawk.toml`, `test_migration_lint.py`); the CI jobs `api` and `api-supabase`; `tests/integration/test_maintenance_commands.py`, which runs `python -m app.cli migrate` twice against an empty database (a test, so `pnpm verify` runs it too; a CI step did it before). `CREATE INDEX CONCURRENTLY` cannot run in the transactional runner, so that rule is switched off and the manual procedure is documented. [cycle 1: db](evidence/2026-10-30-cycle-1-fix-round.md#db) | B, C | — | PASS (local); the CI stage has not run remotely |
| MIG-04 | A dedicated migration role in a controlled step | `MIGRATION_DATABASE_URL`; `.github/workflows/db-migrate.yml` (`workflow_dispatch` only, default branch, protected Environment; `test_ci_workflows.py`); its commands ran in a fresh archive copy against a scratch database (`local`). [cycle 1: deploy](evidence/2026-10-30-cycle-1-fix-round.md#deploy) | B, C, E | A hosted project; DEC-001; DEC-006 | PASS (a controlled step exists); the hosted run NOT VERIFIED |
| BILL-01 | One entitlement implementation returns the plan and the feature entitlements | Unit matrix (`test_entitlements.py`: the plan and the feature set for every row of §9.5). Both `/pro/insight` routes gate on `BillingService.require_feature` (`test_org_entitlements.py`, `test_billing.py`: a feature no plan lists is refused even to a Pro user). Mutation-checked: no features on a Pro decision, features on a Free one, a plan check in place of the feature check | B, C | — | PASS (mocked Stripe API). `decide()` returns the plan, the reason, the subscription, and `features`; no API response carries `features` yet |
| BILL-03 (Pro by product) | Pro is granted by `STRIPE_PRODUCT_PRO`; checkout sells only the two configured prices; the Stripe check names the other product of a configured price | `test_price_catalog.py` (the mapping table), `test_stripe_webhooks.py` and `test_stripe_adapter.py` (Stripe payloads and the SDK's objects), `test_billing_settings.py` (required, `prod_`, in sandbox and live), `test_stripe_check.py` and `test_diagnostics_adapters.py` (the check), `test_stripe_setup.py` (the printed line, one product), `test_billing.py` (`reconcile --apply` gives Pro back to a subscriber a price change dropped). Mutation-checked: the product match, the interval, the interval count, an unset product, the settings rules, the adapter's product and interval, the wiring, the check, the printed line. [ADR-0004 §16](adr/0004-cycle-1-adopted-decisions.md) | B, C | DEC-006 for the sandbox suite | PASS (mocked Stripe API; loopback stubs). The sandbox suite and `pnpm setup:stripe` NOT RUN; that Stripe accepts the custom product ID `prod_pro` NOT VERIFIED |
| BILL-02 to BILL-05, BILL-08 to BILL-11, BILL-14, BILL-15, BILL-17, BILL-18, BILL-19 (command and job), BILL-21 | Entitlements, checkout, webhooks, transitions, reconciliation, presentation | Unit matrix; billing integration tests (the pending update, the monthly to yearly switch, renewal recovery without a second entitlement event, the forged-webhook log without the body, and `reconcile --user` included; a deleted customer replaced whether its listing or its session is rejected, a status the code does not know leaving a payer's Pro in place through the real adapter and a loopback Stripe, and a customer Stripe does not answer for leaving the rest of a reconciliation checked); web unit tests | B, C | — | PASS (mocked Stripe API; real signature verification) |
| BILL-13 | Webhook processing completes well within platform and Stripe timeouts | None: PERF-01 to PERF-07 and the platform items of DEC-001 are NOT VERIFIED. The Stripe client allows 10 s per attempt and two retries (`StripeBillingProvider`) | D | DEC-001 (preview deployment); P7 | NOT VERIFIED |
| BILL-19 (scheduling) | The reconciliation job runs on a schedule | The cron is in the root `vercel.json` and equals the job registry (`pnpm test:vercel-build`, `test_outbox_jobs.py`); the job route is tested over HTTP with the setting on, off and unset (`test_billing.py`) | E | DEC-001 (a production deployment: previews never run crons) | NOT VERIFIED (Vercel Cron) |
| BILL-06, BILL-07, BILL-12, BILL-20, BILL-22 | Success-page re-read, checkout refusal (DEC-013 option B), Snapshot payloads, `checkout_blocked`, the user's re-read | `test_billing.py`, `test_stripe_adapter.py`, `test_entitlements.py`, `test_billing_rls.py`; web `features/billing` tests. Mutation-checked: expire before create, live re-read, retry replay, failure to close, replaced-session cleanup, a close that keeps a newer session, a repeated save that replaces nothing, users never take the last slot, a re-read counts against the Stripe-call bound, no shared bucket. BILL-12: the events `docs/integrations.md` lists are exactly the ones billing syncs on, count included (`test_stripe_event_docs.py`, 2026-12-11). [cycle 1: stripe](evidence/2026-10-30-cycle-1-fix-round.md#stripe) | B, C | The owner's approval of the behavior change (§23); DEC-006 for the sandbox run | PASS (mocked Stripe API); sandbox NOT RUN |
| BILL-23 | Portal configuration verified read-only; a misconfigured Stripe is visible | `test_portal_policy.py`, `test_stripe_adapter.py`, `test_stripe_setup.py`. Field names come from the installed SDK's types and ran against loopback stubs only. [cycle 1: stripe](evidence/2026-10-30-cycle-1-fix-round.md#stripe) | B, E | DEC-006 | PASS (mocked); a real portal configuration, `setup:stripe`, and the restricted-key permission NOT VERIFIED |
| BILL-16 | End-of-period cancellation exists: the Customer Portal does it for the user, and the API does it for a user Clerk reports as deleted (their open Checkout Sessions are expired and their subscription is set to end at the period's end; identity does not import billing). Immediate cancellation exists for the `incomplete` subscription of a deleted user only; for a paid one it is the adopter's, with refunds; since 2026-12-16 a deleted user's remaining token opens no Checkout Session and creates no customer (AUTH-07) | `test_deleted_user_block.py` (checkout `401` with no Stripe request); `test_user_deleted.py` (the event recorded once with the revocation, none for an unknown user; the deleted user's status read is `401`; the handler expires the open sessions before it reads the subscriptions, ends the subscription in each state that bills, cancels an `incomplete` one at once, leaves one that ends with its paid period alone and ends one whose cancel date is later, retries and alerts on a failure, and only logs with `log`), `test_stripe_adapter.py` (the exact requests, every key checked against the SDK's `SubscriptionUpdateParams` and `SessionListParams`), `test_stripe_check.py` (the check says it does not test write access), `test_billing_settings.py` (the default by mode), `test_modules.py` (the cross-module rule). Mutation-checked: no event, no subscription, a repeat, a subscription that is over, a swallowed failure, the default, no session expiry, expiry after the listing, no `incomplete` branch, an `incomplete` one ended at the period's end, a listing without `customer` or `status`, an outage swallowed while expiring | B, C | DEC-004 for the rest of deletion | PASS (mocked Stripe API; loopback stub). The real calls are NOT RUN (sandbox tests are written and skip without keys); Clerk's `delete_self` default and the Dashboard step are NOT VERIFIED |
| BILL-* sandbox | Real Stripe test-mode behavior (test clocks, portal) | `pnpm test:stripe-sandbox` (`apps/api/tests/sandbox/`, 9 tests: collects, and skips without a key); sandbox procedure in docs/integrations.md. Retry exhaustion is not covered. [cycle 1: stripe](evidence/2026-10-30-cycle-1-fix-round.md#stripe) | E | DEC-006 | NOT VERIFIED (the suite exists and has NOT been run) |
| BILL-ORG-01 | Interim organization gating | — | C | — | RETIRED (superseded by BILL-ORG-02, ADR-0002) |
| BILL-ORG-02 | Organization entitlement policy, DEC-002 (b) | Truth-table tests (`test_org_entitlements.py`); NT-12 | C | — | PASS |
| LLM-01 to LLM-10 | Port, normalization, bounded retries, limits, budget, privacy, mock, isolation, docs | Adapter tests (`test_llm_adapters.py`) and limit tests (`test_llm_limits.py`; the bound on checks in flight stays below the server threads: `test_llm_settings.py`); the hosts, auth headers and API version each provider sends (`test_llm_adapters.py`, `TestLLMProvidersOnTheWire`, against a stub transport: no provider was called); `disabled` mode (`test_llm_disabled.py`: no key or model, no provider, `200 not_configured` without the rate limiter); the operator policy (`test_llm_access.py`: the check answers where `GET /diagnostics/access` says available and `404` elsewhere, and a refused call uses no limit). [cycle 1: config](evidence/2026-10-30-cycle-1-fix-round.md#config) | B, C, D | — | PASS (mocked provider) |
| LLM-11 to LLM-17 | Generation, structured output, streaming, embeddings, usage and budgets, providers, order before cost | One set of cases over the five adapters and the mock, each against a loopback stub in the shape of its provider's reference; no provider was called (`test_chat_model_contract.py`: the end of a stream equals the complete answer, tool loops and parallel calls, every stop reason, structured output, another provider's content not sent, streams that end early); each adapter's exact request and its errors (`test_llm_anthropic.py`, `test_llm_openai.py`, `test_llm_gemini.py`, `test_llm_mistral.py`, `test_llm_openai_compatible.py`); retries, refusals, bounds and log lines (`test_llm_http.py`); the provider and address settings (`test_llm_settings.py`); the repair round (`test_language_model.py`); how much a Claude model thinks, set for the app or by a request, and a model that refuses the level (`test_llm_anthropic.py`, `test_language_model.py`, `test_llm_settings.py`, `integration/test_llm_limits.py`; since 2026-12-26, [record](evidence/2026-12-26-claude-setup-audit.md)); input size, places, calls per minute and their order (`integration/test_llm_limits.py`); embeddings: what each provider is sent and answers against loopback stubs, batches, retries, vectors of 1,024 numbers and length 1 (`test_llm_embeddings.py`); what is counted, a call without its usage included, which failures count, the places shared by generations and embeddings, a stream that is dropped, and when a budget refuses (`test_llm_usage_meter.py`); the counts, who reads them, the route, a removed user or organization, the job and a call that could not be counted, against PostgreSQL (`integration/test_llm_usage.py`); where vectors come from and which key goes to which address (`test_llm_settings.py`); the usage panel (`usage-panel.test.tsx`, `a11y-states.test.tsx`), shown below the assistant's conversation and read again after each answer (`app/assistant/page.test.tsx`, `assistant-panel.test.tsx`) and once its day has ended (`usage-panel.test.tsx`). Guide: [features/llm.md](../docs/features/llm.md), runs: [evidence](evidence/2026-12-22-toolkit-llm-usage.md). One exception to LLM-15: a stream that its caller drops without closing it, against the contract of `stream`, is not counted. The final runs: [record](evidence/2026-12-23-toolkit-features.md) | B, C, D | — | PASS (mocked provider, local database) for the test files named here, except LLM-17's thread of its own: NOT VERIFIED here, since no route of this pack calls the model, and each route that does answers for it in its own row. NOT RUN: a provider, a model server, the panel with a signed-in user |
| LLM real provider | Connectivity, text and embeddings with a real key | Sandbox check | E | DEC-006 | NOT VERIFIED |
| EMAIL-01 to EMAIL-05, EMAIL-07 | Port, adapter and mock; modes and startup refusals; the sandbox recipient rule; message limits, idempotency, bounded retries and concurrency; privacy; the check | `tests/unit/test_email.py` (the adapter's requests, headers, retries, refusals, deadline, redirects and domain parsing against a stub transport: no provider was called; one sender grammar in the settings and at run time; the mock; no address in a log or an error); `test_email_check.py` (each verdict of the check, and no email without `--send-test-events`; in `test_diagnostics.py` and `test_diagnostics_cli.py` until 2026-12-21, when they moved to a file the email pack owns); `test_platform_config.py` (an explicit `EMAIL_MODE` in preview and production). Mutation-checked. [record](evidence/2026-11-04-resend-integration.md) | B, C | DEC-015 for product emails | PASS (mocked provider) |
| EMAIL-06 | Sends from outbox handlers, with keys from the handler and the event | Documented (`docs/integrations.md#resend`, the service's docstring); no feature sends email yet | B | DEC-015 | NOT VERIFIED (no product email) |
| WEB-01 to WEB-06 | Web search: port and mock, bounds, order before cost, results as data, privacy, other modules and the assistant | `test_websearch_domain.py` (what is kept of a result), `test_websearch_adapters.py` (each provider's requests, answers and failures against stubs; nothing logs the key or the query), `test_websearch_service.py` (the order of the permission, the place and the limits), `test_websearch_settings.py` (startup refuses a provider without its key), `test_websearch_routes.py` (bounds, limits, errors, readiness, the check), `test_websearch_model_tools.py` (the tool, which gives nothing of the query back), `features/websearch/web-search-panel.test.tsx` (text only, links, states, axe), `pnpm check:packs`; the guide is [`docs/features/websearch.md`](../docs/features/websearch.md). No provider was called: what the adapters take from the providers' documentation is in [`docs/limitations.md`](../docs/limitations.md) The final runs: [record](evidence/2026-12-23-toolkit-features.md) | B, C, D | DEC-006 (a real search) | PASS (tested; mocked and local). A real provider NOT RUN |
| SCR-01 to SCR-07 | Requests to public addresses only; bounded reads; robots.txt; Markdown; limits; a site's pages; privacy | `tests/unit/test_public_http.py` (SCR-01, SCR-02: every spelling of a private address, the first and last address of each block of IANA's registries and the ones beside it whatever `ipaddress` says, DNS answers and redirects, TLS, the deadline against drips, compression bombs; against HTTP and TLS servers on the loopback address, which one test shows the default check refuses), `tests/architecture/test_http_clients.py` (SCR-01, SEC-01: every file that builds an HTTP client names the fixed host it talks to), `test_scrape_robots.py` (SCR-03), `test_scrape_direct.py`, `test_scrape_markdown.py` and `test_scrape_markdown_safety.py` (SCR-04, SCR-07), `test_scrape_cost.py` (processor time grows with the size on the largest hostile inputs), `test_scrape_service.py` and `test_scrape_routes.py` (SCR-05, SCR-07: the order before cost, the limits, the log line), `test_scrape_sitemaps.py` (SCR-06), `test_scrape_firecrawl.py` (a stub on the loopback address: no provider was called), `test_scrape_model_tools.py`, `test_scrape_mock.py` (the mock's pages: each address a made-up result list holds is a page of its own, another address too, none quotes its address), `features/scrape/scrape-panel.test.tsx` and `a11y-states.test.tsx` (what a page says is shown as text). Guide: [features/scrape.md](../docs/features/scrape.md) The final runs: [record](evidence/2026-12-23-toolkit-features.md) | B, C, D | — | PASS (mocked; local). No page on the internet and no Firecrawl account were requested (`NOT RUN`). A NAT64 prefix of a network's own is not recognised ([limitations](../docs/limitations.md)) |
| FILE-01 to FILE-09 | The store, direct uploads, only what was checked is used, tenancy, quotas, bounded extraction, downloads, nothing left behind, privacy | `tests/integration/test_files_api.py` (the three steps, a replaced object, two completions at once, quotas with two creates at once, the minute's and the day's uploads, the uploads under way, another organization, the download's headers, cascades, the sweep, a store that is down or refuses, no name or address in a log), `test_files_rls.py`, `test_files_model_tools.py`; `test_files_notices.py` and `test_files_notifications.py` (NTF-02 for a file that cannot be read: who is told, in which words, and who is not); `tests/unit/test_files_extraction.py` (each kind of file, what a spreadsheet's cells read as, hostile files, the bounds, work that grows no faster than the file), `test_files_extractor.py` (the child process, and nothing read where none starts), `test_files_s3.py` (the adapter against a loopback stub that checks its signature, and AWS's published examples), `test_files_local.py`, `test_files_probe.py`, `test_files_domain.py`, `test_files_notice_words.py`, `test_files_settings.py`; web: `upload-queue.test.ts`, `upload.test.ts` and `files-panel.test.tsx` (`src/features/files`), `a11y-states.test.tsx`, `lib/csp.test.ts`, `lib/env.server.test.ts`, `next-config.test.ts`; the page in a browser against the mock ([record](evidence/2026-12-22-toolkit-files.md)) The final runs: [record](evidence/2026-12-23-toolkit-features.md) | B, C, D | DEC-006 | PASS (local; the S3 adapter `mocked`: no store was called); a real S3-compatible store, and a browser signed in against Clerk, NOT VERIFIED |
| RAG-01 to RAG-08 | Tenancy, what is added, ingestion, bounds, hybrid search, models of vectors, cited answers, limits | `test_rag_rls.py` (forced row-level security as each runtime role: a request reads and writes its own owner's rows only, no passage sits on another owner's document, no document is made of another tenant's file; RAG-01); `test_rag_api.py` (a text, a file and, with `scrape`, an address, a long page said to be cut, a cut page of which nothing was read not said to be empty; a text that nothing is seen of refused, typed or read from a page, or ended as `no_text` from a file, and no passage made of such a stretch; an upload alone adds nothing; the same content once, also added twice at once; permissions and limits of each route; RAG-02, RAG-04, RAG-08); `test_rag_ingestion.py` (every step twice and resumed, what each request paid for kept, a run's 40 seconds, a used-up budget, no free place and a busy provider putting a document off at no cost of an attempt, what a waiting document says, its end after 72 hours, a text the model will not take, who a call is counted to, a failing provider, a delete while embedding, another model and the job `reindex-knowledge`, its queue when a day's budget is too small for it, a kept document that passes for no progress and hides no stuck one, no log line with a document or a query; RAG-03, RAG-06, RAG-08); `test_rag_search.py` (both lists fused, neighbours merged, a tenant of three passages beside thousands, the word search's 5,000 matches, documents told apart by their titles alone, the words of a heading and of a file's name, a file's passages labelled with their headings and with no word for no place, what is sent to the embedding model and the same again for another model, hostile queries, cited answers, an invented citation removed, a model that reads less at once, a passage that orders the model, no model call with nothing near, no token limit of its own, the time the search leaves and none left, an answer cut before a word; RAG-05, RAG-07); `test_rag_model_tools.py` (`search_knowledge`, declared `untrusted`, never repeating the query; RAG-08); `test_rag_notices.py` and `test_rag_notifications.py` (NTF-02 for a document that ends: who is told, in which words, nothing for a round that is put off or for the job's own work, a retry told again); `tests/unit/test_rag_notice_words.py` (the notice's words are the page's); `tests/unit/test_rag_page.py` (the server's time for an answer ends before the browser's deadline, and the page knows the words of an answer that never began); `test_packs_together.py` (the whole way with the mocks: a file, the document, the assistant's answer from it, the notice, the webhook and the tokens, and none of it for another organization; RAG-08, AST-03); unit tests of cutting, ranking and citing (RAG-04, RAG-05, RAG-07). Mutation-checked: the exact search that follows a short list of candidates, pgvector's iterative scan, the run start a joined passage keeps, the tool result's bound. One exception to API-05: adding a page by its address takes no `Idempotency-Key`; a repeated request reads and counts the page again, and the document is stored once. The page: `knowledge-panel.test.tsx` (each state and what is not set up, outsiders' words as text, citations as buttons by keyboard, nothing in an address or an analytics event; RAG-07), `paragraphs.test.ts` (a number in code cites nothing), `lib/api/use-processing-refresh.test.tsx` (one schedule while something is under way, in turn, and what one look finished told once) and the axe scans of `a11y-states.test.tsx`. Guide: [features/rag.md](../docs/features/rag.md) The final runs: [record](evidence/2026-12-23-toolkit-features.md) | B, C, D | — | PASS (mocked embeddings and model, local database: the lane's checks on `6ed4c79`, with 1,451 API tests and 1,688 web tests passed, and one look in a browser at the page against the API). No provider asked (`NOT RUN`) |
| AST-01 to AST-10 | Private conversations, bounded runs, read-only tools, results as data, the rule for addresses, typed events, repeats and interruptions, plain rendering, privacy, what an answer shows of where it comes from | `test_assistant_isolation.py` (row-level security: another member and an administrator read nothing), `test_assistant_api.py` (the bounds, repeats, interruptions, what refuses a run, no message or result in a log line), `test_assistant_gate.py` (what a call passes through, and the titles of a result's documents: cleaned, bounded, never an address to open), `test_assistant_addresses.py`, `test_assistant_history.py` (results as data, and no title sent to the model again), `test_assistant_stream.py` (the thread, the pings, the deadline), `test_assistant_settings.py`, `test_chat_with_documents.py` (with `rag`: an upload, the knowledge base, a question, and an answer that names the file, for a person and for an organization and for nobody else; AST-10), `test_model_tools.py`, `test_project_model_tools.py` (in it and in each pack's `test_<pack>_model_tools.py`, what a tool returns fits what a run keeps); `lib/api/assistant-stream.test.ts` (the events, a `401`, cut and silent streams), `features/assistant/markdown.test.ts` (text only, links, work that grows with the text), `features/assistant/assistant-panel.test.tsx` and `a11y-states.test.tsx` (the page, its states, axe), `features/assistant/sent.test.ts` and `answer-state.test.ts` (what is known of a message sent: its words are never lost; documents of an older API read as none), `pnpm check:packs`; the guide is [`docs/features/assistant.md`](../docs/features/assistant.md), with each edge case and its test. No provider was called. The final runs: [record](evidence/2026-12-23-toolkit-features.md) | B, C, D | DEC-006 (a real model) | PASS (tested; mocked and local), except the budgets AST-02 takes from LLM-15. A real provider NOT RUN |
| NTF-01 to NTF-06 | Notifications: privacy, one per key, kinds and preferences, plain text and inner links, the bell, retention | `tests/integration/test_notifications_rls.py` (NTF-01: forced row-level security, under both runtime roles); `test_notifications.py` (one per key, sent twice at once too; a kind turned off, a deleted user, a former member; mark all up to what was seen; the count to 99 over 5,000; retention, and that the prune reads no notification it keeps; no title or body in a log line); `tests/unit/test_notices.py` (the port's rules, the refusal inside a request among them: NTF-02 to NTF-04); `test_billing_outbox.py` (the first producer), `test_files_notices.py` and `test_files_notifications.py` (a file that cannot be read), `test_rag_notices.py` and `test_rag_notifications.py` (a document that is ready or failed), `test_packs_together.py` (a member finds it, another organization's does not); the bell and page tests and `a11y-states.test.tsx` (NTF-05). [2026-12-22-toolkit-notifications.md](evidence/2026-12-22-toolkit-notifications.md) The final runs: [record](evidence/2026-12-23-toolkit-features.md) | B, C, D | — | PASS (`local`). NOT RUN: a signed-in browser run with Clerk, and a deployment |
| HOOK-01 to HOOK-08 | Outgoing webhooks: ownership, what is offered, signatures, delivery and retries, public addresses only, endpoints rested and turned off, the list of deliveries, modes and privacy | `tests/integration/test_outgoing_webhooks.py` (HOOK-01 to HOOK-08, against HTTPS servers on the loopback address), `test_outgoing_webhooks_rls.py` (HOOK-01: forced row-level security and the narrow grants), `test_outbox_retry_later.py` (HOOK-04), `tests/unit/test_outgoing_webhooks_domain.py` (HOOK-03 with the Standard Webhooks test vector, HOOK-06), `test_outgoing_webhooks_guide.py` and `features/outgoing-webhooks/guide.test.ts` (the receivers of the feature page), `test_public_events.py` (HOOK-02), `test_public_http_send.py` and `test_outgoing_webhooks_sender.py` (HOOK-05), `test_outgoing_webhooks_settings.py` (HOOK-08), `test_outgoing_webhooks_composition.py` (HOOK-02: startup), `test_outgoing_webhooks_model_tools.py` (the assistant reads hosts alone), `features/outgoing-webhooks/webhooks-panel.test.tsx` and `a11y-states.test.tsx` (the page), the generated modules' tests (`<module>.created`); `test_files_webhooks.py` and `test_rag_webhooks.py` (HOOK-02 for files and the knowledge base: names, fields, owner, nothing for a round that is put off or for the job's own work), `test_packs_together.py` (the endpoint of the right organization is sent it, signed). Guide: [features/outgoing-webhooks.md](../docs/features/outgoing-webhooks.md) The final runs: [record](evidence/2026-12-23-toolkit-features.md) | B, C, D | — | PASS (mocked; local). No request went to anybody's endpoint and no receiver library was run (`NOT RUN`). Order of delivery is not promised (HOOK-04) |
| EMAIL real provider | A domain read and a send with a real key | `pnpm check:setup`, then `pnpm check:setup --send-test-events` | E | DEC-006 | NOT VERIFIED |
| OBS-01 to OBS-08, OBS-10 | Telemetry configuration, redaction, allowlists, non-blocking, leakage, flush after the response | Unit and leakage tests; outage tests; `test_telemetry_wire.py` (canaries absent from every payload a loopback stub received, in raw, URL-encoded, and JSON-escaped form, with a signed-in user's request, the real Clerk adapter against a stub provider, provider ID canaries, and no trace header at the provider); `test_request_telemetry.py` and `test_sentry_request_ids.py` (OBS-04, OBS-05; with Sentry's default integrations on); `test_sentry_scrubbing.py` (OBS-02, OBS-05: what Sentry is sent); `test_telemetry_flush.py`, `test_sentry_flush.py` and `test_posthog_analytics.py` (OBS-10); `test_analytics_events.py`, `test_posthog_analytics.py` and the web analytics tests (OBS-03: registry and runtime allowlist, `track.test.ts` for the browser's, and every option of `posthog.init` and `Sentry.init` pinned in `analytics.test.tsx` and `sentry-config.test.ts`; OBS-07: `posthog.init` sets the client-side event limit, and `analytics-rate-limit.test.tsx` shows the real SDK enforcing it, [ADR-0004 §24](adr/0004-cycle-1-adopted-decisions.md)); `test_sentry_tracing.py` (provider IDs in paths); the web `privacy.test.ts` and `sentry-scrub.test.ts`. Mutation-checked. Since 2026-12-11: `test_log_event_throttle.py` (OBS-07: an ERROR line reaches Sentry at most once a minute per call site and failure, through the real request stack too); `test_telemetry_wire.py` also checks that no payload holds the host name or the process's arguments; `src/sdk-loading.test.ts` (each browser SDK is imported only while its mode is enabled, [ADR-0005 §15](adr/0005-improvement-round-adopted-decisions.md)), the early-error tests of `sentry-config.test.ts`, and `src/lib/sentry-reporting.test.ts` (with `src/lib/error-reporting.test.ts`, the hand-off to each reporter). Since 2026-12-12: `test_sentry_tracing.py` also pins `unmatched` for a request no route matched, with the real SDK; `test_sentry_frame_paths.py` (no home folder in a frame, through the real scrub chain, code paths with `..`, `.` or doubled separators included); `test_telemetry_wire.py` also checks that no payload holds the home folder or the absolute path of the API's folder, and that a token in a path no route matches never arrives; the web `src/sentry.frames.test.ts` (paths with `..`, `.` or doubled separators included, resolved as the API resolves them), and `sentry-config.test.ts` and `sentry-canary.test.ts` (the processor is registered, and the real SDK sends repository-relative paths with its source lines still read) ([record](evidence/2026-12-12-owner-decisions-round.md)). Since 2026-12-16 ([record](evidence/2026-12-16-owner-answers-round.md)): `test_sentry_frame_paths.py` also checks a frame's `filename` (a compiled file or a relative path in a home folder, and an absolute path anywhere, through the real scrub chain) and a deployed layout (the API copied as `vercel build` lays it out, in a subprocess with the production options, sends `apps/api/app/...` as a checkout does); the web `src/sentry.frames.test.ts` (relative paths that name a home folder), `src/sentry.unmatched.test.ts`, `sentry-canary.test.ts` (the real SDK: a source-mapped path that climbs into a home folder; a request answered with the not-found page sent as `unmatched` with its origin only, in the segment, the error event and the trace header, with no proxy, with the proxy's run as a request of its own in the same trace (as `next start` records it) and inside the request's span; the proxy's own segment keeps its URL's origin only; a matched request keeps its route and its path, in its route's segment only), and `sentry-config.test.ts` (the hooks are registered); the `csp_report` line carries four reduced fields and no identity (OBS-04), at most 60 lines a minute per instance and the same report once a minute, with the count of what was left out (OBS-07) (`test_csp_reports.py`). The `posthog-js` import guard is on since the owner had the lint wiring applied on 2026-12-16 ([ADR-0005 §16](adr/0005-improvement-round-adopted-decisions.md)). Since 2026-12-25 `test_sentry_scrubbing.py` also holds that a URL in an exception message keeps no query string, and `test_redaction.py` the key shapes of the providers and the signature parameters of signed storage addresses (OBS-02). The web does the same: `sentry-scrub.test.ts` (no query of a URL quoted in an event's text) and `privacy.test.ts` (fragments, signed-address parameters and key shapes, its lists held to the API's). [cycle 1: obs](evidence/2026-10-30-cycle-1-fix-round.md#obs) | C, D | — | PASS (mocked transports); OBS-10's platform half NOT VERIFIED (DEC-001) |
| OBS real services | PostHog and Sentry capture without personal data | Sandbox inspection | E | DEC-006 | NOT VERIFIED |
| OBS-09 | Telemetry retention | Documentation; adopter checklist | E | — | PASS (documented; adopters set the periods) |
| FE-02, FE-03, FE-06, FE-10 | Boundaries, states, paywall, error mapping | ESLint bans; Vitest (an error code the web does not know shows the server's message for a 4xx and offers a retry for a 503: `client.test.ts`); account-free e2e. Since 2026-12-11 FE-03's validation state comes from one component (`TextField`, `FormError`: `src/ui/text-field.test.tsx` and the panel tests), and FE-10's field errors reach the form (`inputErrors`; `src/lib/api/errors.test.ts`) | B | — | PASS. The stricter FE-02/ENV-07 lint guards (`eslint.guards.mjs`) are on since 2026-12-16, when the owner had the wiring applied: `apps/web/eslint.config.mjs` spreads `guardConfigs`, and the wiring test of `boundaries.test.ts` runs (ESLint over `apps/web` found no problem when the wiring was applied, 153 files; on the tree of 2026-12-16 the full `pnpm verify`'s `web-lint` passed and no web test was skipped, `local`, [record](evidence/2026-12-16-owner-answers-round.md)); their exceptions for tests are pinned since 2026-12-12 ([record](evidence/2026-12-12-owner-decisions-round.md)). Under Services, FE-02 holds in the code, not at the environment level (T-22) |
| FE-05, FE-07 | Protected-route presentation; 404 page | Proxy default deny (`page-access.test.ts`, `proxy.test.ts`: mocked); client page gate (`page-gate.test.tsx`, `layout.test.tsx`: mocked); account-free e2e (the 307 to this app's own sign-in page, and the public pages: mocked). A signed-in user sees the 404 page (`not-found.test.tsx`; in a browser: sandbox only); a signed-out visitor to an unknown path is sent to sign-in. [cycle 1: web](evidence/2026-10-30-cycle-1-fix-round.md#web), [cycle 1: web2](evidence/2026-10-30-cycle-1-fix-round.md#web2) | B | The DEC-001 preview; DEC-006 | PASS (mocked). Whether the proxy runs inside a Vercel service: NOT VERIFIED. The real redirect after Clerk loads: NOT RUN (sandbox). The API authorizes every call either way |
| FE-15 | Pages are default-deny, in two layers | `page-access.test.ts` (walks `src/app`; a page that is public and not expected fails; a second root layout fails), `proxy.test.ts`, `page-gate.test.tsx`, `layout.test.tsx` (renders the real layout around every route, signed out). Built output: the seven pages are still static. Mutation-checked. [cycle 1: web2](evidence/2026-10-30-cycle-1-fix-round.md#web2) | B | — | PASS (mocked: all gate tests mock Clerk) |
| FE-16 | Operator tools follow the API's answer | `test_diagnostics_access.py` (unit and integration: agreement with the integrations route for eight configurations, no audit row or counter, the body is exactly `{"available": bool}`); `diagnostics-access.test.tsx`; `no-client-roles.test.ts`. [cycle 1: web2](evidence/2026-10-30-cycle-1-fix-round.md#web2) | B, C | — | PASS |
| FE-01, FE-04, FE-08, FE-09, FE-11 | Accessibility, session UX, error boundaries, keyboard, browser flows | Account-free tier: axe (WCAG 2.2 AA) on the landing page, `/sign-in`, and `/sign-up`; keyboard order; the sign-in-unavailable state; desktop and Pixel 7 (`pages.spec.ts` and `http.spec.ts`: 58 passed, 14 skipped in all on 2026-12-11, and 64 passed, 14 skipped on 2026-12-16, with `authenticated.spec.ts`; `mocked`, clerk-js blocked). Since 2026-12-11 the feature panels' states are scanned with axe (`src/a11y-states.test.tsx`, WCAG 2.2 A and AA, mocked), and `src/app/stylesheet.test.ts` keeps the stylesheet rules for reflow (1.4.10), forced colors and the marked current link (1.4.1); a `PanelBoundary` surrounds the projects panel, each generated panel, the LLM check and the integrations page (`src/ui/panel-boundary.test.tsx`); focus returns after an action, a Try again and a deletion (`src/ui/use-action.test.tsx`, `use-list-panel.test.tsx`, `use-focus-after-render.test.tsx`; jsdom). Since 2026-12-12 the billing pages' panels keep one `h1` in every state they render (FE-01), and focus returns to the Checkout or portal button after a redirect that failed (FE-09) (`billing-panel.test.tsx`, `billing-panel-redirect.test.tsx`, `pro-feature.test.tsx`, `checkout-confirmation.test.tsx`; jsdom). Since 2026-12-16 ([record](evidence/2026-12-16-owner-answers-round.md)) each placeholder of the page gate has one `h1`, which the page's own replaces, never both on screen (FE-01; `page-gate.test.tsx`; the 404 placeholder counted in `pages.spec.ts`), and `app/loading.tsx` has none; after a Checkout `409` removes its button, focus moves to the message that explains it, and back to it once the current plan is shown (FE-09; `billing-panel.test.tsx`); and the checkout confirmation page aborts its read under way when it unmounts (`checkout-confirmation.test.tsx`; jsdom). The 404 page's axe scan (WCAG 2 A and AA) runs in the sandbox tier only (`authenticated.spec.ts`): a signed-out visitor never sees that page. Since 2026-12-22 the open Tools menu ends on the screen from 320 to 768 px (`app/stylesheet.test.ts`; measured in headless Chromium over a stand-in API, `mocked`; its sandbox check in `authenticated.spec.ts` is NOT RUN). Since 2026-12-22 text that a person, a document or a page wrote takes its own direction (`dir="auto"`, or `bdi` inside an English sentence), so that right-to-left text is in the right order: a test per page (jsdom), and pages looked at in headless Chromium over a stand-in API (`mocked`). Error boundaries (FE-08): component tests of `error.tsx` and `global-error.tsx`. Every browser spec runs under the guard against an uncaught error, a violation of the enforced CSP (a report-only one is recorded on the test as an annotation; the guard's split is itself tested in `pages.spec.ts`), and a failing request of the app's own (`support/browser.ts`; `e2e-support.test.ts` fails when a spec that opens a page does not use it). Authenticated suites: `authenticated.spec.ts`, and `billing.spec.ts` for the paywall, Checkout initiation and the success redirect, on the same signed-in setup (`signedInTests`, `support/clerk-session.ts`) (sandbox). [cycle 1: test](evidence/2026-10-30-cycle-1-fix-round.md#test) | B | DEC-006 (Clerk sandbox) | NOT VERIFIED. The public pages PASS (mocked); the Clerk-drawn controls and the signed-in flows are NOT RUN |
| FE-13 | Feature folders and import boundaries | ESLint `import/no-restricted-paths` (`eslint.boundaries.mjs`); 23 tests lint real snippets through the real configuration; mutation-checked | B | — | PASS |
| FE-14 | Typed API client generated from OpenAPI | `tsc` with `@ts-expect-error` checks on paths and params; client tests | B | — | PASS |
| FE-12 | Frontend performance budgets | Measurements | D | Preview environment (DEC-001) | NOT VERIFIED (budgets adopter-owned; Core Web Vitals not measured) |
| SEC-01 to SEC-05, SEC-07, SEC-08, SEC-10, SEC-13 to SEC-15 | Validation, headers, secrets, audits, lockfiles, errors, licenses, webhooks, redirects | Tests; audits; gitleaks (CI: the pinned CLI, SHA-256 checked, over the history reachable from the commit; a pre-commit hook installed with `pnpm hooks:install`, which falls back to a pinned container image); the production dependency audit through npm's bulk advisory endpoint (`scripts/npm-audit-bulk.mjs`); license allowlist with reviewed exceptions; dependency install scripts blocked by an empty allowlist (`scripts/tests/install-scripts.test.mjs`, [ADR-0004 §28](adr/0004-cycle-1-adopted-decisions.md); that Vercel's installer honors it is NOT VERIFIED); the whole CSP pinned token by token, for production and for development (`csp.test.ts`), with Clerk's required hosts named per directive, except its telemetry host, which the CSP leaves out because the root layout and `next.config.ts` turn the SDK's telemetry off (`layout.test.tsx`, `next-config.test.ts`, [ADR-0004 §29](adr/0004-cycle-1-adopted-decisions.md)), and `'unsafe-inline'` kept (nonce CSP deferred, [ADR-0004 §11](adr/0004-cycle-1-adopted-decisions.md)); the other headers, HSTS for the host only ([ADR-0004 §24](adr/0004-cycle-1-adopted-decisions.md)), and the policy built for the providers that are on (`next-config.test.ts`); all of it on the built app (`e2e/http.spec.ts`). Since 2026-12-11: SEC-02 adds `Cross-Origin-Opener-Policy: same-origin-allow-popups` and `script-src-attr 'none'`, with no PostHog origin in `script-src`, checked on a static page, `/sign-in`, a `/_next/static` asset and the 404 page (`http.spec.ts`, mocked); SEC-01: every route is swept with hostile input and answers below 500, and a Stripe signature header that is not ASCII is refused as a forgery (`test_hostile_input.py`); SEC-04: the npm development tree is audited too (an advisory filed as malware, CWE-506, fails; others are reported), and Dependabot proposes the image pins (`scripts/pins/Dockerfile`, `test_update_pins.py`); SEC-05: `scripts/check-secret-scan.mjs --self-test` fails unless `.gitleaks.toml` flags each planted credential with its rule and stays quiet on public values and near misses (64 flagged and 96 quiet in the run of 2026-12-11), and `pnpm verify` runs it; SEC-14: Clerk redirects only to the authorized parties (`allowedRedirectOrigins`, `clerk-redirects.test.ts`); the API's transport headers and the refusal of the OpenAPI and docs routes in production (`test_transport_security.py`), and the webhook timestamp window to the second (`test_webhook_windows.py`). Since 2026-12-16 ([record](evidence/2026-12-16-owner-answers-round.md)): SEC-02 adds violation reporting (`report-to`, `Reporting-Endpoints`, `report-uri`) to the policy pinned in `csp.test.ts`, and the report-only Trusted Types policy of production builds (`csp.test.ts`, `next-config.test.ts`, `http.spec.ts`, mocked); SEC-04: a dependency version younger than 15 days is not installed (pnpm 10.34.9, `minimumReleaseAge` 21600 in `pnpm-workspace.yaml`; Dependabot's npm cooldown is 15 days; every version in `pnpm-lock.yaml` was at least 15 days old on 2026-12-16; `test_pnpm_release.py`), and the clerk-js the browser loads is pinned to the installed anchor (`next-config.test.ts`; the request the browser makes, `pages.spec.ts`, mocked; NOT VERIFIED against Clerk); SEC-07: pnpm 10 names the install scripts decided against in `pnpm.ignoredBuiltDependencies`, which `install-scripts.test.mjs` compares with its blocked list. [cycle 1: deploy](evidence/2026-10-30-cycle-1-fix-round.md#deploy), [cycle 1: web](evidence/2026-10-30-cycle-1-fix-round.md#web) | C | Owner reviews the license exceptions (§23) | PASS (as of 2026-10-30, `local`). The hook ran in a scratch repository (a clean commit passes, a planted key is refused); the CI scan has not run remotely |
| SEC-09 | Rate limiting (DEC-011) and resource-exhaustion controls | Per-user PostgreSQL counters for checkout, the portal, the billing re-read, LLM checks, diagnostics, and the membership miss refresh; a per-user write limit on every route of a signed-in user that writes and has no limit of its own (projects, generated modules, and what the packs let a user add, change or delete) (`WRITES_PER_USER_PER_MINUTE`; `test_write_limit.py` lists each write route as counted or exempt with its reason); one run at a time and a minimum spacing for a job started over HTTP (`test_job_guard.py`); payload, page, timeout, and concurrency bounds (§15.3); their tests. Since 2026-12-12 one `413` problem, title "Content Too Large", with the CORS headers, for both arms of the body limit, and the same problem for the MCP endpoint's own 64 KiB limit, each arm pinned at its boundary (`test_app_factory.py`, `test_transport_security.py`, `test_body_size_limit.py`, `test_mcp_routes.py`; [record](evidence/2026-12-12-owner-decisions-round.md)). Since 2026-12-16 the CSP report endpoint has limits of its own: a 256 KiB body (a browser's full batch of 100 reports fits), 100 reports a request, 120 requests a minute per instance counted in memory (`test_csp_reports.py`, unit and integration, local). Since 2026-12-25 an input holds at most 1,000 list items and object members in all, so a body full of invalid ones is one `422` (§15.3, `test_strict_input.py`, local). [ADR-0004 §17](adr/0004-cycle-1-adopted-decisions.md) | C | — | PASS (local). Known limits: the coarse per-IP rule is configured on the platform at deployment (DEC-011), not in code, and is not applied (`docs/limitations.md`); application limits count in fixed windows; the report endpoint's budget is per instance, in memory |
| SEC-06 | Static analysis (CodeQL) | Workflow defined; it passes remotely on `main` and on pull requests #16, #18 and #23 (2026-11-05, [evidence](evidence/2026-11-05-first-green-ci-and-dependency-updates.md)); the one alert a pull request introduced (#16: a test assertion) was read and fixed; the alerts on `main` were not read | C | Read the alerts in the repository's Security tab | PARTIAL (remote CI; the alerts on `main` NOT VERIFIED) |
| SEC-11 | Vulnerability reporting | SECURITY.md with an adopter placeholder enforced by `check:placeholders` | A | — | PASS (ADR-0002) |
| SEC-12 | Required review of migrations and workflows | `.github/CODEOWNERS` (15 paths: the migrations, `.github/` with the workflows, `scripts/`, the gitleaks files, `tools/factory/` (the factory's code, which CI runs through `pnpm verify`; `init-template` drops its rule from an adopter's copy, 2026-12-21), the dependency manifests and lockfiles, `vercel.json`, `next.config.ts`, `csp.ts`, the API's HTTP middleware) with a placeholder owner that `init-template --code-owners` fills (`test:init-template`; GitHub Enterprise Managed User logins accepted since 2026-12-12) and `check:placeholders` enforces ([ADR-0005 §22](adr/0005-improvement-round-adopted-decisions.md)); branch protection with code owner review is the owner's remote setting, left off while there is a single maintainer | A | Remote settings not authorized | PARTIAL: the file PASS (local); required review NOT VERIFIED (not applied) |
| TEST-01 | Tests are deterministic, with injected clocks and seeded randomness, and do not depend on wall-clock sleeps | Where code takes a clock, tests inject it. Counted at `1729bd0`: 34 `time.sleep(` calls in the API tests outside the sandbox suite, 19 `setTimeout(resolve` waits in the web tests, and 105 `perf_counter` or `monotonic` readings in 15 API test modules, some of which assert an elapsed-time bound (lock waits, concurrency, timeouts, flushes: there is no clock to inject). A loaded machine can trip them; fix round 2 gave several more room. Since 2026-12-11 the race sleeps of `test_billing.py` (the two webhook-burst tests) and of `test_maintenance_commands.py` wait on what the test controls (`tests/waiting.py`). The unchecked part is "no wall-clock sleeps" | B | — | PARTIAL (the sleeps and bounds above; TEST-02 applies to a flaky one) |
| TEST-02, TEST-04, TEST-05 | Test discipline | Review; labeled evidence; `pytest --require-db` instead of silent skips | B | — | PASS |
| TEST-03 | Exhaustive decision matrices; coverage reported | Review; the decision matrices are tested. `pnpm test:coverage` prints the coverage of the API (`pytest-cov`, with branches) and the web app (`@vitest/coverage-v8`) in the terminal and fails on nothing: a threshold is the adopter's decision ([ADR-0004 §19](adr/0004-cycle-1-adopted-decisions.md)). The command ran locally; no figure is recorded as evidence. [cycle 1: test](evidence/2026-10-30-cycle-1-fix-round.md#test) | B | A threshold (adopter); a recorded run | PARTIAL |
| TEST-06 | Two end-to-end tiers | Account-free: 56 passed, 14 skipped at cycle 1 (`mocked`; that cycle's final run, committed state, `--retries=0`), and 58 passed, 14 skipped in the full gate of the December 2026 round's final tree ([record](evidence/2026-12-11-improvement-round.md#results)); sandbox: `pnpm verify:sandbox` with no `.env` skips every part, exits 0, and prints a record that says NOT VERIFIED. Mutation-checked, including the guards for a CSP violation, an uncaught error, and a skipped handshake. [cycle 1: test](evidence/2026-10-30-cycle-1-fix-round.md#test) | B, E | DEC-006 | PASS (mocked) for the account-free tier; the sandbox tier NOT RUN |
| PERF-01 to PERF-07 | Performance scenarios | Reports per §15.2 | D | Preview environment (DEC-001) | NOT VERIFIED (all seven recorded **locally** for relative comparison only; PERF-03, PERF-04, and PERF-06 to be re-recorded with the corrected harness; no preview runs) |
| Performance acceptance | Approved targets met | §15.4 | D | — | RETIRED for the template: adopter-owned (ADR-0002) |
| CI-SEC-01 to CI-SEC-05 | CI security | Workflow review; `apps/api/tests/unit/test_ci_workflows.py` (every action pinned to a commit, no secrets and no `pull_request_target` in CI, the migration workflow is manual with least privilege and one secret); the first remote run (2026-11-01) failed in three jobs for reasons unrelated to security ([evidence](evidence/2026-11-02-readiness-audit.md)); since 2026-11-05 every job passes on pull requests and on `main` ([evidence](evidence/2026-11-05-first-green-ci-and-dependency-updates.md)). [cycle 1: deploy](evidence/2026-10-30-cycle-1-fix-round.md#deploy) | A, C | — | PASS (workflow review and tests; remote CI) |
| OPS-01 to OPS-03, §16.4, §16.5 | Deployment, rollback, operations | `docs/deployment.md` and `docs/operations.md`, written for topology B; nothing was deployed | E | DEC-001 (preview deployment; the owner's confirmation of B) | NOT VERIFIED (documented for the adopted topology; no procedure has run on the platform) |
| §16.1 Deployment configuration | Validate deployment configuration and build output locally; no deployment | `pnpm test:vercel-build` and the CI job `deploy-config`: `vercel build` of the root `vercel.json` with the pinned CLI, 15 checks, 41 planted defects caught (2026-12-16); `test_vercel_config.py`. [cycle 1: deploy](evidence/2026-10-30-cycle-1-fix-round.md#deploy) | A, E | — | PASS (local packaging evidence, TEST-04; the CI job `deploy-config` also passed remotely on `6f9f33f`); platform NOT VERIFIED (DEC-001) |
| Account deletion and export | Deletion and export behavior | — | E | — | RETIRED for the template: adopter-owned (ADR-0002); no feature ships |
| Integration diagnostics | Per-provider configuration report and checks; operator-only; no secrets; the command-line equivalent | Diagnostics integration, unit, and adapter tests (the Sentry check's: `test_sentry_check.py`, `test_sentry_reporter.py`, the web `sentry-check.test.tsx`); `GET /api/v1/diagnostics/access`; `pnpm check:setup` and `diagnose` (`test_doctor.py`, `test_diagnostics_cli.py`, `scripts/tests/preflight.test.mjs`); the Stripe portal check (BILL-23); `pnpm verify:sandbox` (`scripts/tests/verify-sandbox.test.mjs`). [cycle 1: onboard](evidence/2026-10-30-cycle-1-fix-round.md#onboard) | C, E | — | PASS (mocked providers); no command ran against a provider |
| Integration classification | Mocked, sandbox, or live per provider | Evidence records; `/integrations` checks in sandbox mode | E | DEC-006 | All providers **mocked** |

### Developer system (factory)

The requirements are in [§24](#24-developer-system-factory), and the status is that of 2026-12-22, after phase P2 of [the roadmap](01-plans/2026-12-21-factory-roadmap.md) (the CLI core) and its hardening. The hardening's record is [`2026-12-22-factory-hardening.md`](evidence/2026-12-22-factory-hardening.md). P2's record is [`2026-12-21-factory-p2-cli-core.md`](evidence/2026-12-21-factory-p2-cli-core.md): one full `pnpm verify` of P2's tree, the final review's fixes with their checks on the final tree (`pnpm verify` without the database steps and the API tests, which were not run, and the factory's tests on macOS, on Linux and on Node 22.12), the dry run against this repository, and what was not run. Each later phase moves its rows. A test file named here is under `tools/factory/tests/`. `PASS` is `local`: the tests ran on one machine, in temporary git repositories and data directories, with no Claude Code session and no provider. The remote CI ran P2's tree (`f9601fa`, green) on 2026-12-22 and has not run the hardening (NOT RUN: it was not pushed). Gate B applies to every row.

| Requirements | Summary | Verification | Gate | Blocked by | Status |
|---|---|---|---|---|---|
| FAC-01 | Intake: ready-spec front matter and sections; `factory intake validate` | Validation: `frontmatter.test.mjs` (the front-matter subset: CRLF, a byte-order mark and `---` lines in the body parse alike; a nested map is refused with its line; what is serialized reads back) and `intake.test.mjs` (each defect of a ready spec is named; criteria `AC-1` to `AC-n` with no gap; the sections; a scan of the intake folder; `factory intake` and `factory intake validate`) | B | P3 (the interview, FAC-02) | PARTIAL: validation PASS (local); the interview NOT VERIFIED |
| FAC-02 | The interview, `/factory:new` | — | B | P3 (needs Claude Code) | NOT VERIFIED (not built: P3) |
| FAC-03 | The CLI owns every transition, refusing illegal ones and stale results | `state.test.mjs` (every event of the transition table; an illegal one is refused naming the event and the state; a result for another run or for no run is refused; every state is reachable and none lies outside the table), `features.test.mjs` (the feature record and its one event line per change; two processes changing one feature lose no update), `runs.test.mjs` (`run start`, `record` and `answer` change a record only through the machine, and a stage hook can refuse a transition). The commands that apply merge, accept, reject, wait and unblock arrive with P4; the machine already refuses their illegal uses | B | — | PASS (local), for the transitions P2's commands apply; the commands for merge, accept, reject, wait and unblock are not built (P4) |
| FAC-04 | Recorded checks; approval needs a passing recorded check at the head; evidence is rendered from the records, labelled, with NOT RUN | The gate: `checks.test.mjs` (a check records its exit code, its head and dirtiness at its start, its head and tracked state at its end, and its tail; `passingCheckFor` counts only a clean pass of the command the configuration gives now, at the commit judged or before it with only the docs folder changed, whose HEAD and files did not change while it ran), `git-untrusted.test.mjs` (the worktree's files are compared with the commit as the CLI's clone holds it, with a fresh index: a filter, `core.worktree`, an exclude file, a forged index and a redirected `.git` file hide nothing and run nothing), `runs.test.mjs`, `runs-base.test.mjs` and `runs-commands.test.mjs` (an approval needs such a record and refuses a stale, quick-only or dirty one; it records the commit it approved), `protected.test.mjs` (a branch that changes what checks it is not approved without the owner's `factory permit`, and `.factory/` never) and `fence.test.mjs` (while the fence is on, a check that ran outside it counts for nothing). Not built: the evidence record rendered from the records, with its labels and NOT RUN | B | P3 (the verify stage) | PARTIAL: the gate PASS (local). A record attests that the worktree's tracked and unignored files were those of the commit it names, at the check's start and end. Ignored files such as `node_modules` are part of what ran and are not attested ([ADR-0008](adr/0008-factory.md#the-security-finding-of-p2-and-how-it-was-closed)); rendered evidence NOT VERIFIED |
| FAC-05 | Results carry their workflow's digest; a mismatch is refused | `state.test.mjs` (`fnv1a32`: the standard vectors, UTF-16 code units, eight lowercase hex digits) and `runs.test.mjs` (`record` refuses a result whose digest does not match, a result with its fields in another order, and a payload that is not `{result, digest}`) | B | — | PASS (local), for the CLI's refusal; the workflows that produce the digest are P3's. The digest guards against a result changed after its workflow produced it; it is not a signature (ADR-0008) |
| FAC-06 to FAC-09 | The plan, build, verify and review stages, including `--report-only` | — (P2 built what the stages call: `run start`, `check`, `record`, `answer`, `exec`) | B | P3 (needs Claude Code) | NOT VERIFIED (not built: P3) |
| FAC-10 | Retro and lessons: merge, repeats, check proposals, the brief, retirement, idempotence | The store: `lessons.test.mjs` (the file reads back as written; the brief ranks glob matches, then tags, then counts, keeps only active lessons and stops at its limit; a matching candidate bumps its lesson and the third sighting proposes a check; merging a feature's candidates twice counts them once; retirement and the cap; a glob is matched in linear time; every candidate value is checked as it is stored; a committed store is never written by a merge; `factory lessons list`, `brief` and `merge`). Not built: the retro that extracts the candidates | B | P3 (the retro stage) | PARTIAL: the store's operations PASS (local); the retro NOT VERIFIED |
| FAC-11 | Guess or park (D4, D8) | — (groundwork only: `config.test.mjs` refuses a configuration that drops D8's three parked changes, and `state.test.mjs` and `runs.test.mjs` cover the parked state and `factory answer`; no agent classifies a question yet) | B | P3 (the stages) | NOT VERIFIED (not built: P3) |
| FAC-12 | The owner's checkout: only owner-run commands write there; no push, PR, deploy or provider command | `init.test.mjs` (`factory init` writes the `factory` remote and the missing, empty stage folders, and nothing else in the checkout or its `.git`; a dirty checkout stays byte for byte and the clone carries none of its uncommitted files; a stage folder under `.git` is refused; `--dry-run` writes nothing), `repos.test.mjs` and `fence.test.mjs` (a command that the CLI runs for a feature can neither read nor write the checkout, and reaches no key, token, keychain or Docker socket). Not built: the commands and skills that write there with the owner present (`/factory:answer`, `/factory:morning`, `factory accept`), and the deny rules and sandbox of the agents' own sessions | B | P4 (the sessions' sandbox) | PARTIAL: `init`'s writes and the fence of the CLI's commands PASS (local); the rest NOT VERIFIED |
| FAC-13 | Runtime data in `FACTORY_HOME`, outside synced folders and repositories | `paths.test.mjs` (the default `~/Developer/factory-data`; a path that iCloud syncs is refused, directly and through a link; the data directory may not lie inside a git work tree), `store.test.mjs` (every write is atomic), `init.test.mjs` (a synced data directory is refused before anything is written; a checkout inside the data directory is refused), `config.test.mjs` (configuration is read only from the owner's checkout or the repository's clone, never from a worktree) | B | — | PASS (local) |
| FAC-14 | Registration (`factory init`, idempotent) and `factory doctor` | `init.test.mjs` (a second `init` changes nothing and says so; an interrupted one is completed, the copy of the git identity included; a clone whose identity was unset gets it back, and a key the clone sets is never overwritten; `--dry-run` lists what it would do; the clone holds only the main branch's history; names, branches and stage paths are checked before any write), `repos.test.mjs`, `doctor.test.mjs` (each check has a fix and a failure exits 1; a signed-out Claude Code fails and none of its output is printed; each registered repository's clone, the agents' repository, branch, remotes and stage folders; whether a fence can be made; whether the installed plugin has the CLI; nothing is written) and `shim.test.mjs` (the launcher runs the installed plugin's CLI and refuses to overwrite a file it did not write). The doctor's checks for launchd, `caffeinate` and GNU screen, and `init`'s session settings and watchdog, belong to FAC-18 and FAC-19 | B | — | PASS (local) |
| FAC-15 | Distribution: the plugin, the marketplace, `INSTALL.md`; template-only in adopters' copies | Template-only: `pnpm test:init-template` and `scripts/tests/verify.test.mjs` (an adopter's copy carries neither `tools/factory/` nor its code-owner rule, its `test:factory` script nor its verify step; links to it become plain text), `scripts/tests/code-owners.test.mjs`. [`INSTALL.md`](../tools/factory/INSTALL.md) says how to install what exists, the CLI. Not built: the plugin and the marketplace manifest (`.claude-plugin/`) | B, E | P3 | PARTIAL: template-only PASS (local); the rest NOT VERIFIED |
| FAC-16 | Stages on demand | — | B | P3 (needs Claude Code) | NOT VERIFIED (not built: P3) |
| FAC-17 | Quota: ceilings, learned costs, sleeping until the reset, pause and resume | — (the configuration stores and validates the ceilings, `config.test.mjs`; nothing uses them yet) | B | P4 (needs Claude Code) | NOT VERIFIED (not built: P4) |
| FAC-18 | The conductor and the watchdog | — | B, C | P1 (S1), P4 | NOT VERIFIED (not built: P4) |
| FAC-19 | The fence | For the commands the CLI runs (setup, the checks, `factory exec`, and git in the agents' repository): `fence.test.mjs` (what a command in it can read, write, reach and ask of the system, with the same probe outside as its control; without a fence nothing runs unless the configuration says so) and `proxy.test.mjs` (only the hosts the configuration names, on port 443), and [this repository's own `pnpm verify` inside it, with 43 probes](evidence/2026-12-22-factory-hardening.md#the-fence-against-the-real-checks). Not built: the sandbox of the agents' own sessions, and the conductor's refusal to start without it | B, C | P1 (the parts of S2 that need a Claude Code session), P4 | PARTIAL: the CLI's commands PASS (local, macOS); the agents' sessions NOT VERIFIED (not built: P4) |
| FAC-20 | Merge, morning review, accept, reject, notifications, the daily report | — | B | P4 | NOT VERIFIED (not built: P4) |
| FAC-21 | Parallel limits and the heavy lock | The heavy lock: `locks.test.mjs` (one holder among many racers; a stale lock is taken over one contender at a time, so no two hold it; locks survive a changed host name, a reboot and a holder's death) and `checks.test.mjs` (a heavy check holds the heavy lock until what it left running is gone), and `runs-commands.test.mjs` (a heavy command takes it under `factory exec` too). The limits (two features, load average) are stored in the configuration and applied by `factory next` in P4 | B | P4 | PARTIAL: the heavy lock PASS (local); the limits NOT VERIFIED |
| FAC-22 | Product mode | — | B | P5 | NOT VERIFIED (not built: P5) |
| FAC-23 | `--with factory` | — | B | P6; composable-integrations merged into `main` | NOT VERIFIED (not built: P6) |
| FAC-24 | The improvement program | — | B | P7; v1 accepted | NOT VERIFIED (not built: P7) |

### The integrations round (2026-12-26)

The requirements are in §10.10 to §10.16 and REPO-15 to REPO-20, and the record is [`2026-12-26-integrations-round.md`](evidence/2026-12-26-integrations-round.md). `PASS` has the meaning it has above: run locally, with every other system mocked.

#### API keys

| Requirements | Summary | Verification | Gate | Blocked by | Status |
|---|---|---|---|---|---|
| KEY-01, KEY-02, KEY-06 | What a key is, what is kept of it, and managing it | `tests/integration/test_api_keys.py`, `tests/unit/test_api_keys_domain.py`, `test_api_keys_in_this_repository.py`, `test_api_keys_rls.py`; `node scripts/check-bundle-secrets.mjs --self-test`, `node scripts/check-secret-scan.mjs --self-test` | A | DEC-018 (adopted) | PASS |
| KEY-03, KEY-05 | What a key may do, held in one place for every route | `tests/integration/test_access_keys_contract.py`, `test_api_keys.py`, `test_api_keys_sweep.py` | A | DEC-018 (adopted) | PASS |
| KEY-04 | The lookup before a context: one function, its own role, constant-time comparison | `tests/integration/test_api_keys_rls.py`, `test_api_keys.py` (the digest), `test_restore_procedure.py` (a restore hands the function back) | A | DEC-018 (adopted); the restore drill run with a copy of its script on a scratch database (`local`), `pnpm db:restore-drill` itself NOT RUN | PASS |
| KEY-07 to KEY-11 | Bounds, lifecycle, audit, the notice, turning off and the contract | `tests/integration/test_api_keys.py`, `test_api_keys_document.py`, `test_api_keys_cli.py`, `test_query_counts.py` (a key adds one worker transaction to a request, ARCH-08); `pnpm contracts:compat` | A | DEC-018 (adopted) | PASS |
| KEY-12 | The page | `apps/web/src/features/api-keys/api-keys-panel.test.tsx`, `src/a11y-states.test.tsx`, `src/lib/api/client.test.ts`; the account-free browser tier covers only its sign-in redirect | A | DEC-018 (adopted); a signed-in browser run NOT RUN (DEC-006) | PASS |
| KEY-13 | The API's reference | `apps/web/src/features/api-reference/model.test.ts`, `written.test.tsx`, `sources.test.ts`, `apps/web/src/app/api-keys/reference/pages.test.tsx`, `src/a11y-states.test.tsx`, `src/rendering-baseline.test.ts`; the account-free browser tier covers only its sign-in redirect | A | DEC-018 (adopted); a signed-in browser run NOT RUN (DEC-006) | PASS |

#### Reading the audit log

| Requirements | Summary | Verification | Gate | Blocked by | Status |
|---|---|---|---|---|---|
| AUD-01, AUD-02 | Who reads the audit log, held by the API and by the database | `apps/api/tests/integration/test_audit_log.py` (a member, another organization's administrator, someone in none, a personal context, a demoted and a removed administrator, by request); `test_audit_log_rls.py` (the same by query under the request role, and no change of a row); `test_rls.py` and `test_contract_conformance.py` (the grants, every operation and status) | B, C | — | PASS (local) |
| AUD-03, AUD-04 | What an entry shows; newest first, filtered, paged by position | `test_audit_log.py` (the entries projects write, impersonation, a deleted user, each filter, filters that cannot be read, cursors, ties and writes between pages, reads that write nothing); `tests/unit/test_audit_domain.py` (positions); `test_audit_log_rls.py` (a page is read from the index of its context, DB-02) | B | — | PASS (local) |
| AUD-05 | The export: range, numbers, size, hourly limit, its own entry, the role read again | `test_audit_log.py` (CSV and JSON Lines, the range and its ends, 10,000 entries and the size of an answer with the next part, the 11th of an hour, refused exports recorded and not counted); `test_audit_domain.py` (the bounds of the content); `client.test.ts` (the requests) | B, C | — | PASS (local) |
| AUD-06, AUD-07 | Text from outside, and CSV cells a spreadsheet would run | `test_audit_log.py` and `test_audit_domain.py` (each sign, full-width forms, tab and return, after a `;` and past a double quote there, the whole file read with either separator; hidden and bidirectional characters in every string) | B, C | — | PASS (local). NOT RUN: an export opened in a spreadsheet application |
| AUD-08 | The page | `features/audit-log/audit-log-panel.test.tsx` (the entries, filters, pages, refusals, the downloads and their parts); `a11y-states.test.tsx` (each state scanned); `e2e/http.spec.ts` (the page needs a session) | B | — | PASS (mocked). NOT RUN: a signed-in run in a browser with Clerk |

#### Feature flags

| Requirements | Summary | Verification | Gate | Blocked by | Status |
|---|---|---|---|---|---|
| FLAG-01 | Flags declared in code, the kernel's port, and every default in an app without the pack | `tests/unit/test_flag_port.py`; `tests/integration/test_flag_values.py` (a module asks through the kernel; a key declared twice stops startup); `tests/architecture/test_flag_keys.py` (every key written in the code is declared, and one a page asks for is browser-visible). Guide: [features/flags.md](../docs/features/flags.md) | B, C | — | PASS (`local`) |
| FLAG-02, FLAG-03 | One rule per flag, who decides first, and a percentage that keeps the same subjects | `tests/unit/test_flag_rules.py` (precedence; monotonic, independent and pinned buckets; bounds); `tests/integration/test_flags_api.py` (targets and percentages in both contexts; targets that do not exist; a deleted user) | B, C | — | PASS (`local`) |
| FLAG-04 | Operators only, before input; every change and refusal audited; the write limit; a change names what it replaces | `tests/integration/test_flags_api.py`; `test_contract_conformance.py`; `features/flags/flags-panel.test.tsx`, `ui/site-header.test.tsx` and `a11y-states.test.tsx` (the page) | B, C, D | DEC-018 (ADM-02: adopted by delegation) | PASS (`local`, mocked sign-in) |
| FLAG-05 | A caller's values of the browser-visible flags, and `useFlag` | `tests/integration/test_flag_values.py`; `lib/flags.test.tsx`; `lib/api/client.test.ts` | B, C | — | PASS (`local`) |
| FLAG-06 | No cache; a failed read answers the default, logged, and harms no transaction | `tests/integration/test_flags_api.py` | B, C | — | PASS (`local`) |
| FLAG-07 | The pack's own flag, seen on its page | `tests/unit/test_flag_rules.py`; `features/flags/flags-panel.test.tsx` | B | — | PASS (`local`) |

#### The operators' console

| Requirements | Summary | Verification | Gate | Blocked by | Status |
|---|---|---|---|---|---|
| BKO-01 to BKO-08 | The operators' console: operators only, no tenant's data, the outbox's counts and dead events, each job's last run, the migrations, the commands, the page | `tests/integration/test_backoffice.py` (BKO-01 to BKO-06: the `404` whatever is sent; a marker planted in a payload, a handler's and a job's error and `last_error` in no answer and no log line; no statement reads a payload; counts, cap, pages; each failure class written by the real dispatcher; job states and fencing; the privileges), `test_backoffice_cli.py` (BKO-07, run as a subprocess), `test_backoffice_plans.py` (BKO-03, BKO-04: 20,000 rows a state, each scan an index scan that stops at its limit; it fails without the index), `tests/unit/test_backoffice_domain.py` and `test_backoffice_release.py` (BKO-03 to BKO-06), `tests/unit/test_job_registry.py` (BKO-05: the port), `apps/web/src/features/backoffice/backoffice-panel.test.tsx` and `site-header.test.tsx` (BKO-08), `e2e/http.spec.ts` (the page and the routes refuse a visitor) | B, C, D | — | PASS (mocked IdP, local PostgreSQL). The page was not looked at by a signed-in browser, and nothing was deployed (`NOT RUN`) |

#### The public site

| Requirements | Summary | Verification | Gate | Blocked by | Status |
|---|---|---|---|---|---|
| SITE-01 to SITE-03 | Landing sections in placeholder words, the legal pages and their notice, the footer | `scripts/tests/site-template.test.mjs` (the template's sections and legal pages say placeholder words only; without the pack the home page keeps no wrapper of it); `app/public-pages.test.tsx` (one `h1`, the notice exactly while a placeholder is left); `features/site/components.test.tsx` (named regions, the footer); `features/site/legal-page.test.tsx`; `apps/web/e2e/site.spec.ts` (served signed out, on desktop and mobile); `pnpm test:compose --selection no-site` (the trimmed app's gates) | B | — | PARTIAL (mocked; local): the named test files passed, the browser spec in an earlier version. `test:compose` NOT RUN on the lane's own tree; see the record's final runs |
| SITE-04 to SITE-06, SITE-08 | Addresses from `APP_BASE_URL`, the sitemap, `robots.txt`, the manifest, descriptions and the preview image | `features/site/origin.test.ts` (the origin the build derives); `features/site/seo.test.ts` (only public pages; another pack's public page; no way of signing in; the image's size and type, and that no code draws one); `apps/web/e2e/site.spec.ts` (what the production build serves) | B | A deployment | PASS (mocked; local; the browser spec on an earlier commit). NOT RUN: a search engine or a link preview service reading a deployed app |
| SITE-07 | Not indexed unless a page asks, and never on a preview or staging deployment | `features/site/seo.test.ts` (a build for `preview`, and one for `production`); `features/site/indexing.test.ts` (every page and layout of `src/app`; a signed-in page or layout that asks, a listed page that does not, and one that would lose the preview image each fail it; checked by planting each in the real tree); `apps/web/e2e/site.spec.ts` (every prerendered page's HTML) | B, C | — | PASS (mocked; local) |
| SITE-09 | Static, and accessible | `rendering-baseline.test.ts` and `pnpm build:check` (every page prerendered); axe in `app/public-pages.test.tsx`, `features/site/components.test.tsx` and `apps/web/e2e/site.spec.ts`; the headers' tests unchanged | B | — | PASS (mocked; local) |
| SITE-10 | A renamed project fails while the public site's text is a placeholder or the template's own | `scripts/tests/site-placeholders.test.mjs` (with a community placeholder too, both are named; a legal page copied to a new page, and the template's headline, are named too); `scripts/tests/site-template.test.mjs` (each listed file holds the words looked for); `pnpm test:init-template` (a renamed copy is refused by name, then passes once the text is written) | A | — | PARTIAL (local): the script's tests pass. `test:init-template` NOT RUN on the lane's own tree since its repair; see the record's final runs |

#### Connectors

| Requirements | Summary | Verification | Gate | Blocked by | Status |
|---|---|---|---|---|---|
| CONN-01 to CONN-03 | The operator's list, the read-only declaration, and what a server says of its tools | `tests/unit/test_connectors_domain.py` (only a listed tool; every other declaration of read-only refused; collisions; descriptions; each refused schema; CPU time of the largest), `test_connectors_service.py` (a changed tool is not called), `tests/integration/test_connectors_assistant.py` (only listed, read-only tools reach the model; no name of the application's can be taken) | B, C | — | PASS (`local`: servers played by the tests). A real server NOT RUN |
| CONN-04 | Results as untrusted text, no address learned, bounded arguments | `test_connectors_assistant.py` (an address in a result is never one the assistant may open, nor a source), `test_connectors_domain.py`, `test_connectors_service.py`; `tests/unit/test_model_tools.py`, `test_assistant_gate.py` (`ModelTool.teaches_addresses`) | B, C | — | PASS (`local`) |
| CONN-05 | Streamable HTTP, both eras of the protocol, configured addresses, one deadline, bounds | `tests/unit/test_connectors_client.py` (against HTTP and HTTPS servers on the loopback address: headers, streams, the handshake, redirects, certificates, a slow and a huge answer), `test_connectors_service.py` (the lists asked at once, within their own window), `tests/architecture/test_http_clients.py` | B, C | DEC-006 (a real server) | PASS (mocked; local). No real server (`NOT RUN`) |
| CONN-06, CONN-07 | Settings and their refusals; the mock server and ENV-02 | `tests/unit/test_connectors_settings.py`, `test_env_example.py`, `tests/integration/test_connectors_assistant.py` (a first run calls a built-in tool; no socket), `test_composition.py` | B, C | — | PASS (`local`) |
| CONN-08 to CONN-10 | Permission, limits, what is sent and logged, the check | `test_connectors_service.py` (limits, places, permission, no argument or result in a log line), `test_connectors_client.py` (the headers of a request and no other), `test_connectors_assistant.py` (past a limit), `test_connectors_probe.py`, `tests/integration/test_diagnostics.py` | B, C | — | PASS (`local`) |

#### Containers

| Requirements | Summary | Verification | Gate | Blocked by | Status |
|---|---|---|---|---|---|
| HOST-01, HOST-02 | Images that refuse to be a development environment; the compose file runs the whole app, the web port alone published | `apps/api/tests/unit/test_docker_stack.py` (services, networks, ports, pinned bases, the numbered user, health checks, build contexts, the `APP_ENV` guards, versions held to the rest of the repository); `pnpm test:docker` (both images built, the stack up and healthy, health, readiness, the home page, a signed webhook through the web app, the refusals of `APP_ENV`, restarts) | B | A remote run of the CI `docker` job (nothing pushed); a hosting platform | PASS (`local`). NOT RUN: the CI job; NOT VERIFIED: any hosting platform |
| HOST-03, HOST-06 | No default secret, none in an image; the API on the restricted login; read-only containers without privileges | `test_docker_stack.py` (required variables, no literal secret, the owner's password emptied for the API, build arguments public only, `read_only`, capabilities); `scripts/tests/docker-stack.test.mjs` (the search of layers and history, and what it must find); `pnpm test:docker` (the refusals, users and file systems, the search of the images for planted secrets, environment files, certificate and proxy values) | C | — | PASS (`local`) |
| HOST-04, HOST-05 | The crons of `vercel.json` called over HTTP with `CRON_SECRET`, which goes nowhere else | `apps/api/tests/unit/test_docker_scheduler.py` (the expressions, the loop on a fake clock, calls against a local server: no redirect, no proxy, no secret in a log line, every cron of `vercel.json` read); `pnpm test:docker` (`--list` against `vercel.json`, one job answered 200) | B, C | — | PASS (`local`). NOT RUN: a day of scheduled minutes |
| HOST-07, HOST-08 | `pnpm test:docker`, its CI job, and builds behind a proxy or with a certificate authority | `scripts/tests/docker-stack.test.mjs`; `pnpm test:docker` with a proxy, a certificate bundle and canary values in the environment | A | A remote run of the CI job (nothing pushed) | PARTIAL (`local`): the CI job has not run |

#### The catalogue, `pack:take` and the toolkit's MCP server

| Requirements | Summary | Verification | Gate | Blocked by | Status |
|---|---|---|---|---|---|
| REPO-15 | The features as data, readable without a clone | `scripts/tests/catalog.test.mjs`: the committed file against what is generated now, the schema, every pack with its requirements, settings, paths and commands, the same output twice, and what stops the generation, `local` | A | - | PASS (local) |
| REPO-16 | `pnpm pack:take` copies features into another codebase | `scripts/tests/pack-take.test.mjs`: the copy against the guide's own shell function, needed guides, `--dry-run`, `--json`, a second run, and each refusal; a copy of every list run in an empty folder, `local` | A | - | PASS (local) |
| REPO-17 | The toolkit's MCP server | `scripts/tests/toolkit-mcp.test.mjs` spawns it under Node's permission model and speaks both generations of the protocol, malformed input included; the protocol's Python client library was run against it once, `local` | A | No session of a coding agent has used it | PARTIAL (local) |
| REPO-14 (start without git) | An app from a downloaded archive, with two commands | `scripts/tests/tarball.test.mjs`: an archive made by `git archive`, unpacked and initialized by the README's two commands, `local` | A | No archive was downloaded from a host | PARTIAL (local) |

#### Skills, entry files and a dev container

| Requirements | Summary | Verification | Gate | Blocked by | Status |
|---|---|---|---|---|---|
| REPO-18 | Agents find the rules and the features | `scripts/tests/agent-entry.test.mjs` (the two pointers hold nothing else; no tracked file outranks `AGENTS.md`; the root `AGENTS.md` opens on `llms.txt`; `llms.txt` parsed against its format, its links resolved, every guide and skill named, its commands existing; the address in the README, the index and `llms.txt` is the catalogue's); `scripts/tests/agent-files.test.mjs` and `scripts/tests/adopter-agents.test.mjs`, kept in apps; `scripts/tests/packs.test.mjs` (a coding agent's `.gemini/` is not the `llm` pack); `scripts/test-init-template.mjs` (an app keeps the pointers, and its tests of them pass), `local` | A | That each agent loads them was read in its documentation or source, not tried | PARTIAL (local) |
| REPO-19 | Skills for the three common tasks | `scripts/tests/agent-files.test.mjs` (front matter and the format's limits, equal copies, `add-module`'s commands exist); `scripts/tests/agent-entry.test.mjs` (the three in both folders); `scripts/test-init-template.mjs` (an app has `add-module` alone in both), `local`. The format's reference validator: NOT RUN | A | — | PARTIAL (local) |
| REPO-20 | A dev container, and the start of an agent in a sandbox | `scripts/tests/dev-container.test.mjs` (pins by digest and equal to the repository's; the two commands and nothing else; `database.sh` waits for the daemon, run with stand-ins); `scripts/tests/agent-files.test.mjs` (the setup guide's commands and scanner image), `local`. The image was built from the `Dockerfile` and tried with the feature's install script: bootstrap, the database at start, migrations, `check:setup` ([evidence](evidence/2026-12-26-integrations-round.md#skills-entry-files-and-a-dev-container)). `devcontainer build` with the feature from its registry: NOT RUN | A | A machine that reaches the feature registry's downloads | PARTIAL (local) |

## 22. Required Handoff Report

Every implementation phase, and the final handoff, reports:

- Changes made and affected modules.
- Architectural decisions and deviations, with links to ADRs.
- Tests actually executed and their results, with evidence links and integration modes.
- Security and performance verification completed.
- Deployment verification and external integration coverage (mocked, sandbox, or live per provider).
- Open decisions and blockers.
- Known limitations and residual risks.
- Documentation changes.
- Local commit identifiers, if commits were created.
- Explicit confirmation that no unauthorized push, publication, deployment, or release occurred.

The report clearly distinguishes verified behavior from assumptions, mocks, and untested integrations.

---

## 23. Current Status (2026-10-31)

- **Implemented:**
  - **Python API as a modular monolith** (ADR-0003):
    - a shared kernel, and the modules identity, billing, projects, llm, and diagnostics, all with identical layers;
    - request-scoped transactions with separate request and worker pools, a client-side deadline on every database round trip, and transparent replacement of connections that died while idle;
    - a transactional outbox with after-response dispatch;
    - scheduled jobs (CLI and secret-protected HTTP for Vercel Cron);
    - composed per-module settings;
    - migrations with forced RLS: core schema, outbox, the billing tables and their reconciliation bookkeeping, membership verification, the outbox lease index, the `app_login` runtime role and its assertion, per-command project policies, the open Checkout Session per user, the impersonating actor on audit entries, the per-job run guard (`job_runs`), the relink of a deleted Stripe customer (the subscriptions table no longer references the customer link), and, on 2026-12-16, the deletion mark on users, the stored responses of keyed creates (`idempotency_keys`) and the outbox's claim order index.
  - **Cycle 1 additions** ([record](evidence/2026-10-30-cycle-1-fix-round.md); decisions in [ADR-0004](adr/0004-cycle-1-adopted-decisions.md)):
    - the API logs in as `app_login`, never the table owner, and refuses an unsafe login role in preview and production (DB-11);
    - module-declared errors, 5xx reports, composition that fails loudly, and route authorization declarations that fail closed (API-07, ARCH-18, TEN-02); sessions started by someone else are refused unless allowed (ADM-03);
    - billing: DEC-013 option B, the user's own re-read, the read-only portal check, `pnpm setup:stripe`, and the opt-in sandbox suite (BILL-06, BILL-07, BILL-22, BILL-23);
    - configuration bound to the platform and to its origins (ENV-09), and `LLM_MODE=disabled`;
    - telemetry: internal user and organization IDs on logs and error events, a runtime analytics allowlist, module-owned events, and a flush after the response (OBS-03 to OBS-05, OBS-10).
  - **Round 1b and fix round 2 additions** ([record](evidence/2026-10-31-round-1b-cycle-2-fix-round-2.md); decisions in [ADR-0004 §16 to §26](adr/0004-cycle-1-adopted-decisions.md)):
    - billing: Pro granted by the Stripe product (BILL-03), Checkout offers cards only (BILL-05), a deleted Stripe customer is replaced at the next checkout (BILL-04), a deleted Clerk user's subscription is set to end at the period's end (BILL-16), the scheduled job applies Stripe's state outside mock mode (BILL-19), a paying subscription no plan matches is shown as such (BILL-20), and a rejected Stripe key is reported at error level (BILL-23);
    - identity and database: the login-role guard also refuses membership in a `CREATEROLE` role (DB-11), `db:api-login` prints the transaction pooler port, an optional `CLERK_AUDIENCE` (AUTH-01), migrations and shell scripts stay on LF (MIG-01), and `POST /api/v1/llm/check` follows the diagnostics operator policy (LLM-06);
    - web: same-origin credentials on API calls so a protected preview answers, HSTS for the host only and the CSP and headers pinned token by token (SEC-02), PostHog's client-side limit written out (OBS-07);
    - telemetry privacy: provider IDs replaced in the URLs Sentry gets, no trace header to a provider, analytics property names refused by word, no commit data in the Sentry build (OBS-02, OBS-03);
    - tooling: the lock is asserted (`uv sync --locked`), `pnpm verify` ends NOTHING RAN when no step passed, `pnpm build:check` reads no `.env`, the generator extends the contract sweep and is checked on the whole suite (ARCH-17), the link check resolves `#fragments`;
    - tests that pin existing behavior: grants, policies, constraints, the token verifier's bounds, provider hosts and headers, production guards, CORS, billing transitions and concurrency, tenant keys and the paywall, error boundaries. Each was mutation-checked.
  - **Cycle 3 review and fix round 3 additions** ([record](evidence/2026-10-31-cycle-3-fix-round-3.md); decisions in [ADR-0004 §27 to §29](adr/0004-cycle-1-adopted-decisions.md)):
    - billing: a deleted user's open Checkout Sessions are expired and an unpaid `incomplete` subscription is cancelled at once (BILL-16), a deleted customer is also replaced when Checkout rejects the session (BILL-04), a Stripe status the code does not know leaves the stored state alone (BILL-19, BILL-22), the Stripe check says it does not test write access to Subscriptions, and the opt-in sandbox suite reaches the calls of fix rounds 2 and 3 (9 tests, NOT RUN);
    - tooling: dependency install scripts run only from an allowlist, which is empty (SEC-07), the generator check stops at files git does not track and runs each generated module's own tests (ARCH-17), the CI jobs `api` and `web` take no key that could skip them (REPO-03), `pnpm build:check` builds from an allowlisted environment, `pnpm api:lock` (REPO-04), the migration runner names a line-ending change, and a test compares the manual-steps checklist with the guides;
    - web: the template sends Clerk no SDK telemetry and the CSP drops its host (SEC-02), and the `/api/v1` proxy timeout is pinned;
    - tests that pin existing behavior: the customer lock of a replacement, the `billing_customer_relinked` log, the personal-data word list, and the other guards the cycle 3 mutation review found nothing testing, each mutation-checked;
    - the last documentation pass: the A3 list, the webhook secret without the CLI, the port fallback, the first-preview checks, and the owner's path (the record lists each row).
  - **Transactional email (DEC-015, 2026-11-04; [record](evidence/2026-11-04-resend-integration.md)):** the `email` module (a sender port, the Resend adapter over HTTPS, a mock, the sandbox recipient rule, and the integration check on `/integrations` and in `pnpm check:setup`), `EMAIL_MODE` in every environment, and the setup and deployment steps S13 and D18 (EMAIL-01 to EMAIL-07). No product email is built.
  - **Improvement round (2026-12-11; [record](evidence/2026-12-11-improvement-round.md); decisions in [ADR-0005](adr/0005-improvement-round-adopted-decisions.md)):**
    - agents: an MCP surface for AI agents, off by default and read-only, with a `list_<module>` tool for each generated module (DEC-016, §7.5);
    - API contract: operation IDs named after their handlers, the bearer scheme and the required headers declared, a committed `ErrorCode` list, and a compatibility check that fails a breaking change without a version bump (API-08, API-09; `info.version` 0.2.0);
    - architecture: typed and versioned outbox events, jobs and subscriptions contributed by the modules, tenant predicates from one helper, guarded tenant writes, and thread reservations declared per module (ARCH-15, ARCH-18, TEN-03, TEN-07);
    - authentication: session tokens only (AUTH-01), a declared permission granted in a context the request resolved (TEN-02), the proxy's own sign-in redirect, and a 403 for an origin not set up for sign-in;
    - data: a write after a membership read commits or rolls back with the request (ARCH-14), database URL faults named at startup, an optional idle-in-transaction limit, and a migration runner that refuses a database the Supabase CLI migrated and an `INVALID` index, with `--plan`;
    - operations: an operator's LLM check audited (ADM-01), ERROR log lines throttled before Sentry (OBS-07), no host name or process arguments in Sentry events, jittered retries for the LLM and Resend clients, and browser SDKs loaded only while enabled;
    - quality tooling: the API tests in parallel (pytest-xdist, at most four workers; each worker hands its contract problems to the controller, so DEC-007's end-of-session check holds), test sessions that create their databases one at a time and fail on a database error once the server has answered, the contract check and the secret scanner's self-test in `pnpm verify`, its table on the GitHub Actions run page, and a prerender check in `pnpm build:check`;
    - security: `Cross-Origin-Opener-Policy` and `script-src-attr 'none'` (SEC-02), no PostHog scripts, Clerk redirects limited to the authorized parties (SEC-14), the npm development tree audited for malware (SEC-04), Dependabot for the image pins, and a `CODEOWNERS` placeholder (SEC-12);
    - web: panel error boundaries, focus after actions, field errors from the API, and reads aborted once unwanted (FE-01, FE-03, FE-08 to FE-10).
  - **The owner's decisions of 2026-12-12 ([record](evidence/2026-12-12-owner-decisions-round.md); answers in [ADR-0005](adr/0005-improvement-round-adopted-decisions.md#answered-by-the-owner-on-2026-12-12)):** every section of ADR-0005 confirmed, DEC-016 resolved, and what the answers asked for built:
    - authentication: the API requires a session token's `cat` header (AUTH-01), and the web client retries after a `401` only with a token of the same session, for every request (AUTH-06);
    - agents: an access token's lifetime capped by `MCP_ACCESS_TOKEN_MAX_LIFETIME_SECONDS` (AGT-03), a tool's database work in read-only transactions (AGT-05), and three more character ranges removed from tool results (AGT-07);
    - API contract: the `409` that the billing sync declared and no code path answers dropped from the document (no billing behavior changed), no redirect for a trailing slash, and one `413` problem with the CORS headers (API-02, API-08, SEC-09; `info.version` stays 0.2.0);
    - data: migration `20261212000100` narrows the runtime roles: a `NOLOGIN` owner for `app.lock_my_membership`, no worker read of `app.projects`, column-level `UPDATE` on `app.users`, an outbox event-type allowlist for requests, and audit entries bound to the request's organization (DB-06, DB-11);
    - architecture: names also refuse six invisible or separator characters, and generated tests assert every refusal; a builder that fails before the container exists closes what was built; `DomainEvent.upgrade` refuses a zero-argument `super()` (ARCH-15, ARCH-18);
    - operations: no home folder in Sentry stack frames (API and web server), an API request no route matched sent as `unmatched` with its origin only, and a catalogue of the API's log events in `docs/operations.md` (OBS-02, OBS-08);
    - tooling: `--code-owners` accepts Enterprise Managed User logins (SEC-12), and the web lint guards' test-only exceptions, so wiring them meets no error;
    - web: one `h1` in every state the billing panels render and focus back after a failed redirect (FE-01, FE-09), and abort signals for the billing panels' reads and the analytics provider's lookup.
  - **The owner's answers of 2026-12-16 ([record](evidence/2026-12-16-owner-answers-round.md); the answers, and the details of how each was built, adopted by delegation and awaiting the owner's confirmation, in [ADR-0006](adr/0006-owner-answers-round-adopted-decisions.md)):** the questions and proposals left on 2026-12-12 answered, and what the answers asked for built:
    - authentication: both verifiers refuse a time claim that is no JSON number and a token that expires at or before its issue time (AUTH-01, AGT-03); a deleted user's remaining token is refused, and nothing provisions or restores the user (AUTH-07, migration `20261216000100`, expand);
    - API contract: an optional `Idempotency-Key` on creates, in the projects module and every generated module, the web client sending one per submission (API-05, migration `20261216000200`, expand); the last-resort `500` with the CORS headers, problem titles from a fixed table of reason phrases, and the reverse status check at the end of a full test run (API-02, API-04, API-08); a public endpoint for CSP violation reports. Every contract change is additive (`info.version` stays 0.2.0);
    - architecture: `Container.close` runs every closer and logs each failure, the cleanup after a failed startup also closes the database's pools, the newest first, and startup refuses a route or agent tool that declares a permission no module registers (ARCH-18, TEN-02);
    - data: the outbox claims first attempts before retries, with a retry schedule in time (30 s doubling to an hour) and the index of migration `20261216000300` (ARCH-15); `pnpm check:setup` names each event type a module records in requests that no outbox insert policy allows, with the policy to add (DB-06);
    - operations: a frame's `filename` rewritten as its `abs_path`, deployed API paths that start with `apps/api/`, a web request answered with the not-found page sent as `unmatched` with its origin only, and the bundle secret scan inside the web service's Vercel build (OBS-02, OBS-08, ENV-07);
    - security and supply chain: pnpm 10.34.9 with a 15-day minimum release age and Dependabot's npm cooldown to match (SEC-04, SEC-07), a pinned clerk-js (SEC-04), and CSP violation reports to the API's own endpoint with Trusted Types in a report-only policy (SEC-02, SEC-09);
    - web: one `h1` in each placeholder of the page gate (FE-01), focus to the message after Checkout's `409` (FE-09), and the checkout confirmation page's read aborted on unmount;
    - tooling: the web lint guards wired at the owner's request (next step 4 below);
    - billing, the round's one behavior change, approved by the owner (§17 rule 5): a deleted user's remaining token can no longer open a Checkout Session or create a Stripe customer (AUTH-07);
    - kept as proposals, by the owner's decision: re-admission priority under overload, an idle-in-transaction limit of 120 s (the limit stays off), MCP write tools, migrations with `CREATE INDEX CONCURRENTLY`, a root well-known metadata path for MCP, and per-provider limiters ([`docs/limitations.md`](../docs/limitations.md#follow-ups-in-the-code)).
  - **Composable integrations (2026-12-19 to 2026-12-21; the owner's direction of 2026-12-19, and the choices adopted by delegation, all confirmed by the owner on 2026-12-22, in [ADR-0007](adr/0007-composable-integrations.md)):** six optional packs then, thirteen since the toolkit features, twenty since the integrations round (billing, error monitoring, analytics, email, the LLM check and the MCP surface), each kept or removed by `pnpm init-template --with`, the selection recorded in the app's `AGENTS.md` and picked once (REPO-13, REPO-14); the manifest, the marker engine and the footprint check (`pnpm check:packs`, a step of `pnpm verify`); the selection runs (`pnpm test:compose`, CI job `compose`); provider-neutral analytics and error-reporting ports with no-op adapters in the core; the billing statements of the core schema moved to the billing migration (D-005).
  - **The factory, phase P2 of its roadmap (2026-12-21; [record](evidence/2026-12-21-factory-p2-cli-core.md); decisions in [ADR-0008](adr/0008-factory.md), adopted by delegation and confirmed by the owner on 2026-12-22):** the `factory` command line's core in `tools/factory/`, template-only; its requirements are [§24](#24-developer-system-factory), their status is the last table of §21, and the phases that follow are in [the roadmap](01-plans/2026-12-21-factory-roadmap.md).
  - **The factory's hardening (2026-12-22; [record](evidence/2026-12-22-factory-hardening.md); choices HC-1 to HC-11 of [ADR-0008](adr/0008-factory.md#what-the-hardening-of-2026-12-22-adds-hc), confirmed by the owner that day):** the security finding that P2 left open is closed. The agents' worktrees belong to a repository of their own, the CLI's git trusts nothing an agent writes, every command the CLI runs for a feature runs in a macOS sandbox, and a branch that changes what checks it waits for the owner's `factory permit`. The agents' own sessions, their sandbox and the stages are P3's and P4's.
  - **Toolkit features (2026-12-22; [record](evidence/2026-12-23-toolkit-features.md); the choices adopted by delegation, awaiting the owner's confirmation, in [ADR-0009](adr/0009-toolkit-features.md)):** what most products need, ready made, each a pack with its API module, page, tests, mock and guide, for a developer or a coding agent to keep or to copy ([the index](../docs/features/README.md)):
    - language models (`llm`, extended): answers with tools, structured output and streaming, and embeddings, from Anthropic, OpenAI, Gemini, Mistral or any server with OpenAI's chat format; tokens counted for each user, with daily budgets (LLM-11 to LLM-17, migration `20261222000100`);
    - web search (`websearch`): Tavily, Brave or Exa (WEB-01 to WEB-06);
    - reading web pages (`scrape`): a page, or a site's pages, as Markdown, by the API's own fetcher or Firecrawl; `PublicHttp`, in the core, is the only client that is given an address from outside (SCR-01 to SCR-07, SEC-01);
    - files (`files`): direct uploads to an S3-compatible store, and the text of PDF, Office, HTML and text files (FILE-01 to FILE-09, migration `20261222000200`);
    - the assistant (`assistant`): a chat with an agent that calls the modules' read-only tools with its user's own rights (AST-01 to AST-10, migration `20261222000300`);
    - a knowledge base (`rag`): documents in, passages and cited answers out, with pgvector under row-level security (RAG-01 to RAG-08, migration `20261222000400`);
    - notifications inside the app (`notifications`; NTF-01 to NTF-06, migrations `20261222000500` and `20261224070100`) and outgoing webhooks signed as Standard Webhooks (`outgoing-webhooks`; HOOK-01 to HOOK-08, migration `20261222000600`);
    - packs: `requires`, `pnpm pack:show`, a guide for each feature with an exact list of what to copy, recipes that combine them (`pnpm test:recipe` replays the worked example), and `llms.txt` (REPO-14, [ADR-0007](adr/0007-composable-integrations.md));
    - architecture: slow work has places of its own beside the other events, a handler can put an event off without spending an attempt, and a failure of another system is a warning (ARCH-15);
    - no provider was called: every adapter is proven against stubs only.
  - **The integrations round (2026-12-25 to 2026-12-26; [record](evidence/2026-12-26-integrations-round.md); the choices adopted by delegation, awaiting the owner's confirmation, in [ADR-0010](adr/0010-integrations-round.md)):** what the toolkits surveyed offer and this one lacked, and a repository that a coding agent can take from. Seven new packs, which makes twenty, none with an account to open:
    - keys that programs call the API with, for one context and named permissions (`api-keys`), and the reference of what a key can call, made of the API's own document (KEY-01 to KEY-13, migration `20261226000100`);
    - reading and exporting an organization's audit log (`audit`; AUD-01 to AUD-08, migration `20261226000200`);
    - feature flags declared in code and overridden by operators (`flags`; FLAG-01 to FLAG-07, migration `20261226000300`);
    - the operators' console: the outbox, the jobs, the migrations, and a command that retries what died (`backoffice`; BKO-01 to BKO-08, migration `20261226000400`);
    - the public site: landing sections, legal pages in placeholder words, and what search engines read (`site`; SITE-01 to SITE-10);
    - read-only tools of other systems for the assistant, over MCP, named one by one by an operator (`connectors`; CONN-01 to CONN-10, no table of its own);
    - container images and a compose file that run the whole app on any host, its jobs included (`docker`; HOST-01 to HOST-08);
    - for agents: `catalog.json`, `pnpm pack:take` (one feature into another codebase), a read-only MCP server about the toolkit, skills, entry files and a dev container (REPO-15 to REPO-20);
    - a dependency refresh inside SEC-04, and a start and a first answer that take less time;
    - no provider was called: every adapter is proven against stubs only, and the containers on one machine.
  - **Next.js web app:**
    - code organized by feature (`src/features/*`, `src/ui`, `src/lib`), with the boundaries enforced by ESLint (FE-13);
    - a typed client generated from OpenAPI (`openapi-fetch`);
    - a minimal UI for every integration, including the `/integrations` page, shown only to a caller the API says may use it (FE-16);
    - pages default-deny in two layers (FE-15), and panels that offer only what the API's `can` allows (ARCH-03).
  - **Developer experience:**
    - `pnpm new:module` generates a tenant-scoped module end to end, including its `can` flags, and CI verifies the generator;
    - `pnpm verify`, `pnpm verify:quick`, `pnpm verify:sandbox`, `pnpm check:setup`, `pnpm build:check`, and `pnpm setup:stripe`;
    - `docs/architecture.md`;
    - init-template with contact placeholders and the adopter-copy policy (REPO-13).
  - **Deployment:** the root `vercel.json` (topology B, adopted by delegation), `pnpm test:vercel-build` and the CI job `deploy-config`, a manually dispatched migration workflow, and the pinned secret scan.
  - **Deployment proof (DEC-001, local part):** `proofs/dec-001` packages the template with the Vercel CLI and runs it through Vercel's runtime shim, Services routing, and a transaction-mode pooler, without deploying. It found three defects, all fixed: the API could not start from a bundle, a hung database was unbounded, and stale pooled connections failed requests after a pooler restart. It last passed at `966d3b3`; its four runs of 2026-12-21 failed, three of them at step 6 for the job guard's spacing.
  - **Product decisions:** DEC-002 (b) organization entitlements; adopter checklists for DEC-003 to DEC-005; DEC-013 option (B) by delegation.
  - **Verification tooling:**
    - 8 import contracts plus architecture tests, including a per-layer import allowlist;
    - query-count tests, and a recorder that checks every test response against the OpenAPI document;
    - the telemetry wire harness;
    - the account-free browser tier;
    - the local performance harness, PERF-01 to PERF-07;
    - the local restore drill.
- **Integrations:** all **mocked**. No sandbox or live service has been contacted.
- **Local evidence:**
  - The latest record is [`2026-12-26-integrations-round.md`](evidence/2026-12-26-integrations-round.md): what each lane of the integrations round built and ran, its two rounds of adversarial review, the final runs on the merged tree and on its selections, each labeled `local` or `mocked`, and what was not run. Of the same day, the owner's own work: [`2026-12-26-claude-setup-audit.md`](evidence/2026-12-26-claude-setup-audit.md) and [`2026-12-26-dependency-updates.md`](evidence/2026-12-26-dependency-updates.md). Before them, [`2026-12-25-adversarial-review.md`](evidence/2026-12-25-adversarial-review.md): the review of the whole repository. Before it, [`2026-12-23-toolkit-features.md`](evidence/2026-12-23-toolkit-features.md): the final runs of the toolkit features, every gate on the complete template and on the fifteen selections, each labeled `local` or `mocked`, and what was not run. Before it, [`2026-12-22-factory-hardening.md`](evidence/2026-12-22-factory-hardening.md) and [`2026-12-21-factory-p2-cli-core.md`](evidence/2026-12-21-factory-p2-cli-core.md): the factory (§24). Before them, [`2026-12-19-composable-integrations.md`](evidence/2026-12-19-composable-integrations.md): the final runs of the composable integrations (REPO-14) on 2026-12-21 (one full `pnpm verify`: 26 steps passed, the gitleaks scan skipped; `pnpm test:compose --e2e --install` for each of the eight selections, every gate passed; `pnpm test:supabase`; `pnpm test:vercel-build`; the schema dump comparison of D-005; the DEC-001 proof, which failed in each of four runs: three at step 6, in this tree and in `main`'s, because its two probes start one job within the job guard's spacing, and one at step 4, a check that 2 of the 3 runs of this tree's code passed and that no change of this work touches), the test counts of each selection by pack, each labeled `local` or `mocked`, and what was not run. Its last section records the runs after the final review's fix wave on 2026-12-22 (`89950bb`): one full `pnpm verify` (26 steps passed, the gitleaks scan skipped), `pnpm test:compose --e2e --install` in the new gate order (every step of each of the eight selections passed), and `pnpm test:api` in untouched `core` and `no-stripe` copies, which failed in `core` before the fixes. Before it, [`2026-12-16-owner-answers-round.md`](evidence/2026-12-16-owner-answers-round.md): what was built for each of the owner's answers of 2026-12-16, the checks of that tree (one full `pnpm verify`: 25 steps passed, the gitleaks scan skipped; `pnpm test:supabase`; `pnpm test:vercel-build`), each labeled `local` or `mocked`, and what was not run. Before it, [`2026-12-12-owner-decisions-round.md`](evidence/2026-12-12-owner-decisions-round.md): what was built for each of the owner's answers of 2026-12-12, the checks of that tree (one full `pnpm verify`: 25 steps passed, the gitleaks scan skipped; `pnpm test:supabase`; `pnpm test:vercel-build`; a probe of the owner's lint wiring), each labeled `local` or `mocked`, and what was not run. Before it, [`2026-12-11-improvement-round.md`](evidence/2026-12-11-improvement-round.md): the improvement round by area, the checks of its integrated tree (one full `pnpm verify`: 25 steps passed, the gitleaks scan skipped; `pnpm test:supabase`; `pnpm test:vercel-build`), each labeled `local` or `mocked`, and what was not run. Before it, [`2026-11-05-first-green-ci-and-dependency-updates.md`](evidence/2026-11-05-first-green-ci-and-dependency-updates.md): the first green remote CI of every job, the three failures it found and their fixes, and what became of each Dependabot pull request. Before it, [`2026-11-04-resend-integration.md`](evidence/2026-11-04-resend-integration.md): the `email` module and its checks (`mocked` and `local`; no Resend account was contacted). Before it, [`2026-11-02-readiness-audit.md`](evidence/2026-11-02-readiness-audit.md): the audit of `6f9f33f`, the first remote CI run (three of five jobs failed; the secret scan, `deploy-config` and CodeQL passed), a full `pnpm verify` of the untouched tree (22 of 24 steps passed, one flaky test failed, gitleaks skipped), four read-only reviews (no critical or high finding), the fixes, and what was not changed or not run. The fixes: both API jobs no longer stop at `setup-node`, the Sentry test no longer depends on a release variable, a racy database-fault assertion counts pool checkouts, readiness and the database check fail on an unmigrated database, `CRON_SECRET` with surrounding whitespace is refused, log values of other types are redacted, and the documented residual risk of `SET ROLE app_worker` now says read and write.
  - Before it, [`2026-10-31-cycle-3-fix-round-3.md`](evidence/2026-10-31-cycle-3-fix-round-3.md): the cycle 3 review of `73e14e8`, its findings by disposition, fix round 3 by package, the last documentation pass, and everything not run. It records no full `pnpm verify` of the merged tree yet.
  - Before it, [`2026-10-31-round-1b-cycle-2-fix-round-2.md`](evidence/2026-10-31-round-1b-cycle-2-fix-round-2.md): round 1b, the cycle 2 review and its findings by disposition, fix round 2, the full `pnpm verify` runs of the merged trees (`dd12f44`: 22 of 23 steps passed, and the one failure was fixed and rerun; `ecfd9d8`: 21 of 23, the two failures a merge seam fixed at `1729bd0`), and everything not run. Its counts are each from one tree and do not add up to one run.
  - [`2026-10-30-cycle-1-fix-round.md`](evidence/2026-10-30-cycle-1-fix-round.md): the results of each cycle 1 package, the checks run on that merged tree, and everything that was not run.
  - The earlier records: [`2026-10-15-second-review-identity-db.md`](evidence/2026-10-15-second-review-identity-db.md), [`2026-10-15-second-review-billing-web-tooling.md`](evidence/2026-10-15-second-review-billing-web-tooling.md), and, for the first review's fixes, [`2026-10-15-review-fixes.md`](evidence/2026-10-15-review-fixes.md).
  - The DEC-001 local proof passed at `966d3b3` ([`dec-001-vercel-python.md`](evidence/dec-001-vercel-python.md)); its four runs of 2026-12-21 failed, three of them at step 6 for the job guard's spacing ([`2026-12-19-composable-integrations.md`](evidence/2026-12-19-composable-integrations.md#the-dec-001-proof)). Packaging is also asserted by `pnpm test:vercel-build` (15 checks).
  - At 20 ms DB RTT (local), request scope cut p50 latency by 25% to 33% beyond the one-statement setup.

  Details: [`dec-001-vercel-python.md`](evidence/dec-001-vercel-python.md), [`2026-10-14-adr-0003-modular-architecture.md`](evidence/2026-10-14-adr-0003-modular-architecture.md), and the earlier records.
- **Gates:**

  | Gate | Status | Reason |
  |---|---|---|
  | A | NOT VERIFIED | Remote CI passes every job since 2026-11-05, on pull requests #16, #18 and #23 and on `main` after their merges ([evidence](evidence/2026-11-05-first-green-ci-and-dependency-updates.md)). Still open: the clean-clone run (REPO-11) is PARTIAL: a reviewer's fresh-clone run with warm caches is recorded, a clean-cache run is not. Of the pushes to `main` since 2026-12-19, three were red (`a52215cb` and `653669df` on 2026-12-22, `61400d59` on 2026-12-24); the latest, `b707dea9` (2026-12-25), passes all 20 jobs, with pnpm 10 and the `compose` job of 2026-12-21 (REPO-14) ([evidence](evidence/2026-12-25-adversarial-review.md#after-the-merge)) |
  | B | NOT VERIFIED | Signed-in end-to-end tests need Clerk sandbox keys (DEC-006). The account-free browser tier passes (mocked) |
  | C | NOT VERIFIED | CodeQL ran remotely on `6f9f33f` (success; its alerts were not read) and sandbox verification is pending; local security tests PASS; DEC-014 option (B) awaits the owner's confirmation (the decisions of ADR-0005, DEC-016 among them, were confirmed on 2026-12-12); the details of ADR-0006 await it too |
  | D | NOT VERIFIED | Local PERF-01 to PERF-07 recorded; PERF-03, PERF-04, and PERF-06 must be re-recorded (the earlier figures were whole-run averages, and PERF-06 could not detect reprocessing). Preview runs need DEC-001. Targets are adopter-owned (ADR-0002) |
  | E | BLOCKED | DEC-001 (preview deployment; topology B is adopted by delegation, and the proxy under Services and the shared environment are NOT VERIFIED), DEC-006 (integration classification) |

- **Decisions:**
  - DEC-002 to DEC-012: RESOLVED (ADR-0001, ADR-0002). DEC-003 to DEC-005 are adopter-owned. DEC-016: RESOLVED 2026-12-12 ([ADR-0005 §1](adr/0005-improvement-round-adopted-decisions.md)).
  - Architecture: ADR-0003. ADR-0004 records the decisions that agents adopted by delegation in cycle 1, round 1b, fix round 2 and fix round 3 (§1 to §29); ADR-0005 records those of the improvement round of 2026-12-11 (§1 to §25), DEC-016 among them, which the owner confirmed on 2026-12-12 with amendments, and the owner's answers to the round's questions; ADR-0006 records the owner's answers of 2026-12-16 and the details of what was built for them, adopted by delegation and `OPEN` until the owner confirms them; ADR-0007 records the owner's direction of 2026-12-19 for composable integrations and the choices of how it was built, adopted by delegation and confirmed by the owner on 2026-12-22; ADR-0008 records the factory's decisions, which the owner confirmed on 2026-12-22, the choices of its hardening (HC-1 to HC-11) included; ADR-0009 records how the toolkit features the owner asked for on 2026-12-22 were built (F1 to F14), and ADR-0010 what was chosen and built in the integrations round the owner asked for on 2026-12-25 (G1 to G12); both adopted by delegation and `OPEN` until the owner confirms them.
  - **Open:** DEC-001 (topology B adopted by delegation; the preview deployment and the owner's confirmation are pending), DEC-006, DEC-013 (option (B) adopted by delegation; confirmation and the sandbox run pending), DEC-014 (the diagnostics operator capability; option (B) adopted by delegation, confirmation pending), DEC-015 (transactional email: the provider is the owner's; the defaults and any product email await the owner), DEC-017 (the toolkit features: their providers, budgets, tools that change something, and malware scanning), and DEC-018 (the integrations round: API keys, the operators' capabilities, connectors and the rest); what was adopted by delegation for the last two stands meanwhile.
  - **Awaiting owner approval:**
    - granting Pro by the Stripe product (`STRIPE_PRODUCT_PRO`, in place of the retained-price settings; a billing-related choice, §17 rule 5; [ADR-0004 §16](adr/0004-cycle-1-adopted-decisions.md)), and the defaults and choices listed under "Not fixed" in both second-review records;
    - the billing behavior change of BILL-06: the success page, the portal return, and a refused checkout ask the server to re-read from Stripe once (BILL-22);
    - the billing behavior changes of fix round 2 (§17 rule 5; [ADR-0004 §20 and §21](adr/0004-cycle-1-adopted-decisions.md)): the scheduled job applies Stripe's state outside mock mode (BILL-19), Checkout offers cards only (BILL-05), a deleted Stripe customer is replaced at the user's next checkout (BILL-04), and a deleted user's subscription is set to end at the period's end (BILL-16);
    - the billing behavior changes of fix round 3 (§17 rule 5; [ADR-0004 §27](adr/0004-cycle-1-adopted-decisions.md)): a deleted user's open Checkout Sessions are expired and an unpaid `incomplete` subscription is cancelled at once (BILL-16), a deleted Stripe customer is also replaced when Checkout rejects the session (BILL-04), and a subscription status the code does not know leaves the stored state alone instead of being stored as `incomplete` (BILL-19);
    - the other decisions of fix rounds 2 and 3 ([ADR-0004 §22 to §26, §28 and §29](adr/0004-cycle-1-adopted-decisions.md)): the login-role guard also refuses membership in a `CREATEROLE` role and `db:api-login` prints port 6543 (§22); the LLM check is an operator tool and `CLERK_AUDIENCE` can pin the token audience (§23); HSTS covers the host only and PostHog's client limit is written out (§24); the second telemetry privacy pass (§25); the tooling gates (§26); dependency install scripts blocked by an empty allowlist, and five tooling gates that lose their gaps (§28); the template sends Clerk no SDK telemetry (§29);
    - the other decisions of ADR-0004, including the departure from FE-02 at the environment level under Services, and the AUTH-06 wording deviation (a sign-in link the user clicks, not an automatic redirect);
    - the details of how each answer of 2026-12-16 was built, adopted by delegation ([ADR-0006](adr/0006-owner-answers-round-adopted-decisions.md), each section's "Adopted by delegation" list).
- **Deviations:** D-001 to D-005 (§18).
- **Remote actions:** the owner pushed `main` to `origin` on 2026-11-01 (CI, CodeQL and Dependabot have run there since), and authorized one push of the audit branch on 2026-11-02. On 2026-11-05 the owner asked for every open pull request to be resolved into `main`: #16 (the audit branch), #18 and #23 (Dependabot updates) were merged with merge commits after green CI, and Dependabot closed the pull requests they made current; #13, #14, #17 and the `@sentry/nextjs` part of the npm group stay open for the owner ([evidence](evidence/2026-11-05-first-green-ci-and-dependency-updates.md)). No deployment, publication, or release has occurred. The improvement round of December 2026, and the work of 2026-12-12 and 2026-12-16 that carried out the owner's answers, pushed, deployed and published nothing, and their records report no provider contacted; the dependency audits of `pnpm verify` queried the package registries' advisory services, as every run does. The work of 2026-12-16 also read release dates from the npm registry, downloaded pnpm 10.34.9 from it, and read public documentation (GitHub's, and Clerk's changelog); it contacted no account. Two disclosed accidents: during a manual run, the real Stripe CLI ran once with a synthetic, invalid key and Stripe rejected it; nothing was created or changed. In cycle 3 a reviewer ran the Vercel CLI with an unknown subcommand and no `--help`, which started its device-login flow once: one request to vercel.com's OAuth endpoint, nothing authorized or stored (an isolated home directory, deleted). On 2026-12-22 the owner asked for the factory's hardening to be merged into `main` and `main` to be pushed; the work before that push contacted no account. On 2026-12-25 the owner asked for the integrations round and authorized its push to `main` after two adversarial reviews; the branch it was built on was pushed after the second one. It deployed and published nothing and contacted no provider ([evidence](evidence/2026-12-26-integrations-round.md)).
- **Known limitations and deferred work** (cycle 1 and fix rounds 2 and 3; the reasons are in the evidence records and `docs/limitations.md`):
  - Nine review findings remain deferred ([`docs/limitations.md`](../docs/limitations.md#deferred-review-findings); the round of 2026-12-11 closed one of the eleven, untyped outbox events, and narrowed others; the work of 2026-12-16 closed release-age limits for new dependency versions, with pnpm 10): provider-call bulkheads at the ports, generated modules that copy security code, oversized units, a per-feature web data layer, a forms foundation, a test kit for adopters, PostHog organization groups, online index builds, and a Clerk organization-lifecycle sandbox test (install scripts are blocked: [ADR-0004 §28](adr/0004-cycle-1-adopted-decisions.md)).
  - SEC-09: the coarse per-IP rule is configured on the platform at deployment (step D7), not in code, and is not applied.
  - DB-11: a query can still `SET ROLE app_worker`; row-level security does not stop SQL injection. Since migration `20261212000100` the worker reaches neither `app.projects` nor the table of a generated module (the other tenant data that background work serves it does reach: DB-11 lists it; since `20261216000200` it can delete, not read, the stored responses of keyed creates, which costs only their replay protection) and cannot change the membership lock function; the worker-only login role that would close the rest comes once the worker has a deployment of its own, after DEC-001 (answered by the owner on 2026-12-16).
  - The CSP keeps `'unsafe-inline'`, with no nonce; there is no first-party telemetry relay ([ADR-0004 §11](adr/0004-cycle-1-adopted-decisions.md)). Since 2026-12-16 violations are reported to the API's own endpoint, and Trusted Types are required in a report-only policy, not enforced.
  - Plans are hard-wired as Free and Pro. Pro is granted by the Stripe product, so every monthly or yearly price of it grants Pro, whatever it charges (BILL-03). `decide()` returns the feature set, and no API response carries it (BILL-01).
  - Coverage is reported (`pnpm test:coverage`) with no threshold, and no figure is recorded as evidence (TEST-03).
  - Billing: Checkout offers cards only, so a customer cannot pay by a bank debit, and whether wallets and Link behave as cards under the filter is NOT VERIFIED; refunds and disputes do not change Pro; a deleted user's subscription ends only when Clerk's webhook arrives (a local sandbox has none); a replacement customer that loses a race leaves one unlinked customer in Stripe; a status Stripe adds later stops that customer's synchronization until the code knows it. Six Stripe calls have only met stubs (NOT RUN; sandbox tests for them are written and skip without keys): card-only Checkout, retrieving a deleted customer, `subscriptions.list(limit=1)`, `cancel_at_period_end`, listing a customer's open Checkout Sessions, and cancelling an `incomplete` subscription. What Stripe answers when the subscriptions or open sessions of a deleted customer are listed is not known either.
  - HSTS covers the host only; the PostHog SDK's rate-limit warning is dropped by the allowlist; an ID of fewer than ten characters after its prefix is not replaced in Sentry paths.
  - MCP (DEC-016): an agent token is verified offline, so a revocation takes effect only at its expiry (one day by Clerk's documentation; the API refuses a token that lives longer than `MCP_ACCESS_TOKEN_MAX_LIFETIME_SECONDS`, a day at most), except a user's deletion, which takes effect once Clerk's `user.deleted` is processed (AUTH-07); revoking consent and banning or locking the user still wait for the expiry; clients find the authorization server through the `WWW-Authenticate` header only; Clerk's OAuth token shapes, a real token's lifetime and a real MCP client are NOT VERIFIED. The API, like the web proxy's `@clerk/backend` 3.28, refuses a session token without the `cat` header; that real session tokens carry it is NOT VERIFIED (DEC-006).
  - TEST-01 is PARTIAL: the tests still wait in real time in places. `CLERK_AUDIENCE` and a custom `aud` claim, Clerk's `delete_self` default, the Deployment Protection cookie on API calls of a protected preview, that the clerk-js Clerk serves honors `telemetry={false}`, that Clerk serves the pinned clerk-js release, that Vercel's builder runs pnpm 10.34.9 and honors `pnpm.onlyBuiltDependencies`, and that the platform's web service build reaches `../../scripts` for the bundle scan are NOT VERIFIED.
- **Next steps (owner action required):**
  1. Create a Clerk development instance with Organizations enabled and **Membership optional**, decide whether users may delete their own account (setup step S12), add the sandbox keys to `.env`, and put your Clerk user ID in `DIAGNOSTICS_OPERATOR_IDS` (or use `APP_ENV=local`). In the Stripe Dashboard (test mode) save the Customer Portal, turn off bank debits and bank transfers under Settings > Payment methods, and set the Retries rule (steps S5 and S6). Install the Stripe CLI, or put a webhook signing secret in `.env` (S7). Run `pnpm check:setup`, then `pnpm verify:sandbox` (authorization A3: it creates a Clerk test user and Stripe sandbox objects), which runs the setup check, the Stripe sandbox suite (after `pnpm setup:stripe`), and the signed-in end-to-end tests, each when its keys are present. The first sandbox run settles the NOT RUN list: the sandbox suite (9 tests), the six Stripe calls that only stubs have answered, `pnpm setup:stripe`, and the signed-in flows. Save the record it prints under `dev-docs/evidence/` (DEC-006). Signing in also shows that real session tokens carry the `cat` header, which the API requires (AUTH-01): a `401` from the API after sign-in, with `clerk_token_refused` and cause `token_category_missing` in its log, would mean they do not (cause `time_claim_malformed`: that their time claims are not JSON numbers). Since 2026-12-16 the same run also shows that the browser loads the pinned clerk-js release from the Clerk instance and signs in with it (SEC-04), and, with a test user deleted in the Clerk Dashboard while the webhook endpoint is reachable, that Clerk's real `user.deleted` marks the user and that their remaining token gets `401` with `identity_refused` in the log (AUTH-07).
  2. *Done.* The owner pushes `main`, and CI, CodeQL, the generator check and the `deploy-config` job run there. CI's install log names the pinned pnpm (10.34.9 on `1004dc5f`, read on 2026-12-26).
  3. Authorize the DEC-001 Vercel preview deployment, follow the first-preview order in [`docs/deployment.md`](../docs/deployment.md#the-first-preview-in-order) (a first pass with billing mocked, then the webhook endpoints at the real URL), run the [two-minute check](../proofs/dec-001/README.md#first-preview-the-two-minute-check), and confirm or reverse topology B ([ADR-0004 §1](adr/0004-cycle-1-adopted-decisions.md), and the [evidence](evidence/dec-001-vercel-python.md#topology-options-input-for-the-owner-not-a-decision)). The preview covers what only the platform can show (Gates D and E):
     - whether the Next.js proxy runs inside a service (check 1 of "Verify the first preview"), and, as optional questions with their own checks, whether the Services Framework Preset is required and whether the web service receives the API's secrets (a working sign-in already shows it reads the variables it needs);
     - whether a protected preview lets the app's own API calls through (the dashboard lists projects);
     - cold starts and limits;
     - the production router;
     - Supabase's pooler;
     - genuine Stripe deliveries;
     - Vercel Cron (it runs on production deployments only, so a preview cannot verify it);
     - after-response dispatch and the telemetry flush;
     - preview performance runs (optional; they need an approved run plan: [`perf/README.md`](../perf/README.md#safety-rules)).
  4. *Done on 2026-12-16.* The stricter web lint guards are enabled: at the owner's request the owner patch of 2026-12-12 was applied, so `apps/web/eslint.config.mjs` spreads `guardConfigs(import.meta.dirname)` from `eslint.guards.mjs`, and the wiring test in `src/boundaries.test.ts` runs ([record](evidence/2026-12-16-owner-answers-round.md)). This also turned on the `posthog-js` import guard (OBS-03). Agents still may not edit lint or format configuration (`AGENTS.md`, rule 7): a change to it goes to the owner as a patch, as this one did.
  5. Review the license exceptions in `scripts/check-licenses.mjs`: the Sentry CLI (`sentry`, FSL-1.1-Apache-2.0, build time only) and the weak-copyleft packages (psycopg, certifi, libvips, tzdata).
  6. Confirm or reverse DEC-013 option (B), and approve the BILL-06 behavior change.
  7. Confirm or reverse granting Pro by the Stripe product, and confirm the defaults listed under "Not fixed" in the two second-review records (for example: outbox lease 900 s, migration lock timeout 5 s, `DATABASE_POOL_MAX_SIZE` at most 30, a domain `503` keeps the request's writes). The cycle 1 review offered two options for the first; option (B) was adopted by delegation and built ([ADR-0004 §16](adr/0004-cycle-1-adopted-decisions.md)): any monthly or yearly price of the product `STRIPE_PRODUCT_PRO` grants Pro, and the retained-price settings are deleted. Set `STRIPE_PRODUCT_PRO` (`prod_...`) in every environment that uses Stripe; `pnpm setup:stripe` prints it for a sandbox. Option (A) would list replaced prices in settings again (§16 gives the cost of reversing). If a price was replaced before the product was set, `pnpm billing:reconcile --apply` gives Pro back to the subscribers it dropped. `decide()` also returns a feature set now (BILL-01).
  8. Confirm or reverse DEC-014 option (B): keep the operator model and require MFA for the listed operators in Clerk. Option (A) adds a verified second factor in code (the session token's `fva` claim); option (C) limits diagnostics to local and preview.
  9. Confirm or reverse the other decisions of [ADR-0004](adr/0004-cycle-1-adopted-decisions.md), §16 to §29 included (§20, §21 and §27 are listed above under "Awaiting owner approval").
  10. Answer DEC-015: whether the template sends any email itself, where a recipient's address comes from, whether to handle Resend's webhooks, and whether the email defaults stand. To verify the integration, verify a sending domain in Resend and put a key in `.env` (setup step S13), then run `pnpm check:setup` and `pnpm check:setup --send-test-events`.
  11. Run `pnpm test:stripe-sandbox` against stripe 17.2.0 (#49, in place of #17) before it is merged: the release changes the Stripe API version the SDK pins (`2026-12-16.endive`), and the adapter sends the SDK's version. Decided on 2026-11-07: `lightningcss` (MPL-2.0), which `@sentry/nextjs` 11.10 brings into the production dependency tree, is an accepted exception in `scripts/check-licenses.mjs`; TypeScript 7 and ESLint 10 wait for the lint toolchain, and `.github/dependabot.yml` ignores their majors until then ([evidence](evidence/2026-11-05-first-green-ci-and-dependency-updates.md#the-dependabot-pull-requests)).
  12. In the next release, drop `users_memberships_reconcile_idx`: the contract step of the change that ships migration `20261207000130` (decided by the owner on 2026-12-12; confirmed on 2026-12-16). An owner patch prepared on 2026-12-16 holds the migration that drops it and its release note; it is not in this tree. Apply it in the next release, not before: it is a destructive change under MIG-02, so review, a verified backup and your authorization before it runs against a shared environment.
  13. Confirm or reverse the details of how each answer of 2026-12-16 was built, adopted by delegation and `OPEN` until you do ([ADR-0006](adr/0006-owner-answers-round-adopted-decisions.md), "Open for the owner"), and answer the questions it lists.
  14. Apply the GitHub settings you chose to apply yourself on 2026-12-16: secret scanning push protection, private vulnerability reporting, and a ruleset that requires code-owner review. The exact steps are in [`docs/setup.md`, Owner steps that change GitHub settings](../docs/setup.md#owner-steps-that-change-github-settings) (D9 and D10 of the manual-steps checklist); each changes a setting on GitHub (authorization A1), so no agent applies it.
  15. Move your checkout from pnpm 9 to the pinned pnpm 10 once (10.34.10 since 2026-12-26): `rm -rf node_modules apps/web/node_modules`, then `pnpm bootstrap`. Any pnpm from 9.7 on fetches and runs the pinned release itself (`.npmrc`); without pnpm, see [`docs/setup.md`](../docs/setup.md#prerequisites).
  16. *Done on 2026-12-22.* The choices of composable integrations are confirmed and their questions answered ([ADR-0007](adr/0007-composable-integrations.md#the-owners-answers-of-2026-12-22)), and so are the factory's calls D, DC, PC and EC ([ADR-0008](adr/0008-factory.md#the-owners-answers-of-2026-12-22)).
  17. *Done on 2026-12-22.* The choices of the factory's hardening are confirmed ([ADR-0008](adr/0008-factory.md#the-owners-answers-of-2026-12-22), HC-1 to HC-11).
  18. Confirm or reverse how the toolkit features were built, item by item, and answer the questions of DEC-017 ([ADR-0009](adr/0009-toolkit-features.md#open-for-the-owner)). To verify a feature against its provider, put a sandbox key in `.env` and run `pnpm check:setup` ([docs/integrations.md](../docs/integrations.md)); no provider was called yet.
  19. Confirm or reverse what the integrations round chose and built, item by item, and answer its questions, which stand in one table ([ADR-0010](adr/0010-integrations-round.md#open-for-the-owner)).
- **Next steps (no owner action needed):** re-record PERF-03, PERF-04, and PERF-06 locally with the corrected harness; repair step 6 of `proofs/dec-001/run.sh`, which starts a job again before the job guard allows it, and run the proof on a quiet machine (its tokens carry `cat` since 2026-12-12, checked offline only); re-record the clean-clone run (REPO-11) with clean caches. Done and recorded since: `pnpm verify` with gitleaks, no step skipped ([2026-12-26](evidence/2026-12-26-integrations-round.md#the-final-runs)), and `pnpm db:restore-drill` ([2026-12-25](evidence/2026-12-25-adversarial-review.md), and 2026-12-26).

**Final principle:** build a template that is secure by default, modular by design, reproducible from a clean clone, and honest about its verified limits. Do not trade correctness, security, or maintainability for superficial completion.

---

## 24. Developer System (Factory)

The factory is an autonomous development system that this repository offers next to the web app skeleton. The owner writes an idea down and answers an interview. Agents then plan the feature, build it, check it and review it over several rounds, and merge it into a local integration branch, `factory/next`, for the owner's review each morning. It works in any repository that registers with it, this one first. Its parts are a `factory` command line (`tools/factory/`: Node, no runtime dependencies), a Claude Code plugin and a marketplace manifest (P3), and runtime data kept outside every repository.

### 24.1 Sources and scope

- **Design.** [`2026-12-20-factory-design.md`](00-brainstorming/2026-12-20-factory-design.md) holds the reasoning, the owner's decisions D1 to D10 and the acceptance criteria of v1. The owner approved it on 2026-12-21. Where a plan and the design disagree, the design governs.
- **Roadmap and plans.** [`2026-12-21-factory-roadmap.md`](01-plans/2026-12-21-factory-roadmap.md) orders the work into phases P1 to P7: the spikes ([P1](01-plans/2026-12-21-factory-p1-spikes.md)), the CLI core ([P2](01-plans/2026-12-21-factory-p2-cli-core.md)), the stages on demand ([P3](01-plans/2026-12-21-factory-p3-stages-on-demand.md)), then the autonomous loop, product mode, `--with factory` and the improvement program, each planned when its phase starts.
- **Decisions.** [ADR-0008](adr/0008-factory.md) records D1 to D10, and the calls the design and P2 left to the builder. The owner confirmed those on 2026-12-22, and the same day the choices of the hardening (HC-1 to HC-11).
- **Code.** [`tools/factory/README.md`](../tools/factory/README.md).
- **Identifiers.** FAC-01 to FAC-24 cover the whole design, so they are fixed from the start and never reused (§0.3). Each phase moves the rows of §21 that it verifies; the status is in §21, "Developer system (factory)".
- **Rules that bind it.** §17 and AGENTS.md bind the factory and every agent it starts. It never pushes, publishes, deploys or contacts a provider account (FAC-12), and its evidence carries the labels of §20.
- **Template-only.** An adopter's copy of this template carries none of it (FAC-15). The adopters' copies install it by reference.

### 24.2 Requirements

Each line ends with the section of the design it comes from.

- **FAC-01** A feature enters as a spec file in the repository's intake folder, with the front matter (`factory`, `id`, `status`, `priority`, `size`, `depends_on`) and the sections of a ready spec: intent, behavior, numbered and testable acceptance criteria, edge cases, non-goals, constraints, dependencies and a decision policy. `factory intake validate` names every problem. (Design: A feature's life; The interview.)
- **FAC-02** `/factory:new` interviews the owner in their own session, one question at a time and only where the answer changes what gets built, after reading the repository's lessons and open decisions, and ends with a ready spec. (The interview.)
- **FAC-03** The CLI owns every transition of a feature. It refuses an illegal transition and a result for a stale or unknown run, so neither a conductor nor an agent can skip a stage. (A feature's life.)
- **FAC-04** A stage is approved only when the CLI itself recorded a passing check of the commit it approves. The evidence record is rendered from the recorded checks, with the labels of §20, and says NOT RUN for a check that did not run. (Stage workflows: verify; Anti-goals.)
- **FAC-05** A stage result carries the digest of what its workflow produced, and the CLI refuses a result that does not match it. (A feature's life; ADR-0008.)
- **FAC-06** The plan stage: a planner writes an ordered plan, each task with its files, its tests first, the acceptance criteria it covers and the commands that check it; reviewers check the plan from separate angles for up to three rounds; a big question parks the feature. (Stage workflows: plan.)
- **FAC-07** The build stage: one builder for each task in plan order, tests first, one commit per task, a checker after each task, at most two fix attempts, and a rerun that skips the tasks already committed. (Stage workflows: build.)
- **FAC-08** The verify stage: the repository's full checks run under the heavy lock, a fixer works from the logs for at most three attempts, and the evidence record is written. (Stage workflows: verify.)
- **FAC-09** The review stage: rounds of lens reviewers, adversarial verification of each finding, and fixes with a regression test, until two rounds in a row confirm nothing of medium severity or above, at most five rounds, otherwise the feature parks; `--report-only` reports the findings without fixing them. (Stage workflows: review; The multi-agent stages on demand.)
- **FAC-10** A retro turns confirmed findings, check failures and plan-review comments into lessons. Merging a feature's lessons is idempotent, repeats are counted, a lesson seen three times gets a proposed automated check, each stage receives a brief of about fifteen lessons, and lessons unseen for many features retire. (Stage workflows: retro; Lessons.)
- **FAC-11** An agent decides and logs a question that is cheap to undo and does not change what gets built. Anything else parks the feature and notifies the owner, always including a change to existing schema or data, to sign-in, roles or tenancy, to how billing behaves, and the repository's park list (D4, D8). (Guess or park.)
- **FAC-12** The factory never writes to the owner's checkout except through the commands and skills the owner runs in their own session (`factory init`: the `factory` remote and the missing stage folders). It never pushes, opens a pull request, deploys or runs a provider command. (Pieces and where they live; Non-goals.)
- **FAC-13** Runtime data lives in `FACTORY_HOME` (by default `~/Developer/factory-data`), never inside a repository and never in a folder that a cloud service syncs; such a folder is refused. (Pieces and where they live; Constraints.)
- **FAC-14** `factory init` registers a repository idempotently (a clone of its own, `factory/next`, the `factory` remote, the configuration, the stage folders). `factory doctor` checks the machine and each registration and says how to fix each failure. (Distribution and setup.)
- **FAC-15** The factory installs by reference, through a Claude Code plugin, a marketplace manifest at the repository's root and an `INSTALL.md` written for agents; an adopter's copy of this template carries none of it. (Distribution and setup; Fitting this repository.)
- **FAC-16** Each stage runs alone, on demand, in any Claude Code session and without the conductor; on a repository that is not registered it uses defaults and says so. (The multi-agent stages on demand.)
- **FAC-17** No stage launches when the higher utilization of the two quota windows, plus the stage's learned cost, would pass the ceiling (0.99 by default). The conductor sleeps until that window resets, and `factory pause` and `factory resume` give the quota back to the owner. (Quota.)
- **FAC-18** There is one conductor for each registered repository, started with an explicit lean configuration and keeping all its state in files. A launchd watchdog restarts it when its session is gone or its heartbeat is stale, and `factory doctor` checks the agent, `caffeinate` and GNU screen. (The conductor; Watchdog and the machine.)
- **FAC-19** Unattended runs happen only inside a fence: writes only to the clone, the worktrees, the data directory and temporary folders; network access only to the hosts the repository needs; none of the owner's credentials. The conductor refuses to start unattended without it, and `factory doctor` reports on it (D10). (The conductor; The fallback fence.) [ADR-0008](adr/0008-factory.md#the-designs-calls-dc) narrows the list of writes (DC-18, confirmed by the owner on 2026-12-22): an agent does not write the clone, or the files that only the CLI writes.
- **FAC-20** A finished feature merges into `factory/next` with `--no-ff` after the full checks. The owner reviews each morning: `factory accept` moves `main` forward, and `factory reject` reverts a feature and what depends on it and re-queues it. Notifications and a daily report say what happened. Nothing is pushed (D2). (Stage workflows: merge; Morning review; Notifications and status.)
- **FAC-21** At most two features run at once, overall and in each repository, and one heavy job at a time (the heavy lock); nothing launches while the load average is above twice the number of cores. The limits are configurable. (Parallel work.)
- **FAC-22** `/factory:new-product` interviews the owner about a whole product, creates its repository from this template, registers it, splits the brief into feature specs that the owner approves, and queues them. (The interview.)
- **FAC-23** `pnpm init-template --with factory` registers the new app with the factory: its stage folders, a configuration and the README note on installing the plugin. (Fitting this repository.)
- **FAC-24** `/factory:improve` runs a repository-wide review-and-improve program on demand: topic leads with their own reviewers and fixers, adversarial verification, fixes with regression tests on topic branches, one integration with a cross-topic review round, and a merge into `factory/next` like a feature. (The improvement program.)
