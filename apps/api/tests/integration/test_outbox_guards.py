"""Guards of the outbox (ARCH-15). Each test below holds one of them:

- two workers never lease the same event;
- a worker skips an event another one holds, instead of waiting for it (``SKIP LOCKED``);
- a pending event that has used the attempts allowed is never leased;
- the backoff starts at 30 s, doubles with every attempt and stops growing at an hour;
- the prune stops when its time budget is spent;
- after-response dispatch makes one pass over its events.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from datetime import timedelta
from uuid import UUID, uuid4

import psycopg
import pytest

from app.kernel.application import outbox as outbox_module
from app.kernel.application.outbox import DrainReport, OutboxDispatcher
from app.kernel.events import EventHandlers, StoredEvent
from app.kernel.tenancy import ContextKind, VerifiedIdentity
from app.modules.projects.domain import ProjectCreated
from tests.conftest import Harness, superuser_query

pytestmark = pytest.mark.db

LEASE_SECONDS = 60


def record(harness: Harness, user: str) -> None:
    """Record one event outside any request, so nothing dispatches it."""
    ctx = harness.container.identity.resolver.personal(VerifiedIdentity(user))
    with harness.container.kernel.store.as_system() as t:
        t.record(ProjectCreated(project_id=uuid4(), user_id=ctx.user_id, org_id=None, context=ContextKind.PERSONAL))


def dispatcher(harness: Harness, handler: Callable[[StoredEvent], None], max_attempts: int = 3) -> OutboxDispatcher:
    handlers = EventHandlers()
    handlers.subscribe(ProjectCreated, "test.handler", handler)
    return OutboxDispatcher(
        harness.container.kernel.store, handlers, harness.clock, max_attempts=max_attempts, lease_seconds=LEASE_SECONDS
    )


def event_ids(harness: Harness) -> list[UUID]:
    return [row[0] for row in superuser_query(harness.database_url, "SELECT id FROM app.outbox ORDER BY occurred_at")]


def test_concurrent_drains_handle_each_event_once(harness: Harness) -> None:
    """After-response dispatch in every instance and the job drain together. An event that one worker leased is
    not leased again by the others, so each event's handlers run once, not once per worker."""
    events, workers = 12, 3
    for i in range(events):
        record(harness, f"user_{i}")
    handled: list[UUID] = []
    lock = threading.Lock()

    def slow(event: StoredEvent) -> None:
        time.sleep(0.05)  # long enough for the workers to be inside their drains together
        with lock:
            handled.append(event.id)

    together = threading.Barrier(workers)
    errors: list[BaseException] = []

    def drain() -> None:
        try:
            together.wait(10)
            dispatcher(harness, slow).drain()
        except BaseException as error:  # noqa: BLE001 - reported below, where the test can fail on it
            errors.append(error)

    threads = [threading.Thread(target=drain) for _ in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    assert [thread for thread in threads if thread.is_alive()] == []
    assert errors == []
    assert len(handled) == len(set(handled)) == events
    rows = superuser_query(harness.database_url, "SELECT status, attempts FROM app.outbox")
    assert set(rows) == {("processed", 1)}
    assert len(rows) == events


def test_a_drain_skips_an_event_another_worker_holds_instead_of_waiting_for_it(harness: Harness) -> None:
    """While another worker's transaction holds the oldest due event (it is leasing it), a drain leases and handles
    the next one. Each event would still run once if the drain waited for the lock instead, but every worker would
    queue behind the one that holds it."""
    record(harness, "user_a")
    harness.clock.advance(seconds=1)
    record(harness, "user_b")
    held, other = event_ids(harness)
    handled: list[UUID] = []
    reports: list[DrainReport] = []
    errors: list[BaseException] = []

    def drain() -> None:
        try:
            reports.append(dispatcher(harness, lambda event: handled.append(event.id)).drain())
        except BaseException as error:  # noqa: BLE001 - reported below, where the test can fail on it
            errors.append(error)

    worker = threading.Thread(target=drain)
    with psycopg.connect(harness.database_url) as holder:
        holder.execute("SELECT id FROM app.outbox WHERE id = %s FOR UPDATE", (held,))  # the other worker's lock
        worker.start()
        worker.join(15)  # a drain that skips the held event is done long before; one that waits for it is not
        done_while_held = not worker.is_alive()
        holder.rollback()  # a drain that waits for the lock goes on now, so the test ends either way
    worker.join(30)
    # A claim that waits for the lock ends at the statement timeout (an error here), or keeps waiting.
    assert errors == [], "the drain waited for the event another transaction holds"
    assert done_while_held, "the drain waited for the event another transaction holds"
    assert handled == [other]
    assert [(report.claimed, report.processed) for report in reports] == [(1, 1)]
    assert superuser_query(harness.database_url, "SELECT status, attempts FROM app.outbox WHERE id = %s", (held,)) == [
        ("pending", 0)
    ]


def test_a_pending_event_that_used_the_attempts_allowed_is_never_leased(harness: Harness) -> None:
    """``OUTBOX_MAX_ATTEMPTS`` bounds how often an event runs, so an event with exactly that many attempts is out
    of reach of a lease even while it is pending and due. After-response dispatch leaves it alone, and the job
    marks it dead where it can be seen."""
    record(harness, "user_a")
    superuser_query(harness.database_url, "UPDATE app.outbox SET attempts = 3")  # the limit was lowered to 3
    [event_id] = event_ids(harness)
    runs: list[StoredEvent] = []
    drain = dispatcher(harness, runs.append, max_attempts=3)
    assert drain.drain([event_id]).claimed == 0
    assert runs == []
    report = drain.drain()
    assert (report.dead, report.claimed, runs) == (1, 0, [])


@pytest.mark.parametrize(
    ("attempts_made", "backoff_seconds"),
    [(0, 30), (1, 60), (6, 1_920), (7, 3_600), (20, 3_600)],
    ids=["first-retry", "second-retry", "last-below-the-cap", "first-capped", "long-capped"],
)
def test_the_backoff_doubles_with_every_attempt_and_stops_at_an_hour(
    harness: Harness, attempts_made: int, backoff_seconds: int
) -> None:
    """A retry waits 30 seconds after the first attempt, twice as long after each one, and never more than an hour
    (ARCH-15, decided by the owner on 2026-12-16). From the 8th attempt on, 30 s * 2**(attempt - 1) would be longer
    than that."""
    record(harness, "user_a")
    superuser_query(harness.database_url, "UPDATE app.outbox SET attempts = %s", (attempts_made,))

    def fail(event: StoredEvent) -> None:
        raise RuntimeError("downstream down")

    report = dispatcher(harness, fail, max_attempts=100).drain()
    assert (report.claimed, report.retried) == (1, 1)
    [(available_at,)] = superuser_query(harness.database_url, "SELECT available_at FROM app.outbox")
    assert available_at == harness.clock.now() + timedelta(seconds=backoff_seconds)


def test_prune_stops_when_its_time_budget_is_spent(harness: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    """A run deletes whole batches until its budget is spent, then leaves the rest to the next run: one invocation
    never stays open to clear a backlog."""
    monkeypatch.setattr(outbox_module, "_PRUNE_BATCH", 2)
    for i in range(5):
        harness.client.post("/api/v1/projects", json={"name": f"p{i}"}, headers=harness.login("user_a"))
    harness.clock.advance(days=harness.container.settings.outbox_retention_days, seconds=1)
    outbox = harness.container.kernel.outbox
    assert outbox.prune(timedelta(days=1), time_budget_seconds=0) == 2  # one batch, then the budget is spent
    assert outbox.prune(timedelta(days=1), time_budget_seconds=30) == 3  # the next run continues


def test_after_response_dispatch_makes_one_pass_over_its_events(harness: Harness) -> None:
    """A request's events run once each, after its response. One that failed and is due again by the time the pass
    ends is left to the job, so a slow handler never makes the pass run on."""
    record(harness, "user_a")
    harness.clock.advance(seconds=1)
    record(harness, "user_b")
    ids = event_ids(harness)
    calls: list[tuple[str, int]] = []

    def handler(event: StoredEvent) -> None:
        calls.append((str(event.payload["user_id"]), event.attempts))
        if len(calls) == 1:
            raise RuntimeError("the first event fails; its retry is due in 30 s")
        harness.clock.advance(seconds=31)  # the second event is slow: by its end the first one's backoff has run out

    report = dispatcher(harness, handler).drain(ids)
    assert report.claimed == 2
    assert [attempt for _, attempt in calls] == [1, 1]  # the failed event was not leased again in the same pass
