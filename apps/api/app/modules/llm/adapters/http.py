"""What the adapters of the five providers share: a call over plain HTTP (ADR-0009 F4) with one deadline for the
answer and its retries, the errors a refusal becomes, a bounded reader of server-sent events, and the stream of an
answer. An adapter only says how its provider words a request, an answer and an error.

- **Retries** (LLM-03): at most two, within ``LLM_ANSWER_TIMEOUT_SECONDS``, and only when the request was surely not
  run: the connection failed before anything was sent, or the provider answered ``429`` or ``503`` (Anthropic:
  ``529``). Its ``Retry-After`` is waited as given if it fits; without one the wait is exponential, spread by
  jitter. Never after a read timeout, and never once a stream has begun (LLM-13).
- **A parameter a model refuses** (``temperature``, a forced tool, the newer name of the token limit, a structured
  output): the request is sent again without it, and what belongs to the model is left out from then on. This is no
  retry: the provider did not run the refused request.
- **Errors** (LLM-02): the kernel's, and nothing of the provider's words. A log line names the provider, the HTTP
  status and the provider's error type, never its message, which can quote what was sent (LLM-07).
- **Deadline:** one read waits at most as long as was left when the request was sent, and the deadline is checked
  between reads, so a provider that falls silent just before it can run past it by up to that long.
"""

from __future__ import annotations

import json
import logging
import re
import time
import weakref
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Any

import httpx

from app.kernel.errors import (
    BudgetExceededError,
    DependencyUnavailableError,
    DomainError,
    ProviderRejectedError,
)
from app.modules.llm.adapters.check import MAX_RETRIES, HttpModelCheck, equal_jitter, request_id_of
from app.modules.llm.adapters.translate import as_dict, cleaned
from app.modules.llm.domain import (
    ChatEvent,
    ChatRequest,
    ChatResult,
    Completed,
    ContextTooLongError,
    Message,
    ProviderContent,
    Role,
    StopReason,
    TextPart,
    ToolCall,
    Usage,
)

logger = logging.getLogger(__name__)

# The most one answer, whole or streamed, and one server-sent event of it may hold. Far above what an answer of
# 128,000 tokens with its reasoning takes; past it, something is wrong with the other side.
MAX_ANSWER_BYTES = 16 * 1024 * 1024
MAX_EVENT_BYTES = 4 * 1024 * 1024
_MAX_ERROR_BYTES = 64 * 1024  # what of a refusal is read
_QUOTA_RETRY_SECONDS = 3_600  # when to try again after a used-up quota: nothing says when it returns
_IDENTIFIER = re.compile(r"[A-Za-z0-9_.\-]{1,64}")

_BUSY = "The language model is busy. Try again shortly."
_UNAVAILABLE = "The language model is temporarily unavailable. Try again."
_REJECTED = "The language model refused the request. An operator has to check how it is set up."

_QUOTA_CODES = frozenset(
    {
        "insufficient_quota",
        "credit_balance_exhausted",
        "organization_spend_limit_exceeded",
        "project_spend_limit_exceeded",
        "api_key_spend_limit_exceeded",
        "organization_usage_limit_exceeded",
    }
)
_TOO_LONG_CODES = frozenset({"context_length_exceeded", "3059"})  # OpenAI's, and Mistral's
_TOO_LONG_WORDS = (
    "prompt is too long",
    "prompt too long",
    "maximum context length",
    "context window",
    "exceed context limit",
    "input token count",
    "exceeds the maximum number of tokens",
)
_FILTER_CODES = frozenset({"content_filter", "content_policy_violation"})
_FILTER_WORDS = ("content filtering policy", "content management policy", "safety system", "usage policy")
_BUSY_KINDS = frozenset({"rate_limit_error", "rate_limit_exceeded", "rate_limited", "RESOURCE_EXHAUSTED"})
_OVERLOADED_KINDS = frozenset({"overloaded_error", "service_unavailable_error", "server_is_overloaded", "UNAVAILABLE"})

# The words a refusal uses for a part of a request, in the order they are looked for. The first four belong to the
# model and stay left out; a schema belongs to one request.
_PARTS = {
    "temperature": ("temperature",),
    "tool_choice": ("tool_choice", "tool choice", "toolconfig", "tool_config", "function_calling_config"),
    "max_tokens": ("max_completion_tokens",),
    "stream_options": ("stream_options",),
    "schema": ("response_format", "responseformat", "response_schema", "output_config", "text.format", "json_schema"),
}
_OF_THE_REQUEST = frozenset({"schema"})


class Verdict(Enum):
    """What a provider's error means for the caller."""

    QUOTA = auto()  # the account's quota or credit is used up
    TOO_LONG = auto()  # the model cannot read this much
    FILTERED = auto()  # a content filter refused it: an answer, not a failure
    BUSY = auto()  # this key's rate is limited: not run
    OVERLOADED = auto()  # not run
    REJECTED = auto()  # the key, the model or the request is refused
    UNAVAILABLE = auto()  # anything else: it may have run


@dataclass(frozen=True, slots=True)
class ProviderError:
    """What a provider said went wrong. ``message`` is read to tell the errors apart and goes no further."""

    status: int | None  # None for an error inside a stream or an answer
    kind: str = ""
    code: str = ""
    param: str = ""
    message: str = ""
    details: Any = None

    @property
    def identifier(self) -> str:
        """The error's name for a log line: bounded, so that a provider can put nothing else there."""
        return next((value for value in (self.kind, self.code) if _IDENTIFIER.fullmatch(value)), "unknown")


def _text(value: Any) -> str:
    return str(value) if isinstance(value, (str, int)) and not isinstance(value, bool) else ""


def provider_error(status: int | None, body: Any) -> ProviderError:
    """The error in ``body``, in any of the shapes the providers and the compatible servers use."""
    outer = as_dict(body)
    inner = outer.get("error")
    if isinstance(inner, str):
        return ProviderError(status, message=inner)
    error = inner if isinstance(inner, dict) else outer
    said = error.get("message") or error.get("detail") or ""
    return ProviderError(
        status,
        kind=_text(error.get("type")) or _text(error.get("status")),
        code=_text(error.get("code")),
        param=_text(error.get("param")),
        message=said if isinstance(said, str) else json.dumps(said),
        details=error.get("details"),
    )


class ReportedError(Exception):
    """An error that arrived inside a stream or a whole answer."""

    def __init__(self, error: ProviderError) -> None:
        super().__init__(error.identifier)
        self.error = error


class BrokenAnswerError(Exception):
    """An answer that cannot be used: cut off, too large, too late, or not in the provider's own format."""


@dataclass(frozen=True, slots=True)
class ServerSentEvent:
    event: str
    data: str


def server_sent_events(chunks: Iterable[bytes], *, max_event_bytes: int = MAX_EVENT_BYTES) -> Iterator[ServerSentEvent]:
    """The events of a ``text/event-stream``: a line ends with CR, LF or both, a blank line ends an event, a line
    that starts with a colon is a comment, and an event the stream ends inside is dropped. A line is decoded only once
    it is whole, so a character the network cut in two is never seen half."""
    pending = b""
    name, size = "", 0
    data: list[str] = []

    def lines_of(buffer: bytes) -> Iterator[bytes]:
        nonlocal pending
        lines = buffer.splitlines(keepends=True)
        # The last piece is not whole yet; one that ends in CR may still get its LF.
        pending = lines.pop() if lines and not lines[-1].endswith(b"\n") else b""
        yield from lines

    def ends() -> Iterator[bytes]:
        for chunk in chunks:
            yield from lines_of(pending + chunk)
            if size + len(pending) > max_event_bytes:  # a line that never ends is held whole, too
                raise BrokenAnswerError("too_large")
        if pending.endswith(b"\r"):
            yield pending

    for raw in ends():
        line = raw.rstrip(b"\r\n")
        if not line:
            if joined := "\n".join(data):
                yield ServerSentEvent(name, joined)
            name, data, size = "", [], 0
        elif not line.startswith(b":"):
            field_name, _, value = line.partition(b":")
            value = value.removeprefix(b" ")
            if field_name == b"event":
                name = value.decode("utf-8", "replace")
            elif field_name == b"data":
                data.append(value.decode("utf-8", "replace"))
                size += len(value)
        if size > max_event_bytes:
            raise BrokenAnswerError("too_large")


def event_data(event: ServerSentEvent) -> dict[str, Any]:
    try:
        data = json.loads(event.data)
    except (ValueError, RecursionError) as exc:
        raise BrokenAnswerError("malformed") from exc
    if not isinstance(data, dict):
        raise BrokenAnswerError("malformed")
    return data


@dataclass(frozen=True, slots=True)
class Call:
    """One request to a provider: its path under the base URL, its JSON body, and the parts it carries that a model
    may refuse (see ``_PARTS``)."""

    path: str
    body: Mapping[str, Any]
    carries: frozenset[str] = field(default_factory=frozenset)


class _NotSentError(Exception):
    """The connection failed before the request left: the provider never saw it."""


class AnswerStream:
    """The events of one answer. ``close`` closes the connection, whether or not anything was read."""

    def __init__(self, events: Iterator[ChatEvent], close: Callable[[], None]) -> None:
        self._events = events
        self._close = weakref.finalize(self, close)

    def __iter__(self) -> AnswerStream:
        return self

    def __next__(self) -> ChatEvent:
        try:
            return next(self._events)
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        closing = getattr(self._events, "close", None)
        try:
            if closing is not None:
                closing()
        finally:
            self._close()


class HttpChatModel(HttpModelCheck):
    """A chat model reached over HTTP, and its connectivity check (LLM-05). A subclass names its provider, its
    headers, and how a request, an answer, a stream and an error are worded."""

    default_base_url = ""

    def __init__(
        self,
        *,
        model: str,
        timeout_seconds: float,
        api_key: str | None = None,
        base_url: str | None = None,
        answer_timeout_seconds: float = 120.0,
        sleep: Callable[[float], None] = time.sleep,
        jitter: Callable[[float], float] = equal_jitter,
    ) -> None:
        super().__init__(
            model=model,
            timeout_seconds=timeout_seconds,
            base_url=base_url or self.default_base_url,
            headers=self.headers(api_key) if api_key else {},
            sleep=sleep,
            jitter=jitter,
        )
        self._answer_timeout = answer_timeout_seconds
        # Parts of a request this model refused once, left out for as long as the process runs.
        self._refused: frozenset[str] = frozenset()

    @property
    def provider(self) -> str:
        return self.name

    @property
    def model(self) -> str:
        return self._model

    # --------------------------------------------------------------------------------------- what a subclass words

    def headers(self, api_key: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {api_key}"}

    def _call(self, request: ChatRequest, *, stream: bool, without: frozenset[str]) -> Call:
        """The request in the provider's words, leaving out the parts in ``without``."""
        raise NotImplementedError

    def _answer(self, data: dict[str, Any]) -> ChatResult:
        """A whole answer; ``ReportedError`` for an error inside it, ``BrokenAnswerError`` for what is no answer."""
        raise NotImplementedError

    def _events(self, events: Iterator[ServerSentEvent]) -> Iterator[ChatEvent]:
        """The answer's events, ``Completed`` last; raises like ``_answer``, and ``BrokenAnswerError`` if the
        provider's last event never came."""
        raise NotImplementedError

    def _verdict(self, error: ProviderError) -> Verdict:
        """What ``error`` means. A subclass adds its provider's own signs and asks this for the rest."""
        status, words = error.status, error.message.lower()
        refusal = status in (400, 422, None)
        if status == 402 or error.code in _QUOTA_CODES or error.kind in _QUOTA_CODES:
            return Verdict.QUOTA
        if status == 413 or error.code in _TOO_LONG_CODES or (refusal and any(w in words for w in _TOO_LONG_WORDS)):
            return Verdict.TOO_LONG
        if error.code in _FILTER_CODES or error.kind in _FILTER_CODES:
            return Verdict.FILTERED
        if refusal and any(sign in words for sign in _FILTER_WORDS):
            return Verdict.FILTERED
        if status == 429 or error.kind in _BUSY_KINDS or error.code in _BUSY_KINDS:
            return Verdict.BUSY
        if status == 503 or error.kind in _OVERLOADED_KINDS or error.code in _OVERLOADED_KINDS:
            return Verdict.OVERLOADED
        if status is not None and status != 408 and 300 <= status < 500:
            return Verdict.REJECTED  # a redirect too: it is never followed
        return Verdict.UNAVAILABLE

    def _asked_delay(self, error: ProviderError) -> float | None:
        """A wait the provider names in the error itself rather than in ``Retry-After``."""
        return None

    # ------------------------------------------------------------------------------------------------------- calls

    def complete(self, request: ChatRequest) -> ChatResult:
        deadline = time.monotonic() + self._answer_timeout
        response = self._open(request, stream=False, deadline=deadline)
        if response is None:
            return self._refusal()
        try:
            body = b"".join(_bounded(response, deadline))
            try:
                data = json.loads(body)
            except (ValueError, RecursionError) as exc:
                raise BrokenAnswerError("malformed") from exc
            return self._answer(as_dict(data))
        except ReportedError as reported:
            return self._reported(reported.error, "answer")
        except (httpx.HTTPError, BrokenAnswerError) as exc:
            raise self._lost("answer", response, exc) from None
        finally:
            response.close()

    def stream(self, request: ChatRequest) -> Iterator[ChatEvent]:
        """What refuses the call is raised here; what goes wrong later, by the iterator."""
        deadline = time.monotonic() + self._answer_timeout
        response = self._open(request, stream=True, deadline=deadline)
        if response is None:
            return AnswerStream(iter([Completed(self._refusal())]), lambda: None)
        return AnswerStream(self._stream_events(response, deadline), response.close)

    def _stream_events(self, response: httpx.Response, deadline: float) -> Iterator[ChatEvent]:
        try:
            yield from self._events(server_sent_events(_bounded(response, deadline)))
        except ReportedError as reported:
            yield Completed(self._reported(reported.error, "stream"))
        except (httpx.HTTPError, BrokenAnswerError) as exc:
            raise self._lost("stream", response, exc) from None
        finally:
            response.close()

    def _open(self, request: ChatRequest, *, stream: bool, deadline: float) -> httpx.Response | None:
        """The provider's ``200`` with its body unread; None when a content filter refused the request."""
        action = "stream" if stream else "answer"
        without = self._refused
        attempt = 0
        while True:
            call = self._call(request, stream=stream, without=without)
            response: httpx.Response | None = None
            status: int | None = None
            delay: float | None = None
            failure: DomainError
            try:
                response = self._send(call, deadline)
            except _NotSentError as exc:
                delay, failure, error_type = self._backoff(attempt), DependencyUnavailableError(_UNAVAILABLE), str(exc)
            except httpx.HTTPError as exc:  # sent, perhaps run: a read timeout or a lost connection
                failure, error_type = DependencyUnavailableError(_UNAVAILABLE), type(exc).__name__
            else:
                status = response.status_code
                if status == 200:
                    return response
                error = _error_of_response(response)
                verdict = self._verdict(error)
                if verdict is Verdict.REJECTED and status in (400, 422):
                    part = _refused_part(error, call.carries - without)
                    if part is not None:
                        without |= {part}
                        if part not in _OF_THE_REQUEST:
                            self._refused |= {part}
                        continue
                if verdict is Verdict.FILTERED:
                    return None
                if verdict in (Verdict.BUSY, Verdict.OVERLOADED):
                    delay = self._retry_delay(response, error, attempt)
                failure, error_type = _exception(verdict), error.identifier
            if delay is None or attempt == MAX_RETRIES or time.monotonic() + delay >= deadline:
                self._log_failure(action, status, error_type, response)
                raise failure
            self._sleep(delay)
            attempt += 1

    def _send(self, call: Call, deadline: float) -> httpx.Response:
        remaining = max(deadline - time.monotonic(), 0.001)
        request = self._client.build_request(
            "POST",
            call.path,
            content=_encoded(call.body),
            headers={"Content-Type": "application/json"},
            timeout=remaining,
        )
        try:
            return self._client.send(request, stream=True)
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as exc:
            raise _NotSentError(type(exc).__name__) from None

    def _retry_delay(self, response: httpx.Response, error: ProviderError, attempt: int) -> float | None:
        if response.headers.get("x-should-retry") == "false":
            return None
        given = response.headers.get("retry-after", "")
        if given.isascii() and given.isdigit():
            return float(given)
        asked = self._asked_delay(error)
        return self._backoff(attempt) if asked is None else asked

    def _refusal(self) -> ChatResult:
        return ChatResult(Message(Role.ASSISTANT, ()), StopReason.REFUSAL, Usage(), self.name, self._model)

    def _reported(self, error: ProviderError, action: str) -> ChatResult:
        """The answer that stands for an error inside a stream or an answer: a filtered one, else it is raised."""
        verdict = self._verdict(error)
        if verdict is Verdict.FILTERED:
            return self._refusal()
        self._log_failure(action, None, error.identifier, None)
        raise _exception(verdict) from None

    def _lost(self, action: str, response: httpx.Response, exc: Exception) -> DependencyUnavailableError:
        error_type = str(exc) if isinstance(exc, BrokenAnswerError) else type(exc).__name__
        self._log_failure(action, response.status_code, error_type, response)
        return DependencyUnavailableError(_UNAVAILABLE)

    def _log_failure(self, action: str, status: int | None, error_type: str, response: httpx.Response | None) -> None:
        extra = {"provider": self.name, "action": action, "http_status": status, "error_type": error_type}
        if response is not None and (request_id := request_id_of(response, self.request_id_header)):
            extra["provider_request_id"] = request_id
        logger.warning("llm_call_failed", extra=extra)

    # ------------------------------------------------------------------------------------------- shared by adapters

    def _own_content(self, message: Message) -> Any:
        """What this provider and model returned with the answer ``message``, to send back as it is (LLM-16)."""
        raw = message.raw
        if message.role is Role.ASSISTANT and raw and (raw.provider, raw.model) == (self.name, self._model):
            return raw.content
        return None

    def _chat_result(
        self,
        *,
        text: str,
        calls: list[ToolCall],
        reason: StopReason,
        usage: Usage,
        content: Any,
    ) -> ChatResult:
        """The answer in the domain's terms. A refusal runs no tool; a model that asked for tools stopped for them."""
        if reason is StopReason.REFUSAL and calls:
            calls, content = [], None
        elif calls and reason in (StopReason.END, StopReason.OTHER):
            reason = StopReason.TOOL_USE
        elif not calls and reason is StopReason.TOOL_USE:
            reason = StopReason.OTHER
        parts = ((TextPart(text),) if text else ()) + tuple(calls)
        raw = ProviderContent(self.name, self._model, cleaned(content)) if content and parts else None
        return ChatResult(Message(Role.ASSISTANT, parts, raw), reason, usage, self.name, self._model)


def joined(*parts: str | None) -> str:
    """The system text: what the caller set, then what the adapter has to add."""
    return "\n\n".join(part for part in parts if part)


def tool_output(content: str, is_error: bool) -> str:
    """A tool's result for a provider that has no flag for a failed call."""
    return f"Error: {content}" if is_error else content


def _encoded(body: Mapping[str, Any]) -> bytes:
    try:
        return json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
    except UnicodeEncodeError:  # half a character, from a tool's result: written as an escape
        return json.dumps(body, ensure_ascii=True, separators=(",", ":")).encode()


def raw_chunks(response: httpx.Response) -> Iterator[bytes]:
    """The body as it was sent. No compression is asked for, and an answer that is compressed anyway is not one of the
    provider's: it is never decompressed, since a small one can grow past any bound before the bound counts it."""
    if response.headers.get("content-encoding", "identity").strip().lower() != "identity":
        raise BrokenAnswerError("encoded")
    yield from response.iter_raw()


def _bounded(response: httpx.Response, deadline: float) -> Iterator[bytes]:
    total = 0
    for chunk in raw_chunks(response):
        total += len(chunk)
        if total > MAX_ANSWER_BYTES:
            raise BrokenAnswerError("too_large")
        if time.monotonic() > deadline:
            raise BrokenAnswerError("timeout")
        yield chunk


def _error_of_response(response: httpx.Response) -> ProviderError:
    read = bytearray()
    try:
        for chunk in raw_chunks(response):
            read += chunk
            if len(read) >= _MAX_ERROR_BYTES:
                break
    except (httpx.HTTPError, BrokenAnswerError):
        read.clear()  # the status still says what happened
    finally:
        response.close()
    try:
        body = json.loads(bytes(read))
    except (ValueError, RecursionError):
        body = None
    return provider_error(response.status_code, body)


def _refused_part(error: ProviderError, carried: frozenset[str]) -> str | None:
    """Which part of the request the refusal is about, if the request carried it."""
    said = f"{error.param} {error.message}".lower()
    return next((part for part, words in _PARTS.items() if part in carried and any(w in said for w in words)), None)


def _exception(verdict: Verdict) -> DomainError:
    """The kernel's error for ``verdict``."""
    match verdict:
        case Verdict.QUOTA:
            return BudgetExceededError(_QUOTA_RETRY_SECONDS)
        case Verdict.TOO_LONG:
            return ContextTooLongError()
        case Verdict.BUSY:
            return DependencyUnavailableError(_BUSY)
        case Verdict.REJECTED:
            return ProviderRejectedError(_REJECTED)
        case _:
            return DependencyUnavailableError(_UNAVAILABLE)
