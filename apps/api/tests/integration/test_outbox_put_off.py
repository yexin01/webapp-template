"""An event can be put off without spending an attempt (ARCH-15).

A handler raises ``PutOffError`` when it is not yet the event's time, say because it leaves an endpoint alone for a
while, or because every place it has is taken. Nothing was tried, so the event goes back with the attempts it had, due
at the moment the handler named. ``RetryLaterError`` is the other case: the handler tried, and another system failed.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, ClassVar
from uuid import UUID, uuid4

import pytest

from app.kernel.application.outbox import OutboxDispatcher
from app.kernel.events import PUT_OFF_LIMIT, Delivered, DomainEvent, EventHandlers, PutOffError, RetryLaterError
from app.kernel.jobs import Job
from tests.conftest import Harness, superuser_query

pytestmark = pytest.mark.db

CRON_SECRET = "cron-secret-test_only-0123456789abcdef0123"  # test-only value
CRON = {"Authorization": f"Bearer {CRON_SECRET}"}
# A handler's reason, which must reach neither a log nor the row.
REASON = "the endpoint at receiver.example is left alone"


@dataclass(frozen=True, slots=True, kw_only=True)
class Due(DomainEvent):
    event_type: ClassVar[str] = "putoff.due"


@dataclass(frozen=True, slots=True, kw_only=True)
class DueSlow(DomainEvent):
    event_type: ClassVar[str] = "putoff.due_slow"


def dispatcher(harness: Harness, **handlers: Callable[[Delivered[Due]], None]) -> OutboxDispatcher:
    """A dispatcher with these handlers of ``Due``, in this order, and three attempts an event."""
    registry = EventHandlers()
    for name, handler in handlers.items():
        registry.subscribe(Due, f"test.{name}", handler)
    return OutboxDispatcher(harness.container.kernel.store, registry, harness.clock, max_attempts=3, lease_seconds=60)


def put_off_for(harness: Harness, wait: timedelta) -> Callable[[Delivered[Any]], None]:
    def handler(event: Delivered[Any]) -> None:
        raise PutOffError(REASON, until=harness.clock.now() + wait)

    return handler


def seeded(harness: Harness, *, age: timedelta = timedelta(0), due: timedelta = timedelta(0), tried: int = 0) -> UUID:
    """A pending ``Due`` that was recorded ``age`` ago, falls due ``due`` from now and has been tried ``tried``
    times."""
    event_id, now = uuid4(), harness.clock.now()
    superuser_query(
        harness.database_url,
        "INSERT INTO app.outbox (id, event_type, payload, occurred_at, available_at, attempts) "
        "VALUES (%s, 'putoff.due', '{}', %s, %s, %s)",
        (event_id, now - age, now + due, tried),
    )
    return event_id


def row(harness: Harness, event_id: UUID) -> tuple[str, int, datetime, datetime | None, str | None]:
    [found] = superuser_query(
        harness.database_url,
        "SELECT status, attempts, available_at, locked_until, last_error FROM app.outbox WHERE id = %s",
        (event_id,),
    )
    return found  # type: ignore[return-value]


def test_an_event_put_off_goes_back_without_spending_an_attempt(
    harness: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    """Nothing is logged: a thousand deliveries to one endpoint would write thousands of lines an hour."""
    event_id = seeded(harness)
    until = harness.clock.now() + timedelta(minutes=3)
    with caplog.at_level(logging.INFO):
        report = dispatcher(harness, later=put_off_for(harness, timedelta(minutes=3))).drain()
    assert report.counts() == {"claimed": 1, "processed": 0, "retried": 0, "dead": 0, "superseded": 0, "put_off": 1}
    assert report.failures == []
    assert row(harness, event_id) == ("pending", 0, until, None, "put off by: test.later")
    assert [r.getMessage() for r in caplog.records if r.name.startswith("app.")] == []
    assert REASON not in caplog.text


def test_the_round_after_is_the_same_attempt_and_runs_every_handler(harness: Harness) -> None:
    seen: list[tuple[str, int]] = []

    def done(event: Delivered[Due]) -> None:
        seen.append(("done", event.attempts))

    def later(event: Delivered[Due]) -> None:
        seen.append(("later", event.attempts))
        if len(seen) == 2:  # the first round only
            raise PutOffError(REASON, until=harness.clock.now() + timedelta(minutes=3))

    event_id = seeded(harness)
    outbox = dispatcher(harness, done=done, later=later)
    assert outbox.drain().put_off == 1
    assert outbox.drain().claimed == 0  # not due yet
    harness.clock.advance(minutes=3)
    assert outbox.drain().processed == 1
    assert seen == [("done", 1), ("later", 1), ("done", 1), ("later", 1)]
    status, attempts, _, _, error = row(harness, event_id)
    assert (status, attempts, error) == ("processed", 1, None)


@pytest.mark.parametrize("error", [RetryLaterError, RuntimeError])
@pytest.mark.parametrize("failing_first", [True, False])
def test_a_handler_that_fails_beside_one_that_puts_off_makes_it_a_failed_attempt(
    harness: Harness, error: type[Exception], failing_first: bool
) -> None:
    def fails(event: Delivered[Due]) -> None:
        raise error("downstream")

    later = put_off_for(harness, timedelta(hours=1))
    handlers = {"fails": fails, "later": later} if failing_first else {"later": later, "fails": fails}
    event_id = seeded(harness)
    report = dispatcher(harness, **handlers).drain()
    assert (report.retried, report.put_off) == (1, 0)
    retry_at = harness.clock.now() + timedelta(seconds=30)
    assert row(harness, event_id) == ("pending", 1, retry_at, None, "handlers failed: test.fails")


def test_of_several_moments_the_earliest_counts(harness: Harness) -> None:
    event_id = seeded(harness)
    outbox = dispatcher(
        harness,
        a=put_off_for(harness, timedelta(minutes=10)),
        b=put_off_for(harness, timedelta(minutes=2)),
        c=put_off_for(harness, timedelta(minutes=5)),
    )
    assert outbox.drain().put_off == 1
    until = harness.clock.now() + timedelta(minutes=2)
    assert row(harness, event_id) == ("pending", 0, until, None, "put off by: test.a, test.b, test.c")


@pytest.mark.parametrize(
    ("named", "kept"),
    [
        (timedelta(hours=-1), timedelta(seconds=1)),
        (timedelta(0), timedelta(seconds=1)),
        (timedelta(minutes=3), timedelta(minutes=3)),
        (timedelta(days=365), timedelta(days=1)),
    ],
)
def test_the_moment_is_kept_between_a_second_and_a_day_from_now(
    harness: Harness, named: timedelta, kept: timedelta
) -> None:
    """A moment that has passed cannot turn a drain in a loop, and a year named by mistake is asked again tomorrow."""
    event_id = seeded(harness)
    assert dispatcher(harness, later=put_off_for(harness, named)).drain().put_off == 1
    assert row(harness, event_id)[2] == harness.clock.now() + kept


def test_a_moment_without_a_time_zone_is_refused_where_it_is_named() -> None:
    """Compared with the clock's time it would fail only later, after every handler had run."""
    with pytest.raises(ValueError, match="time zone"):
        PutOffError(REASON, until=datetime(2026, 6, 1, 12, 0))


def test_an_event_as_old_as_the_limit_is_still_put_off(harness: Harness) -> None:
    event_id = seeded(harness, age=PUT_OFF_LIMIT)
    assert dispatcher(harness, later=put_off_for(harness, timedelta(minutes=3))).drain().put_off == 1
    assert row(harness, event_id)[:2] == ("pending", 0)


def test_an_event_older_than_the_limit_is_tried_like_any_other_until_it_is_dead(
    harness: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    """No event lives for ever. Each round is then a failed attempt, a warning as with ``RetryLaterError``."""
    event_id = seeded(harness, age=PUT_OFF_LIMIT + timedelta(seconds=1))
    outbox = dispatcher(harness, later=put_off_for(harness, timedelta(minutes=3)))
    with caplog.at_level(logging.INFO):
        first = outbox.drain()
        assert (first.retried, first.put_off) == (1, 0)
        status, attempts, available_at, _, error = row(harness, event_id)
        assert (status, attempts, error) == ("pending", 1, "handlers failed: test.later")
        assert available_at == harness.clock.now() + timedelta(seconds=30)
        assert [r.levelno for r in caplog.records if r.getMessage() == "outbox_handler_retry"] == [logging.WARNING]
        assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
        for wait in (30, 60):
            harness.clock.advance(seconds=wait)
            outbox.drain()
    assert row(harness, event_id)[:2] == ("dead", 3)
    assert [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR] == ["outbox_event_dead"]
    assert REASON not in caplog.text


def test_an_event_put_off_is_one_no_worker_has_tried(harness: Harness) -> None:
    """So the pass after a response takes it, once it has been due for longer than a request waits."""
    event_id = seeded(harness)
    assert dispatcher(harness, later=put_off_for(harness, timedelta(minutes=3))).drain().put_off == 1
    outbox = dispatcher(harness, later=lambda event: None)
    left_after = timedelta(seconds=5)
    harness.clock.advance(minutes=3, seconds=4)
    assert outbox.dispatch_left(left_after=left_after, deadline=time.monotonic() + 60).claimed == 0
    harness.clock.advance(seconds=1)
    assert outbox.dispatch_left(left_after=left_after, deadline=time.monotonic() + 60).processed == 1
    assert row(harness, event_id)[:2] == ("processed", 1)


def test_a_drain_takes_it_among_the_first_attempts(harness: Harness) -> None:
    """A retry that fell due before the event did still waits for it."""
    put_off = seeded(harness)
    assert dispatcher(harness, later=put_off_for(harness, timedelta(minutes=3))).drain().put_off == 1
    retry = seeded(harness, due=timedelta(minutes=1), tried=1)
    harness.clock.advance(minutes=3)
    handled: list[UUID] = []
    assert dispatcher(harness, later=lambda event: handled.append(event.id)).drain().processed == 2
    assert handled == [put_off, retry]


def test_the_pass_after_a_response_puts_off_in_both_its_parts(make_harness: Callable[..., Harness]) -> None:
    harness = make_harness({"cron_secret": CRON_SECRET})
    kernel = harness.container.kernel
    later = put_off_for(harness, timedelta(minutes=3))
    kernel.handlers.subscribe(Due, "test.quick", later)
    kernel.handlers.subscribe(DueSlow, "test.slow", later, slow=True)

    def record_both() -> dict[str, int]:
        with kernel.store.as_system() as t:
            t.record(Due())
            t.record(DueSlow())
        return {"recorded": 2}

    kernel.jobs.register(Job("record-both", "Records one event of each kind.", "0 0 1 1 *", record_both))
    assert harness.client.get("/api/v1/jobs/record-both", headers=CRON).status_code == 200
    until = harness.clock.now() + timedelta(minutes=3)
    found = superuser_query(
        harness.database_url,
        "SELECT event_type, status, attempts, available_at, last_error FROM app.outbox ORDER BY event_type",
    )
    assert found == [
        ("putoff.due", "pending", 0, until, "put off by: test.quick"),
        ("putoff.due_slow", "pending", 0, until, "put off by: test.slow"),
    ]


def test_the_jobs_answer_counts_what_it_put_off(make_harness: Callable[..., Harness]) -> None:
    harness = make_harness({"cron_secret": CRON_SECRET})
    harness.container.kernel.handlers.subscribe(Due, "test.later", put_off_for(harness, timedelta(minutes=3)))
    event_id = seeded(harness)
    answer = harness.client.get("/api/v1/jobs/drain-outbox", headers=CRON).json()["summary"]
    assert (answer["claimed"], answer["put_off"], answer["processed"], answer["retried"]) == (1, 1, 0, 0)
    assert row(harness, event_id)[:2] == ("pending", 0)


def test_the_fence_holds_although_the_number_is_given_back(harness: Harness) -> None:
    """A worker whose lease ran out was counted as a failed attempt: its number stays used up. The number that a put-off
    gives back is given out again, to a lease that only its new holder can end."""
    event_id = seeded(harness)
    store, now = harness.container.kernel.store, harness.clock.now()

    def claim() -> int:
        with store.as_system() as t:
            [event] = t.repo.claim_outbox(limit=1, now=now, lease_seconds=60, max_attempts=3, ids=[event_id])
        return event.attempts

    stale = claim()
    with store.as_system() as t:  # as a drain records its expired lease
        assert t.repo.fail_outbox(event_id, stale, "lease expired", retry_at=now)
    assert claim() == 2
    with store.as_system() as t:
        assert t.repo.put_off_outbox(event_id, 2, "put off by: test.later", now)
    assert claim() == 2
    with store.as_system() as t:
        assert not t.repo.complete_outbox(event_id, stale, now)
        assert not t.repo.fail_outbox(event_id, stale, "too late", retry_at=None)
        assert not t.repo.put_off_outbox(event_id, stale, "too late", now)
        assert t.repo.complete_outbox(event_id, 2, now)


def test_a_worker_whose_lease_was_taken_over_puts_nothing_off(harness: Harness) -> None:
    retry_at = harness.clock.now() + timedelta(seconds=30)

    def later(event: Delivered[Due]) -> None:
        superuser_query(  # meanwhile the lease ran out, and another drain recorded it
            harness.database_url,
            "UPDATE app.outbox SET status = 'pending', locked_until = NULL, available_at = %s, "
            "last_error = 'lease expired'",
            (retry_at,),
        )
        raise PutOffError(REASON, until=harness.clock.now() + timedelta(hours=1))

    event_id = seeded(harness)
    report = dispatcher(harness, later=later).drain()
    assert (report.superseded, report.put_off) == (1, 0)
    assert row(harness, event_id) == ("pending", 1, retry_at, None, "lease expired")
