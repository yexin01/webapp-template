# Evidence: the assistant's page and documents (2026-12-22)

Scope: the page `/assistant`, the streaming call of the web app's API client and the documents of the pack `assistant` (AST-01 to AST-09; the API of the pack is the work of its own lane), on branch `toolkit-assistant-web`, made from `a003f70`, with `toolkit` merged up to `c021af7`. Every result here is `mocked` or `local`: **no model provider was called** (`NOT RUN`). One machine (macOS, loaded by parallel work), PostgreSQL 17 in Docker.

## The answer arrives in pieces through both servers (`local`)

How it was measured:

- The API ran under uvicorn with `LLM_MODE=mock`, against a database of this lane, from a script that makes the mock's model wait 0.4 s before each piece of its answer. The token was signed with a key pair made for the run (`CLERK_JWT_KEY` held the public half); no Clerk instance was contacted.
- The web app ran as `next dev`, then as `next build` and `next start`, both on `127.0.0.1` with `API_ORIGIN` pointing at the API.
- A Python client sent one message to `POST /api/v1/assistant/conversations/{id}/messages` through the web app's port, read the response as it came, and printed the time of each read, once without `Accept-Encoding` and once with `gzip, deflate, br`.

| Path | `started` | Pieces of text | `completed` |
|---|---|---|---|
| To the API directly | 0.24 s | 16, about 0.4 s apart | 6.75 s |
| Through `next dev`'s rewrite | 0.03 s | from 0.03 s to 6.13 s, about 0.4 s apart | 6.54 s |
| Through `next start` | 0.13 s | from 0.13 s to 6.21 s, about 0.4 s apart | 6.64 s |

No response carried a `Content-Encoding`, also when gzip was asked for, while `next start` did compress a static file in the same run. With the model made silent for 35 s before its first piece, through `next start`: `started` at 0.17 s, a comment (`: ping`) at 15.18 s and 30.17 s, then the pieces from 35.18 s.

Not measured: a browser reading the stream, a proxy in front of the web app, and Vercel.

## The page, looked at in a browser

The states of the page (an exchange with a tool, a list, code, a long hidden address and a failed answer; a running answer; no conversation; no model) were rendered with the component tests' tools and written out as HTML, with `globals.css` and the pack's CSS module, and looked at in the gstack browser at 1280 and 375 pixels. The script was temporary and is not committed. This found "Show earlier messages" touching the first message, fixed in `619a0dd`. The page did not scroll sideways at 375 pixels, and a host of more than 120 characters wrapped and was shown whole. Dark mode was not looked at.

## Runs

The finished tree is `ae37878`; the commit that adds this record changes documents only. `heavy` is the program's queue of two places.

| Command | Result |
|---|---|
| `heavy pnpm verify:quick` at `ae37878` | PASS, 11 of 11 steps in 12m19s. API tests: 5894 passed, 9 skipped (the Stripe sandbox suite). Web tests: 2278 passed. Footprint clean (796 files, 1979 markers). |
| `pnpm contracts:check`, `pnpm check:links`, `node --test scripts/tests/packs.test.mjs` at `ae37878` | Up to date; every link resolves; 73 passed. |
| `pnpm test:compose --selection no-assistant` at `ae37878` | **Stopped before the end** on the controller's instruction, so `NOT RUN` as a whole. Before that it had passed: the removal, the lockfiles, the offline install, the format, the contract (12 operations left, `API_VERSION` raised to 0.3.0), `ruff check` and `ruff format --check`. |
| In that trimmed copy, by hand | `tsc`, `eslint` on the shared web files that lost lines, `prettier --check`, `vitest` on `client.test.ts`, the accessibility states and `src/ui` (385 passed), the documentation links, `mypy`, and `pytest` on the composition and `.env.example` tests (85 passed): all PASS. |

## Not run

- A browser signed in against Clerk: the page was never used in a running app by a signed-in person.
- A model of a provider: how a real model uses the tools is not observed.
- `pnpm verify` and `pnpm test:compose` (the controller runs them on `toolkit`), and the browser tests (`pnpm test:e2e`).
- A screen reader: what is announced is checked in the component tests only.
- A deployment.
