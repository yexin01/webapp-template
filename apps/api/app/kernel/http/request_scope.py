"""Request-level transaction and event dispatch (ADR-0003): the
request-scoped transaction dependency, and the middleware that dispatches a
request's events after its response.

``request_transaction`` is opt-in per router. Use it only for routes that
touch nothing but the database. A route that calls an external service must
not use it, or must call ``Transactions.release()`` before each such call, so
a pooled connection is never held idle in a transaction. A release lasts
until the request's next database block, which opens a new transaction.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import AsyncIterator, Callable, Sequence
from datetime import timedelta
from functools import partial
from uuid import UUID

import anyio
from anyio.lowlevel import RunVar
from starlette.types import ASGIApp, Receive, Scope, Send

from app.kernel.application.outbox import OutboxDispatcher, recorded_events
from app.kernel.errors import DependencyUnavailableError
from app.kernel.infrastructure.db import DATABASE_UNAVAILABLE, Database
from app.kernel.jobs import TIME_BUDGET_SECONDS
from app.kernel.request_context import run_unattributed

logger = logging.getLogger(__name__)


def request_transaction(database: Database) -> Callable[[], AsyncIterator[None]]:
    """Dependency: one ``app_api`` transaction for the whole request.

    Register it with ``Depends(..., scope="function")``, so the commit happens
    after the handler returns but **before** the response is sent. A failed
    commit therefore surfaces as an error, never as a false success. The
    transaction commits when the handler returns or raises a ``DomainError``
    (a 4xx or 503 the service chose, whose writes such as a denial's audit
    entry must persist), and rolls back on any other exception, so a 500
    never comes with committed writes.

    A request-scoped request holds a pooled connection across several
    threadpool hops (dependencies, endpoint, commit). Three measures keep
    connection holders from starving behind threads that are waiting for a
    connection:

    - **Admission:** at most ``api_pool_size`` scoped requests run at once.
      Others wait asynchronously, holding neither a thread nor a connection,
      for at most the connect timeout; then they get a 503, so a backlog
      during an outage cannot grow without bound. ``release()`` commits and
      gives the place back at once, so a request waiting on an external
      service never blocks other requests. Its next block takes a place
      again, waiting on its thread for at most the connect timeout (a 503
      after that), and opens a new transaction that commits or rolls back
      with the request. That block runs on an AnyIO worker thread, as
      FastAPI runs sync code, or on the event loop's own thread, which
      takes a free place or fails at once; on any other thread it cannot
      reach the loop, and fails with a ``RuntimeError``. The gate belongs
      to the event loop (an ASGI server runs one per process): an AnyIO
      semaphore cannot wake a waiter on another loop.
    - **Commit or rollback:** runs on its own one-off thread limiter, the
      pattern FastAPI uses for dependency exits, so it never queues behind the
      shared threadpool. It is shielded from cancellation, so a client that
      disconnects cannot leave the transaction open.
    """
    admission: RunVar[anyio.Semaphore] = RunVar("request_admission")

    def current_gate() -> anyio.Semaphore:
        try:
            return admission.get()
        except LookupError:
            gate = anyio.Semaphore(database.api_pool_size)
            admission.set(gate)
            return gate

    async def admitted(gate: anyio.Semaphore) -> bool:
        """Take a place, waiting at most the connect timeout; False (logged) when none came free."""
        with anyio.move_on_after(database.connect_timeout):
            await gate.acquire()
            return True
        logger.warning("database_admission_timeout", extra={"limit": database.api_pool_size})
        return False

    async def dependency() -> AsyncIterator[None]:
        gate = current_gate()
        if not await admitted(gate):
            raise DependencyUnavailableError(DATABASE_UNAVAILABLE)
        loop_thread = threading.get_ident()
        given_back = threading.Event()  # set while the request holds no place

        def give_back() -> None:
            # Called by ``release()``: from a worker thread, or from the event loop.
            if given_back.is_set():
                return
            try:
                if threading.get_ident() == loop_thread:
                    gate.release()
                else:
                    anyio.from_thread.run_sync(gate.release)
            except RuntimeError:
                return  # not an anyio worker thread: the teardown below gives the place back
            given_back.set()

        async def take_again() -> bool:
            if not await admitted(gate):
                return False
            given_back.clear()
            return True

        def wait_for_a_place() -> None:
            # An AnyIO worker thread reaches the loop without a token (which would need anyio 4.11); any other
            # thread cannot reach it, and fails here with a RuntimeError.
            if not anyio.from_thread.run(take_again):
                raise DependencyUnavailableError(DATABASE_UNAVAILABLE)

        def take_back() -> Callable[[], None] | None:
            # Called before the first block after ``release()``, on that block's thread: takes the place back at
            # once, or returns the wait for one, which the scope runs as a connection waiter (only a thread that
            # waits is one).
            if not given_back.is_set():
                return None  # ``release()`` could not give the place back, so the request still holds it
            if threading.get_ident() != loop_thread:
                return wait_for_a_place
            try:  # the loop's own thread cannot wait for the loop: a free place, or none
                gate.acquire_nowait()
            except anyio.WouldBlock:
                logger.warning("database_admission_timeout", extra={"limit": database.api_pool_size})
                raise DependencyUnavailableError(DATABASE_UNAVAILABLE) from None
            given_back.clear()
            return None

        token = database.begin_request_scope(on_release=give_back, on_reopen=take_back)
        error: BaseException | None = None
        try:
            yield
        except BaseException as exc:
            # FastAPI throws the handler's exception in here; it decides commit or rollback.
            error = exc
            raise
        finally:
            try:
                finish = database.end_request_scope(token, error=error)
                if finish is not None:
                    with anyio.CancelScope(shield=True):
                        await anyio.to_thread.run_sync(finish, limiter=anyio.CapacityLimiter(1))
            finally:
                if not given_back.is_set():
                    given_back.set()
                    gate.release()

    return dependency


def run_pass(
    dispatcher: OutboxDispatcher,
    recorded: Sequence[UUID],
    *,
    left_after_seconds: float,
    time_budget_seconds: float = TIME_BUDGET_SECONDS,
) -> None:
    """The pass after a response (ARCH-15): the events the request ``recorded`` and what follows from them; then, for
    what remains of the time budget, the events that others left untried for ``left_after_seconds``.

    Those are not the request's, so nothing their handlers log or report names it, its user or its organization.
    """
    deadline = time.monotonic() + time_budget_seconds
    dispatcher.dispatch(recorded, deadline=deadline)
    run_unattributed(dispatcher.dispatch_left, left_after=timedelta(seconds=left_after_seconds), deadline=deadline)


class AfterResponseDispatch:
    """Pure ASGI middleware: dispatch the events a request recorded once its response is sent, and what comes with
    them (``run_pass``).

    It runs when the application returns, so the response has been sent,
    whether it reports a success or an error (a domain error commits the
    request's writes and events). An unhandled error propagates through it
    before any response exists, so it dispatches nothing then, and the 500
    never waits: the request transaction rolls back, and an event that a
    route committed outside it is left to ``drain-outbox``. Failures here
    never affect the response, and anything left over is picked up by the
    ``drain-outbox`` job.

    Dispatch never takes the request threads: per event loop, at most
    ``DATABASE_WORKER_POOL_MAX_SIZE - 1`` dispatches run at once, on threads
    of their own, so one worker connection stays free for readiness and rate
    limits. A dispatch that finds no free slot within the connect timeout is
    left (``after_response_dispatch_deferred``): to a running one, which takes
    what has waited that long once it is through with its own events, or else
    to a later request's or to ``drain-outbox``.
    """

    def __init__(self, app: ASGIApp, *, dispatcher: OutboxDispatcher, database: Database) -> None:
        self.app = app
        self._dispatcher = dispatcher
        self._wait_seconds = database.connect_timeout
        self._size = max(1, database.worker_pool_size - 1)
        self._slots: RunVar[anyio.Semaphore] = RunVar(f"dispatch_slots_{id(self)}")
        self._threads: RunVar[anyio.CapacityLimiter] = RunVar(f"dispatch_threads_{id(self)}")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        with recorded_events() as recorded:
            await self.app(scope, receive, send)
        if recorded:
            await self._dispatch(list(recorded))

    async def _dispatch(self, recorded: list[UUID]) -> None:
        slots = self._slots_for_this_loop()
        acquired = False
        with anyio.move_on_after(self._wait_seconds):
            await slots.acquire()
            acquired = True
        if not acquired:
            logger.warning("after_response_dispatch_deferred", extra={"events": len(recorded)})
            return
        try:
            work = partial(run_pass, self._dispatcher, recorded, left_after_seconds=self._wait_seconds)
            await anyio.to_thread.run_sync(work, limiter=self._threads_for_this_loop())
        except Exception:
            logger.exception("after_response_dispatch_failed", extra={"events": len(recorded)})
        finally:
            slots.release()

    def _slots_for_this_loop(self) -> anyio.Semaphore:
        try:
            return self._slots.get()
        except LookupError:
            created = anyio.Semaphore(self._size)
            self._slots.set(created)
            return created

    def _threads_for_this_loop(self) -> anyio.CapacityLimiter:
        try:
            return self._threads.get()
        except LookupError:
            created = anyio.CapacityLimiter(self._size)
            self._threads.set(created)
            return created
