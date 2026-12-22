# Evidence: the llm pack's embeddings, usage and budgets (2026-12-22)

Scope: LLM-14, LLM-15 and LLM-17, the adapters' part of LLM-11 to LLM-13 that the review of `9d382cd` changed, and the guide, on branch `toolkit-llm-usage`, made from `083c692`, with `toolkit-llm` merged up to `6871987` and `toolkit` up to `984a4db3`. One machine (macOS), PostgreSQL 17 in Docker.

**Integration evidence: `mocked` and `local`.** Each adapter ran against a stub on the loopback address in the shape of its provider's reference; the counts, their row-level security and the route against a local PostgreSQL. No provider, gateway or model server was called.

## Runs

The finished tree is `8860e74`; the commit that adds this record changes documents only.

| Command | Result |
|---|---|
| `light lane-check llm language_model embeddings chat_model_contract` at `8860e74`, with no file uncommitted | Every step PASS: Ruff; import contracts (8 kept); mypy (198 source files); 1688 API tests (the pack's, and those that list something of every pack); web format, lint and types; 1376 web tests; the pack footprint (876 files, 2232 markers) and its tests; links; the API contract. |
| `uv run pytest --require-db` over the pack's test files, the assistant's, the composition, job, environment and architecture tests, on the tree of the merge | 1591 passed. |
| The shared Python and TypeScript files the merge touched, with the pack's marked lines taken out, through `ruff` or `prettier` on standard input | No finding. |

## Earlier runs of this lane

- Each finding of the review was reproduced by a test before its fix: an OpenAI batch whose answer could not be read; a compatible server's `529` neither counted as overloaded nor retried; calls that had run counted as nothing; a stream cut after the provider had said what it used; an empty text reaching the provider; the size of a vector given up before anything showed that it was the trouble.
- With the adapters' two `UnansweredError` lines changed back to their superclass, all 18 cases of `TestALostAnswer` failed.
- The usage panel, as rendered states from the component tests' tools with `globals.css` and the pack's CSS module, was looked at in the gstack browser in a wide and a 375-pixel window, light and dark, before it got its `refresh` property. That change adds attributes and keeps the markup.

## Not run

- A provider, a gateway or a model server (Ollama, vLLM): every adapter claim about them comes from their documentation, read on 2026-12-22.
- A browser signed in against Clerk: the panel was never used in a running app by a signed-in person.
- `pnpm verify`, `pnpm test:compose` and `pnpm test:supabase` on this tree (the controller runs them on `toolkit`).
- A deployment, and Vercel Cron calling `prune-llm-usage`.
