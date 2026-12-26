"""The console's use cases: read the outbox, the jobs and the migrations, put dead events back, and keep how each job
last ran. All of it is system work, run as the worker role. Who may call it is decided by the caller: the routes apply
the operator policy, and the command line is for whoever holds the database.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from datetime import timedelta
from uuid import UUID

from app.kernel.application.job_guard import LEASE_SECONDS
from app.kernel.errors import DomainError
from app.kernel.events import EventHandlers
from app.kernel.jobs import JobRegistry, RunEnded
from app.kernel.pagination import PageCursor
from app.kernel.ports import AuditEntry, Clock, Transactions
from app.modules.backoffice.domain import (
    OUTBOX_COUNT_CAP,
    DeadEvent,
    JobReport,
    MigrationReport,
    OutboxSummary,
    RetryResult,
    StoredDeadEvent,
    classify_failure,
    compare_migrations,
    identifier,
    job_state,
    summarize,
)
from app.modules.backoffice.ports import BackofficeRepository, ReleaseMigrations

logger = logging.getLogger(__name__)

# A run over HTTP lives no longer than the guard's lease (``app.kernel.application.job_guard``), so one with no end
# after that was stopped.
_LONGEST_RUN = timedelta(seconds=LEASE_SECONDS)
_RETRY_ACTION = "outbox:retry"


class BackofficeService:
    def __init__(
        self,
        tx: Transactions[BackofficeRepository],
        clock: Clock,
        *,
        jobs: JobRegistry,
        handlers: EventHandlers,
        release: ReleaseMigrations,
    ) -> None:
        self._tx = tx
        self._clock = clock
        self._jobs = jobs
        self._handlers = handlers
        self._release = release

    def outbox(self) -> OutboxSummary:
        with self._tx.as_system() as t:
            groups = t.repo.outbox_groups(OUTBOX_COUNT_CAP)
        return summarize(groups, self._clock.now(), OUTBOX_COUNT_CAP)

    def dead_events(self, limit: int, after: PageCursor | None) -> list[DeadEvent]:
        with self._tx.as_system() as t:
            stored = t.repo.dead_events(limit, after)
        return [self._described(event) for event in stored]

    def retry(self, ids: Sequence[UUID]) -> RetryResult:
        """Put dead events back: each is pending again, due now, with all its attempts, and every handler of it runs
        again. Each is audited with the change (ADM-01); nobody is signed in on the command line, so no actor."""
        wanted = list(dict.fromkeys(ids))
        with self._tx.as_system() as t:
            retried = t.repo.retry_dead(wanted, self._clock.now())
            for event in retried:
                t.audit(AuditEntry(None, None, _RETRY_ACTION, "outbox_event", str(event.id), "succeeded", None))
        described = tuple(map(self._described, retried))
        for event in described:
            logger.info(
                "outbox_event_retried",
                extra={
                    "event_id": str(event.id),
                    "event_type": event.event_type,
                    "attempts": event.attempts,
                    "failure": event.failure.kind if event.failure else None,
                    "handlers": list(event.failure.handlers) if event.failure else [],
                },
            )
        back = {event.id for event in described}
        return RetryResult(described, tuple(event_id for event_id in wanted if event_id not in back))

    def _described(self, event: StoredDeadEvent) -> DeadEvent:
        """``event`` as it may be shown: of the failure it stored, a class and the handlers this release registers."""
        registered = [name for name, _ in self._handlers.for_type(event.event_type)]
        return DeadEvent(
            event.id,
            event.event_type,
            event.attempts,
            event.occurred_at,
            event.due_at,
            classify_failure(event.last_error, registered),
        )

    def jobs(self) -> list[JobReport]:
        """Each registered job, with how it last ran."""
        jobs = self._jobs.all()
        with self._tx.as_system() as t:
            runs = {run.name: run for run in t.repo.job_runs([job.name for job in jobs])}
        now = self._clock.now()
        reports = []
        for job in jobs:
            run = runs.get(job.name)
            reports.append(
                JobReport(
                    job.name,
                    job.description,
                    job.schedule,
                    job_state(run, now, _LONGEST_RUN),
                    started_at=run.started_at if run else None,
                    ended_at=run.ended_at if run else None,
                    error_type=identifier(run.error_type) if run else None,
                    error_code=identifier(run.error_code) if run else None,
                )
            )
        return reports

    def migrations(self) -> MigrationReport:
        release = self._release.versions()
        with self._tx.as_system() as t:
            applied = t.repo.applied_migrations()
        return compare_migrations(applied, release)

    def started(self, name: str) -> RunEnded:
        """The kernel's ``JobRecorder``: keep when the run of ``name`` started, and then how it ended."""
        started_at = self._clock.now()
        stale_after = started_at + _LONGEST_RUN
        self._record(name, lambda repo: repo.job_started(name, started_at, stale_after=stale_after))

        def ended(error: Exception | None) -> None:
            self._record(
                name,
                lambda repo: repo.job_ended(
                    name,
                    started_at,
                    ended_at=self._clock.now(),
                    outcome="succeeded" if error is None else "failed",
                    error_type=None if error is None else identifier(type(error).__name__),
                    error_code=identifier(error.code) if isinstance(error, DomainError) else None,
                ),
            )

        return ended

    def _record(self, name: str, write: Callable[[BackofficeRepository], None]) -> None:
        try:
            with self._tx.as_system() as t:
                write(t.repo)
        except Exception as error:  # noqa: BLE001 - a run is never failed for its record, and only the type is logged
            logger.warning("job_record_failed", extra={"job": name, "error_type": type(error).__name__})
