"""Text generation for the other modules: the only way to the configured chat model (LLM-11)."""

from __future__ import annotations

import json
import logging
import time
import weakref
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from functools import partial

from pydantic import BaseModel, ValidationError

from app.kernel.application.rate_limit import RateLimiter
from app.kernel.errors import DependencyUnavailableError, DomainError, NotConfiguredError
from app.modules.llm.domain import (
    Caller,
    ChatEvent,
    ChatRequest,
    ChatResult,
    Completed,
    Counted,
    Effort,
    Message,
    ModelEvent,
    StopReason,
    TextDelta,
    UnansweredError,
    Usage,
)
from app.modules.llm.ports import ChatModel
from app.modules.llm.service.limits import CallLimits, Places, sent_characters
from app.modules.llm.service.usage import UsageMeter, charged, unfinished

logger = logging.getLogger(__name__)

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
    ``RateLimitedError`` while every place of ``places`` is taken or past the caller's calls of the minute, then
    ``BudgetExceededError`` when the day's tokens are used up. A call that asks for no ``max_output_tokens``, or for
    more than the limit, gets the limit; one that names no ``effort`` gets the service's. Every call that reached the
    provider is counted (``usage``, LLM-15): by what the provider said it used, and one that ends without saying by the
    time it ran too (``service.usage``)."""

    def __init__(
        self,
        model: ChatModel | None,
        *,
        rate_limiter: RateLimiter | None = None,
        calls_per_user_per_minute: int | None = None,
        places: Places | None = None,
        max_input_characters: int | None = None,
        max_output_tokens: int | None = None,
        effort: Effort | None = None,
        usage: UsageMeter | None = None,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._model = model
        self._effort = effort
        self._usage = usage
        self._monotonic = monotonic
        self._limits = CallLimits(
            rate_limiter=rate_limiter,
            calls_per_user_per_minute=calls_per_user_per_minute,
            places=places,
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
        request = self._as_sent(request, model)
        release = self._limits.enter(caller)
        try:
            count = partial(self._count, self._sending(caller, model, request))
            try:
                result = model.complete(request)
            except UnansweredError as error:
                count(None, 0, error.usage)
                raise
            except DomainError:
                raise  # a refusal by name: the provider did not run the request, or it was never sent
            except Exception:  # anything else: an answer may have been run and billed, as when a stream fails so
                count(None, 0, Usage())
                raise
            count(result, 0, Usage())
            return result
        finally:
            release()

    def stream(self, caller: Caller, request: ChatRequest) -> Iterator[ChatEvent]:
        """The answer as it is written. What refuses the call is raised here, before the first event; what goes wrong
        later is raised by the iterator. The call holds its place until its ``Completed`` event, its failure or
        ``close()``. A stream that ends in a refusal the provider names (any ``DomainError`` but ``UnansweredError``)
        before it passed on a word or said what it used counts nothing, as a whole answer does.

        Read the iterator to its end or close it (``contextlib.closing``): ``close()`` is what counts a stream that
        stops early. One that is only dropped gives its place back when it is collected, logs ``llm_stream_dropped``
        and is **not counted**: a garbage collector runs on whatever thread allocates, the event loop's included, so
        nothing is asked of the database there."""
        model = self._configured()
        request = self._as_sent(request, model)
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
        return _Holding(events, release, count, provider=model.provider, model=model.model)

    def generate_object[T: BaseModel](self, caller: Caller, request: ChatRequest, schema: type[T]) -> T:
        """An answer that is a ``schema``: validated here, and asked for once more, with what was wrong, when it does
        not fit. A refusal, an answer cut at its token limit that does not fit, or a second answer that does not fit is
        a ``DependencyUnavailableError``. Both questions share the request's ``timeout_seconds``; without it each has
        the configured time of a call, so the two can take twice that."""
        started = time.monotonic()
        asked = replace(request, output_schema=schema.model_json_schema())
        result = self.generate(caller, asked)
        if result.stop_reason is StopReason.REFUSAL:  # asking again would be refused again, and billed again
            raise DependencyUnavailableError(_UNUSABLE)
        try:
            return schema.model_validate_json(_json_of(result.text))
        except ValidationError as error:
            if result.stop_reason is StopReason.MAX_TOKENS:  # the same question would be cut again, and billed again
                logger.warning("llm_object_cut", extra={"provider": result.provider, "model": result.model})
                raise DependencyUnavailableError(_UNUSABLE) from error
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

    def _as_sent(self, request: ChatRequest, model: ChatModel) -> ChatRequest:
        """``request`` within the limits, and with what the service sets where it names nothing."""
        request = self._limits.bounded(request, model.provider, model.model)
        return replace(request, effort=request.effort or self._effort)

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
    """What a stream has said so far, counted once: at its last event, or when it fails or is closed."""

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

    def refused(self) -> None:
        """The stream ends in a refusal the provider names. With no word passed on and nothing said to be used, the
        provider did not run the request: nothing is left to count."""
        if not self._written and not self._reported.total_tokens:
            self._count = None

    def counted(self, result: ChatResult | None = None) -> None:
        count, self._count = self._count, None
        if count is not None:
            count(result, self._written, self._reported)


class _Holding(Iterator[ChatEvent]):
    """A stream and the place it holds, given back at its last event, or when it fails or is closed, and what it said
    is counted then. One that is only dropped gives its place back when it is collected, and is not counted."""

    def __init__(
        self,
        events: Iterator[ModelEvent],
        release: Callable[[], None],
        count: _Count,
        *,
        provider: str,
        model: str,
    ) -> None:
        self._events = events
        self._answer = _Answer(count)
        self._release = release
        # Holds nothing of the stream itself, or it could never be collected.
        self._dropped = weakref.finalize(self, _give_back_dropped, release, provider, model)
        self._dropped.atexit = False  # one still open as the process ends was not dropped

    def __next__(self) -> ChatEvent:
        while True:
            try:
                event = next(self._events)
            except BaseException as failure:  # its end included
                if isinstance(failure, DomainError) and not isinstance(failure, UnansweredError):
                    self._answer.refused()
                self.close()
                raise
            self._answer.heard(event)  # counts it, at its last event
            if isinstance(event, Completed):
                self._give_back()  # the answer is whole: a caller may stop here and owes nothing
            if not isinstance(event, Counted):
                return event

    def close(self) -> None:
        closing = getattr(self._events, "close", None)
        try:
            if closing is not None:
                closing()
        finally:
            try:
                self._answer.counted()
            finally:
                self._give_back()

    def _give_back(self) -> None:
        self._dropped.detach()
        self._release()


def _give_back_dropped(release: Callable[[], None], provider: str, model: str) -> None:
    """For the garbage collector: no database, and nothing that can wait."""
    release()
    logger.warning("llm_stream_dropped", extra={"provider": provider, "model": model})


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
