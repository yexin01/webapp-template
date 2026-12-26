"""What the operators' console shows: the outbox, the jobs and the migrations, and never a tenant's data.

Everything it says about a failure is a value of its own: a class of failure, the names of handlers this release
registers, an exception's class and an application error's code. Text that a failure carried is none of them, since
it may hold what a tenant typed or what a provider answered.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from uuid import UUID

# How many events of one state are counted. Counting stops there, so a large outbox costs no more than this.
OUTBOX_COUNT_CAP = 10_000
# How many dead events one command puts back.
MAX_RETRIED_AT_ONCE = 100
# An exception's class or an error's code. The table that stores them accepts no other text.
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_.]{0,79}")


class EventState(StrEnum):
    PENDING = "pending"
    LEASED = "leased"  # a worker holds it: app.outbox calls this ``processing``
    PROCESSED = "processed"
    DEAD = "dead"


_STATES = {"pending": EventState.PENDING, "processing": EventState.LEASED, "processed": EventState.PROCESSED,
           "dead": EventState.DEAD}  # fmt: skip


@dataclass(frozen=True, slots=True)
class EventGroup:
    """The events of one state and type among those counted."""

    status: str
    event_type: str
    events: int
    first_occurred_at: datetime


@dataclass(frozen=True, slots=True)
class StateCount:
    state: EventState
    events: int
    # Counting stopped at the cap: there are this many or more, and so may be each type's share.
    more: bool


@dataclass(frozen=True, slots=True)
class TypeCount:
    event_type: str
    pending: int
    leased: int
    processed: int
    dead: int


@dataclass(frozen=True, slots=True)
class OutboxSummary:
    states: tuple[StateCount, ...]
    types: tuple[TypeCount, ...]
    oldest_pending_at: datetime | None
    oldest_pending_age_seconds: int | None


def summarize(groups: Iterable[EventGroup], now: datetime, cap: int) -> OutboxSummary:
    """The counts by state and by type, from groups that count at most ``cap`` events of each state.

    The oldest pending event is exact whatever the cap: the pending events are counted oldest first.
    """
    counted: dict[str, dict[EventState, int]] = {}
    oldest: datetime | None = None
    for group in groups:
        state = _STATES[group.status]
        counted.setdefault(group.event_type, {})[state] = group.events
        if state is EventState.PENDING and (oldest is None or group.first_occurred_at < oldest):
            oldest = group.first_occurred_at
    totals = {state: sum(by_state.get(state, 0) for by_state in counted.values()) for state in EventState}
    return OutboxSummary(
        states=tuple(StateCount(state, totals[state], totals[state] >= cap) for state in EventState),
        types=tuple(
            TypeCount(
                event_type,
                pending=by_state.get(EventState.PENDING, 0),
                leased=by_state.get(EventState.LEASED, 0),
                processed=by_state.get(EventState.PROCESSED, 0),
                dead=by_state.get(EventState.DEAD, 0),
            )
            for event_type, by_state in sorted(counted.items())
        ),
        oldest_pending_at=oldest,
        oldest_pending_age_seconds=None if oldest is None else max(0, int((now - oldest).total_seconds())),
    )


class FailureClass(StrEnum):
    HANDLER_FAILED = "handler_failed"
    LEASE_EXPIRED = "lease_expired"  # the worker stopped or timed out before it recorded an outcome
    UNKNOWN_EVENT_TYPE = "unknown_event_type"  # no code of the release declares the type
    ATTEMPTS_EXHAUSTED = "attempts_exhausted"  # OUTBOX_MAX_ATTEMPTS was lowered below the attempts made
    OTHER = "other"


@dataclass(frozen=True, slots=True)
class Failure:
    kind: FailureClass
    # The handlers that failed, of those this release registers for the event's type.
    handlers: tuple[str, ...] = ()


# What app.kernel.application.outbox and the store write in app.outbox.last_error, matched whole. The tests drive the
# dispatcher to write each one, so a change of the wording there fails here rather than turn every failure into OTHER.
_MESSAGES = {
    "lease expired: the worker stopped or timed out": FailureClass.LEASE_EXPIRED,
    "no code of this release declares the event type": FailureClass.UNKNOWN_EVENT_TYPE,
    "no attempts left: OUTBOX_MAX_ATTEMPTS is lower than the attempts already made": FailureClass.ATTEMPTS_EXHAUSTED,
}
_HANDLERS_FAILED = "handlers failed: "


def classify_failure(last_error: str | None, registered: Collection[str]) -> Failure | None:
    """The class of a dead event's last failure. Nothing of ``last_error`` itself is kept: of a list of handlers, only
    the names that are in ``registered``, and of any other text, that it is ``OTHER``."""
    if last_error is None:
        return None
    if last_error.startswith(_HANDLERS_FAILED):
        named = last_error.removeprefix(_HANDLERS_FAILED).split(", ")
        return Failure(FailureClass.HANDLER_FAILED, tuple(name for name in named if name in registered))
    return Failure(_MESSAGES.get(last_error, FailureClass.OTHER))


@dataclass(frozen=True, slots=True)
class StoredDeadEvent:
    """A dead event as the repository reads it: without its payload, which the console never reads."""

    id: UUID
    event_type: str
    attempts: int
    occurred_at: datetime
    due_at: datetime
    last_error: str | None


@dataclass(frozen=True, slots=True)
class DeadEvent:
    id: UUID
    event_type: str
    attempts: int
    occurred_at: datetime
    # When the last attempt fell due.
    due_at: datetime
    failure: Failure | None


@dataclass(frozen=True, slots=True)
class RetryResult:
    # As they were before: what the retry clears from the row (their attempts and failure) is kept only here.
    retried: tuple[DeadEvent, ...]
    # Asked for, and not put back: no such event, or one that is not dead.
    not_dead: tuple[UUID, ...]


class JobState(StrEnum):
    NEVER = "never"  # no run was recorded
    RUNNING = "running"
    UNFINISHED = "unfinished"  # started, and no end after longer than a run may take: it was stopped
    SUCCEEDED = "succeeded"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class RunRecord:
    """The last run of a job as it is stored."""

    name: str
    started_at: datetime
    ended_at: datetime | None
    outcome: str | None
    error_type: str | None
    error_code: str | None


@dataclass(frozen=True, slots=True)
class JobReport:
    name: str
    description: str
    schedule: str
    state: JobState
    started_at: datetime | None = None
    ended_at: datetime | None = None
    error_type: str | None = None
    error_code: str | None = None


def identifier(value: str | None) -> str | None:
    """``value`` where it is an identifier, and None for any other text."""
    return value if value is not None and _IDENTIFIER.fullmatch(value) else None


def job_state(run: RunRecord | None, now: datetime, longest_run: timedelta) -> JobState:
    if run is None:
        return JobState.NEVER
    if run.outcome is None:
        return JobState.RUNNING if now - run.started_at < longest_run else JobState.UNFINISHED
    return JobState.SUCCEEDED if run.outcome == "succeeded" else JobState.FAILED


class MigrationState(StrEnum):
    APPLIED = "applied"
    PENDING = "pending"  # the release carries it, and the database has not applied it
    NOT_IN_RELEASE = "not_in_release"  # applied, by a release that carries a file this one does not


@dataclass(frozen=True, slots=True)
class MigrationRow:
    version: str
    state: MigrationState
    applied_at: datetime | None


@dataclass(frozen=True, slots=True)
class MigrationReport:
    # Whether this deployment carries the migration files, which says what the release expects the database to have.
    files_present: bool
    # How many of them are not applied; None where the files are not there to tell.
    pending: int | None
    migrations: tuple[MigrationRow, ...]  # newest first


def compare_migrations(applied: Mapping[str, datetime], release: Sequence[str] | None) -> MigrationReport:
    """What the database applied against what the release carries (``None``: it carries no files)."""
    carried = None if release is None else set(release)
    rows = [
        MigrationRow(
            version,
            MigrationState.APPLIED if carried is None or version in carried else MigrationState.NOT_IN_RELEASE,
            applied_at,
        )
        for version, applied_at in applied.items()
    ]
    pending = [] if carried is None else sorted(carried - set(applied))
    rows += [MigrationRow(version, MigrationState.PENDING, None) for version in pending]
    return MigrationReport(
        files_present=release is not None,
        pending=None if release is None else len(pending),
        migrations=tuple(sorted(rows, key=lambda row: row.version, reverse=True)),
    )
