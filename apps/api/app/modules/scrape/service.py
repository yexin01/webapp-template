"""Reading a page somebody named (SCR-05, SCR-07): the permission, the limits, the provider and one log line.

The order is the design's: the permission, the address as text, a place among the reads in flight, the caller's
pages a minute and a day, everyone's pages a day, then the provider. A request that is refused asks nobody for
anything.
"""

from __future__ import annotations

import hashlib
import logging
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any
from urllib.parse import urlsplit

from app.kernel.application.rate_limit import RateLimiter
from app.kernel.authorization import authorize
from app.kernel.errors import BudgetExceededError, DomainError, NotConfiguredError, RateLimitedError
from app.kernel.ports import Clock
from app.kernel.tenancy import TenantContext
from app.modules.scrape.domain import (
    SCRAPE_RUN,
    OwnDayUsedUpError,
    PageContent,
    ScrapedPage,
    SitePages,
    count_words,
)
from app.modules.scrape.ports import PageReader, SiteLister

_log = logging.getLogger(__name__)
_DAY = 86_400
_OFF = "Reading web pages is off in this environment (SCRAPE_MODE=disabled)."


class ScrapeService:
    """``read`` is what other modules call, through ``api.py``; the routes call it too, under the same limits."""

    def __init__(
        self,
        reader: PageReader | None,
        lister: SiteLister | None,
        rate_limiter: RateLimiter,
        clock: Clock,
        *,
        pages_per_user_per_minute: int,
        pages_per_user_per_day: int,
        pages_global_per_day: int,
        max_concurrent_pages: int,
    ) -> None:
        self._reader = reader
        self._lister = lister
        self._rate_limiter = rate_limiter
        self._clock = clock
        self._per_user = pages_per_user_per_minute
        self._per_user_day = pages_per_user_per_day
        self._global = pages_global_per_day
        # A per-instance bound on reads in flight, whoever asks: the routes or another module.
        self._in_flight = threading.BoundedSemaphore(max_concurrent_pages)

    def read(self, ctx: TenantContext, url: str) -> ScrapedPage:
        """The page at ``url`` as Markdown, with its title and links."""
        authorize(ctx, SCRAPE_RUN)
        if self._reader is None:
            raise NotConfiguredError(_OFF)
        reader = self._reader
        address = reader.check_url(url)
        with self._admitted(ctx):
            page: PageContent = _logged(
                "scrape_page_read",
                address,
                lambda: reader.read(address),
                lambda read: (read.status, read.received),
            )
        return ScrapedPage(
            url=address,  # in its one form, not as it was typed
            final_url=page.final_url,
            title=page.title,
            description=page.description,
            language=page.language,
            markdown=page.markdown,
            words=count_words(page.markdown),
            links=page.links,
            truncated=page.truncated,
            needs_javascript=page.needs_javascript,
            fetched_at=self._clock.now(),
        )

    def list_pages(self, ctx: TenantContext, url: str) -> SitePages:
        """The pages of the site at ``url`` (SCR-06). It counts against the limits as one page read."""
        authorize(ctx, SCRAPE_RUN)
        if self._lister is None:
            raise NotConfiguredError(_OFF)
        lister = self._lister
        address = lister.check_url(url)
        with self._admitted(ctx):
            return _logged("scrape_pages_listed", address, lambda: lister.list_pages(address), lambda _: (None, 0))

    @contextmanager
    def _admitted(self, ctx: TenantContext) -> Iterator[None]:
        """A place among the reads in flight, then the limits. The place is given back whatever happens."""
        # The place comes first, so that a request it refuses uses none of the caller's or the shared allowance.
        if not self._in_flight.acquire(blocking=False):
            raise RateLimitedError(retry_after_seconds=1)
        try:
            self._count(ctx)
            yield
        finally:
            self._in_flight.release()

    def _count(self, ctx: TenantContext) -> None:
        """The caller's read, against their minute, their day and then everyone's day: one past their own uses none of
        what is everyone's."""
        self._rate_limiter.hit(f"scrape:user:{ctx.user_id}", self._per_user, 60)
        try:
            self._rate_limiter.hit(f"scrape:user-day:{ctx.user_id}", self._per_user_day, _DAY)
        except RateLimitedError as refusal:
            message = "Your web pages for today are used up. Try again later."
            raise OwnDayUsedUpError(refusal.retry_after_seconds, message) from refusal
        try:
            self._rate_limiter.hit("scrape:global", self._global, _DAY)
        except RateLimitedError as refusal:
            self._say_exhausted(refusal.retry_after_seconds)
            raise BudgetExceededError(refusal.retry_after_seconds) from refusal

    def _say_exhausted(self, seconds: int) -> None:
        """One warning a day, on every instance together, however many reads the used-up day then refuses."""
        try:
            self._rate_limiter.hit("scrape:exhausted", 1, _DAY)
        except RateLimitedError:
            return  # said today
        _log.warning("scrape_budget_exhausted", extra={"scope": "global", "retry_after_seconds": seconds})


def _logged[Result](
    event: str,
    address: str,
    call: Callable[[], Result],
    measure: Callable[[Result], tuple[int | None, int]],
) -> Result:
    """``call``, and one log line for it: the site's status, the bytes read and the time taken, with the host as a
    hash only. Neither the address nor anything of the page is written (SCR-07)."""
    started = time.monotonic()
    line: dict[str, Any] = {
        "host_hash": hashlib.sha256((urlsplit(address).hostname or "").encode()).hexdigest()[:16],
        "status": None,
        "bytes": 0,
        "outcome": "failed",
    }
    try:
        result = call()
        line["status"], line["bytes"] = measure(result)
        line["outcome"] = "ok"
        return result
    except DomainError as error:
        line["status"], line["outcome"] = getattr(error, "site_status", None), error.code
        raise
    finally:
        line["duration_ms"] = round((time.monotonic() - started) * 1000)
        _log.info(event, extra=line)
