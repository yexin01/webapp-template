# Evidence: the page `/knowledge` and the documents of the `rag` pack (2026-12-22)

Scope: the web feature `knowledge`, the guide `docs/features/rag.md` and the pack's lines in the shared documents, on branch `toolkit-rag-web`, made from `2ea8bb1`, with `toolkit-rag` merged up to `430efc4` and `toolkit` up to `87da965`. The API's own results are not repeated here. Every result is `mocked` or `local`: no model provider was asked. One machine (macOS, Apple M5), PostgreSQL 17 in Docker.

## Runs

| What | Result |
|---|---|
| `vitest run src/features/knowledge`: the page, the reading of an answer into paragraphs, the asking again (`mocked`: the API client is replaced) | 95 tests passed |
| `ruff check`, `ruff format --check`, `lint-imports`, `mypy`, `prettier --check`, `tsc`, `check:packs`, `node --test scripts/tests/packs.test.mjs`, after the last merge of `toolkit` | All passed |
| The lane's checks on `640594a`, before `toolkit` had the files pack | **Failed** in two steps, both from the older copy of that pack which came with the API's branch: `mypy` (23 errors in `app/modules/files`) and two API tests that lacked its job and its mode (1,043 passed). The merge of `toolkit` at `87da965` replaced the copy |
| The lane's checks on `03a39d3`, after that merge | **Failed** in `api-tests` alone, 27 tests; every other step passed. 26 are the pack's ingestion and search tests: their fake embedder does not say `max_batch_texts` and `max_batch_characters`, which the newer `llm` port asks of an adapter. One was the order of the job list, put right in the next commit |
| `test_rag_*.py` and `test_composition_contributions.py`, with those two attributes given to the fake by a plugin for this run only | 328 tests passed. The fake itself is not changed here: the API's branch owns it |
| The files with marked regions of the web feature, the API client, its tests and the accessibility states, the regions of `rag`, of `files` with `rag`, of `llm`, `rag` and `assistant`, or of `scrape` removed from copies, then `prettier`; the API's composition files the same way, then `ruff` | No difference of the knowledge base's making. With `files` or with `scrape` removed, `client.test.ts` keeps one double blank line beside that pack's own region, which `pnpm format` in `init-template` removes |

## One look in a real browser (`local`, mocked integrations)

Before the last merge of `toolkit`, so with the older `llm` pack.

The real API with mock integrations and a database of its own, `next dev` on a scratch copy of this repository where a stand-in replaced Clerk (no account, no sign-in), and headless Chromium:

- The empty page. A text added: the notice, the state asked again until **Ready: 1 passage**.
- A question with a number in brackets in it, which the mock model repeats: the number became a button, markup in the answer showed as characters, the sources were listed, and Tab with Enter opened the passage and moved the focus to it.
- Delete: it asks first (the headless browser accepts the dialog by itself), then the empty state. The answer already on screen stayed, with its source.
- **Search only**: one passage found and shown.
- At 375 px wide nothing scrolls sideways. No errors in the console.

The look found one fault, the notice after adding went on saying "It is being processed." once the document was ready; it was reworded, its test changed with it, and the second look showed the new words.

## The recipe for another vector size (`local`)

Run on a scratch copy of this repository, before the last merge of `toolkit` brought the newer `llm` pack, with two documents and the column changed to 1,536 dimensions: both documents waited for reindex, `reindex-knowledge` reported `{"reindexed": 2}`, `drain-outbox` processed both and a search found them. An HNSW index over more than 2,000 dimensions of `vector` was refused, and one over `halfvec` was built. The recipe for another store was **not run**.

## Not run

- Any call to a model or embedding provider, so how good the search and the answers are with a real model has never been observed.
- The page used by a person signed in through Clerk.
- A screen reader. The page is checked by `axe` in jsdom and by role and name in its tests.
- `pnpm verify`, the whole API and web suites, `pnpm test:compose` and the browser tests: the controller runs them on `toolkit`.
