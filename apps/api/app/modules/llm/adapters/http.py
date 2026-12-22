"""What the adapters of the five providers share: a call over plain HTTP (ADR-0009 F4) with one deadline for the
answer and its retries, the errors a refusal becomes, a bounded reader of server-sent events, and the stream of an
answer. An adapter only says how its provider words a request, an answer and an error.

- **Retries** (LLM-03): at most two, within ``LLM_ANSWER_TIMEOUT_SECONDS``, and only when the request was surely not
  run: the connection failed before anything was sent, or the provider answered ``429`` or ``503`` (Anthropic:
  also ``529``). The status alone says so; what the body calls the error only chooses it. A wait the provider names
  (``retry-after-ms``, ``Retry-After`` in seconds or as a date) is waited as given if it fits; without one the wait
  is exponential, spread by jitter. Never after a read timeout, and never once a stream has begun (LLM-13).
- **A parameter a model refuses** (``temperature``, a forced tool, the older name of the token limit,
  ``stream_options``, a structured output), recognised as ``errors.py`` says: the request is sent again without it, and
  ``llm_parameter_dropped`` names it in a log line. What belongs to the model is left out from then on, but only once
  the request without it was answered. This is no retry: the provider did not run the refused request.
- **No tool call where none was asked for** (LLM-12): some servers ignore ``tool_choice``. The answer to
  ``ToolChoice.NONE`` loses any call, so that a tool loop ends; its tools are still sent.
- **Errors** (LLM-02): the kernel's, and nothing of the provider's words. A log line names the provider, the HTTP
  status and the provider's error type, never its message, which can quote what was sent (LLM-07).
- **Deadline:** one for the answer and its retries: the configured time, or the caller's
  ``ChatRequest.timeout_seconds`` if that is shorter; with none left, nothing is sent. It is checked after every read
  of an answer, of a refusal and of a list of models, and before a request is sent again. It cannot cut a wait short:
  connecting, sending, and each read of the headers or of a body wait at most as long as was left when that request was
  sent, so a provider that falls silent can hold a call for one more such wait past the deadline. Headers, and the line
  that gives a chunk's size in a chunked body, that arrive a few bytes at a time are not held to it until they are
  complete (the HTTP library bounds their size).
"""

from __future__ import annotations

import json
import logging
import math
import time
import weakref
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC
from email.utils import parsedate_to_datetime
from typing import Any, ClassVar

import httpx

from app.kernel.errors import DependencyUnavailableError, DomainError
from app.modules.llm.adapters.check import MAX_RETRIES, HttpModelCheck, equal_jitter, request_id_of
from app.modules.llm.adapters.errors import (
    OF_THE_REQUEST,
    UNAVAILABLE_WORDS,
    ProviderError,
    ReportedError,
    Verdict,
    exception_for,
    may_have_run,
    provider_error,
    refused_part,
    verdict_of,
)
from app.modules.llm.adapters.translate import as_dict, cleaned
from app.modules.llm.domain import (
    ChatRequest,
    ChatResult,
    Completed,
    Counted,
    Message,
    ModelEvent,
    ProviderContent,
    Role,
    StopReason,
    TextDelta,
    TextPart,
    ToolCall,
    ToolChoice,
    UnansweredError,
    Usage,
)

logger = logging.getLogger(__name__)

# The most one answer, whole or streamed, and one server-sent event of it may hold. Far above what an answer of
# 128,000 tokens with its reasoning takes; past it, something is wrong with the other side.
MAX_ANSWER_BYTES = 16 * 1024 * 1024
MAX_EVENT_BYTES = 4 * 1024 * 1024
_MAX_ERROR_BYTES = 64 * 1024  # what of a refusal is read
_UNUSED_FIELDS = frozenset({b"id", b"retry"})  # fields of an event that nothing here reads
# The name of the event that holds the lines of a stream which are no field: no line of one can hold a newline.
OTHER_LINES = "\n"


class BrokenAnswerError(Exception):
    """An answer that cannot be used: cut off, too large, too late, or not in the provider's own format."""


@dataclass(frozen=True, slots=True)
class ServerSentEvent:
    event: str
    data: str


def server_sent_events(
    chunks: Iterable[bytes], *, max_event_bytes: int = MAX_EVENT_BYTES, keep_other_lines: bool = False
) -> Iterator[ServerSentEvent]:
    """The events of a ``text/event-stream``: a line ends with CR, LF or both, a blank line ends an event, a line
    that starts with a colon is a comment, and an event the stream ends inside is dropped. A line is decoded only once
    it is whole, so a character the network cut in two is never seen half.

    With ``keep_other_lines``, the lines that are no field of an event come last, together, as an event named
    ``OTHER_LINES``: a provider may write an error there. They are held within the same bound as an event."""
    pending = bytearray()
    name, size = "", 0
    data: list[str] = []
    other = bytearray()

    def lines_of(chunk: bytes) -> Iterator[bytes]:
        nonlocal pending
        # Only a chunk that can end a line is split: what has come of a long line is not copied for each of its pieces.
        if b"\n" not in chunk and b"\r" not in chunk and not pending.endswith(b"\r"):
            pending += chunk
            return
        lines = b"".join((pending, chunk)).splitlines(keepends=True)
        # The last piece is not whole yet; one that ends in CR may still get its LF.
        pending = bytearray(lines.pop()) if lines and not lines[-1].endswith(b"\n") else bytearray()
        yield from lines

    def ends() -> Iterator[bytes]:
        for chunk in chunks:
            yield from lines_of(chunk)
            if size + len(pending) > max_event_bytes:  # a line that never ends is held whole, too
                raise BrokenAnswerError("too_large")
        if pending.endswith(b"\r"):
            yield bytes(pending)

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
            elif keep_other_lines and field_name not in _UNUSED_FIELDS:
                other += line + b"\n"
        if size > max_event_bytes or len(other) > max_event_bytes:
            raise BrokenAnswerError("too_large")
    if keep_other_lines:
        # The stream may end without ending its last line; an event's unfinished line is dropped as before.
        last = bytes(pending)
        if not last.endswith(b"\r") and last.partition(b":")[0] not in {b"", b"data", b"event"} | _UNUSED_FIELDS:
            other += last + b"\n"
        if other:
            yield ServerSentEvent(OTHER_LINES, other.decode("utf-8", "replace"))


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
    """One request to a provider: its path under the base URL, its JSON body, the parts it carries that a model may
    refuse (see ``errors.py``), and whether its answer keeps the provider's content to send back: not where the adapter
    added words to the request that the next one will not hold."""

    path: str
    body: Mapping[str, Any]
    carries: frozenset[str] = field(default_factory=frozenset)
    keeps_content: bool = True


class _NotSentError(Exception):
    """The connection failed before the request left: the provider never saw it."""


class AnswerStream:
    """The events of one answer. ``close`` closes the connection, whether or not anything was read."""

    def __init__(self, events: Iterator[ModelEvent], close: Callable[[], None]) -> None:
        self._events = events
        self._close = weakref.finalize(self, close)

    def __iter__(self) -> AnswerStream:
        return self

    def __next__(self) -> ModelEvent:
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
    # The statuses that say a request was not run, the only answers after which it is sent again (LLM-03).
    retried_statuses: ClassVar[frozenset[int]] = frozenset({429, 503})
    # Whether ``_events`` also gets the lines of a stream that are no event, as an event named ``OTHER_LINES``.
    reads_other_lines: ClassVar[bool] = False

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

    def _events(self, events: Iterator[ServerSentEvent]) -> Iterator[ModelEvent]:
        """The answer's events, ``Completed`` last; raises like ``_answer``, and ``BrokenAnswerError`` if the
        provider's last event never came."""
        raise NotImplementedError

    def _verdict(self, error: ProviderError) -> Verdict:
        """What ``error`` means. A subclass adds its provider's own signs and asks this for the rest."""
        return verdict_of(error)

    def _asked_delay(self, error: ProviderError) -> float | None:
        """A wait the provider names in the error itself rather than in ``Retry-After``."""
        return None

    # ------------------------------------------------------------------------------------------------------- calls

    def complete(self, request: ChatRequest) -> ChatResult:
        deadline = self._deadline(request)
        opened = self._open(request, stream=False, deadline=deadline)
        if opened is None:
            return self._refusal()
        response, call = opened
        try:
            body = b"".join(read_bounded(response, deadline, MAX_ANSWER_BYTES))
            try:
                data = json.loads(body)
            except (ValueError, RecursionError) as exc:
                raise BrokenAnswerError("malformed") from exc
            return _as_asked(self._answer(as_dict(data)), request, call)
        except ReportedError as reported:
            return self._reported(reported, "answer")
        except (httpx.HTTPError, BrokenAnswerError) as exc:
            raise self._lost("answer", response, exc) from None
        finally:
            response.close()

    def stream(self, request: ChatRequest) -> Iterator[ModelEvent]:
        """What refuses the call is raised here; what goes wrong later, by the iterator."""
        deadline = self._deadline(request)
        opened = self._open(request, stream=True, deadline=deadline)
        if opened is None:
            return AnswerStream(iter([Completed(self._refusal())]), lambda: None)
        response, call = opened
        return AnswerStream(self._stream_events(response, request, call, deadline), response.close)

    def _deadline(self, request: ChatRequest) -> float:
        """When this call has to be over (LLM-03)."""
        given = request.timeout_seconds
        # The configured time comes first in ``min``, so that a value that is no number changes nothing.
        seconds = self._answer_timeout if given is None else min(self._answer_timeout, given)
        return time.monotonic() + seconds

    def _stream_events(
        self, response: httpx.Response, request: ChatRequest, call: Call, deadline: float
    ) -> Iterator[ModelEvent]:
        passed: list[str] = []
        try:
            chunks = read_bounded(response, deadline, MAX_ANSWER_BYTES)
            events = server_sent_events(chunks, keep_other_lines=self.reads_other_lines)
            for event in self._events(events):
                if isinstance(event, TextDelta):
                    passed.append(event.text)
                elif isinstance(event, Completed):
                    event = Completed(_as_asked(event.result, request, call))
                yield event
        except ReportedError as reported:
            if reported.usage.total_tokens:  # what it had used by then, for the count of a stream that fails here
                yield Counted(reported.usage)
            yield Completed(self._reported(reported, "stream", passed="".join(passed)))
        except (httpx.HTTPError, BrokenAnswerError) as exc:
            raise self._lost("stream", response, exc) from None
        finally:
            response.close()

    def _open(self, request: ChatRequest, *, stream: bool, deadline: float) -> tuple[httpx.Response, Call] | None:
        """The provider's ``200`` with its body unread, and the request that got it; None when a content filter refused
        the request."""
        action = "stream" if stream else "answer"
        without = self._refused
        dropped: set[str] = set()
        attempt = 0
        while True:
            if time.monotonic() >= deadline:  # nothing is sent with no time left to read the answer
                self._log_failure(action, None, "timeout", None)
                raise DependencyUnavailableError(UNAVAILABLE_WORDS)
            call = self._call(request, stream=stream, without=without)
            response: httpx.Response | None = None
            status: int | None = None
            delay: float | None = None
            failure: DomainError
            try:
                response = self._send(call, deadline)
            except _NotSentError as exc:
                delay, failure, error_type = (
                    self._backoff(attempt),
                    DependencyUnavailableError(UNAVAILABLE_WORDS),
                    str(exc),
                )
            except httpx.HTTPError as exc:  # sent, perhaps run: a read timeout or a lost connection
                failure, error_type = UnansweredError(UNAVAILABLE_WORDS), type(exc).__name__
            else:
                status = response.status_code
                if status == 200:
                    self._refused |= dropped - OF_THE_REQUEST  # the request without them was answered
                    return response, call
                error = error_of_response(response, deadline)
                verdict = self._verdict(error)
                if verdict is Verdict.REJECTED and status in (400, 422):
                    part = refused_part(error, call.carries - without)
                    if part is not None:
                        without |= {part}
                        dropped.add(part)
                        extra = {"provider": self.name, "model": self._model, "parameter": part}
                        logger.warning("llm_parameter_dropped", extra=extra)
                        continue
                if verdict is Verdict.FILTERED:
                    return None
                if status in self.retried_statuses and verdict in (Verdict.BUSY, Verdict.OVERLOADED):
                    delay = self._retry_delay(response, error, attempt)
                failure, error_type = exception_for(verdict, self._named_wait(response, error)), error.identifier
                if may_have_run(error):
                    failure = UnansweredError(UNAVAILABLE_WORDS)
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
        given = self._named_wait(response, error)
        return self._backoff(attempt) if given is None else given

    def _named_wait(self, response: httpx.Response, error: ProviderError) -> float | None:
        """The wait the provider asked for: in a header, else in the error itself."""
        given = _retry_after(response.headers)
        return self._asked_delay(error) if given is None else given

    def _refusal(self, text: str = "", usage: Usage | None = None) -> ChatResult:
        parts = (TextPart(text),) if text else ()
        return ChatResult(Message(Role.ASSISTANT, parts), StopReason.REFUSAL, usage or Usage(), self.name, self._model)

    def _reported(self, reported: ReportedError, action: str, *, passed: str = "") -> ChatResult:
        """The answer that stands for an error inside a stream or an answer: for a filtered one, what was passed on to
        the caller and the tokens counted by then; else it is raised."""
        verdict = self._verdict(reported.error)
        if verdict is Verdict.FILTERED:
            return self._refusal(passed, reported.usage)
        self._log_failure(action, None, reported.error.identifier, None)
        if verdict in (Verdict.UNAVAILABLE, Verdict.OVERLOADED):  # it failed while it answered: it ran and is billed
            raise UnansweredError(UNAVAILABLE_WORDS, usage=reported.usage) from None
        raise exception_for(verdict) from None

    def _lost(self, action: str, response: httpx.Response, exc: Exception) -> UnansweredError:
        error_type = str(exc) if isinstance(exc, BrokenAnswerError) else type(exc).__name__
        self._log_failure(action, response.status_code, error_type, response)
        return UnansweredError(UNAVAILABLE_WORDS)

    def _log_failure(self, action: str, status: int | None, error_type: str, response: httpx.Response | None) -> None:
        extra = {"provider": self.name, "action": action, "http_status": status, "error_type": error_type}
        if response is not None and (request_id := request_id_of(response, self.request_id_header)):
            extra["provider_request_id"] = request_id
        logger.warning("llm_call_failed", extra=extra)

    # ------------------------------------------------------------------------------------------- shared by adapters

    def _kept(self, content: Any) -> Any:
        """What of an answer's content is kept with its ``Message``, to be sent back."""
        return content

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
        raw = ProviderContent(self.name, self._model, self._kept(cleaned(content))) if content and parts else None
        return ChatResult(Message(Role.ASSISTANT, parts, raw), reason, usage, self.name, self._model)


def _as_asked(result: ChatResult, request: ChatRequest, call: Call) -> ChatResult:
    """The answer as this request may have it, whatever the provider sent."""
    if not call.keeps_content:
        result = _without_content(result)
    if request.tool_choice is ToolChoice.NONE and result.tool_calls:
        # Without its calls the provider's own content no longer says what the answer does, and would ask for results.
        parts = tuple(part for part in result.message.parts if isinstance(part, TextPart))
        reason = StopReason.END if result.stop_reason is StopReason.TOOL_USE else result.stop_reason
        result = replace(result, message=replace(result.message, parts=parts, raw=None), stop_reason=reason)
    return result


def _without_content(result: ChatResult) -> ChatResult:
    return replace(result, message=replace(result.message, raw=None))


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


def _retry_after(headers: httpx.Headers) -> float | None:
    """The wait a response names: ``retry-after-ms``, else ``Retry-After`` in seconds or as a date."""
    try:
        milliseconds = float(headers.get("retry-after-ms", ""))
    except ValueError:
        pass
    else:
        if math.isfinite(milliseconds) and milliseconds >= 0:
            return milliseconds / 1000
    given = headers.get("retry-after", "").strip()
    if given.isascii() and given.isdigit():  # ``isdigit`` alone also takes superscripts, which are no number
        return float(given)
    try:
        date = parsedate_to_datetime(given)
        if date.tzinfo is None:  # a date without a zone is one in UTC
            date = date.replace(tzinfo=UTC)
        return max(date.timestamp() - time.time(), 0.0)
    except (TypeError, ValueError, OverflowError):
        return None


def raw_chunks(response: httpx.Response) -> Iterator[bytes]:
    """The body as it was sent. No compression is asked for, and an answer that is compressed anyway is not one of the
    provider's: it is never decompressed, since a small one can grow past any bound before the bound counts it."""
    if response.headers.get("content-encoding", "identity").strip().lower() != "identity":
        raise BrokenAnswerError("encoded")
    yield from response.iter_raw()


def read_bounded(response: httpx.Response, deadline: float, max_bytes: int) -> Iterator[bytes]:
    """The body as it arrives, for every body that is read: an answer, a refusal, a list of models. It ends past
    ``max_bytes``, and at the first read that returns after ``deadline``."""
    total = 0
    for chunk in raw_chunks(response):
        total += len(chunk)
        if total > max_bytes:
            raise BrokenAnswerError("too_large")
        if time.monotonic() > deadline:
            raise BrokenAnswerError("timeout")
        yield chunk


def error_of_response(response: httpx.Response, deadline: float) -> ProviderError:
    """What a response that is no ``200`` says, read within the bounds of every body, and the response closed."""
    try:
        read = b"".join(read_bounded(response, deadline, _MAX_ERROR_BYTES))
    except (httpx.HTTPError, BrokenAnswerError):
        read = b""  # the status still says what happened
    finally:
        response.close()
    try:
        body = json.loads(read)
    except (ValueError, RecursionError):
        body = None
    return provider_error(response.status_code, body)
