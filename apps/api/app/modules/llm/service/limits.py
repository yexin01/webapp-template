"""What is asked before a call reaches the provider, which bills for it (LLM-17): in this order, the size of what is
sent, a place among the calls in flight, the caller's calls this minute, and the day's budgets."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Iterator, Mapping
from dataclasses import replace
from typing import Any

from app.kernel.application.rate_limit import RateLimiter
from app.kernel.errors import RateLimitedError
from app.modules.llm.domain import Caller, ChatRequest, ContextTooLongError, Role, TextPart, ToolCall


class Places:
    """The calls of one instance that are in flight, generations and embeddings together (specification 15.3): a
    call takes a place before it reaches the provider. Without a count there is no bound."""

    def __init__(self, count: int | None = None) -> None:
        self._free = threading.BoundedSemaphore(count) if count else None

    def take(self) -> Callable[[], None]:
        """A place. Returns how to give it back, which is safe to call more than once; raises ``RateLimitedError``
        when none is free."""
        free = self._free
        if free is not None and not free.acquire(blocking=False):
            raise RateLimitedError(retry_after_seconds=1)
        return _once(free.release if free is not None else lambda: None)


class CallLimits:
    """The limits of calls to the chat model. A limit left as None is not applied, as for a service a test builds by
    itself; the application sets every one from its settings."""

    def __init__(
        self,
        *,
        rate_limiter: RateLimiter | None = None,
        calls_per_user_per_minute: int | None = None,
        places: Places | None = None,
        max_input_characters: int | None = None,
        max_output_tokens: int | None = None,
        budgets: Callable[[Caller], None] | None = None,
    ) -> None:
        self._budgets = budgets
        self._rate_limiter = rate_limiter
        self._per_minute = calls_per_user_per_minute
        self._places = places or Places()
        self._max_input = max_input_characters
        self._max_output = max_output_tokens

    def bounded(self, request: ChatRequest, provider: str, model: str) -> ChatRequest:
        """``request`` as it may be sent to ``provider``'s ``model``: refused if it is too long, and asking for no more
        than the most one answer may be."""
        if self._max_input is not None and sent_characters(request, provider, model) > self._max_input:
            raise ContextTooLongError()
        if self._max_output is None:
            return request
        asked = request.max_output_tokens
        return replace(request, max_output_tokens=min(asked or self._max_output, self._max_output))

    def enter(self, caller: Caller) -> Callable[[], None]:
        """A place for one call of ``caller``, counted against their minute. Returns how to give the place back, which
        is safe to call more than once; raises ``RateLimitedError``, or ``BudgetExceededError``."""
        release = self._places.take()
        try:
            if self._rate_limiter is not None and self._per_minute is not None and caller.user_id is not None:
                self._rate_limiter.hit(f"llm:calls:{caller.user_id}", self._per_minute, 60)
            if self._budgets is not None:  # the day's tokens (LLM-15): last, just before the provider
                self._budgets(caller)
        except BaseException:
            release()
            raise
        return release


def _once(release: Callable[[], None]) -> Callable[[], None]:
    held = threading.Lock()

    def give_back() -> None:
        if held.acquire(blocking=False):  # never released again, so only the first caller gets it
            release()

    return give_back


def sent_characters(request: ChatRequest, provider: str, model: str) -> int:
    """How long what the request sends to ``provider``'s ``model`` is, in characters: what is bounded, and estimated
    from where a provider counts nothing."""
    return sum(map(len, _sent(request, provider, model)))


def _sent(request: ChatRequest, provider: str, model: str) -> Iterator[str]:
    """The text of what a request sends. A provider's own content (``Message.raw``) is sent in place of the parts to
    the model that made it, so there it is what counts, its reasoning included."""
    yield request.system or ""
    for message in request.messages:
        raw = message.raw
        if raw and message.role is Role.ASSISTANT and (raw.provider, raw.model) == (provider, model):
            yield json.dumps(raw.content, ensure_ascii=False)
            continue
        for part in message.parts:
            if isinstance(part, TextPart):
                yield part.text
            elif isinstance(part, ToolCall):
                yield part.name
                yield _written(part.arguments)
            else:
                yield part.name
                yield part.content
    for tool in request.tools:
        yield tool.name
        yield tool.description
        yield _written(tool.input_schema)
    if request.output_schema is not None:
        yield _written(request.output_schema)


def _written(value: Mapping[str, Any]) -> str:
    return json.dumps(dict(value), ensure_ascii=False)
