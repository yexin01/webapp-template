"""The order in which the outbox claims due events (ARCH-15; decided by the owner on 2026-12-16).

- A drain claims the events no worker has tried yet before the retries, each kind in the order it fell due. No retry,
  not even one of an event that keeps killing its worker, holds back a first attempt: the head-of-line case. Among the
  retries the due time decides, so such an event still holds back the retries due after it. Under a backlog of first
  attempts, the retries wait for it to clear.
- A claim of several events returns them in that order.
- ``outbox_claim_order_idx`` (migration ``20261216000300``) has that order. A claim reads the first due event of a
  backlog instead of sorting every due event, and one that finds nothing due stops at the first event not yet due. A
  claim of untried events alone, as the pass after each response makes, does not read the retries.
- A claim of a request's own events names a bounded number of them, however many it recorded.

The retry schedule is held in ``tests/unit/test_outbox_schedule.py`` and ``test_outbox_guards.py``.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, cast
from uuid import UUID, uuid4

import psycopg
import pytest
from psycopg.types.json import Jsonb

from app.kernel.application.outbox import CLAIM_WINDOW, OutboxDispatcher, recorded_events
from app.kernel.events import EventHandlers, StoredEvent
from app.kernel.infrastructure.store import PgKernelStore
from app.kernel.tenancy import ContextKind, VerifiedIdentity
from app.modules.projects.domain import ProjectCreated
from tests.conftest import Harness, superuser_query

pytestmark = pytest.mark.db

LEASE_SECONDS = 60
# A plan test seeds 3 * BACKLOG events: ANALYZE then reads every row (its default sample is 30,000 rows), so the plans
# are stable.
BACKLOG = 10_000


class WorkerDied(BaseException):
    """The process running the handlers died, or the platform stopped it."""


def record(harness: Harness, user: str) -> str:
    """Record one event outside any request, so nothing dispatches it; return the user's internal ID."""
    ctx = harness.container.identity.resolver.personal(VerifiedIdentity(user))
    with harness.container.kernel.store.as_system() as t:
        t.record(ProjectCreated(project_id=uuid4(), user_id=ctx.user_id, org_id=None, context=ContextKind.PERSONAL))
    return str(ctx.user_id)


def dispatcher(harness: Harness, handler: Any, max_attempts: int = 10) -> OutboxDispatcher:
    handlers = EventHandlers()
    handlers.subscribe(ProjectCreated, "test.handler", handler)
    return OutboxDispatcher(
        harness.container.kernel.store, handlers, harness.clock, max_attempts=max_attempts, lease_seconds=LEASE_SECONDS
    )


def rows_by_user(harness: Harness) -> dict[str, tuple[str, int]]:
    rows = superuser_query(harness.database_url, "SELECT payload->>'user_id', status, attempts FROM app.outbox")
    return {user: (status, attempts) for user, status, attempts in rows}


def failed_once(harness: Harness, user: str, due: timedelta) -> None:
    """Make the user's event a retry: one failed attempt, due again ``due`` before now."""
    superuser_query(
        harness.database_url,
        "UPDATE app.outbox SET attempts = 1, available_at = %s, last_error = 'handlers failed: test.handler' "
        "WHERE payload->>'user_id' = %s",
        (harness.clock.now() - due, user),
    )


def test_first_attempts_are_claimed_before_a_retry_that_fell_due_earlier(harness: Harness) -> None:
    retry = record(harness, "user_retry")
    failed_once(harness, retry, due=timedelta(minutes=1))
    harness.clock.advance(seconds=1)
    first = record(harness, "user_first")
    harness.clock.advance(seconds=1)
    second = record(harness, "user_second")
    handled: list[str] = []
    report = dispatcher(harness, lambda event: handled.append(str(event.payload["user_id"]))).drain()
    assert handled == [first, second, retry]
    assert (report.claimed, report.processed) == (3, 3)


def test_a_drain_that_runs_out_of_time_has_spent_it_on_first_attempts(harness: Harness) -> None:
    """With time for one event, the drain handles a first attempt, not the retry that fell due before it."""
    retry = record(harness, "user_retry")
    failed_once(harness, retry, due=timedelta(minutes=1))
    harness.clock.advance(seconds=1)
    first = record(harness, "user_first")
    handled: list[str] = []
    report = dispatcher(harness, lambda event: handled.append(str(event.payload["user_id"]))).drain(
        time_budget_seconds=0
    )
    assert (handled, report.budget_spent) == ([first], True)
    assert rows_by_user(harness)[retry] == ("pending", 1)


def test_an_event_that_keeps_killing_its_worker_never_holds_back_a_first_attempt(harness: Harness) -> None:
    """The head-of-line case. Its lease expires, and the next drain records that as a failed attempt; once the retry
    is due, the events recorded since, not tried yet, are claimed first, so a worker it kills has handled them
    already. Claimed by due time alone, it would come first and take every drain down with it before them, until its
    last attempt."""
    poison = record(harness, "user_poison")
    handled: list[str] = []

    def handler(event: StoredEvent) -> None:
        if event.payload["user_id"] == poison:
            raise WorkerDied
        handled.append(str(event.payload["user_id"]))

    drain = dispatcher(harness, handler)
    with pytest.raises(WorkerDied):
        drain.drain()  # the worker leases the poison event and dies
    harness.clock.advance(seconds=LEASE_SECONDS + 1)
    assert (drain.drain().retried, rows_by_user(harness)[poison]) == (1, ("pending", 1))
    harness.clock.advance(minutes=5)  # its retry is due
    later = []
    for n in range(3):
        later.append(record(harness, f"user_later_{n}"))
        harness.clock.advance(seconds=1)
    with pytest.raises(WorkerDied):
        drain.drain()  # the events recorded since go first; then the poison event takes this worker down too
    assert handled == later
    assert rows_by_user(harness)[poison] == ("processing", 2)
    assert {rows_by_user(harness)[user] for user in later} == {("processed", 1)}


@pytest.mark.parametrize("given_ids", [False, True], ids=["drain", "after-response"])
def test_a_claim_of_several_events_returns_them_in_the_order_claimed(harness: Harness, given_ids: bool) -> None:
    """First attempts, then retries, each by due time: not by the time they occurred, which runs the other way here.
    A retry that has used its attempts, or that is not due yet, is not claimed."""
    now = harness.clock.now()
    seeded = {  # name: (occurred, due, attempts so far)
        "retry_occurred_first": (now - timedelta(hours=2), now - timedelta(minutes=10), 2),
        "retry_due_first": (now - timedelta(hours=1), now - timedelta(minutes=20), 1),
        "first_occurred_first": (now - timedelta(minutes=3), now - timedelta(minutes=1), 0),
        "first_due_first": (now - timedelta(minutes=2), now - timedelta(minutes=2), 0),
        "retry_exhausted": (now - timedelta(hours=3), now - timedelta(hours=1), 10),
        "retry_not_yet_due": (now - timedelta(hours=4), now + timedelta(minutes=1), 1),
    }
    ids = {name: uuid4() for name in seeded}
    for name, (occurred, due, attempts) in seeded.items():
        superuser_query(
            harness.database_url,
            "INSERT INTO app.outbox (id, event_type, payload, occurred_at, available_at, attempts) "
            "VALUES (%s, 'projects.created', %s, %s, %s, %s)",
            (ids[name], Jsonb({"name": name}), occurred, due, attempts),
        )
    with harness.container.kernel.store.as_system() as t:
        claimed = t.repo.claim_outbox(
            limit=10,
            now=now,
            lease_seconds=LEASE_SECONDS,
            max_attempts=10,
            ids=list(ids.values()) if given_ids else None,
        )
    assert [(event.payload["name"], event.attempts) for event in claimed] == [
        ("first_due_first", 1),
        ("first_occurred_first", 1),
        ("retry_due_first", 2),
        ("retry_occurred_first", 3),
    ]


# -- The index ---------------------------------------------------------------------------------------------------------


class _Recorder:
    """Stands in for the store's connection and records the statement it sends, with its parameters."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, Any]] = []

    def cursor(self, **_: Any) -> _Recorder:
        return self

    def __enter__(self) -> _Recorder:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def execute(self, query: str, params: Any) -> None:
        self.sent.append((query, params))

    def fetchall(self) -> list[Any]:
        return []


def claim_plan(harness: Harness, *, untried_since: datetime | None = None) -> dict[str, Any]:
    """The executed plan of the drain's claim (one event), as the worker runs it, rolled back."""
    return cast(dict[str, Any], explain_claim(harness, untried_since=untried_since)["Plan"])


def explain_claim(harness: Harness, *, untried_since: datetime | None = None, **of_types: Any) -> dict[str, Any]:
    """What EXPLAIN ANALYZE says of the drain's claim: its plan and its times."""
    recorder = _Recorder()
    PgKernelStore(cast(psycopg.Connection, recorder)).claim_outbox(
        limit=1,
        now=harness.clock.now(),
        lease_seconds=LEASE_SECONDS,
        max_attempts=10,
        ids=None,
        untried_since=untried_since,
        **of_types,
    )
    ((query, params),) = recorder.sent
    with psycopg.connect(harness.database_url) as conn, conn.transaction(force_rollback=True):
        conn.execute("SET LOCAL ROLE app_worker")
        [(explained,)] = conn.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + query, params).fetchall()
    return cast(dict[str, Any], explained[0])


def outbox_scans(plan: dict[str, Any]) -> list[dict[str, Any]]:
    """The plan's executed scans of app.outbox: the claim's, and the update's lookup of the row it changes."""
    scan = plan.get("Relation Name") == "outbox" and plan["Node Type"] != "ModifyTable" and plan["Actual Loops"]
    found = [plan] if scan else []
    for child in plan.get("Plans", []):
        found += outbox_scans(child)
    return found


def rows_read(scan: dict[str, Any]) -> int:
    """The rows a scan read: returned, or removed by a filter."""
    return round((scan["Actual Rows"] + scan.get("Rows Removed by Filter", 0)) * scan["Actual Loops"])


def buffers(scan: dict[str, Any]) -> int:
    return int(scan.get("Shared Hit Blocks", 0) + scan.get("Shared Read Blocks", 0))


def shape(plan: dict[str, Any]) -> str:
    """The executed plan's nodes, for a failure message."""
    name = plan["Node Type"] + (f"({plan['Index Name']})" if "Index Name" in plan else "")
    children = ", ".join(shape(child) for child in plan.get("Plans", []))
    return f"{name}[{children}]" if children else name


def seed(harness: Harness, *, first_due: int, retries_due: int, retries_later: int) -> None:
    """Pending events of three kinds: first attempts that fell due in the last hours, retries that fell due before
    them, and retries due in the next hours; and BACKLOG events processed in the last days, which the table keeps
    for OUTBOX_RETENTION_DAYS. Interleaved on disk, then analyzed.

    The processed events are why the planner expects many due events: their due times are in the past, and the
    statistics do not tell it that no pending event is among them."""
    superuser_query(
        harness.database_url,
        """
        INSERT INTO app.outbox (id, event_type, occurred_at, available_at, status, attempts, processed_at)
        SELECT gen_random_uuid(), 'projects.created', at - interval '1 hour', at, status, attempts,
               CASE WHEN status = 'processed' THEN at + interval '1 second' END
        FROM (
          SELECT %(now)s - interval '3 hours' + make_interval(secs => g), 'pending', 0
          FROM generate_series(1, %(first_due)s) g
          UNION ALL
          SELECT %(now)s - interval '6 hours' + make_interval(secs => g), 'pending', 1 + g %% 9
          FROM generate_series(1, %(retries_due)s) g
          UNION ALL
          SELECT %(now)s + make_interval(secs => g), 'pending', 1 + g %% 9 FROM generate_series(1, %(retries_later)s) g
          UNION ALL
          SELECT %(now)s - interval '3 days' + make_interval(secs => 20 * g), 'processed', 1
          FROM generate_series(1, %(processed)s) g
        ) AS due(at, status, attempts)
        ORDER BY md5(at::text)
        """,
        {
            "now": harness.clock.now(),
            "first_due": first_due,
            "retries_due": retries_due,
            "retries_later": retries_later,
            "processed": BACKLOG,
        },
    )
    superuser_query(harness.database_url, "ANALYZE app.outbox")


def test_a_claim_reads_the_first_due_event_of_a_backlog(harness: Harness) -> None:
    """Thousands of due first attempts and of retries that fell due before them: the claim reads one row, in the
    index's order. Without the index, it would sort every due event to find it."""
    seed(harness, first_due=BACKLOG, retries_due=BACKLOG, retries_later=0)
    plan = claim_plan(harness)
    scans = outbox_scans(plan)
    claim = [scan for scan in scans if scan.get("Index Name") == "outbox_claim_order_idx"]
    assert len(claim) == 1, shape(plan)
    assert sum(rows_read(scan) for scan in scans) <= 2, shape(plan)  # the claim's row, and the update's lookup of it


def test_a_claim_that_finds_nothing_due_stops_at_the_first_event_not_yet_due(harness: Harness) -> None:
    """Thousands of retries not yet due, as at the end of a drain during an outage: the claim reads a few index pages,
    not every pending event of the index (about a hundred pages here)."""
    seed(harness, first_due=0, retries_due=0, retries_later=2 * BACKLOG)
    plan = claim_plan(harness)
    scans = outbox_scans(plan)
    assert [scan.get("Index Name") for scan in scans] == ["outbox_claim_order_idx"], shape(plan)
    assert scans[0]["Actual Rows"] == 0
    assert buffers(scans[0]) <= 8, (buffers(scans[0]), shape(plan))


@pytest.mark.parametrize("untried", [0, BACKLOG], ids=["only-retries", "a-backlog-of-each"])
def test_a_claim_of_untried_events_does_not_read_the_retries(harness: Harness, untried: int) -> None:
    """The pass after each response looks for untried events that others left until it finds none, during an outage
    too, when thousands of retries are due: it reads a few index pages, and one row when there is such an event."""
    seed(harness, first_due=untried, retries_due=2 * BACKLOG - untried, retries_later=0)
    plan = claim_plan(harness, untried_since=harness.clock.now() - timedelta(seconds=5))
    scans = outbox_scans(plan)
    claim = [scan for scan in scans if scan.get("Index Name") == "outbox_claim_order_idx"]
    assert len(claim) == 1, shape(plan)
    assert buffers(claim[0]) <= 8, (buffers(claim[0]), shape(plan))
    assert claim[0]["Actual Rows"] == min(untried, 1)
    assert sum(rows_read(scan) for scan in scans) <= 2, shape(plan)


@pytest.mark.parametrize("untried_only", [False, True], ids=["drain", "after-response"])
def test_a_claim_of_one_kind_reads_past_the_events_of_the_other_that_wait(harness: Harness, untried_only: bool) -> None:
    """Slow events are claimed apart from the others, and the type is no column of the index, so a claim of the events
    that are not slow reads every slow one that fell due before the one it takes. Ten thousand of them cost ten
    thousand rows, read once in the index's order with nothing sorted: a few tens of milliseconds at most on a local
    PostgreSQL 17 (measured: 13 to 18 ms), and nothing when none wait. A claim of the slow ones reads the first."""
    seed(harness, first_due=0, retries_due=0, retries_later=0)  # the processed events that the table keeps
    now = harness.clock.now()
    superuser_query(
        harness.database_url,
        "INSERT INTO app.outbox (id, event_type, occurred_at, available_at) "
        "SELECT gen_random_uuid(), 'chain.slow', at, at FROM ("
        "  SELECT %s::timestamptz - interval '3 hours' + make_interval(secs => g) AS at FROM generate_series(1, %s) g"
        ") AS slow ORDER BY md5(at::text)",
        (now, BACKLOG),
    )
    record(harness, "user_quick")  # due after all of them
    superuser_query(harness.database_url, "ANALYZE app.outbox")
    since = now if untried_only else None

    explained = explain_claim(harness, untried_since=since, without_types=["chain.slow"])
    plan = explained["Plan"]
    claim = [scan for scan in outbox_scans(plan) if scan.get("Index Name") == "outbox_claim_order_idx"]
    assert len(claim) == 1, shape(plan)
    assert "Sort" not in shape(plan), shape(plan)
    assert rows_read(claim[0]) == BACKLOG + 1, shape(plan)
    assert explained["Execution Time"] < 1_000, shape(plan)  # generous: this machine may be busy
    with harness.container.kernel.store.as_system() as t:
        [event] = t.repo.claim_outbox(
            limit=1,
            now=now,
            lease_seconds=LEASE_SECONDS,
            max_attempts=10,
            ids=None,
            untried_since=since,
            without_types=["chain.slow"],
        )
    assert event.event_type == "projects.created"

    plan = explain_claim(harness, untried_since=since, only_types=["chain.slow"])["Plan"]
    assert sum(rows_read(scan) for scan in outbox_scans(plan)) <= 2, shape(plan)


def test_the_events_of_one_request_are_claimed_without_naming_them_all_each_time(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An import records an event for each row. Claimed one at a time with every ID in each claim, the pass after the
    response would cost the square of the rows: 400 s for 10,000. So a claim names a window of the request's events,
    and the drain moves past a window that holds nothing to claim: events that rolled back, say."""
    ctx = harness.container.identity.resolver.personal(VerifiedIdentity("user_import"))
    ids: list[UUID] = [uuid4() for _ in range(CLAIM_WINDOW + 1)]  # recorded in blocks that rolled back: no rows
    with harness.container.kernel.store.as_system() as t:
        for _ in range(2 * CLAIM_WINDOW + 1):
            with recorded_events() as recorded:
                t.record(
                    ProjectCreated(project_id=uuid4(), user_id=ctx.user_id, org_id=None, context=ContextKind.PERSONAL)
                )
            ids.append(recorded[0].id)
            harness.clock.advance(seconds=1)
    named: list[int] = []
    claim = PgKernelStore.claim_outbox

    def counted(store: PgKernelStore, **kwargs: Any) -> list[StoredEvent]:
        named.append(len(kwargs["ids"]))
        return claim(store, **kwargs)

    monkeypatch.setattr(PgKernelStore, "claim_outbox", counted)
    handled: list[UUID] = []
    report = dispatcher(harness, lambda event: handled.append(event.id)).drain(ids)
    assert handled == ids[CLAIM_WINDOW + 1 :]  # every one that exists, in the order they were recorded
    assert (report.claimed, report.processed) == (len(handled), len(handled))
    assert max(named) <= CLAIM_WINDOW
