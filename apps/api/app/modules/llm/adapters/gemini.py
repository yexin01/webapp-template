"""Google's Gemini API, ``generateContent`` (LLM-16). Its wire format and errors stay here (ARCH-04).

From Google's API reference (read 2026-12-22; not exercised against an account here):
``POST /v1beta/models/{model}:generateContent`` and ``:streamGenerateContent?alt=sse`` with ``x-goog-api-key``;
turns are ``user`` and ``model``; a tool call is a ``functionCall`` part whose ``id`` may be missing, its result a
``functionResponse`` part in the same order; a ``thoughtSignature`` goes back exactly, and a call that has none
takes the documented placeholder; structured output is ``generationConfig.responseFormat.text`` with a JSON
Schema; ``promptFeedback.blockReason`` or a ``finishReason`` about safety means a refusal; ``429
RESOURCE_EXHAUSTED`` carries its wait in ``google.rpc.RetryInfo``, ``402`` means the prepaid credit is used up.
A daily quota is told apart by ``PerDay`` in a violation's ``quotaId``: an observation about Google's error
details, not a rule of the reference.
"""

from __future__ import annotations

import json
import math
import uuid
from collections.abc import Iterator, Sequence
from typing import Any

import httpx

from app.modules.llm.adapters.errors import (
    ProviderError,
    ReportedError,
    Verdict,
    provider_error,
)
from app.modules.llm.adapters.http import (
    OTHER_LINES,
    BrokenAnswerError,
    Call,
    HttpChatModel,
    ServerSentEvent,
    error_of_response,
    event_data,
    joined,
)
from app.modules.llm.adapters.translate import (
    Growing,
    Text,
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
    Role,
    StopReason,
    TextDelta,
    TextPart,
    ToolCall,
    ToolChoice,
    ToolResult,
    Usage,
)

_MADE_ID = "gemini_call_"  # the prefix of an ID made here for a call that came without one; Gemini is not told it
_NO_SIGNATURE = "skip_thought_signature_validator"  # the documented value for a call that no model signed
_CHOICES = {ToolChoice.AUTO: "AUTO", ToolChoice.NONE: "NONE", ToolChoice.REQUIRED: "ANY"}
_REFUSALS = (
    "SAFETY",
    "RECITATION",
    "BLOCKLIST",
    "PROHIBITED_CONTENT",
    "SPII",
    "IMAGE_SAFETY",
    "IMAGE_PROHIBITED_CONTENT",
    "IMAGE_RECITATION",
    "ESCALATION",
    "PUP_LIMITED_DISABLED",
)
_STOPS = {
    "STOP": StopReason.END,
    "MAX_TOKENS": StopReason.MAX_TOKENS,
    "CONTINUATION": StopReason.MAX_TOKENS,
    **dict.fromkeys(_REFUSALS, StopReason.REFUSAL),
}


class GeminiProvider(HttpChatModel):
    name = "gemini"
    default_base_url = "https://generativelanguage.googleapis.com"
    reads_other_lines = True

    def headers(self, api_key: str) -> dict[str, str]:
        return {"x-goog-api-key": api_key}

    def _path(self) -> str:
        return f"/v1beta/models/{self._model}"

    def _check_error(self, response: httpx.Response, deadline: float) -> str:
        """A wrong key is a ``400`` here, told from any other by its reason (Google's API errors page)."""
        if response.status_code == 400:
            details = as_list(error_of_response(response, deadline).details)
            if any(as_dict(detail).get("reason") == "API_KEY_INVALID" for detail in details):
                return "auth_failed"
        return super()._check_error(response, deadline)

    def _call(self, request: ChatRequest, *, stream: bool, without: frozenset[str]) -> Call:
        carries: set[str] = set()
        words: list[str] = []
        config: dict[str, Any] = {}
        body: dict[str, Any] = {"contents": self._contents(request.messages)}
        if request.max_output_tokens is not None:
            config["maxOutputTokens"] = request.max_output_tokens
        if request.temperature is not None and "temperature" not in without:
            config["temperature"] = request.temperature
            carries.add("temperature")
        if request.output_schema is not None:
            if "schema" in without:
                words.append(json_words(request.output_schema))
            else:
                schema = dict(request.output_schema)
                config["responseFormat"] = {"text": {"mimeType": "APPLICATION_JSON", "schema": schema}}
                carries.add("schema")
        if config:
            body["generationConfig"] = config
        if request.tools:
            declarations = [
                {"name": t.name, "description": t.description, "parametersJsonSchema": dict(t.input_schema)}
                for t in request.tools
            ]
            body["tools"] = [{"functionDeclarations": declarations}]
            choice, carried, said = forced_tool(request.tool_choice, without)
            carries |= carried
            words += [said] if said else []
            body["toolConfig"] = {"functionCallingConfig": {"mode": _CHOICES[choice]}}
        if system := joined(request.system, *words):
            body["systemInstruction"] = {"parts": [{"text": system}]}
        method = "streamGenerateContent?alt=sse" if stream else "generateContent"
        return Call(f"/v1beta/models/{self._model}:{method}", body, frozenset(carries))

    def _contents(self, messages: Sequence[Message]) -> list[dict[str, Any]]:
        contents: list[dict[str, Any]] = []
        for message in messages:
            own = self._own_content(message)
            parts = list(own) if own is not None else _parts(message)
            if not parts:
                continue
            role = "model" if message.role is Role.ASSISTANT else "user"
            if contents and contents[-1]["role"] == role:
                contents[-1]["parts"] += parts
            else:
                contents.append({"role": role, "parts": parts})
        return contents

    def _answer(self, data: dict[str, Any]) -> ChatResult:
        if data.get("error"):
            raise ReportedError(provider_error(None, data), _usage(as_dict(data.get("usageMetadata"))))
        candidate = as_dict(next(iter(as_list(data.get("candidates"))), None))
        parts = [dict(part) for part in map(as_dict, as_list(as_dict(candidate.get("content")).get("parts")))]
        finish = as_str(candidate.get("finishReason"))
        if not finish and not _blocked(data):
            raise BrokenAnswerError("no_answer")
        text = "".join(as_str(p.get("text")) for p in parts if not p.get("thought"))
        return self._built(parts, finish, text, as_dict(data.get("usageMetadata")))

    def _built(self, parts: list[dict[str, Any]], finish: str, text: str, usage: dict[str, Any]) -> ChatResult:
        reason = _STOPS.get(finish, StopReason.OTHER) if finish else StopReason.REFUSAL  # no finish: blocked
        calls: list[ToolCall] = []
        for part in parts:
            if "functionCall" not in part:
                continue
            call = as_dict(part["functionCall"])
            arguments, malformed = tool_arguments(call.get("args", {}), cut=reason is StopReason.MAX_TOKENS)
            call_id = as_str(call.get("id")) or f"{_MADE_ID}{uuid.uuid4().hex[:16]}"
            calls.append(ToolCall(call_id, as_str(call.get("name")), arguments, malformed))
        return self._chat_result(
            text=whole_characters(text), calls=calls, reason=reason, usage=_usage(usage), content=_kept(parts)
        )

    def _events(self, events: Iterator[ServerSentEvent]) -> Iterator[ModelEvent]:
        parts: list[dict[str, Any]] = []
        usage: dict[str, Any] = {}
        text = Text()
        for event in events:
            if event.event == OTHER_LINES:  # the stream ended without a finish
                if written := _written_error(event.data):
                    raise ReportedError(written, _usage(usage))
                continue
            data = event_data(event)
            if data.get("error"):
                raise ReportedError(provider_error(None, data), _usage(usage))
            if said := as_dict(data.get("usageMetadata")):
                usage = said
                yield Counted(_usage(usage))  # before the words of this chunk: its reader may stop at any of them
            candidate = as_dict(next(iter(as_list(data.get("candidates"))), None))
            for part in map(as_dict, as_list(as_dict(candidate.get("content")).get("parts"))):
                parts.append(dict(part))
                if not part.get("thought") and (passed := text.add(as_str(part.get("text")))):
                    yield TextDelta(passed)
            finish = as_str(candidate.get("finishReason"))
            if finish or _blocked(data):
                if rest := text.end():
                    yield TextDelta(rest)
                yield Completed(self._built(parts, finish, text.value, usage))
                return
        raise BrokenAnswerError("cut")

    def _verdict(self, error: ProviderError) -> Verdict:
        limited = error.status == 429 or error.code == "429"  # an error inside a stream has only its code
        if limited and any("PerDay" in as_str(v.get("quotaId")) for v in _violations(error.details)):
            return Verdict.QUOTA
        return super()._verdict(error)

    def _asked_delay(self, error: ProviderError) -> float | None:
        for detail in map(as_dict, as_list(error.details)):
            delay = as_str(detail.get("retryDelay"))
            if delay.endswith("s"):
                try:
                    seconds = float(delay[:-1])
                except ValueError:
                    return None
                return max(seconds, 0.0) if math.isfinite(seconds) else None
        return None


def _written_error(lines: str) -> ProviderError | None:
    """The error Google writes into a stream as JSON on lines of its own, not as an event: its SDK gathers the lines
    until they are one JSON object (``_iter_response_stream``, read 2026-12-22)."""
    try:
        body = json.loads(lines)
    except (ValueError, RecursionError):
        return None
    return provider_error(None, body) if as_dict(body).get("error") else None


def _violations(details: Any) -> Iterator[dict[str, Any]]:
    for detail in map(as_dict, as_list(details)):
        yield from map(as_dict, as_list(detail.get("violations")))


def _blocked(data: dict[str, Any]) -> bool:
    return bool(as_dict(data.get("promptFeedback")).get("blockReason"))


def _kept(parts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The parts as they came, for the next request: pieces of plain text put together, empty ones dropped; a part
    with anything else (a signature, a call) is left exactly as it was."""
    kept: list[dict[str, Any]] = []
    grown = Growing()
    for part in parts:
        if part == {"text": ""}:
            continue
        if set(part) == {"text"} and kept and set(kept[-1]) == {"text"}:
            grown.add(kept[-1], "text", as_str(part["text"]))
        else:
            kept.append(dict(part))
    grown.join()
    return kept


def _parts(message: Message) -> list[dict[str, Any]]:
    """A message rebuilt from its parts: tool results first, then what was written and asked for, in that order."""
    results: list[dict[str, Any]] = []
    rest: list[dict[str, Any]] = []
    for part in message.parts:
        if isinstance(part, ToolResult):
            response = {"error" if part.is_error else "output": part.content}
            results.append({"functionResponse": {"name": part.name, "response": response, **_identified(part.call_id)}})
        elif isinstance(part, TextPart):
            if part.text:
                rest.append({"text": part.text})
        else:
            call = {"name": part.name, "args": dict(part.arguments), **_identified(part.id)}
            rest.append({"functionCall": call, "thoughtSignature": _NO_SIGNATURE})
    return results + rest


def _identified(call_id: str) -> dict[str, str]:
    return {} if call_id.startswith(_MADE_ID) else {"id": call_id}


def _usage(usage: dict[str, Any]) -> Usage:
    output = tokens(usage.get("candidatesTokenCount")) + tokens(usage.get("thoughtsTokenCount"))
    return Usage(tokens(usage.get("promptTokenCount")), output, tokens(usage.get("cachedContentTokenCount")))
