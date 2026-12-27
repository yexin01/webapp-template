"""Slow events have places of their own (ARCH-15).

A handler that waits for someone else's server, or works for seconds, is subscribed with ``slow=True``, and the type of
its event is slow as a whole (``app.kernel.events``).

- The pass after a response has two parts, on places of their own. The first never starts a slow event; the second runs
  them, with what follows from them. So a server that never answers holds back no event of another module, and a busy
  first part holds back no slow one.
- What the first part's handlers record that is slow is handed over, and starts while the first part goes on. Each slow
  event that waits gets one run, and one request leaves a slow place free for others.
- A pass looks once for slow events that others left, also for a request without any of its own, while no slow run goes
  on.
- One deadline covers both. The second part starts no event after it, not even the request's own.
- ``drain-outbox`` takes a slow event only when no other is due.
- The threads of both parts together hold one worker connection fewer than the pool has, and those of the slow part one
  fewer still, so work in the database holds back no event of the other kind and no handler runs twice for it.

The places are held here by driving ``AfterResponseDispatch`` with an application that records events seeded before,
each call of it one request (``tests/outbox_harness.py``). What a claim past waiting slow events costs is in
``test_outbox_claim_order.py``. Waits are on events, each with a time limit.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, ClassVar
from uuid import UUID

import anyio
import pytest

from app.kernel.application.outbox import OutboxDispatcher
from app.kernel.errors import DependencyUnavailableError
from app.kernel.events import SLOW_PLACES, Delivered, DomainEvent, EventHandlers, PutOffError
from app.kernel.http.request_scope import _Pass
from app.kernel.infrastructure import db as db_module
from app.kernel.infrastructure.db import WORKER_ROLE
from app.kernel.infrastructure.observability import JsonFormatter
from app.kernel.jobs import Job
from app.kernel.request_context import request_id_var, run_unattributed
from tests.conftest import Harness, superuser_query
from tests.outbox_harness import (
    HANG_SECONDS,
    WAIT_SECONDS,
    Hang,
    Stopwatch,
    middleware_for,
    one_request,
    rows,
    seeded_event,
    server,
    stopwatch_for_the_pass,
)
from tests.waiter_places import Crowd
from tests.waiting import wait_until

pytestmark = pytest.mark.db

# How long an event has been due, in seconds, before a pass takes it for one that its request left: the pass after a
# response waits as long as the connect timeout.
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


@pytest.fixture
def stopwatch(monkeypatch: pytest.MonkeyPatch) -> Stopwatch:
    return stopwatch_for_the_pass(monkeypatch)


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
    return seeded_event(harness, event.event_type, due=due, tried=tried)


def left_by_another(harness: Harness, event: type[Quick] | type[Slow], *, minutes: int = 1) -> UUID:
    return seeded(harness, event, due=-timedelta(minutes=minutes))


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


def deferred(caplog: pytest.LogCaptureFixture) -> list[tuple[bool, int]]:
    """Of each part that found no place: whether it was the slow one, and how many events it had."""
    return [
        (r.__dict__["slow"], r.__dict__["events"])
        for r in list(caplog.records)
        if r.getMessage() == "after_response_dispatch_deferred"
    ]


def messages(caplog: pytest.LogCaptureFixture, message: str) -> list[logging.LogRecord]:
    return [r for r in list(caplog.records) if r.getMessage() == message]


def logged_now() -> dict[str, Any]:
    """A log line as it would be written here and now, with the IDs of whoever it is written for."""
    return json.loads(JsonFormatter().format(logging.LogRecord("t", logging.INFO, "", 0, "x", None, None)))


@contextmanager
def as_request(request_id: str) -> Iterator[None]:
    token = request_id_var.set(request_id)
    try:
        yield
    finally:
        request_id_var.reset(token)


def busy_slow_places(harness: Harness, app: Any, hang: Hang, count: int) -> list[Any]:
    """``count`` other requests whose slow events hang, each on a slow place of its own, until ``hang`` lets go."""
    events = [seeded(harness, Slow) for _ in range(count)]
    waiting = [app.request((event_id, Slow)) for event_id in events]
    hang.await_entered(count)
    return waiting


@contextmanager
def computing_beside(count: int) -> Iterator[None]:
    """``count`` threads that do nothing but compute until the block ends, so that the others are often interrupted."""
    stop = threading.Event()

    def compute() -> None:
        while not stop.is_set():
            sum(range(5_000))

    threads = [threading.Thread(target=compute, daemon=True) for _ in range(count)]
    for thread in threads:
        thread.start()
    try:
        yield
    finally:
        stop.set()
        for thread in threads:
            thread.join(WAIT_SECONDS)


def noting_each_look_at_what_was_left(outbox: OutboxDispatcher, monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    """A list that gets a line each time ``outbox`` looks at what others left: True for the slow kind. Each run of
    the second part ends with such a look."""
    looks: list[bool] = []
    dispatch_left = outbox.dispatch_left

    def noting(**kwargs: Any) -> Any:
        report = dispatch_left(**kwargs)
        looks.append(kwargs.get("slow", False))
        return report

    monkeypatch.setattr(outbox, "dispatch_left", noting)
    return looks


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


def test_a_request_takes_what_others_left_that_is_slow_and_quick_events_only_with_its_own(
    harness: Harness,
) -> None:
    """The first part runs only for a request with events that are not slow, so only such a request takes what others
    left of that kind. What they left that is slow is looked for by every request that records an event."""
    outbox = dispatcher(harness)
    with server(harness, outbox) as app:
        left_quick, left_slow = left_by_another(harness, Quick), left_by_another(harness, Slow)
        app.request((seeded(harness, Quick), Quick)).result(WAIT_SECONDS)
        assert (rows(harness)[left_quick], rows(harness)[left_slow]) == (DONE, DONE)

        left_quick, left_slow = left_by_another(harness, Quick), left_by_another(harness, Slow)
        app.request((seeded(harness, Slow), Slow)).result(WAIT_SECONDS)
        assert (rows(harness)[left_quick], rows(harness)[left_slow]) == (UNTOUCHED, DONE)


def test_an_event_put_off_for_a_moment_is_taken_by_a_later_request_with_a_quick_event_only(harness: Harness) -> None:
    """Its own request is over by then, and without this it would wait for a request with slow work or for the job."""
    calls: list[UUID] = []

    def slow(event: Delivered[Slow]) -> None:
        calls.append(event.id)
        if len(calls) == 1:
            raise PutOffError("no place", until=harness.clock.now() + timedelta(seconds=10))

    own = seeded(harness, Slow)
    with server(harness, dispatcher(harness, slow=slow)) as app:
        app.request((own, Slow)).result(WAIT_SECONDS)
        assert rows(harness)[own] == UNTOUCHED
        harness.clock.advance(seconds=10 + LEFT_AFTER + 1)
        app.request((seeded(harness, Quick), Quick)).result(WAIT_SECONDS)
    assert (calls, rows(harness)[own]) == ([own, own], DONE)


def test_while_a_slow_run_goes_on_a_request_without_slow_work_looks_for_none(harness: Harness) -> None:
    """The run that goes on looks for what was left itself. A second look would wait for the one connection the slow
    events have, here held by a handler that works in the database."""
    working = Working(harness)
    outbox = dispatcher(harness, slow=working)
    with server(harness, outbox) as app:
        try:
            waiting = working.start_on(harness, app, 1)
            left, own = left_by_another(harness, Slow), seeded(harness, Quick)
            app.request((own, Quick)).result(WAIT_SECONDS)
            assert (rows(harness)[own], rows(harness)[left]) == (DONE, UNTOUCHED)
        finally:
            working.let_go()
        for request in waiting:
            request.result(WAIT_SECONDS)
    assert rows(harness)[left] == DONE


def test_an_app_without_slow_handlers_looks_for_no_slow_events(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    handlers = EventHandlers()
    handlers.subscribe(Quick, "test.quick", lambda event: None)
    outbox = OutboxDispatcher(harness.container.kernel.store, handlers, harness.clock, max_attempts=3, lease_seconds=60)
    looks = noting_each_look_at_what_was_left(outbox, monkeypatch)
    one_request(harness, outbox, [(seeded(harness, Quick), Quick)])
    assert looks == [False]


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


def test_the_second_part_waits_for_the_requests_own_events(harness: Harness) -> None:
    """Their handlers may record slow ones, which then start with the request's own."""
    slow_started = threading.Event()
    early: list[bool] = []

    def quick(event: Delivered[Quick]) -> None:
        early.append(slow_started.wait(0.5))

    outbox = dispatcher(harness, quick=quick, slow=lambda event: slow_started.set())
    one_request(harness, outbox, [(seeded(harness, Quick), Quick), (seeded(harness, Slow), Slow)])
    assert early == [False]
    assert slow_started.is_set()


# -- What the first part hands over --------------------------------------------------------------------------------


def test_a_slow_event_that_a_left_one_leads_to_starts_while_the_first_part_goes_on(harness: Harness) -> None:
    """Not after the backlog of what others left: the handler of the next left event waits for it here."""
    slow_started = threading.Event()
    in_time: list[bool] = []
    older, newer = left_by_another(harness, Quick, minutes=2), left_by_another(harness, Quick)

    def quick(event: Delivered[Quick]) -> None:
        if event.id == older:
            record(harness, Slow(step=1))
        if event.id == newer:
            in_time.append(slow_started.wait(WAIT_SECONDS))

    outbox = dispatcher(harness, quick=quick, slow=lambda event: slow_started.set())
    with server(harness, outbox) as app:
        app.request((seeded(harness, Quick), Quick)).result(2 * WAIT_SECONDS)
    assert in_time == [True], "the slow event waited for what others left"
    assert statuses(harness, Slow) == [DONE]


def test_a_handed_over_event_starts_on_a_free_place_while_another_of_the_pass_runs(harness: Harness) -> None:
    hang, second_started = Hang(), threading.Event()
    own = seeded(harness, Quick)
    left_by_another(harness, Quick)

    def quick(event: Delivered[Quick]) -> None:
        record(harness, Slow(step=1 if event.id == own else 2))

    def slow(event: Delivered[Slow]) -> None:
        if event.event.step == 1:
            hang(event)
        else:
            second_started.set()

    with server(harness, dispatcher(harness, quick=quick, slow=slow), hang) as app:
        request = app.request((own, Quick))
        hang.await_entered(1)
        assert second_started.wait(WAIT_SECONDS), "a slow place is free, and the second event waited"
        hang.release.set()
        request.result(WAIT_SECONDS)
    assert statuses(harness, Slow) == [DONE, DONE]


def test_with_no_free_place_what_is_handed_over_goes_before_what_others_left(harness: Harness) -> None:
    """Three places are another's. The pass's one is at what others left when a slow event is handed over: that one is
    next, not after the rest of that backlog."""
    others, first_left = Hang(), Hang()
    order: list[str] = []
    names: dict[UUID, str] = {}
    handed = threading.Event()

    def quick(event: Delivered[Quick]) -> None:
        if names.get(event.id) == "left quick":
            first_left.await_entered(1)  # the second part is busy with the older left slow event
            record(harness, Slow(step=7))
        elif names.get(event.id) == "next left quick":
            handed.set()  # the pass has followed up on the event before this one

    def slow(event: Delivered[Slow]) -> None:
        if event.event.step == 7:
            order.append("handed over")
        elif event.id in names:
            order.append(names[event.id])
            if names[event.id] == "older left":
                first_left(event)
        else:
            others(event)

    outbox = dispatcher(harness, quick=quick, slow=slow)
    with server(harness, outbox, others, first_left) as app:
        waiting = busy_slow_places(harness, app, others, SLOW_PLACES - 1)
        names[left_by_another(harness, Slow, minutes=4)] = "older left"
        names[left_by_another(harness, Slow, minutes=3)] = "newer left"
        names[left_by_another(harness, Quick, minutes=2)] = "left quick"
        names[left_by_another(harness, Quick, minutes=1)] = "next left quick"
        own = seeded(harness, Slow)
        names[own] = "own"
        request = app.request((seeded(harness, Quick), Quick), (own, Slow))
        assert handed.wait(WAIT_SECONDS)
        first_left.release.set()
        request.result(WAIT_SECONDS)
        assert order == ["own", "older left", "handed over", "newer left"]
        others.release.set()
        for other in waiting:
            other.result(WAIT_SECONDS)


def test_one_quick_and_one_slow_event_start_one_run(harness: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    """The first part rings when it ends, which may be before the run has begun with its event. Many times over, with
    threads that compute beside, so that the run is often late."""
    outbox = dispatcher(harness)
    looks = noting_each_look_at_what_was_left(outbox, monkeypatch)
    with server(harness, outbox) as app, computing_beside(2):
        for request in range(1, 21):
            app.request((seeded(harness, Quick), Quick), (seeded(harness, Slow), Slow)).result(WAIT_SECONDS)
            assert looks.count(True) == request, "a second run for one event"


def test_the_first_part_ending_before_a_run_has_begun_starts_no_second_run(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    first_part_over, second_run = threading.Event(), threading.Event()
    outbox = dispatcher(harness)
    dispatch_left, dispatch_slow = outbox.dispatch_left, outbox.dispatch_slow
    looks: list[bool] = []
    begun = threading.Lock()

    def noting(**kwargs: Any) -> Any:
        report = dispatch_left(**kwargs)
        looks.append(kwargs.get("slow", False))
        if not kwargs.get("slow"):
            first_part_over.set()
        return report

    def late(ids: deque[UUID], **kwargs: Any) -> Any:
        if begun.acquire(blocking=False):  # the first run, before it does anything
            assert first_part_over.wait(WAIT_SECONDS)
            second_run.wait(0.5)  # what the bell would start shows within this
        else:
            second_run.set()
        return dispatch_slow(ids, **kwargs)

    monkeypatch.setattr(outbox, "dispatch_left", noting)
    monkeypatch.setattr(outbox, "dispatch_slow", late)
    one_request(harness, outbox, [(seeded(harness, Quick), Quick), (seeded(harness, Slow), Slow)])
    assert looks.count(True) == 1


def test_one_request_leaves_a_slow_place_free_whatever_was_left_behind(harness: Harness) -> None:
    """Six events that others left each lead to a delivery that hangs: the pass that takes them up holds three places,
    and another request's slow event starts at once."""
    hang = Hang()
    left = [left_by_another(harness, Quick) for _ in range(6)]
    handled: list[UUID] = []

    def quick(event: Delivered[Quick]) -> None:
        if event.id in left:
            record(harness, Slow(step=1))

    def slow(event: Delivered[Slow]) -> None:
        if event.event.step == 1:
            hang(event)
        else:
            handled.append(event.id)

    with server(harness, dispatcher(harness, quick=quick, slow=slow), hang) as app:
        first = app.request((seeded(harness, Quick), Quick))
        hang.await_entered(SLOW_PLACES - 1)
        assert not hang.entered.acquire(timeout=0.5), "one request holds every slow place"
        own = seeded(harness, Slow)
        app.request((own, Slow)).result(WAIT_SECONDS)
        assert handled == [own]
        hang.release.set()
        first.result(WAIT_SECONDS)
    assert statuses(harness, Slow) == [DONE] * 7


def test_a_place_that_another_request_gives_back_goes_to_an_event_that_waits(harness: Harness) -> None:
    """Two other requests hold places, so a request with two slow events gets one run for them. Once the others end,
    three places are free: the second event does not wait for the first, which still hangs."""
    others, first, second = Hang(), Hang(), Hang()
    own = [seeded(harness, Slow) for _ in range(2)]
    of_its_own = {own[0]: first, own[1]: second}

    def slow(event: Delivered[Slow]) -> None:
        of_its_own.get(event.id, others)(event)

    with server(harness, dispatcher(harness, slow=slow), others, first, second) as app:
        waiting = busy_slow_places(harness, app, others, SLOW_PLACES - 2)
        request = app.request(*((event_id, Slow) for event_id in own))
        first.await_entered(1)
        assert not second.entered.acquire(timeout=0.5), "a further run takes the last free place"
        others.release.set()
        for other in waiting:
            other.result(WAIT_SECONDS)
        second.await_entered(1)
        first.release.set()
        second.release.set()
        request.result(WAIT_SECONDS)
    assert statuses(harness, Slow) == [DONE] * SLOW_PLACES


def test_of_the_passes_that_wait_one_takes_the_place_given_back(harness: Harness) -> None:
    """Two requests with two slow events each get one run each, beside two other requests. A place that one of those
    gives back stays free, as a further run leaves one. When the second is given back, one of the two that wait starts
    its event, not both: that would leave no place for another request."""
    one, another, first, waiting_events = Hang(), Hang(), Hang(), Hang()
    passes = [[seeded(harness, Slow) for _ in range(2)] for _ in range(2)]
    of_its_own = {**{own[0]: first for own in passes}, **{own[1]: waiting_events for own in passes}}
    other_events = [seeded(harness, Slow) for _ in range(2)]
    of_its_own |= {other_events[0]: one, other_events[1]: another}

    def slow(event: Delivered[Slow]) -> None:
        of_its_own[event.id](event)

    with server(harness, dispatcher(harness, slow=slow), one, another, first, waiting_events) as app:
        others = []
        for event_id, hang in zip(other_events, (one, another), strict=True):
            others.append(app.request((event_id, Slow)))
            hang.await_entered(1)
        requests = []
        for own in passes:
            requests.append(app.request(*((event_id, Slow) for event_id in own)))
            first.await_entered(1)

        one.release.set()
        others[0].result(WAIT_SECONDS)
        assert not waiting_events.entered.acquire(timeout=0.5), "a further run takes the last free place"
        another.release.set()
        others[1].result(WAIT_SECONDS)
        waiting_events.await_entered(1)
        assert not waiting_events.entered.acquire(timeout=0.5), "two passes took one place"

        first.release.set()
        waiting_events.release.set()
        for request in requests:
            request.result(WAIT_SECONDS)
        second_part = app._middleware._second
        assert app._portal.call(lambda: len(second_part._waiting_for_this_loop())) == 0, "a pass that ended is rung"
    assert statuses(harness, Slow) == [DONE] * 6


def test_a_place_taken_for_an_event_that_is_gone_is_given_back(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The pass takes a place before the event, and a run that is going can take the event in between. Four other
    requests then find four places."""
    take_slow, gone = _Pass.take_slow, []

    def gone_once(work: _Pass) -> Any:
        if not gone:
            gone.append(True)
            return None  # as when a run that is going has just taken the last
        return take_slow(work)

    monkeypatch.setattr(_Pass, "take_slow", gone_once)
    hang, own = Hang(), seeded(harness, Slow)

    def slow(event: Delivered[Slow]) -> None:
        if event.id != own:
            hang(event)

    with server(harness, dispatcher(harness, slow=slow), hang) as app:
        app.request((own, Slow)).result(WAIT_SECONDS)
        waiting = busy_slow_places(harness, app, hang, SLOW_PLACES)
        hang.release.set()
        for other in waiting:
            other.result(WAIT_SECONDS)
    assert statuses(harness, Slow) == [DONE] * (SLOW_PLACES + 1)


def test_the_event_of_a_run_that_found_no_place_is_the_next_runs_first(
    make_harness: Callable[..., Harness], caplog: pytest.LogCaptureFixture
) -> None:
    h = make_harness({"database_connect_timeout_seconds": 2})
    rest, one, first_part = Hang(), Hang(), Hang()
    theirs, lone = [seeded(h, Slow) for _ in range(SLOW_PLACES - 1)], seeded(h, Slow)
    left = left_by_another(h, Quick)
    first, second = seeded(h, Slow), seeded(h, Slow)
    handled: list[UUID | str] = []

    def quick(event: Delivered[Quick]) -> None:
        if event.id == left:
            first_part(event)
            record(h, Slow(step=1))

    def slow(event: Delivered[Slow]) -> None:
        if event.id == lone:
            one(event)
        elif event.id in theirs:
            rest(event)
        else:
            handled.append("handed over" if event.event.step else event.id)

    outbox = dispatcher(h, quick=quick, slow=slow)
    with caplog.at_level(logging.WARNING), server(h, outbox, rest, one, first_part) as app:
        waiting = [app.request((event_id, Slow)) for event_id in theirs]
        rest.await_entered(len(theirs))
        last = app.request((lone, Slow))
        one.await_entered(1)
        request = app.request((seeded(h, Quick), Quick), (first, Slow), (second, Slow))
        wait_until(lambda: deferred(caplog) == [(True, 2)], "the run did not give up its wait")
        one.release.set()
        last.result(WAIT_SECONDS)
        first_part.release.set()
        request.result(WAIT_SECONDS)
        assert handled == [first, second, "handed over"]
        rest.release.set()
        for other in waiting:
            other.result(WAIT_SECONDS)


def test_the_runs_of_a_pass_that_fail_together_log_one_line(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The database is gone for the second part while the first hands over three times: each hand-over gets a run, and
    they all fail."""
    handed_over = threading.Event()
    runs: list[int] = []

    left = [left_by_another(harness, Quick) for _ in range(3)]

    def quick(event: Delivered[Quick]) -> None:
        if event.id in left:
            record(harness, Slow(step=1))

    outbox = dispatcher(harness, quick=quick)
    dispatch_left = outbox.dispatch_left

    def noting_the_end_of_the_first_part(**kwargs: Any) -> Any:
        report = dispatch_left(**kwargs)
        handed_over.set()
        return report

    def fail(*args: Any, **kwargs: Any) -> None:
        runs.append(1)
        assert handed_over.wait(WAIT_SECONDS)
        wait_until(lambda: len(runs) >= 2, "no second run started", WAIT_SECONDS)
        raise RuntimeError("the database went away")

    monkeypatch.setattr(outbox, "dispatch_left", noting_the_end_of_the_first_part)
    monkeypatch.setattr(outbox, "dispatch_slow", fail)
    with caplog.at_level(logging.ERROR):
        one_request(harness, outbox, [(seeded(harness, Quick), Quick), (seeded(harness, Slow), Slow)])
    assert len(runs) >= 2, "only one run failed, so the case is not tried"
    assert len(messages(caplog, "after_response_dispatch_failed")) == 1
    assert statuses(harness, Slow) == [UNTOUCHED] * 4


def test_a_hand_over_does_not_wait_for_a_loop_that_has_stopped(harness: Harness) -> None:
    """A server stopped by force leaves its loop stopped and not closed: a call that waits for the loop never returns,
    and the process does not end."""
    running, stopped, went_on = threading.Event(), threading.Event(), threading.Event()
    left = left_by_another(harness, Quick)

    def quick(event: Delivered[Quick]) -> None:
        if event.id == left:
            went_on.set()  # the thread is past its hand-over
        else:
            running.set()
            assert stopped.wait(WAIT_SECONDS)
            record(harness, Slow(step=1))

    middleware = middleware_for(harness, dispatcher(harness, quick=quick))
    records = [(seeded(harness, Quick), Quick.event_type)]
    loop = asyncio.new_event_loop()
    request = loop.create_task(middleware({"type": "http", "records": records}, None, None))
    serving = threading.Thread(target=loop.run_forever)
    serving.start()
    try:
        assert running.wait(WAIT_SECONDS)
        loop.call_soon_threadsafe(loop.stop)
        serving.join(WAIT_SECONDS)
        assert not serving.is_alive()
        stopped.set()
        assert went_on.wait(WAIT_SECONDS), "the thread waits for a loop that does not run"
    finally:
        stopped.set()
        serving.join(WAIT_SECONDS)
        loop.run_until_complete(request)  # lets go of a thread that does wait, and ends the pass
        loop.close()
    assert statuses(harness, Slow) == [DONE]


def test_a_hand_over_as_a_run_of_the_second_part_ends_is_not_lost(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It comes after the run's last look, with no other place free and the first part still busy afterwards: the end
    of the run has to be noticed."""
    others, first_part = Hang(), Hang()
    ending, handed = threading.Event(), threading.Event()
    handled: list[int] = []
    names: dict[UUID, str] = {}

    def quick(event: Delivered[Quick]) -> None:
        if names.get(event.id) == "left":
            assert ending.wait(WAIT_SECONDS)
            record(harness, Slow(step=7))
        elif names.get(event.id) == "next left":
            handed.set()
            first_part(event)

    def slow(event: Delivered[Slow]) -> None:
        if event.event.step == 7:
            handled.append(7)
        elif event.id != own:
            others(event)

    outbox = dispatcher(harness, quick=quick, slow=slow)
    dispatch_left = outbox.dispatch_left

    def held_at_the_end(**kwargs: Any) -> Any:
        report = dispatch_left(**kwargs)
        if kwargs.get("slow") and not report.claimed and not ending.is_set():
            ending.set()
            assert handed.wait(WAIT_SECONDS)
        return report

    monkeypatch.setattr(outbox, "dispatch_left", held_at_the_end)
    own = seeded(harness, Slow)
    with server(harness, outbox, others, first_part) as app:
        waiting = busy_slow_places(harness, app, others, SLOW_PLACES - 1)
        names[left_by_another(harness, Quick, minutes=2)] = "left"
        names[left_by_another(harness, Quick, minutes=1)] = "next left"
        request = app.request((seeded(harness, Quick), Quick), (own, Slow))
        wait_until(lambda: handled == [7], "the handed-over event waited for the first part to end")
        first_part.release.set()
        request.result(WAIT_SECONDS)
        others.release.set()
        for other in waiting:
            other.result(WAIT_SECONDS)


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


@pytest.mark.parametrize("failing", ["dispatch", "dispatch_slow"])
def test_a_part_that_fails_neither_raises_nor_stops_the_other(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, failing: str
) -> None:
    handled: list[str] = []
    outbox = dispatcher(harness, quick=lambda e: handled.append("quick"), slow=lambda e: handled.append("slow"))

    def fail(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("the database went away")

    monkeypatch.setattr(outbox, failing, fail)
    with caplog.at_level(logging.ERROR):
        one_request(harness, outbox, [(seeded(harness, Quick), Quick), (seeded(harness, Slow), Slow)])
    assert handled == (["slow"] if failing == "dispatch" else ["quick"])
    [line] = messages(caplog, "after_response_dispatch_failed")
    assert (line.__dict__["slow"], line.__dict__["events"]) == (failing == "dispatch_slow", 1)


def test_a_second_part_that_failed_is_not_run_again_by_the_same_pass(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Not for what still waits, nor for what is handed over afterwards: one line, and the events are left."""
    runs: list[int] = []

    def quick(event: Delivered[Quick]) -> None:
        if event.id == left_id:
            wait_until(lambda: bool(messages(caplog, "after_response_dispatch_failed")), "no failure was logged")
            record(harness, Slow(step=1))

    left_id = left_by_another(harness, Quick)
    outbox = dispatcher(harness, quick=quick)

    def fail(*args: Any, **kwargs: Any) -> None:
        runs.append(1)
        raise RuntimeError("the database went away")

    monkeypatch.setattr(outbox, "dispatch_slow", fail)
    with caplog.at_level(logging.ERROR):
        one_request(harness, outbox, [(seeded(harness, Quick), Quick), (seeded(harness, Slow), Slow)])
    assert (len(runs), len(messages(caplog, "after_response_dispatch_failed"))) == (1, 1)
    assert statuses(harness, Slow) == [UNTOUCHED, UNTOUCHED]


@pytest.mark.parametrize("failing", ["dispatch_slow", "_claim_in_time"])
def test_the_event_of_a_run_that_failed_before_it_claimed_it_goes_to_a_run_that_goes_on(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, failing: str
) -> None:
    """The second run's first transaction fails, or its claim does, as with a connection that the server closed."""
    first, failed = Hang(), threading.Event()
    own = [seeded(harness, Slow) for _ in range(2)]

    def slow(event: Delivered[Slow]) -> None:
        if event.id == own[0]:
            first(event)

    outbox = dispatcher(harness, slow=slow)
    method = getattr(outbox, failing)

    def failing_once(*args: Any, **kwargs: Any) -> Any:
        ids = list(args[0] if failing == "dispatch_slow" else args[1])
        if ids == [own[1]] and not failed.is_set():
            failed.set()
            raise RuntimeError("the server closed the connection")
        return method(*args, **kwargs)

    monkeypatch.setattr(outbox, failing, failing_once)
    with caplog.at_level(logging.ERROR), server(harness, outbox, first) as app:
        request = app.request(*((event_id, Slow) for event_id in own))
        first.await_entered(1)
        wait_until(lambda: messages(caplog, "after_response_dispatch_failed"), "the second run did not fail")
        first.release.set()
        request.result(WAIT_SECONDS)
    assert len(messages(caplog, "after_response_dispatch_failed")) == 1
    assert statuses(harness, Slow) == [DONE, DONE]


def test_an_event_whose_claim_keeps_failing_is_tried_once_by_each_run_that_goes_on(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The event goes back to its queue, and the pass starts no run after a failed one, so it cannot go round and
    round. The loop gets a turn while the event goes back, which is when a run could start for it."""
    first = Hang()
    own = [seeded(harness, Slow) for _ in range(2)]
    outbox = dispatcher(harness, slow=lambda event: first(event))
    claim, put_back, claims = outbox._claim_in_time, _Pass.put_back, []

    def failing(deadline: float, ids: Any, **kwargs: Any) -> Any:
        if ids == [own[1]]:
            claims.append(1)
            raise RuntimeError("the server closed the connection")
        return claim(deadline, ids, **kwargs)

    def then_the_loop(work: _Pass, taken: Any) -> None:
        put_back(work, taken)
        work._ring()
        for _ in range(2):  # the second turn comes after what the ring woke
            anyio.from_thread.run_sync(lambda: None)

    monkeypatch.setattr(outbox, "_claim_in_time", failing)
    monkeypatch.setattr(_Pass, "put_back", then_the_loop)
    with caplog.at_level(logging.ERROR), server(harness, outbox, first) as app:
        request = app.request(*((event_id, Slow) for event_id in own))
        first.await_entered(1)
        wait_until(lambda: messages(caplog, "after_response_dispatch_failed"), "the second run did not fail")
        first.release.set()
        request.result(WAIT_SECONDS)
    assert len(claims) == 2, "the run that failed and the one that went on"
    assert len(messages(caplog, "after_response_dispatch_failed")) == 1
    assert rows(harness)[own[1]] == UNTOUCHED


def test_a_request_cancelled_while_its_first_part_works_ends_the_waiting(harness: Harness) -> None:
    """As when the server shuts down: the pass stops waiting for hand-overs, and every place is free again."""
    left = Hang()
    left_id = left_by_another(harness, Quick)
    handled: list[UUID] = []

    def quick(event: Delivered[Quick]) -> None:
        if event.id == left_id:
            left(event)

    outbox = dispatcher(harness, quick=quick, slow=lambda event: handled.append(event.id))
    middleware = middleware_for(harness, outbox)

    async def scenario() -> None:
        first, scope = anyio.Event(), anyio.CancelScope()

        async def cancelled_request() -> None:
            with scope:
                await middleware({"type": "http", "records": [(seeded(harness, Quick), Quick.event_type)]}, None, None)
            first.set()

        with anyio.fail_after(WAIT_SECONDS):
            async with anyio.create_task_group() as requests:
                requests.start_soon(cancelled_request)
                await anyio.to_thread.run_sync(left.await_entered, 1)
                scope.cancel()
                left.release.set()
                await first.wait()
            own = [(seeded(harness, Quick), Quick.event_type), (seeded(harness, Slow), Slow.event_type)]
            await middleware({"type": "http", "records": own}, None, None)
        assert handled == [own[1][0]]
        assert [rows(harness)[event_id] for event_id, _ in own] == [DONE, DONE]

    anyio.run(scenario)


# -- The worker connections ----------------------------------------------------------------------------------------


class Working:
    """A slow handler that works in the database: each call enters, waits for ``begin``, then holds a transaction
    until ``finish``."""

    def __init__(self, harness: Harness) -> None:
        self._store = harness.container.kernel.store
        self.entered, self.inside = threading.Semaphore(0), threading.Semaphore(0)
        self.begin, self.finish = threading.Event(), threading.Event()

    def __call__(self, event: Delivered[Any]) -> None:
        self.entered.release()
        self.begin.wait(HANG_SECONDS)
        with self._store.as_system():
            self.inside.release()
            self.finish.wait(HANG_SECONDS)

    def start_on(self, harness: Harness, app: Any, count: int) -> list[Any]:
        """``count`` requests with one slow event each, all in their handlers before any opens its transaction."""
        waiting = [app.request((seeded(harness, Slow), Slow)) for _ in range(count)]
        for _ in range(count):
            assert self.entered.acquire(timeout=WAIT_SECONDS)
        self.begin.set()
        assert self.inside.acquire(timeout=WAIT_SECONDS)
        return waiting

    def let_go(self) -> None:
        self.begin.set()
        self.finish.set()


def test_slow_handlers_that_work_in_the_database_hold_one_connection_fewer_still(harness: Harness) -> None:
    """Of the pool's three, one at most is a slow thread's: one is left to the events that are not slow, and one to
    readiness and rate limits."""
    working = Working(harness)
    quick: list[UUID] = []
    outbox = dispatcher(harness, quick=lambda event: quick.append(event.id), slow=working)
    with server(harness, outbox) as app:
        try:
            waiting = working.start_on(harness, app, SLOW_PLACES)
            assert not working.inside.acquire(timeout=0.5), "a second slow handler holds a connection"
            own = seeded(harness, Quick)
            app.request((own, Quick)).result(WAIT_SECONDS)
            assert (quick, rows(harness)[own]) == ([own], DONE)
            assert harness.client.get("/api/v1/ready").status_code == 200
        finally:
            working.let_go()
        for request in waiting:
            request.result(WAIT_SECONDS)
    assert statuses(harness, Slow) == [DONE] * SLOW_PLACES


def test_the_outcome_of_a_quick_handler_is_recorded_while_slow_handlers_work_in_the_database(
    harness: Harness,
) -> None:
    """It was running when they began. Its outcome finds a connection, so it does not run again."""
    working = Working(harness)
    running, finish = threading.Event(), threading.Event()
    ran: list[int] = []

    def quick(event: Delivered[Quick]) -> None:
        ran.append(event.attempts)
        running.set()
        finish.wait(HANG_SECONDS)

    own = seeded(harness, Quick)
    with server(harness, dispatcher(harness, quick=quick, slow=working)) as app:
        try:
            request = app.request((own, Quick))
            assert running.wait(WAIT_SECONDS)
            waiting = working.start_on(harness, app, 2)
            working.inside.acquire(timeout=1)  # a second one would hold the last place of the pass
            finish.set()
            request.result(WAIT_SECONDS)
            assert rows(harness)[own] == DONE
        finally:
            finish.set()
            working.let_go()
        for other in waiting:
            other.result(WAIT_SECONDS)
    assert ran == [1]


def test_with_a_pool_of_two_a_quick_event_waits_for_a_slow_transaction_and_loses_nothing(
    make_harness: Callable[..., Harness], caplog: pytest.LogCaptureFixture
) -> None:
    """There is one connection for the pass, so the outcome waits, longer than the connect timeout, and is then
    recorded."""
    h = make_harness({"database_worker_pool_max_size": 2, "database_connect_timeout_seconds": 1})
    working = Working(h)
    running, finish = threading.Event(), threading.Event()
    ran: list[int] = []

    def quick(event: Delivered[Quick]) -> None:
        ran.append(event.attempts)
        running.set()
        finish.wait(HANG_SECONDS)

    own = seeded(h, Quick)
    with caplog.at_level(logging.WARNING), server(h, dispatcher(h, quick=quick, slow=working)) as app:
        try:
            request = app.request((own, Quick))
            assert running.wait(WAIT_SECONDS)
            waiting = working.start_on(h, app, 1)
            finish.set()
            with pytest.raises(TimeoutError):
                request.result(2)  # still waiting for the connection
        finally:
            finish.set()
            working.let_go()
        request.result(WAIT_SECONDS)
        for other in waiting:
            other.result(WAIT_SECONDS)
    assert (ran, rows(h)[own]) == ([1], DONE)
    assert [r.getMessage() for r in caplog.records if r.name.startswith("app.")] == []


def test_the_outcome_of_a_handler_is_recorded_while_requests_take_every_waiter_place(harness: Harness) -> None:
    """The places are what the request threads leave over, and a thread of the pass is none of those: it waits, so the
    handler that has run does not run again."""
    running, finish = threading.Event(), threading.Event()
    ran: list[int] = []

    def quick(event: Delivered[Quick]) -> None:
        ran.append(event.attempts)
        running.set()
        finish.wait(HANG_SECONDS)

    own = seeded(harness, Quick)
    with server(harness, dispatcher(harness, quick=quick)) as app:
        try:
            request = app.request((own, Quick))
            assert running.wait(WAIT_SECONDS)
            with Crowd(harness.container.kernel.database):
                finish.set()
                with pytest.raises(TimeoutError):
                    request.result(1)  # waiting for the connection
            request.result(WAIT_SECONDS)
        finally:
            finish.set()
    assert (ran, rows(harness)[own]) == ([1], DONE)


@pytest.mark.parametrize("event", [Quick, Slow])
def test_the_outcome_of_a_handler_is_recorded_after_every_connection_was_held_longer_than_the_connect_timeout(
    make_harness: Callable[..., Harness], event: type[Quick] | type[Slow]
) -> None:
    h = make_harness({"database_connect_timeout_seconds": 1})
    running, finish = threading.Event(), threading.Event()
    ran: list[int] = []

    def handler(delivered: Delivered[Any]) -> None:
        ran.append(delivered.attempts)
        running.set()
        finish.wait(HANG_SECONDS)

    own = seeded(h, event)
    database = h.container.kernel.database
    with server(h, dispatcher(h, quick=handler, slow=handler)) as app:
        pool = database._pool(WORKER_ROLE)
        held: list[Any] = []
        try:
            request = app.request((own, event))
            assert running.wait(WAIT_SECONDS)
            # A connection that is slow to open has longer than the connect timeout.
            held = [pool.getconn(timeout=WAIT_SECONDS) for _ in range(pool.max_size)]
            finish.set()
            with pytest.raises(TimeoutError):
                request.result(2)  # longer than the connect timeout, and still waiting
        finally:
            finish.set()
            for conn in held:
                pool.putconn(conn)
        request.result(WAIT_SECONDS)
    assert (ran, rows(h)[own]) == ([1], DONE)


def test_the_spared_connection_is_counted_per_thread_and_in_work_run_unattributed(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """With a pool of three there are two places for the threads of the pass, and one of them at most for the slow
    ones. A transaction inside another takes no second place, so a thread never waits for itself. A thread past a limit
    waits and then fails, with a line of its own, also for work run for nobody in particular. An unmarked thread is not
    counted at all."""
    database, store = harness.container.kernel.database, harness.container.kernel.store
    holding, release = threading.Semaphore(0), threading.Event()

    def open_one() -> None:
        with store.as_system() as t:
            t.repo.ping()

    def assert_refused(work: Callable[[], None]) -> None:
        """With a short wait, which is for this alone: what must succeed keeps the real one, because a busy machine can
        take longer than half a second to open a connection."""
        with monkeypatch.context() as patched:
            patched.setattr(db_module, "PASS_CONNECTION_WAIT_SECONDS", 0.5)
            with pytest.raises(DependencyUnavailableError):
                work()

    def hold(slow: bool) -> None:
        with database.keeping_a_worker_connection_free(slow=slow), store.as_system():
            holding.release()
            release.wait(HANG_SECONDS)

    with database.keeping_a_worker_connection_free(slow=True), store.as_system():
        open_one()  # inside another: no second place

    holders = [threading.Thread(target=hold, args=(slow,)) for slow in (True, False)]
    try:
        with caplog.at_level(logging.WARNING):
            holders[0].start()
            assert holding.acquire(timeout=WAIT_SECONDS)
            open_one()  # not after-response work
            with database.keeping_a_worker_connection_free(slow=True):
                assert_refused(open_one)
                assert_refused(lambda: run_unattributed(open_one))
            with database.keeping_a_worker_connection_free():
                open_one()  # the second place is not the slow threads'
            holders[1].start()
            assert holding.acquire(timeout=WAIT_SECONDS)
            with database.keeping_a_worker_connection_free():
                assert_refused(open_one)
    finally:
        release.set()
        for holder in holders:
            if holder.ident is not None:
                holder.join(WAIT_SECONDS)
    with database.keeping_a_worker_connection_free(slow=True):
        open_one()  # the places were given back
    lines = messages(caplog, "database_pass_connections_exhausted")
    assert [(r.levelno, r.__dict__["slow"], r.__dict__["limit"]) for r in lines] == [
        (logging.WARNING, True, 1),
        (logging.WARNING, True, 1),
        (logging.WARNING, False, 2),
    ]


@pytest.mark.parametrize("slow", [True, False])
def test_a_thread_that_takes_one_place_after_another_does_not_keep_them_from_a_thread_that_waits(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, slow: bool
) -> None:
    """A run over a backlog opens one transaction after another. A place goes to whoever asked first, so another
    thread's transaction (another owner's slow event, or the outcome of one that is not slow) gets its turn: it does not
    wait out ``PASS_CONNECTION_WAIT_SECONDS`` and fail."""
    database, store = harness.container.kernel.database, harness.container.kernel.store
    monkeypatch.setattr(db_module, "PASS_CONNECTION_WAIT_SECONDS", 5.0)
    stop = threading.Event()
    going = threading.Semaphore(0)

    def backlog() -> None:
        with database.keeping_a_worker_connection_free(slow=slow):
            while not stop.is_set():
                with store.as_system() as t:
                    t.repo.ping()
                going.release()

    # One request has this many threads of a kind at once: the places are then taken whenever the other thread asks.
    hogs = [threading.Thread(target=backlog) for _ in range(SLOW_PLACES - 1 if slow else 2)]
    for hog in hogs:
        hog.start()
    try:
        for _ in hogs:
            assert going.acquire(timeout=WAIT_SECONDS)
        with database.keeping_a_worker_connection_free(slow=slow):
            for _ in range(5):
                with store.as_system() as t:
                    t.repo.ping()
    finally:
        stop.set()
        for hog in hogs:
            hog.join(WAIT_SECONDS)


class LateConnections:
    """The store as a dispatcher sees it when the connection of its ``late``-th transaction is a minute in coming."""

    def __init__(self, harness: Harness, stopwatch: Stopwatch, late: int) -> None:
        self._store, self._stopwatch, self._late, self._opened = harness.container.kernel.store, stopwatch, late, 0

    @contextmanager
    def as_system(self) -> Iterator[Any]:
        with self._store.as_system() as t:
            self._opened += 1
            if self._opened == self._late:
                self._stopwatch.now += 60
            yield t


@pytest.mark.parametrize(("step", "late"), [("dispatch_slow", 2), ("dispatch_left", 1)])
def test_nothing_starts_whose_connection_comes_after_the_deadline(
    harness: Harness, stopwatch: Stopwatch, step: str, late: int
) -> None:
    """A thread of the pass may wait long for a connection. What it was about to start is then left, untried."""
    started: list[UUID] = []
    handlers = EventHandlers()
    handlers.subscribe(Slow, "test.slow", lambda event: started.append(event.id), slow=True)
    outbox = OutboxDispatcher(
        LateConnections(harness, stopwatch, late),  # type: ignore[arg-type]
        handlers,
        harness.clock,
        max_attempts=3,
        lease_seconds=60,
    )
    event_id = left_by_another(harness, Slow)
    deadline = stopwatch.now + 60
    if step == "dispatch_slow":
        outbox.dispatch_slow(deque([event_id]), deadline=deadline)
    else:
        outbox.dispatch_left(slow=True, left_after=timedelta(seconds=LEFT_AFTER), deadline=deadline)
    assert (started, rows(harness)[event_id]) == ([], UNTOUCHED)


# -- The pass ------------------------------------------------------------------------------------------------------


def test_a_chain_goes_from_a_quick_event_over_a_slow_one_to_a_quick_one_in_one_pass(harness: Harness) -> None:
    """The text of a file is read by a slow handler and indexed by a quick one, say: no schedule stands between, and
    all of it runs under the ID of the request that began it."""
    seen: list[tuple[str, int, str | None]] = []

    def log(kind: str, step: int) -> None:
        seen.append((kind, step, logged_now().get("request_id")))

    def quick(event: Delivered[Quick]) -> None:
        log("quick", event.event.step)
        if event.event.step == 0:
            record(harness, Slow(step=1))

    def slow(event: Delivered[Slow]) -> None:
        log("slow", event.event.step)
        record(harness, Quick(step=2))

    with as_request("req-chain-1"):
        one_request(harness, dispatcher(harness, quick=quick, slow=slow), [(seeded(harness, Quick), Quick)])
    assert seen == [("quick", 0, "req-chain-1"), ("slow", 1, "req-chain-1"), ("quick", 2, "req-chain-1")]
    assert list(rows(harness).values()) == [DONE] * 3


def test_what_follows_from_a_slow_event_starts_before_the_requests_other_slow_events(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.kernel.http.request_scope.SLOW_PLACES", 1)  # one run, so that the order shows
    order: list[str] = []

    def slow(event: Delivered[Slow]) -> None:
        order.append("slow")
        if len(order) == 1:
            record(harness, Quick(step=1))

    own = [(seeded(harness, Slow, due=-timedelta(seconds=2)), Slow), (seeded(harness, Slow), Slow)]
    one_request(harness, dispatcher(harness, quick=lambda e: order.append("quick"), slow=slow), own)
    assert order == ["slow", "quick", "slow"]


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
    deadline, handed = time.monotonic() + 60, list[UUID]()
    outbox.dispatch([own_quick, own_slow], deadline=deadline, hand_over=handed.append)
    outbox.dispatch_left(left_after=timedelta(seconds=LEFT_AFTER), deadline=deadline, hand_over=handed.append)
    assert started == []
    assert len(handed) == 1
    assert (rows(harness)[own_slow], rows(harness)[left_slow]) == (UNTOUCHED, UNTOUCHED)
    assert statuses(harness, Slow) == [UNTOUCHED] * 3


def test_a_pass_takes_what_others_left_of_both_kinds_and_logs_it_under_nobody(harness: Harness) -> None:
    seen: dict[UUID, str | None] = {}

    def log(event: Delivered[Any]) -> None:
        seen[event.id] = logged_now().get("request_id")

    left_quick, left_slow = left_by_another(harness, Quick), left_by_another(harness, Slow)
    own_quick, own_slow = seeded(harness, Quick), seeded(harness, Slow)
    with as_request("req-own-1"):
        outbox = dispatcher(harness, quick=log, slow=log)
        one_request(harness, outbox, [(own_quick, Quick), (own_slow, Slow)])
    assert seen == {own_quick: "req-own-1", own_slow: "req-own-1", left_quick: None, left_slow: None}
    assert {rows(harness)[i] for i in (left_quick, left_slow, own_quick, own_slow)} == {DONE}


def test_a_slow_event_that_follows_from_another_requests_event_is_logged_under_nobody(harness: Harness) -> None:
    """Handed over by the first part or recorded in a chain of the second, it is as little the request's own as the
    event that led to it."""
    seen: list[tuple[int, str | None]] = []
    own = seeded(harness, Quick)
    left_quick = left_by_another(harness, Quick)

    def quick(event: Delivered[Quick]) -> None:
        if event.id == left_quick:
            record(harness, Slow(step=1))

    def slow(event: Delivered[Slow]) -> None:
        seen.append((event.event.step, logged_now().get("request_id")))
        if event.event.step == 1:
            record(harness, Slow(step=2))

    with as_request("req-own-1"):
        one_request(harness, dispatcher(harness, quick=quick, slow=slow), [(own, Quick)])
    assert seen == [(1, None), (2, None)]


@pytest.mark.parametrize("kind", [Quick, Slow])
def test_an_expired_lease_is_recorded_under_nobody_in_either_part(
    harness: Harness, kind: type[Quick] | type[Slow]
) -> None:
    """It is another request's event, whichever request happens to find it."""
    lines: list[dict[str, Any]] = []

    class Capture(logging.Handler):
        def emit(self, line: logging.LogRecord) -> None:
            if line.getMessage() == "outbox_lease_expired":
                lines.append(json.loads(JsonFormatter().format(line)))

    expired = seeded(harness, kind, tried=1)
    superuser_query(
        harness.database_url,
        "UPDATE app.outbox SET status = 'processing', locked_until = %s WHERE id = %s",
        (harness.clock.now() - timedelta(seconds=1), expired),
    )
    handler, source = Capture(), logging.getLogger("app.kernel.application.outbox")
    source.addHandler(handler)
    try:
        with as_request("req-own-1"):
            one_request(harness, dispatcher(harness), [(seeded(harness, kind), kind)])
    finally:
        source.removeHandler(handler)
    assert [(line["event_id"], line.get("request_id")) for line in lines] == [(str(expired), None)]


def test_a_request_with_five_slow_events_starts_none_once_the_budget_is_spent(
    harness: Harness, stopwatch: Stopwatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Unlike the events that are not slow, the request's own wait for no more than the deadline. Three start at once,
    one to a place; the two left are untried, so a later request or the job takes them. Nothing is logged: no schedule
    is behind."""
    together = threading.Barrier(SLOW_PLACES - 1)

    def slow(event: Delivered[Slow]) -> None:
        together.wait(WAIT_SECONDS)
        stopwatch.now += 60
        record(harness, Slow(step=1))  # nor is what it recorded started

    own = [(seeded(harness, Slow), Slow) for _ in range(5)]
    with caplog.at_level(logging.INFO):
        one_request(harness, dispatcher(harness, slow=slow), own)
    assert statuses(harness, Slow) == [UNTOUCHED] * 5 + [DONE] * 3
    assert [r.getMessage() for r in caplog.records if r.name.startswith("app.")] == []


def test_what_takes_the_whole_budget_in_the_first_part_leaves_the_requests_own_slow_events(
    harness: Harness, stopwatch: Stopwatch
) -> None:
    def quick(event: Delivered[Quick]) -> None:
        stopwatch.now += 60

    own_quick, own_slow = seeded(harness, Quick), seeded(harness, Slow)
    one_request(harness, dispatcher(harness, quick=quick), [(own_quick, Quick), (own_slow, Slow)])
    assert (rows(harness)[own_quick], rows(harness)[own_slow]) == (DONE, UNTOUCHED)


def test_after_a_jobs_response_a_hundred_slow_events_run_three_at_a_time_until_the_deadline(
    make_harness: Callable[..., Harness], stopwatch: Stopwatch, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A job records them, and its response takes no place of the first part for them: the second handles them on every
    slow place but one until the deadline, and leaves the rest to another request or the drain."""
    h = make_harness({"cron_secret": CRON_SECRET})
    kernel = h.container.kernel
    together = threading.Barrier(SLOW_PLACES - 1)

    def slow(event: Delivered[Slow]) -> None:
        together.wait(WAIT_SECONDS)  # a fourth at once would wait for two more, which never come
        stopwatch.now += 60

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
    assert statuses(h, Slow) == [UNTOUCHED] * 97 + [DONE] * 3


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
