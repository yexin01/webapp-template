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
left are leased, so no event runs more than ``max_attempts`` times. A retry
re-runs every handler for that event, which is why handlers must be idempotent.

A drain claims the events no worker has tried yet before the retries, each
kind in the order it fell due (``PgKernelStore.claim_outbox``; ARCH-15, decided
by the owner on 2026-12-16). No retry, not even one of an event that keeps
killing its worker, holds back a first attempt. Among the retries the due time
decides, so such an event still holds back the retries due after it, one drain
per attempt. Under a backlog of first attempts, the retries wait for it to clear.

The pass after a response (``run_pass`` in ``app.kernel.http.request_scope``)
handles the request's own events, then what their handlers record, step after
step, and then what others left: events that no worker has tried although they
have been due for longer than a request waits for a free slot. So neither a
chain of handlers nor a busy instance waits for a schedule. It leaves the
retries to ``drain-outbox``, so an event that kills its worker does not take
down one instance after another that answers requests.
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
from uuid import UUID

from app.kernel.events import (
    EventHandlers,
    RetryLaterError,  # pack:outgoing-webhooks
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
_EXPIRED_BATCH = 100  # expired leases recorded per drain; the next drain continues
_LEASE_EXPIRED = "lease expired: the worker stopped or timed out"

_recorded: contextvars.ContextVar[deque[UUID] | None] = contextvars.ContextVar("recorded_events", default=None)


@contextmanager
def recorded_events() -> Iterator[deque[UUID]]:
    """Collects the IDs of the events recorded inside the block: by a request, or by the handlers of a pass."""
    recorded: deque[UUID] = deque()
    token = _recorded.set(recorded)
    try:
        yield recorded
    finally:
        _recorded.reset(token)


def note_recorded_event(event_id: UUID) -> None:
    """Called when an event is written to the outbox, before the transaction commits: the event may never exist."""
    recorded = _recorded.get()
    if recorded is not None:
        recorded.append(event_id)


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
    failures: list[str] = field(default_factory=list)

    def counts(self) -> dict[str, int]:
        return {
            "claimed": self.claimed,
            "processed": self.processed,
            "retried": self.retried,
            "dead": self.dead,
            "superseded": self.superseded,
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

    def drain(self, ids: Sequence[UUID] | None = None, *, time_budget_seconds: float | None = None) -> DrainReport:
        """Record expired leases, then dispatch due events one at a time.

        - With ``ids`` (the first part of ``dispatch``): only those events.
        - Otherwise until no event is due or, with a time budget (the
          ``drain-outbox`` job), until the budget is spent: the report says
          so (``budget_spent``) and the drain logs ``outbox_drain_incomplete``.
          This path also dead-letters pending events that have no attempts
          left, which only happens after ``OUTBOX_MAX_ATTEMPTS`` was lowered.

        An event's outcome is committed on its own, as soon as its handlers
        finish, so a failure while leasing the next event cannot undo it.
        """
        report = DrainReport()
        if ids is not None and not ids:
            return report
        deadline = time.monotonic() + time_budget_seconds if time_budget_seconds is not None else None
        with self._tx.as_system() as t:
            self._expire_leases(t.repo, report)
            if ids is None:
                self._dead_letter_exhausted(t.repo, report)
            event = self._claim(t.repo, ids)
        while event is not None:
            self._handle(event, report)
            if ids is not None and report.claimed >= len(ids):
                break
            if deadline is not None and time.monotonic() >= deadline:
                report.budget_spent = True
                break
            with self._tx.as_system() as t:
                event = self._claim(t.repo, ids)
        if report.budget_spent:
            logger.warning("outbox_drain_incomplete", extra={**report.counts(), "budget_seconds": time_budget_seconds})
        return report

    def dispatch(self, ids: Sequence[UUID], *, deadline: float) -> DrainReport:
        """Dispatch the events a request recorded (``ids``), whatever time they take, then what their handlers record,
        step after step, until nothing new is recorded or the ``deadline`` (of ``time.monotonic()``) has passed.

        An event that fails waits for ``drain-outbox``, and so does one that the deadline leaves.
        """
        with recorded_events() as follow_ups:
            report = self.drain(ids)
            self._follow_up(follow_ups, deadline, report)
        return report

    def dispatch_left(self, *, left_after: timedelta, deadline: float) -> DrainReport:
        """Dispatch what others left, and what follows from it, until nothing is left or the ``deadline`` has passed:
        the events that no worker has tried and that fell due at least ``left_after`` ago, never a retry."""
        report = DrainReport()
        while time.monotonic() < deadline:
            with self._tx.as_system() as t:
                event = self._claim(t.repo, None, untried_since=self._clock.now() - left_after)
            if event is None:
                break
            with recorded_events() as follow_ups:
                self._handle(event, report)
                self._follow_up(follow_ups, deadline, report)
        return report

    def _follow_up(self, recorded: deque[UUID], deadline: float, report: DrainReport) -> None:
        """Handle the events in ``recorded``, to which their own handlers add, in the order they were recorded."""
        while recorded and time.monotonic() < deadline:
            with self._tx.as_system() as t:
                event = self._claim(t.repo, [recorded.popleft()])
            if event is not None:  # else its transaction rolled back, or another worker has it
                self._handle(event, report)

    def _handle(self, event: StoredEvent, report: DrainReport) -> None:
        """Run a leased event's handlers and commit the outcome."""
        report.claimed += 1
        failed = self._run_handlers(event)
        with self._tx.as_system() as t:
            self._record_outcome(t.repo, event, failed, report)

    def _claim(
        self, store: KernelStore, ids: Sequence[UUID] | None, *, untried_since: datetime | None = None
    ) -> StoredEvent | None:
        events = store.claim_outbox(
            limit=1,
            now=self._clock.now(),
            lease_seconds=self._lease_seconds,
            max_attempts=self._max_attempts,
            ids=ids,
            untried_since=untried_since,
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

    def _run_handlers(self, event: StoredEvent) -> list[str]:
        """Run every handler for the event; return the names of those that failed."""
        failed: list[str] = []
        for name, handler in self._handlers.for_type(event.event_type):
            started = time.monotonic()
            try:
                handler(event)
            # pack:outgoing-webhooks:start
            except RetryLaterError:
                logger.warning(
                    "outbox_handler_retry",
                    extra={
                        "event_id": str(event.id),
                        "event_type": event.event_type,
                        "handler": name,
                        "attempt": event.attempts,
                        "duration_ms": int((time.monotonic() - started) * 1000),
                    },
                )
                failed.append(name)
            # pack:outgoing-webhooks:end
            except Exception:
                # Never log the payload; the event ID is enough to inspect the row.
                logger.exception(
                    "outbox_handler_failed",
                    extra={
                        "event_id": str(event.id),
                        "event_type": event.event_type,
                        "handler": name,
                        "attempt": event.attempts,
                        "duration_ms": int((time.monotonic() - started) * 1000),
                    },
                )
                failed.append(name)
        return failed

    def _record_outcome(self, store: KernelStore, event: StoredEvent, failed: list[str], report: DrainReport) -> None:
        if not failed:
            if store.complete_outbox(event.id, event.attempts, self._clock.now()):
                report.processed += 1
            else:
                report.superseded += 1
            return
        error = "handlers failed: " + ", ".join(failed)
        if self._fail(store, event.id, event.attempts, error, report, event_type=event.event_type, handlers=failed):
            report.failures.append(f"{event.event_type}:{event.id}")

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
