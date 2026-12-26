# Reading scans

A scanned PDF and a picture (PNG, JPEG, WebP, TIFF) made into text, page by page, through Mistral OCR, with a mock for a laptop without an account. Pack `ocr` (aliases `text-recognition`, `scans`), which requires `files`; requirements OCR-01 to OCR-06 (§10.19 of the [specification](../../dev-docs/engineering-implementation-plan.md)).

Take this for pictures of text: scans and photos. A PDF with a text layer needs [Files](files.md) alone.
To read fields out of the recognized text, add [Text tools](nlp.md). <!-- pack:nlp -->

**The recognition provider receives the whole file**, every page of a PDF included, and can read it. Tell your users so if a file can be about a person. A PDF with a text layer is never sent.

## What it does

- A file uploaded on `/files` or through the files API is read in the background, as ever. Where the reader finds no text in a PDF, or the first bytes are a picture's, the recognizer reads it: each page with words becomes a part of the file's text labelled `Page N (scan)`, so that whoever reads the text knows where the words come from. There is nothing to click.
- Pictures become uploadable (`image/png`, `image/jpeg`, `image/webp`, `image/tiff`). What a file is, is decided from its bytes, never from its name or the type it was declared as.
- With the knowledge base, a scan can be added to it like any file: a passage and a citation name the page of the scan. <!-- pack:rag -->
- The assistant reads a scan's text with `read_file`, as it reads any file's. <!-- pack:assistant -->
- `GET /api/v1/ocr`, and `GET /api/v1/orgs/{org_id}/ocr` in an organization: whether scans are read, and the caller's pages of today.
- On `/files`, a line says that scans and pictures are read and how many pages are left today.
- `OcrService.recognize(ctx, data, page_count=…)` for your own modules.
- A check on `/integrations` and in `pnpm check:setup`.

The pack stores nothing of its own: a file's text is the files pack's, and the pages of a day are counted in the kernel's rate-limit counters. Anyone signed in may have a scan read (permission `ocr:run`); what bounds the cost is the pages of the day.

## Use it

### Settings

| Variable | Default | What it is |
|---|---|---|
| `OCR_MODE` | `mock` | `mock` calls nothing and reads no file: the text of each page is a sentence that says so. `sandbox` and `live` ask the provider: `mock` and `sandbox` are refused in production, `live` outside it. `disabled`: a scanned PDF ends `unsupported` with `no_text` and a picture with `unsupported_type`, as without the pack, except that a picture type is still accepted when a file is declared |
| `OCR_PROVIDER` | `mistral` | `mistral`, the only one |
| `OCR_API_KEY` | | Mistral's key. `sandbox` and `live` refuse to start without it |
| `OCR_MODEL` | `mistral-ocr-latest` | Mistral's alias of its current OCR model (its documentation, read 2026-12-25). Name a version to stay on one: a version can be retired with little notice |
| `OCR_TIMEOUT_SECONDS` | `120` | For one call with its retries, above 0, up to 240. Not a hard bound ([How it works](#how-it-works)) |
| `OCR_MAX_PAGES_PER_FILE` | `50` | 1 to 1,000. Of a longer PDF the first pages are read, and the label of the last part says so |
| `OCR_MAX_CONCURRENT_CALLS` | `2` | In flight at once per API instance, 1 to 16 |
| `OCR_PAGES_PER_USER_PER_DAY` | `100` | One user's pages a day, in every workspace together: 1 to 1,000,000, and at least `OCR_MAX_PAGES_PER_FILE`. A day ends at 00:00 UTC |
| `OCR_PAGES_GLOBAL_PER_DAY` | `1000` | Everyone together: 1 to 10,000,000, and at least `OCR_MAX_PAGES_PER_FILE` |

`mock` needs no account: run `pnpm dev`, open `/files` and upload a scanned PDF or a picture. Its text is `Mock text of page 1: no provider read this file. Set OCR_MODE to sandbox to read it.`

To read scans for real:

1. Create a key at [Mistral](https://console.mistral.ai) and **set a spending limit there**.
2. In `.env`: `OCR_MODE=sandbox`, `OCR_API_KEY=…`.
3. Check it: `pnpm check:setup`. The check shows the recognizer a picture of the word `SCAN`, which costs one page, of your day's and of your plan's. It passes when an answer comes back, and says when the word was not in it: look at `OCR_MODEL` then.

### HTTP

No route takes a file: a scan is uploaded as any file is ([Files](files.md)). What this pack adds is the state of the day:

```http
GET /api/v1/ocr
Authorization: Bearer <Clerk session token>
```

With the mock, before anything was read:

```json
{
  "enabled": true,
  "mode": "mock",
  "pages_used_today": 0,
  "pages_per_day": 100,
  "pages_left_today": 100,
  "max_pages_per_file": 50
}
```

`pages_left_today` is what is left of the caller's day, and never more than what is left of everyone's. In an organization the pages are still the member's own. A caller without a session gets `401`, one who is not a member of the organization `404`, and `503` answers while tokens cannot be verified or the database is down.

What the files API says of a scan afterwards:

| `status` | `code` | When |
|---|---|---|
| `ready` | | The recognizer found words: a part for each page that has some |
| `unsupported` | `no_text` | It found none; or reading is off and the PDF has no text |
| `unsupported` | `scan_limit` | Fewer pages of today are left than the file needs, the uploader's or everyone's: upload it again tomorrow |
| `failed` | `damaged` | A picture whose header is not one, or a file the provider cannot decode |
| `failed` | `too_large` | A scan of more than 1,000 pages or 50 MB (the provider's bounds), or more text than the files pack keeps of a file |
| `failed` | `processing_failed` | The provider refused the request or the file's content; or a call may have been billed and its answer was lost or could not be used, so it is not sent again; or, after the outbox's last attempt, the provider was still down or busy, or refused the key or the model |
| `processing` | | The provider is down or busy, or its plan is used up: the file is read later |

The uploader is told of a file that could not be read as of any other ([Files](files.md#what-it-does)).

### From another module

```python
from app.kernel.tenancy import TenantContext
from app.modules.ocr.api import OcrService


def words_of_a_picture(ocr: OcrService, ctx: TenantContext, picture: bytes) -> str:
    return ocr.recognize(ctx, picture).pages[0]
```

In `app/bootstrap.py`, give your module's builder the parameter and pass `ocr.service`; a module made by `pnpm new:module` is built after `ocr`. `recognize` reads a PNG, JPEG, WebP or TIFF picture as one page (of a TIFF of several pages, the first), and a PDF when you say how many pages it has (`page_count=`, as your PDF library counts them): its first `OCR_MAX_PAGES_PER_FILE`, and `Recognition.cut` says when pages were left unread. The permission, the bounds and the pages are the caller's. What you pass is sent to the provider: pass only what the caller may read. The text that comes back is from outside: keep it as data.

It raises `NotConfiguredError` (reading is off, or the provider refused the key or the model), `UnreadableDocumentError` (bytes that are neither, or that the provider cannot decode), `InvalidRequestError` (a PDF without `page_count`, or a request the provider refused), `DocumentTooLargeError`, `RateLimitedError` (no free place among the calls in flight) and `BudgetExceededError` (the provider's plan), `ScanLimitError` (the pages of today), `DependencyUnavailableError` (the call did not run) and `UnansweredError`, one of those, for a call that may have run and been billed: do not send that one again.

A call can take minutes, so make it where that may be waited for: an outbox handler (`Subscription(..., slow=True)`) rather than a request. A worker acts for no request: call `ocr.read(data, page_count=…, charged_to=user_id)` there, which counts the pages against that user and waits up to 20 seconds for a place among the calls in flight.

### In the UI

`ScanNote` from `@/features/ocr` is the line of `/files`: `<ScanNote orgId={orgId} finished={finished} />` says whether scans are read and how many pages are left, shows nothing where reading is off, and asks again when `finished` changes. To read the state elsewhere, call `api.getOcr(orgId)` from `useApi()`.

## Take it elsewhere

In an app made from this template, the pack's files and lines come together: see [the features index](README.md). `pnpm --silent pack:show ocr --summary` lists every file and every line of the shared ones. <!-- pack:template -->

In any other codebase, copy the files of this list as they are, then write what the tables below name. To read what is uploaded you also need an upload path, your own or the files pack's ([its guide](files.md#take-it-elsewhere)).
[The index](README.md#take-a-feature) has the command that copies them, and what a copy owes the licence. <!-- pack:template -->

```take
files:
  apps/api/app/__init__.py
  apps/api/app/kernel/__init__.py
  apps/api/app/kernel/application/__init__.py
  apps/api/app/kernel/application/outbox.py
  apps/api/app/kernel/application/rate_limit.py
  apps/api/app/kernel/authorization.py
  apps/api/app/kernel/errors.py
  apps/api/app/kernel/events.py
  apps/api/app/kernel/infrastructure/__init__.py
  apps/api/app/kernel/infrastructure/provider_http.py
  apps/api/app/kernel/ports.py
  apps/api/app/kernel/tenancy.py
  apps/api/app/kernel/text.py
  apps/api/app/modules/__init__.py
  apps/api/app/modules/ocr/__init__.py
  apps/api/app/modules/ocr/adapters/__init__.py
  apps/api/app/modules/ocr/adapters/mistral.py
  apps/api/app/modules/ocr/adapters/mock.py
  apps/api/app/modules/ocr/api.py
  apps/api/app/modules/ocr/domain.py
  apps/api/app/modules/ocr/ports.py
  apps/api/app/modules/ocr/service.py
tests:
  apps/api/tests/__init__.py
  apps/api/tests/cpu_budget.py
  apps/api/tests/ocr_pictures.py
  apps/api/tests/stub_server.py
  apps/api/tests/unit/__init__.py
  apps/api/tests/unit/test_ocr_adapters.py
  apps/api/tests/unit/test_ocr_domain.py
  apps/api/tests/unit/test_ocr_service.py
  apps/api/tests/unit/test_provider_http.py
packages:
  httpx>=0.29,<0.30
  pytest>=9.1,<10
```

`pytest tests/unit` runs these tests with no database and no fixture of the template. A recognizer is any class with a `name`, a `model`, its bounds (`max_document_bytes`, `max_document_pages`), `recognize(data, media_type, max_pages) -> Recognition` and `close()` (`ports.py`); `domain.py` uses no framework.

Write or adapt these:

| File | What it takes from the template | What to give it |
|---|---|---|
| `modules/ocr/settings.py` | `CoreSettings`, `Mode`, `mode_problems`, `secret`, `key_problems`, `Reservation` | Your configuration with the same fields: `ocr_mode` (`mock`, `sandbox`, `live`, `disabled`), `ocr_provider`, `ocr_api_key: SecretStr \| None`, `ocr_model`, the timeout and the four bounds. Refuse to start with `mock` or `sandbox` in production, with `live` outside it, without a key in `sandbox` or `live`, with a key that is not printable ASCII without spaces (it goes into a header, and the error would quote it), and with a day that holds fewer pages than one file may |
| `modules/ocr/module.py` | `Kernel`, `Contribution`, `pick`, `AuthDeps`, the diagnostics types | `recognizer = MistralRecognizer(api_key=key, model="mistral-ocr-latest", timeout_seconds=120.0)` (or `MockRecognizer()`, or `None` for `disabled`), then `OcrService(recognizer, limiter, max_pages_per_file=50, max_concurrent_calls=2, pages_per_user_per_day=100, pages_global_per_day=1000)`. Call `recognizer.close()` at shutdown (the mock needs none) |
| `modules/ocr/routes.py` | `AuthDeps`, `requires`, `errors`, FastAPI | Your authentication giving `ctx = TenantContext(user_id=…, external_user_id=…, kind=ContextKind.PERSONAL)`, and a `GET` that answers `OcrService.usage(ctx)` |
| Your error answers | `kernel/http/problem.py` | Handlers for `DomainError`, or every refusal is a `500`: [the index gives both](README.md#what-the-template-does-around-every-feature) |
| The limiter `service.py` asks | `RateLimiter(tx, clock)` over `Transactions[KernelStore]` | Keep `rate_limit.py` and give it a `tx.as_system()` whose `.repo` has `add_to_counter(bucket_key, window_start, amount, limit) -> int \| None` (one statement, all or nothing), `read_counter(bucket_key, window_start) -> int` and `increment_counter` over a store all your instances share; or a class of your own with `take`, `settle`, `used` and `hit` |
| `modules/ocr/probe.py` | The diagnostics types of `app/kernel/diagnostics.py` | Leave it out if you have no integration check |
| The lines marked `pack:ocr` in the files pack (`service.py`, `domain.py`, `module.py`, `ports.py` and `adapters/extraction/`) | The pack `files` ([its guide](files.md#take-it-elsewhere)) | Nothing, with that pack. Under an upload path of your own: after your reader, hand a picture, or a PDF with no text, to `ocr.recognize(ctx, data, page_count=…)` in a request, or to `ocr.read(data, page_count=…, charged_to=…)` in a worker, and end the file as `_read_scan` of `apps/api/app/modules/files/service.py` does |

The web part is under `apps/web/src/`, and every file of it uses the template's web kit:

| File or lines | Needs | In its place |
|---|---|---|
| `features/ocr/index.ts`, `features/ocr/scan-note.tsx` | React, `useApi`, `useResource`, the error view and the generated types | Your fetch call; the rules to keep are [below](#edge-cases-handled) |
| `getOcr` in `lib/api/client.ts` | `openapi-fetch` and the schema generated from the API (`pnpm contracts`) | A `GET` of your route |
| The lines marked `pack:ocr` in `features/files/files-panel.tsx` and `features/files/describe.ts` | The files page | The note where files are uploaded, and the words for `scan_limit` |

Tests that stay behind, and what to test in their place:

| Test | Why it stays | Test instead |
|---|---|---|
| `tests/unit/test_ocr_settings.py` | Builds the template's whole configuration | A missing key is refused in `sandbox` and `live`, a key with a space or a line break in every mode without quoting it, and a day smaller than a file |
| `tests/integration/test_ocr_files.py` | The app harness, the database and the files pack | A scan of yours is read, and each way a reading can fail ends your file as the table above says |
| `tests/integration/test_ocr_pages.py` | The template's database and its counters | Two readings at the last page of a day take it once |
| `tests/integration/test_ocr_routes.py` | The app harness and the database | `401` without a session, the pages of the caller's day, and the check |
| `tests/integration/test_rag_ocr.py` | The app harness, the database and the knowledge base | A passage from a scan names the scan's page | <!-- pack:rag -->
| `features/ocr/scan-note.test.tsx` | The template's web kit | The line says what is left, warns when nothing is, and shows nothing where reading is off |

Around the files, do what the index lists under [What the template does around every feature](README.md#what-the-template-does-around-every-feature). A file and the words read from it can be personal data: keep them out of your logs, and tell your users that the provider receives the file.

## How it works

1. The upload is the files pack's: declare, send the bytes to the store, complete. The worker that reads every uploaded file runs the reader in its child process, as ever.
2. Where the reader found no text in a PDF, or the first bytes are a picture's, the worker (not the child, which holds no key) asks `OcrService.read`, with the uploader's id. A PDF with text on any page is not sent: the pictures on its other pages stay unread.
3. Before the provider is called: a picture must be one as far as its header says; the file must be within the provider's bounds; a place among `OCR_MAX_CONCURRENT_CALLS` is taken, waited for up to 20 seconds; then the pages asked for are counted for the uploader and for everyone, all or none. The log says `ocr_budget_exhausted` once a day, when a reading first does not fit what is left of everyone's pages.
4. The adapter makes one request, `POST https://api.mistral.ai/v1/ocr`, with the file as a Base64 data URI and, for a PDF, the numbers of the pages to read. It sends it again, at most twice, only where the provider surely did not run it (the connection failed before the request left, or the answer was `429` or `503`), waiting what a `Retry-After` names when that fits. Never after a read timeout, a lost connection, another `5xx` or a `200` that cannot be used. It follows no redirect, asks for no compression and reads at most 20 MB. `OCR_TIMEOUT_SECONDS` is one deadline for all of it, checked between the pieces of an answer: looking the name up, or a server that takes the request in trickles, can hold a call past it.
5. The count of the day is corrected: what the provider billed stays counted; a call that surely did not run gives its pages back; one that may have run, or that the provider refused, keeps them.
6. Each page's text loses the characters that hide or reorder text; a page with nothing to see is left out; the others become parts labelled `Page N (scan)` within the bounds of every reader (a long page is split, a file holds at most 5,000,000 characters).

| What happened | The file | The pages of the day |
|---|---|---|
| The call did not reach the provider, or it said `429` or `503` after the retries, or `408` | Stays `processing`; the outbox reads it again, and after its last attempt it is `processing_failed` | Given back |
| The key, the account or the model is refused, or a field of the request (`422`) | The same, logged for the operator | Given back |
| The provider's plan is used up (`402`) | Stays `processing` and is read in an hour; no attempt is counted | Given back |
| No answer that can be used (a read timeout, a lost connection, another `5xx`, an unusable `200`) | `processing_failed`, not sent again | Kept |
| The provider refused the file (`400`, `413`) | `damaged`, `too_large` or `processing_failed` | Kept |

## Edge cases handled

Tests are under `apps/api/tests/`: a name without a file is in `integration/test_ocr_files.py`.

| Case | What happens | Test |
|---|---|---|
| A PDF with no text layer | Read page by page, each a part `Page N (scan)` | `test_a_pdf_without_a_text_layer_is_read_page_by_page` |
| A picture, whatever it was declared as | Read as one page, by what its bytes are | `test_a_picture_is_read_as_one_page`; `unit/test_ocr_domain.py`: `test_a_picture_is_known_by_its_first_bytes` |
| A TIFF of several pages | Its first page is read, and the part's label says how many it has | `test_of_a_tiff_of_several_pages_the_first_is_read_and_the_part_says_so`; `unit/test_ocr_domain.py`: `test_a_tiff_says_how_many_pages_it_holds` |
| Text declared as a picture | Read as text; the recognizer is not asked | `test_bytes_declared_a_picture_that_hold_text_are_read_as_text` |
| A PDF with text on some pages and pictures on others | It has text, so it is not recognized: the pictures stay unread | `test_a_pdf_with_text_on_some_pages_is_not_recognized` |
| A PDF of 400 pages | The first 50 are asked for, and the last part says so | `test_a_long_scan_is_read_up_to_the_pages_of_a_file_and_says_so` |
| A PDF of more pages than the provider takes | `too_large`; nothing sent or counted | `test_a_scan_longer_than_the_recognizer_takes_is_too_large_and_costs_nothing` |
| A picture of 20 MB | Read | `test_a_picture_of_twenty_megabytes_is_read` |
| Bytes that only begin like a picture | `damaged`; nothing sent or counted | `test_a_picture_that_is_not_one_is_damaged_and_costs_nothing`; `unit/test_ocr_domain.py`: `test_bytes_that_only_begin_like_a_picture_are_not_one` |
| A JPEG of very many segments | The walk to its frame grows no faster than the file | `unit/test_ocr_domain.py`: `test_the_walk_over_a_hostile_jpeg_grows_no_faster_than_it` |
| Reading off | A scan stays `no_text` and a picture `unsupported_type`; nothing is counted | `test_with_reading_off_a_file_is_what_it_is_without_the_pack` |
| Fewer pages answered than asked, or a blank page | The pages given are kept | `test_a_short_answer_keeps_the_pages_it_gave`; `unit/test_ocr_adapters.py`: `test_pages_the_provider_left_out_are_empty` |
| Words the model invents for a blank page | Dropped, when other pages of the answer have blocks | `unit/test_ocr_adapters.py`: `test_the_words_of_a_blank_page_are_dropped_when_other_pages_have_blocks` |
| Nothing to see in any page | `no_text` | `test_an_answer_with_nothing_to_read_leaves_no_text` |
| A megabyte for one page | Split into parts within the bounds | `test_a_megabyte_for_one_page_is_cut_into_parts_within_the_bounds` |
| More text than a file may hold | `too_large` | `test_an_answer_past_the_bounds_of_a_file_is_too_large` |
| Markup and hidden characters in the answer | Markup stays text; the hidden characters are removed | `test_hidden_characters_are_removed_and_markup_stays_text` |
| An answer of another shape, compressed or larger than 20 MB | `processing_failed`, not asked for again | `unit/test_ocr_adapters.py`: `test_an_answer_that_cannot_be_used_is_not_asked_for_again`, `test_an_answer_larger_than_any_reading_is_not_read` |
| A timeout while the answer is read, or a lost connection | Not sent again: it may have been billed | `test_a_call_that_may_have_been_billed_is_never_sent_again`; `unit/test_ocr_adapters.py`: `test_a_call_that_was_sent_and_not_answered_is_not_sent_again` |
| The provider refuses the file or its content | It fails at once | `test_a_file_the_recognizer_refuses_fails_at_once` |
| `429`, `503` or no connection | Sent again at most twice, then read later; the pages are given back | `test_a_provider_that_is_down_is_tried_again_and_the_pages_are_given_back`; `unit/test_ocr_adapters.py`: `test_a_call_that_was_not_accepted_is_sent_again`, `test_a_connection_that_failed_before_the_call_left_is_tried_again` |
| The provider stays down | `processing_failed` after the outbox's last attempt | `test_a_provider_that_stays_down_leaves_the_file_failed` |
| A used-up plan | Waited for an hour at a time, counting no attempt | `test_a_used_up_plan_is_waited_out_without_counting_an_attempt`; `unit/test_ocr_adapters.py`: `test_a_used_up_plan_is_a_budget_that_ends_later` |
| Too few pages of today left | `scan_limit`: upload the file again tomorrow | `test_a_day_whose_pages_are_used_up_says_so_and_the_file_can_be_uploaded_again` |
| Everyone's pages of today | One count for all; a user refused for it keeps their own pages | `test_everyones_pages_of_the_day_are_one_count`; `unit/test_ocr_service.py`: `test_a_used_up_day_of_everyone_gives_the_user_their_pages_back_and_is_said_once` |
| Two files at the last page of the day | One is read | `unit/test_ocr_service.py`: `test_two_readings_at_the_last_page_of_the_day_read_one`; `integration/test_ocr_pages.py`: `test_two_readings_at_the_last_page_take_it_once` |
| A file deleted while it is recognized | Nothing of it is kept | `test_a_file_deleted_while_it_is_recognized_leaves_nothing` |
| An account or an organization deleted while its scan waits | The provider is not sent it; the file ends as it would with reading off | `test_a_scan_that_waits_is_not_sent_once_its_owner_is_deleted` |
| The key, the file or its words in a log or an error | Never | `test_neither_the_key_nor_the_file_nor_its_words_are_written_down`; `unit/test_ocr_adapters.py`: `test_neither_the_key_nor_the_file_is_written_down` |
| No provider at all | The mock answers a sentence a page that says nothing was read | `unit/test_ocr_adapters.py`: `test_the_mock_answers_one_sentence_for_each_page_and_says_that_nothing_was_read` |
| A scan in the knowledge base | Its passages name the page of the scan | `integration/test_rag_ocr.py`: `test_a_scanned_pdf_is_found_in_the_knowledge_base_with_its_page` | <!-- pack:rag -->

## Extend it

- **Another recognizer:** a class in `adapters/` with the port's members (`ports.py`), a value of `OcrProviderName` in `settings.py`, its building in `_recognizer` of `module.py`, and its tests. Put the facts it relies on, with the date they were read, in its docstring. A provider that answers only later (a job to ask about again) also has to keep within `OCR_TIMEOUT_SECONDS`.
- **Another kind of picture:** its first bytes in `media_type` and its header in `is_whole_picture` (`domain.py`), its type in `PICTURE_TYPES`, in the files pack's `DECLARED_TYPES`, and, where its first bytes can look like text, among the files reader's binary signatures (`adapters/extraction/__init__.py`).
- **A module of your own that reads scans:** [From another module](#from-another-module).
- **Another bound:** a setting in `settings.py` with its line in `.env.example`, and the check in `service.py` before the provider is called.

## Limits and cost

The provider bills each page it processes, so set a spending limit there. By default one user reads 100 pages a day and everyone together 1,000, a file's first 50 pages at most, with 2 calls at once per API instance; past them a file ends `scan_limit` or waits. A call's pages are counted before it is made. A call can take up to `OCR_TIMEOUT_SECONDS`, after the reading (`FILES_EXTRACT_SECONDS`) and up to 20 seconds of waiting for a place: with the defaults that is 200 seconds, and the worker may start up to 60 seconds after the response, so keep the sum well under the longest a function may run. A worker stopped during a call, by that bound or a crash, or a result that cannot be written to the database, has the file read again, and the provider may bill both calls; the pages of the day bound what that can cost.

## What it does not do

It does not read the pictures of a PDF that has text, of an Office document, an EPUB or an email. It reads only the first `OCR_MAX_PAGES_PER_FILE` pages of a longer scan and the first page of a picture of several (a TIFF; the file's part says how many there are), and reads a file once: a change of settings reads nothing again (upload it again). The text is the markdown the provider wrote; its pictures are left out. It takes no HEIC, AVIF, GIF or BMP picture, though the provider reads them. There is no language hint, no handwriting setting and no other provider than Mistral (Azure Document Intelligence was not built: see [ADR-0010](../../dev-docs/adr/0010-toolkit-round-2.md)). No route takes a file of its own: scans are read where the files pack reads files, or by your code.

## Evidence

`mocked` and `local`: the adapter against stub servers on the loopback address and a stub transport, the files worker with the mock and a scripted recognizer, the counters against local PostgreSQL, the line of the page with its test tools and axe. **No provider has been called** (`NOT RUN`): what the adapter takes from Mistral's documentation is listed in [limitations](../limitations.md).

```bash
cd apps/api && uv run pytest --require-db -q tests/unit/test_ocr_domain.py tests/unit/test_ocr_adapters.py \
  tests/unit/test_ocr_service.py tests/unit/test_ocr_settings.py tests/integration/test_ocr_files.py \
  tests/integration/test_ocr_routes.py tests/integration/test_ocr_pages.py
cd ../.. && pnpm --filter web exec vitest run src/features/ocr
```

The knowledge base with a scan: `uv run pytest --require-db -q tests/integration/test_rag_ocr.py`, in `apps/api`. <!-- pack:rag -->
