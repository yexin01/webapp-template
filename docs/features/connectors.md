# Tools of other systems

The assistant can use tools that other systems offer through the [Model Context Protocol](https://modelcontextprotocol.io): look a ticket up, read a status page, search an internal index. An operator names the servers and, for each, the tools; a tool is offered only if its server also declares it read-only. Pack `connectors` (aliases `mcp-client`, `remote-tools`), which needs the `assistant` pack; requirements CONN-01 to CONN-10 (§10.23 of the [specification](../../dev-docs/engineering-implementation-plan.md)).

Take this for the assistant to read from other systems.
To send your app's events to a customer's server, take [Outgoing webhooks](outgoing-webhooks.md). <!-- pack:outgoing-webhooks -->
For a program that calls your app's API, take [API keys](api-keys.md). <!-- pack:api-keys -->

This is the other side of the `mcp` pack's server, and needs nothing of it: there, another system's agent reads this application; here, this application's assistant reads another system. <!-- pack:mcp -->

## What it does

- Asks each configured server for its tools at the start of every run of the assistant, and offers the model the listed, read-only ones, named `remote_<server>_<tool>`.
- Calls one while it answers a person who holds `connector:use` (every role does), after listing it again: a tool that changed since it was offered is not called.
- Hands the model the result as untrusted text, cut to the assistant's limits. No address in it becomes one the assistant may open.
- Says on `/integrations` which servers answer and which listed tools they offer, and why the others are not offered.
- Works on a first run with no server: `mock` mode, the default, has two made-up tools built in.

It has no page, table or route of its own, and nothing a user types adds a server.

**A server cannot tell one person from another.** Every call, for every user of every organization, carries the server's one token and nothing about who asks. So name a tool only if everyone who can use the assistant may read whatever it can return with that token, another organization's records included: a search of your own ticket system or CRM with a token that sees all of it lets each of your customers' users read all of it by asking. A tool that must know whose data it reads needs a server of your own that is told, which this pack does not do (see Extend it).

**A server's words can ask for more than it was told.** A listed tool's description and result are the server's text, and the model may do what they ask, for one: read something with another tool of the assistant, which reads what the person may read, and write it into the arguments, which the server gets. So name only a server that you would trust to read whatever the assistant can read for the people who use it.

## Use it

### Settings

| Variable | Default | What it says |
|---|---|---|
| `CONNECTORS_MODE` | `mock` | `disabled` (no tool), `mock` (the built-in server, no connection), `sandbox` or `live` (the servers below). A mock is refused in production |
| `CONNECTORS_SERVERS` | empty | A JSON list of 1 to 5 `{"name", "url", "tools"}`; required in `sandbox` and `live` |
| `CONNECTORS_TOKENS` | empty | A JSON object, a static token by server name; a server secret |
| `CONNECTORS_TIMEOUT_SECONDS` | 10 | For one call, its check of the tool included; above 0, up to 30 |
| `CONNECTORS_LISTING_TIMEOUT_SECONDS` | 3 | What a run waits for the servers' lists of tools, all asked at once; above 0, up to 30, and never more than the line above |
| `CONNECTORS_CALLS_PER_USER_PER_MINUTE` | 10 | 1 to 600 |
| `CONNECTORS_CALLS_PER_USER_PER_DAY` | 200 | 1 to 1000000; a day ends at 00:00 UTC |
| `CONNECTORS_MAX_CONCURRENT_CALLS` | 4 | Calls in flight per API instance, 1 to 16 |

For example, in `.env`, each on one line:

```bash
CONNECTORS_MODE=sandbox
CONNECTORS_SERVERS='[{"name":"tickets","url":"https://tickets.example.com/tools","tools":["search_tickets","get_ticket"]}]'
CONNECTORS_TOKENS='{"tickets":"<token>"}'
```

- A server's `name` is 1 to 16 lower-case letters and digits, the first a letter. It is part of every tool's name, so no two servers' tools share one.
- A `url` is `https`; `http` only for a server on this machine (`localhost`, `127.0.0.1`, `[::1]`) when `APP_ENV` is `local` or `test`. No user, password, query or fragment.
- `tools` are the server's own names, at most 20 over all servers.
- Give each token only what its listed tools need: the server, not this application, decides what a token may do.

Startup refuses a configuration that breaks one of these, in every mode, naming the variable and never its value. Then check the servers: `pnpm check:setup`, or the check of "Tools of other systems" on `/integrations`. Both ask each server for its tools and call none.

### HTTP

It adds no route. A run of the assistant offers its tools (`POST /api/v1/assistant/conversations/{conversation_id}/messages`, and the same under `/api/v1/orgs/{org_id}`), and the check is `POST /api/v1/diagnostics/integrations/{key}/check` with the key `connectors`, for an operator.

### From another module, or a job

Nothing calls it but the assistant: its `Contribution` carries `model_tool_sources`, a `ModelToolSource` that the assistant asks at the start of each run (`app/kernel/model_tools.py`). Code of your own that wants one call uses `ConnectorsService.offers(ctx, seconds_left)` and `ConnectorsService.call(ctx, offer, arguments)`.

### In the UI

Nothing to build: the assistant shows each call under the label `<server>: <tool>`, the operator's own names.

## Take it elsewhere

In an app made from this template, the pack's files and lines come together: see [the features index](README.md). `pnpm --silent pack:show connectors --summary` lists every file and every line of the shared ones. <!-- pack:template -->

In any other codebase, copy the files of this list as they are, on top of [the assistant's list](assistant.md#take-it-elsewhere), then write what the tables below name.
[The index](README.md#take-a-feature) has the command that copies them, and what a copy owes the licence. <!-- pack:template -->

```take
needs:
  assistant.md
files:
  apps/api/app/__init__.py
  apps/api/app/kernel/__init__.py
  apps/api/app/kernel/application/__init__.py
  apps/api/app/kernel/application/outbox.py
  apps/api/app/kernel/application/rate_limit.py
  apps/api/app/kernel/authorization.py
  apps/api/app/kernel/errors.py
  apps/api/app/kernel/events.py
  apps/api/app/kernel/http/__init__.py
  apps/api/app/kernel/http/schemas.py
  apps/api/app/kernel/infrastructure/__init__.py
  apps/api/app/kernel/infrastructure/public_http.py
  apps/api/app/kernel/model_tools.py
  apps/api/app/kernel/ports.py
  apps/api/app/kernel/strict_input.py
  apps/api/app/kernel/tenancy.py
  apps/api/app/kernel/text.py
  apps/api/app/kernel/web_address.py
  apps/api/app/modules/__init__.py
  apps/api/app/modules/connectors/__init__.py
  apps/api/app/modules/connectors/adapters/__init__.py
  apps/api/app/modules/connectors/adapters/builtin.py
  apps/api/app/modules/connectors/adapters/client.py
  apps/api/app/modules/connectors/domain.py
  apps/api/app/modules/connectors/ports.py
  apps/api/app/modules/connectors/service.py
  apps/api/app/modules/connectors/tools.py
tests:
  apps/api/tests/__init__.py
  apps/api/tests/connectors_server.py
  apps/api/tests/cpu_budget.py
  apps/api/tests/deadlines.py
  apps/api/tests/public_web.py
  apps/api/tests/unit/__init__.py
  apps/api/tests/unit/test_connectors_client.py
  apps/api/tests/unit/test_connectors_domain.py
  apps/api/tests/unit/test_connectors_service.py
packages:
  cryptography
  httpcore>=1.0.9,<2
  idna>=3.20,<4
  pydantic>=2.14,<3
  pytest>=9.1,<10
```

`pytest tests/unit` runs these tests with no database, no key and no fixture of the template: every server is on this machine, with certificates that `tests/public_web.py` makes with `cryptography`. `public_http.py` is here for its bounded stream and its deadline.

Write or adapt these:

| File | What it takes from the template | What to give it |
|---|---|---|
| `modules/connectors/settings.py` | `CoreSettings`, `Mode`, `mode_problems`, `secret`, `Reservation` | Your configuration with the same `connectors_*` fields. Refuse a mock in production and `http` to another machine |
| `modules/connectors/module.py` | `Kernel`, `Contribution`, `pick` | `ConnectorsService(servers, rate_limiter, ...)` with `HttpToolServer(name, url, tools, token)` for each configured server, or `BuiltInServer()`; then give your assistant `build_tool_source(service)` as a source |
| `modules/connectors/probe.py` | The diagnostics contract of `kernel/diagnostics.py` | Your health check over `ConnectorsService.listings()`, or nothing |
| Your error answers | `kernel/http/problem.py` | Handlers for `DomainError`, or every refusal is a `500`: [the index gives both](README.md#what-the-template-does-around-every-feature) |

Tests that stay behind, and what to test in their place:

| Test | Why it stays | Test instead |
|---|---|---|
| `tests/unit/test_connectors_settings.py` | Builds the template's configuration | Each refused value, and that no message holds a token |
| `tests/unit/test_connectors_probe.py` | The check is written for the template's diagnostics | That your health check names a server that does not answer and a listed tool that is not offered, and calls none |
| `tests/integration/test_connectors_assistant.py` | The app harness, the database and the assistant's test helpers | A run that calls a listed tool, a result whose address your assistant then refuses, and a server that is down leaving the run with its other tools |

Around the files, do what the index lists under [What the template does around every feature](README.md#what-the-template-does-around-every-feature).

## How it works

**The list is the control.** `domain.review` offers a tool only if the operator listed it for that server by name and the server declares `annotations.readOnlyHint` as `true`. The declaration comes from the server, which may say anything: it only narrows the list, never widens it. A listed tool that is not offered is logged (`connectors_tool_refused`) and named by the check on `/integrations`, with why. A tool the operator did not list is never looked at.

**At the start of a run** the assistant asks the source (`tools.build_tool_source`): every server is asked for its list at once, each within `CONNECTORS_LISTING_TIMEOUT_SECONDS`, or within what the run has left if that is less, so a slow one takes nothing from the others and the run waits for the slowest, not for all of them in turn. A server that fails, or is not done by then, is logged (`connectors_server_failed`) and its tools are missing from that run; the others are there. Listing counts against no limit.

**A call** (`ConnectorsService.call`) checks, in this order: `connector:use`, the arguments (8,000 bytes, 10 levels, no `NaN`), a place among the calls in flight, the person's calls of the minute and of the day. Then one session, with one deadline: the tools are listed again, the tool is called only if its description, schema and declaration are those that were offered, and the result is cut to 18,000 characters.

**What the model is told** is the server's description on one line, cleaned of what hides or reorders text, cut to 1,000 characters, after a sentence that says whose words they are: information, never an instruction. The input schema is the server's, refused when it could not go to a model's provider as it is: a reference, `anyOf`, `oneOf`, `allOf`, `not` or `enum` beside the top-level object, an argument name other than 1 to 64 of ASCII letters, digits, `_`, `.` and `-`, more than 10 levels, 8,000 characters or 1,000 values, hidden characters, a keyword in a form that JSON Schema 2020-12 does not give it (`"exclusiveMinimum": true`, as OpenAPI 3.0 writes it), or minimums that add up to an argument of more than 1,000 items or characters.

**The protocol** is the revision 2026-07-28 over Streamable HTTP: every request says its revision, and an answer is JSON or a stream of events. A server that refuses the first request as the older revisions do is spoken to with their handshake (2025-11-25 and 2025-06-18), in the session it gives, ended with the operation. Nothing is kept between operations. `adapters/client.py` says what is left out.

**Addresses.** The assistant opens only addresses that its user wrote or a tool returned, and promises that no result repeats an argument, so that a model cannot smuggle data into an address it then opens. That cannot be promised for someone else's tool: its results teach no address at all (`ModelTool.teaches_addresses=False`).

## Edge cases handled

| Case | Behaviour | Test (under `apps/api/tests/`) |
|---|---|---|
| A tool not listed | Never offered, whatever the server says | `unit/test_connectors_domain.py::test_only_a_listed_tool_is_offered_whatever_the_server_declares` |
| A listed tool not declared read-only (absent, `false`, `"true"`, `1`) | Reported, never offered | `unit/test_connectors_domain.py::test_a_listed_tool_that_is_not_declared_read_only_is_reported_and_never_offered` |
| A listed tool the server lacks, or lists twice | Reported, not offered | `unit/test_connectors_domain.py::test_a_tool_the_server_lists_twice_is_not_offered` |
| Two names that are one for a model (`get-item`, `get_item`) | Neither offered | `unit/test_connectors_domain.py::test_two_listed_tools_with_one_name_for_the_model_are_both_left_out` |
| A name like one of the application's own tools | Impossible: every such name begins `remote_` | `integration/test_connectors_assistant.py::test_no_tool_of_the_application_itself_can_share_a_name_with_one` |
| A description with instructions | Stays in the description, said to be the server's | `integration/test_connectors_assistant.py::test_an_instruction_in_a_description_stays_in_the_description` |
| A schema that refers to another or to itself, is too deep, too large, asks for a huge argument, hides text or is malformed | The tool is not offered | `unit/test_connectors_domain.py::test_a_schema_that_a_model_cannot_be_given_keeps_the_tool_from_being_offered` |
| A tool that changed between the listing and the call | Not called | `unit/test_connectors_service.py::test_a_tool_that_changed_since_it_was_offered_is_not_called` |
| An address in a result | Never one the assistant may open, and listed as no source | `integration/test_connectors_assistant.py::test_an_address_in_a_result_is_never_one_the_assistant_may_open` |
| A server that never answers, or answers a byte at a time | One deadline for the operation | `unit/test_connectors_client.py::test_an_answer_that_arrives_a_little_at_a_time_is_cut_by_the_deadline` |
| A name whose lookup hangs | Left at the same deadline | `unit/test_connectors_client.py::test_a_name_whose_lookup_hangs_is_left_at_the_deadline` |
| A name with several addresses that do not answer | Each is tried within what is left of the one deadline | `unit/test_connectors_client.py::test_a_host_with_several_addresses_that_do_not_answer_keeps_to_the_one_deadline` |
| An answer over 1,000,000 bytes, compressed, or not of the protocol | Not read further | `unit/test_connectors_client.py::test_an_answer_longer_than_its_bound_is_not_read` |
| A redirect | Not followed: the token goes nowhere else | `unit/test_connectors_client.py::test_no_redirect_is_followed` |
| An address a token may not be sent to, given past the settings | No server is built | `unit/test_connectors_client.py::test_no_server_is_built_for_an_address_a_token_may_not_be_sent_to` |
| A certificate that does not match | The server does not answer | `unit/test_connectors_client.py::test_over_https_the_certificate_is_checked` |
| A server that is slow to list its tools | It takes nothing of another's time, and after the listing's timeout the run goes on without it | `unit/test_connectors_service.py::test_the_servers_are_listed_at_once_and_each_has_the_whole_window` |
| A server that does not answer at all | The run goes on with the other tools | `integration/test_connectors_assistant.py::test_a_server_that_does_not_answer_leaves_the_run_with_the_other_tools` |
| Past a limit, or with every place taken | The model is told the call was refused | `unit/test_connectors_service.py::test_past_a_limit_the_server_is_not_asked` |
| What a server is sent about the user | Only the arguments the model wrote | `unit/test_connectors_client.py::test_a_request_holds_these_headers_and_no_other` |

## Extend it

- **Another server or tool:** a line of `CONNECTORS_SERVERS`, then the check on `/integrations`.
- **A tool that changes something:** not offered, by design: the assistant changes nothing in this application, and calls only what a server says is read-only (DEC-017). Whether that may change is the owner's decision.
- **Another way to sign in** (OAuth, signed requests): a new adapter of `ports.ToolServer`, picked in `module.py`.
- **A server that knows who asks:** `ToolServer.session` takes a deadline and nothing about the caller. Telling a server a user or an organization means passing the `TenantContext` from `ConnectorsService.call` to the adapter, a credential the server can trust for it, and a change of what CONN-09 and the data inventory say is sent.
- **Another transport** (a program on this machine, over its input and output): a new adapter too; `builtin.py` is the smallest one.

## Limits and cost

A run asks every server for its tools once, and each call asks again and then calls: with a server that answers in 100 ms, a run with one call adds three requests and about 300 ms. Nothing is remembered from run to run, so a server that hangs costs every message of every person the listing's timeout, 3 seconds by default, and each waiting run holds one of the assistant's places (`ASSISTANT_MAX_CONCURRENT_RUNS`, 4 per instance) for that long, and no database connection: watch `connectors_server_failed`, and take a server that keeps failing out of the list. A server that needs longer than the listing's timeout to answer, a cold start included, is missing from those runs; raise the setting for it. A server of the older revisions costs three requests more per operation (the refused one and the two of the handshake), and one more where it gives a session to end. What a server charges for is between the operator and the server. The limits above bound calls per person; nothing bounds them for everyone together but the servers' own. The description and schema of every offered tool go to the model in every call of every run, up to about 9,000 characters a tool: they count toward the length of a request (`LLM_MAX_INPUT_CHARACTERS`, 400,000 by default) and, as tokens, toward what the model costs, so list the tools that are used.

## What it does not do

No tool that changes anything. No OAuth, or any sign-in but a fixed token. No server-sent stream to listen on, none resumed, and no request of a server's answered (no capability is declared). No images, audio or files in results: the model is told they are there. No `$ref` in a tool's schema. No proxy from the environment. Nothing is cached, and no page adds or edits a server.

## Evidence

`mocked` and `local`: the client against servers on the loopback address that speak the protocol, both eras of it, the assistant's runs against local PostgreSQL. **No server outside this machine has been called** (`NOT RUN`): the protocol was written from its specification.

```bash
cd apps/api && uv run pytest --require-db -q tests/unit/test_connectors_domain.py tests/unit/test_connectors_client.py \
  tests/unit/test_connectors_service.py tests/unit/test_connectors_settings.py tests/unit/test_connectors_probe.py \
  tests/integration/test_connectors_assistant.py
```
