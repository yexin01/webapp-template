"""A search, a lookup or citations for a caller: the permission, the limits, the index, then the filters (SCH-02,
SCH-03).

The routes, the tool (``tools.py``) and other modules (``api.py``) all go through here, so one order and one set of
limits hold for each of them.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Sequence

from app.kernel.application.rate_limit import RateLimiter
from app.kernel.authorization import authorize
from app.kernel.errors import BudgetExceededError, NotConfiguredError, RateLimitedError
from app.kernel.tenancy import TenantContext
from app.modules.scholar.domain import (
    SCHOLAR_RUN,
    CitationStyle,
    Work,
    WorkSearch,
    citations,
    filter_works,
    normalize_doi,
)
from app.modules.scholar.ports import ScholarIndex

_log = logging.getLogger(__name__)
_MINUTE, _DAY = 60, 86_400


class ScholarService:
    def __init__(
        self,
        index: ScholarIndex | None,
        rate_limiter: RateLimiter,
        *,
        searches_per_user_per_minute: int,
        searches_per_user_per_day: int,
        searches_global_per_day: int,
        max_concurrent_searches: int,
    ) -> None:
        self._index = index
        self._rate_limiter = rate_limiter
        self._per_user = searches_per_user_per_minute
        self._per_user_day = searches_per_user_per_day
        self._per_day = searches_global_per_day
        # Calls to the index in flight, per instance, whoever makes them: as many as the setting allows, and never
        # more than the index takes from one caller.
        at_once = max_concurrent_searches
        if index is not None and index.max_concurrent is not None:
            at_once = max(1, min(at_once, index.max_concurrent))
        self._in_flight = threading.BoundedSemaphore(at_once)

    @property
    def provider(self) -> str:
        """The index that is searched, or "" when the pack is disabled."""
        return self._index.name if self._index else ""

    def search(self, ctx: TenantContext, search: WorkSearch) -> tuple[Work, ...]:
        """The works an index has for ``search``: within its years, free to read where it asks for that, each work
        once, and no more than it asks for.

        Before the index is called, in this order: ``scholar:run``, a place among the calls in flight, the user's
        searches per minute, their searches per day, everyone's searches per day. A search the index refused still
        counts.
        """
        index = self._index_for(ctx)
        return filter_works(self._call(ctx, lambda: index.search(search)), search)

    def lookup(self, ctx: TenantContext, doi: str) -> Work | None:
        """The work that has ``doi``, written in any way a person pastes one, or ``None`` when the index has no such
        work. A lookup counts as a search, in the same order.

        What is no DOI is refused (``InvalidRequestError``) before anything is counted or called: it costs nothing.
        """
        index = self._index_for(ctx)
        name = normalize_doi(doi)
        return self._call(ctx, lambda: index.lookup(name))

    def citations(self, ctx: TenantContext, works: Sequence[Work], style: CitationStyle) -> str:
        """``works`` cited in ``style`` (``domain.citations``). Nothing is called and nothing is counted: writing a
        citation costs no one anything. It needs the permission, and the pack switched on."""
        self.allowed(ctx)
        return citations(works, style)

    def allowed(self, ctx: TenantContext) -> None:
        """Raises unless ``ctx`` may use the pack (``scholar:run``) and the pack is switched on: what each call above
        asks before anything else. For a caller with work of its own to do first, such as a route that reads the works
        of a body: a caller without the permission learns nothing about what they sent."""
        self._index_for(ctx)

    def _index_for(self, ctx: TenantContext) -> ScholarIndex:
        authorize(ctx, SCHOLAR_RUN)
        if self._index is None:  # SCHOLAR_MODE=disabled: nothing to call, so no quota is used
            raise NotConfiguredError()
        return self._index

    def _call[T](self, ctx: TenantContext, call: Callable[[], T]) -> T:
        """What ``call`` returns, once the caller has a place and their search is counted."""
        if not self._in_flight.acquire(blocking=False):
            raise RateLimitedError(retry_after_seconds=1)
        try:
            self._count(ctx)
            return call()
        finally:
            self._in_flight.release()

    def _count(self, ctx: TenantContext) -> None:
        """The caller's search, against their minute, their day and then everyone's day: one past their own uses none
        of what is everyone's."""
        self._rate_limiter.hit(f"scholar:user:{ctx.user_id}", self._per_user, _MINUTE)
        try:
            self._rate_limiter.hit(f"scholar:user-day:{ctx.user_id}", self._per_user_day, _DAY)
        except RateLimitedError as exc:
            message = "Your searches for scholarly works are used up for today. Try again later."
            raise BudgetExceededError(exc.retry_after_seconds, message) from exc
        try:
            self._rate_limiter.hit("scholar:global", self._per_day, _DAY)
        except RateLimitedError as exc:
            self._say_exhausted(exc.retry_after_seconds)
            raise BudgetExceededError(exc.retry_after_seconds) from exc

    def _say_exhausted(self, seconds: int) -> None:
        """One warning a day, on every instance together, however many searches the used-up day then refuses."""
        try:
            self._rate_limiter.hit("scholar:exhausted", 1, _DAY)
        except RateLimitedError:
            return  # said today
        _log.warning("scholar_budget_exhausted", extra={"scope": "global", "retry_after_seconds": seconds})
