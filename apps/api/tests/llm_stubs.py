"""A loopback stand-in for a language model provider, and answers in the shape each provider's API reference gives.

Nothing here was recorded from a provider: the shapes follow the references read on 2026-12-22, so what a test
proves with them is ``mocked``. A test says what the model answers (``Answer``), and a ``Dialect`` writes that answer
as one provider would, whole or as a stream of server-sent events. It also reads back, from the request the adapter
sent, what the model was told about tools.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, ClassVar

import httpx
import pytest

from app.modules.llm.adapters import (
    AnthropicProvider,
    GeminiProvider,
    MistralProvider,
    OpenAICompatibleProvider,
    OpenAIProvider,
)
from app.modules.llm.adapters import http as llm_http
from app.modules.llm.adapters.http import ServerSentEvent
from app.modules.llm.domain import ChatResult
from tests.cpu_budget import within
from tests.deadlines import StandingClock
from tests.stub_server import Recorded

KEY = "llm-key-not-real-" + "k" * 12
MODEL = "model-x"

# A piece of a streamed answer, and how many of them make about the largest answer that is read.
PIECE = "x" * 1024
PIECES = 16_000
# The most CPU time that putting so many together may take, in seconds of the machine the limits were measured on
# (``tests.cpu_budget``): well above what it takes (under a second), and well below what copying the whole for every
# piece takes (five seconds and more).
WITHIN = 3.0
# The limits of a call and of a check where a test proves nothing about time: a busy machine must not reach them. A test
# of a limit passes its own.
AMPLE_SECONDS = 60.0


def every_piece_takes_an_hour(monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    """From now on the adapters' clock moves an hour with every piece of a body that is read, so that a deadline
    passes with no wait, and a busy machine changes nothing. What comes back gets an entry for each body that was
    read to its end."""
    clock = StandingClock()
    monkeypatch.setattr(llm_http, "time", clock)
    pieces_of = httpx.Response.iter_raw
    ended: list[bool] = []

    def slow(response: httpx.Response, chunk_size: int | None = None) -> Iterator[bytes]:
        for piece in pieces_of(response, chunk_size):
            clock.advance(3600.0)
            yield piece
        ended.append(True)

    monkeypatch.setattr(httpx.Response, "iter_raw", slow)
    return ended


def adapted(model: Any, events: Sequence[dict[str, Any] | str]) -> ChatResult:
    """What ``model`` makes of the events of a stream, with no network in between, once that took no more CPU time
    than ``WITHIN``: for a test that the work grows as the text does and no faster."""
    sent = [ServerSentEvent("", data if isinstance(data, str) else json.dumps(data)) for data in events]

    def read() -> ChatResult:
        *_, completed = model._events(iter(sent))
        result: ChatResult = completed.result
        return result

    return within(WITHIN, read)


@dataclass(frozen=True)
class Reply:
    """One response: ``body`` as JSON (or ``text`` as it is), or ``chunks`` written one by one, where a number is a
    pause in seconds and a function is called (to hold the rest back), after which the connection closes. ``truncated`` announces more bytes than are sent, so the
    client loses the connection in the middle of the body. ``hang_up`` closes it once the request is read, with no
    answer at all."""

    status: int = 200
    body: Any = None
    text: str | None = None
    chunks: Sequence[bytes | float | Callable[[], object]] | None = None
    headers: Mapping[str, str] = field(default_factory=dict)
    truncated: bool = False
    hang_up: bool = False


@dataclass
class Stub:
    url: str = ""
    requests: list[Recorded] = field(default_factory=list)

    @property
    def bodies(self) -> list[Any]:
        return [request.json() for request in self.requests]


Respond = Reply | Callable[[Recorded], Reply]


@contextmanager
def provider_stub(*replies: Respond) -> Iterator[Stub]:
    """Answers the requests with ``replies`` in order, and the last one again for any further request."""
    assert replies, "a stub needs at least one reply"
    stub = Stub()
    waiting = list(replies)

    class Handler(BaseHTTPRequestHandler):
        def _handle(self) -> None:
            length = int(self.headers.get("content-length") or 0)
            recorded = Recorded(
                method=self.command,
                path=self.path,
                headers={k.lower(): v for k, v in self.headers.items()},
                body=self.rfile.read(length) if length else b"",
            )
            stub.requests.append(recorded)
            step = waiting.pop(0) if len(waiting) > 1 else waiting[0]
            reply = step(recorded) if callable(step) else step
            # The adapter closed the connection, as a caller that stops early makes it do.
            with suppress(BrokenPipeError, ConnectionResetError):
                self._write(reply)

        def _write(self, reply: Reply) -> None:
            if reply.hang_up:  # the handler speaks HTTP/1.0: returning closes the connection
                return
            self.send_response(reply.status)
            for name, value in reply.headers.items():
                self.send_header(name, value)
            if reply.chunks is None:
                body = reply.text.encode() if reply.text is not None else json.dumps(reply.body).encode()
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body) + (100 if reply.truncated else 0)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_header("Content-Type", "text/event-stream")
            if reply.truncated:
                self.send_header("Content-Length", str(sum(len(c) for c in reply.chunks if isinstance(c, bytes)) + 100))
            self.end_headers()
            for chunk in reply.chunks:
                if isinstance(chunk, bytes):
                    self.wfile.write(chunk)
                    self.wfile.flush()
                elif callable(chunk):
                    chunk()
                else:
                    time.sleep(chunk)

        do_GET = do_POST = _handle  # noqa: N815

        def log_message(self, format: str, *args: Any) -> None:
            return None

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    stub.url = f"http://127.0.0.1:{server.server_address[1]}"
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        yield stub
    finally:
        server.shutdown()
        server.server_close()


def sse(data: Any, event: str | None = None) -> bytes:
    """One server-sent event, ``data`` as JSON unless it is already text."""
    text = data if isinstance(data, str) else json.dumps(data)
    named = f"event: {event}\n" if event else ""
    return f"{named}data: {text}\n\n".encode()


def pieces(text: str, size: int = 3) -> list[str]:
    return [text[start : start + size] for start in range(0, len(text), size)]


@dataclass(frozen=True)
class Call:
    """A tool call of an answer. A string of ``arguments`` is sent as it is, so a test can send what is no JSON."""

    name: str
    arguments: Mapping[str, Any] | str = field(default_factory=dict)
    id: str = "call00001"

    @property
    def json(self) -> str:
        return self.arguments if isinstance(self.arguments, str) else json.dumps(dict(self.arguments))


@dataclass(frozen=True)
class Answer:
    """What the model answers. ``stop`` is ``end``, ``tool_use``, ``max_tokens``, ``refusal`` or ``other``."""

    text: str = ""
    calls: tuple[Call, ...] = ()
    stop: str = "end"
    input_tokens: int = 11
    output_tokens: int = 7
    cached_tokens: int = 3


class Dialect:
    name: str
    adapter: type[Any]

    def whole(self, answer: Answer) -> dict[str, Any]:
        raise NotImplementedError

    def events(self, answer: Answer) -> list[bytes]:
        raise NotImplementedError

    def stream_error(self, message: str) -> bytes:
        """An error that arrives once a stream has begun."""
        raise NotImplementedError

    def reply(self, answer: Answer, *, stream: bool) -> Reply:
        return Reply(chunks=self.events(answer)) if stream else Reply(body=self.whole(answer))

    def model(self, url: str, **options: Any) -> Any:
        """The adapter under test, pointed at a stub: it waits for nothing between attempts."""
        options = {
            "api_key": KEY,
            "model": MODEL,
            "base_url": url,
            "timeout_seconds": AMPLE_SECONDS,
            "answer_timeout_seconds": AMPLE_SECONDS,
            "sleep": lambda _seconds: None,
            "jitter": lambda delay: delay,
            **options,
        }
        return self.adapter(**options)

    # ------------------------------------------------------------------------------ what the adapter told the model

    def calls_sent(self, body: Any) -> list[tuple[str, str, Any]]:
        """``(call id, tool, arguments)`` of the calls the request's history holds."""
        raise NotImplementedError

    def results_sent(self, body: Any) -> list[tuple[str, str]]:
        """``(call id, content)`` of the tool results the request's history holds."""
        raise NotImplementedError

    def schema_sent(self, body: Any) -> Any:
        """The JSON schema the request asks the answer to fit, or None."""
        raise NotImplementedError


class AnthropicDialect(Dialect):
    name = "anthropic"
    adapter = AnthropicProvider
    _STOPS: ClassVar[dict[str, str]] = {
        "end": "end_turn",
        "tool_use": "tool_use",
        "max_tokens": "max_tokens",
        "refusal": "refusal",
        "other": "pause_turn",
    }

    def _usage(self, answer: Answer, *, output: int) -> dict[str, int]:
        return {
            "input_tokens": answer.input_tokens - answer.cached_tokens,
            "cache_creation_input_tokens": 0,
            "cache_read_input_tokens": answer.cached_tokens,
            "output_tokens": output,
        }

    def whole(self, answer: Answer) -> dict[str, Any]:
        content: list[dict[str, Any]] = [{"type": "text", "text": answer.text}] if answer.text else []
        content += [{"type": "tool_use", "id": c.id, "name": c.name, "input": json.loads(c.json)} for c in answer.calls]
        return {
            "id": "msg_01",
            "type": "message",
            "role": "assistant",
            "model": MODEL,
            "content": content,
            "stop_reason": self._STOPS[answer.stop],
            "stop_sequence": None,
            "usage": self._usage(answer, output=answer.output_tokens),
        }

    def events(self, answer: Answer) -> list[bytes]:
        def event(data: dict[str, Any]) -> bytes:
            return sse(data, data["type"])

        start = {**self.whole(answer), "content": [], "stop_reason": None, "usage": self._usage(answer, output=1)}
        out = [event({"type": "message_start", "message": start})]
        index = 0
        if answer.text:
            out.append(
                event({"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}})
            )
            out.append(event({"type": "ping"}))
            out += [
                event({"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": piece}})
                for piece in pieces(answer.text)
            ]
            out.append(event({"type": "content_block_stop", "index": 0}))
            index = 1
        for call in answer.calls:
            block = {"type": "tool_use", "id": call.id, "name": call.name, "input": {}}
            out.append(event({"type": "content_block_start", "index": index, "content_block": block}))
            out += [
                event(
                    {
                        "type": "content_block_delta",
                        "index": index,
                        "delta": {"type": "input_json_delta", "partial_json": piece},
                    }
                )
                for piece in ["", *pieces(call.json, 4)]
            ]
            out.append(event({"type": "content_block_stop", "index": index}))
            index += 1
        out.append(
            event(
                {
                    "type": "message_delta",
                    "delta": {"stop_reason": self._STOPS[answer.stop], "stop_sequence": None},
                    "usage": {"output_tokens": answer.output_tokens},
                }
            )
        )
        out.append(event({"type": "message_stop"}))
        return out

    def stream_error(self, message: str) -> bytes:
        return sse({"type": "error", "error": {"type": "invalid_request_error", "message": message}}, "error")

    def calls_sent(self, body: Any) -> list[tuple[str, str, Any]]:
        return [
            (b["id"], b["name"], b["input"]) for m in body["messages"] for b in m["content"] if b["type"] == "tool_use"
        ]

    def results_sent(self, body: Any) -> list[tuple[str, str]]:
        return [
            (b["tool_use_id"], b["content"])
            for m in body["messages"]
            for b in m["content"]
            if b["type"] == "tool_result"
        ]

    def schema_sent(self, body: Any) -> Any:
        return body.get("output_config", {}).get("format", {}).get("schema")


class OpenAIDialect(Dialect):
    name = "openai"
    adapter = OpenAIProvider

    def _items(self, answer: Answer) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        if answer.text:
            refused = answer.stop == "refusal"
            part = (
                {"type": "refusal", "refusal": answer.text}
                if refused
                else {"type": "output_text", "text": answer.text, "annotations": []}
            )
            items.append(
                {"type": "message", "id": "msg_1", "status": "completed", "role": "assistant", "content": [part]}
            )
        items += [
            {
                "type": "function_call",
                "id": f"fc_{n}",
                "call_id": c.id,
                "name": c.name,
                "arguments": c.json,
                "status": "completed",
            }
            for n, c in enumerate(answer.calls)
        ]
        return items

    def whole(self, answer: Answer) -> dict[str, Any]:
        incomplete = {"max_tokens": "max_output_tokens", "other": "max_messages"}.get(answer.stop)
        items = self._items(answer)
        if answer.stop == "refusal" and not items:
            refusal = {"type": "refusal", "refusal": "I cannot help with that."}
            items = [{"type": "message", "id": "msg_1", "role": "assistant", "content": [refusal]}]
        return {
            "id": "resp_1",
            "object": "response",
            "status": "incomplete" if incomplete else "completed",
            "error": None,
            "incomplete_details": {"reason": incomplete} if incomplete else None,
            "model": MODEL,
            "output": items,
            "usage": {
                "input_tokens": answer.input_tokens,
                "input_tokens_details": {"cached_tokens": answer.cached_tokens},
                "output_tokens": answer.output_tokens,
                "output_tokens_details": {"reasoning_tokens": 0},
                "total_tokens": answer.input_tokens + answer.output_tokens,
            },
        }

    def events(self, answer: Answer) -> list[bytes]:
        def event(kind: str, **data: Any) -> bytes:
            return sse({"type": kind, **data}, kind)

        response = self.whole(answer)
        started = {**response, "status": "in_progress", "output": [], "usage": None}
        out = [event("response.created", response=started), event("response.in_progress", response=started)]
        for index, item in enumerate(response["output"]):
            out.append(event("response.output_item.added", output_index=index, item={**item, "status": "in_progress"}))
            if item["type"] == "message":
                part = item["content"][0]
                kind = "response.refusal.delta" if part["type"] == "refusal" else "response.output_text.delta"
                text = part.get("refusal") or part.get("text", "")
                out += [
                    event(kind, item_id=item["id"], output_index=index, content_index=0, delta=piece)
                    for piece in pieces(text)
                ]
            else:
                out += [
                    event("response.function_call_arguments.delta", item_id=item["id"], output_index=index, delta=piece)
                    for piece in pieces(item["arguments"], 4)
                ]
            out.append(event("response.output_item.done", output_index=index, item=item))
        final = "response.incomplete" if response["status"] == "incomplete" else "response.completed"
        out.append(event(final, response=response))
        return out

    def stream_error(self, message: str) -> bytes:
        return sse({"type": "error", "code": "invalid_request_error", "message": message}, "error")

    def calls_sent(self, body: Any) -> list[tuple[str, str, Any]]:
        return [
            (i["call_id"], i["name"], json.loads(i["arguments"])) for i in body["input"] if i["type"] == "function_call"
        ]

    def results_sent(self, body: Any) -> list[tuple[str, str]]:
        return [(i["call_id"], i["output"]) for i in body["input"] if i["type"] == "function_call_output"]

    def schema_sent(self, body: Any) -> Any:
        return body.get("text", {}).get("format", {}).get("schema")


class GeminiDialect(Dialect):
    name = "gemini"
    adapter = GeminiProvider
    _STOPS: ClassVar[dict[str, str]] = {
        "end": "STOP",
        "tool_use": "STOP",
        "max_tokens": "MAX_TOKENS",
        "refusal": "SAFETY",
        "other": "OTHER",
    }

    def _parts(self, answer: Answer) -> list[dict[str, Any]]:
        parts: list[dict[str, Any]] = [{"text": answer.text}] if answer.text else []
        parts += [
            {"functionCall": {"id": c.id, "name": c.name, "args": json.loads(c.json)}, "thoughtSignature": "c2ln"}
            for c in answer.calls
        ]
        return parts

    def _usage(self, answer: Answer) -> dict[str, int]:
        return {
            "promptTokenCount": answer.input_tokens,
            "cachedContentTokenCount": answer.cached_tokens,
            "candidatesTokenCount": answer.output_tokens,
            "totalTokenCount": answer.input_tokens + answer.output_tokens,
        }

    def _chunk(self, parts: list[dict[str, Any]], answer: Answer, *, final: bool) -> dict[str, Any]:
        candidate: dict[str, Any] = {"content": {"role": "model", "parts": parts}, "index": 0}
        chunk: dict[str, Any] = {"candidates": [candidate], "modelVersion": MODEL, "responseId": "r1"}
        if final:
            candidate["finishReason"] = self._STOPS[answer.stop]
            chunk["usageMetadata"] = self._usage(answer)
        return chunk

    def whole(self, answer: Answer) -> dict[str, Any]:
        return self._chunk(self._parts(answer), answer, final=True)

    def events(self, answer: Answer) -> list[bytes]:
        out = [sse(self._chunk([{"text": piece}], answer, final=False)) for piece in pieces(answer.text)]
        calls = [part for part in self._parts(answer) if "functionCall" in part]
        out += [sse(self._chunk([part], answer, final=False)) for part in calls]
        out.append(sse(self._chunk([{"text": ""}], answer, final=True)))
        return out

    def stream_error(self, message: str) -> bytes:
        return sse({"error": {"code": 400, "message": message, "status": "INVALID_ARGUMENT"}})

    def written_error(self, error: Mapping[str, Any]) -> bytes:
        """An error after a stream began as Google's SDK reads one: JSON on lines of its own, not an event."""
        return json.dumps({"error": dict(error)}, indent=2).encode()

    def calls_sent(self, body: Any) -> list[tuple[str, str, Any]]:
        return [
            (p["functionCall"].get("id", ""), p["functionCall"]["name"], p["functionCall"].get("args", {}))
            for c in body["contents"]
            for p in c["parts"]
            if "functionCall" in p
        ]

    def results_sent(self, body: Any) -> list[tuple[str, str]]:
        found = []
        for content in body["contents"]:
            for part in content["parts"]:
                if "functionResponse" in part:
                    response = part["functionResponse"]["response"]
                    found.append(
                        (part["functionResponse"].get("id", ""), response.get("output", response.get("error")))
                    )
        return found

    def schema_sent(self, body: Any) -> Any:
        return body.get("generationConfig", {}).get("responseFormat", {}).get("text", {}).get("schema")


class ChatCompletionsDialect(Dialect):
    """The format of OpenAI's chat completions, which Mistral and most compatible servers speak."""

    _STOPS: ClassVar[dict[str, str]] = {
        "end": "stop",
        "tool_use": "tool_calls",
        "max_tokens": "length",
        "refusal": "content_filter",
        "other": "function_call",
    }

    def _usage(self, answer: Answer) -> dict[str, Any]:
        return {
            "prompt_tokens": answer.input_tokens,
            "completion_tokens": answer.output_tokens,
            "total_tokens": answer.input_tokens + answer.output_tokens,
            "prompt_tokens_details": {"cached_tokens": answer.cached_tokens},
        }

    def _calls(self, answer: Answer) -> list[dict[str, Any]]:
        return [
            {"id": c.id, "type": "function", "function": {"name": c.name, "arguments": c.json}} for c in answer.calls
        ]

    def whole(self, answer: Answer) -> dict[str, Any]:
        message: dict[str, Any] = {"role": "assistant", "content": answer.text}
        if answer.calls:
            message["tool_calls"] = self._calls(answer)
        return {
            "id": "cmpl-1",
            "object": "chat.completion",
            "created": 1,
            "model": MODEL,
            "choices": [{"index": 0, "message": message, "finish_reason": self._STOPS[answer.stop]}],
            "usage": self._usage(answer),
        }

    def events(self, answer: Answer) -> list[bytes]:
        def chunk(delta: dict[str, Any], finish: str | None = None) -> bytes:
            choice = {"index": 0, "delta": delta, "finish_reason": finish}
            return sse({"id": "cmpl-1", "object": "chat.completion.chunk", "model": MODEL, "choices": [choice]})

        out = [chunk({"role": "assistant", "content": ""})]
        out += [chunk({"content": piece}) for piece in pieces(answer.text)]
        for index, call in enumerate(self._calls(answer)):
            first = {**call, "index": index, "function": {"name": call["function"]["name"], "arguments": ""}}
            out.append(chunk({"tool_calls": [first]}))
            out += [
                chunk({"tool_calls": [{"index": index, "function": {"arguments": piece}}]})
                for piece in pieces(call["function"]["arguments"], 4)
            ]
        out.append(chunk({}, self._STOPS[answer.stop]))
        out.append(
            sse({"id": "cmpl-1", "object": "chat.completion.chunk", "choices": [], "usage": self._usage(answer)})
        )
        out.append(sse("[DONE]"))
        return out

    def stream_error(self, message: str) -> bytes:
        return sse({"error": {"message": message, "type": "invalid_request_error"}})

    def calls_sent(self, body: Any) -> list[tuple[str, str, Any]]:
        return [
            (c["id"], c["function"]["name"], json.loads(c["function"]["arguments"]))
            for m in body["messages"]
            for c in m.get("tool_calls") or []
        ]

    def results_sent(self, body: Any) -> list[tuple[str, str]]:
        return [(m["tool_call_id"], m["content"]) for m in body["messages"] if m["role"] == "tool"]

    def schema_sent(self, body: Any) -> Any:
        return body.get("response_format", {}).get("json_schema", {}).get("schema")


class MistralDialect(ChatCompletionsDialect):
    name = "mistral"
    adapter = MistralProvider


class CompatibleDialect(ChatCompletionsDialect):
    name = "openai_compatible"
    adapter = OpenAICompatibleProvider


DIALECTS: tuple[Dialect, ...] = (
    AnthropicDialect(),
    OpenAIDialect(),
    GeminiDialect(),
    MistralDialect(),
    CompatibleDialect(),
)
