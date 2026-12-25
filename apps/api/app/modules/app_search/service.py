"""A search for a caller (FIND-01, FIND-03, FIND-05): the permission, the count, then each source the caller may
read, one after the other.

The routes and the tool (``tools.py``) both search through here, so one order and one set of limits hold for each.
The service reads no table: a source reads through its own module's service, with the caller's context (FIND-02).
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from contextlib import AbstractContextManager

from app.kernel.application.rate_limit import RateLimiter
from app.kernel.authorization import authorize, is_allowed
from app.kernel.search_sources import SearchSource, SearchSources
from app.kernel.tenancy import TenantContext
from app.modules.app_search.domain import SEARCH_RUN, Group, Search

_log = logging.getLogger(__name__)
_MINUTE = 60
_SQLSTATE = re.compile(r"[0-9A-Z]{5}")
# The longest a statement of a source may run (FIND-05): the server cancels it then, and that source has failed.
SOURCE_TIMEOUT_MS = 2_000
# A search asks no further source once it has run this long: each source may take the wait for a connection and two
# seconds for each of its statements, so many slow ones would otherwise hold a request, and its thread, for as long
# as there are sources.
SEARCH_BUDGET_SECONDS = 8.0


class AppSearchService:
    """``read_only(work)`` and ``statement_timeout(milliseconds)`` are the database's blocks
    (``app.kernel.infrastructure.db``, given by ``module.py``): inside them every transaction a source opens is
    read-only and its statements end within the timeout."""

    def __init__(
        self,
        sources: SearchSources,
        rate_limiter: RateLimiter,
        *,
        searches_per_user_per_minute: int,
        read_only: Callable[[str], AbstractContextManager[None]],
        statement_timeout: Callable[[int], AbstractContextManager[None]],
        source_timeout_ms: int = SOURCE_TIMEOUT_MS,
        now: Callable[[], float] = time.monotonic,
    ) -> None:
        self._sources = sources
        self._rate_limiter = rate_limiter
        self._per_user = searches_per_user_per_minute
        self._read_only = read_only
        self._statement_timeout = statement_timeout
        self._source_timeout_ms = source_timeout_ms
        self._now = now

    def search(self, ctx: TenantContext, search: Search) -> tuple[Group, ...]:
        """What each source the caller may read found for ``search``, in the order the modules were composed.

        Before any source is asked, in this order: ``search:run``, then the user's searches per minute, counted
        once for a search however many sources it asks. A kind the caller may not read has no group, and its
        source is not asked. A source that raises, or whose statement takes longer than two seconds, fails alone:
        its group says so, and the others answer (FIND-05).

        Call it outside a request-scoped transaction: each source reads in a transaction of its own, so that one
        that fails cannot undo what the others read. Inside one, every source fails.
        """
        authorize(ctx, SEARCH_RUN)
        self._rate_limiter.hit(f"app_search:user:{ctx.user_id}", self._per_user, _MINUTE)
        give_up = self._now() + SEARCH_BUDGET_SECONDS
        return tuple(
            self._ask(source, ctx, search, give_up)
            for source in self._sources.all()
            if search.wants(source.kind) and is_allowed(ctx, source.permission)
        )

    def _ask(self, source: SearchSource, ctx: TenantContext, search: Search, give_up: float) -> Group:
        """The group of one source. One row more than the hits asked for tells whether there are more."""
        try:
            if self._now() >= give_up:
                raise TimeoutError
            with self._read_only(f"Search source {source.kind}"), self._statement_timeout(self._source_timeout_ms):
                found = source.search(ctx, search.query, search.limit + 1)
            # Every hit is built before any is answered: a row that breaks a rule fails its source (FIND-01).
            hits = tuple(source.hit(row) for row in found[: search.limit])
            return Group(source.kind, source.label, hits, more=len(found) > search.limit)
        except Exception as exc:  # noqa: BLE001 - whatever a source raises, it fails alone (FIND-05)
            # The kind and the error's type only: an error's own words can quote a statement and its parameters,
            # the query among them, and so can a traceback's (FIND-03).
            _log.warning(
                "app_search_source_failed",
                extra={
                    "kind": source.kind,
                    "error_type": type(exc).__name__,
                    "cause_type": type(exc.__cause__).__name__ if exc.__cause__ is not None else None,
                    "sqlstate": _sqlstate(exc),
                },
            )
            return Group(source.kind, source.label, (), failed=True)


def _sqlstate(exc: BaseException) -> str | None:
    """The database's code for ``exc`` or for what caused it (57014 for a statement that ran too long), if any."""
    for error in (exc, exc.__cause__):
        code = getattr(error, "sqlstate", None)
        if isinstance(code, str) and _SQLSTATE.fullmatch(code):
            return code
    return None
