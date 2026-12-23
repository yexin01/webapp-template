# Evidence: Toolkit Features, the Final Runs (2026-12-23)

| Field | Value |
|---|---|
| Scope | The features asked for by the owner on 2026-12-22, each a pack: `llm` (extended), `websearch`, `scrape`, `files`, `rag`, `assistant`, `notifications`, `outgoing-webhooks`; what the core got for them (`PublicHttp`, the database image, slow events, `requires` and `pack:show`); the guides, the recipes and `llms.txt`. Requirements LLM-11 to LLM-17, WEB-01 to WEB-06, SCR-01 to SCR-07, FILE-01 to FILE-09, RAG-01 to RAG-08, AST-01 to AST-10, NTF-01 to NTF-06, HOOK-01 to HOOK-08, ARCH-15, SEC-01, REPO-14; [ADR-0009](../adr/0009-toolkit-features.md). On the local branch `toolkit`: 731 commits on `main` at `993ec92` up to `567ba11`, 527 files, 111,579 lines added and 2,346 removed. The finished code is `567ba11`; the commits after it are this record and the closing documents |
| Why | The work's last step: every gate on the complete template and on every supported selection |
| Method | The features were built in parallel, each on a branch of its own, by agents; every branch was reviewed by another agent, corrected and reviewed again before it was merged. The runs below were made after the last merge of a feature; each says on which commit. A failure is recorded, with what was done about it |
| Environment | macOS 26.6 (Apple M5, 10 CPUs, 16 GB, shared with other work: loads of 10 to 50), Node 25.8.2, pnpm 10.34.9, uv 0.11.1, Python 3.12.13, Docker 29.8.0. PostgreSQL 17.12 with pgvector 0.8.7 from `pnpm db:up` at `127.0.0.1:54329`, with PostgreSQL's default settings. The Supabase job's image: `public.ecr.aws/supabase/postgres:17.6.1.106`. gitleaks not installed; its pinned image is present in Docker. No `.env` in the working tree |
| Integration mode | `mocked` (loopback stubs in the shape of each provider's reference, and test doubles) and `local` (commands on this machine, against local services). **Nothing is `sandbox` or `live`: no provider of a language model, of web search, of page reading or of storage was called, no page on the internet was requested by the product or a test, and no webhook left this machine** |
| Remote actions | None. Nothing was pushed, deployed or published. Reads only: the package registries and their advisory services, and the providers' public documentation, read while the adapters were written |

## Labels

- `mocked`: a test double or a stub stands in for the provider. It proves behavior against our model of the provider, never connectivity.
- `local`: a command run on one machine against local services. It is not `sandbox`.
- `NOT RUN`: a test or command exists and was not run. `NOT VERIFIED`: no sufficient evidence exists. Neither is PASS.

## Results

### The complete template

| Check | Command | Result | Label |
|---|---|---|---|
| `pnpm verify` | on `567ba11` | PASS: 27 steps, 1 skipped (`secrets`: no gitleaks binary). API tests 9,737 passed, 12 skipped; web tests 2,896 passed; script tests 654, factory tests 591, all passed; end-to-end 78 passed, 16 skipped; the contract has no breaking change against `993ec92` (167 notices); no known vulnerability in either dependency audit | `local`, `mocked` |
| `pnpm test:recipe` | on `5800770` | PASS: every block of the worked example applies to a new module, and its checks pass | `local`, `mocked` |
| `pnpm test:supabase` | on `5800770` | PASS: 2,325 passed, 10 skipped on Supabase's image | `local` |
| `pnpm test:vercel-build` | on `5800770` | PASS: 15 checks on the deployment configuration; nothing was deployed | `local` |
| Secret scan | gitleaks 8.30.1, the pinned image, without network, over `993ec92..567ba11` | No leaks in 536 commits (merge commits carry no change of their own) | `local` |

### A failure, and what was done about it

The first final run of `pnpm verify`, on `d02b274`, stopped at the dependency audit: a new advisory on the PDF library of the files pack (CVE-2026-150312, pypdf 6.21.4). Every other gate had passed there, the fifteen selections included. The library was raised to 7.3.0. A review of that change found that a file that runs out of memory could then be read with pages missing, and that the test of the memory limit proved nothing; a second look found that the reader could die reading its own memory use. All were corrected ([record](2026-12-23-toolkit-pypdf.md)). The other gates then ran again on `5800770`, and `pnpm verify` on `567ba11`: the commit between them changes how the files pack's reading process reads its own peak of memory, three lines and their test.

### Each supported selection

`pnpm test:compose --selection <name> --install --keep`, two selections at a time, on `5800770` (`no-resend` on `567ba11`), and the account-free browser tests afterwards, one selection at a time, on each copy that was kept. Every selection passed. `no-resend` passed on its second run: on the first, one assertion of the template's own billing tests (a refused call answers within 0.5 s) failed under a load of about 17; the test passed three times alone, and the whole selection passed when it ran again. A trimmed app's contract has fewer operations than the template's, so `API_VERSION` is raised in it: the breaking changes are those removals.

| Selection | Time | Contract | API passed, skipped | Web | End-to-end | Scripts | The generated module's own tests (API, web) |
|---|---|---|---|---|---|---|---|
| `core` | 3m27s | 83 breaking, 0.3.0 | 3937, 5 | 1576 | 58 passed, 10 skipped | 522 of 522 | 36, 34 |
| `no-stripe` | 8m06s | 10 breaking, 0.3.0 | 9012, 6 | 2689 | 72 passed, 10 skipped | 522 of 522 | 38, 34 |
| `no-sentry` | 8m17s | 1 breaking, 0.3.0 | 9468, 15 | 2686 | 78 passed, 16 skipped | 539 of 539 | 38, 34 |
| `no-posthog` | 8m44s | 1 breaking, 0.3.0 | 9586, 15 | 2820 | 78 passed, 16 skipped | 539 of 539 | 38, 34 |
| `no-resend` | 7m58s | 1 breaking, 0.3.0 | 9555, 15 | 2896 | 78 passed, 16 skipped | 539 of 539 | 38, 34 |
| `no-llm` | 6m19s | 31 breaking, 0.3.0 | 7673, 15 | 2428 | 74 passed, 16 skipped | 539 of 539 | 38, 34 |
| `no-scrape` | 8m22s | 7 breaking, 0.3.0 | 8887, 15 | 2840 | 76 passed, 16 skipped | 539 of 539 | 38, 34 |
| `no-files` | 6m19s | 31 breaking, 0.3.0 | 8684, 12 | 2616 | 74 passed, 16 skipped | 539 of 539 | 38, 34 |
| `no-rag` | 8m20s | 16 breaking, 0.3.0 | 9224, 15 | 2753 | 76 passed, 16 skipped | 539 of 539 | 38, 34 |
| `no-mcp` | 8m21s | no break | 8790, 15 | 2896 | 78 passed, 16 skipped | 539 of 539 | 37, 34 |
| `no-websearch` | 8m11s | 3 breaking, 0.3.0 | 9212, 15 | 2860 | 76 passed, 16 skipped | 539 of 539 | 38, 34 |
| `no-assistant` | 8m43s | 12 breaking, 0.3.0 | 9083, 15 | 2615 | 76 passed, 16 skipped | 539 of 539 | 38, 34 |
| `no-notifications` | 7m50s | 5 breaking, 0.3.0 | 9593, 15 | 2835 | 76 passed, 16 skipped | 539 of 539 | 38, 34 |
| `no-outgoing-webhooks` | 7m01s | 18 breaking, 0.3.0 | 9402, 15 | 2820 | 76 passed, 16 skipped | 539 of 539 | 37, 34 |
| `readme-example` | 3m59s | 74 breaking, 0.3.0 | 4744, 12 | 1992 | 64 passed, 16 skipped | 539 of 539 | 36, 34 |

## Two tries by agents that had never seen the repository

Agents that knew nothing of the repository were given a clone of it, an app, and a request in a customer's words, and used the documentation alone. `local` and `mocked`; what stopped or misled them was corrected, and is listed because the next reader may ask what the pages were tried on.

1. **Web search and page reading, into an API that is not from this template** (a small FastAPI application on SQLite; the repository at `1b5072f`, the first guides). Both worked through the app's own routes, session and error shape in about twenty minutes, with 1,581 tests passing there. Ten frictions, the worst: the test that guards against server-side request forgery did not look at the host's own code, and the promise "never in a log" rested on a setting that no guide named. After the guides got a block of files to copy, the same request again (at `5ebee0f`, a new empty app): the command copied 62 files, none needed a change, and 1,516 tests passed the first time; eight of the ten were gone and five smaller ones came up (a refusal answered `500` where the guide did not say to map the errors). Those are corrected too; a third pass was not made.
2. **Upload documents and chat with them, into an app made from this template before these features existed** (with Resend, and a module and a migration of its own; the repository at `91d97bf`). It worked in 1 h 44 min, most of it suites waiting for the machine: four merge conflicts, all of a kind the page names; the app's own module and navigation unchanged; a test of the agent's own that goes from the upload to the answer, for a person and an organization; and the app's `pnpm verify` PASS (offline, without the secret scan). Eight frictions, the worst: a generated module broke a test of the assistant in any app that has both (already corrected by then), the app's record lost the address of the template, and the chat did not say which document an answer came from. The steps were rewritten in the meantime ([Take a feature](../../docs/features/README.md#take-a-feature)): the update is an ordinary commit now, a check finds a wrong starting commit, and the chat names the documents.

## The records of the parts

What each part ran on its own branch, with its measurements: [language models](2026-12-22-toolkit-llm-usage.md), [reading pages](2026-12-22-toolkit-scrape.md), [files](2026-12-22-toolkit-files.md), [the assistant's page](2026-12-22-toolkit-assistant-web.md), [the knowledge page](2026-12-22-toolkit-rag-web.md), [notifications](2026-12-22-toolkit-notifications.md), [where an answer comes from](2026-12-22-toolkit-answer-sources.md).

## Not run, and not verified

- **No provider was called**: none of the language models (Anthropic, OpenAI, Gemini, Mistral, a compatible server), web search (Tavily, Brave, Exa), Firecrawl, or a file store (R2, Supabase Storage, S3). Every adapter is proven against stubs shaped from the providers' references, and no webhook left the machine. `pnpm verify:sandbox`, `E2E_SANDBOX=1 pnpm test:e2e`, `pnpm test:stripe-sandbox` and `pnpm check:setup` in any `sandbox` mode: NOT RUN.
- **The signed-in pages in a real browser** (they need a Clerk development instance): NOT RUN, `e2e/authenticated.spec.ts` included. The pages were measured in headless Chromium over their real components with a stand-in API (`mocked`), and tested in jsdom.
- Safari, Firefox, a real phone, a screen reader, and a reader of a right-to-left language: NOT RUN.
- A browser's upload straight to a real store (the signed `PUT` and its CORS), R2's and Supabase Storage's own behavior: NOT VERIFIED. Supabase Storage's CORS cannot be configured, so whether a browser can upload to it directly is not known.
- The memory bound of reading a file was measured on Linux arm64 only.
- A load test: NOT RUN. The limits of slow work and of the database pool are reasoned and unit-tested, not measured under load.
- CI on GitHub: NOT RUN, because nothing was pushed. Its `compose` matrix has one job for each selection above, which runs the same `test:compose --selection <name> --e2e --install`; here the browser tests ran afterwards on each copy that was kept, because their ports are fixed and two compositions ran at a time.
- A deployment: NOT RUN.
