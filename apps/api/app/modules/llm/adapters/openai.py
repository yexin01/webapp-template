"""OpenAI's Responses API (LLM-16). Its wire format and errors stay here (ARCH-04).

From OpenAI's API reference (read 2026-12-22; not exercised against an account here): ``POST /v1/responses`` with a
bearer key; ``store: false`` keeps nothing on their side, so the output items (with a reasoning item's
``encrypted_content``, which is included by default) are sent back as they came; the system text is
``instructions``; a tool call is a ``function_call`` item with its arguments as a string, its result a
``function_call_output`` item; structured output is ``text.format``, strict only for a subset of JSON Schema;
``max_output_tokens`` counts reasoning tokens and is at least 16; a used-up balance or spend limit is a ``429``
with its own ``code``; ``status`` is ``completed``, ``incomplete`` or ``failed``.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Sequence
from typing import Any

from app.modules.llm.adapters.errors import (
    ReportedError,
    provider_error,
)
from app.modules.llm.adapters.http import (
    BrokenAnswerError,
    Call,
    HttpChatModel,
    ServerSentEvent,
    event_data,
    joined,
    tool_output,
)
from app.modules.llm.adapters.translate import (
    Text,
    as_dict,
    as_list,
    as_str,
    forced_tool,
    json_words,
    strict_schema,
    tokens,
    tool_arguments,
    whole_characters,
)
from app.modules.llm.domain import (
    ChatRequest,
    ChatResult,
    Completed,
    Message,
    ModelEvent,
    StopReason,
    TextDelta,
    ToolCall,
    ToolResult,
    Usage,
)

_MIN_OUTPUT_TOKENS = 16  # fewer is refused
_INCOMPLETE = {"max_output_tokens": StopReason.MAX_TOKENS, "content_filter": StopReason.REFUSAL}


class OpenAIProvider(HttpChatModel):
    name = "openai"
    request_id_header = "x-request-id"
    default_base_url = "https://api.openai.com"

    def _path(self) -> str:
        return f"/v1/models/{self._model}"

    def _call(self, request: ChatRequest, *, stream: bool, without: frozenset[str]) -> Call:
        carries: set[str] = set()
        words: list[str] = []
        body: dict[str, Any] = {"model": self._model, "input": self._input(request.messages), "store": False}
        if request.max_output_tokens is not None:
            body["max_output_tokens"] = max(request.max_output_tokens, _MIN_OUTPUT_TOKENS)
        if request.tools:
            # Left out, OpenAI turns strict mode on by itself and then sends ``null`` for an optional parameter.
            body["tools"] = [
                {"type": "function", "name": t.name, "description": t.description, "parameters": dict(t.input_schema)}
                | {"strict": False}
                for t in request.tools
            ]
            choice, carried, said = forced_tool(request.tool_choice, without)
            carries |= carried
            words += [said] if said else []
            body["tool_choice"] = choice.value
        if request.output_schema is not None:
            if "schema" in without:
                words.append(json_words(request.output_schema))
            else:
                strict = strict_schema(request.output_schema)
                schema = strict if strict is not None else dict(request.output_schema)
                body["text"] = {
                    "format": {"type": "json_schema", "name": "answer", "schema": schema, "strict": strict is not None}
                }
                carries.add("schema")
        if request.temperature is not None and "temperature" not in without:
            body["temperature"] = request.temperature
            carries.add("temperature")
        if system := joined(request.system, *words):
            body["instructions"] = system
        if stream:
            body["stream"] = True
        return Call("/v1/responses", body, frozenset(carries))

    def _input(self, messages: Sequence[Message]) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for message in messages:
            own = self._own_content(message)
            if own is not None:
                items += own
                continue
            items += [
                {
                    "type": "function_call_output",
                    "call_id": part.call_id,
                    "output": tool_output(part.content, part.is_error),
                }
                for part in message.parts
                if isinstance(part, ToolResult)
            ]
            if message.text:
                items.append({"type": "message", "role": message.role.value, "content": message.text})
            items += [
                {
                    "type": "function_call",
                    "call_id": call.id,
                    "name": call.name,
                    "arguments": json.dumps(dict(call.arguments), ensure_ascii=False),
                }
                for call in message.tool_calls
            ]
        return items

    def _answer(self, data: dict[str, Any]) -> ChatResult:
        if data.get("error") or data.get("status") == "failed":
            raise ReportedError(provider_error(None, {"error": data.get("error")}), _usage(as_dict(data.get("usage"))))
        words: list[str] = []
        refused: list[str] = []
        for item in map(as_dict, as_list(data.get("output"))):
            for part in map(as_dict, as_list(item.get("content")) if item.get("type") == "message" else []):
                if part.get("type") == "output_text":
                    words.append(as_str(part.get("text")))
                elif part.get("type") == "refusal":
                    refused.append(as_str(part.get("refusal")))
        return self._built(data, as_list(data.get("output")), "".join(words + refused), refused=bool(refused))

    def _built(self, response: dict[str, Any], items: list[Any], text: str, *, refused: bool) -> ChatResult:
        status = as_str(response.get("status"))
        if status not in ("completed", "incomplete"):
            raise BrokenAnswerError("unfinished")
        reason = StopReason.END
        if status == "incomplete":
            why = as_str(as_dict(response.get("incomplete_details")).get("reason"))
            reason = _INCOMPLETE.get(why, StopReason.OTHER)
        if refused:
            reason = StopReason.REFUSAL
        calls: list[ToolCall] = []
        for item in map(as_dict, items):
            if item.get("type") == "function_call":
                arguments, malformed = tool_arguments(item.get("arguments"), cut=reason is StopReason.MAX_TOKENS)
                if malformed or not item.get("arguments"):
                    item["arguments"] = "{}"  # what goes back has to be an object
                calls.append(ToolCall(as_str(item.get("call_id")), as_str(item.get("name")), arguments, malformed))
        return self._chat_result(
            text=whole_characters(text),
            calls=calls,
            reason=reason,
            usage=_usage(as_dict(response.get("usage"))),
            content=items,
        )

    def _events(self, events: Iterator[ServerSentEvent]) -> Iterator[ModelEvent]:
        items: dict[int, dict[str, Any]] = {}
        text = Text()
        refused = False
        for event in events:
            data = event_data(event)
            kind = data.get("type")
            if kind in ("response.output_text.delta", "response.refusal.delta"):
                refused = refused or kind == "response.refusal.delta"
                if passed := text.add(as_str(data.get("delta"))):
                    yield TextDelta(passed)
            elif kind == "response.output_item.done":
                index = data.get("output_index")
                items[index if isinstance(index, int) else len(items)] = as_dict(data.get("item"))
            elif kind in ("response.completed", "response.incomplete"):
                response = as_dict(data.get("response"))
                if rest := text.end():
                    yield TextDelta(rest)
                done = [items[i] for i in sorted(items)] or as_list(response.get("output"))
                yield Completed(self._built(response, done, text.value, refused=refused))
                return
            elif kind == "response.failed":
                failed = as_dict(data.get("response"))
                usage = _usage(as_dict(failed.get("usage")))
                raise ReportedError(provider_error(None, {"error": failed.get("error")}), usage)
            elif kind == "error":
                raise ReportedError(provider_error(None, {"error": data.get("error") or {**data, "type": ""}}))
        raise BrokenAnswerError("cut")


def _usage(usage: dict[str, Any]) -> Usage:
    cached = as_dict(usage.get("input_tokens_details")).get("cached_tokens")
    return Usage(tokens(usage.get("input_tokens")), tokens(usage.get("output_tokens")), tokens(cached))
