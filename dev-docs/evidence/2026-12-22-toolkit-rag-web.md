# Evidence: the page `/knowledge` and the documents of the `rag` pack (2026-12-22)

Scope: the web feature `knowledge`, the guide `docs/features/rag.md` and the pack's lines in the shared documents, on branch `toolkit-rag-web`, made from `2ea8bb1`, with `toolkit-rag` merged up to `430efc4` and `toolkit` up to `e98d523`. The API's own results are not repeated here. Every result is `mocked` or `local`: no model provider was asked. One machine (macOS, Apple M5), PostgreSQL 17 in Docker.

## Runs

| What | Result |
|---|---|
| `vitest run src/features/knowledge`: the page, the reading of an answer into paragraphs, the asking again (`mocked`: the API client is replaced) | 95 tests passed |
| `ruff check`, `ruff format --check`, `lint-imports`, `prettier --check`, `tsc`, `check:packs`, `node --test scripts/tests/packs.test.mjs`, after the last merge of `toolkit` | All passed |
| `mypy`, after the same merge | **Failed**: 23 errors, all in `app/modules/files`, none in `app/modules/rag`. This branch carries the copy of the files pack that came with the API's branch; `toolkit-files` holds the fix (`822cabe`), which `toolkit` does not have yet |
| The files with marked regions of the web feature and of the API client and accessibility states, the regions of `rag`, of `files` with `rag`, of `llm`, `rag` and `assistant`, or of `scrape` removed from copies, then `prettier`; the API's composition files the same way, then `ruff` | No difference with `rag`, `files`, `llm` or `assistant` removed, nor in the API's files. With `scrape` removed, one double blank line stays in `client.test.ts`, between the lines of other packs, which `pnpm format` in `init-template` removes |

The lane's closing checks run on the commit that adds this record and are quoted in the task's report.

## One look in a real browser (`local`, mocked integrations)

The real API with mock integrations and a database of its own, `next dev` on a scratch copy of this repository where a stand-in replaced Clerk (no account, no sign-in), and headless Chromium:

- The empty page. A text added: the notice, the state asked again until **Ready: 1 passage**.
- A question with a number in brackets in it, which the mock model repeats: the number became a button, markup in the answer showed as characters, the sources were listed, and Tab with Enter opened the passage and moved the focus to it.
- Delete: it asks first (the headless browser accepts the dialog by itself), then the empty state. The answer already on screen stayed, with its source.
- **Search only**: one passage found and shown.
- At 375 px wide nothing scrolls sideways. No errors in the console.

The look found one fault, the notice after adding went on saying "It is being processed." once the document was ready; it was reworded, its test changed with it, and the second look showed the new words.

## The recipe for another vector size (`local`)

Run on a scratch copy of this repository with two documents and the column changed to 1,536 dimensions: both documents waited for reindex, `reindex-knowledge` reported `{"reindexed": 2}`, `drain-outbox` processed both and a search found them. An HNSW index over more than 2,000 dimensions of `vector` was refused, and one over `halfvec` was built. The recipe for another store was **not run**.

## Not run

- Any call to a model or embedding provider, so how good the search and the answers are with a real model has never been observed. Outside `LLM_MODE=mock` this branch has no embedding settings: the `llm` pack's lane brings them.
- The page used by a person signed in through Clerk.
- A screen reader. The page is checked by `axe` in jsdom and by role and name in its tests.
- `pnpm verify`, the whole API and web suites, `pnpm test:compose` and the browser tests: the controller runs them on `toolkit`.
