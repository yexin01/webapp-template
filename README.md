# SaaS Template

<!-- pack:template:start -->
**28 features of a SaaS product that already work together, each optional. Start an app with the ones you want, or copy one into the app you have.**

**Next.js** (TypeScript) · **Python** (FastAPI) · **PostgreSQL** · made for Vercel, or for containers on a host of your own · open source under [Apache 2.0](LICENSE)

[![CI](https://github.com/yexin01/webapp-template/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/yexin01/webapp-template/actions/workflows/ci.yml)

**[See it run](#see-it-run)** · [Quick start](#quick-start) · [Features](#features) · [Recipes](docs/features/recipes.md) · [Architecture](docs/architecture.md) · [For coding agents](llms.txt)

![The demo in use. A search finds the document Refund policy. The knowledge base answers a question about refunds and names its source. The assistant looks up the projects and the support handbook, then answers. Another organization shows none of this data.](docs/media/demo.gif)

## Why this one

- **You choose what is in it.** `pnpm init-template` with `--with assistant,files,stripe` makes an app of those features and what they need. The code, tables, settings, tests and pages of the others are not in it ([how](#choose-your-integrations)).
- **Each organization's data is kept apart.** The database itself refuses another organization's rows (forced row-level security), even when a query forgets to filter them.
- **The AI parts are whole features.** The knowledge base names the passages behind its answer. The assistant only reads, and only what the person asking may read. Use Anthropic, OpenAI, Gemini, Mistral or a server of your own, with a daily token budget for each user.
- **It runs before you have an account anywhere.** `pnpm demo` opens the whole app, signed in, with every provider mocked or off.
- **It is made for coding agents too.** They start at [`llms.txt`](llms.txt), read every feature as data in [`catalog.json`](catalog.json), and copy one into another codebase with `pnpm pack:take`.
- **Every change is checked.** More than 23,000 tests run on every push to `main`, and `pnpm verify` runs them on your machine.

## See it run

```bash
git clone https://github.com/yexin01/webapp-template.git && cd webapp-template
pnpm bootstrap && pnpm db:up && pnpm demo
```

No account and no key: only Node.js, pnpm, uv (0.13.6 or newer) and Docker ([versions](docs/setup.md#prerequisites)). `pnpm bootstrap` installs the packages, once, and `pnpm db:up` starts a local PostgreSQL. The demo itself starts in about a minute: open http://localhost:3300/dashboard. You are signed in as a made-up person with sample data. Ctrl+C ends it and deletes its database.

Every provider is mocked or off, and a small server on your machine stands in for Clerk. The mocked assistant does not answer: it repeats your question, or shows what a tool found. For real answers, as in the pictures here, [name a language model](tools/demo/README.md#a-model-of-your-own).

<table>
<tr>
<td width="50%" valign="top">
<picture><source media="(prefers-color-scheme: dark)" srcset="docs/media/knowledge-dark.webp"><img src="docs/media/knowledge-light.webp" alt="The knowledge base: a question about a refund after 40 days, an answer that cites the refund policy, and the passage it rests on."></picture>
<br><b>Ask your documents.</b> The answer names the passages it rests on, and each one opens.
</td>
<td width="50%" valign="top">
<picture><source media="(prefers-color-scheme: dark)" srcset="docs/media/assistant-dark.webp"><img src="docs/media/assistant-light.webp" alt="The assistant: a question about the projects and the Pro plan, the two look-ups it made, and its answer with four projects and the time to answer in, four business hours."></picture>
<br><b>An assistant that looks things up.</b> It uses the app's own tools, with the rights of the person who asks, and changes nothing.
</td>
</tr>
<tr>
<td width="50%" valign="top">
<picture><source media="(prefers-color-scheme: dark)" srcset="docs/media/audit-dark.webp"><img src="docs/media/audit-light.webp" alt="The audit log: filters by action, outcome, user and day, two export buttons, and the first entries, each with its outcome, its time and the IDs of who acted and on what."></picture>
<br><b>Who did what, and when.</b> An organization's administrators read the audit log and export it.
</td>
<td width="50%" valign="top">
<picture><source media="(prefers-color-scheme: dark)" srcset="docs/media/notifications-dark.webp"><img src="docs/media/notifications-light.webp" alt="The notifications page: two unread notices, and a tick box for each kind of notice that can be turned off."></picture>
<br><b>Notices for people, webhooks for systems.</b> Each person chooses what to be told about. Your customers' systems get signed webhooks.
</td>
</tr>
<tr>
<td width="50%" valign="top">
<picture><source media="(prefers-color-scheme: dark)" srcset="docs/media/api-reference-dark.webp"><img src="docs/media/api-reference-light.webp" alt="The API reference: the address of the API, how to send a key, and a whole call with curl."></picture>
<br><b>API keys.</b> A key only reads, and only what you open to keys. This page shows how to call with one.
</td>
<td width="50%" valign="top">
<picture><source media="(prefers-color-scheme: dark)" srcset="docs/media/integrations-dark.webp"><img src="docs/media/integrations-light.webp" alt="The integrations page: each service of the server with its mode, what is configured, and a button to check it."></picture>
<br><b>Every service at a glance.</b> Its mode, what is set and what is missing, and a check that calls it.
</td>
</tr>
</table>

<sub>The film and the pictures show the demo's own pages, with made-up people and data. An open model (Qwen3.5 4B) on one machine wrote the answers in them, through the app's adapter for a server of your own. In the film a pointer is drawn on the page, and the waiting is cut.</sub>
<!-- pack:template:end -->

<!-- template-only:start -->
> **Status:** pre-release. Local development and the automated test suites work. Nothing has been deployed (DEC-001), and no external integration has been run against a real provider: see [docs/limitations.md](docs/limitations.md).
<!-- template-only:end -->

<!-- pack:template:start -->
## Features
<!-- pack:template:end -->

A **Next.js** (TypeScript, strict) web app and a **Python (FastAPI)** API. What it has, with tests and a guide each:

| You get | Pack | Guide |
|---|---|---|
| Sign-in, organizations and roles with **Clerk**; each user's and organization's data kept apart by the database (**Supabase/PostgreSQL**, forced row-level security) | core | [Clerk](docs/integrations.md#clerk), [architecture](docs/architecture.md) |
| Free and Pro subscriptions, a customer portal and a paywall, with **Stripe** | `stripe` | [Stripe](docs/integrations.md#stripe) | <!-- pack:stripe -->
| **Language models** of five providers: chat with tools and structured output, embeddings, daily token budgets | `llm` | [Language models](docs/features/llm.md) | <!-- pack:llm -->
| **A chat with an AI assistant**: it calls your app's tools and answers as it writes | `assistant` | [Assistant](docs/features/assistant.md) | <!-- pack:assistant -->
| **Tools of other systems** for the assistant: the servers you name, only the tools you list, read-only | `connectors` | [Tools of other systems](docs/features/connectors.md) | <!-- pack:connectors -->
| **A knowledge base**: documents in, and passages and answers that cite them out | `rag` | [Knowledge base](docs/features/rag.md) | <!-- pack:rag -->
| **Reranking**: passages in the order of how well each answers a question, through Cohere, Voyage, Jina or a server of your own | `rerank` | [Reranking](docs/features/rerank.md) | <!-- pack:rerank -->
| **Text tools**: a text summarized, sorted into labels, read for fields or translated by the language model, each answer checked; its email addresses and its phone, card and account numbers taken out by pattern | `nlp` | [Text tools](docs/features/nlp.md) | <!-- pack:nlp -->
| **Web search** through Tavily, Brave or Exa | `websearch` | [Web search](docs/features/websearch.md) | <!-- pack:websearch -->
| **Reading a web page**, or a site's pages, as Markdown, without reaching your own network | `scrape` | [Reading web pages](docs/features/scrape.md) | <!-- pack:scrape -->
| **Scholarly works** found through OpenAlex, Crossref or Semantic Scholar, looked up by DOI, and cited as BibTeX, RIS, CSL-JSON or APA | `scholar` | [Scholarly works](docs/features/scholar.md) | <!-- pack:scholar -->
| **Uploads** straight to an S3-compatible store, with each file's text read in the background | `files` | [Files](docs/features/files.md) | <!-- pack:files -->
| **Scans read as text**: a scanned PDF and a picture, page by page, through Mistral OCR, in the background | `ocr` | [Reading scans](docs/features/ocr.md) | <!-- pack:ocr -->
| **CSV import and export**: the rows of a list out to a file a spreadsheet opens, and back in: every row or none | `import-export` | [Import and export of rows](docs/features/import-export.md) | <!-- pack:import-export -->
| **Search over your app's own rows**: one box on every page finds what the signed-in person may list, in every module | `app-search` | [Search over the app's rows](docs/features/app-search.md) | <!-- pack:app-search -->
| **Notifications** inside the app: a bell, a list, each user's switches | `notifications` | [Notifications](docs/features/notifications.md) | <!-- pack:notifications -->
| Transactional email with **Resend** | `resend` | [Resend](docs/integrations.md#resend) | <!-- pack:resend -->
| **A list of first steps** for a new user, taken from your modules: what to do first and what is done, on the dashboard | `first-steps` | [First steps](docs/features/first-steps.md) | <!-- pack:first-steps -->
| **Keys for your app's API**: a user makes a key, and their program reads with their rights, and changes nothing; a page lists what a key can call | `api-keys` | [API keys](docs/features/api-keys.md) | <!-- pack:api-keys -->
| **Outgoing webhooks**: your customers register an address and are sent your app's events, signed | `outgoing-webhooks` | [Outgoing webhooks](docs/features/outgoing-webhooks.md) | <!-- pack:outgoing-webhooks -->
| Read-only access for AI agents outside the app, over **MCP** | `mcp` | [MCP clients](docs/integrations.md#mcp-clients-optional) | <!-- pack:mcp -->
| **A public side** to write: sections on the home page, terms, privacy, a footer | `site` | [Public site](docs/features/site.md) | <!-- pack:site -->
| **Found by search engines, shared as a card**: `robots.txt`, a sitemap, canonical addresses, social cards and structured data; crawlers asked to leave what is behind the sign-in alone | `seo` | [Public pages for search engines](docs/features/seo.md) | <!-- pack:seo -->
| **An audit log** that an organization's administrators read and export | `audit` | [Audit log](docs/features/audit.md) | <!-- pack:audit -->
| **Feature flags**: a feature turned on for one user, one organization or a growing share of users, and off again, without a deployment | `feature-flags` | [Feature flags](docs/features/feature-flags.md) | <!-- pack:feature-flags -->
| **An operators' console**: the outbox's dead events, how each job last ran and the migrations applied, with no one's data | `backoffice` | [Operators' console](docs/features/backoffice.md) | <!-- pack:backoffice -->
| Error monitoring with **Sentry** | `sentry` | [Sentry](docs/integrations.md#sentry) | <!-- pack:sentry -->
| Product analytics with **PostHog** | `posthog` | [PostHog](docs/integrations.md#posthog) | <!-- pack:posthog -->
| **Containers**: the whole app without Vercel, from two images and a compose file that runs the database, the migrations, the API, the web app and the jobs | `docker` | [Containers](docs/features/docker.md) | <!-- pack:docker -->

<!-- pack:template:start -->
Keep only what you want with [`--with`](#choose-your-integrations). Combine features with [the recipes](docs/features/recipes.md), or take one into your own code with [the index](docs/features/README.md).

**With a coding agent,** paste one of these, with your own words in the brackets. Any agent that can run commands will do.

```text
Make a new app from https://github.com/yexin01/webapp-template, called [name], with [a chat with an assistant, file uploads and subscriptions] and nothing else. Start at its llms.txt.
```

```text
Take [the audit log] from https://github.com/yexin01/webapp-template into this project. Start at its llms.txt.
```
<!-- pack:template:end -->

It is secure by default: every API operation is authorized on the server, and tenants are isolated by the database as well as the application.
Pro access is granted only from verified Stripe data. Subscriptions belong to individuals: a user's Pro plan covers their own actions in every workspace they belong to and is never shared ([ADR-0002](dev-docs/adr/0002-organization-entitlements-contacts-adopter-decisions.md)). <!-- pack:stripe -->
A minimal UI exercises every integration, including an **Integrations** page (`/integrations`) that shows each service's mode and runs a live check against it.

The authoritative engineering specification is [`dev-docs/engineering-implementation-plan.md`](dev-docs/engineering-implementation-plan.md). Decisions are recorded in [`dev-docs/adr/`](dev-docs/adr/).

## Quick start

Prerequisites: Node.js 24 LTS (22.12 or newer works), pnpm 10.34.10 (any pnpm from 9.7 on fetches and runs it), [uv](https://docs.astral.sh/uv/) 0.13.6 or newer, and Docker. Versions, install notes and what to do on Node 25: [docs/setup.md](docs/setup.md#prerequisites).

<!-- pack:template:start -->
Make your app from the template, once. The second command renames it and creates `.env`. Add `--with <names>` to keep only some of the integrations, and `--db-port 54330` to run several projects side by side:

```bash
git clone https://github.com/yexin01/webapp-template.git your-product && cd your-product &&
pnpm init-template --name "Your Product" --slug your-product \
  --security-contact security@your-product.example \
  --conduct-contact conduct@your-product.example \
  --code-owners "@your-org/your-team"
```
<!-- pack:template:end -->

Then install and run it:

```bash
test -f .env || cp .env.example .env
pnpm bootstrap
pnpm db:up && pnpm db:migrate
pnpm check:setup
pnpm dev
```

In turn, they make the `.env` that a new clone of an app lacks, install the JavaScript and Python dependencies from the lockfiles, start PostgreSQL in Docker (127.0.0.1:54329) and create its schema, check the configuration, and serve the API on :8000 and the web app on :3000.

<!-- pack:template:start -->
**Without git.** A download of the repository is enough to start, in two commands. This one takes the place of the `git clone` line above; the second is the `pnpm init-template` command above, with `--with <names>` added to keep only the integrations you name ([Choose your integrations](#choose-your-integrations)).

```bash
mkdir your-product && curl -fsSL https://codeload.github.com/yexin01/webapp-template/tar.gz/refs/heads/main | tar -xz -C your-product --strip-components=1 && cd your-product
```

The command sends no sign-in, so it reads a public repository only: clone a private fork. Then go on with the second block. The new app's `AGENTS.md` records the commit the archive was made from. Before `pnpm verify` and `pnpm hooks:install`, which need a repository, run `git init && git add -A`.
<!-- pack:template:end -->

Everything up to `pnpm check:setup` needs no account and no key. `pnpm dev` needs the two keys of a free Clerk development instance, with Organizations enabled and **Membership optional**: until you paste them it stops with a message, because the web app cannot show a page without a Clerk instance. Then open http://localhost:3000 and http://localhost:3000/integrations.

The full guide is [docs/setup.md](docs/setup.md). It starts with one checklist of the steps only a person can do (accounts, keys, dashboard-only settings, authorizations); everything else is a command.

<!-- pack:template:start -->
## Choose your integrations

Every app gets the core: Clerk (sign-in, organizations, roles), PostgreSQL with row-level security (Supabase when hosted), the Next.js web app and the FastAPI API, the Vercel configuration, the Integrations page, and `projects`, the example module that `pnpm new:module` copies.
Every other integration is a pack, kept unless you leave it out. Each job already has its provider, wired, so you choose the jobs your app needs, never a provider:

| Name | Alias | Job | Provider | Needs | Brings | Keys |
|---|---|---|---|---|---|---|
| `stripe` | `billing` | Free and Pro subscriptions | Stripe | - | The billing module and its webhook; `/billing`, `/billing/success` and `/pro`; the plan badge and the paywall; the `reconcile-billing` job and its cron; `setup:stripe`, `billing:reconcile` and `test:stripe-sandbox`; the billing tables | `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, `STRIPE_PRICE_PRO_MONTHLY`, `STRIPE_PRICE_PRO_YEARLY` |
| `sentry` | `errors` | Error monitoring | Sentry | - | The Sentry adapters of the API and the web app, the build plugin and source maps, the instrumentation files, its settings and CSP origins | `SENTRY_DSN`, `NEXT_PUBLIC_SENTRY_DSN` |
| `posthog` | `analytics` | Product analytics | PostHog | - | The PostHog adapters, the browser SDK, its settings and CSP origins | `NEXT_PUBLIC_POSTHOG_KEY`, `NEXT_PUBLIC_POSTHOG_HOST` |
| `resend` | `email` | Transactional email | Resend | - | The email module: its port, the Resend adapter, the mock and the check | `RESEND_API_KEY`, `EMAIL_FROM` |
| `llm` | | Language models: text, tools, embeddings | Anthropic, OpenAI, Gemini, Mistral, or an OpenAI-compatible server | - | The llm module: chat and embedding models behind one port, the tokens of each day with their budgets and tables, `GET /api/v1/llm/usage`, the `prune-llm-usage` job and its cron, the operators' check and its dashboard card, the usage panel and the guide | `LLM_PROVIDER`, `LLM_API_KEY`, `LLM_MODEL` |
| `scrape` | `scraping`, `web-scraping` | Read a web page as Markdown | The API's own fetcher, or Firecrawl | - | The scrape module; `/scrape`; a page's text, title and links, or a site's pages, from a page or from code | `SCRAPE_API_KEY` (Firecrawl only) |
| `files` | `uploads`, `documents` | Upload files straight to storage, read their text (PDF, Office, OpenDocument, EPUB, RTF, email, HTML, text, CSV) | Any S3-compatible store | - | The files module: signed uploads and downloads, text extraction, the S3 adapter and the local store of `mock`; the `/files` page; its tables; the `sweep-files` job and its cron; tools for the assistant to list and read files | `FILES_S3_ENDPOINT`, `FILES_S3_BUCKET`, `FILES_S3_REGION` (not for R2), `FILES_S3_ACCESS_KEY_ID`, `FILES_S3_SECRET_ACCESS_KEY`, `NEXT_PUBLIC_FILES_ORIGIN` |
| `rag` | `knowledge`, `knowledge-base` | A knowledge base: documents in, passages and cited answers out | PostgreSQL with pgvector, and the llm pack's models | `llm`, `files` | The rag module: add a text, a file or, with `scrape`, a web page; search the passages; get an answer that cites them; `search_knowledge` for the assistant; its tables under row-level security; the `reindex-knowledge` job | None of its own (the llm pack's) |
| `mcp` | `agents` | Read-only access for AI agents | MCP with Clerk OAuth | - | The mcp module, Clerk access-token verification, the agent tools, resources and prompts of the modules, and the module generator's tool | `MCP_ENABLED` (Clerk OAuth, no new account) |
| `websearch` | `search`, `web-search` | Search the web | Tavily, Brave or Exa | - | The websearch module (its port, the three adapters and the mock), the `/web-search` page, the `web_search` tool and the check | `WEBSEARCH_PROVIDER`, `WEBSEARCH_API_KEY` |
| `assistant` | `ai-agent`, `chat` | An AI agent in a chat, with tools | The llm pack's model | `llm` | The assistant module: conversations, a bounded loop of tool calls, answers that stream; `/assistant`; the tools each module offers to the model | None of its own (the llm pack's) |
| `connectors` | `mcp-client`, `remote-tools` | Tools of other systems for the assistant | None: the servers you name | `assistant` | The connectors module: the client of the Model Context Protocol, which listed tool is offered and which is not, the check, and two made-up tools in mock mode ([guide](docs/features/connectors.md)) | `CONNECTORS_TOKENS` |
| `notifications` | `inbox` | Notifications inside the app: a bell, a list, preferences | None: the app's own database | - | The notifications module and its `prune-notifications` job; the header bell and `/notifications`; the tables; the adapter of the kernel's `Notifier` port ([guide](docs/features/notifications.md)) | None |
| `audit` | `audit-log`, `activity` | Administrators read their organization's audit log and export it | None: the app's own database | - | The audit module; `/audit-log`; reading the log that the app already writes, filtered and exported as CSV or JSON Lines; the grant and policy that let the request role read it ([guide](docs/features/audit.md)) | None |
| `site` | `marketing`, `landing`, `legal` | Sections for the home page, terms and privacy pages to write, a footer | None: static pages | - | Sections on the home page, `/terms` and `/privacy` as placeholders to write, a footer on every page, a web manifest ([guide](docs/features/site.md)) | None |
| `outgoing-webhooks` | `webhooks` | Signed events to your customers' servers | None: the customer's server | - | The outgoing_webhooks module; `/webhooks`; the contract by which a module offers an event; signing, retries and turning off; the `prune-webhook-deliveries` job | `OUTGOING_WEBHOOKS_SIGNING_KEY` |
| `rerank` | `reranker`, `ranking` | Put passages in the order of their relevance to a question | Cohere, Voyage, Jina, or a server of your own | - | The rerank module (its port, the four adapters and the mock), the `/rerank` page and the check; with `rag`, a search's first candidates in the reranker's order | `RERANK_PROVIDER`, `RERANK_API_KEY` |
| `scholar` | `references`, `papers`, `citations` | Find scholarly works, look one up by its DOI, write citations | OpenAlex, Crossref or Semantic Scholar | - | The scholar module (its port, the three adapters and the mock, the citation writers); `/scholar`; a search, a lookup by DOI and citations as BibTeX, RIS, CSL-JSON and APA, from a page or from code; the `search_papers` tool and the check | `SCHOLAR_PROVIDER`, `SCHOLAR_API_KEY` (production, for OpenAlex and Semantic Scholar), `SCHOLAR_CONTACT_EMAIL` (Crossref) |
| `app-search` | `find`, `command-palette` | Search over the app's own rows, from a box on every page | None: the app's own database | - | The app_search module: `POST /api/v1/search`; the contract by which a module says how its rows are found, and the sources of projects, files, the knowledge base and conversations; the search box of the header and `/search`; `search_app` for the assistant; the source of a module made by `pnpm new:module` ([guide](docs/features/app-search.md)) | None |
| `nlp` | `text-tools`, `text-operations` | Summarize, classify, extract from, translate and redact a text | The llm pack's model | `llm` | The nlp module: a summary, labels, fields and a translation from the model, each answer checked, and redaction by patterns, which asks no model; `TextService` for your own modules; `/text-tools`; no table | None of its own (the llm pack's) |
| `seo` | `sitemap`, `robots`, `open-graph` | Public pages for search engines and shared links: robots.txt, a sitemap, canonical addresses, cards, structured data | None: the app itself | - | `robots.txt` and `sitemap.xml`, made at build time from the list of public pages; canonical addresses at `APP_BASE_URL`; a social card drawn from the app's name; JSON-LD on the home page; only public pages, only in production, may be indexed; no API, no table | None (`APP_BASE_URL`) | <!-- pack:seo -->
| `feature-flags` | `flags`, `toggles` | Turn a feature on for one user, one organization or a share of users | None: the app's own database | - | The feature_flags module: flags a module declares in code; rules for everyone, a share of users, one organization or one user; `python -m app.cli flags`, each change in the audit log; `requires_flag` for a route; `GET /api/v1/feature-flags`, `useFlag` and `<FlagGate>`; `/feature-flags`; its table ([guide](docs/features/feature-flags.md)) | None |
| `first-steps` | `onboarding`, `getting-started`, `checklist` | A short list of first steps for a new user, taken from the modules | None: the app's own database | - | The first_steps module: the routes under `/api/v1/first-steps`; the contract by which a module says what its step is, and the steps of projects, files, the knowledge base and conversations; the dashboard's card and `/first-steps`; one table ([guide](docs/features/first-steps.md)) | None | <!-- pack:first-steps -->
| `import-export` | `csv`, `import`, `export` | Export a module's rows as a CSV file, and import one through the module's own create | None: the app's own database | - | The import_export module: a list's rows as a CSV file, and an import that makes every row with the module's create, or none; the contract by which a module says what its file holds, and the format of projects; the buttons of the projects panel and `/import-export`; the format of a module made by `pnpm new:module` ([guide](docs/features/import-export.md)) | None | <!-- pack:import-export -->
| `api-keys` | `api-tokens`, `personal-access-tokens` | Keys that let a program read the app's API | None: the app's own database | - | The api_keys module: a key shown once, in one context, holding read permissions its owner has, taken only by the routes that say so (the two project lists), whose requests are read-only; `/api-keys` to make, list and revoke them, and `/api-keys/reference`, what a key can call, made from the OpenAPI document; off until `API_KEYS_ENABLED=true`; one table ([guide](docs/features/api-keys.md)) | None | <!-- pack:api-keys -->
| `ocr` | `text-recognition`, `scans` | Read scanned PDFs and pictures as text | Mistral OCR | `files` | The ocr module (its port, the Mistral adapter and a mock that reads no file); a PDF without a text layer and a picture (PNG, JPEG, WebP, TIFF) read in the background by the files pack; `GET /api/v1/ocr`; a line on `/files`; the check ([guide](docs/features/ocr.md)) | `OCR_API_KEY` | <!-- pack:ocr -->
| `backoffice` | `ops`, `operations`, `admin` | An operators' console: the outbox, the jobs and the migrations | None: the app's own database | - | The backoffice module; `/backoffice`, for operators; the record of each job's last run; the `outbox dead` and `outbox retry` commands; a migration ([guide](docs/features/backoffice.md)) | None |
| `docker` | `self-host`, `container` | Run the app in containers, without Vercel | None: Docker on your own host | - | The API and web images, the compose file with the database, the migrations and the job scheduler, `test:docker`, its CI job and the [guide](docs/features/docker.md) | None |

Add `--with` and the names or aliases to keep to the `pnpm init-template` command of the quick start, for example `--with clerk,stripe,sentry`.
The core names (`clerk`, `postgres`, `supabase`, `vercel`) are accepted and change nothing, so `--with clerk` (or `--with none`) keeps the core alone, and without `--with` every pack stays.
A pack that needs others (the Needs column) brings them along, and the run says so; leaving a pack out leaves out what needs it.
The run removes every trace of the packs left out (code, dependencies, migrations, settings, routes, pages, jobs, tests, CI steps and documentation), then relocks, installs, formats and regenerates the API contract, raising `API_VERSION` when the removal took something out of it; `--no-install` prints those commands instead.
The choice is made once, on the first run: the new app's `AGENTS.md` records it, and says how to add a pack back from this repository.
`--list` prints this table without its Brings column, and `--dry-run` lists what would go.
How packs work, and how to change or add one: [docs/architecture.md](docs/architecture.md#packs).

**Coding agents:** asked to build an app from this repository with some of these tools, run the quick start with `--with` and their names, then set up only the chosen integrations as [docs/setup.md](docs/setup.md) describes.
Asked to bring one of them, or a later fix of the template, into an app that was made from this template, follow "Take a feature" in [docs/features/README.md](docs/features/README.md): what the template did since the app was made comes in as one commit, with what the core has gained. `pnpm --silent pack:show <name> --summary`, run in a clone of this repository, lists what a pack consists of (`--json` for data).
Asked to build one feature with this repository as the reference, start at [docs/features/README.md](docs/features/README.md): it lists every feature with its guide, and says how to take one into a new app, into an app made from this template, or into any other codebase.

**Point an agent at one tool or a combination.** Without a clone, [`catalog.json`](catalog.json), readable at the repository's raw address, says what each pack is, what it keeps and what needs it, its settings, pages, API paths, guide, migrations, dependencies and commands, and what every app has ([its schema](catalog.schema.json)). For a codebase of your own, `pnpm pack:take <names> --to <folder>` copies the files of the named features and of what they need into `<folder>/api` and `<folder>/web`, leaves and names what is already there, and says what is left to write (`--dry-run`; `--json` for data, run as `pnpm --silent pack:take`).

**As tools of your agent.** `node scripts/toolkit-mcp.mjs` is an MCP server over stdio, with no dependency and nothing to install: `search_features`, `get_feature` (one part at a time), the guides as resources, and two prompts, for a new app and for taking features into your code. It reads the clone it runs in and nothing else, and it is not your app's MCP endpoint. Add it with your agent's command for a local server, where the server's command is `node <absolute path of this clone>/scripts/toolkit-mcp.mjs`, for example:

```bash
<agent> mcp add toolkit -- node <absolute path of this clone>/scripts/toolkit-mcp.mjs
```

An agent that reads its servers from a settings file of yours takes `{"mcpServers": {"toolkit": {"command": "node", "args": ["<clone>/scripts/toolkit-mcp.mjs"]}}}`. No file of this repository starts it ([why](docs/limitations.md#what-the-template-deliberately-does-not-do)).
<!-- pack:template:end -->

## Commands

Tests never use your `.env`. Database tests create and drop their own database, and refuse non-local servers.

**Develop**

| Command | Purpose |
|---|---|
| `pnpm bootstrap` | Install JavaScript and Python dependencies from the lockfiles |
| `pnpm api:lock` | Update `apps/api/uv.lock` after you edit a Python dependency (`pnpm install` updates the JavaScript lockfile) |
| `pnpm dev` | Check the configuration, then run the API and web app with reload. macOS and Linux only: on Windows use WSL, or run `pnpm dev:api` and `pnpm dev:web` in separate terminals |
| `pnpm demo`, in the template | The whole app on http://localhost:3300, signed in, with sample data and no account ([the demo](tools/demo/README.md)); `pnpm demo:pictures`, with a language model named, makes the pictures above again | <!-- pack:template -->
| `pnpm dev`, billing in sandbox mode | Also starts the Stripe CLI's webhook listener | <!-- pack:stripe -->
| `pnpm build` | Production build of the web app from your `.env`. The placeholder Clerk keys of `.env.example` build; a build you deploy needs your own |
| `pnpm build:check` | Account-free production build (it gets a minimal environment, not your shell's, and reads no `.env`; the scan reads both, to look for their values), a check that the build prerendered every page (only the Clerk sign-in and sign-up pages render on demand), plus the bundle secret scan: what CI runs |
| `pnpm format` | Format the web app (Prettier) and the API and perf code (Ruff) |
| `pnpm contracts` | Regenerate the OpenAPI document and the TypeScript API types |
| `pnpm new:module <name>` | Scaffold a tenant-scoped feature module end to end ([docs/architecture.md](docs/architecture.md#adding-a-feature)) |
| `pnpm hooks:install` | Scan staged changes for secrets before each commit ([gitleaks](https://github.com/gitleaks/gitleaks), or its pinned container image when Docker runs). Undo with `git config --unset core.hooksPath` |
| `pnpm perf:server` / `pnpm perf:run` | Local performance server and k6 scenarios ([perf/README.md](perf/README.md)) |
| `cd apps/api && uv run python -m app.cli job [name]` | List or run the scheduled jobs (`drain-outbox`, `prune-expired`, `reconcile-memberships`, and those of the integrations) |
| `cd apps/api && uv run python -m app.cli flags list` | List the feature flags and their rules; `flags set` and `flags clear` change them ([guide](docs/features/feature-flags.md)) | <!-- pack:feature-flags -->
| `cd apps/api && uv run python -m app.cli outbox dead` | List the events whose handlers failed for good; `outbox retry <id>` hands them over again ([guide](docs/features/backoffice.md)) | <!-- pack:backoffice -->
| `cd apps/api && uv run python -m app.cli api-keys revoke --user <id>` | End every API key of one user ([guide](docs/features/api-keys.md#end-every-key-of-a-user)) | <!-- pack:api-keys -->

**Check**

| Command | Purpose |
|---|---|
| `pnpm check:setup [--send-test-events]` | Validate the configuration and run the checks of the Integrations page without signing in |
| `pnpm verify` | The checks of CI's api, web and secrets jobs, in CI's order, ending with a PASS/FAIL table; a step that cannot run is SKIPPED, and a run in which nothing passed ends NOTHING RAN (`--help` lists the options). It stops first at a file git does not track yet (`git add -A`: the generator step copies tracked files). CI's other jobs have commands of their own, listed in the tables below: `pnpm test:vercel-build` and `pnpm test:supabase` among them |
| `pnpm verify:quick` | Lint, format, types, and the API and web tests |
| `pnpm verify:quick`, in the template | Also the footprint check of the integration packs (`pnpm check:packs`) | <!-- pack:template -->
| `pnpm test:recipe` and `pnpm test:demo`, in the template | The two checks of CI's web job that `pnpm verify` leaves out: the worked example of the recipes, applied to a copy, and every page of [the demo](tools/demo/README.md) in a browser (both need PostgreSQL) | <!-- pack:template -->
| `pnpm verify:sandbox` | The checks that need provider accounts, each when its keys are in `.env`; ends with an evidence record. It creates objects in those accounts, a test user in your Clerk development instance among them, so it needs the owner's go-ahead (A3 in the [checklist](docs/setup.md#manual-steps-checklist)) |
| `pnpm test` | API tests (needs `pnpm db:up`) and web unit tests |
| `pnpm test:e2e` | Playwright tests. Account-free pages, axe and keyboard checks run by default; `E2E_SANDBOX=1` adds the signed-in flows, which create a Clerk test user (A3) |
| `pnpm test:coverage` | Coverage of the API (`pytest-cov`, with branches) and the web app (`@vitest/coverage-v8`), printed in the terminal; needs `pnpm db:up`. It reports only: no threshold fails it ([limitations](docs/limitations.md#what-the-template-deliberately-does-not-do)) |
| `pnpm test:stripe-sandbox` | The Stripe lifecycle suite against your sandbox (needs keys; changes the sandbox) | <!-- pack:stripe -->
| `pnpm lint` / `pnpm typecheck` | ESLint, the Prettier check, Ruff (lint and format check), import contracts and migration lint / `tsc` and mypy (strict) |
| `pnpm contracts:check` | Fail if the generated contracts are stale |
| `pnpm contracts:compat` | Fail if the OpenAPI document breaks a client of the previous one without raising `info.version` (compared with the merge base of HEAD and `CONTRACT_BASE`, else `origin/HEAD`, `origin/main` or `main`) |
| `pnpm check:bundle-secrets` | Fail if server-only values appear in the browser bundle (after `pnpm build`) |
| `pnpm check:links` | Fail if a relative Markdown link, its `#heading` fragment, or a `docs/…#heading` pointer in code does not resolve |
| `pnpm test:scripts` | The tests of the scripts in `scripts/` |

**Database**

| Command | Purpose |
|---|---|
| `pnpm db:up` / `pnpm db:down` | Start or stop the local PostgreSQL 17 container |
| `pnpm db:migrate` | Apply pending migrations (local databases only unless `--allow-remote`) |
| `pnpm db:api-login` | Give the runtime role `app_login` a password for a hosted database (`--allow-remote`; [docs/setup.md](docs/setup.md#supabase-optional-hosted-database)) |
| `pnpm db:seed --yes` | Load deterministic synthetic fixtures into the **local** database. They are not Clerk accounts, so they never appear when you sign in. Refuses without `--yes` |
| `pnpm db:reset --yes` | Drop schema `app` and the migration ledger, re-apply the migrations and seed (**local** only). Objects a migration creates outside `app` survive it; for an empty start use `docker compose down -v && pnpm db:up && pnpm db:migrate`. Pass `--yes` after the script name, not after `--`. Both seed and reset need `APP_ENV=local` or `test` set explicitly (`.env` from `.env.example` does), and a local host or a Unix socket in a standard local directory |
| `pnpm db:restore-drill` | Dump the local database, restore it into a throwaway PostgreSQL container, verify it, and remove the container ([details](docs/operations.md#backup-and-restore)) |

<!-- pack:stripe:start -->
**Billing**

| Command | Purpose |
|---|---|
| `pnpm setup:stripe --currency usd --monthly 900 --yearly 9000` | Create the Pro product and its two prices in a Stripe **sandbox** and print the `.env` lines (amounts in minor units) |
| `pnpm billing:reconcile` | Compare billing records with Stripe (dry run; add `--apply`), as the scheduled `reconcile-billing` job does |

<!-- pack:stripe:end -->
**Deploy and CI**

| Command | Purpose |
|---|---|
| `pnpm test:vercel-build` | Build the root `vercel.json` with the pinned Vercel CLI and assert the output; deploys nothing |
| `pnpm test:supabase` | Run the API tests on Supabase's PostgreSQL image (needs Docker) |
| `pnpm test:docker` | Build the container images, run the stack and check it (needs Docker and the network); publishes nothing | <!-- pack:docker -->
| `pnpm security:audit` | Dependency vulnerability audit: the web production tree and the API lockfile fail on any advisory; every other package version in `pnpm-lock.yaml` (the development tools) fails on an advisory filed as malware (CWE-506) and reports its other advisories |
| `pnpm security:licenses` | Fail if a production dependency's license is not on the allowlist in `scripts/check-licenses.mjs` |

**Template**

| Command | Purpose |
|---|---|
| `pnpm init-template` | Rename the template, fill in the community contacts and the code owners, create `.env`, and keep only the integrations `--with` names (`--list` prints them; see [docs/setup.md](docs/setup.md#steps)) |
| `pnpm test:init-template` | Check that `init-template` leaves no original identifiers (runs on temporary copies of the tracked files; `git add` new files to include them) |
| `pnpm check:packs` | Fail if an integration's code or text appears outside the files and marked regions the manifest gives it (`--pack <name>` for one); a step of `pnpm verify` ([docs/architecture.md](docs/architecture.md#packs)) | <!-- pack:template -->
| `pnpm catalog` | Write `catalog.json`, the features as data, from the manifest, the guides and the code; run it after you change a pack or a guide (`git add -A` first). `--check` writes nothing and fails when it is stale, as a test does | <!-- pack:template -->
| `pnpm pack:take <names> --to <folder>` | Copy the named features, and what they need, into another codebase, and say what is left to write; `--dry-run`, `--json`, `--api-dir`, `--web-dir` | <!-- pack:template -->
| `node scripts/toolkit-mcp.mjs` | The toolkit's MCP server over stdio, for your agent to start: find and read features | <!-- pack:template -->
| `pnpm test:compose --selection <preset>` | Run every gate on a copy that `init-template --with` trimmed to a selection, as init delivers it, then generate a module and check it (`--with <names>` for any other selection; `--help` lists the presets); CI's compose job runs each preset | <!-- pack:template -->
| `pnpm test:new-module` | Check that freshly generated modules pass every gate, their own tests included (same copy rule, but it stops at any file git does not track yet: `git add -A` first, as after `pnpm new:module`) |
| `pnpm check:placeholders` | Fail if `SECURITY.md`, `CODE_OF_CONDUCT.md` or `.github/CODEOWNERS` still has a placeholder, or an example contact of the quick start, after the project was renamed |
| `pnpm check:placeholders`, the public site | It also fails while the home page's sections or a legal page is still a placeholder | <!-- pack:site -->

## Repository map

- `apps/web/`: the Next.js app. Routes in `src/app`, feature UI in `src/features/*`, presentational components in `src/ui`, infrastructure in `src/lib`.
- `apps/api/`: the FastAPI app. A shared kernel (`app/kernel`) and feature modules in `app/modules/`, each with domain, ports, service, adapters, routes and wiring. Tests in `tests/`. The modules:
  - `identity`: users, the organization-membership mirror and the tenant context, from Clerk
  - `billing`: Free and Pro subscriptions <!-- pack:stripe -->
  - `projects`: the example tenant-scoped resource, and the generator's reference
  - `email`: transactional email <!-- pack:resend -->
  - `diagnostics`: the operators' integration report and checks
  - `backoffice`: the operators' console: what is stuck in the outbox, the jobs and the migrations <!-- pack:backoffice -->
  - `mcp`: read-only access for AI agents <!-- pack:mcp -->
  - `llm`: language models, embeddings and token budgets <!-- pack:llm -->
  - `rag`: the knowledge base: documents, search, cited answers <!-- pack:rag -->
  - `assistant`: the chat, its conversations and the tools its model may call <!-- pack:assistant -->
  - `connectors`: the tools of other systems the assistant may use, from servers you name <!-- pack:connectors -->
  - `websearch`: web search through Tavily, Brave or Exa <!-- pack:websearch -->
  - `scrape`: a web page a user names, as Markdown <!-- pack:scrape -->
  - `files`: file uploads to a store, and the text of each file <!-- pack:files -->
  - `notifications`: what a module tells a user inside the app <!-- pack:notifications -->
  - `audit`: the audit log, read and exported <!-- pack:audit -->
  - `outgoing_webhooks`: your customers' addresses, and the signed events sent to them <!-- pack:outgoing-webhooks -->
  - `rerank`: passages in the order of how well each answers a question, through Cohere, Voyage, Jina or a server of your own <!-- pack:rerank -->
  - `scholar`: scholarly works through OpenAlex, Crossref or Semantic Scholar, and their citations <!-- pack:scholar -->
  - `app_search`: one search over the rows each module says how to find <!-- pack:app-search -->
  - `nlp`: a text summarized, sorted into labels, read for fields, translated or redacted <!-- pack:nlp -->
  - `feature_flags`: the flags that modules declare, and the rules that turn them on or off <!-- pack:feature-flags -->
  - `first_steps`: what a new user does first, each step a module's own, on the dashboard <!-- pack:first-steps -->
  - `import_export`: the rows of a list out to a CSV file and back in, through the module's own list and create <!-- pack:import-export -->
  - `api_keys`: a user's keys for the app's API, for the routes that take one, read-only <!-- pack:api-keys -->
  - `ocr`: a scanned PDF or a picture read as text through a recognizer <!-- pack:ocr -->
- `packages/contracts/`: the generated OpenAPI document, and the fixtures both apps' configuration tests share.
- `supabase/`: the migrations (applied by `pnpm db:migrate`, not by the Supabase CLI), `seed.sql`, and `restore/`.
- `scripts/`: the commands behind the `pnpm` scripts.
- `docs/`: the documentation below. `dev-docs/`: the specification, the ADRs and the evidence records.
- `perf/`: k6 scenarios and the local performance server.
<!-- template-only:start -->
- `proofs/`, `docs-notes/`: the template maintainers' records. `tools/factory/`: the factory's code, the command line of the autonomous development system ([specification §24](dev-docs/engineering-implementation-plan.md#24-developer-system-factory), [its README](tools/factory/README.md)). `pnpm init-template` removes them from your copy, and `tools/` as well when nothing else is left in it.
<!-- template-only:end -->
- `.github/`: CI, CodeQL, the **Database migrate** workflow, and the issue and pull request templates.
- `.devcontainer/`: the quick start's toolchain and a database, for an editor or a hosted workspace that opens dev containers. `.agents/skills/` and `.claude/skills/`: short instructions for coding agents. `.gemini/settings.json` and `.aider.conf.yml`: pointers to `AGENTS.md` ([setup.md](docs/setup.md#an-agent-on-a-new-machine-or-in-a-sandbox)).
- `vercel.json`: one Vercel project with Services (web and API together, and the crons). `docker-compose.yml`: the local database. `.env.example`: every setting, in tiers.
- `docker/`: the images and the compose file that run the app without Vercel ([guide](docs/features/docker.md)). <!-- pack:docker -->

## Documentation

| Read | For |
|---|---|
| [docs/setup.md](docs/setup.md) | Clone to a running app, a configured sandbox, and a first preview. Starts with the checklist of manual steps |
| [docs/integrations.md](docs/integrations.md) | Each provider: variables, checks, failure modes, and what is verified |
| [docs/deployment.md](docs/deployment.md) | Vercel, GitHub and production: the variable map, previews, rollback, and what to decide before launch |
| [docs/operations.md](docs/operations.md) | Key rotation, migrations, jobs, incidents, backups, outages |
| [docs/limitations.md](docs/limitations.md) | What is not verified, what was deferred, and what the template deliberately does not do |
| [docs/features/README.md](docs/features/README.md) | Every feature: where it is, how to use it from code, and its guide |
| [docs/architecture.md](docs/architecture.md) | Architecture, module anatomy, how to add a feature |
| [docs/data-inventory.md](docs/data-inventory.md) | The personal data the template handles, and the retention and deletion checklist |
| [AGENTS.md](AGENTS.md), [CONTRIBUTING.md](CONTRIBUTING.md), [SECURITY.md](SECURITY.md) | Rules for agents and contributors, and how to report a vulnerability |

## Contributing and security

See [CONTRIBUTING.md](CONTRIBUTING.md), [SECURITY.md](SECURITY.md), and [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md). Licensed under [Apache-2.0](LICENSE).
