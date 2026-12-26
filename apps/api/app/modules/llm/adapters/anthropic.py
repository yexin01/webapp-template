"""Anthropic's Messages API (LLM-16). Its wire format and errors stay here (ARCH-04).

From Anthropic's API reference (read 2026-12-22; not exercised against an account here): ``POST /v1/messages`` with
``x-api-key`` and ``anthropic-version: 2023-06-01``; ``max_tokens`` is required; tool results are
``tool_result`` blocks of the next user message, all of them in one message, before any text; structured output is
``output_config.format`` and takes a subset of JSON Schema; recent models refuse a forced ``tool_choice`` and some
refuse ``temperature``; ``input_tokens`` leaves out what was read from or written to the cache; a ``thinking`` block
is sent back as it came, signature included, while a tool loop goes on; ``529`` means overloaded; a user-set spend
limit is a ``400`` whose message says the usage limit was reached, a plan's is ``429`` with an ``error_code``.

A top-level ``cache_control`` has the API cache the request as far as its end (automatic caching), so that the next
request that begins the same way reads it at a tenth of the price or less, where writing it costs a quarter more. Only a
request that lets the model call a tool is followed by one that does. Amazon Bedrock's ``bedrock-runtime`` refuses the
field (``400``): the request then goes without it, from then on.

``output_config.effort`` says how much the model thinks (Anthropic's effort page, read 2026-12-25). A model that always
thinks, as Claude Opus 5.6 and Sonnet 5.6 do, takes no other setting for it: a budget of tokens and switching it off
are refused. Left out, the model's own level applies, ``medium`` or ``high``. Older models have fewer levels or none
and refuse the field (``400``): the request then goes without it, from then on.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterator, Sequence
from typing import Any

from app.modules.llm.adapters.errors import (
    ProviderError,
    ReportedError,
    Verdict,
    provider_error,
)
from app.modules.llm.adapters.http import (
    BrokenAnswerError,
    Call,
    HttpChatModel,
    ServerSentEvent,
    event_data,
)
from app.modules.llm.adapters.translate import (
    Growing,
    Text,
    anthropic_schema,
    as_dict,
    as_list,
    as_str,
    forced_tool,
    json_words,
    tokens,
    tool_arguments,
    whole_characters,
)
from app.modules.llm.domain import (
    ChatRequest,
    ChatResult,
    Completed,
    Counted,
    Message,
    ModelEvent,
    StopReason,
    TextDelta,
    TextPart,
    ToolCall,
    ToolChoice,
    ToolResult,
    Usage,
)

# Only for a request that names no limit, which the service never sends: the API requires one.
_DEFAULT_MAX_TOKENS = 8_192
_CALL_ID = re.compile(r"[a-zA-Z0-9_\-]+")
_CHOICES = {ToolChoice.AUTO: "auto", ToolChoice.NONE: "none", ToolChoice.REQUIRED: "any"}
_STOPS = {
    "end_turn": StopReason.END,
    "stop_sequence": StopReason.END,
    "tool_use": StopReason.TOOL_USE,
    "max_tokens": StopReason.MAX_TOKENS,
    "model_context_window_exceeded": StopReason.MAX_TOKENS,
    "refusal": StopReason.REFUSAL,
}
# The structured output could not be enforced: the reference says to discard the answer and run none of its tools.
_DISCARD = "schema_enforcement_failed"
_SPEND_CODES = ("enforced_spend_limit_reached", "contract_spend_limit_reached")
_SPEND_MESSAGE = (
    "You have reached your specified API usage limits",
    "You have reached your specified workspace API",
    "Your credit balance is too low",  # a 400 users report; the errors page documents only 402 for it
)


class AnthropicProvider(HttpChatModel):
    name = "anthropic"
    request_id_header = "request-id"
    default_base_url = "https://api.anthropic.com"
    retried_statuses = frozenset({429, 503, 529})

    def headers(self, api_key: str) -> dict[str, str]:
        """``anthropic-version: 2023-06-01``. The API's current version is ``2026-10-21`` (since that date, its name;
        Anthropic's versioning page, read 2026-12-22), under which any ``temperature``, ``top_p`` or ``top_k`` is a
        ``400`` on every model. The older one still works and is kept, so that ``temperature`` reaches the models that
        take it. Moving means sending Anthropic no ``temperature``, and no ``document`` block in the model's turn or
        citation in a user's text (this adapter sends neither)."""
        return {"x-api-key": api_key, "anthropic-version": "2023-06-01"}

    def _path(self) -> str:
        return f"/v1/models/{self._model}"

    def _call(self, request: ChatRequest, *, stream: bool, without: frozenset[str]) -> Call:
        """A thinking block is bound to the system text, the tools and every message before it, so nothing this adapter
        adds goes into those: a forced tool that is refused is left to the model, and a schema asked for in words is
        added after the last message, whose answer then keeps nothing to replay."""
        carries: set[str] = set()
        said: str | None = None
        messages = self._messages(request.messages)
        body: dict[str, Any] = {
            "model": self._model,
            "max_tokens": request.max_output_tokens or _DEFAULT_MAX_TOKENS,
            "messages": messages,
        }
        output: dict[str, Any] = {}
        if request.effort is not None and "effort" not in without:
            output["effort"] = request.effort.value
            carries.add("effort")
        if request.output_schema is not None:
            schema = None if "schema" in without else anthropic_schema(request.output_schema)
            if schema is None:
                said = json_words(request.output_schema)
            else:
                output["format"] = {"type": "json_schema", "schema": schema}
                carries.add("schema")
        if output:
            body["output_config"] = output
        if said and messages:  # a request ends with the user's message: after the tool results in it
            messages[-1]["content"].append({"type": "text", "text": said})
        if request.tools:
            body["tools"] = [
                {"name": t.name, "description": t.description, "input_schema": dict(t.input_schema)}
                for t in request.tools
            ]
            choice, carried, _words = forced_tool(request.tool_choice, without)
            carries |= carried
            body["tool_choice"] = {"type": _CHOICES[choice]}
            # The last step of a loop calls no tool, and its other ``tool_choice`` reads no message back from the
            # cache: it would pay for writing what nobody reads.
            if request.tool_choice is not ToolChoice.NONE and "cache_control" not in without:
                body["cache_control"] = {"type": "ephemeral"}
                carries.add("cache_control")
        if request.system:
            body["system"] = request.system
        if request.temperature is not None and "temperature" not in without:
            body["temperature"] = request.temperature
            carries.add("temperature")
        if stream:
            body["stream"] = True
        return Call("/v1/messages", body, frozenset(carries), keeps_content=said is None)

    def _messages(self, messages: Sequence[Message]) -> list[dict[str, Any]]:
        turns: list[dict[str, Any]] = []
        for message in messages:
            own = self._own_content(message)
            blocks = list(own) if own is not None else _blocks(message)
            if not blocks:
                continue  # an empty answer: the API refuses a message without content
            if turns and turns[-1]["role"] == message.role.value:
                turns[-1]["content"] += blocks
            else:
                turns.append({"role": message.role.value, "content": blocks})
        return turns

    def _answer(self, data: dict[str, Any]) -> ChatResult:
        if data.get("type") == "error":
            raise ReportedError(provider_error(None, data))
        blocks = as_list(data.get("content"))
        stop = as_str(data.get("stop_reason"))
        if not stop:
            raise BrokenAnswerError("no_stop_reason")
        return self._built(blocks, stop, as_dict(data.get("usage")), {})

    def _built(self, blocks: list[Any], stop: str, usage: dict[str, Any], streamed: dict[int, str]) -> ChatResult:
        """The answer of the content ``blocks``; ``streamed`` holds, by block, the arguments that arrived in pieces."""
        cut = _STOPS.get(stop) is StopReason.MAX_TOKENS
        text: list[str] = []
        calls: list[ToolCall] = []
        for index, block in enumerate(map(as_dict, blocks)):
            if block.get("type") == "text":
                text.append(as_str(block.get("text")))
            elif block.get("type") == "tool_use":
                arguments, malformed = tool_arguments(streamed.get(index, block.get("input")), cut=cut)
                if index in streamed:
                    block["input"] = arguments  # what goes back has to be an object
                calls.append(ToolCall(as_str(block.get("id")), as_str(block.get("name")), arguments, malformed))
        reason = _STOPS.get(stop, StopReason.OTHER)
        content: list[Any] | None = blocks
        if stop == _DISCARD:
            calls, content = [], None
        return self._chat_result(
            text=whole_characters("".join(text)), calls=calls, reason=reason, usage=_usage(usage), content=content
        )

    def _events(self, events: Iterator[ServerSentEvent]) -> Iterator[ModelEvent]:
        blocks: dict[int, dict[str, Any]] = {}
        pieces: dict[int, list[str]] = {}
        usage: dict[str, Any] = {}
        stop = ""
        text, grown = Text(), Growing()
        for event in events:
            data = event_data(event)
            kind, index = data.get("type"), data.get("index")
            index = index if isinstance(index, int) else 0
            if kind == "message_start":
                usage.update(as_dict(as_dict(data.get("message")).get("usage")))
                if usage:  # said before any word of the answer: what a stream stopped early is counted by
                    yield Counted(_usage(usage))
            elif kind == "content_block_start":
                blocks[index] = dict(as_dict(data.get("content_block")))
                if blocks[index].get("type") == "tool_use":
                    pieces[index] = []
            elif kind == "content_block_delta":
                delta = as_dict(data.get("delta"))
                block = blocks.setdefault(index, {"type": "text", "text": ""})
                if delta.get("type") == "text_delta":
                    piece = as_str(delta.get("text"))
                    grown.add(block, "text", piece)
                    if passed := text.add(piece):
                        yield TextDelta(passed)
                elif delta.get("type") == "input_json_delta":
                    pieces.setdefault(index, []).append(as_str(delta.get("partial_json")))
                elif delta.get("type") == "thinking_delta":
                    grown.add(block, "thinking", as_str(delta.get("thinking")))
                elif delta.get("type") == "signature_delta":
                    grown.add(block, "signature", as_str(delta.get("signature")))
            elif kind == "message_delta":
                stop = as_str(as_dict(data.get("delta")).get("stop_reason")) or stop
                if said := {k: v for k, v in as_dict(data.get("usage")).items() if v is not None}:
                    usage.update(said)
                    yield Counted(_usage(usage))
            elif kind == "message_stop":
                if not stop:
                    raise BrokenAnswerError("no_stop_reason")
                if rest := text.end():
                    yield TextDelta(rest)
                grown.join()
                ordered = sorted(blocks)
                streamed = {n: "".join(pieces[i]) for n, i in enumerate(ordered) if i in pieces}
                yield Completed(self._built([blocks[i] for i in ordered], stop, usage, streamed))
                return
            elif kind == "error":
                raise ReportedError(provider_error(None, data), _usage(usage))
        raise BrokenAnswerError("cut")

    def _verdict(self, error: ProviderError) -> Verdict:
        if as_dict(error.details).get("error_code") in _SPEND_CODES or error.message.startswith(_SPEND_MESSAGE):
            return Verdict.QUOTA
        if error.status == 529:
            return Verdict.OVERLOADED
        return super()._verdict(error)


def _call_id(call_id: str) -> str:
    """An ID of a call as Anthropic takes it (``^[a-zA-Z0-9_-]+$``). One another provider made is mapped, the same way
    every time, so that a call and its result still meet."""
    if _CALL_ID.fullmatch(call_id):
        return call_id
    return f"toolu_{hashlib.sha256(call_id.encode('utf-8', 'surrogatepass')).hexdigest()[:24]}"


def _blocks(message: Message) -> list[dict[str, Any]]:
    """A message rebuilt from its parts: tool results first, then what was written and asked for, in that order."""
    results: list[dict[str, Any]] = []
    rest: list[dict[str, Any]] = []
    for part in message.parts:
        if isinstance(part, ToolResult):
            failed = {"is_error": True} if part.is_error else {}
            call_id = _call_id(part.call_id)
            results.append({"type": "tool_result", "tool_use_id": call_id, "content": part.content, **failed})
        elif isinstance(part, TextPart):
            if part.text:
                rest.append({"type": "text", "text": part.text})
        else:
            call = {"id": _call_id(part.id), "name": part.name, "input": dict(part.arguments)}
            rest.append({"type": "tool_use", **call})
    return results + rest


def _usage(usage: dict[str, Any]) -> Usage:
    cached = tokens(usage.get("cache_read_input_tokens"))
    written = tokens(usage.get("cache_creation_input_tokens"))
    return Usage(tokens(usage.get("input_tokens")) + written + cached, tokens(usage.get("output_tokens")), cached)
