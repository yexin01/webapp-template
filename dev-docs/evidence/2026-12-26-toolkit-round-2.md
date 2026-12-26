# Evidence: Toolkit Features, Round 2 (2026-12-26)

| Field | Value |
|---|---|
| Scope | The round the owner asked for on 2026-12-24 (DEC-018, [ADR-0010](../adr/0010-toolkit-round-2.md)): the packs `scholar`, `rerank`, `nlp`, `app-search`, `feature-flags`, `seo`, `first-steps`, `import-export`, `api-keys` and `ocr`; MCP resources and prompts; EPUB, OpenDocument, RTF and email in `files`; and a consolidation of code the round had written more than once |
| Method | Each part was built on a branch of its own by an agent and reviewed by an agent that had not written it, and the findings were dealt with before the branch was merged. An automated security review of the commits ran beside them. The branch already held `main` at `1004dc5f` (December's dependency updates and the effort setting) at the first run below; `main`'s two later commits of 2026-12-26 (a repair of two outbox tests and a note) were merged in between the runs, so each result names the commit whose files it ran on |
| Environment | macOS 26.6.2 (Apple M5, 10 CPUs, 16 GB, shared with other sessions of agents), Node 25.8.2 (CI runs 24), pnpm 10.34.9, uv 0.11.1, Python 3.12.13, Docker 29.8.0, PostgreSQL 17.12 with pgvector 0.8.7 from `pnpm db:up` at `127.0.0.1:54329` |
| Integration mode | `mocked` (stubs shaped from each provider's published reference, and test doubles) and `local` (commands on this machine against local services). **Nothing is `sandbox` or `live`: no provider was called** |
| Remote actions | None while the checks ran. Afterwards, on the owner's word, `main` was pushed with this round in it ([After the push](#after-the-push)). Nothing was deployed or published. Reads only: package and container registries, their advisory services, and providers' public documentation |

## Labels

- `mocked`: a test double or a stub stands in for the provider. It proves behavior against our model of the provider, never connectivity.
- `local`: a command run on one machine against local services. It is not `sandbox`.
- `NOT RUN`: a test or command exists and was not run. `NOT VERIFIED`: no sufficient evidence exists. Neither is PASS.

## Results

Three commits are named below:

- `34ab430b`: the last fix of the round (the page count of a TIFF);
- `9f4a0bb8`: the same, with the sample API keys in three test files renamed;
- `5bc08f7c`: the same, with `main`'s two later commits merged in.

The branch's history was rewritten after the runs and before it entered `main`: co-author lines left the commit messages, and two local paths left the plan. The identifiers here are the rewritten ones. Their files differ from the files the runs used in those two paths only.

### The complete template

| Check | Result | Files of |
|---|---|---|
| `pnpm verify`: `api-lint`, `api-format`, `api-types`, `api-tests` | PASS: 17410 tests passed, 11 skipped (9 of the Stripe sandbox suite, 2 that only Linux can run) | `5bc08f7c` |
| `pnpm verify`: `api-imports`, `api-migrations`, `api-audit` | PASS | `9f4a0bb8` |
| `pnpm verify`: `web-format`, `web-lint`, `web-types`, `web-tests` | PASS: 3898 tests | `9f4a0bb8` |
| `pnpm verify`: `packs`, `contracts`, `contracts-compat`, `factory-tests` | PASS: 608 factory tests; against `b707dea9` the contract has no breaking change (58 notices) | `9f4a0bb8` |
| `pnpm verify`: `scripts-tests`, `init-template`, `placeholders`, `links`, `build` | PASS: 699 script tests | `9f4a0bb8` |
| `pnpm verify`: `new-module` | PASS on the second run. The first failed when the daily cleanup of temporary files on macOS deleted package metadata from the temporary copy's environment | `9f4a0bb8` |
| `pnpm verify`: `e2e` (account-free) | PASS: 94 passed, 16 skipped | `9f4a0bb8` |
| `pnpm verify`: `audit-self-test`, `web-audit`, `licenses-self-test`, `licenses`, `secrets-self-test` | PASS | `9f4a0bb8` |
| `pnpm verify`: `secrets` | SKIPPED: gitleaks is not installed. gitleaks 8.30.1 in a container without network found nothing in the branch's commits or in its files | `5bc08f7c` |
| `pnpm test:recipe` | PASS | `5bc08f7c` |
| `pnpm test:supabase` | PASS: 3442 passed, 10 skipped, on `supabase/postgres:17.6.1.106` | `9f4a0bb8` |
| `pnpm test:vercel-build` | PASS: 15 checks of the packaged output, on this machine; nothing was deployed | `9f4a0bb8` |
| `pnpm check:links`, `pnpm check:packs`, `pnpm test:scripts`, and the tests of the feature guides and of `.env.example` | PASS | the commit that adds this record |

The first full `pnpm verify` ran on `34ab430b` and stopped at `init-template`, which found the template's name in the sample API keys; the steps before it passed, the 17410 API tests among them. `9f4a0bb8` is the fix.

### The selections

| Selections | What ran | Result | Files of |
|---|---|---|---|
| `core`, `no-llm`, `no-files`, `no-rag`, `no-mcp`, `no-notifications`, `no-outgoing-webhooks`, `no-stripe` | `pnpm test:compose --selection <name> --e2e --install`: every gate | PASS | `5bc08f7c` |
| `no-rerank`, `no-scholar`, `no-app-search`, `no-nlp`, `no-seo`, `no-feature-flags`, `no-first-steps`, `no-import-export`, `no-api-keys`, `no-ocr`, `readme-example` | the quick removal check | PASS | `5bc08f7c` |
| `no-sentry`, `no-posthog`, `no-resend`, `no-scrape`, `no-websearch`, `no-assistant` | the quick removal check | PASS | `9f4a0bb8` |

The quick removal check is a script used during the round, not a command of the repository. It makes the trimmed copy that `pnpm test:compose` makes, then runs the lint, format, type, import boundary, link and footprint checks and the tests that span modules, never the whole suites.

Besides the cleanup of temporary files above, one more event lost runs: Docker's virtual machine was killed at 05:04 on a loaded machine, and after that every test that needs the database failed on a connection timeout. The runs it spoiled were made again, on `5bc08f7c`.

## What the reviews found, and what was done

Each finding was fixed with a test that failed on the code as it was, written down as a limit, or ruled to need no change, and the branch was merged only then. Counts are of the review of each branch.

- **`scholar`** (5: 1 high, 3 medium, 1 low): for Crossref, asking for the newest or most cited replaced its relevance order, so a query on anything could surface the most cited works of all; the lookup route read a DOI's escapes twice; the assistant was told a paper was not retracted where the index did not say; withdrawn and removed works were not marked; a search that OpenAlex might bill was sent again after an ambiguous failure.
- **`rerank`** (8, two blocking, and one by the orchestrator): a call to `http://localhost` went through the environment's proxy; connecting had no bound of its own, and the deadline was described as hard when it is not; smaller points on logging, address rules and a query that shows nothing. The knowledge base asked the reranker's mock, and so reordered results, in an app that had set none up.
- **`app-search`** (6: 2 high, 2 medium, 2 low): on a touch screen a tap beside the search box closed it and pressed what was underneath; with the assistant removed, lint failed; Safari's composition-cancelling Escape closed the box and dropped what was typed; a Korean query waited for another key.
- **`nlp`** (14: 1 critical, 3 high, 5 medium, 5 low), then two more rounds: an automated security review of the fixes found six ways the redaction could still leave personal data in clear, and a generated test found three more. All were fixed; what a pattern cannot find is listed in [the guide](../../docs/features/nlp.md#what-it-does-not-do).
- **`feature-flags`** (7: 3 medium, 4 low): the guide's route example failed three of the repository's own gates, and its recipe for a job or a handler never applied an organization's rule.
- **`seo`** (7: 2 medium, 5 low): on a Vercel preview the 404 page's card named the preview's own address; the guide said an unset `APP_ENV` is not indexed, while a Vercel Production deployment then is.
- **`first-steps`** (5: 2 medium, 3 low): a step's check refused with any other 403, such as an entitlement refusal of billing, failed the whole list; the features index's copy command skipped every file whose line carried a pack marker (older than this pack).
- **`import-export`** (7: 1 high, 2 medium, 4 low): the input gate stripped the CSV text before it was read, so rows were renumbered and a tab-separated file with an empty first header cell was read wrong without an error; an exported file could be refused when imported again.
- **MCP resources and prompts** (5: 2 medium, 3 low): a prompt's own text was not held to 64 KiB, and the data inventory did not list the AI agents that now receive the texts of documents and files.
- **More formats in `files`** (13: 7 medium, 6 low): a signed S/MIME message's body was not read though the guide said so; two tests could not fail; on older 3.12 releases an 855-byte EPUB took 9 s to read.
- **Consolidation** (a review of duplication, then 2 low on the branch): while writing shared code it fixed four faults: a provider call over plain `http` to this machine went through the environment's proxy (language models, file storage, and the identity provider's Backend API with its secret key), a refusal that was one bare string was logged as an error code, and text of which nothing can be seen was sent to paid providers.
- **`api-keys`** (7: 2 medium, 5 low), after three findings of the automated security review: a key of a banned user kept working; a `user.updated` report racing a read of the identity provider could store the older answer as fresh; and that ordering then relied on the clocks of different instances (now a counter in the database). The review found that a slow read of a key's owner could take every provider read slot and make sessions answer `503`, and that barring a locked user, which Clerk documents does not end their sessions, would let anyone who knows a sign-in identifier stop a user's keys; a lock now bars no key, which is for the owner to confirm (ADR-0010 question 13).
- **`ocr`** (2 low): the footprint check hid a leftover of the language models' provider of the same name, and two requirements said something the code does not do. Merging it turned up a test that failed in the hour before midnight UTC, and after the merge the orchestrator found that of a TIFF of several pages only the first was read, with nothing on the file saying so: the part's label now says how many pages there are (a test failed on the code as it was; this one fix had no separate reviewer).

Redaction works by form and checksum. It is not a guarantee: names, streets, dates of birth and numbers written in words are never found, and the limits in the guide are real ones.

## After the push

On 2026-12-26 the owner asked for everything to go into `main` on GitHub, this round included. `main` went from `1004dc5f` to `0c59c79b`: the files of `5bc08f7c`, this record, and a longer time limit for CI's API job.

| Check on `0c59c79b`, on GitHub's runners (Ubuntu 24.04, x86-64), providers `mocked` | Result |
|---|---|
| [CI](https://github.com/yexin01/webapp-template/actions/runs/51959094884), 26 minutes | **30 of 30 jobs passed**: all 25 selections with every gate, the 17 that had only the quick removal check here among them |
| [CodeQL](https://github.com/yexin01/webapp-template/actions/runs/51959094828) | Passed. Its alerts need a sign-in and were not read |

The API job took 13 of its 40 minutes, the web job 26 of 45, and the selections between 5 and 22 of 60.

## Not run, and not verified

- **No provider was called**: no scholarly index, reranker, language model, OCR service, identity provider or storage service. Each adapter is proven against stubs shaped from the provider's reference; what the documentation left unclear is listed in [`docs/limitations.md`](../../docs/limitations.md) as never observed.
- `pnpm test:compose` in full for the 17 selections that had the quick removal check: NOT RUN on this machine. CI ran them after the push.
- `pnpm verify` as one run on the files of `5bc08f7c`: NOT RUN. Between `9f4a0bb8` and `5bc08f7c` only two API test files and two documents changed, and the API tests ran again.
- The signed-in pages in a real browser (they need a Clerk development instance): NOT RUN. Safari, Firefox, a phone and a screen reader: NOT RUN.
- A load test: NOT RUN.
- A deployment: NOT RUN.
