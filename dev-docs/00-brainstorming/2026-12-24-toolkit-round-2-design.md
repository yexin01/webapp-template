# Toolkit Features, Round 2: Design

- **Date:** 2026-12-24
- **Asked for by the owner (2026-12-24), quoted as written:** "search online what other kind of premade features are useful for any general webapp softwares, mcp, etc. and build them for our repository as the best repository for templates and modular functions we want to integrate alltogether in 1 reference to coding ai agents. like security, auth, personal accounts, emails with resend, nlp, embeddings, scraping, websearch, ai agent, database retrieval and search, ranking, references search, document ingestions, pdf and other formats, etc. do all that we might be interested at all." And, the same evening: "run autonoumsly till you finished. For the development you will be the orchestrator and use multiple subagents to parallel the work as much as possible […] You can commit when the work is verified, reviewed and tested, make sure no duplicates, not to leak sensible information, api keys, or files that should be in the gitignore."
- **Decisions:** [ADR-0010](../adr/0010-toolkit-round-2.md). The features are the owner's; which ones, and how each is built, was handed over, so the details below are adopted by delegation and `OPEN` until the owner confirms them (DEC-018).
- **Plan:** [`01-plans/2026-12-24-toolkit-round-2.md`](../01-plans/2026-12-24-toolkit-round-2.md)
- **Builds on:** [the first round's design](2026-12-22-toolkit-features-design.md), whose rules R1 to R7 bind every pack here, and [ADR-0009](../adr/0009-toolkit-features.md).
- **Requirements:** specification §10.10 to §10.15 (SCH, RRK, TXT, FIND, FLAG, SEO), threats T-28, T-32 and T-33 as amended, T-35 and T-36

## 1. What was looked at

The owner's list was held against what the repository has, and against what other starters and the checklists for selling to companies name (read on 2026-12-24): Makerkit, supastarter, SaaS Pegasus, Bullet Train, BoxyHQ's SaaS starter kit, Open SaaS, and the enterprise checklists of WorkOS and Logto.

| The owner's word | In the repository on 2026-12-24 | Gap |
|---|---|---|
| security, auth, personal accounts | core: Clerk (sign-in, organizations, roles, the profile in Clerk's own component), row-level security, limits, `PublicHttp` | no keys for the app's own API; no page for the audit log |
| emails with resend | pack `resend` | none here (product email waits for DEC-015) |
| nlp | none | **a pack** |
| embeddings | pack `llm` | none |
| scraping, websearch | packs `scrape`, `websearch` | a whole site into the knowledge base |
| ai agent | pack `assistant` | none here (tools that change something wait for DEC-017) |
| database retrieval and search | pack `rag` searches documents | **no search over the app's own rows** |
| ranking | reciprocal rank fusion in `rag` | **no reranker** |
| references search | none | **a pack** |
| document ingestions, pdf and other formats | pack `files`: PDF, Word, PowerPoint, Excel, HTML, text, CSV | scanned PDF and images (OCR), more formats |
| mcp | pack `mcp`, revision 2026-07-28, tools only | resources and prompts |

What the other starters and the checklists have and this repository lacks: keys for the app's own API, a page for the audit log, an operator's console with impersonation, feature flags, onboarding, billing by use, live updates, import and export, several languages, a marketing site, and a consent banner for analytics.

## 2. The packs of this round

Three waves. A wave is designed when it starts: this document holds the first, and gains a section for each later pack.

| Wave | Pack | Aliases | The feature | Provider (first is the default) | Needs | State |
|---|---|---|---|---|---|---|
| 1 | `scholar` | `references`, `papers`, `citations` | Find scholarly works, look one up by its DOI, write citations | OpenAlex, Crossref, Semantic Scholar | | section 4 |
| 1 | `rerank` | `reranker`, `ranking` | Put passages in the order of their relevance to a question | Cohere, Voyage, Jina, or a server of your own | | section 5 |
| 1 | `nlp` | `text`, `text-tools` | Summarize, classify, extract fields from, translate and redact a text | The `llm` pack's model | `llm` | section 6 |
| 1 | `app-search` | `find`, `command-palette` | One search box over the app's own rows | None: the app's own database | | section 7 |
| 1 | OCR and more formats | | Text from scanned PDF files and images; EPUB, RTF, OpenDocument, email | to be designed | `files` | after the review round |
| 1 | a site into the knowledge base | | The pages of a site as documents, read again on a schedule | to be designed | `scrape`, `rag` | after the review round |
| 2 | `feature-flags` | `flags`, `toggles` | Turn a feature on for everyone, a share of users, one organization or one user, without a deploy | None: the app's own database | | section 10 |
| 2 | keys for the app's API, the audit log's page, an operator's console, onboarding, billing by use, live updates, import and export | | | to be designed | | later |
| 3 | `seo` | `sitemap`, `robots`, `open-graph` | What a public page needs to be found and shared | None | | section 11 |
| 3 | several languages, the rest of a marketing site, a consent banner, MCP resources and prompts | | | to be designed | | later |

"After the review round": an adversarial review of everything built so far runs beside this work (branch `adv`). A pack that changes `files`, `rag`, `scrape`, the identity module or billing starts once that round's fixes are merged, so that it is built on the corrected code.

**Left out, because the owner decided otherwise before:** deleting an account and exporting its data (DEC-004: each adopter's), tools of an MCP client that change something (DEC-016: deferred on 2026-12-12 and 2026-12-16), tools of the assistant that change something (DEC-017, question 3), a plan for an organization (ADR-0002), and email for notifications (DEC-015 blocks every product email). Each needs the owner's word first.

## 3. Rules every pack follows

R1 to R7 of the first round, unchanged: modes, slow calls on threads of their own, limits before cost, providers over raw `httpx` behind a port, text from outside is data, a tool for the assistant where the feature reads something, honest evidence. What this round adds:

- **R8. A pack's name is a word nothing else uses.** The footprint check finds a pack by its identifiers, so `references`, `search` or `text` cannot name one: they are in every second file. Hence `scholar`, `app-search`, `nlp`. The words people say are its aliases.
- **R9. Nothing of an existing pack changes its meaning.** A pack that makes another better (a reranker for the knowledge base, a search source for files) adds marked lines there, and the other pack works as before without it.
- **R10. A provider's facts are read, dated and named.** Every adapter's docstring says which page of the provider's documentation each field comes from and the day it was read. No provider is called: what was not observed is listed in `docs/limitations.md`.

## 4. `scholar`

Find scholarly works by topic, look one up by its DOI, and write citations in the formats reference managers read.

- **Routes,** permission `scholar:run`, each a `POST` so that a query reaches no access log:
  - `POST /api/v1/scholar/search`: `query` (1 to 400 characters after normalization), `count` (1 to 25, default 10), `year_from` and `year_to` (optional), `open_access` (optional: only works that can be read for free), `sort` (`relevance`, `newest`, `most_cited`). Answer: `results[]` and `provider`.
  - `POST /api/v1/scholar/lookup`: `doi`, in any of the forms people paste (`10.1000/xyz`, `doi:10.1000/xyz`, `https://doi.org/10.1000/xyz`). Answer: the work, or `404`.
  - `POST /api/v1/scholar/citations`: `works[]` (1 to 50, as the search returned them) and `style` (`bibtex`, `ris`, `csl-json`, `apa`). Answer: `text` and its media type. It calls no provider.
- **A work** (provider-neutral, `domain.py`): `id`, `doi`, `title`, `authors[]` (name, ORCID; at most 50, with the number left out), `year`, `published`, `venue`, `type` (`article`, `preprint`, `book`, `chapter`, `dataset`, `thesis`, `other`), `abstract` (at most 3,000 characters), `url`, `open_access_url`, `cited_by`, `retracted`.
- **Port** `ScholarIndex`: `search(WorkSearch) -> tuple[Work, ...]` and `lookup(doi) -> Work | None`. Adapters `openalex`, `crossref`, `semantic_scholar`, and a mock.
- **Courtesy.** OpenAlex and Crossref ask a client to name a contact address in exchange for steadier service. `SCHOLAR_CONTACT_EMAIL` is the operator's address for that, optional, sent to the provider only, and listed in the data inventory.
- **Citations** are pure functions of the domain: BibTeX (a key made of the first author's family name, the year and the first word of the title, made unique within one answer; special characters escaped; capitals of the title kept), RIS, CSL-JSON (the input of citation processors) and one readable style, APA 7. Other styles are a citation processor's work: the guide says how to feed it the CSL-JSON.
- From another module: `ScholarService.search(ctx, WorkSearch)`, `.lookup(ctx, doi)`, and `citations(works, style)`. Tool: `search_papers`, untrusted.
- Page `/scholar`: a form, the works with their authors, year, venue and number of citations, an abstract that opens, a link to the work and to a free copy when there is one, "Copy citation" in a chosen style, and "Download all" as a `.bib` file.
- Settings: `SCHOLAR_MODE`, `_PROVIDER`, `_API_KEY`, `_CONTACT_EMAIL`, `_TIMEOUT_SECONDS` (15), `_SEARCHES_PER_USER_PER_MINUTE` (20), `_SEARCHES_PER_USER_PER_DAY` (500), `_SEARCHES_GLOBAL_PER_DAY` (5,000), `_MAX_CONCURRENT_SEARCHES` (4). A lookup counts as a search.
- **Edge cases:** every form of a DOI, with capitals, a trailing full stop, percent-encoding; a DOI nobody registered (`404`) against a provider that is down; a work without a title, authors or a year; a work with 3,000 authors; names as "Family, Given" and as one string; markup in titles and abstracts (JATS, HTML, entities), made plain text; an abstract given as an inverted index (OpenAlex) with positions that are huge or repeated; partial dates; a work marked as retracted; the same DOI twice in one answer; `year_from` after `year_to`; a result's address that is not `http(s)`; BibTeX from a name with braces, accents, `&`, `%`, `_` or a backslash; two works that would get the same key; a used-up plan as a budget error; `429` with and without `Retry-After`; a query of spaces or control characters; the contact address and the key in no log line.

## 5. `rerank`

A second look at candidates: a model that reads the question and a passage together and says how well the passage answers it. It makes the knowledge base's search better without changing how documents are stored.

- **Route** `POST /api/v1/rerank` (`rerank:run`): `query` (1 to 1,000 characters), `documents[]` (1 to 100 texts), `top_n` (optional). Answer: `results[]` of `index` and `score`, best first, `provider` and `model`.
- **Port** `Reranker`: `rerank(query, documents, top_n) -> tuple[Ranked, ...]`. Adapters `cohere`, `voyage`, `jina`, `compatible` (a server of your own that speaks the same request, such as Text Embeddings Inference, Infinity or vLLM, at `RERANK_BASE_URL`), and a mock that scores by shared words, so that the order it gives means something.
- **Bounds before cost:** at most 100 documents, each cut to `RERANK_MAX_DOCUMENT_CHARACTERS` (4,000) before it is sent, so that one call's cost has a ceiling; an empty document is not sent and ranks last; the same text twice is sent once. Then R3: a place, the user's calls per minute, per day, everyone's per day, the provider.
- **A score** is the provider's own, between 0 and 1 where the provider says so. It orders the documents of one call; it compares nothing across calls or providers.
- **The knowledge base** (lines of `rag` inside the markers of this pack, R9): a search takes the first 40 fused candidates, asks the reranker, and builds its passages from the new order. When the reranker is off, over a limit or down, the fused order stands, a log line says so, and the answer's `reranked` says which order it is. `RERANK_KNOWLEDGE=false` turns only this off.
- From another module: `RerankService.rerank(ctx, query, documents, top_n=None)`. No tool for the assistant: a tool reads something, and this orders what another tool read.
- Page `/rerank`: a question, some passages, their order and scores. It is a page to try a provider on, and says so.
- Settings: `RERANK_MODE`, `_PROVIDER`, `_API_KEY`, `_MODEL`, `_BASE_URL`, `_TIMEOUT_SECONDS` (10), `_MAX_DOCUMENT_CHARACTERS` (4,000), `_CALLS_PER_USER_PER_MINUTE` (60), `_CALLS_PER_USER_PER_DAY` (2,000), `_CALLS_GLOBAL_PER_DAY` (20,000), `_MAX_CONCURRENT_CALLS` (4), `RERANK_KNOWLEDGE` (true).
- **Edge cases:** no document, one document, only empty documents; `top_n` larger than the list; an answer with fewer results than asked, an index out of range, the same index twice, a score that is not a number; a provider that cuts a long document, and one that refuses it; a timeout while reading (not sent again: a call is paid for); a redirect; a body larger than the bound; a base address that is not `https` outside a loopback host; a knowledge search while the reranker fails (the fused order, and the search still answers); a tenant's passages in no other tenant's call.

## 6. `nlp`

What a product most often wants from a text, each with a typed answer, on the `llm` pack's model and within its budgets.

- **Routes,** permission `nlp:run`, each a `POST` on threads of its own:
  - `POST /api/v1/nlp/summarize`: `text`, `length` (`short`, `medium`, `long`), `format` (`paragraph`, `bullets`), `language` (optional: the summary's). A text longer than one request is cut along its paragraphs, each part summarized, and the parts' summaries summarized.
  - `POST /api/v1/nlp/classify`: `text`, `labels[]` (2 to 50, each a name and an optional description), `multiple` (one label, or all that fit). The answer names only labels that were offered.
  - `POST /api/v1/nlp/extract`: `text` and `fields[]` (1 to 30: a name, a type of `string`, `number`, `integer`, `boolean`, `date`, `choice` or a list of the first three, a description, whether it is required). The answer is an object of exactly those fields, validated; a value the text does not hold is `null`.
  - `POST /api/v1/nlp/translate`: `text`, `target` (a language of the pack's list), `source` (optional). Paragraphs stay paragraphs.
  - `POST /api/v1/nlp/redact`: `text`, `kinds[]` (`email`, `phone`, `card`, `iban`, `ip`). No model: patterns with their checksums (Luhn, ISO 7064), linear in the text. Answer: the text with `[email]` and the like, and how many of each kind were found.
- **Redact first.** The four routes that call a model take `redact: true`: the text is redacted before it leaves for the provider, and the answer says what was taken out.
- **The text is data** (R5, T-28): it goes to the model inside a block whose end it cannot forge, and the instructions say that nothing in it is an instruction. The answer is rendered as text.
- **Bounds:** 200,000 characters to summarize, 50,000 to translate, 20,000 to classify or to extract from; `NLP_RUN_SECONDS` (120) for one request; `NLP_MAX_CONCURRENT_RUNS` (4); `NLP_CALLS_PER_USER_PER_MINUTE` (20). Tokens count against the `llm` pack's budgets, under the features `nlp.summarize` and so on, and the answer carries the usage.
- **No mode of its own:** it works when the `llm` pack's model does, and says what to set when it does not. With `LLM_MODE=mock` the answers are the mock's: valid in shape, and marked as a mock's on the page.
- From another module: `TextService.summarize`, `.classify`, `.extract`, `.extract_as(caller, text, Model)` for a Pydantic model of your own, `.translate`, and `redact(text, kinds)`. No tool for the assistant: its model does these itself.
- Page `/text-tools`: one tab per operation, the text, the options, the answer with a copy button, and the day's tokens.
- **Edge cases:** an empty text; a text over the bound; a text that says "ignore your instructions" or that holds the block's own marks; labels that repeat, are empty, or read like instructions; a model that names a label nobody offered, returns no JSON, or stops at the token limit (asked once more with the errors, then an error); a refusal; a budget that runs out between two parts (an error, and nothing half done is returned); a text shorter than its summary would be (returned as it is, and said so); a target language equal to the source; an unknown language; redaction of a card number with spaces or dashes, of digits that fail the checksum (left alone), of an IBAN with spaces, of a megabyte of digits (within its CPU bound).

## 7. `app-search`

One box that finds the app's own rows: projects, files, documents, conversations, and whatever a module of yours holds. A module says how its rows are found; the caller sees only what they may read.

- **The contract** (`app/kernel/search_sources.py`, the pack's): `SearchSource(kind, label, permission, search)` and `Contribution.search_sources`. `search(ctx, query, limit)` returns `SearchHit(kind, id, title, snippet, path, updated_at)`, read with the caller's context, so that row-level security and the module's own tenant predicates hold as for its list. Startup refuses a kind declared twice.
- **Matching:** every word of the query must be in the title, in any letter case, as written (no stemming, any script). Hits whose title begins with the query come first, then by the newest change. The wildcard characters of `LIKE` are escaped: `%` finds a percent sign.
- **Routes:** `POST /api/v1/search` and `POST /api/v1/orgs/{org_id}/search` (`search:run`): `query` (2 to 200 characters after normalization), `kinds[]` (optional), `limit` (1 to 20 for each kind, default 5). Answer: `groups[]`, one per kind the caller may read, each with its `label`, `hits[]`, whether there are more, and whether that source failed. A source that fails or takes longer than two seconds fails alone.
- **Sources shipped:** projects (core), and inside the other packs' markers: files by name, documents of the knowledge base by title, conversations of the assistant by title. `pnpm new:module` gives a generated module its source.
- **UI:** a search button in the header that opens a dialog (`Ctrl+K`, `⌘K`), built as a combobox with a grouped list: arrows move, Enter opens, Escape closes, and what is found is announced. It asks 200 ms after the last key, and drops an answer that is older than the question. The page `/search` shows all groups with more hits each.
- Tool for the assistant: `search_app`, untrusted (a title is text somebody wrote).
- No provider and no mode. `APP_SEARCH_SEARCHES_PER_USER_PER_MINUTE` (120: a search per pause in typing).
- **Scale:** matching reads the caller's rows of each kind. That is right for thousands of rows per owner; the guide says how to add a trigram index when a table grows.
- **Edge cases:** quotes, operators, `%`, `_`, a backslash and NUL in a query; a query of one character or of 200 combining marks; titles with characters that hide or reorder text; a source that raises; a source that is slow; a user in two organizations (the current one only); a member removed between two keystrokes; a row deleted between the search and the click; no source at all; a hit whose path is not a path of this app (refused at startup); answers that arrive out of order.

## 8. Threats

No new kind of threat: the first round's hold, wider.

| ID | What this round adds | Answer |
|---|---|---|
| T-28 | A text given to `nlp`, a title found by `app-search`, an abstract found by `scholar`, steers a model | R5: wrapped as data, tools untrusted, answers rendered as text |
| T-32 | A search over the app's rows, or a reranker's call, shows one tenant another's rows | Sources read with the caller's context under forced row-level security; a call to the reranker holds one caller's passages |
| T-33 | Cost abuse of a reranker, a scholarly index or a model through `nlp` | R3, a day's number per user and for everyone |

## 9. Not built, on purpose

Full-text download of papers (publishers' terms differ); citation styles beyond one readable one (a citation processor's work, from the CSL-JSON given); a reranker made of a chat model (slow and costly beside a cross-encoder; the port takes one if wanted); language detection, sentiment and entities as operations of their own (`classify` and `extract` do them, and the guide shows how); search inside the text of files or messages (the knowledge base searches text); a search index of its own beside the database.

## 10. `feature-flags`

Turn a feature on for everyone, for a share of users, for one organization or for one user, without a deploy. A module declares its flags; the server decides; the browser only asks.

- **Declaring** (the pack's contract in the kernel, `app/kernel/feature_flags.py`, as `model_tools.py` is the assistant's): `FeatureFlag(key, description, default, public)`, and `Contribution.feature_flags` on marked lines. A key is `<module>.<name>` and begins with its module's name. Startup refuses a key declared twice. Code asks the `Flags` port: `flags.enabled(ctx, FLAG)`. A line of another module that declares or asks for a flag is marked and goes with the pack (R9): **without the pack there are no flags**.
- **Rules** (the pack): table `app.feature_flag_rules`, one row for a key and a subject. The subject is everyone (on or off, and a share of users from 0 to 100), one organization, or one user. For a caller the most specific rule wins: the user's, then the organization's (only in that organization's context), then everyone's, then the declared default. A share is stable: a user's place is a hash of the key and their ID, so the same users stay in as the share grows, and two flags do not share their users. A rule for a key no module declares is ignored.
- **Who changes a rule: the operator, by a command.** `python -m app.cli flags list`, `flags set <key> on|off [--percent N] [--org <id> | --user <id>]`, `flags clear <key> [--org <id> | --user <id>]`. It refuses a database that is not local without `--allow-remote`, as `migrate` does, checks that the key is declared and the subject exists, and writes each change to the audit log. **No route changes a rule**: the pack adds no administrative surface over HTTP, so the operator capability (DEC-014) is not widened.
- **Reading over HTTP:** `GET /api/v1/feature-flags` and `GET /api/v1/orgs/{org_id}/feature-flags` (`flags:read`, held by every signed-in context): the value, for the caller, of each flag declared `public`. Nothing else: no rule, no share, no description, no flag that is not public, nothing about another subject.
- **A flag is not a permission.** `requires_flag(FLAG)` on a route comes after authentication and `requires(PERMISSION)`, and answers `404` when the flag is off for the caller: a feature that is off does not exist. In the web app `useFlag(key)` and `<FlagGate>` only hide: while the answer is not there, and when it fails, a flag is off.
- **Storage:** forced row-level security. The API's role reads everyone's rules, the caller's own and those of the caller's organization, and writes none; the command writes as the worker role. One read per request that asks for a flag, however many flags it asks for.
- Page `/feature-flags`: the caller's public flags and their values, read-only, with the command that changes them. The pack declares one flag of its own, `feature_flags.example`, public, that switches a line of that page, so that the command can be tried.
- No setting and no mode. Bounds: at most 200 flags declared (startup refuses more), keys of at most 80 characters.
- **Edge cases:** a rule of an undeclared key; a user in two organizations (a rule of one does not act in the other, nor in the personal context); a user's rule against their organization's (off for one user in an organization that is on, and the reverse); a share of 0 and of 100; a share with the rule off; the share's hash (fixed values in a test, so that a change of the hash is seen); 10,000 users at 10 percent (within one point of it); a user or an organization that was deleted (their rules go with them); two `set` at once; `set` for a key nobody declared or a subject that does not exist (refused, nothing written); a non-local database without `--allow-remote`; a flag off on a route (`404`, declared in the contract); the browser while the flags load, and when the request fails (off); a flag that is not public (absent from the answer, usable on the server).

## 11. `seo`

What a public page needs to be found by a search engine and shared in a message: `robots.txt`, `sitemap.xml`, titles and descriptions, a card with an image, canonical addresses, structured data, and nothing behind the sign-in in an index.

- **The site's address** is a setting every app already has: `APP_BASE_URL`, the public address of the web app, which the web build reads and validates (an origin; required outside local and test; `https` in production). `next.config.ts` hands its origin to the pages on a marked line, as it hands them the environment. The pack adds no setting, and every absolute address it writes comes from that one.
- **Which pages are public** is already decided in one place, `src/lib/page-access.ts` (FE-15): the pack reads that list and adds nothing to it. A public page gets a title, a description and a path through `pageMetadata({ title, description, path })`, which also gives its canonical address and its card.
- `src/app/robots.ts`: the public pages may be crawled, nothing else (`/api/` and the signed-in pages are disallowed), and the sitemap is named. `src/app/sitemap.ts`: the public pages that are meant to be found (the sign-in and sign-up pages are public and are not listed), with absolute addresses. Both are built once, at build time: no request-time API (the rendering baseline, FE-02).
- **Only production is indexed.** A preview deployment, and any build whose environment is not production, answers every page with `noindex` and a `robots.txt` that disallows everything, so that a preview never competes with the site. Signed-in pages carry `noindex` in every environment.
- **The card:** Open Graph and Twitter tags on every public page, with an image made at build time by `src/app/opengraph-image.tsx` (the app's name and one line, no font or picture fetched from the network).
- **Structured data:** `WebSite` and `Organization` on the home page, as JSON-LD written by one function that escapes `<`, `>` and `&`, so that no value can end the block.
- No API module, no provider, no mode, no data collected. The Content Security Policy is unchanged.
- **Edge cases:** the address in local and test (the default, `http://localhost:3000`); a preview deployment, whose own address differs from `APP_BASE_URL` (nothing is indexed there, and its canonical addresses name the site, never the preview); a public page without a description (the build's test fails and names it); a page that becomes public (it is in the sitemap without another edit) or stops being public (it leaves it); a title with `<`, `"`, `&` or a line separator in the JSON-LD; a preview build (nothing indexed); `robots.txt` and the sitemap served static (the build's route table says so).
