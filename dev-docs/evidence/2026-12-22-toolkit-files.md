# Evidence: the files pack's page (2026-12-22)

Scope: the page `/files`, the feature `apps/web/src/features/files`, `NEXT_PUBLIC_FILES_ORIGIN` and the pack's documents (FILE-02, FILE-07, FILE-09), on branch `toolkit-files-web`, made from `47cd2ab`, with `toolkit-files` merged up to `8ad2c51` and `toolkit` up to `a6e3bbc`. Everything ran on one machine against local services (`local`); the S3 adapter is `mocked`. **No store and no provider was called.**

## Runs

The finished tree is `2356588`; the commit that adds this record changes documents only.

| Command | Result |
|---|---|
| `node --test scripts/tests/packs.test.mjs scripts/tests/check-packs.test.mjs` at `2356588` | 143 passed, 0 failed |
| `pnpm check:packs`, `pnpm contracts:check`, `pnpm check:links` at `2356588` | Footprint clean (835 files, 2138 markers); the contract up to date; every link resolves |
| `tsc --noEmit`, `prettier --check` (web), `ruff check` and `ruff format --check` (API) at `2356588` | All pass |
| `vitest run src/features/files src/a11y-states.test.tsx src/next-config.test.ts src/lib/env.server.test.ts`, before the merges of `8ad2c51` and `toolkit` | 361 passed |

The lane's last checks (`light ~/Developer/wt/toolkit-shared/lane-check files`) run on the commit that adds this record, so their output is not in it. A `pnpm verify:quick` started at `2356588` was stopped before it ended: it gives no result.

## The page in a browser

In the gstack browser, against the API and the web app on loopback ports with `FILES_MODE=mock` and a database of the lane, at `3dc3214` with the two fixes that the check led to (`a69c522`, `b58d16e`). There is no Clerk instance here: in a throwaway copy of the tree a stand-in replaced `@clerk/nextjs` with a fixed signed-in user, so **no sign-in was exercised**.

- An empty list, then a 59-byte text file: uploaded, "Reading its text…", "Text ready". "Show text" opened a panel that took focus; markup in the text was shown as written, and the page had no element from it.
- A `.exe` was refused with the API's message and offered "Retry" and "Remove"; a 21 MB file was refused with "A file is at most 20,000,000 bytes."; an empty file was not added.
- A 12.75 MB text file stopped at 100%: the development server's rewrite had cut the body at 10 MB. Fixed in `a69c522`; the same file then uploaded and ended as "No text: it is too large".
- "Download": the signed address answered `200` with `application/octet-stream`, `Content-Disposition: attachment; filename="notes.txt"; …` and `X-Content-Type-Options: nosniff`, and the page stayed where it was.
- "Delete": the confirmation was accepted, the row went and the page said so.
- The cards of the page touched each other. Fixed in `b58d16e`, and looked at again.

## Fix round 1

After the review of `47cd2ab..5671947`, on the tree with `toolkit` merged up to `de5359c` (the files API with its last commit, scrape, web search and the assistant). `local`; the S3 adapter `mocked`; no store and no provider was called. The page was not looked at again in a browser.

| Command | Result |
|---|---|
| `pytest -n 2 --require-db` on the seven API test files whose lines the merge resolved, and `node --test` on the three pack and record scripts, on the merged tree (`4d84c9e`) | 168 passed; 167 passed |
| `vitest run src/a11y-states.test.tsx src/features/files src/ui src/features/notifications src/features/projects`, at `fbfab1a` | 436 passed |
| `pnpm check:packs`, `pnpm check:links`, `tsc --noEmit`, `eslint` and `prettier --check` on the changed web files | All pass |

The lane's checks (`lane-check files`) run on the commit that adds this section, so their output is not in it.

**The guide's copy list, proved.** In a throwaway clone at `fbfab1a` the pack was removed with the template's own removal. A folder that began empty received exactly the files the guide names (54, the same as the pack's own files without the guide), was laid over the clone, and the shared files the guide names got their lines back. `app.modules.files.module`, `api` and `adapters.child` import, the app writes its API document with the ten file paths, and `tsc --noEmit` passes in the web app. With the files and without those lines, `tsc` fails, on the calls of `lib/api/client.ts`. With the assistant pack removed too, and `tools.py` and the two marked lines of `module.py` left out, the module imports and the document is written. The tests were not run in the clones.

## Not run

- A real S3-compatible store (AWS S3, Cloudflare R2, Supabase Storage, MinIO): their CORS rules, their checks of a signed upload, and whether a download stays an attachment there. **NOT VERIFIED.**
- A browser signed in against Clerk, and the page in `sandbox` mode in a browser: that the store's origin is in `connect-src` is covered by unit tests only.
- Leaving the page during an upload, and a drop of a folder, in a real browser: covered by component tests only.
- `pnpm verify`, `pnpm verify:quick`, the whole API and web suites, `pnpm test:compose` and the browser tests (`pnpm test:e2e`): the controller runs them on `toolkit`.
