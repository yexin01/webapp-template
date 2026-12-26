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

import asyncio
import logging
import threading
import time
from collections import deque
from collections.abc import AsyncIterator, Callable, Iterator, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager, contextmanager, nullcontext
from datetime import timedelta
from functools import partial
from typing import NamedTuple
from uuid import UUID

import anyio
from anyio.lowlevel import RunVar
from starlette.types import ASGIApp, Receive, Scope, Send

from app.kernel.application.outbox import OutboxDispatcher, RecordedEvent, recorded_events
from app.kernel.errors import DependencyUnavailableError
from app.kernel.events import SLOW_PLACES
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


def taking_turns(places: int, timeout: float) -> Callable[[], AbstractAsyncContextManager[None]]:
    """For work a request does on the worker pool before anyone is known, such as looking a key up: ``places`` requests
    do it at once. The others wait asynchronously, holding neither a thread nor a connection, for at most ``timeout``
    seconds, and then get a 503. So however many ask, they take no more connection waiter's places than that from the
    requests of signed-in users (``Database``, "The thread budget"). One gate per event loop, as admission has."""
    gates: RunVar[anyio.Semaphore] = RunVar("turns")

    @asynccontextmanager
    async def turn() -> AsyncIterator[None]:
        try:
            gate = gates.get()
        except LookupError:
            gate = anyio.Semaphore(places)
            gates.set(gate)
        taken = False
        with anyio.move_on_after(timeout):
            await gate.acquire()
            taken = True
        if not taken:
            logger.warning("database_admission_timeout", extra={"limit": places})
            raise DependencyUnavailableError(DATABASE_UNAVAILABLE)
        try:
            yield
        finally:
            gate.release()

    return turn


class _Taken(NamedTuple):
    """A slow event taken out of its queue for the run that starts for it, so that nothing starts another for it."""

    event_id: UUID
    of_others: bool  # of another request's chain: what its handlers log names nobody


class _Pass:
    """One pass after a response (ARCH-15), as the steps of its two parts.

    The first part, ``own`` and then ``left``, never starts a slow event. The second, ``slow``, handles the slow ones.
    What the first part's handlers record that is slow is handed to the second, which may be running meanwhile, on
    other threads: it goes into a queue that they take from, and ``ring`` says that it did. One deadline covers all of
    them.

    Events that others left are not the request's, so nothing their handlers log or report names it, its user or its
    organization; nor does what follows from them.
    """

    def __init__(
        self,
        dispatcher: OutboxDispatcher,
        own: Sequence[UUID],
        own_slow: Sequence[UUID],
        *,
        left_after: timedelta,
        deadline: float,
        ring: Callable[[], object],
    ) -> None:
        self._dispatcher = dispatcher
        self._left_after = left_after
        self._ring = ring
        self.own_events = own
        self.deadline = deadline
        self.a_run_failed = False  # set on its thread by a run that fails, before it puts its own event back
        # The slow events to handle: those of the request and of its chain, and those of other requests' chains, apart
        # so that the second are logged under nobody's ID.
        self._slow_of_the_request: deque[UUID] = deque(own_slow)
        self._slow_of_others: deque[UUID] = deque()

    @property
    def slow_waiting(self) -> int:
        return len(self._slow_of_the_request) + len(self._slow_of_others)

    def own(self) -> None:
        """The request's own events that are not slow, whatever time they take, and what follows from them."""
        hand_over = self._into(self._slow_of_the_request)
        self._dispatcher.dispatch(
            self.own_events, deadline=self.deadline, hand_over=hand_over, for_others=run_unattributed
        )

    def left(self) -> None:
        """What others left that is not slow."""
        run_unattributed(
            self._dispatcher.dispatch_left,
            left_after=self._left_after,
            deadline=self.deadline,
            hand_over=self._into(self._slow_of_others),
        )

    def take_slow(self) -> _Taken | None:
        """The next slow event that waits, out of its queue: the request's before those of others. None when there is
        none, as when a run that is going has just taken the last."""
        for of_others in (False, True):
            try:
                return _Taken(self._queue(of_others).popleft(), of_others)
            except IndexError:
                continue
        return None

    def put_back(self, taken: _Taken) -> None:
        """Before the others of its kind, for the next run: none came to be for it."""
        self._queue(taken.of_others).appendleft(taken.event_id)

    def slow(self, taken: _Taken | None) -> None:
        """A run of the second part: the event it was started for, if it was for one, then the slow events handed to
        it, then the slow ones that others left, one at a time. What is handed over meanwhile goes before the next of
        those. A run that fails before it claimed its event puts it back, for a run of the pass that still goes on."""
        mine = deque[UUID]() if taken is None else deque([taken.event_id])
        try:
            if taken is not None:
                self._dispatch_slow(mine, of_others=taken.of_others)
            while True:
                for of_others in (False, True):
                    self._dispatch_slow(self._queue(of_others), of_others=of_others)
                left = run_unattributed(
                    self._dispatcher.dispatch_left,
                    slow=True,
                    at_most=1,
                    left_after=self._left_after,
                    deadline=self.deadline,
                )
                if not left.claimed:
                    return
        except BaseException:
            self.a_run_failed = True  # first: the pass must not start a run for what goes back now
            if taken is not None and mine:
                self.put_back(taken)
            raise

    def _queue(self, of_others: bool) -> deque[UUID]:
        return self._slow_of_others if of_others else self._slow_of_the_request

    def _dispatch_slow(self, ids: deque[UUID], *, of_others: bool) -> None:
        if of_others:
            run_unattributed(self._dispatcher.dispatch_slow, ids, deadline=self.deadline)
        else:
            self._dispatcher.dispatch_slow(ids, deadline=self.deadline, for_others=run_unattributed)

    def _into(self, queue: deque[UUID]) -> Callable[[UUID], None]:
        def hand_over(event_id: UUID) -> None:
            queue.append(event_id)
            self._ring()

        return hand_over


class _Bell:
    """Wakes a pass on its event loop: rung for each hand-over, when a part or a run of one ends, and, while the pass
    has an event waiting for a slow place, when any pass gives one back."""

    def __init__(self) -> None:
        self._rung = anyio.Event()

    def ring(self) -> None:
        self._rung.set()

    def listen(self) -> anyio.Event:
        """The event that the next ring sets. Ask for it before looking for what there is to do: what is rung after
        that is then not missed."""
        self._rung = anyio.Event()
        return self._rung


class _Places:
    """The dispatches of one kind of part that may run at once, per event loop, and the threads they run on."""

    def __init__(self, size: int, *, database: Database, wait_seconds: float, slow: bool) -> None:
        self._size = size
        self._database = database
        self._wait_seconds = wait_seconds
        self._slow = slow
        self._slots: RunVar[anyio.Semaphore] = RunVar(f"dispatch_slots_{id(self)}")
        self._threads: RunVar[anyio.CapacityLimiter] = RunVar(f"dispatch_threads_{id(self)}")
        self._waiting: RunVar[set[_Bell]] = RunVar(f"dispatch_waiting_{id(self)}")

    def take(self, *, leaving: int = 0) -> bool:
        """Take a place if one is free now and ``leaving`` more stay free."""
        slots = self._slots_for_this_loop()
        if slots.value <= leaving:
            return False
        slots.acquire_nowait()
        return True

    def give_back(self) -> None:
        """A place that was taken: to whoever waits for one, else free. The passes with an event waiting for a free
        place are told, since nothing else would tell them when another request's run ends."""
        self._slots_for_this_loop().release()
        for bell in self._waiting_for_this_loop():
            bell.ring()

    @contextmanager
    def telling(self, bell: _Bell) -> Iterator[None]:
        """Ring ``bell`` for every place given back while the block runs, which is while its pass has an event that a
        free place would start. Each rung pass looks for itself, one after another on the loop, so two never take one
        place."""
        waiting = self._waiting_for_this_loop()
        waiting.add(bell)
        try:
            yield
        finally:
            waiting.discard(bell)

    async def wait(self, *, events: int) -> bool:
        """Take a place once one is free. False, with a line in the log, if none is within the wait: ``events`` is
        what the line says was to be handled."""
        with anyio.move_on_after(self._wait_seconds):
            await self._slots_for_this_loop().acquire()
            return True
        logger.warning("after_response_dispatch_deferred", extra={"events": events, "slow": self._slow})
        return False

    async def use(self, work: Callable[[], None], *, events: int, logged: Callable[[], bool] = lambda: False) -> bool:
        """Run ``work`` on a thread of these places, on a place that was taken, and give it back. A failure is logged,
        never raised, since it affects no response and no other part; False says that there was one. ``logged`` says
        that a failure of the same pass is in the log already: this one then adds no line."""
        try:
            await anyio.to_thread.run_sync(self._on_thread, work, limiter=self._threads_for_this_loop())
        except Exception:
            if not logged():
                logger.exception("after_response_dispatch_failed", extra={"events": events, "slow": self._slow})
            return False
        finally:
            self.give_back()
        return True

    def _on_thread(self, work: Callable[[], None]) -> None:
        with self._database.keeping_a_worker_connection_free(slow=self._slow):
            work()

    def _slots_for_this_loop(self) -> anyio.Semaphore:
        try:
            return self._slots.get()
        except LookupError:
            created = anyio.Semaphore(self._size)
            self._slots.set(created)
            return created

    def _waiting_for_this_loop(self) -> set[_Bell]:
        try:
            return self._waiting.get()
        except LookupError:
            created: set[_Bell] = set()
            self._waiting.set(created)
            return created

    def _threads_for_this_loop(self) -> anyio.CapacityLimiter:
        try:
            return self._threads.get()
        except LookupError:
            created = anyio.CapacityLimiter(self._size)
            self._threads.set(created)
            return created


class AfterResponseDispatch:
    """Pure ASGI middleware: dispatch the events a request recorded once its response is sent, and what comes with
    them (``_Pass``).

    It runs when the application returns, so the response has been sent,
    whether it reports a success or an error (a domain error commits the
    request's writes and events). An unhandled error propagates through it
    before any response exists, so it dispatches nothing then, and the 500
    never waits: the request transaction rolls back, and an event that a
    route committed outside it is left to ``drain-outbox``. Failures here
    never affect the response, and anything left over is picked up by the
    ``drain-outbox`` job.

    Dispatch never takes the request threads, and its two parts never take
    each other's. Per event loop, at most ``DATABASE_WORKER_POOL_MAX_SIZE - 1``
    first parts (the events that are not slow) and at most ``SLOW_PLACES``
    runs of second parts (the slow ones) go on at once, on threads of their
    own, so a system that answers slowly, or never, holds back no event of
    another module. One request holds all but one of the slow places at most,
    so the slow event of one other request still finds one; those of a third
    and a fourth wait until a place is given back. Together their system
    transactions hold at most ``DATABASE_WORKER_POOL_MAX_SIZE - 1`` worker
    connections, so one stays free for readiness and rate limits, and those of
    the slow part one fewer still, so a pool of three or more leaves one to the
    events that are not slow (``Database.keeping_a_worker_connection_free``).

    A part that finds no free place within the connect timeout is left
    (``after_response_dispatch_deferred``), and does not stop the other: to a
    running one, which takes what has waited that long once it is through with
    its own events, or else to a later request's or to ``drain-outbox``. A
    request with no event that is not slow takes no place for the first part.
    One with no slow event of its own takes a slow place only to look for what
    others left, so that an event put off or left is found by any request that
    records one (``_second_part``).
    """

    def __init__(self, app: ASGIApp, *, dispatcher: OutboxDispatcher, database: Database) -> None:
        self.app = app
        self._dispatcher = dispatcher
        self._wait_seconds = database.connect_timeout
        self._first = _Places(
            max(1, database.worker_pool_size - 1), database=database, wait_seconds=self._wait_seconds, slow=False
        )
        self._second = _Places(SLOW_PLACES, database=database, wait_seconds=self._wait_seconds, slow=True)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        with recorded_events() as recorded:
            await self.app(scope, receive, send)
        if recorded:
            await self._dispatch(list(recorded))

    async def _dispatch(self, recorded: list[RecordedEvent]) -> None:
        own: list[UUID] = []
        own_slow: list[UUID] = []
        for event in recorded:
            (own_slow if self._dispatcher.is_slow(event.event_type) else own).append(event.id)
        bell, own_done, first_over = _Bell(), anyio.Event(), anyio.Event()
        work = _Pass(
            self._dispatcher,
            own,
            own_slow,
            left_after=timedelta(seconds=self._wait_seconds),
            deadline=time.monotonic() + TIME_BUDGET_SECONDS,
            # A hand-over must not wait for the loop: a server stopped by force leaves its loop stopped and not closed,
            # and the thread would wait for ever. anyio has no call that does not wait, and the server's loop is
            # asyncio's. Once the loop is closed this raises, and the thread ends.
            ring=partial(asyncio.get_running_loop().call_soon_threadsafe, bell.ring),
        )
        # The second part starts once the first has handled the request's own events, whose handlers may record slow
        # ones, and runs beside what others left, so that neither waits for the other's backlog.
        async with anyio.create_task_group() as parts:
            if own:
                parts.start_soon(self._first_part, work, own_done, first_over, bell)
                await own_done.wait()
            else:
                first_over.set()
            await self._second_part(work, bell, first_over)

    async def _first_part(self, work: _Pass, own_done: anyio.Event, over: anyio.Event, bell: _Bell) -> None:
        loop = asyncio.get_running_loop()

        def on_thread() -> None:
            try:
                work.own()
            finally:
                loop.call_soon_threadsafe(own_done.set)  # without waiting, as for a hand-over
            work.left()

        try:
            if await self._first.wait(events=len(work.own_events)):
                await self._first.use(on_thread, events=len(work.own_events))
        finally:
            own_done.set()  # also when no place came free
            over.set()
            bell.ring()

    async def _second_part(self, work: _Pass, bell: _Bell, first_over: anyio.Event) -> None:
        """Run the second part for as long as there may be something for it.

        Each slow event that waits gets a run of its own while a place can be had, also one that another request's run
        gives back (``_Places.telling``). The event leaves its queue as the run starts, so that no bell starts a second
        run for it; a run that finds no place puts it back. A further run of the pass leaves a place free. A pass that
        has had no run looks once, after the first part, for slow events that others left, and only while no slow run
        goes on in the process: one that does looks for them itself, and a second look would wait for the connection
        that run works with. After a run that failed there is no other; after one that found no place, none waits for
        a place again."""
        going, deferred, failed, looked = 0, False, False, not self._dispatcher.has_slow

        async def run(taken: _Taken | None, *, placed: bool) -> None:
            nonlocal going, deferred, failed
            events = work.slow_waiting + (taken is not None)
            try:
                if not placed and not await self._second.wait(events=events):
                    deferred = True
                    if taken is not None:
                        work.put_back(taken)
                elif not await self._second.use(partial(work.slow, taken), events=events, logged=lambda: failed):
                    failed = True
            finally:
                going -= 1
                bell.ring()

        async with anyio.create_task_group() as runs:

            def start(taken: _Taken | None, *, placed: bool) -> None:
                nonlocal going, looked
                going += 1
                looked = True  # every run ends with what others left
                runs.start_soon(partial(run, taken, placed=placed))

            while True:
                news = bell.listen()
                in_time = not (failed or work.a_run_failed) and time.monotonic() < work.deadline
                while in_time and work.slow_waiting:
                    placed = self._second.take(leaving=1 if going else 0)
                    if not placed and (going or deferred):
                        break
                    if (taken := work.take_slow()) is None:  # a run that is going took the last one
                        if placed:
                            self._second.give_back()
                        break
                    start(taken, placed=placed)
                if going == 0 and first_over.is_set():
                    if looked or not in_time or not self._second.take(leaving=SLOW_PLACES - 1):
                        return
                    start(None, placed=True)
                with self._second.telling(bell) if in_time and work.slow_waiting else nullcontext():
                    await news.wait()
