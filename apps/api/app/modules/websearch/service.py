"""A search for a caller: the permission, the limits, the provider, then the filters (WEB-02, WEB-03).

The route, the tool (``tools.py``) and other modules (``api.py``) all search through here, so one order and one set of
limits hold for each of them.
"""

from __future__ import annotations

import logging
import threading

from app.kernel.application.rate_limit import DailyBudget, RateLimiter
from app.kernel.authorization import authorize
from app.kernel.errors import NotConfiguredError, RateLimitedError
from app.kernel.tenancy import TenantContext
from app.modules.websearch.domain import WEB_SEARCH_RUN, SearchResult, WebSearch, filter_results
from app.modules.websearch.ports import SearchEngine

_log = logging.getLogger(__name__)


class WebSearchService:
    def __init__(
        self,
        engine: SearchEngine | None,
        rate_limiter: RateLimiter,
        *,
        searches_per_user_per_minute: int,
        searches_per_user_per_day: int,
        searches_global_per_day: int,
        max_concurrent_searches: int,
    ) -> None:
        self._engine = engine
        self._budget = DailyBudget(
            rate_limiter,
            "websearch",
            per_user_per_minute=searches_per_user_per_minute,
            per_user_per_day=searches_per_user_per_day,
            global_per_day=searches_global_per_day,
            own_day_message="Your web searches for today are used up. Try again later.",
            log=_log,
        )
        # Calls to the provider in flight, per instance, whoever makes them.
        self._in_flight = threading.BoundedSemaphore(max_concurrent_searches)

    @property
    def provider(self) -> str:
        """The provider that is searched, or "" when search is disabled."""
        return self._engine.name if self._engine else ""

    def search(self, ctx: TenantContext, search: WebSearch) -> tuple[SearchResult, ...]:
        """What the web says about ``search``, filtered and without duplicates.

        Before the provider is called, in this order: ``websearch:run``, a place among the calls in flight, the
        user's searches per minute, their searches per day, everyone's searches per day. A search the provider refused
        still counts.
        """
        authorize(ctx, WEB_SEARCH_RUN)
        if self._engine is None:  # WEBSEARCH_MODE=disabled: nothing to call, so no quota is used
            raise NotConfiguredError()
        if not self._in_flight.acquire(blocking=False):
            raise RateLimitedError(retry_after_seconds=1)
        try:
            self._budget.count(ctx.user_id)
            found = self._engine.search(search)
        finally:
            self._in_flight.release()
        return filter_results(found, search)
