"""What an operator reads from the outbox: which attempt failed and how slowly, which event died and in which
handlers, and whether a drain stopped because its time budget was spent (ARCH-15).

Handlers run on a stopwatch, not on the clock: a handler says how long it took, so a duration and a budget are
exact and nothing sleeps.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any
from uuid import uuid4

import pytest

from app.kernel.application import outbox as outbox_module
from app.kernel.application.outbox import OutboxDispatcher
from app.kernel.events import EventHandlers, StoredEvent
from app.kernel.tenancy import ContextKind, VerifiedIdentity
from app.modules.projects.domain import ProjectCreated
from tests.conftest import Harness, superuser_query

pytestmark = pytest.mark.db

LEASE_SECONDS = 60
BUDGET_SECONDS = 60


class WorkerDied(BaseException):
    """The process running the handlers died, or the platform stopped it."""


class Stopwatch:
    """Stands in for ``time`` in the outbox module: it moves only when a handler says that it took that long."""

    def __init__(self) -> None:
        self.now = 1_000.0

    def monotonic(self) -> float:
        return self.now

    def take(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def stopwatch(monkeypatch: pytest.MonkeyPatch) -> Stopwatch:
    watch = Stopwatch()
    monkeypatch.setattr(outbox_module, "time", watch)
    return watch


def record(harness: Harness, user: str) -> None:
    """Record one event outside any request, so nothing dispatches it."""
    ctx = harness.container.identity.resolver.personal(VerifiedIdentity(user))
    with harness.container.kernel.store.as_system() as t:
        t.record(ProjectCreated(project_id=uuid4(), user_id=ctx.user_id, org_id=None, context=ContextKind.PERSONAL))


def dispatcher(harness: Harness, handlers: EventHandlers, max_attempts: int = 3) -> OutboxDispatcher:
    return OutboxDispatcher(
        harness.container.kernel.store, handlers, harness.clock, max_attempts=max_attempts, lease_seconds=LEASE_SECONDS
    )


def subscribed(**named: Callable[[StoredEvent], None]) -> EventHandlers:
    """Handlers for the event the tests record, in the order given."""
    handlers = EventHandlers()
    for name, handler in named.items():
        handlers.subscribe(ProjectCreated, f"test.{name}", handler)
    return handlers


def failing(stopwatch: Stopwatch, seconds: float) -> Callable[[StoredEvent], None]:
    def handler(event: StoredEvent) -> None:
        stopwatch.take(seconds)
        raise RuntimeError("downstream down")

    return handler


def taking(stopwatch: Stopwatch, seconds: float) -> Callable[[StoredEvent], None]:
    def handler(event: StoredEvent) -> None:
        stopwatch.take(seconds)

    return handler


def lines(caplog: pytest.LogCaptureFixture, message: str) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.getMessage() == message]


def event_ids(harness: Harness) -> list[Any]:
    return [row[0] for row in superuser_query(harness.database_url, "SELECT id FROM app.outbox ORDER BY occurred_at")]


def test_a_failing_handlers_line_names_the_attempt_and_the_time_spent_in_that_handler(
    harness: Harness, stopwatch: Stopwatch, caplog: pytest.LogCaptureFixture
) -> None:
    """An operator can tell a first failure from a ninth, and a slow handler from a fast one: the duration is the
    handler's own, not the event's."""
    record(harness, "user_a")
    drain = dispatcher(harness, subscribed(fast=failing(stopwatch, 0.25), slow=failing(stopwatch, 1.5)))
    with caplog.at_level(logging.WARNING):
        drain.drain()
        harness.clock.advance(seconds=30)  # the first failure's backoff
        drain.drain()
    failed = lines(caplog, "outbox_handler_failed")
    assert [(r.handler, r.attempt, r.duration_ms) for r in failed] == [
        ("test.fast", 1, 250),
        ("test.slow", 1, 1500),
        ("test.fast", 2, 250),
        ("test.slow", 2, 1500),
    ]
    assert {(r.levelno, r.event_type) for r in failed} == {(logging.ERROR, "projects.created")}


def test_a_dead_events_line_names_its_type_and_the_handlers_that_failed(
    harness: Harness, stopwatch: Stopwatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Only the handlers that failed: the one that succeeded runs again on a retry but is not why the event died."""
    record(harness, "user_a")
    handlers = subscribed(first=failing(stopwatch, 0), fine=taking(stopwatch, 0), second=failing(stopwatch, 0))
    with caplog.at_level(logging.WARNING):
        report = dispatcher(harness, handlers, max_attempts=1).drain()
    assert report.dead == 1
    [dead] = lines(caplog, "outbox_event_dead")
    assert dead.levelno == logging.ERROR
    assert (dead.attempts, dead.event_type, dead.handlers) == (
        1,
        "projects.created",
        ["test.first", "test.second"],
    )
    assert dead.event_id == str(event_ids(harness)[0])


def test_an_event_that_died_with_its_worker_is_named_by_its_id_alone(
    harness: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    """The drain that records an expired lease never ran the handlers, so it knows neither the type nor the
    handlers: the line has no such fields, rather than empty ones."""

    def crash(event: StoredEvent) -> None:
        raise WorkerDied

    record(harness, "user_a")
    drain = dispatcher(harness, subscribed(crash=crash), max_attempts=1)
    with pytest.raises(WorkerDied):
        drain.drain()  # the worker leases the event on its last attempt and dies
    harness.clock.advance(seconds=LEASE_SECONDS + 1)
    with caplog.at_level(logging.WARNING):
        report = drain.drain()
    assert (report.dead, report.claimed) == (1, 0)
    [dead] = lines(caplog, "outbox_event_dead")
    assert (dead.event_id, dead.attempts) == (str(event_ids(harness)[0]), 1)
    assert not hasattr(dead, "event_type")
    assert not hasattr(dead, "handlers")


def test_a_drain_that_spends_its_budget_reports_it_and_warns(
    harness: Harness, stopwatch: Stopwatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The job stops starting events once its budget is spent; the rest wait for the next run. That is no failure,
    but a backlog that outgrows the schedule would otherwise look like a drain that finished."""
    for i in range(5):
        record(harness, f"user_{i}")
    drain = dispatcher(harness, subscribed(slow=taking(stopwatch, 25)))  # the third event ends past 60 s
    with caplog.at_level(logging.WARNING):
        report = drain.drain(time_budget_seconds=BUDGET_SECONDS)
    assert report.summary() == {
        "claimed": 3,
        "processed": 3,
        "retried": 0,
        "dead": 0,
        "superseded": 0,
        "put_off": 0,
        "budget_spent": True,
    }
    [warning] = lines(caplog, "outbox_drain_incomplete")
    assert warning.levelno == logging.WARNING
    assert (warning.claimed, warning.processed, warning.retried, warning.dead, warning.superseded) == (3, 3, 0, 0, 0)
    assert warning.budget_seconds == BUDGET_SECONDS
    assert superuser_query(harness.database_url, "SELECT count(*) FROM app.outbox WHERE status = 'pending'") == [(2,)]


def test_a_drain_that_empties_the_queue_does_not_report_a_spent_budget(
    harness: Harness, stopwatch: Stopwatch, caplog: pytest.LogCaptureFixture
) -> None:
    for i in range(3):
        record(harness, f"user_{i}")
    drain = dispatcher(harness, subscribed(quick=taking(stopwatch, 1)))
    with caplog.at_level(logging.DEBUG):
        report = drain.drain(time_budget_seconds=BUDGET_SECONDS)
    assert report.summary() == {
        "claimed": 3,
        "processed": 3,
        "retried": 0,
        "dead": 0,
        "superseded": 0,
        "put_off": 0,
        "budget_spent": False,
    }
    assert lines(caplog, "outbox_drain_incomplete") == []


@pytest.mark.parametrize(
    ("seconds_each", "spent"),
    [(BUDGET_SECONDS / 2, True), (BUDGET_SECONDS / 2 - 0.1, False)],
    ids=["the last event ends as the budget runs out", "the last event ends just before"],
)
def test_a_drain_looks_for_another_event_only_while_its_budget_lasts(
    harness: Harness, stopwatch: Stopwatch, caplog: pytest.LogCaptureFixture, seconds_each: float, spent: bool
) -> None:
    """The budget is read as an event ends, before the next one is leased, and leasing is the only way to learn
    whether one is due. So a drain whose last due event ends as the budget runs out reports the budget spent and
    warns, although nothing is left: the next run finds nothing. One that ends a moment earlier looks once more,
    finds nothing due, and reports nothing."""
    for i in range(2):
        record(harness, f"user_{i}")
    drain = dispatcher(harness, subscribed(slow=taking(stopwatch, seconds_each)))
    with caplog.at_level(logging.DEBUG):
        report = drain.drain(time_budget_seconds=BUDGET_SECONDS)
    assert (report.processed, report.budget_spent) == (2, spent)
    assert len(lines(caplog, "outbox_drain_incomplete")) == int(spent)
    assert superuser_query(harness.database_url, "SELECT count(*) FROM app.outbox WHERE status = 'pending'") == [(0,)]


def test_a_pass_over_given_events_reports_a_spent_budget_only_when_it_has_one_and_stops_short(
    harness: Harness, stopwatch: Stopwatch, caplog: pytest.LogCaptureFixture
) -> None:
    """After-response dispatch passes its own events and no budget: it stops at them, and the flag stays down. A
    pass given a budget too reports it spent when it stopped with some of its events left, not when the budget ran
    out as its last event ended."""
    for i in range(5):
        record(harness, f"user_{i}")
        harness.clock.advance(seconds=1)
    first, second, third, fourth, fifth = event_ids(harness)
    drain = dispatcher(harness, subscribed(quick=taking(stopwatch, 1)))
    with caplog.at_level(logging.DEBUG):
        after_response = drain.drain([first, second])
        spent_as_the_last_ended = drain.drain([third], time_budget_seconds=0)
        assert lines(caplog, "outbox_drain_incomplete") == []
        stopped_short = drain.drain([fourth, fifth], time_budget_seconds=0)
    assert (after_response.processed, after_response.budget_spent) == (2, False)
    assert (spent_as_the_last_ended.processed, spent_as_the_last_ended.budget_spent) == (1, False)
    assert (stopped_short.processed, stopped_short.budget_spent) == (1, True)
    assert len(lines(caplog, "outbox_drain_incomplete")) == 1
