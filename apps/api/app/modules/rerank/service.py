"""A call for a caller: the permission, the bounds, the limits, then the provider (RRK-02, RRK-03), and the order
another module's search gets from it (RRK-05).

The route and other modules (``api.py``) all rerank through here, so one order and one set of limits hold for each of
them. What a caller sends is their own text: nothing of it is logged, kept or put in an error.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Sequence

from app.kernel.application.rate_limit import RateLimiter
from app.kernel.authorization import authorize
from app.kernel.errors import (
    BudgetExceededError,
    DependencyUnavailableError,
    DomainError,
    ForbiddenError,
    InvalidRequestError,
    NotConfiguredError,
    ProviderRejectedError,
    RateLimitedError,
)
from app.kernel.tenancy import TenantContext
from app.modules.rerank.domain import (
    RERANK_RUN,
    SEARCH_CANDIDATES,
    NotAnOrderError,
    Ranked,
    clean_query,
    ordered,
    prepare,
)
from app.modules.rerank.ports import Reranker

_log = logging.getLogger(__name__)
_MINUTE, _DAY = 60, 86_400
_UNAVAILABLE = "The reranker is temporarily unavailable. Try again shortly."
# The reason a search's log line gives where the error's code says less: a refused key has the code of a reranker
# that is turned off.
_REASONS: dict[type[DomainError], str] = {ProviderRejectedError: "provider_rejected"}


class RerankService:
    def __init__(
        self,
        reranker: Reranker | None,
        rate_limiter: RateLimiter,
        *,
        max_document_characters: int,
        calls_per_user_per_minute: int,
        calls_per_user_per_day: int,
        calls_global_per_day: int,
        max_concurrent_calls: int,
    ) -> None:
        self._reranker = reranker
        self._rate_limiter = rate_limiter
        self._max_characters = max_document_characters
        self._per_user = calls_per_user_per_minute
        self._per_user_day = calls_per_user_per_day
        self._per_day = calls_global_per_day
        # Calls to the provider in flight, per instance, whoever makes them.
        self._in_flight = threading.BoundedSemaphore(max_concurrent_calls)

    @property
    def provider(self) -> str:
        """The provider that is asked, or "" when reranking is disabled."""
        return self._reranker.name if self._reranker else ""

    @property
    def model(self) -> str:
        """The model that is asked for, or "" when reranking is disabled or a server of one's own chooses it."""
        return self._reranker.model if self._reranker else ""

    def rerank(
        self,
        ctx: TenantContext,
        query: str,
        documents: Sequence[str],
        top_n: int | None = None,
        *,
        timeout_seconds: float | None = None,
    ) -> tuple[Ranked, ...]:
        """``documents`` in the order of how well each answers ``query``: every index of the list exactly once, best
        first, or the first ``top_n`` of that order (RRK-02).

        An empty document is not sent and comes last; the same text twice is sent once and its copies come side by
        side. A score is the provider's own: it orders the documents of this call and compares nothing else.

        Before the provider is called, in this order: ``rerank:run``, the bounds of a call (``domain.clean_query``,
        ``domain.prepare``), a place among the calls in flight, the user's calls per minute, their calls per day,
        everyone's calls per day (RRK-03). A call the provider refused still counts. Only empty documents are no call:
        nothing is counted, and they come back in their own order. ``timeout_seconds`` is the time the caller has
        left, where that is less than RERANK_TIMEOUT_SECONDS.
        """
        authorize(ctx, RERANK_RUN)
        query = clean_query(query)
        prepared = prepare(documents, self._max_characters)
        if top_n is not None and top_n < 1:
            raise InvalidRequestError("top_n is at least 1.")
        if self._reranker is None:  # RERANK_MODE=disabled: nothing to call, so no quota is used
            raise NotConfiguredError()
        ranking: tuple[Ranked, ...] = ()
        if prepared.sent:
            if not self._in_flight.acquire(blocking=False):
                raise RateLimitedError(retry_after_seconds=1)
            try:
                self._count(ctx)
                ranking = self._reranker.rerank(query, prepared.sent, timeout_seconds=timeout_seconds)
            finally:
                self._in_flight.release()
        try:
            full = ordered(prepared, ranking)
        except NotAnOrderError:
            # An adapter that did not check its provider's answer (RRK-04): never a wrong order, whatever the adapter.
            _log.warning("rerank_request_failed", extra={"provider": self.provider, "reason": "unexpected_answer"})
            raise DependencyUnavailableError(_UNAVAILABLE) from None
        return full if top_n is None else full[:top_n]

    def order_for_search(
        self, ctx: TenantContext, query: str, texts: Sequence[str], seconds_left: float
    ) -> tuple[int, ...] | None:
        """The order of another module's search results (RRK-05), as indexes into ``texts``: the first
        ``SEARCH_CANDIDATES`` in the reranker's order, the rest after them as they were. ``None`` when the order the
        search has is to stand.

        It never fails a search (ADR-0010 G5, item 3: a worse order is better than no answer). With fewer than two
        texts nothing is asked and nothing is said. Otherwise one call is made as ``ctx``, under the limits of any
        call, with ``seconds_left`` of the search's time at most; and when it cannot be made or fails (reranking
        disabled, the permission, a limit, a budget, no place, no time, the provider, a fault), one log line says why,
        with a reason code and neither the query nor a text: at INFO what a setting or a limit decided, at WARNING
        what failed and may pass, at ERROR what an operator has to act on (a key, a model or an address the
        provider refuses, as the platform reports it, and a fault).
        """
        if len(texts) < 2:
            return None
        first = texts[:SEARCH_CANDIDATES]
        try:
            if seconds_left <= 0:
                _skipped(logging.WARNING, "no_time")
                return None
            ranking = self.rerank(ctx, query, first, timeout_seconds=seconds_left)
        except DomainError as error:
            off = type(error) is NotConfiguredError  # RERANK_MODE=disabled; a refused key is its subclass
            reason = "disabled" if off else _REASONS.get(type(error), error.code.lower())
            if off or isinstance(error, RateLimitedError | ForbiddenError):
                level = logging.INFO  # what a setting or a limit decided is nobody's fault: said, not warned of
            elif isinstance(error, ProviderRejectedError):
                level = logging.ERROR  # no search is reranked until an operator acts
            else:
                level = logging.WARNING
            _skipped(level, reason)
            return None
        except Exception as error:  # noqa: BLE001 - whatever it is, the search answers in the order it has
            # The type only: an error's words can quote the text it failed on.
            _skipped(logging.ERROR, "fault", error_type=type(error).__name__)
            return None
        return (*(ranked.index for ranked in ranking), *range(len(first), len(texts)))

    def _count(self, ctx: TenantContext) -> None:
        """The caller's call, against their minute, their day and then everyone's day: one past their own uses none
        of what is everyone's."""
        self._rate_limiter.hit(f"rerank:user:{ctx.user_id}", self._per_user, _MINUTE)
        try:
            self._rate_limiter.hit(f"rerank:user-day:{ctx.user_id}", self._per_user_day, _DAY)
        except RateLimitedError as exc:
            message = "Your reranking calls for today are used up. Try again later."
            raise BudgetExceededError(exc.retry_after_seconds, message) from exc
        try:
            self._rate_limiter.hit("rerank:global", self._per_day, _DAY)
        except RateLimitedError as exc:
            self._say_exhausted(exc.retry_after_seconds)
            raise BudgetExceededError(exc.retry_after_seconds) from exc

    def _say_exhausted(self, seconds: int) -> None:
        """One warning a day, on every instance together, however many calls the used-up day then refuses."""
        try:
            self._rate_limiter.hit("rerank:exhausted", 1, _DAY)
        except RateLimitedError:
            return  # said today
        _log.warning("rerank_budget_exhausted", extra={"scope": "global", "retry_after_seconds": seconds})


def _skipped(level: int, reason: str, **more: str) -> None:
    """The one line of a search that was not reranked: why, and nothing of what was asked."""
    _log.log(level, "rerank_search_skipped", extra={"reason": reason, **more})
