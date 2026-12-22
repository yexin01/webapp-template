"""Text generation for the other modules: the only way to the configured chat model (LLM-11)."""

from __future__ import annotations

import json
import time
import weakref
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from functools import partial

from pydantic import BaseModel, ValidationError

from app.kernel.application.rate_limit import RateLimiter
from app.kernel.errors import DependencyUnavailableError, NotConfiguredError
from app.modules.llm.domain import (
    Caller,
    ChatEvent,
    ChatRequest,
    ChatResult,
    Counted,
    Message,
    ModelEvent,
    StopReason,
    TextDelta,
    UnansweredError,
    Usage,
)
from app.modules.llm.ports import ChatModel
from app.modules.llm.service.limits import CallLimits, sent_characters
from app.modules.llm.service.usage import UsageMeter, charged, unfinished

_REPAIR = (
    "Your answer does not fit the required JSON schema. The problems are:\n{problems}\n"
    "Answer again with only the corrected JSON object."
)
_UNUSABLE = "The model did not give a usable answer. Try again."


@dataclass(frozen=True)
class _Sent:
    """A call on its way to the provider, as much of it as counting it needs."""

    caller: Caller
    model: ChatModel
    characters: int
    most: int | None  # the output tokens it may write
    at: float  # when it left, on the service's monotonic clock


class LanguageModelService:
    """``generate``, ``stream`` and ``generate_object`` raise ``NotConfiguredError`` while no model is configured
    (``LLM_MODE=disabled``), and otherwise the errors of ``app.modules.llm.ports``.

    Before the model is called (LLM-17): ``ContextTooLongError`` for more than ``max_input_characters``, then
    ``RateLimitedError`` while ``max_concurrent_calls`` are in flight or past the caller's calls of the minute, then
    ``BudgetExceededError`` when the day's tokens are used up. A call that asks for no ``max_output_tokens``, or for
    more than the limit, gets the limit. Every call that reached the provider is counted (``usage``, LLM-15): by what
    the provider said it used, and one that ends without saying by the time it ran too (``service.usage``)."""

    def __init__(
        self,
        model: ChatModel | None,
        *,
        rate_limiter: RateLimiter | None = None,
        calls_per_user_per_minute: int | None = None,
        max_concurrent_calls: int | None = None,
        max_input_characters: int | None = None,
        max_output_tokens: int | None = None,
        usage: UsageMeter | None = None,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._model = model
        self._usage = usage
        self._monotonic = monotonic
        self._limits = CallLimits(
            rate_limiter=rate_limiter,
            calls_per_user_per_minute=calls_per_user_per_minute,
            max_concurrent_calls=max_concurrent_calls,
            max_input_characters=max_input_characters,
            max_output_tokens=max_output_tokens,
            budgets=usage.check if usage else None,
        )

    @property
    def available(self) -> bool:
        """Whether a model is configured. A feature shows what to set up instead of failing at the first use."""
        return self._model is not None

    @property
    def provider(self) -> str | None:
        return self._model.provider if self._model else None

    @property
    def model(self) -> str | None:
        return self._model.model if self._model else None

    def generate(self, caller: Caller, request: ChatRequest) -> ChatResult:
        """The whole answer."""
        model = self._configured()
        request = self._limits.bounded(request, model.provider, model.model)
        release = self._limits.enter(caller)
        try:
            count = partial(self._count, self._sending(caller, model, request))
            try:
                result = model.complete(request)
            except UnansweredError as error:
                count(None, 0, error.usage)
                raise
            count(result, 0, Usage())
            return result
        finally:
            release()

    def stream(self, caller: Caller, request: ChatRequest) -> Iterator[ChatEvent]:
        """The answer as it is written. What refuses the call is raised here, before the first event; what goes wrong
        later is raised by the iterator. The call holds its place until the iterator is read to its end or closed:
        close it to stop early."""
        model = self._configured()
        request = self._limits.bounded(request, model.provider, model.model)
        release = self._limits.enter(caller)
        try:
            count = partial(self._count, self._sending(caller, model, request))
            try:
                events = model.stream(request)
            except UnansweredError:
                count(None, 0, Usage())
                raise
        except BaseException:
            release()
            raise
        return _Holding(events, release, count)

    def generate_object[T: BaseModel](self, caller: Caller, request: ChatRequest, schema: type[T]) -> T:
        """An answer that is a ``schema``: validated here, and asked for once more, with what was wrong, when it does
        not fit. A refusal, or a second answer that does not fit, is a ``DependencyUnavailableError``. Both questions
        share the request's ``timeout_seconds``."""
        started = time.monotonic()
        asked = replace(request, output_schema=schema.model_json_schema())
        result = self.generate(caller, asked)
        if result.stop_reason is StopReason.REFUSAL:  # asking again would be refused again, and billed again
            raise DependencyUnavailableError(_UNUSABLE)
        try:
            return schema.model_validate_json(_json_of(result.text))
        except ValidationError as error:
            problems = _problems(error)
        # The answer is shown back only if a provider accepts it there: an empty turn says nothing, and a tool call
        # without its result is refused.
        shown = (result.message,) if result.message.parts and not result.tool_calls else ()
        repair = Message.user(_REPAIR.format(problems=problems))
        left = request.timeout_seconds
        if left is not None:
            left -= time.monotonic() - started
            if left <= 0:  # no time to ask again
                raise DependencyUnavailableError(_UNUSABLE)
        repaired = replace(asked, messages=(*asked.messages, *shown, repair), timeout_seconds=left)
        try:
            return schema.model_validate_json(_json_of(self.generate(caller, repaired).text))
        except ValidationError as error:
            raise DependencyUnavailableError(_UNUSABLE) from error

    def _sending(self, caller: Caller, model: ChatModel, request: ChatRequest) -> _Sent:
        characters = sent_characters(request, model.provider, model.model)
        return _Sent(caller, model, characters, request.max_output_tokens, self._monotonic())

    def _count(self, sent: _Sent, result: ChatResult | None, written: int, reported: Usage) -> None:
        """One call that reached the provider. ``result`` is None for one that was lost or stopped early, ``written``
        the characters of the answer that a stream had passed on, and ``reported`` what the provider had said it used
        by then."""
        if self._usage is None:
            return
        if result is None:
            seconds = self._monotonic() - sent.at
            used = unfinished(reported, sent=sent.characters, written=written, seconds=seconds, most=sent.most)
        else:
            written = max(written, _characters(result))
            refused = result.stop_reason is StopReason.REFUSAL
            used = charged(result.usage, sent=sent.characters, written=written, refused=refused)
        self._usage.record(sent.caller, sent.model.provider, sent.model.model, used)

    def _configured(self) -> ChatModel:
        if self._model is None:
            raise NotConfiguredError("No language model is configured in this environment.")
        return self._model


_Count = Callable[[ChatResult | None, int, Usage], None]


class _Answer:
    """What a stream has said so far, counted once: at its last event, or when it is closed, fails or is dropped."""

    def __init__(self, count: _Count) -> None:
        self._count: _Count | None = count
        self._written = 0
        self._reported = Usage()

    def heard(self, event: ModelEvent) -> None:
        if isinstance(event, TextDelta):
            self._written += len(event.text)
        elif isinstance(event, Counted):  # each says all of it so far
            self._reported = event.usage
        else:
            self.counted(event.result)

    def counted(self, result: ChatResult | None = None) -> None:
        count, self._count = self._count, None
        if count is not None:
            count(result, self._written, self._reported)


class _Holding(Iterator[ChatEvent]):
    """A stream and the place it holds, given back when it ends, fails, is closed or is dropped; what it said is
    counted then, or at its last event."""

    def __init__(self, events: Iterator[ModelEvent], release: Callable[[], None], count: _Count) -> None:
        self._events = events
        self._answer = _Answer(count)
        # Holds nothing of the stream itself, or it could never be collected.
        self._release = weakref.finalize(self, _finish, self._answer, release)

    def __next__(self) -> ChatEvent:
        while True:
            try:
                event = next(self._events)
            except BaseException:  # its end included
                self.close()
                raise
            self._answer.heard(event)
            if not isinstance(event, Counted):
                return event

    def close(self) -> None:
        closing = getattr(self._events, "close", None)
        try:
            if closing is not None:
                closing()
        finally:
            self._release()


def _finish(answer: _Answer, release: Callable[[], None]) -> None:
    try:
        answer.counted()
    finally:
        release()


def _characters(result: ChatResult) -> int:
    """How much an answer says: its text and the arguments of the tools it asks for."""
    return len(result.text) + sum(len(json.dumps(dict(c.arguments))) for c in result.message.tool_calls)


def _json_of(text: str) -> str:
    """The JSON of an answer that a model wrapped in a Markdown code fence, as some do."""
    text = text.strip()
    if text.startswith("```") and text.endswith("```"):
        text = text[3:-3].removeprefix("json").strip()
    return text


def _problems(error: ValidationError) -> str:
    """At most ten problems, each its place and message, without the values, which the model wrote itself."""
    return "\n".join(f"- {'.'.join(map(str, e['loc'])) or 'the answer'}: {e['msg']}" for e in error.errors()[:10])
