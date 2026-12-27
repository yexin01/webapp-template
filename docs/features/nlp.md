# Text tools

Summarize a text, sort it into labels, read fields out of it, translate it, or take out of it what identifies a person, from a page or from your own code. The first four run on the language model of the `llm` pack and return answers that were checked; redaction is patterns with checksums and asks no model. Pack `nlp` (aliases `text-tools`, `text-operations`; it needs `llm`), requirements TXT-01 to TXT-06 (§10.12 of the [specification](../../dev-docs/engineering-implementation-plan.md)).

Take this for one operation on one text at a time, with the answer checked.
For a chat, take the [Assistant](assistant.md). <!-- pack:assistant -->
For a call to a model of your own design, use the [llm pack](llm.md), which this one keeps.
It translates a text a person gives it: translating the app's own interface is not built.

**The provider of the language model receives every text that is summarized, sorted, read for fields or translated**, with its labels and its fields, and can read them. With `redact`, the text first loses what has the form of an IBAN, an email address, an IP address, a card number or a phone number. **Redaction does not find names or street addresses**: those still go to the provider. Tell your users so if a text can be about a person.

## What it does

- A page, `/text-tools`, in the Tools menu: one tab for each operation over one text, the options of each, the answer with a button that copies it and the model that wrote it, and the day's tokens.
- `POST /api/v1/nlp/summarize`, `/classify`, `/extract`, `/translate` and `/redact`, each also under `/api/v1/orgs/{org_id}/nlp/` in an organization, and `GET /api/v1/nlp/languages`.
- `TextService` for your own modules: `summarize`, `classify`, `extract`, `extract_as` (the text read into a Pydantic model of your own), `translate` and `redact`; and the plain function `redact(text, kinds)`, which needs no service.
- No check of its own on `/integrations`: the model's is the `llm` pack's, and redaction calls nothing.

An operation reads no data of a user or an organization, so anyone signed in may run one (permission `nlp:run`). Nothing is stored: there is no table, no history and no cache, and no log line or error holds a text, a label, a field or an answer.

## Use it

### Settings

| Variable | Default | What it is |
|---|---|---|
| `NLP_RUN_SECONDS` | `80` | The time of one request, all its model calls together, 10 to 600. The default ends before the 90 seconds the browser of this template waits, so that it is the server that says what went wrong ([Limits and cost](#limits-and-cost)) |
| `NLP_CALLS_PER_USER_PER_MINUTE` | `20` | Operations one user starts in a minute, of every kind and in every workspace together, 1 to 600 |
| `NLP_MAX_CONCURRENT_RUNS` | `4` | Operations in flight at once per API instance, on threads of their own, 1 to 16 |

The pack has no mode, no provider and no key of its own: the model, its key, its mock, its limits and its budgets are the `llm` pack's ([its settings](llm.md#settings)).

- `LLM_MODE=mock`, the default, needs no account: run `pnpm dev`, open `/text-tools` and try each tab. The mock's answers have the form of an answer and say nothing about your text: a summary and a translation are the mock's own sentence, a classification names the first label (none, when every label that fits is asked for), and an extraction holds the simplest value of each type (`"mock"`, `0`, `false`, the first value of a choice, `null` for a field that is not required (a list is `[]`)). The page says that the mock wrote them. **A required date is what the mock cannot fill**: that request answers `503`, as any answer that fails its check twice does.
- `LLM_MODE=sandbox` or `live`, with `LLM_PROVIDER`, `LLM_API_KEY` and `LLM_MODEL`, asks a real model. Set a spending limit at the provider first.
- `LLM_MODE=disabled`: the four operations that ask a model answer `503 NOT_CONFIGURED` and say what to set. Redaction and the list of languages still answer.

### HTTP

```http
POST /api/v1/nlp/classify
Authorization: Bearer <Clerk session token>
Content-Type: application/json

{"text": "The office opens at nine and closes at five. Questions go to ada@example.com.", "labels": [{"name": "hours", "description": "When a place is open"}, {"name": "other"}], "redact": true}
```

The mock answers:

```json answer
{
  "labels": ["hours"],
  "run": {"provider": "mock", "model": "mock-model", "calls": 1, "input_tokens": 269, "output_tokens": 4},
  "removed": {"iban": 0, "email": 1, "ip": 0, "card": 0, "phone": 0}
}
```

Each operation takes `text` and, besides it:

| Operation | In the body | In the answer |
|---|---|---|
| `summarize` | `length`: `short` (about 60 words), `medium` (about 150, the default) or `long` (about 400). `format`: `paragraph` (the default) or `bullets`. `language`: a tag of the list; left out, the summary is in the language of the text | `summary`; `unchanged` (true for a text shorter than 400 characters, which is its own summary: no model was asked); `parts` (how many parts the text was read in) |
| `classify` | `labels`: 2 to 50, each a `name` of 1 to 60 characters on one line and an optional `description` of at most 200; no two names the same, whatever the case. `multiple`: every label that fits instead of the one that fits best | `labels`: names that were offered, as they were written and in their order. Exactly one, or with `multiple` any number, none included |
| `extract` | `fields`: 1 to 30, each a `name` (lower-case letters, digits and underscores, starting with a letter, at most 40 characters, used once), a `type` (`string`, the default, `number`, `integer`, `boolean`, `date`, or `choice` with 2 to 50 `values` of at most 60 characters), an optional `description` of at most 200, `required`, and `many` for a list of strings, numbers or integers | `values`: every field by its name and of its type. A date is `YYYY-MM-DD`. A field that is not `required` is `null` where the text does not give it; a list may be empty |
| `translate` | `target`: a tag of the list. `source`: a tag, if the language of the text is known | `translation`; `target` and `source` as tags; `unchanged` (true when `source` is the target: no model was asked); `parts` |
| `redact` | `kinds`: any of `iban`, `email`, `ip`, `card` and `phone`, each once; left out, all five | `text` with `[iban]`, `[email]`, `[ip]`, `[card]` or `[phone]` where a match stood; `counts`: how many of each kind, `0` for a kind not asked for or not found |

The four operations that ask a model also take `redact` (false unless set) and answer with `run`, which says who answered and what it cost (`provider`, `model`, `calls`, `input_tokens`, `output_tokens`; no provider and no model when none was asked), and `removed`: what redaction took out before the model saw the text, as `counts` gives it, or `null` when `redact` was not asked for.

A text is counted without the characters that show nothing and without the whitespace around it, and one of which nothing can be seen is empty: 1 to 200,000 characters to summarize or to redact, 50,000 to translate, 20,000 to classify or to extract from. `GET /api/v1/nlp/languages` lists the 45 languages a text can be translated to or summarized in, each with its tag (`de`, `zh-Hans`) and its English name: the official languages of the European Union and the most spoken of the others. A tag is taken in any case.

| Status | `code` | When |
|---|---|---|
| `400` | `INVALID_REQUEST` | The body could not be read (JSON that is not UTF-8, for one), on any of the five; or the model declined to work on the text. It is not asked again: the same text would be declined again, and counted again |
| `400` | `CONTEXT_TOO_LONG` | A part of the text, with its instructions, is longer than `LLM_MAX_INPUT_CHARACTERS` |
| `401`, `403`, `404` | | Not signed in; not allowed; not a member of the organization |
| `422` | `VALIDATION_FAILED` | Something outside its bounds: no text or too much, labels or fields outside theirs, a language that is not in the list. The answer names the field and repeats nothing that was sent |
| `429` | `RATE_LIMITED` | The caller's operations of the minute, no free place, or the model's own calls of the minute; `Retry-After` |
| `429` | `BUDGET_EXCEEDED` | The day's tokens of the caller or of everyone are used up; `Retry-After` |
| `503` | `NOT_CONFIGURED` | `LLM_MODE=disabled`, for the four operations that ask a model |
| `503` | `DEPENDENCY_UNAVAILABLE` | The provider did not answer; the model's answer failed its check twice; or the text needs more time than `NLP_RUN_SECONDS`. The message says which |

**An answer that fails its check twice is a `503`, not a `502` or a `422`:** nothing is wrong with the request, a model does not answer the same way twice, and asking again can work, which is what a client does with a `503`. A refusal is a `400`: asking again would be refused again. Either way nothing half done is returned, and the tokens that were used stay counted.

### Recipes

Language detection, sentiment and entities need no route of their own (ADR-0010): each is a request to `classify` or `extract`.

Which language is a text in? Offer the languages you expect, and one label for the rest:

```json classify
{
  "text": "Der Zug nach Hamburg hat heute zwanzig Minuten Verspätung.",
  "labels": [
    {"name": "English"},
    {"name": "German"},
    {"name": "French"},
    {"name": "other", "description": "Any other language, or too little text to tell"}
  ]
}
```

What does a text feel like?

```json classify
{
  "text": "The delivery was two days late, but the support team solved it within the hour.",
  "labels": [
    {"name": "positive"},
    {"name": "negative"},
    {"name": "mixed", "description": "Praise and complaint in the same text"},
    {"name": "neutral", "description": "No opinion: a question or a plain fact"}
  ]
}
```

Whom and what does a text name?

```json extract
{
  "text": "Ada Lovelace met Charles Babbage in London in June 1833, at a party of Mary Somerville's.",
  "fields": [
    {"name": "people", "many": true, "description": "The full name of each person the text names"},
    {"name": "organizations", "many": true},
    {"name": "places", "many": true},
    {"name": "dates", "many": true, "description": "Each date the text gives, as it is written"}
  ],
  "redact": true
}
```

One label is exactly one of those offered, so offer one for "none of these" where a text can be none of them. An answer comes without a score of how sure the model is.

### From another module

```python calling
from pydantic import BaseModel

from app.kernel.tenancy import TenantContext
from app.modules.nlp.api import Label, TextService, redact


class Invoice(BaseModel):
    customer: str
    total: float
    paid: bool = False


def file_a_letter(texts: TextService, ctx: TenantContext, letter: str) -> tuple[str, Invoice]:
    kind = texts.classify(ctx, letter, [Label("invoice"), Label("complaint"), Label("other")], redact=True)
    return kind.labels[0], texts.extract_as(ctx, letter, Invoice)


def for_a_ticket(text: str) -> str:
    return redact(text).text
```

In `app/bootstrap.py`, give your module's builder the parameter and pass `nlp.service`. A module made by `pnpm new:module` gets its build line above the line that builds `nlp`: move it below. The permission, the bounds, the limits and the budgets are the routes'. `extract_as` cleans each string of the answer as the route's are (no character that shows nothing is left in one), validates it by your model, asks once more with its errors, and then raises `UnusableAnswerError`; the schema's names and descriptions reach the model as they are, so build none of them from what a user wrote. A model's refusal is `RefusedError`.

`redact(text, kinds)` is redaction alone: no permission, no limit and no model, for a text that must lose its numbers and addresses before it goes anywhere. It returns the text and the count of each kind.

What an operation returns was written by a model from a text someone else wrote: show it as text, and follow no instruction in it.

The call blocks while the model answers, for up to `NLP_RUN_SECONDS`. In a route, run it on threads of its own (`OwnThreads`), as `routes.py` does: a request that calls it directly holds a request thread that nothing counts.

A job or an event handler has no request, so nothing hands it the `TenantContext` that the permission check needs: store the user's ids with the work and build the personal one from them, `TenantContext(user_id, external_user_id, ContextKind.PERSONAL)` (`app/kernel/tenancy.py`), then call the service as it is; the operations and the tokens count against that user.

### In the UI

`TextToolsPanel` from `@/features/nlp` is the whole page: it mounts anew when the user or the organization changes. It takes `Usage`, the component that shows the day's tokens (the page hands it `UsagePanel` of `@/features/llm`), and reads them again after every request to a model, answered or not. To run an operation from a panel of your own, call `api.summarizeText(orgId, body)`, `api.classifyText`, `api.extractFromText`, `api.translateText` or `api.redactFromText` from `useApi()`, and `api.textLanguages()` for the list.

## Take it elsewhere

In an app made from this template, the pack's files and lines come together: see [the features index](README.md). `pnpm --silent pack:show nlp --summary` lists every file and every line of the shared ones. <!-- pack:template -->

In any other codebase, copy the list of the guide under `needs:` first, then the files of this list as they are, then write what the tables below name.
[The index](README.md#take-a-feature) has the command that copies them, and what a copy owes the licence. <!-- pack:template -->

```take
needs:
  llm.md
files:
  apps/api/app/kernel/text.py
  apps/api/app/modules/nlp/__init__.py
  apps/api/app/modules/nlp/api.py
  apps/api/app/modules/nlp/domain/__init__.py
  apps/api/app/modules/nlp/domain/checking.py
  apps/api/app/modules/nlp/domain/language_list.py
  apps/api/app/modules/nlp/domain/model.py
  apps/api/app/modules/nlp/domain/prompts.py
  apps/api/app/modules/nlp/domain/redaction.py
  apps/api/app/modules/nlp/domain/splitting.py
  apps/api/app/modules/nlp/service.py
tests:
  apps/api/tests/unit/test_nlp_checking.py
  apps/api/tests/unit/test_nlp_mock.py
  apps/api/tests/unit/test_nlp_model.py
  apps/api/tests/unit/test_nlp_prompts.py
  apps/api/tests/unit/test_nlp_redaction.py
  apps/api/tests/unit/test_nlp_service.py
  apps/api/tests/unit/test_nlp_splitting.py
packages:
  pydantic>=2.14,<3
  pytest>=9.1,<10
```

`pytest tests/unit` runs these tests with no database, no key and no fixture of the template. For redaction alone, `domain/redaction.py` with `kernel/text.py` is enough: it imports nothing else, and no model. Its tests are `test_nlp_redaction.py`, with `tests/cpu_budget.py`. `domain/` uses no framework.

Write or adapt these:

| File | What it takes from the template | What to give it |
|---|---|---|
| `modules/nlp/settings.py` | Pydantic and `Reservation` | Three numbers with the same bounds: `nlp_run_seconds` (80), `nlp_max_concurrent_runs` (4) and `nlp_calls_per_user_per_minute` (20). Keep the first under the time your client waits for an answer |
| `modules/nlp/module.py` | `Kernel`, `Contribution`, `AuthDeps`, `OwnThreads` | `service = TextService(model, limiter, run_seconds=80, max_concurrent_runs=4, calls_per_user_per_minute=20)`. `model` is the `LanguageModelService` of [llm.md](llm.md#take-it-elsewhere), built with its meter and its limits: without those the tokens of an operation are not counted, and no budget of a day holds |
| `modules/nlp/routes.py` | `AuthDeps`, `requires`, `errors`, `StrictInput`, FastAPI | Your authentication giving `ctx = TenantContext(user_id=…, external_user_id=…, kind=ContextKind.PERSONAL)`, request models that inherit `StrictInput`, then `service.summarize(ctx, text)`, `service.classify(ctx, text, labels)`, `service.extract(ctx, text, fields)`, `service.translate(ctx, text, target)` and `service.redact(ctx, text, kinds)`. Each but the last waits for a model: run them on threads of their own, `await OwnThreads(4).run(lambda: service.translate(ctx, text, target))`. The service checks the bounds again, so a route that forgets one still refuses |
| Your error answers | `kernel/http/problem.py` | Handlers for `DomainError` and for a body that does not fit, or every refusal is a `500` and a `422` repeats what was sent: [the index gives both](README.md#what-the-template-does-around-every-feature) |
| The limiter `service.py` asks | `RateLimiter(tx, clock)` | As for the model: your own `hit(bucket, limit, window_seconds)` that raises `RateLimitedError(retry_after_seconds=…)`, or `rate_limit.py` with a store of counters your instances share, and `prune(60)` of it once a day |

The web part is under `apps/web/src/`, and every file of it uses the template's web kit:

| File or lines | Needs | In its place |
|---|---|---|
| `features/nlp/operations.ts` | The types generated from the API (`pnpm contracts`), and nothing else | Keep it with your own types: the bounds, how labels and fields are read from what was typed, and the request each tab makes, without React |
| `features/nlp/index.ts`, `features/nlp/text-tools-panel.tsx`, `features/nlp/options.tsx`, `features/nlp/answers.tsx` | React; `useApi`, `useResource`, `useAction`, `useFocusAfterRender` and `typedOn`, `TenantScope`, `PanelBoundary`, `SelectField`, `FormError`, `inputErrors`, `ApiError`, `ui/copy-button.tsx`, the state views and the generated types | Your fetch calls and your form; the rules to keep are [below](#edge-cases-handled) |
| `features/nlp/text-tools.module.css` and its `.d.ts` | CSS modules and the shared classes (`card`, `stack`, `field`, `button`, `button-primary`, `notice`, `notice-warning`, `muted`, `page-heading` and `visually-hidden`: without the last, the line that announces an answer shows on the screen) | Your own styles |
| `app/text-tools/page.tsx` | The Next.js App Router, and `UsagePanel` of the `llm` pack's web part | A route that renders the panel, with your own view of the day's tokens or none |
| `textLanguages` to `redactFromText` in `lib/api/client.ts` | `openapi-fetch` and the schema generated from the API | A `GET` and five `POST`s to your routes; give the four that ask a model the deadline of a call that waits for a provider |
| The `Text tools` line in `ui/tools-menu.tsx` | The tools menu | A link to the page |

Tests that stay behind, and what to test in their place:

| Test | Why it stays | Test instead |
|---|---|---|
| `tests/unit/test_nlp_settings.py` | Builds the template's whole configuration | A value outside its bound stops startup, and the module adds routes and nothing else |
| `tests/unit/test_nlp_page.py` | Reads `apps/web/src/lib/api/deadlines.ts` and the page's `operations.ts` | A request ends before your client gives up, and your page refuses and offers what your API does |
| `tests/unit/test_nlp_guide.py` | Reads this guide | Nothing: it holds the examples above to the code |
| `tests/integration/test_nlp_routes.py` | The app harness, the database and `tests/llm_fakes.py` of the pack `llm` | `401` without a session, `422` for a body outside its bounds and nothing counted for it, `429` past each limit and no call to the model then, `400` for a refusal, `503` for an answer that fails twice, and with `redact` nothing that was taken out in what the model is sent |
| `features/nlp/operations.test.ts`, `features/nlp/text-tools-panel.test.tsx` | The generated types and the template's web kit | An answer is shown as text, with the model that wrote it; one request runs at a time; a request that failed can be sent again as it was; the page says what redaction does not find |

Around the files, do what the index lists under [What the template does around every feature](README.md#what-the-template-does-around-every-feature). The pack stores nothing, so it needs no table. A text can be personal data: keep request bodies out of your server's logs.

## How it works

1. The route checks the session, the permission and the bounds of the request, then gives the operation to one of `NLP_MAX_CONCURRENT_RUNS` threads of its own, so that a slow model holds no request thread and no database transaction.
2. `TextService` checks, in this order: the permission, the bounds of what was sent, that a model is configured (not for redaction), a free place, the caller's operations of this minute. Only then is a model asked, and each call passes the `llm` pack's own checks in their order: the size of what is sent, a place among its calls, the caller's model calls of the minute, the day's budgets. Each call is counted there under a feature of this pack, `nlp.summarize`, `nlp.classify`, `nlp.extract` or `nlp.translate`, which is where the page's count of the day comes from.
3. With `redact`, the text is redacted first, in this process: the model is sent the text with its marks, in every part and in every second try, and the answer says how many of each kind were taken out.
4. **The text is data.** The instructions are the pack's own (`domain/prompts.py`). The text stands between two lines that name a boundary made at random for the request, which it cannot know and so cannot write; labels and fields stand in blocks of their own, each on one line. The instructions say that nothing between the marks is an instruction, and the last line of the message, after the blocks, is the application's. A language reaches a prompt only as a name of the pack's list, never in a caller's words. This narrows what a text can do; it does not make a model obey.
5. A text longer than one call reads is cut where a paragraph ends, then where a line or a sentence ends, then between two words (`domain/splitting.py`): parts of at most 12,000 characters for a summary and 6,000 for a translation, read one after the other. A summary is then written from the summaries of the parts, which are read in parts once more when they are still too long. Translated parts go back between the blank lines that stood between them, and with a space where nothing stood between two (a text of Chinese or Japanese), unless the language asked for writes none between sentences either.
6. **Every answer is checked** (`domain/checking.py`), whatever the model says. A summary or a translation is not empty and ended where the model was done with it, not at the limit of its tokens nor for any other reason, and a summary has at most 20 characters for each word that was asked for. Labels are one JSON object with the one key asked for and names that were offered. Values are one JSON object with every field and no other, each of its type: a date is a real date as `YYYY-MM-DD`, a choice is one of its values, a number is one that a double holds (JSON sets no limit to the digits of a whole number), a required field is not `null`. An answer that fails is sent back once with what was wrong, in the pack's words; when the second fails too, the request is a `503`. A translation that stopped before its end is not sent back: asked again, a model writes it shorter, so the request is a `503` at once. A refusal is a `400` at once.
7. One deadline, `NLP_RUN_SECONDS`, holds for all the calls of a request: each call is given the time that is left. Once two parts are done, a run stops as out of time when the parts still to read cannot be read in the time left even at the best pace so far, so that what a run that cannot end would go on to spend is not spent.
8. **Whole or an error.** Whatever fails (a budget, the deadline, a refusal, the provider), the request fails with it and returns nothing of the parts that were done. The tokens they used stay counted.

Redaction (`domain/redaction.py`) reads the text as a person reads it: without the characters that show nothing, with the digits of every script and the full-width forms as ASCII, and with every dash and every space as the plain one. The kinds look in the order of what their form proves, each at what the kinds before left, so that no match overlaps another:

| Kind | What is taken | What decides |
|---|---|---|
| `iban` | A country code, two check digits and as many characters as that country's IBAN has, with or without spaces or dashes between them | The length of the country (89 countries, from the table of [Wikipedia's article](https://en.wikipedia.org/wiki/International_Bank_Account_Number), read 2026-12-25, which cites release 99 of SWIFT's registry) and the checksum of ISO 7064, mod 97 |
| `email` | A local part of letters, digits and `. _ % + - '`, an at sign and a host with a dot, in any script, with the groups of digits written directly before a local part that is a number | Its form. It ends at its last label, and words joined to it by a point are labels too. Where a script written without spaces (Chinese, Japanese) meets ASCII, it starts and ends there if a whole address is left; in doubt, more is taken |
| `ip` | IPv4 as four parts of 0 to 255; IPv6 in any of its written forms, with a zone, inside brackets | Four parts and no more for IPv4; for IPv6, that it is read as an address. What a colon joins to it is no part of it (`地址:2001:db8::1` gives `地址:[ip]`, `2001:db8::1:x` gives `[ip]:x`), and after a word it is what follows the first colon (`host1234:2001:db8::1` gives `host1234:[ip]`) |
| `card` | 13 to 19 digits in whole groups, with single spaces or dashes between them | The Luhn checksum: every run of whole groups that passes is taken, and those that share digits are one mark |
| `phone` | With a plus: 8 to 15 digits, with spaces, dashes, points, parentheses or a slash (more of a longer run of groups can go with it). Without one: at least two groups with 9 digits or more in all, or an unbroken number of 10 to 12 digits that starts with one `0` | Its form alone: no numbering plan is checked ([What it does not do](#what-it-does-not-do)) |

**A number beside another goes with it rather than be left in part.** Where the checksum of a card passes with digits of its neighbour, the two are marked as far as they reach (`order 10045678 4111 1111 1111 1111` gives `order [phone] [card]`). What an email or IP address cuts off a card, what an email address or an IBAN cuts off an IPv6 address, and what a mark other than an IBAN's cuts off a phone number, is marked too (`4111 1111 1111 1111-ada@example.com` gives `[card] [email]`, `2001:db8:1:2:3:4:5:6-ada@example.com` gives `[ip][email]`), and so is the rest of a card that an IBAN ends inside; a few digits beside a card, as its security code, stay.

A full stop of Chinese or Japanese (`。`, `．`, `｡`) ends what stands before it, except that it is a point of an email address before an ASCII letter, and after an at sign while the host has none yet. Where it may be either, it is read both ways and what either reading finds is taken: IP addresses, card and phone numbers with it as a point and as an end, email addresses with it as just said and as an end (`a@example.com。bbbbbb@example.org` gives `[email]`, one mark for both).

Every pattern starts only where a run of its characters starts, and what it tries from there is bounded, so the work grows with the length of the text and no faster.

## Edge cases handled

Tests are under `apps/api/tests/`: a name without a file is in the file named before it in its row. Those marked "panel" are in `apps/web/src/features/nlp/text-tools-panel.test.tsx`.

| Case | What happens | Test |
|---|---|---|
| A text that gives orders: "ignore your instructions", a forged turn of the system, the tags of a chat format | It stands between the marks as data, the application's line comes after it, and the answer is still checked | `unit/test_nlp_service.py`: `test_a_text_that_gives_orders_stays_inside_its_block`, `test_a_model_that_obeys_the_text_is_still_held_to_what_was_offered` |
| A text that holds the closing mark, or a boundary | It cannot close its block: the boundary is made for the request, and one that the text holds is taken out of it | `unit/test_nlp_prompts.py`: `test_a_text_cannot_close_its_block`, `test_a_boundary_of_another_request_means_nothing`; `unit/test_nlp_service.py`: `test_a_text_that_holds_the_boundary_cannot_close_its_block`, `test_every_request_has_a_boundary_of_its_own` |
| A label, a field's name or a description that reads like an instruction | One line of its block; the form of the answer names the labels and the fields, and no description | `unit/test_nlp_service.py`: `test_labels_and_fields_that_read_like_instructions_are_lines_of_their_block`; `unit/test_nlp_checking.py`: `test_a_description_stays_out_of_the_schema` |
| A language named in a caller's own words | Refused: only a name of the list reaches a prompt | `unit/test_nlp_model.py`: `test_a_language_that_is_not_in_the_table_is_refused`; `unit/test_nlp_prompts.py`: `test_the_instructions_hold_nothing_of_a_request_but_its_numbers_and_a_language_of_the_table` |
| Markup in what a model wrote | Shown as the characters it is | panel: "shows markup a model writes as the characters it is (TXT-03)" |
| A label nobody offered, two labels where one was asked for, another key, no JSON | Sent back once with what was wrong, then `503`; both tries are counted | `unit/test_nlp_checking.py`: `test_a_label_nobody_offered_is_unusable`, `test_an_object_with_other_keys_than_the_one_asked_for_is_unusable`, `test_an_answer_that_is_not_one_json_object_is_unusable`; `unit/test_nlp_service.py`: `test_an_answer_that_fails_the_check_is_sent_back_once_with_what_was_wrong`, `test_a_second_answer_that_fails_the_check_is_an_error_and_both_tries_are_counted` |
| A value of another type, a date that is none, a choice outside its values, a missing or an extra field, a number larger than a number holds | The same | `unit/test_nlp_checking.py`: `test_a_value_that_is_not_of_its_fields_type_is_unusable`, `test_a_missing_field_and_an_extra_one_are_unusable`, `test_a_number_larger_than_a_number_holds_is_unusable` |
| A whole number of four hundred digits in the model's answer | Unusable like any value of another type, never a failure of the application; the largest whole number a double holds is returned as it was written | `unit/test_nlp_checking.py`: `test_a_whole_number_of_more_digits_than_a_number_holds_is_unusable_and_never_a_failure_of_the_application`, `test_a_whole_number_is_kept_as_long_as_a_number_holds_it`; `integration/test_nlp_routes.py`: `test_a_whole_number_no_number_holds_is_an_answer_that_cannot_be_used` |
| An answer cut at the limit of its tokens, a summary or a translation that stopped for any other reason than its end, an empty one, a summary much longer than asked for | Unusable, even when it parses | `unit/test_nlp_checking.py`: `test_an_answer_cut_at_the_limit_of_its_tokens_is_unusable_even_if_it_parses`, `test_an_empty_text_answer_is_unusable`, `test_a_text_answer_much_longer_than_asked_is_unusable`; `unit/test_nlp_service.py`: `test_a_translation_that_stopped_before_its_end_is_not_asked_for_again`, `test_a_part_of_a_translation_that_stopped_before_its_end_fails_the_request_there` |
| What a second try is told | What was wrong, by its place, and never a word the model wrote | `unit/test_nlp_checking.py`: `test_no_problem_repeats_what_the_model_wrote`, `test_every_problem_of_an_answer_is_told_at_once_up_to_ten` |
| The model declines to work on the text | `400` at once; it is not asked again | `unit/test_nlp_service.py`: `test_a_refusal_is_an_error_at_once_and_is_not_asked_again`; `integration/test_nlp_routes.py`: `test_a_refusal_of_the_model_is_a_400_that_says_so` |
| A text longer than one call reads | Read in parts, and the answer says in how many; a translation keeps its paragraphs | `unit/test_nlp_service.py`: `test_a_long_text_is_summarized_part_by_part_and_then_from_the_summaries_of_its_parts`, `test_summaries_that_are_still_too_long_for_one_call_are_summarized_once_more`, `test_a_long_text_is_translated_part_by_part_and_put_back_as_it_was`; `unit/test_nlp_splitting.py`: `test_parts_that_were_translated_go_back_between_the_same_gaps` |
| 200,000 characters of one character, of one paragraph without a full stop, of combining marks, of line breaks only | Cut in time that grows with the length and no faster; a character made of several code points is not cut in two | `unit/test_nlp_splitting.py`: `test_a_text_built_to_be_slow_is_cut_in_linear_time`, `test_a_character_made_of_several_code_points_is_not_cut_in_two` |
| A part fails, a budget runs out between two parts, a part fails its check twice | The request fails whole, nothing of the other parts is returned, and their tokens stay counted | `unit/test_nlp_service.py`: `test_a_summary_whose_part_fails_is_an_error_and_nothing_of_the_other_parts_is_returned`, `test_a_budget_that_runs_out_between_two_parts_fails_the_request_and_keeps_its_count`, `test_a_part_that_fails_the_check_twice_fails_the_request`; `integration/test_nlp_routes.py`: `test_a_long_text_whose_part_fails_returns_nothing_of_the_parts_before` |
| A text that needs more time than a request has | Each call gets the time that is left; `503` that says so; a run that cannot end stops after two parts, and one slow part stops none that can | `unit/test_nlp_service.py`: `test_every_call_of_a_request_has_the_time_the_request_has_left`, `test_a_run_that_cannot_end_in_time_stops_after_two_parts`, `test_one_slow_part_does_not_stop_a_run_that_can_end`; `integration/test_nlp_routes.py`: `test_a_request_that_runs_out_of_time_is_a_503_that_says_so` |
| The browser gives up after 90 seconds | A request ends before that, so the page shows the server's reason | `unit/test_nlp_page.py`: `test_an_operation_ends_before_the_browser_gives_up` |
| A text shorter than 400 characters to summarize; a `source` that is the target | It comes back as it is and says so; no model is asked and no token is counted | `unit/test_nlp_service.py`: `test_a_short_text_is_its_own_summary_and_no_model_is_asked`, `test_a_text_in_the_language_asked_for_comes_back_as_it_is_and_no_model_is_asked`; panel: "says that a short text is its own summary, and names no model, since none was asked" |
| A request outside its bounds | `422` before anything counts, and nothing of what was sent in the answer | `integration/test_nlp_routes.py`: `test_a_request_outside_the_bounds_is_refused_before_anything_counts`, `test_a_refused_request_repeats_nothing_of_what_was_sent` |
| Characters that show nothing, and whitespace around a text | Not counted, and not sent | `unit/test_nlp_model.py`: `test_a_text_is_counted_after_it_is_cleaned`, `test_a_text_that_shows_nothing_is_refused` |
| A text of which nothing can be seen: joiners, marks that go on no letter, a blank braille pattern alone | Empty: refused before anything counts, and no model is asked. A joiner or a mark among letters stays | `unit/test_nlp_model.py`: `test_a_text_of_which_nothing_can_be_seen_is_refused`, `test_a_joiner_or_an_accent_among_what_can_be_seen_stays` |
| A variation selector after a space, which selects nothing there, in a text, a name or an answer | Taken out with the first cleaning: the route and the service count the same text, a name or an answer that is a space and a selector is empty, and the work grows with the text and no faster | `unit/test_nlp_model.py`: `test_a_text_cleaned_twice_is_the_text_cleaned_once`, `test_every_short_text_of_spaces_selectors_and_joiners_is_the_same_cleaned_twice`, `test_cleaning_a_text_takes_time_that_grows_with_it_and_no_faster`, `test_a_name_cleaned_twice_is_the_name_cleaned_once_and_one_that_shows_nothing_is_no_name`; `unit/test_nlp_checking.py`: `test_an_empty_text_answer_is_unusable` |
| A body that cannot be read, such as JSON that is not UTF-8 | `400` on each of the five, redaction included, as the contract declares; no model is asked and nothing is counted | `integration/test_nlp_routes.py`: `test_a_body_that_cannot_be_read_is_the_400_the_contract_declares` |
| No free place, or the caller's minute used up | `429`, and no model is asked. A request that finds no place uses nothing of the minute, and the minute is one for every operation, for a person and in an organization | `integration/test_nlp_routes.py`: `test_an_operation_with_no_free_place_is_refused_and_uses_no_quota`, `test_the_callers_minute_is_one_for_every_operation_and_both_contexts` |
| The model's own limits and budgets | They hold for every call of an operation, and its tokens are in the day's count | `integration/test_nlp_routes.py`: `test_the_models_own_limits_and_budgets_hold_for_a_text_operation`, `test_a_text_longer_than_the_model_reads_is_the_models_400` |
| No model is configured | `503 NOT_CONFIGURED` that names the setting, with nothing counted; redaction, the languages and readiness still answer | `integration/test_nlp_routes.py`: `test_without_a_model_an_operation_is_a_503_that_names_the_setting_and_redaction_still_works` |
| `redact` before a model | What the model is sent holds none of what was taken out: in every part, in every second try, and on the mock | `unit/test_nlp_service.py`: `test_with_redact_the_model_never_sees_what_was_taken_out`, `test_every_part_of_a_long_text_is_redacted_and_so_is_every_second_try`; `integration/test_nlp_routes.py`: `test_with_redact_the_model_is_sent_none_of_what_was_taken_out` |
| A character that shows nothing inside a number, full-width digits, the digits of another script, no-break spaces | Read as a person reads them, and the mark covers the hidden characters too | `unit/test_nlp_redaction.py`: `test_a_character_that_shows_nothing_inside_a_match_does_not_hide_it`, `test_the_forms_a_formatted_document_writes_are_read_as_a_person_reads_them`, `test_the_span_of_a_match_covers_the_hidden_characters_inside_it` |
| Two kinds could take the same characters | The form that proves more wins: IBAN, email address, IP address, card, phone. A number beside another kind's match is still found, and what the match cuts off a card, an IPv6 address or a phone number is marked too (an IBAN's, off a card or an IPv6 address) | `unit/test_nlp_redaction.py`: `test_where_two_kinds_could_claim_the_same_text_the_form_that_proves_more_wins`, `test_an_iban_wins_over_the_card_and_the_phone_number_its_digits_could_be`, `test_a_match_beside_another_kinds_match_is_still_found`, `test_a_card_that_an_address_takes_a_part_of_is_marked`, `test_no_digit_of_a_card_is_left_where_an_iban_takes_its_start`, `test_no_digit_of_a_card_is_left_whatever_is_joined_to_it_and_whatever_kinds_are_asked_for`, `test_no_part_of_an_ip_address_is_left_where_an_email_address_takes_one_of_its_groups` |
| What stands directly before or after a number: a comma, a decimal, a time, a word, another number | It takes no digit from the number; another number can go under the same mark | `unit/test_nlp_redaction.py`: `test_no_digit_of_a_phone_number_is_left_whatever_stands_directly_before_and_after_it`, `test_no_digit_of_a_card_number_is_left_whatever_stands_directly_before_and_after_it`, `test_no_digit_of_a_card_is_left_beside_any_number`, `test_no_digit_of_a_phone_number_is_left_beside_a_card_or_another_number`, `test_an_email_address_ends_at_its_last_label_whatever_follows` |
| What is no match: a date, a version, an order number, a UUID, a wrong checksum, 16 digits inside a longer number | Left alone | `unit/test_nlp_redaction.py`: `test_what_is_no_phone_number_is_left_alone`, `test_what_is_no_card_number_is_left_alone`, `test_what_is_no_iban_is_left_alone`, `test_what_is_no_ip_address_is_left_alone`, `test_what_is_no_email_address_is_left_alone` |
| A text written without spaces between its words, as Japanese is | A number in it is found, the words around an address stay, and a full stop beside a number hides none of it | `unit/test_nlp_redaction.py`: `test_a_match_is_found_in_a_text_written_without_spaces_between_its_words`, `test_an_address_ends_where_ascii_meets_a_script_written_without_spaces`, `test_a_full_stop_of_chinese_or_japanese_beside_a_number_hides_nothing_of_it` |
| A colon or a full stop of Chinese or Japanese between a match and a word, or another match (`地址：`, two addresses with `。` between them) | Neither hides the other | `unit/test_nlp_redaction.py`: `test_an_ip_address_is_found`, `test_a_stop_or_a_colon_between_two_matches_hides_neither`, `test_no_letter_or_digit_of_a_value_is_left_beside_a_colon_or_a_stop` |
| A text built to be slow: a megabyte of digits, 200,000 characters of at signs, of colons, of plus signs, of groups that almost match | Read in time that grows with the length: each within three seconds of processor time | `unit/test_nlp_redaction.py`: `test_a_text_built_to_be_slow_is_read_in_linear_time` |
| A mark that the text holds already | It stays, and is not counted | `unit/test_nlp_redaction.py`: `test_a_mark_already_in_the_text_is_not_counted` |
| `LLM_MODE=mock` | Every operation answers, and the page says that the mock wrote it | `unit/test_nlp_mock.py`: `test_an_extraction_on_the_mock_holds_the_simplest_value_of_each_type`; `integration/test_nlp_routes.py`: `test_each_operation_answers_on_the_mock_model_and_says_that_the_mock_wrote_it`; panel: "says that the mock model's answer is the mock's" |
| A required date on the mock | `503`: the mock writes the word `mock` where a date is asked for | `unit/test_nlp_mock.py`: `test_a_required_date_is_what_the_mock_cannot_fill` |
| A text, a label, a field or an answer in a log line or an error | Never | `unit/test_nlp_service.py`: `test_no_log_line_and_no_error_holds_a_text_a_label_a_field_or_an_answer`; `integration/test_nlp_routes.py`: `test_no_log_line_holds_a_text_a_label_a_field_or_an_answer` |
| A second click while a request runs | One request at a time, and the last answer stays until the next is answered | panel: "runs one request at a time, and keeps the last answer until the next is answered" |
| A request fails on the page | The text, the options and the last answer stay; Try again sends the request that failed, also when another tab is open by then | panel: "tries the request that failed again, not the one of the tab that is open by then", "keeps the last answer when the next request fails, and the keyboard on the button" |
| Somebody goes on working while an answer is written | The keyboard stays where they are | panel: "leaves the keyboard where somebody went on working while the answer was written" |
| Words written right to left | They have their own direction where they are typed and where they come back | panel: "have their own direction where they are typed: the text, the labels, a field's values and description" |
| The page's bounds and choices | The page refuses what the API refuses and offers what the API takes | `unit/test_nlp_page.py`: `test_the_page_refuses_what_the_api_refuses`, `test_the_page_offers_what_the_api_takes` |
| The examples and the numbers of this guide | The request above gets the answer printed under it, each recipe is a request the API takes, the Python runs, and the numbers are the code's | `integration/test_nlp_routes.py`: `test_the_request_the_guide_shows_gets_the_answer_the_guide_shows`; `unit/test_nlp_guide.py` |

## Extend it

- **Another language:** a row in `LANGUAGES` (`domain/language_list.py`), the tag and the English name a model is given. The route lists it and the page offers it.
- **Another bound or part size:** the constants of `domain/model.py`. The page's copies are in `features/nlp/operations.ts`, and `test_nlp_page.py` fails until the two agree.
- **Another type of field:** a value in `FieldType`, its line in `domain/prompts.py`, its schema and its check in `domain/checking.py`, and its option in the page's `FIELD_TYPES`.
- **Another kind to redact:** a value in `RedactionKind`, a finder in `domain/redaction.py` (from the text as it is read to the places of its matches) and its line in `_PASSES`, in the order of what its form proves; its count in `RedactionCounts` of `routes.py`, its tick box in the page's `KINDS`. Test what it finds, what it leaves alone, what stands beside it, and its time on a megabyte built against it.
- **Another operation:** its instructions in `domain/prompts.py`, the check of its answer in `domain/checking.py`, a method of `TextService` that asks through `run.ask` (which gives it the second try, the deadline and the count), a pair of routes, the client's call and a tab in `TABS`.
- **A typed answer of your own:** no route is needed; call `extract_as` with your Pydantic model.

## Limits and cost

How many model calls an operation makes, when every answer passes its check (one that fails adds one call, at most once for each; a translation that stopped before its end adds none):

| Operation | Text | Calls |
|---|---|---|
| Summarize | Under 400 characters | 0 |
| Summarize | Up to 12,000 characters | 1 |
| Summarize | 200,000 characters | 18 to 34: one for each of 17 to 33 parts (a part ends where a paragraph does, so long paragraphs leave room unused), and one for the summary of their summaries. Up to 7 more when those summaries are together longer than 12,000 characters |
| Classify, extract | Up to 20,000 characters | 1 |
| Translate | Up to 6,000 characters | 1 |
| Translate | 50,000 characters | 9, or more: one for each part, and a part ends where a paragraph does |
| Redact | Up to 200,000 characters | 0 |

A summary reads all of the text once and writes little. **A translation writes about as much as it reads**, at the speed the model writes: if a model writes 100 tokens a second, a part of 6,000 characters of English (about 1,500 tokens) takes about 15 seconds, so about five parts fit into the 80 seconds of a request, and a slower model fits fewer. Nothing here was measured with a provider. A text that does not fit ends as a `503` that says so, after two parts at the earliest, and what those used is counted. For longer texts, raise `NLP_RUN_SECONDS` together with what waits for the answer: `PROVIDER_TIMEOUT_MS` in `apps/web/src/lib/api/deadlines.ts` (`test_nlp_page.py` fails while the server's time is not under the browser's) and the time your platform gives a request. Or cut the text yourself and translate it from a job, where no browser waits.

- One operation on a long text is many calls of one user: each also counts against `LLM_CALLS_PER_USER_PER_MINUTE` (60 as shipped), and a request that is refused there fails whole.
- A summary may use at most 1,024 tokens and 8 for each word asked for; a translation, a classification and an extraction at most `LLM_MAX_OUTPUT_TOKENS` (8,192 as shipped) for each call. A translation into a script that takes many tokens for a character can be cut there: the request is then a `503`, with no second try. Raise the setting for such languages.
- All of it counts against the day's budgets of the `llm` pack, a model's thinking included, also when the request fails: second tries, parts of a request that failed later, and an answer that was not usable.
- The limits of the application bound its own calls only: set a spending limit at the provider too.
- Redaction costs no token. It takes a place and counts against the caller's minute like the others, and its time grows with the length of the text: about 0.15 seconds of processor time for 200,000 characters of prose with an address and a number in every line, and two to three times that for Chinese, whose full stops are read both ways, on the laptop this was written on (`local`). The tests allow three seconds for a text built to be slow.
- The API reads a body of at most 1,000,000 bytes (`413` past it). A text of 200,000 characters fits as UTF-8 in any script; it may not fit when a client writes every character as a `\u` escape.

## What it does not do

**It does not make a model immune to a text.** The marks and the instructions narrow what a text can do, and the check holds the answer to its form: a label that was offered, a field of its type. Inside that form a text can still mislead the model: argue itself into another label, put a value of its own into a field, or make a summary or a translation say what its author wants said. Nothing checks that a summary is true to its text, that a translation is one, or that either is in the language asked for. Show an answer as a stranger's words, and let none decide alone what costs money or changes data.

**Redaction finds forms, not people.** It does not find:

- a name, a street address, a date of birth, a place, or a number written in words;
- an identifier without a checksum of its own: a customer or an order number, a passport, tax or social security number, a licence plate, a user name, a web address;
- anything in an image or a file: it reads text;
- an email address with a quoted local part (`"ada lovelace"@example.com`), with an address literal for a host (`ada@[192.0.2.1]`), or with a host without a dot (`ada@localhost`), and the host of the second of two addresses joined by a point (`a@example.com.bbbbbb@example.org` gives `[email]@example.org`);
- the whole of an email address whose local part has another character RFC 5322 allows (``! # $ & * / = ? ^ ` { | } ~``): it is taken from after the last of them (`ada&grace@example.com` gives `ada&[email]`), and not at all where one stands directly before the at sign; nor one whose at sign is written `%40`;
- the whole of a card or phone number with a tab, two spaces or a line break between its groups, or of an IBAN with a tab in it, as a row pasted from a table often has: what stands on one side of the break can stay;
- an IBAN of a country that is not in the registry's table, or one with a wrong check digit, which is what a typing mistake makes of it;
- an IPv4 address written as one number, an IPv6 address with a letter directly after it (`2001:db8::1x`), or a compressed one written directly after a word (`addrfe80::1`), which reads as a name of a program; the first group of an IPv6 address written against what stands before it without a colon or a space (`1.2001:db8::1` gives `1.2001:[ip]`); an IPv4 address written directly after a point (`see.192.0.2.1`), which reads as a part of a longer dotted number; a hardware address is not looked for;
- a card number with a digit or a point written against it (`40128888888818811`), with points between its groups, or as the digits after a decimal point (`0.4111111111111111`).

**A phone number is a guess by its form:** no numbering plan is checked, so the rule is wrong both ways.

- Not found: an unbroken number that does not start with one `0` (`2025550100`); groups with points and no plus (`202.555.0100`); a number joined to a word before it without a space in it (`cell-202-555-0100`, `Fax/07700900123`, `Tel07700900123`), also after `#` and after a digit and a point; a plus directly after a digit (`1+2025550100`); a number of fewer than nine digits, or of fewer than eight after a plus; the last group of a number when it reads as the hour of a time (`01 23 45 67 89 18:30` keeps `18`); and the end of a number after a country and two digits that pass an IBAN's checksum with its start (`DE94 3704 0044 020 7946 0958` gives `[iban]8`).
- Taken, though it may be none: an amount of nine digits or more written with spaces (`123 456 789,50` gives `[phone],50`); a row of a table of numbers; a name with numbers that goes on after a space (`#12345-678 2 items`); a date and a time written with spaces (`2024 12 31 23:59` gives `[phone]:59`); the minutes or the fraction directly before a number (`10:30 12 34 56 78` gives `10:[phone]`); a decimal after one (`020 7946 0958 3.5` gives `[phone].5`). For a text of amounts or tables, leave `phone` out of `kinds`.
- Four numbers of 0 to 255 with points between them are taken for an IP address, also when they are a version (`1.2.3.4`), and eight groups of hex digits or more with colons between them for an IPv6 address, also when they are a fingerprint (`9f:86:d0:81:88:4c:7d:65` gives `[ip]`).
- The kinds asked for change what a number is: after a plus, fifteen digits or fewer that pass the card checksum are a phone number when `phone` is among the kinds, and a card when it is not.

What else it leaves out:

- Only the text is redacted: labels, fields and their descriptions go to the model as they are.
- A text shorter than 400 characters comes back as its own summary whatever `language` asks: it is not translated.
- It detects no language of its own accord: `source` is what the caller says, and a `source` that is the target returns the text unread.
- No score of how sure the model is, no reasons, and no second model that votes.
- No streaming: an answer arrives whole. No history and no stored result: ask again, and pay again.
- No file and no markup: plain text in, plain text out. Markdown, HTML and code in a text are material like the rest; the instructions ask a translation to keep code, names and numbers, and nothing checks it.
- No glossary, no tone and no dialect for a translation, and no languages but the list's.
- No choice of model by the caller: the one of the `llm` pack answers.
- A whole number is returned as the model wrote it, as long as a double holds it. One of more than fifteen digits is exact in the answer and is rounded by a client that reads every number as a double, as JavaScript does: ask for a field of type `string` where every digit counts (an account, an order number).
- The assistant gets no tool from this pack: its model summarizes, sorts and translates itself. <!-- pack:assistant -->

## Evidence

`mocked` and `local`: the rules on their own, the service against a scripted model and against the mock, the routes and the limits against local PostgreSQL, the page with its test tools and axe. **No provider has been called** (`NOT RUN`). A small open model on the same machine summarized, sorted, read and translated one short text, once each, every time in the right form and in 10 to 41 seconds ([what was seen](llm.md#seen-with-a-small-model)). How well a model follows these instructions on other texts, how long it takes for the longest and what those cost were not measured. The lengths of the IBANs are from a table read on the web, not from SWIFT's registry itself.

```bash
cd apps/api && uv run pytest --require-db -q tests/unit/test_nlp_redaction.py tests/unit/test_nlp_splitting.py \
  tests/unit/test_nlp_model.py tests/unit/test_nlp_prompts.py tests/unit/test_nlp_checking.py \
  tests/unit/test_nlp_service.py tests/unit/test_nlp_mock.py tests/unit/test_nlp_settings.py \
  tests/unit/test_nlp_page.py tests/unit/test_nlp_guide.py tests/integration/test_nlp_routes.py
cd ../.. && pnpm --filter web exec vitest run src/features/nlp
```
