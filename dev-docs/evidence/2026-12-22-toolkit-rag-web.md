# Evidence: the page `/knowledge` and the documents of the `rag` pack (2026-12-22)

Scope: the web feature `knowledge`, the guide `docs/features/rag.md` and the pack's lines in the shared documents, on branch `toolkit-rag-web`, first made from `2ea8bb1`, and after the fix round with `toolkit` merged up to `5585c6e` and its lint fix `295f7c9`. The API's own results are not repeated here. Every result is `mocked` or `local`: no model provider was asked. One machine (macOS, Apple M5), PostgreSQL 17 in Docker.

## Runs

| What | Result |
|---|---|
| `vitest run src/features/knowledge src/lib/api/use-processing-refresh.test.tsx`: the page, the reading of an answer into paragraphs, the asking again (`mocked`: the API client is replaced), at the end of the fix round (95 tests after the first round) | 121 tests passed |
| The lane's checks `rag knowledge files` on `6ed4c79`, at the end of the fix round | All steps passed: `ruff`, `lint-imports`, `mypy`, the migration lint, 1,451 API tests (the lane's files), `prettier`, `eslint`, `tsc`, 1,688 web tests, `check:packs`, the pack tests, the links, the contract |
| The lane's checks on `640594a`, before `toolkit` had the files pack | **Failed** in two steps, both from the older copy of that pack which came with the API's branch: `mypy` (23 errors in `app/modules/files`) and two API tests that lacked its job and its mode (1,043 passed). The merge of `toolkit` at `87da965` replaced the copy |
| The lane's checks on `03a39d3`, after that merge | **Failed** in `api-tests` alone, 27 tests; every other step passed. 26 are the pack's ingestion and search tests: their fake embedder does not say `max_batch_texts` and `max_batch_characters`, which the newer `llm` port asks of an adapter. One was the order of the job list, put right in the next commit |
| `test_rag_*.py` and `test_composition_contributions.py`, with those two attributes given to the fake by a plugin for this run only | 328 tests passed. The fake itself is not changed here: the API's branch owns it |
| The lane's checks `knowledge files rag` on `52758a6`, at the end of the second fix round (`mocked`, `local`) | All steps passed: 1,475 API tests, 1,696 web tests, and the lint, format, type, migration, footprint, link and contract steps |
| The fix round: the regions of `scrape` removed from `add-document.tsx` and `knowledge-panel.test.tsx`, and those of `rag`, of `rag` with `files`, and of `llm` with `rag` and `assistant` from the accessibility states, then `prettier` | No difference of the knowledge base's making. With `llm`, `rag` and `assistant` removed, one double blank line stays before the `websearch` region, on `toolkit` too |
| The files with marked regions of the web feature, the API client, its tests and the accessibility states, the regions of `rag`, of `files` with `rag`, of `llm`, `rag` and `assistant`, or of `scrape` removed from copies, then `prettier`; the API's composition files the same way, then `ruff` | No difference of the knowledge base's making. With `files` or with `scrape` removed, `client.test.ts` keeps one double blank line beside that pack's own region, which `pnpm format` in `init-template` removes |

## One look in a real browser (`local`, mocked integrations)

The first round, with the older `llm` pack.

The real API with mock integrations and a database of its own, `next dev` on a scratch copy of this repository where a stand-in replaced Clerk (no account, no sign-in), and headless Chromium:

- The empty page. A text added: the notice, the state asked again until **Ready: 1 passage**.
- A question with a number in brackets in it, which the mock model repeats: the number became a button, markup in the answer showed as characters, the sources were listed, and Tab with Enter opened the passage and moved the focus to it.
- Delete: it asks first (the headless browser accepts the dialog by itself), then the empty state. The answer already on screen stayed, with its source.
- **Search only**: one passage found and shown.
- At 375 px wide nothing scrolls sideways. No errors in the console.

The look found one fault, the notice after adding went on saying "It is being processed." once the document was ready; it was reworded, its test changed with it, and the second look showed the new words.

## The recipe for another vector size (`local`)

Run again in the fix round, with the `llm` pack that follows `EMBEDDING_DIMENSIONS`, on a scratch copy of this repository with the constant at 1,536 and the guide's migration added.

- First run of the tests of the models and of the knowledge base on that copy: 2 tests failed and 22 did not start, each on a test's own vector of 1,024 numbers (`test_rag_search.py`, `test_rag_rls.py`). Those vectors now take their size from the constant.
- After that: 1,173 tests passed (the model and knowledge tests, `test_env_example.py`, the migration tests, `test_rls.py`, `test_policy_plans.py`), and `squawk` found no issue in the 21 migrations, the recipe's included. The whole suite was not run at 1,536.
- As a deployment, on a database of its own: two documents made at 1,024; the recipe's migration; a search answered no passage and `waiting_for_reindex: 2`; `reindex-knowledge` reported `{"reindexed": 2, "failed": 0}`; `drain-outbox` processed 2; the vectors had 1,536 numbers and a search found both; `reindex-knowledge` again reported `{"reindexed": 0, "failed": 0}`.

An HNSW index over more than 2,000 dimensions of `vector` was refused, and one over `halfvec` was built (first round); the application was not run with `halfvec`. The recipe for another store was **not run**.

## The fix round: the page against the API again (`local`, mocked integrations)

The same set-up as above, after the fix round's last change of the page, in headless Chromium:

- A text added, ready; a question answered by the mock model with its `[1]`, the source listed.
- Each of the three kinds of document chosen in turn: one form was visible at a time, and what had been typed in the text's form was still there.
- The API composed with an embedding model and no chat model: the page offered the search alone, said what to set, and a search found the passage.
- `/files`, whose page uses the same hook now: two files uploaded to the mock store, both ready, one request for each and the sentence "2 files are ready." (A first try from `127.0.0.1` was blocked by the content security policy, since the mock store's address is `localhost`: the set-up's doing.)
- No errors in the console in the runs that worked.

## Not run

- Any call to a model or embedding provider, so how good the search and the answers are with a real model has never been observed.
- The page used by a person signed in through Clerk.
- A screen reader. The page is checked by `axe` in jsdom and by role and name in its tests.
- `pnpm verify`, the whole API and web suites, `pnpm test:compose` and the browser tests: the controller runs them on `toolkit`.
