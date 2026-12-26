"""The mock providers (LLM-08): deterministic, useful without a key, and never on the network.

``MockChatModel`` answers so that a feature built on the model can be used and tested end to end on the first run: it
calls a tool the user's words name, reports what a tool returned, fills in an output schema, and otherwise says what
it was asked: of a text of several paragraphs the last one, and where the system prompt shows a citation as ``[1]`` its
answer cites ``[1]``, so that a page built on citations shows one without a key.

``MockEmbeddingModel`` puts texts that share words near each other, so that a search over its vectors finds what a
reader would expect.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

from app.kernel.errors import DependencyUnavailableError
from app.modules.llm.adapters.errors import UNAVAILABLE_WORDS
from app.modules.llm.domain import (
    EMBEDDING_DIMENSIONS,
    ChatEvent,
    ChatRequest,
    ChatResult,
    Completed,
    EmbeddingPurpose,
    Embeddings,
    LLMCheckResult,
    Message,
    Role,
    StopReason,
    TextDelta,
    TextPart,
    ToolCall,
    ToolChoice,
    ToolResult,
    ToolSpec,
    Usage,
)

_WORDS = re.compile(r"\w+")
_URL = re.compile(r"https?://[^\s<>\"')\]]+")
# Words of a tool's name that say nothing about its subject.
_COMMON = frozenset({"a", "an", "and", "current", "find", "get", "list", "my", "of", "read", "run", "the", "your"})
_QUOTE = 300  # characters of the user's text an answer repeats
_BLANK_LINES = re.compile(r"\n\s*\n")  # what ends a paragraph
_REPORT = 600  # characters of a tool's result an answer repeats
# A line that is one tag and nothing else: what a prompt puts around text for a model to know it by.
_MARK = re.compile(r"^</?[a-z][^<>\n]*>(?:\n|$)", re.M)
_CHUNK = 24  # characters of a streamed answer per event


class MockLLMProvider:
    """Deterministic provider for tests and mock mode (LLM-08)."""

    name = "mock"

    def __init__(self, *, ok: bool = True, error_code: str | None = None) -> None:
        self._ok = ok
        self._error = error_code

    def check(self) -> LLMCheckResult:
        return LLMCheckResult(ok=self._ok, provider=self.name, model="mock-model", latency_ms=0, error_code=self._error)


class MockChatModel:
    """A chat model that calls nothing and always gives the same answer to the same request."""

    provider = "mock"
    model = "mock-model"

    def complete(self, request: ChatRequest) -> ChatResult:
        if request.timeout_seconds is not None and request.timeout_seconds <= 0:  # as of every model: no time, no call
            raise DependencyUnavailableError(UNAVAILABLE_WORDS)
        message = self._answer(request)
        calls = bool(message.tool_calls)
        read = [request.system or "", *(_text_of(part) for sent in request.messages for part in sent.parts)]
        said = _tokens(message.text or json.dumps([dict(call.arguments) for call in message.tool_calls]))
        return ChatResult(
            message=message,
            stop_reason=StopReason.TOOL_USE if calls else StopReason.END,
            usage=Usage(input_tokens=_tokens(" ".join(read)), output_tokens=said),
            provider=self.provider,
            model=self.model,
        )

    def stream(self, request: ChatRequest) -> Iterator[ChatEvent]:
        return self._pieces(self.complete(request))  # what refuses the call is raised before the first event

    def _pieces(self, result: ChatResult) -> Iterator[ChatEvent]:
        text = result.text
        for start in range(0, len(text), _CHUNK):
            yield TextDelta(text[start : start + _CHUNK])
        yield Completed(result)

    def _answer(self, request: ChatRequest) -> Message:
        if request.output_schema is not None:
            return _said(json.dumps(_example(request.output_schema, request.output_schema)))
        last = request.messages[-1] if request.messages else None
        results = [part for part in last.parts if isinstance(part, ToolResult)] if last else []
        if results:
            return _said("\n\n".join(_report(result) for result in results))
        asked = next((m.text for m in reversed(request.messages) if m.role is Role.USER and m.text), "")
        if request.tools and request.tool_choice is not ToolChoice.NONE:
            call = _tool_call(asked, request.tools, required=request.tool_choice is ToolChoice.REQUIRED)
            if call is not None:
                return Message(Role.ASSISTANT, (call,))
        # A prompt built of parts ends with its question, after what the question is about, which may be marks and text
        # that nobody typed: only that end is said back.
        paragraph = _BLANK_LINES.split(asked.strip())[-1]
        quoted = paragraph if len(paragraph) <= _QUOTE else paragraph[:_QUOTE] + "…"
        cited = " [1]" if "[1]" in (request.system or "") else ""  # a prompt that shows a citation asks for them
        said = f"You wrote: {quoted}{cited}"
        return _said(f"This is the mock model: LLM_MODE is mock, so no provider was called. {said}")


def _said(text: str) -> Message:
    return Message(Role.ASSISTANT, (TextPart(text),))


def _text_of(part: TextPart | ToolCall | ToolResult) -> str:
    if isinstance(part, TextPart):
        return part.text
    return part.content if isinstance(part, ToolResult) else json.dumps(dict(part.arguments))


def _tokens(text: str) -> int:
    """About what a real model would count: four characters a token."""
    return max(1, len(text) // 4)


def _report(result: ToolResult) -> str:
    content = _MARK.sub("", result.content).strip("\n")
    shown = content if len(content) <= _REPORT else content[:_REPORT] + "…"
    return f"The tool {result.name} {'failed' if result.is_error else 'returned'}: {shown}"


def _stem(word: str) -> str:
    """``projects`` and ``project``, ``searching`` and ``search``: enough to meet, and nothing cleverer."""
    for ending in ("ing", "es", "s"):
        if word.endswith(ending) and len(word) - len(ending) >= 3:
            return word[: -len(ending)]
    return word


def _tool_call(asked: str, tools: Sequence[ToolSpec], *, required: bool) -> ToolCall | None:
    """A call to the tool whose name shares the most words with what the user wrote; the first tool of a tie."""
    words = {_stem(word) for word in _WORDS.findall(asked.lower())}
    best: tuple[int, ToolSpec, dict[str, Any]] | None = None
    for tool in tools:
        subject = {_stem(word) for word in tool.name.split("_")} - _COMMON
        shared = len(subject & words)
        arguments = _arguments(asked, tool.input_schema)
        if arguments is None or (shared == 0 and not required):
            continue
        if best is None or shared > best[0]:
            best = (shared, tool, arguments)
    if best is None:
        return None
    _, tool, arguments = best
    return ToolCall(id=f"mock-{tool.name}", name=tool.name, arguments=arguments)


def _arguments(asked: str, schema: Mapping[str, Any]) -> dict[str, Any] | None:
    """The tool's required arguments, made from what the user wrote; None when it needs an address and none is there."""
    arguments: dict[str, Any] = {}
    for name in schema.get("required", []):
        rule = _resolved(schema.get("properties", {}).get(name, {}), schema)
        if rule.get("type", "string") != "string" or "enum" in rule or "const" in rule:
            arguments[name] = _example(rule, schema)
        elif name in ("url", "uri", "link", "address"):
            found = _URL.search(asked)
            if found is None:
                return None
            arguments[name] = found.group().rstrip(".,;:!?")
        else:
            arguments[name] = asked[: rule.get("maxLength", 400)]
    return arguments


def _resolved(rule: Mapping[str, Any], root: Mapping[str, Any]) -> Mapping[str, Any]:
    """``rule`` with its ``$ref`` followed, and the first choice that is not null of an ``anyOf``. A rule that is
    ``true``, which a schema written elsewhere may say for "any value", reads as one that says nothing."""
    if not isinstance(rule, Mapping):
        return {}
    if "$ref" in rule:
        node: Any = root
        for key in str(rule["$ref"]).removeprefix("#/").split("/"):
            node = node[key]
        return _resolved(node, root)
    for choices in (rule.get("anyOf"), rule.get("oneOf")):
        if choices:
            return _resolved(next((c for c in choices if _kind(c) != "null"), choices[0]), root)
    return rule


def _kind(rule: Mapping[str, Any]) -> Any:
    return rule.get("type") if isinstance(rule, Mapping) else None


def _example(rule: Mapping[str, Any], root: Mapping[str, Any]) -> Any:
    """The simplest value a JSON schema accepts: null where it may be, so a schema that contains itself ends."""
    if not isinstance(rule, Mapping):
        rule = {}
    if any(_kind(choice) == "null" for choice in [*rule.get("anyOf", []), *rule.get("oneOf", [])]):
        return None
    rule = _resolved(rule, root)
    if "const" in rule:
        return rule["const"]
    if rule.get("enum"):
        return rule["enum"][0]
    match rule.get("type"):
        case "object":
            properties = rule.get("properties", {})
            return {name: _example(properties.get(name, {}), root) for name in rule.get("required", properties)}
        case "array":
            return [_example(rule.get("items", {}), root) for _ in range(rule.get("minItems", 0))]
        case "integer" | "number":
            return rule.get("minimum", rule.get("exclusiveMinimum", -1) + 1)
        case "boolean":
            return False
        case "null":
            return None
        case _:
            return "mock".ljust(rule.get("minLength", 0), ".")[: rule.get("maxLength")]


class MockEmbeddingModel:
    """Vectors from the words of a text: each word adds to a few places its hash picks, so texts that share words
    are near each other. Nothing else is claimed for it: it knows no synonyms and no grammar."""

    provider = "mock"
    model = "mock-embedding"
    max_batch_texts = 256
    max_batch_characters = 1_000_000

    def __init__(self, dimensions: int = EMBEDDING_DIMENSIONS) -> None:
        self.dimensions = dimensions

    def embed(self, texts: Sequence[str], purpose: EmbeddingPurpose) -> Embeddings:
        return Embeddings(
            vectors=tuple(self._vector(text) for text in texts),
            usage=Usage(input_tokens=sum(_tokens(text) for text in texts)),
            provider=self.provider,
            model=self.model,
        )

    def _vector(self, text: str) -> tuple[float, ...]:
        vector = [0.0] * self.dimensions
        for word in _WORDS.findall(text.lower()):
            digest = hashlib.blake2b(_stem(word).encode(), digest_size=16).digest()
            for place in range(0, 16, 4):
                number = int.from_bytes(digest[place : place + 4], "big")
                vector[number % self.dimensions] += 1.0 if number & 0x8000_0000 else -1.0
        length = math.sqrt(sum(value * value for value in vector))
        if length == 0:  # no words, or words that cancel out: any fixed direction, since a zero vector has none
            return (1.0, *([0.0] * (self.dimensions - 1)))
        return tuple(value / length for value in vector)
