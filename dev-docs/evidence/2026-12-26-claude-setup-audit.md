# Evidence: The Claude and Agent Setup against the Newest Models (2026-12-26)

| Field | Value |
|---|---|
| Scope | What in this repository calls Claude or is written for agents, at `b707dea9`: the Anthropic adapter and the services over it (`llm`), the assistant's instructions, loop and tools, the knowledge base's answers, the MCP endpoint, the factory's table of models, and the files agents read (`AGENTS.md`, `apps/web/AGENTS.md`, the adopter's `AGENTS.md`, `llms.txt`). Not the owner's own Claude Code settings, which are outside the repository and were not read |
| Why | The owner asked to make sure that all of it works and is tuned for the new models |
| Method | Anthropic's guides for its API, for moving to a newer model and for auditing prompts and agent loops (the `claude-api` skill of Claude Code, its copy of 2026-12-10), and its public pages on models, prices, effort and data retention (read 2026-12-25 and 2026-12-26), held against each request the adapter builds, each prompt and each tool's description. What was missing was shown by failing tests before it was written |
| Environment | macOS 26.6 (Apple M5, 10 CPUs, 16 GB, shared with other work), Node 25.8.2, pnpm 10.34.9, Python 3.12.13, PostgreSQL 17.12 with pgvector 0.8.7 from `pnpm db:up` at `127.0.0.1:54329`. No `.env` in the working tree |
| Integration mode | `mocked` (loopback stubs in the shape of Anthropic's reference) and `local`. **No Claude model was called**: nothing here is `sandbox` or `live` |
| Remote actions | None. Reads only: Anthropic's public documentation |

`mocked`, `local` and `NOT RUN` mean what [the review's record](2026-12-25-adversarial-review.md#labels) says.

## What was missing or wrong, and what stands now

| Found | Now |
|---|---|
| **No request could say how much a Claude model thinks.** Claude Opus 5.6 and Sonnet 5.6 always think and refuse the older controls (a budget of tokens, switching it off). The level of effort is what is left to steer cost, speed and depth, and it was never sent | `LLM_EFFORT` for the app and `effort` on one request, sent as `output_config.effort`. Empty by default, so nothing changes until somebody sets it. A model that takes no effort, or not that level, is asked without it from then on; with another provider the setting stops the start ([ADR-0009, R16](../adr/0009-toolkit-features.md#what-the-check-of-2026-12-26-added)) |
| **The knowledge base could lose its citations.** Its instructions forbade Markdown and said nothing of the numbers in square brackets. Anthropic says that Claude Sonnet 5.6 follows such rules so closely that one against markup can stop its citations | The rule says that the numbers stay, and how to write a list without Markdown. That a model dropped them was not observed |
| **The guides named no current Claude model.** Nor did they say that Claude Opus 5.6 is refused to an account with zero data retention, which the log shows as a `400` with no reason | [Claude models](../../docs/features/llm.md#claude-models): the names and what each is for, thinking and the room it needs, the levels of effort, the retention rule and what its refusal looks like here |
| **The price of a cached token** was given as "about a tenth" | A tenth or less: a twentieth with Claude Opus and Sonnet 5.6 |
| **Two answers of the new models had no test of their own:** a schema the API gave up on (`schema_enforcement_failed`), through to the second question, and the refusal for want of data retention | Tested. Both were already handled |

## What fits the new models as it was

| Part | What the new models ask for | What the code does |
|---|---|---|
| Thinking | No budget of tokens, no switching off | Sends no `thinking` field |
| `temperature` | Refused | No feature names one. One that a caller names is left out once a model has refused it |
| A forced tool | Refused | The request goes again with the choice left to the model. No feature forces one |
| Thinking blocks | Sent back as they came, after the same system text, tools and messages, or the request is refused | Within one run the assistant only adds messages, and sends the blocks back unchanged. From one message of the user to the next it sends none |
| A declined request | A `200` that says `refusal` | Shown as declined; the assistant does not send that turn again |
| A schema the API gave up on | A `200` that is billed, to be thrown away | Thrown away, no tool of it run, and asked for once more |
| Prompt cache | Works from 512 tokens on | Asked for with every request that offers tools. Nothing is read back from one message of the user to the next, because the system text holds a mark drawn at random for each run, which keeps other people's text apart from instructions (AST-04). The protection was kept |
| API version | `2026-10-21` is current, `2023-06-01` still works | `2023-06-01`, for the reason the adapter gives |
| Instructions and tool descriptions | What a tool returns and when to use it; no rules against an older model's habits | Written so, except the citation rule above |
| MCP endpoint | The protocol's revision 2026-07-28 | That revision |
| The factory's models | Current names | Current. Its levels of effort are a question below |
| `AGENTS.md` files, `llms.txt` | Facts and real limits, not advice for an older model | Written so; nothing was changed but the list of records |

## Considered, and left as it is

- **Anthropic's SDK in place of plain HTTP.** Anthropic's guide prefers it. The template calls five providers the same way, and that choice is the owner's (ADR-0009, F4).
- **How much the other four providers' models think.** Not asked for here, and their documentation was not read for it.
- **A level of effort for each feature, and a longer limit for answers.** Both have to be measured on real questions, which needs a key.
- **Anthropic's strict tools and its early streaming of tool arguments.** A tool's arguments are checked here before it runs, and no call runs before it is whole.

## Checks

`local`, providers `mocked`.

| Run | Result |
|---|---|
| The new tests, before the code was written | 36 failed, as they should |
| The new code broken in 14 ways, one at a time | The tests caught 13. The last was a part that did nothing, and it was removed |
| `pnpm verify` and two selections, together with the updates of the same day | [The record of the updates](2026-12-26-dependency-updates.md#checks). An app without the language models (`no-llm`) keeps no trace of the new setting |

## Raised for the owner

| Area | Question | What stands |
|---|---|---|
| Language models | R16, the length of an answer, and a second model for a declined request: [ADR-0009, "Open for the owner"](../adr/0009-toolkit-features.md#open-for-the-owner), items 1 and 5 | As built; neither of the two |
| Factory | Anthropic advises to start Claude Opus 5.6 and Sonnet 5.6 at `medium`, and to use `max` only where a gain was measured. The factory's table has Opus at `high` for the planner, the reviewers and the retro and at `max` for the verifiers, and Sonnet at `high` for the builders and fixers. Try lower levels in its first runs? | The table the owner confirmed (ADR-0008, PC-2) |

## Not run, and not verified

- **No Claude model was called.** `pnpm check:setup` with `LLM_MODE=sandbox`, `pnpm verify:sandbox` and any answer of a real model: NOT RUN. They need a key and the owner's word.
- So these were not observed: that Anthropic takes an effort beside a schema; how an older model words the refusal of one; what a lower level does to the answers of the assistant or the knowledge base; that Claude Sonnet 5.6 cites under the new rule; whether the check passes for an account that Claude Opus 5.6 refuses.
