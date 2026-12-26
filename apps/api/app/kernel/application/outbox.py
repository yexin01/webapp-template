"""Outbox dispatch: runs event handlers after commit, at least once.

Events are leased with ``FOR UPDATE SKIP LOCKED``, so any number of workers
(after-response dispatch in each request, plus the ``drain-outbox`` job) can
drain concurrently without double-leasing a row. Events are leased one at a
time, just before their handlers run, so a lease covers exactly one event.

A lease lasts longer than the API function may run (``OUTBOX_LEASE_SECONDS``;
``test_both_leases_outlast_the_functions_longest_run`` in
``tests/unit/test_vercel_config.py`` holds it against ``vercel.json``), so it
expires only once its worker is gone: the process died, or the platform
stopped it. Every drain first records each expired lease as a failed attempt,
like a failed handler: the event is retried after ``retry_delay``, or marked
``dead`` once it has used ``max_attempts``. Only pending events with attempts
left are leased, so no event is tried more than ``max_attempts`` times. A retry
re-runs every handler for that event, which is why handlers must be idempotent.

A handler that did not try, because it is not yet the event's time, raises
``PutOffError``: the event goes back with the attempts it had, due when the
handler says, and is once more one that no worker has tried, if it never failed.
An event of a type that no code here declares, as a release that was rolled back
leaves behind, is kept the same way for a release that knows it, up to the same
age; after that it fails like any other, and ends ``dead``.

A drain claims the events no worker has tried yet before the retries, each
kind in the order it fell due (``PgKernelStore.claim_outbox``; ARCH-15, decided
by the owner on 2026-12-16). No retry, not even one of an event that keeps
killing its worker, holds back a first attempt. Among the retries the due time
decides, so such an event still holds back the retries due after it, one drain
per attempt. Under a backlog of first attempts, the retries wait for it to clear.

A type with a slow handler is slow (``app.kernel.events``): its handler waits
for someone else's server, or works for seconds. A drain takes a slow event only
when no other is due, so at each step the events that are not slow come first,
untried ones and retries, and then the slow ones, each kind in the order above.

The pass after a response (``app.kernel.http.request_scope``) has two parts, on
places of their own, so that a slow event never holds back one of another
module. The first (``dispatch``, then ``dispatch_left``) handles the request's
events that are not slow, then what their handlers record, step after step, and
then what others left; it never starts a slow event. The second
(``dispatch_slow``, then ``dispatch_left`` for the slow kind) handles the slow
events of the request and those the first part's handlers hand over to it, with
what follows from them, and then the slow events others left. "Left" means that no
worker has tried them although they have been due for longer than a request
waits for a free slot. So neither a chain of handlers nor a busy instance waits
for a schedule. The pass leaves the retries to ``drain-outbox``, so an event
that kills its worker does not take down one instance after another that answers
requests.
"""

from __future__ import annotations

import contextvars
import logging
import time
from collections import deque
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import partial
from itertools import islice
from typing import NamedTuple
from uuid import UUID

from app.kernel.events import (
    PUT_OFF_LIMIT,
    PUT_OFF_LONGEST,
    PUT_OFF_SHORTEST,
    EventHandlers,
    PutOffError,
    RetryLaterError,
    StoredEvent,
)
from app.kernel.ports import Clock, KernelStore, Transactions

logger = logging.getLogger(__name__)

# The retry schedule, in time (ARCH-15, decided by the owner on 2026-12-16): an event is due again 30 s after its first
# failed attempt, twice as long after each later one, and at most an hour later, from the 8th attempt on. It sets the
# earliest time of each retry; a drain that runs less often retries at its next run (the cadence is DEC-001's).
RETRY_BASE_SECONDS = 30
RETRY_CAP_SECONDS = 3_600
# 30 s doubled 7 times is past the cap: more doublings change nothing, so none is computed.
_RETRY_DOUBLINGS = 7
_PRUNE_BATCH = 1_000
# The most IDs one claim of a request's own events names. A request may record thousands (an import records one a row),
# and a claim takes one event: naming them all each time would cost the square of their number.
CLAIM_WINDOW = 100
_EXPIRED_BATCH = 100  # expired leases recorded per drain; the next drain continues
_LEASE_EXPIRED = "lease expired: the worker stopped or timed out"
# How long an event of a type that no code here declares waits before it is looked at again, and what its row says.
UNKNOWN_TYPE_WAIT = timedelta(hours=1)
_UNKNOWN_TYPE = "no code of this release declares the event type"


class RecordedEvent(NamedTuple):
    """An event written to the outbox inside a ``recorded_events`` block. Its type is known where it is written, so
    the pass after a response tells the slow events from the others without reading the outbox."""

    id: UUID
    event_type: str


_recorded: contextvars.ContextVar[deque[RecordedEvent] | None] = contextvars.ContextVar("recorded_events", default=None)


@contextmanager
def recorded_events() -> Iterator[deque[RecordedEvent]]:
    """Collects the events recorded inside the block: by a request, or by the handlers of a pass."""
    recorded: deque[RecordedEvent] = deque()
    token = _recorded.set(recorded)
    try:
        yield recorded
    finally:
        _recorded.reset(token)


def note_recorded_event(event_id: UUID, event_type: str) -> None:
    """Called when an event is written to the outbox, before the transaction commits: the event may never exist."""
    recorded = _recorded.get()
    if recorded is not None:
        recorded.append(RecordedEvent(event_id, event_type))


# How the pass after a response records what concerns other requests' events. The HTTP layer hands in a way to run it
# for nobody in particular (``run_unattributed``), so that its log lines carry no request's ID (OBS-04).
type ForOthers = Callable[[Callable[[], None]], None]


def _here(work: Callable[[], None]) -> None:
    work()


def _leave(event_id: UUID) -> None:
    """Of a slow event that the first part comes upon and nothing takes over: it waits, untried."""


def retry_delay(attempt: int) -> timedelta:
    """How long after its ``attempt``-th failed attempt an event is due again.

    Attempts count from 1: 30 s, 1, 2, 4, 8, 16 and 32 minutes, then an hour. With ``OUTBOX_MAX_ATTEMPTS``'s default
    of 10, a drain that runs every few seconds retries an event for about three hours before it is dead.
    """
    doublings = min(max(attempt, 1) - 1, _RETRY_DOUBLINGS)
    return timedelta(seconds=min(RETRY_BASE_SECONDS * 2**doublings, RETRY_CAP_SECONDS))


@dataclass(slots=True)
class DrainReport:
    claimed: int = 0
    processed: int = 0
    retried: int = 0
    dead: int = 0
    # Outcomes not recorded because the lease expired and the event moved on without this worker.
    superseded: int = 0
    # The drain stopped because its time budget was spent, so events may still be due. It looks for no other event
    # once the budget is spent, so a drain whose last due event ends as the budget runs out sets it too, and the next
    # run finds nothing due. Only the job's drain sets it: the pass after a response stops without a word, because
    # another pass or the job goes on.
    budget_spent: bool = False
    # Rounds in which a handler put the event off (``PutOffError``, nothing logged), or in which an event of a type
    # that no code here declares was kept for a release that knows it (logged).
    put_off: int = 0
    failures: list[str] = field(default_factory=list)

    def counts(self) -> dict[str, int]:
        return {
            "claimed": self.claimed,
            "processed": self.processed,
            "retried": self.retried,
            "dead": self.dead,
            "superseded": self.superseded,
            "put_off": self.put_off,
        }

    def summary(self) -> dict[str, int | bool]:
        return {**self.counts(), "budget_spent": self.budget_spent}


class OutboxDispatcher:
    def __init__(
        self,
        tx: Transactions[KernelStore],
        handlers: EventHandlers,
        clock: Clock,
        *,
        max_attempts: int,
        lease_seconds: int,
    ) -> None:
        self._tx = tx
        self._handlers = handlers
        self._clock = clock
        self._max_attempts = max_attempts
        self._lease_seconds = lease_seconds

    def prune(self, retention: timedelta, time_budget_seconds: float) -> int:
        """Delete processed events older than ``retention``; they hold internal user IDs.

        Deletes in batches, each its own short transaction, until none are left
        or the time budget is spent; the next run continues.
        """
        cutoff = self._clock.now() - retention

        def batch() -> int:
            with self._tx.as_system() as t:
                return t.repo.prune_outbox(cutoff, _PRUNE_BATCH)

        return prune_in_batches(batch, _PRUNE_BATCH, time_budget_seconds)

    def is_slow(self, event_type: str) -> bool:
        return self._handlers.is_slow(event_type)

    @property
    def has_slow(self) -> bool:
        """Whether this app has a slow handler at all."""
        return bool(self._handlers.slow_types())

    def drain(
        self,
        ids: Sequence[UUID] | None = None,
        *,
        time_budget_seconds: float | None = None,
        leave_slow: bool = False,
        for_others: ForOthers = _here,
    ) -> DrainReport:
        """Record expired leases, then dispatch due events one at a time.

        - With ``ids``: only those events; with ``leave_slow``, of them only those that are not slow (the first part
          of the pass after a response, ``dispatch``). The expired leases are
          then other requests', and are recorded through ``for_others``.
        - Otherwise until no event is due or, with a time budget (the
          ``drain-outbox`` job), until the budget is spent: the report says
          so (``budget_spent``) and the drain logs ``outbox_drain_incomplete``.
          This path also dead-letters pending events that have no attempts
          left, which only happens after ``OUTBOX_MAX_ATTEMPTS`` was lowered.
          It takes a slow event only when no other is due.

        An event's outcome is committed on its own, as soon as its handlers
        finish, so a failure while leasing the next event cannot undo it.
        """
        report = DrainReport()
        if ids is not None and not ids:
            return report
        deadline = time.monotonic() + time_budget_seconds if time_budget_seconds is not None else None
        left = None if ids is None else dict.fromkeys(ids)  # those not claimed yet, in the order given
        with self._tx.as_system() as t:
            if left is None:
                self._expire_leases(t.repo, report)
                self._dead_letter_exhausted(t.repo, report)
            else:  # other requests' events, whoever comes upon them
                for_others(partial(self._expire_leases, t.repo, report))
            event = self._claim_next(t.repo, left, leave_slow=leave_slow)
        while event is not None:
            self._handle(event, report)
            if left is not None and not left:
                break
            if deadline is not None and time.monotonic() >= deadline:
                report.budget_spent = True
                break
            with self._tx.as_system() as t:
                event = self._claim_next(t.repo, left, leave_slow=leave_slow)
        if report.budget_spent:
            logger.warning("outbox_drain_incomplete", extra={**report.counts(), "budget_seconds": time_budget_seconds})
        return report

    def dispatch(
        self,
        ids: Sequence[UUID],
        *,
        deadline: float,
        hand_over: Callable[[UUID], None] | None = None,
        for_others: ForOthers = _here,
    ) -> DrainReport:
        """The first part of the pass after a response: of the events a request recorded (``ids``), those that are not
        slow, whatever time they take; then what their handlers record, step after step, until nothing new is recorded
        or the ``deadline`` (of ``time.monotonic()``) has passed.

        It starts no slow event. A slow one that a handler records is passed to ``hand_over``, for the second part; the
        request's own slow events are the caller's to give it. An event that fails waits for ``drain-outbox``, and so
        does one that the deadline leaves.
        """
        with recorded_events() as follow_ups:
            report = self.drain(ids, leave_slow=True, for_others=for_others)
            self._follow_up(follow_ups, deadline, report, hand_over=hand_over or _leave)
        return report

    def dispatch_slow(self, ids: deque[UUID], *, deadline: float, for_others: ForOthers = _here) -> DrainReport:
        """The second part of the pass: the slow events among ``ids``, each followed by what follows from it, slow or
        not, since a chain goes on where it is. It starts none once the ``deadline`` has passed, not even the request's
        own.

        It takes each event from ``ids`` as it starts it, so other threads may add to ``ids`` and take from it
        meanwhile. One whose claim raises goes back to the front, for another thread that takes from ``ids``.
        """
        report = DrainReport()
        slow = self._handlers.slow_types()
        if not ids or not slow:
            return report
        with self._tx.as_system() as t:
            for_others(partial(self._expire_leases, t.repo, report))
        while ids and time.monotonic() < deadline:
            try:
                event_id = ids.popleft()
            except IndexError:  # another run of the second part took the last one
                break
            try:
                event = self._claim_in_time(deadline, [event_id], only_types=slow)
            except BaseException:
                ids.appendleft(event_id)  # should the claim have committed after all, the next one finds nothing
                raise
            if event is not None:
                with recorded_events() as follow_ups:
                    self._handle(event, report)
                    self._follow_up(follow_ups, deadline, report)
        return report

    def dispatch_left(
        self,
        *,
        left_after: timedelta,
        deadline: float,
        slow: bool = False,
        hand_over: Callable[[UUID], None] | None = None,
        at_most: int | None = None,
    ) -> DrainReport:
        """Dispatch what others left, and what follows from it, until nothing is left or the ``deadline`` has passed:
        the events that no worker has tried and that fell due at least ``left_after`` ago, never a retry. With
        ``at_most``, no more of them once that many events have been handled.

        With ``slow``, the slow ones (the second part), and what follows from them; without, the others (the first
        part), where a slow event that follows is passed to ``hand_over`` instead of being started.
        """
        report = DrainReport()
        types = self._handlers.slow_types()
        if slow and not types:
            return report
        only, without = (types, ()) if slow else (None, types)
        aside = None if slow else hand_over or _leave
        while time.monotonic() < deadline and (at_most is None or report.claimed < at_most):
            event = self._claim_in_time(deadline, None, left_after=left_after, only_types=only, without_types=without)
            if event is None:
                break
            with recorded_events() as follow_ups:
                self._handle(event, report)
                self._follow_up(follow_ups, deadline, report, hand_over=aside)
        return report

    def _follow_up(
        self,
        recorded: deque[RecordedEvent],
        deadline: float,
        report: DrainReport,
        *,
        hand_over: Callable[[UUID], None] | None = None,
    ) -> None:
        """Handle the events in ``recorded``, to which their own handlers add, in the order they were recorded. With
        ``hand_over``, a slow one is passed to it instead."""
        while recorded and time.monotonic() < deadline:
            event_id, event_type = recorded.popleft()
            if hand_over is not None and self._handlers.is_slow(event_type):
                hand_over(event_id)
                continue
            event = self._claim_in_time(deadline, [event_id])
            if event is not None:  # else its transaction rolled back, or another worker has it
                self._handle(event, report)

    def _claim_in_time(
        self,
        deadline: float,
        ids: Sequence[UUID] | None,
        *,
        left_after: timedelta | None = None,
        only_types: Sequence[str] | None = None,
        without_types: Sequence[str] = (),
    ) -> StoredEvent | None:
        """Lease one event of the pass in a transaction of its own, unless the ``deadline`` has passed by the time
        there is a connection for it: a thread of the pass may wait long for one (``PASS_CONNECTION_WAIT_SECONDS``)."""
        with self._tx.as_system() as t:
            if time.monotonic() >= deadline:
                return None
            since = None if left_after is None else self._clock.now() - left_after
            return self._claim(t.repo, ids, untried_since=since, only_types=only_types, without_types=without_types)

    def _handle(self, event: StoredEvent, report: DrainReport) -> None:
        """Run a leased event's handlers and commit the outcome."""
        report.claimed += 1
        if not self._handlers.knows(event.event_type):
            self._keep_unknown(event, report)
            return
        failed, put_off = self._run_handlers(event)
        with self._tx.as_system() as t:
            self._record_outcome(t.repo, event, failed, put_off, report)

    def _keep_unknown(self, event: StoredEvent, report: DrainReport) -> None:
        """Keep an event of a type that no code here declares: another release recorded it, most often a newer one that
        was rolled back. Marked processed, it would be gone. It waits without spending an attempt, and once it is too
        old to be put off it fails like any other, to end dead, where somebody sees it."""
        logger.warning("outbox_event_type_unknown", extra={"event_id": str(event.id), "event_type": event.event_type})
        with self._tx.as_system() as t:
            now = self._clock.now()
            if now - event.occurred_at <= PUT_OFF_LIMIT:
                if t.repo.put_off_outbox(event.id, event.attempts, _UNKNOWN_TYPE, now + UNKNOWN_TYPE_WAIT):
                    report.put_off += 1
                else:
                    report.superseded += 1
            elif self._fail(t.repo, event.id, event.attempts, _UNKNOWN_TYPE, report, event_type=event.event_type):
                report.failures.append(f"{event.event_type}:{event.id}")

    def _claim_next(self, store: KernelStore, left: dict[UUID, None] | None, *, leave_slow: bool) -> StoredEvent | None:
        """The next event of a drain. The job takes one that is slow only when no other is due.

        With ``left``, one of those events, which is taken out of it: asked of the first ``CLAIM_WINDOW``, then of the
        next, until one is claimed or none is left. A window with none to claim holds none for this drain.
        """
        slow = self._handlers.slow_types()
        if left is None:
            if leave_slow:
                return self._claim(store, None, without_types=slow)
            if slow:
                return self._claim(store, None, without_types=slow) or self._claim(store, None, only_types=slow)
            return self._claim(store, None)
        while left:
            window = list(islice(left, CLAIM_WINDOW))
            event = self._claim(store, window, without_types=slow if leave_slow else ())
            if event is not None:
                left.pop(event.id, None)
                return event
            for event_id in window:
                del left[event_id]
        return None

    def _claim(
        self,
        store: KernelStore,
        ids: Sequence[UUID] | None,
        *,
        untried_since: datetime | None = None,
        only_types: Sequence[str] | None = None,
        without_types: Sequence[str] = (),
    ) -> StoredEvent | None:
        events = store.claim_outbox(
            limit=1,
            now=self._clock.now(),
            lease_seconds=self._lease_seconds,
            max_attempts=self._max_attempts,
            ids=ids,
            untried_since=untried_since,
            only_types=only_types,
            without_types=without_types,
        )
        return events[0] if events else None

    def _dead_letter_exhausted(self, store: KernelStore, report: DrainReport) -> None:
        dead = store.dead_letter_exhausted_outbox(self._max_attempts, _EXPIRED_BATCH)
        if dead:
            report.dead += dead
            logger.error("outbox_events_exhausted", extra={"events": dead, "max_attempts": self._max_attempts})

    def _expire_leases(self, store: KernelStore, report: DrainReport) -> None:
        for event_id, attempt in store.expired_outbox_leases(self._clock.now(), _EXPIRED_BATCH):
            logger.warning("outbox_lease_expired", extra={"event_id": str(event_id), "attempt": attempt})
            self._fail(store, event_id, attempt, _LEASE_EXPIRED, report)

    def _run_handlers(self, event: StoredEvent) -> tuple[list[str], dict[str, datetime]]:
        """Run every handler for the event; return the names of those that failed, and of those that put it off the
        moment each named."""
        failed: list[str] = []
        put_off: dict[str, datetime] = {}
        for name, handler in self._handlers.for_type(event.event_type):
            started = time.monotonic()
            try:
                handler(event)
            except Exception as exc:
                if isinstance(exc, PutOffError) and self._clock.now() - event.occurred_at <= PUT_OFF_LIMIT:
                    put_off[name] = exc.until
                    continue
                failed.append(name)
                extra = {
                    "event_id": str(event.id),  # enough to inspect the row; the payload is never logged
                    "event_type": event.event_type,
                    "handler": name,
                    "attempt": event.attempts,
                    "duration_ms": int((time.monotonic() - started) * 1000),
                }
                # An event too old to be put off fails as one that another system let down does.
                if isinstance(exc, RetryLaterError | PutOffError):
                    logger.warning("outbox_handler_retry", extra=extra)
                else:
                    logger.exception("outbox_handler_failed", extra=extra)
        return failed, put_off

    def _record_outcome(
        self,
        store: KernelStore,
        event: StoredEvent,
        failed: list[str],
        put_off: dict[str, datetime],
        report: DrainReport,
    ) -> None:
        """A failed handler decides first, then one that put the event off; with neither, the event is processed."""
        if failed:
            error = "handlers failed: " + ", ".join(failed)
            if self._fail(store, event.id, event.attempts, error, report, event_type=event.event_type, handlers=failed):
                report.failures.append(f"{event.event_type}:{event.id}")
        elif put_off:
            now = self._clock.now()
            until = min(max(min(put_off.values()), now + PUT_OFF_SHORTEST), now + PUT_OFF_LONGEST)
            if store.put_off_outbox(event.id, event.attempts, "put off by: " + ", ".join(put_off), until):
                report.put_off += 1
            else:
                report.superseded += 1
        elif store.complete_outbox(event.id, event.attempts, self._clock.now()):
            report.processed += 1
        else:
            report.superseded += 1

    def _fail(
        self,
        store: KernelStore,
        event_id: UUID,
        attempt: int,
        error: str,
        report: DrainReport,
        *,
        event_type: str | None = None,
        handlers: Sequence[str] | None = None,
    ) -> bool:
        """Record a failed attempt: a retry after ``retry_delay``, or ``dead`` after the last attempt.

        The event's type and its failed handlers join the line that reports a dead event when the caller knows
        them: the handler path does, an expired lease only knows the event's ID.

        Returns False if the lease no longer holds the event, so nothing was recorded.
        """
        last = attempt >= self._max_attempts
        retry_at = None if last else self._clock.now() + retry_delay(attempt)
        if not store.fail_outbox(event_id, attempt, error, retry_at=retry_at):
            report.superseded += 1
            return False
        if last:
            report.dead += 1
            dead: dict[str, object] = {"event_id": str(event_id), "attempts": attempt}
            if event_type is not None:
                dead["event_type"] = event_type
            if handlers is not None:
                dead["handlers"] = list(handlers)
            logger.error("outbox_event_dead", extra=dead)
        else:
            report.retried += 1
        return True


def prune_in_batches(delete_batch: Callable[[], int], batch_size: int, time_budget_seconds: float) -> int:
    """Run ``delete_batch`` until it deletes fewer than ``batch_size`` rows or the budget is spent."""
    deadline = time.monotonic() + time_budget_seconds
    total = 0
    while True:
        deleted = delete_batch()
        total += deleted
        if deleted < batch_size or time.monotonic() >= deadline:
            return total
