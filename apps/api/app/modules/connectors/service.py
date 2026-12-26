"""The tools of other systems for one caller: which are offered now, and one call of one (CONN-01 to CONN-04, CONN-08).

Nothing is kept between two requests: the tools are listed at the start of each run, and listed again in the
operation that calls one, so that a tool that changed since it was offered is not called. What a server offers,
answers or does wrong never stops a run: its tools are then missing, or the call fails with words of this module.
Nothing logged holds an address, a token, an argument or a result: a server and a tool are named by the operator's
own names.
"""

from __future__ import annotations

import contextvars
import logging
import threading
import time
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

from app.kernel.application.rate_limit import RateLimiter
from app.kernel.authorization import authorize, is_allowed
from app.kernel.errors import (
    BudgetExceededError,
    DependencyUnavailableError,
    InvalidRequestError,
    RateLimitedError,
)
from app.kernel.tenancy import TenantContext
from app.modules.connectors.domain import (
    CONNECTOR_USE,
    NotOffered,
    Offer,
    arguments_problem,
    header_values,
    result_text,
    review,
)
from app.modules.connectors.ports import Failure, ServerError, ToolServer

_log = logging.getLogger(__name__)
_MINUTE, _DAY = 60, 86_400

CHANGED = "This tool changed since it was offered, so it was not called."
FAILED_THERE = "The tool of the other system failed. What it said:\n"
_SAID = {
    Failure.UNREACHABLE: "The other system could not be reached.",
    Failure.TIMEOUT: "The other system did not answer in time.",
    Failure.CERTIFICATE: "The other system could not be reached.",
    Failure.ACCESS_REFUSED: "The other system refused this application's access.",
    Failure.BUSY: "The other system asks to wait before it is called again.",
    Failure.FAILED: "The other system failed.",
    Failure.REFUSED: "The other system refused the call.",
    Failure.UNREADABLE: "The other system's answer could not be read.",
    Failure.TOO_LARGE: "The other system's answer was too large.",
    Failure.UNSUPPORTED: "The other system asked for something this application does not do.",
    Failure.REDIRECTED: "The other system could not be reached.",
}


@dataclass(frozen=True)
class Listing:
    """What one server said of its tools just now."""

    server: str
    where: str
    offers: tuple[Offer, ...] = ()
    not_offered: tuple[NotOffered, ...] = ()
    failure: Failure | None = None
    status: int | None = None  # the HTTP status of a failure that had one


class ConnectorsService:
    def __init__(
        self,
        servers: Sequence[ToolServer],
        rate_limiter: RateLimiter,
        *,
        timeout_seconds: float,
        listing_timeout_seconds: float,
        calls_per_user_per_minute: int,
        calls_per_user_per_day: int,
        max_concurrent_calls: int,
    ) -> None:
        self._servers = {server.name: server for server in servers}
        self._rate_limiter = rate_limiter
        self._timeout = timeout_seconds
        self._listing_timeout = min(listing_timeout_seconds, timeout_seconds)
        self._per_user = calls_per_user_per_minute
        self._per_user_day = calls_per_user_per_day
        # Calls in flight, per instance, whoever makes them.
        self._in_flight = threading.BoundedSemaphore(max_concurrent_calls)

    def offers(self, ctx: TenantContext, seconds_left: float) -> list[Offer]:
        """The tools the caller's run may be offered now, servers in the order configured. It takes no longer than
        the listing's timeout or than the run has left, and is no call: it counts against no limit."""
        if not is_allowed(ctx, CONNECTOR_USE) or seconds_left <= 0:
            return []
        found: list[Offer] = []
        for listing in self.listings(min(self._listing_timeout, seconds_left)):
            if listing.failure is not None:
                _say_failed(listing.server, listing.failure, listing.status)
            for refused in listing.not_offered:
                _log.warning(
                    "connectors_tool_refused",
                    extra={"server": listing.server, "tool": refused.declared, "reason": refused.reason},
                )
            found += listing.offers
        return found

    def listings(self, seconds: float | None = None) -> list[Listing]:
        """Every server asked for its tools, all at once and each within ``seconds``, the listing's timeout unless
        said, so that a slow one takes nothing from the others and whoever waits, waits for the slowest alone. In the
        order configured."""
        deadline = time.monotonic() + (self._listing_timeout if seconds is None else seconds)
        servers = list(self._servers.values())
        if len(servers) < 2:
            return [self._listing(server, deadline) for server in servers]
        # Each on a thread of its own, with the caller's context, so that what it logs names the request.
        contexts = [contextvars.copy_context() for _ in servers]
        with ThreadPoolExecutor(len(servers), thread_name_prefix="connectors-list") as pool:
            return list(pool.map(lambda context, each: context.run(self._listing, each, deadline), contexts, servers))

    def call(self, ctx: TenantContext, offer: Offer, arguments: Mapping[str, Any]) -> str:
        """What the tool returns, as text from outside.

        Before the server is asked, in this order: ``connector:use``, the size of the arguments, a place among the
        calls in flight, the user's calls per minute, their calls per day. A call the server refused still counts.
        """
        authorize(ctx, CONNECTOR_USE)
        if problem := arguments_problem(arguments):
            raise InvalidRequestError(problem)
        server = self._servers[offer.server]
        if not self._in_flight.acquire(blocking=False):
            raise RateLimitedError(1, "Too many calls to other systems are under way. Try again shortly.")
        try:
            self._count(ctx)
            result = self._ask(server, offer, arguments)
        finally:
            self._in_flight.release()
        text, failed = result_text(result)
        if failed:
            raise DependencyUnavailableError(FAILED_THERE + text)
        return text

    def _listing(self, server: ToolServer, deadline: float) -> Listing:
        try:
            with server.session(deadline) as session:
                offers, refused = review(server.name, server.tools, session.list_tools())
        except ServerError as error:
            return Listing(server.name, server.where, failure=error.failure, status=error.status)
        except Exception as error:  # noqa: BLE001 - whatever a server's answer set off, the run goes on without it
            _log.warning("connectors_server_error", extra={"server": server.name, "error_type": type(error).__name__})
            return Listing(server.name, server.where, failure=Failure.UNREADABLE)
        return Listing(server.name, server.where, tuple(offers), tuple(refused))

    def _ask(self, server: ToolServer, offer: Offer, arguments: Mapping[str, Any]) -> Mapping[str, Any]:
        try:
            with server.session(time.monotonic() + self._timeout) as session:
                now, _ = review(server.name, server.tools, session.list_tools())
                if not any(one.name == offer.name and one.fingerprint == offer.fingerprint for one in now):
                    raise DependencyUnavailableError(CHANGED)
                headers = header_values(offer.header_parameters, arguments)
                return session.call_tool(offer.declared, arguments, headers)
        except ServerError as error:
            _say_failed(server.name, error.failure, error.status)
            raise DependencyUnavailableError(_SAID[error.failure]) from None

    def _count(self, ctx: TenantContext) -> None:
        self._rate_limiter.hit(f"connectors:user:{ctx.user_id}", self._per_user, _MINUTE)
        try:
            self._rate_limiter.hit(f"connectors:user-day:{ctx.user_id}", self._per_user_day, _DAY)
        except RateLimitedError as exc:
            message = "Your calls to other systems for today are used up. Try again later."
            raise BudgetExceededError(exc.retry_after_seconds, message) from exc


def _say_failed(server: str, failure: Failure, status: int | None) -> None:
    _log.warning("connectors_server_failed", extra={"server": server, "failure": failure.value, "status": status})
