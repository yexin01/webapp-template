"""The format of OpenAI's chat completions, which Mistral and most compatible servers speak (LLM-16).

A request is ``messages`` with a ``system`` turn, tool calls as ``tool_calls`` of the model's turn and each result
a ``tool`` turn; an answer is ``choices[0]`` with a ``finish_reason``, and a stream is ``chat.completion.chunk``
events ended by ``data: [DONE]``, its ``tool_calls`` arriving in pieces by ``index``. ``mistral.py`` and
``openai_compatible.py`` say where they differ.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Iterator, Mapping, Sequence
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
    Growing,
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
    Counted,
    Message,
    ModelEvent,
    Role,
    StopReason,
    TextDelta,
    ToolCall,
    ToolChoice,
    ToolResult,
    Usage,
)

_DONE = "[DONE]"
_SPACE = re.compile(r"\s*")
_STOPS = {
    "stop": StopReason.END,
    "length": StopReason.MAX_TOKENS,
    "model_length": StopReason.MAX_TOKENS,
    "tool_calls": StopReason.TOOL_USE,
    "content_filter": StopReason.REFUSAL,
}
_FAILED = "error"  # a finish reason that says the generation failed
# Fields of a delta that hold text arriving in pieces, beside ``content``: reasoning some servers send back.
_PIECES = ("reasoning_content", "reasoning")


class ChatCompletionsModel(HttpChatModel):
    """What differs between the servers that speak this format, as class attributes and two methods."""

    completions_path = "/chat/completions"
    limit_field = "max_tokens"
    required_choice = "required"
    asks_for_stream_usage = False  # ``stream_options``, which a server that sends usage anyway may not take
    names_tool_results = False

    def call_id(self, call_id: str) -> str:
        """An ID of a call as this server accepts it; the same for the same ID, so calls and results still meet."""
        return call_id

    def new_call_id(self) -> str:
        """For a server that sends none."""
        return f"call_{uuid.uuid4().hex[:24]}"

    def _call(self, request: ChatRequest, *, stream: bool, without: frozenset[str]) -> Call:
        carries: set[str] = set()
        words: list[str] = []
        body: dict[str, Any] = {"model": self._model}
        if request.max_output_tokens is not None:
            # A server that refused the older name gets the newer one.
            newer = "max_tokens" in without
            body["max_completion_tokens" if newer else self.limit_field] = request.max_output_tokens
            if not newer:
                carries.add("max_tokens")
        if request.tools:
            body["tools"] = [
                {
                    "type": "function",
                    "function": {"name": t.name, "description": t.description, "parameters": dict(t.input_schema)},
                }
                for t in request.tools
            ]
            choice, carried, said = forced_tool(request.tool_choice, without)
            carries |= carried
            words += [said] if said else []
            body["tool_choice"] = self.required_choice if choice is ToolChoice.REQUIRED else choice.value
        if request.output_schema is not None:
            if "schema" in without:
                words.append(json_words(request.output_schema))
            else:
                strict = strict_schema(request.output_schema)
                schema = strict if strict is not None else dict(request.output_schema)
                body["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {"name": "answer", "schema": schema, "strict": strict is not None},
                }
                carries.add("schema")
        if request.temperature is not None and "temperature" not in without:
            body["temperature"] = request.temperature
            carries.add("temperature")
        if stream:
            body["stream"] = True
            if self.asks_for_stream_usage and "stream_options" not in without:
                body["stream_options"] = {"include_usage": True}
                carries.add("stream_options")
        system = joined(request.system, *words)
        body["messages"] = [{"role": "system", "content": system}] if system else []
        body["messages"] += self._messages(request.messages)
        return Call(self.completions_path, body, frozenset(carries))

    def _messages(self, messages: Sequence[Message]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for message in messages:
            own = self._own_content(message)
            if own is not None:
                out.append(self._replayed(own))
                continue
            for part in message.parts:
                if isinstance(part, ToolResult):
                    named = {"name": part.name} if self.names_tool_results else {}
                    result = {"role": "tool", "tool_call_id": self.call_id(part.call_id), **named}
                    out.append({**result, "content": tool_output(part.content, part.is_error)})
            if message.role is Role.USER:
                if message.text:
                    out.append({"role": "user", "content": message.text})
            elif message.parts:
                turn: dict[str, Any] = {"role": "assistant", "content": message.text}
                if message.tool_calls:
                    turn["tool_calls"] = [
                        {
                            "id": self.call_id(call.id),
                            "type": "function",
                            "function": {
                                "name": call.name,
                                "arguments": json.dumps(dict(call.arguments), ensure_ascii=False),
                            },
                        }
                        for call in message.tool_calls
                    ]
                out.append(turn)
        return out

    def _replayed(self, turn: Mapping[str, Any]) -> dict[str, Any]:
        """The model's own turn as it came; its calls' IDs in the form their results name them by."""
        calls = turn.get("tool_calls")
        if not calls:
            return dict(turn)
        return {**turn, "tool_calls": [{**call, "id": self.call_id(call["id"])} for call in calls]}

    def _answer(self, data: dict[str, Any]) -> ChatResult:
        if data.get("error") or data.get("object") == "error":
            raise ReportedError(provider_error(None, data), _usage(as_dict(data.get("usage"))))
        choice = as_dict(next(iter(as_list(data.get("choices"))), None))
        message = as_dict(choice.get("message"))
        finish = as_str(choice.get("finish_reason"))
        if not message or not finish:
            raise BrokenAnswerError("no_answer")
        refusal = as_str(message.get("refusal"))
        return self._built(message, finish, _words(message.get("content")) + refusal, bool(refusal), data.get("usage"))

    def _built(self, message: dict[str, Any], finish: str, text: str, refused: bool, usage: Any) -> ChatResult:
        if finish == _FAILED:
            raise BrokenAnswerError("failed")
        reason = StopReason.REFUSAL if refused else _STOPS.get(finish, StopReason.OTHER)
        calls: list[ToolCall] = []
        raw_calls: list[dict[str, Any]] = []
        taken: set[str] = set()
        for call in map(as_dict, as_list(message.get("tool_calls"))):
            function = as_dict(call.get("function"))
            arguments, malformed = tool_arguments(function.get("arguments"), cut=reason is StopReason.MAX_TOKENS)
            call_id = as_str(call.get("id"))
            while not call_id or call_id in taken:  # a result names one call
                call_id = self.new_call_id()
            taken.add(call_id)
            calls.append(ToolCall(call_id, as_str(function.get("name")), arguments, malformed))
            sent = function.get("arguments")
            if malformed or not sent:
                sent = "{}"  # what goes back has to be an object
            raw_calls.append({**call, "id": call_id, "type": "function", "function": {**function, "arguments": sent}})
        # As it came, without the empty fields that would only be noise to send back.
        raw = {key: value for key, value in message.items() if value is not None and value != []}
        if raw_calls:
            raw["tool_calls"] = raw_calls
        return self._chat_result(
            text=whole_characters(text),
            calls=calls,
            reason=reason,
            usage=_usage(as_dict(usage)),
            content=raw if raw.get("content") or raw_calls else None,
        )

    def _events(self, events: Iterator[ServerSentEvent]) -> Iterator[ModelEvent]:
        text, grown = Text(), Growing()
        message: dict[str, Any] = {"role": "assistant"}
        chunks: list[dict[str, Any]] = []  # content sent as a list, as Mistral's reasoning models do
        calls: dict[int, dict[str, Any]] = {}
        last_call = -1  # the highest index of ``calls``
        named_again: set[int] = set()  # calls that took pieces without an ``index`` naming their tool again
        usage: dict[str, Any] = {}
        finish, refused = "", False
        for event in events:
            if event.data == _DONE:
                if not finish:
                    break
                if rest := text.end():
                    yield TextDelta(rest)
                grown.join()
                if chunks:
                    message["content"] = chunks
                elif text.value:
                    message["content"] = text.value
                if calls:
                    message["tool_calls"] = [
                        one
                        for index in sorted(calls)
                        for one in (_apart(calls[index]) if index in named_again else [calls[index]])
                    ]
                yield Completed(self._built(message, finish, text.value, refused, usage))
                return
            data = event_data(event)
            if data.get("error") or data.get("object") == "error":
                raise ReportedError(provider_error(None, data), _usage(usage))
            if said := as_dict(data.get("usage")):  # some servers say it with every chunk, most at the end only
                usage = said
                yield Counted(_usage(usage))  # before the words of this chunk: its reader may stop at any of them
            choice = as_dict(next(iter(as_list(data.get("choices"))), None))
            delta = as_dict(choice.get("delta"))
            content = delta.get("content")
            if isinstance(content, list):
                for chunk in map(as_dict, content):
                    _merge(chunks, chunk, grown)
            elif chunks and as_str(content):
                _merge(chunks, {"type": "text", "text": content}, grown)
            if passed := text.add(_words(content)):
                yield TextDelta(passed)
            if refusal := as_str(delta.get("refusal")):
                refused = True
                grown.add(message, "refusal", refusal)
                if passed := text.add(refusal):
                    yield TextDelta(passed)
            for name in _PIECES:
                if piece := as_str(delta.get(name)):
                    grown.add(message, name, piece)
            # OpenRouter's reasoning, signed, comes as a list in pieces; a model may refuse a tool result without it.
            if details := as_list(delta.get("reasoning_details")):
                message.setdefault("reasoning_details", []).extend(details)
            for call in map(as_dict, as_list(delta.get("tool_calls"))):
                last_call = _add_call(calls, call, last_call, named_again, grown)
            finish = as_str(choice.get("finish_reason")) or finish
        raise BrokenAnswerError("cut")


def _after_space(text: str, at: int) -> int:
    space = _SPACE.match(text, at)
    return space.end() if space else at


def _words(content: Any) -> str:
    """The answer's text in ``content``: a string, or a list of chunks whose reasoning is not part of it."""
    if isinstance(content, str):
        return content
    return "".join(as_str(c.get("text")) for c in map(as_dict, as_list(content)) if c.get("type") == "text")


def _merge(chunks: list[dict[str, Any]], chunk: dict[str, Any], grown: Growing) -> None:
    """A streamed piece of a list ``content``, put onto the chunk of its kind, so that it goes back as one."""
    last = chunks[-1] if chunks else None
    if last is not None and last.get("type") == chunk.get("type") == "text":
        grown.add(last, "text", as_str(chunk.get("text")))
    elif last is not None and last.get("type") == chunk.get("type") == "thinking":
        last["thinking"] = as_list(last.get("thinking"))
        for inner in map(as_dict, as_list(chunk.get("thinking"))):
            _merge(last["thinking"], inner, grown)
        last.update({k: v for k, v in chunk.items() if k not in ("type", "thinking")})
    else:
        chunks.append(json.loads(json.dumps(chunk)))  # a copy: the pieces that follow are added to it


def _add_call(
    calls: dict[int, dict[str, Any]], piece: dict[str, Any], last: int, named_again: set[int], grown: Growing
) -> int:
    """Puts one piece of a tool call where it belongs, and returns the highest index there is. The piece's ``index``
    says which call it is part of; without one it goes on the latest, unless ``_starts_a_call`` says otherwise."""
    function = as_dict(piece.get("function"))
    name = as_str(function.get("name"))
    index = piece.get("index")
    if not isinstance(index, int):
        if last < 0 or _starts_a_call(calls[last], piece):
            index = last + 1
        else:
            index = last
            if name and calls[last]["function"]["name"]:
                named_again.add(last)
    call = calls.setdefault(index, {"type": "function", "function": {"name": "", "arguments": ""}})
    call.update({k: v for k, v in piece.items() if k not in ("index", "function") and v})
    if name:
        call["function"]["name"] = name
    arguments = function.get("arguments")
    if isinstance(arguments, dict):
        call["function"]["arguments"] = arguments
    elif isinstance(arguments, str) and isinstance(call["function"]["arguments"], str):
        grown.add(call["function"], "arguments", arguments)
    return max(last, index)


def _starts_a_call(call: dict[str, Any], piece: dict[str, Any]) -> bool:
    """Whether ``piece``, which has no ``index``, begins the call after ``call``: it brings another ID, it names another
    tool, or it names the same one again after arguments that came as an object. Arguments that come as text are put
    together and told apart once they are all here (``_apart``): reading them for every piece would not grow as they do.
    """
    if piece.get("id") and piece.get("id") != call.get("id"):
        return True
    function = as_dict(piece.get("function"))
    name, before = as_str(function.get("name")), call["function"]["name"]
    if not name or not before:
        return False
    return name != before or (bool(function.get("arguments")) and isinstance(call["function"]["arguments"], dict))


def _apart(call: dict[str, Any]) -> list[dict[str, Any]]:
    """The calls in one that took pieces naming its tool again: where its arguments are several objects one after
    another, each is a call of its own. Anything else stays one call."""
    text = call["function"]["arguments"]
    if not isinstance(text, str):
        return [call]
    decoder = json.JSONDecoder()
    objects: list[str] = []
    at = _after_space(text, 0)
    while at < len(text):
        try:
            value, end = decoder.raw_decode(text, at)
        except (ValueError, RecursionError):
            return [call]
        if not isinstance(value, dict):
            return [call]
        objects.append(text[at:end])
        at = _after_space(text, end)
    if len(objects) < 2:
        return [call]
    return [{**call, "function": {**call["function"], "arguments": each}} for each in objects]


def _usage(usage: dict[str, Any]) -> Usage:
    cached = as_dict(usage.get("prompt_tokens_details")).get("cached_tokens")
    return Usage(tokens(usage.get("prompt_tokens")), tokens(usage.get("completion_tokens")), tokens(cached))
