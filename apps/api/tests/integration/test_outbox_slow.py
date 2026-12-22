"""Slow events have places of their own (ARCH-15).

A handler that waits for someone else's server, or works for seconds, is subscribed with ``slow=True``, and the type of
its event is slow as a whole (``app.kernel.events``).

- The pass after a response has two parts, on places of their own. The first never starts a slow event; the second runs
  them, with what follows from them. So a server that never answers holds back no event of another module, and a busy
  first part holds back no slow one.
- One deadline covers both. The second part starts no event after it, not even the request's own.
- ``drain-outbox`` takes a slow event only when no other is due.
- The threads of both parts together hold one worker connection fewer than the pool has.

The places are held here by driving ``AfterResponseDispatch`` with an application that records events seeded before,
each call of it one request, all on one event loop. What a claim past waiting slow events costs is in
``test_outbox_claim_order.py``. Waits are on events, each with a time limit.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, ClassVar
from uuid import UUID, uuid4

import pytest
from anyio.from_thread import BlockingPortal, start_blocking_portal

from app.kernel.application import outbox as outbox_module
from app.kernel.application.outbox import OutboxDispatcher, note_recorded_event
from app.kernel.errors import DependencyUnavailableError
from app.kernel.events import SLOW_PLACES, Delivered, DomainEvent, EventHandlers
from app.kernel.http import request_scope as request_scope_module
from app.kernel.http.request_scope import AfterResponseDispatch, run_pass
from app.kernel.infrastructure.observability import JsonFormatter
from app.kernel.jobs import Job
from app.kernel.request_context import RequestTelemetry, request_id_var, request_telemetry_var, run_unattributed
from tests.conftest import Harness, superuser_query

pytestmark = pytest.mark.db

# How long a handler that hangs waits at most, and how long a test waits for what should happen at once: a test that
# goes wrong fails within seconds instead of hanging.
HANG_SECONDS = 20
WAIT_SECONDS = 10
# How long an event has been due, in seconds, before a pass takes it for one that its request left.
LEFT_AFTER = 5
CRON_SECRET = "cron-secret-test_only-0123456789abcdef0123"  # test-only value


@dataclass(frozen=True, slots=True, kw_only=True)
class Quick(DomainEvent):
    event_type: ClassVar[str] = "chain.quick"

    step: int


@dataclass(frozen=True, slots=True, kw_only=True)
class Slow(DomainEvent):
    event_type: ClassVar[str] = "chain.slow"

    step: int


class Stopwatch:
    """Stands in for a module's ``time``: it moves only when a handler says that it took that long."""

    def __init__(self) -> None:
        self.now = 1_000.0

    def monotonic(self) -> float:
        return self.now


@pytest.fixture
def stopwatch(monkeypatch: pytest.MonkeyPatch) -> Stopwatch:
    watch = Stopwatch()
    for module in (outbox_module, request_scope_module):
        monkeypatch.setattr(module, "time", watch)
    return watch


def dispatcher(
    harness: Harness,
    *,
    quick: Callable[[Delivered[Quick]], None] | None = None,
    slow: Callable[[Delivered[Slow]], None] | None = None,
) -> OutboxDispatcher:
    """A dispatcher with one handler for each kind, ``slow`` subscribed as slow; either may be left to do nothing."""
    handlers = EventHandlers()
    handlers.subscribe(Quick, "test.quick", quick or (lambda event: None))
    handlers.subscribe(Slow, "test.slow", slow or (lambda event: None), slow=True)
    return OutboxDispatcher(harness.container.kernel.store, handlers, harness.clock, max_attempts=3, lease_seconds=60)


def seeded(harness: Harness, event: type[Quick] | type[Slow], *, due: timedelta = timedelta(0), tried: int = 0) -> UUID:
    """A pending event that falls due ``due`` from now and has been tried ``tried`` times."""
    event_id, at = uuid4(), harness.clock.now() + due
    superuser_query(
        harness.database_url,
        "INSERT INTO app.outbox (id, event_type, payload, occurred_at, available_at, attempts) "
        "VALUES (%s, %s, '{\"step\": 0}', %s, %s, %s)",
        (event_id, event.event_type, at, at, tried),
    )
    return event_id


def left_by_another(harness: Harness, event: type[Quick] | type[Slow]) -> UUID:
    return seeded(harness, event, due=-timedelta(minutes=1))


def rows(harness: Harness) -> dict[UUID, tuple[str, int]]:
    found = superuser_query(harness.database_url, "SELECT id, status, attempts FROM app.outbox")
    return {event_id: (status, attempts) for event_id, status, attempts in found}


def statuses(harness: Harness, event: type[Quick] | type[Slow]) -> list[tuple[str, int]]:
    found = superuser_query(
        harness.database_url, "SELECT status, attempts FROM app.outbox WHERE event_type = %s", (event.event_type,)
    )
    return sorted(found)


def record(harness: Harness, event: DomainEvent) -> None:
    """Record an event as a handler does, in a worker transaction of its own: the pass that runs it follows it."""
    with harness.container.kernel.store.as_system() as t:
        t.record(event)


DONE = ("processed", 1)
UNTOUCHED = ("pending", 0)


class Hang:
    """A handler that waits, as one does for a server that does not answer, until the test lets go of it."""

    def __init__(self) -> None:
        self.release = threading.Event()
        self.entered = threading.Semaphore(0)
        self.seen: list[UUID] = []

    def __call__(self, event: Delivered[Any]) -> None:
        self.seen.append(event.id)
        self.entered.release()
        self.release.wait(HANG_SECONDS)

    def await_entered(self, count: int) -> None:
        for n in range(count):
            assert self.entered.acquire(timeout=WAIT_SECONDS), f"only {n} of {count} handlers started"


class Server:
    """Requests to one server process: each call of ``request`` is one request, whose response records ``events``,
    and returns once what comes after the response is done."""

    def __init__(self, portal: BlockingPortal, harness: Harness, outbox: OutboxDispatcher) -> None:
        async def app(scope: Any, receive: Any, send: Any) -> None:
            for event_id, event_type in scope["records"]:
                note_recorded_event(event_id, event_type)

        self._portal = portal
        self._middleware = AfterResponseDispatch(app, dispatcher=outbox, database=harness.container.kernel.database)

    def request(self, *records: tuple[UUID, type[Quick] | type[Slow]]) -> Future[None]:
        scope = {"type": "http", "records": [(event_id, event.event_type) for event_id, event in records]}
        return self._portal.start_task_soon(self._middleware, scope, None, None)


@contextmanager
def server(harness: Harness, outbox: OutboxDispatcher, *hangs: Hang) -> Iterator[Server]:
    """A server whose hanging handlers are let go when the block ends, however it ends."""
    with start_blocking_portal() as portal:
        try:
            yield Server(portal, harness, outbox)
        finally:
            for hang in hangs:
                hang.release.set()


def deferred(caplog: pytest.LogCaptureFixture) -> list[tuple[bool, int]]:
    """Of each part that found no place: whether it was the slow one, and how many events it had."""
    return [
        (r.__dict__["slow"], r.__dict__["events"])
        for r in list(caplog.records)
        if r.getMessage() == "after_response_dispatch_deferred"
    ]


# -- The places ----------------------------------------------------------------------------------------------------


def test_a_slow_handler_that_hangs_on_every_slow_place_holds_back_no_other_event(
    make_harness: Callable[..., Harness], caplog: pytest.LogCaptureFixture
) -> None:
    """One account's endpoints that accept a delivery and never answer, say. Every slow place is taken; another
    request's quick events go on, and its slow one is left, which a later request or the job takes."""
    h = make_harness({"database_connect_timeout_seconds": 2})
    hang, quick = Hang(), []
    outbox = dispatcher(h, quick=lambda event: quick.append(event.id), slow=hang)
    hanging = [seeded(h, Slow) for _ in range(SLOW_PLACES)]
    with caplog.at_level(logging.WARNING), server(h, outbox, hang) as app:
        waiting = [app.request((event_id, Slow)) for event_id in hanging]
        hang.await_entered(SLOW_PLACES)

        own_quick, own_slow = seeded(h, Quick), seeded(h, Slow)
        app.request((own_quick, Quick), (own_slow, Slow)).result(WAIT_SECONDS)
        assert quick == [own_quick]
        assert rows(h)[own_quick] == DONE
        assert rows(h)[own_slow] == UNTOUCHED
        assert deferred(caplog) == [(True, 1)]
        assert sorted(hang.seen) == sorted(hanging)

        hang.release.set()
        for request in waiting:
            request.result(WAIT_SECONDS)
    assert [rows(h)[event_id] for event_id in hanging] == [DONE] * SLOW_PLACES


def test_a_slow_event_is_handled_while_every_place_of_the_first_part_is_taken(
    make_harness: Callable[..., Harness], caplog: pytest.LogCaptureFixture
) -> None:
    """The first part finds no place within the wait and is left to others, and that does not stop the second."""
    h = make_harness({"database_connect_timeout_seconds": 2})
    places = h.container.settings.database_worker_pool_max_size - 1
    hang, slow = Hang(), []
    outbox = dispatcher(h, quick=hang, slow=lambda event: slow.append(event.id))
    busy = [seeded(h, Quick) for _ in range(places)]
    with caplog.at_level(logging.WARNING), server(h, outbox, hang) as app:
        waiting = [app.request((event_id, Quick)) for event_id in busy]
        hang.await_entered(places)

        own_quick, own_slow = seeded(h, Quick), seeded(h, Slow)
        app.request((own_quick, Quick), (own_slow, Slow)).result(WAIT_SECONDS)
        assert slow == [own_slow]
        assert rows(h)[own_slow] == DONE
        assert rows(h)[own_quick] == UNTOUCHED
        assert deferred(caplog) == [(False, 1)]

        hang.release.set()
        for request in waiting:
            request.result(WAIT_SECONDS)


def test_an_event_left_by_another_request_is_taken_by_a_request_with_events_of_its_kind(
    harness: Harness,
) -> None:
    """A request with no events of one kind takes no place for that part, so it leaves what others left of that
    kind to a request that has some, or to the job."""
    outbox = dispatcher(harness)
    with server(harness, outbox) as app:
        left_quick, left_slow = left_by_another(harness, Quick), left_by_another(harness, Slow)
        app.request((seeded(harness, Quick), Quick)).result(WAIT_SECONDS)
        assert (rows(harness)[left_quick], rows(harness)[left_slow]) == (DONE, UNTOUCHED)

        left_quick = left_by_another(harness, Quick)
        app.request((seeded(harness, Slow), Slow)).result(WAIT_SECONDS)
        assert (rows(harness)[left_quick], rows(harness)[left_slow]) == (UNTOUCHED, DONE)

        left_slow = left_by_another(harness, Slow)
        app.request((seeded(harness, Quick), Quick), (seeded(harness, Slow), Slow)).result(WAIT_SECONDS)
        assert (rows(harness)[left_quick], rows(harness)[left_slow]) == (DONE, DONE)


def test_the_second_part_runs_beside_what_others_left(harness: Harness) -> None:
    """The first part still works through what others left while the request's own slow events run: neither waits for
    the other's backlog."""
    left = Hang()
    slow_done = threading.Event()

    def quick(event: Delivered[Quick]) -> None:
        if event.id == left_id:
            left(event)

    left_id = left_by_another(harness, Quick)
    outbox = dispatcher(harness, quick=quick, slow=lambda event: slow_done.set())
    with server(harness, outbox, left) as app:
        request = app.request((seeded(harness, Quick), Quick), (seeded(harness, Slow), Slow))
        left.await_entered(1)
        assert slow_done.wait(WAIT_SECONDS), "the slow event waited for what others left"
        left.release.set()
        request.result(WAIT_SECONDS)


def test_a_slow_event_recorded_after_the_second_part_has_ended_is_still_handled(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A handler of what others left records one once the second part is through: that part runs again for it."""
    second_part_done = threading.Event()
    handled: list[int] = []

    def quick(event: Delivered[Quick]) -> None:
        if event.id == left_id:
            assert second_part_done.wait(WAIT_SECONDS)
            record(harness, Slow(step=1))

    left_id = left_by_another(harness, Quick)
    outbox = dispatcher(harness, quick=quick, slow=lambda event: handled.append(event.event.step))
    dispatch_left = outbox.dispatch_left

    def noting_the_end_of_the_second_part(**kwargs: Any) -> Any:
        report = dispatch_left(**kwargs)
        if kwargs.get("slow"):  # its last step
            second_part_done.set()
        return report

    monkeypatch.setattr(outbox, "dispatch_left", noting_the_end_of_the_second_part)
    with server(harness, outbox) as app:
        app.request((seeded(harness, Quick), Quick), (seeded(harness, Slow), Slow)).result(WAIT_SECONDS)
    assert handled == [0, 1]
    assert statuses(harness, Slow) == [DONE, DONE]


def test_the_threads_of_both_parts_hold_one_worker_connection_fewer_than_the_pool(
    harness: Harness,
) -> None:
    """Four slow places on a pool of three connections: handlers that hold a transaction each (which a slow handler
    should not) still leave one connection to readiness and rate limits."""
    inside, release = threading.Semaphore(0), threading.Event()
    store = harness.container.kernel.store

    def holding(event: Delivered[Slow]) -> None:
        with store.as_system():
            inside.release()
            release.wait(HANG_SECONDS)

    places = harness.container.settings.database_worker_pool_max_size - 1
    events = [seeded(harness, Slow) for _ in range(SLOW_PLACES)]
    with server(harness, dispatcher(harness, slow=holding)) as app:
        try:
            waiting = [app.request((event_id, Slow)) for event_id in events]
            for _ in range(places):
                assert inside.acquire(timeout=WAIT_SECONDS)
            assert not inside.acquire(timeout=0.5), "a handler holds the last worker connection"
            assert harness.client.get("/api/v1/ready").status_code == 200
        finally:
            release.set()
        for request in waiting:
            request.result(WAIT_SECONDS)
    assert [rows(harness)[event_id] for event_id in events] == [DONE] * SLOW_PLACES


def test_the_spared_connection_is_counted_per_thread_and_in_work_run_unattributed(
    make_harness: Callable[..., Harness],
) -> None:
    """With one place (a pool of two): a transaction inside another takes no second place, so a thread never waits for
    itself; a second marked thread waits and then fails, also for work run for nobody in particular; an unmarked thread
    is not counted at all."""
    h = make_harness({"database_worker_pool_max_size": 2, "database_connect_timeout_seconds": 2})
    database, store = h.container.kernel.database, h.container.kernel.store
    holding, release = threading.Event(), threading.Event()

    def open_one() -> None:
        with store.as_system() as t:
            t.repo.ping()

    def hold() -> None:
        with database.keeping_a_worker_connection_free(), store.as_system():
            holding.set()
            release.wait(HANG_SECONDS)

    with database.keeping_a_worker_connection_free(), store.as_system():
        open_one()  # inside another: no second place

    holder = threading.Thread(target=hold)
    holder.start()
    try:
        assert holding.wait(WAIT_SECONDS)
        open_one()  # not after-response work
        with database.keeping_a_worker_connection_free():
            with pytest.raises(DependencyUnavailableError):
                open_one()
            with pytest.raises(DependencyUnavailableError):
                run_unattributed(open_one)
    finally:
        release.set()
        holder.join(WAIT_SECONDS)
    with database.keeping_a_worker_connection_free():
        open_one()  # the place was given back


# -- The pass ------------------------------------------------------------------------------------------------------


def test_a_chain_goes_from_a_quick_event_over_a_slow_one_to_a_quick_one_in_one_pass(harness: Harness) -> None:
    """The text of a file is read by a slow handler and indexed by a quick one, say: no schedule stands between, and
    all of it runs under the ID of the request that began it."""
    seen: list[tuple[str, int, str | None]] = []

    def log(kind: str, step: int) -> None:
        line = json.loads(JsonFormatter().format(logging.LogRecord("t", logging.INFO, "", 0, "x", None, None)))
        seen.append((kind, step, line.get("request_id")))

    def quick(event: Delivered[Quick]) -> None:
        log("quick", event.event.step)
        if event.event.step == 0:
            record(harness, Slow(step=1))

    def slow(event: Delivered[Slow]) -> None:
        log("slow", event.event.step)
        record(harness, Quick(step=2))

    telemetry = RequestTelemetry("req-chain-1")
    id_token, telemetry_token = request_id_var.set("req-chain-1"), request_telemetry_var.set(telemetry)
    try:
        run_pass(dispatcher(harness, quick=quick, slow=slow), [seeded(harness, Quick)], left_after_seconds=LEFT_AFTER)
    finally:
        request_telemetry_var.reset(telemetry_token)
        request_id_var.reset(id_token)
    assert seen == [("quick", 0, "req-chain-1"), ("slow", 1, "req-chain-1"), ("quick", 2, "req-chain-1")]
    assert list(rows(harness).values()) == [DONE] * 3


def test_the_first_part_starts_no_slow_event(harness: Harness) -> None:
    """Not the request's own, not one a handler records, and none that others left: they are for the second part."""
    started: list[str] = []
    outbox = dispatcher(
        harness,
        quick=lambda event: record(harness, Slow(step=1)),
        slow=lambda event: started.append("slow"),
    )
    own_slow, left_slow = seeded(harness, Slow), left_by_another(harness, Slow)
    own_quick = seeded(harness, Quick)
    deadline, handed = time.monotonic() + 60, deque[UUID]()
    outbox.dispatch([own_quick, own_slow], deadline=deadline, slow_to=handed)
    outbox.dispatch_left(left_after=timedelta(seconds=LEFT_AFTER), deadline=deadline, slow_to=handed)
    assert started == []
    assert len(handed) == 1
    assert (rows(harness)[own_slow], rows(harness)[left_slow]) == (UNTOUCHED, UNTOUCHED)
    assert statuses(harness, Slow) == [UNTOUCHED] * 3


def test_a_pass_takes_what_others_left_of_both_kinds_and_logs_it_under_nobody(harness: Harness) -> None:
    seen: list[tuple[str, str | None]] = []

    def log(kind: str) -> Callable[[Delivered[Any]], None]:
        def handler(event: Delivered[Any]) -> None:
            line = json.loads(JsonFormatter().format(logging.LogRecord("t", logging.INFO, "", 0, "x", None, None)))
            seen.append((kind, line.get("request_id")))

        return handler

    left_quick, left_slow = left_by_another(harness, Quick), left_by_another(harness, Slow)
    own_quick, own_slow = seeded(harness, Quick), seeded(harness, Slow)
    token = request_id_var.set("req-own-1")
    try:
        outbox = dispatcher(harness, quick=log("quick"), slow=log("slow"))
        run_pass(outbox, [own_quick, own_slow], left_after_seconds=LEFT_AFTER)
    finally:
        request_id_var.reset(token)
    assert seen == [("quick", "req-own-1"), ("slow", "req-own-1"), ("slow", None), ("quick", None)]
    assert {rows(harness)[i] for i in (left_quick, left_slow, own_quick, own_slow)} == {DONE}


def test_a_request_with_five_slow_events_starts_none_once_the_first_has_spent_the_budget(
    harness: Harness, stopwatch: Stopwatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Unlike the events that are not slow, the request's own wait for no more than the deadline: the four left are
    untried, so a later request or the job takes them. Nothing is logged: no schedule is behind."""

    def slow(event: Delivered[Slow]) -> None:
        stopwatch.now += 60
        record(harness, Slow(step=1))  # nor is what it recorded started

    own = [seeded(harness, Slow) for _ in range(5)]
    with caplog.at_level(logging.INFO):
        run_pass(dispatcher(harness, slow=slow), own, left_after_seconds=LEFT_AFTER, time_budget_seconds=60)
    assert statuses(harness, Slow) == [UNTOUCHED] * 5 + [DONE]
    assert [r.getMessage() for r in caplog.records] == []


def test_what_takes_the_whole_budget_in_the_first_part_leaves_the_requests_own_slow_events(
    harness: Harness, stopwatch: Stopwatch
) -> None:
    def quick(event: Delivered[Quick]) -> None:
        stopwatch.now += 60

    own_quick, own_slow = seeded(harness, Quick), seeded(harness, Slow)
    run_pass(dispatcher(harness, quick=quick), [own_quick, own_slow], left_after_seconds=LEFT_AFTER)
    assert (rows(harness)[own_quick], rows(harness)[own_slow]) == (DONE, UNTOUCHED)


def test_after_a_jobs_response_a_hundred_slow_events_run_on_one_slow_place_until_the_deadline(
    make_harness: Callable[..., Harness], stopwatch: Stopwatch, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A job records them, and its response takes no place of the first part for them: the second handles them one
    after another until the deadline, and leaves the rest to another request or the drain."""
    h = make_harness({"cron_secret": CRON_SECRET})
    kernel = h.container.kernel

    def slow(event: Delivered[Slow]) -> None:
        stopwatch.now += 10

    kernel.handlers.subscribe(Slow, "test.slow", slow, slow=True)

    def record_many() -> dict[str, int]:
        with kernel.store.as_system() as t:
            for n in range(100):
                t.record(Slow(step=n))
        return {"recorded": 100}

    kernel.jobs.register(Job("record-many", "Records a hundred slow events.", "0 0 1 1 *", record_many))
    monkeypatch.setattr(kernel.outbox, "dispatch", lambda *args, **kwargs: pytest.fail("a first part ran"))
    response = h.client.get("/api/v1/jobs/record-many", headers={"Authorization": f"Bearer {CRON_SECRET}"})
    assert response.status_code == 200
    assert statuses(h, Slow) == [UNTOUCHED] * 94 + [DONE] * 6


# -- The job's drain -----------------------------------------------------------------------------------------------


def test_a_drain_takes_a_slow_event_only_when_no_other_is_due(harness: Harness) -> None:
    """At each step the events that are not slow come first, untried and retries, then the slow ones, each kind in
    the order there is otherwise: a retry that is not slow runs before a slow event nobody has tried."""
    order: list[UUID] = []
    outbox = dispatcher(harness, quick=lambda e: order.append(e.id), slow=lambda e: order.append(e.id))
    slow_untried = seeded(harness, Slow, due=-timedelta(hours=2))
    slow_retry = seeded(harness, Slow, due=-timedelta(hours=3), tried=1)
    quick_retry = seeded(harness, Quick, due=-timedelta(minutes=1), tried=1)
    quick_untried = seeded(harness, Quick, due=-timedelta(seconds=1))
    report = outbox.drain()
    assert order == [quick_untried, quick_retry, slow_untried, slow_retry]
    assert (report.claimed, report.processed) == (4, 4)


def test_an_event_that_falls_due_during_a_drain_goes_before_the_slow_ones_left(harness: Harness) -> None:
    """The step decides, not a list made at the start: a quick event recorded while a slow one ran comes next."""
    order: list[str] = []

    def slow(event: Delivered[Slow]) -> None:
        order.append("slow")
        if event.id == first:
            record(harness, Quick(step=1))

    first = seeded(harness, Slow, due=-timedelta(minutes=2))
    seeded(harness, Slow, due=-timedelta(minutes=1))
    dispatcher(harness, quick=lambda e: order.append("quick"), slow=slow).drain()
    assert order == ["slow", "quick", "slow"]


def test_one_budget_covers_the_events_of_both_kinds_in_a_drain(harness: Harness) -> None:
    quick, slow = seeded(harness, Quick), seeded(harness, Slow)
    report = dispatcher(harness).drain(time_budget_seconds=0)
    assert (report.claimed, report.budget_spent) == (1, True)
    assert (rows(harness)[quick], rows(harness)[slow]) == (DONE, UNTOUCHED)
