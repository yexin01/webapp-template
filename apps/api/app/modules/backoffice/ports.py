"""What the operators' console reads and writes, and what it asks of the deployment it runs in."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Protocol
from uuid import UUID

from app.kernel.pagination import PageCursor
from app.modules.backoffice.domain import EventGroup, RunRecord, StoredDeadEvent


class BackofficeRepository(Protocol):
    """Run as system work: the worker role, which reads the outbox. No method reads an event's payload."""

    def outbox_groups(self, cap: int) -> list[EventGroup]:
        """The events by state and type, of at most ``cap`` of each state: the pending oldest first."""
        ...

    def dead_events(self, limit: int, after: PageCursor | None) -> list[StoredDeadEvent]:
        """Dead events, the most recent first, after ``after`` (its ``created_at`` is when the event occurred)."""
        ...

    def retry_dead(self, ids: Sequence[UUID], now: datetime) -> list[StoredDeadEvent]:
        """Make those of ``ids`` that are dead pending again, due at ``now`` with no attempt made, and give them as
        they were before."""
        ...

    def job_started(self, name: str, started_at: datetime, *, stale_after: datetime) -> None:
        """Record that a run of ``name`` started at ``started_at``. A stored run that started later is kept, since it is
        the later one of two that ran at once, unless it started after ``stale_after``: no run that is going can have
        started that far ahead, so a wrong clock wrote it."""
        ...

    def job_ended(
        self,
        name: str,
        started_at: datetime,
        *,
        ended_at: datetime,
        outcome: str,
        error_type: str | None,
        error_code: str | None,
    ) -> None:
        """Record how the run that started at ``started_at`` ended; nothing when a later run has started since."""
        ...

    def job_runs(self, names: Sequence[str]) -> list[RunRecord]:
        """The last recorded run of each of ``names`` that has one."""
        ...

    def applied_migrations(self) -> dict[str, datetime]:
        """The versions the database applied, and when."""
        ...


class ReleaseMigrations(Protocol):
    def versions(self) -> list[str] | None:
        """The versions of the migration files this deployment carries, or None where it carries none."""
        ...
