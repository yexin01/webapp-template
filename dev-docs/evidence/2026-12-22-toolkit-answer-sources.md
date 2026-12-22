# Evidence: an answer shows which documents it came from (2026-12-22)

Scope: AST-10 (the field `documents` of a model's tool, of the event `tool_finished` and of a stored tool part; the page `/assistant`) and `apps/api/tests/integration/test_chat_with_documents.py`, on branch `toolkit-sources`, with `toolkit` merged up to `4abd3d0`. Every result here is `mocked` or `local`: **no model provider was called** (`NOT RUN`). One machine (macOS, loaded by parallel work), PostgreSQL 17 in Docker.

## Seen to fail before the change (`mocked`)

| What | Before | After |
|---|---|---|
| The assistant's gate, the tool contract, the history | 17 failed, 97 passed | 114 passed |
| The assistant's API tests | 3 failed, 84 passed | 87 passed |
| The tool tests of `rag` and `files` | 3 failed, 22 passed | 25 passed |
| `test_chat_with_documents.py`, against the unchanged application | 5 failed | 5 passed |
| Web: the answer's state and the panel | 7 failed, 256 passed | 263 passed |
| Web: the direction of the opened list | 1 failed, 7 passed | passed |

With the titles written to a log line on purpose, three log tests failed; the line was then removed.

## The page, looked at in a browser (`mocked`)

Headless Chromium on a Vite build of the real `AssistantPanel` with a stand-in API and stubs for Clerk and Next, at 1280 and 320 pixels, light and dark, with three long titles (one in Hebrew) and an answer with seven. The line is visible with the tool's part closed, nothing scrolls sideways, the Hebrew title reads right to left, and no console error. At 320 pixels three long titles take about eleven rows. The harness is temporary and not committed.

## Runs

The finished tree is `f253a63`; the commit that adds this record changes documents only. `heavy` and `light` are the program's queues of two places each.

| Command | Result |
|---|---|
| `light lane-check assistant rag files`, started at `25acf58` | PASS, 13 of 13 steps. API tests: 2149 passed. Web tests: 1845 passed. Footprint clean (1061 files, 2949 markers). The last change to the page (`f253a63`) was committed while the API tests ran, so the web, footprint, link and contract steps ran on it. |
| `pytest` on `test_feature_guides.py`, `test_chat_with_documents.py` and `test_model_tools.py` at `25acf58` | 107 passed. |
| The assistant's web tests, `prettier`, `tsc` and `eslint` on its folder, after the last change to the page | 232 passed; all clean. |
| `pnpm contracts:compat` | PASS: no breaking change, `info.version` 0.2.0. |
| `heavy node compose-static.mjs <tree> <logs> no-rag no-files no-assistant` at `f253a63` (a script of the program, not committed: `pnpm test:compose`'s removal and its gates that run no whole suite, with the API tests of the seams) | PASS for all three selections. |

## Not run

- A model of a provider: what a real model says of these documents is not observed.
- `pnpm verify`, the whole test suites and `pnpm test:compose`, and the browser tests (`pnpm test:e2e`).
- The page in the Next application with a signed-in person, and a screen reader.
- A deployment.
