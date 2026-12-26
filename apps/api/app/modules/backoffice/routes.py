"""The operators' console over HTTP: read-only, for operators, and a 404 for everyone else.

What an operator then does about it stays on the command line (``python -m app.cli outbox``).
"""

# No ``from __future__ import annotations`` here: FastAPI must evaluate the
# dependency aliases defined inside the router factory at definition time.

import logging
from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Self
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from app.kernel.authorization import Access
from app.kernel.errors import NotFoundError
from app.kernel.http.admission import Admission as RequestAdmission
from app.kernel.http.auth import AuthDeps, requires
from app.kernel.http.schemas import errors
from app.kernel.pagination import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE, decode_cursor, encode_cursor
from app.kernel.tenancy import TenantContext
from app.modules.backoffice.domain import (
    DeadEvent,
    EventState,
    FailureClass,
    JobReport,
    JobState,
    MigrationReport,
    MigrationState,
    OutboxSummary,
)
from app.modules.backoffice.service import BackofficeService

logger = logging.getLogger(__name__)

Limit = Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)]
Cursor = Annotated[str | None, Query(max_length=200)]


class BackofficeStateCount(BaseModel):
    state: EventState
    events: int
    more: bool = Field(description="Counting stopped there: there are this many events or more")


class BackofficeTypeCount(BaseModel):
    event_type: str
    pending: int
    leased: int
    processed: int
    dead: int


class BackofficeOutbox(BaseModel):
    states: list[BackofficeStateCount]
    types: list[BackofficeTypeCount]
    oldest_pending_at: datetime | None = Field(description="When the oldest pending event occurred")
    oldest_pending_age_seconds: int | None

    @classmethod
    def from_summary(cls, summary: OutboxSummary) -> Self:
        return cls(
            states=[BackofficeStateCount(state=s.state, events=s.events, more=s.more) for s in summary.states],
            types=[
                BackofficeTypeCount(
                    event_type=t.event_type,
                    pending=t.pending,
                    leased=t.leased,
                    processed=t.processed,
                    dead=t.dead,
                )
                for t in summary.types
            ],
            oldest_pending_at=summary.oldest_pending_at,
            oldest_pending_age_seconds=summary.oldest_pending_age_seconds,
        )


class BackofficeDeadEvent(BaseModel):
    id: UUID
    event_type: str
    attempts: int
    occurred_at: datetime
    due_at: datetime = Field(description="When its last attempt fell due")
    failure: FailureClass | None = Field(description="The class of its last failure, never the failure's text")
    handlers: list[str] = Field(description="The handlers that failed, by the names this release registers")

    @classmethod
    def from_event(cls, event: DeadEvent) -> Self:
        return cls(
            id=event.id,
            event_type=event.event_type,
            attempts=event.attempts,
            occurred_at=event.occurred_at,
            due_at=event.due_at,
            failure=event.failure.kind if event.failure else None,
            handlers=list(event.failure.handlers) if event.failure else [],
        )


class BackofficeDeadEventPage(BaseModel):
    items: list[BackofficeDeadEvent]
    next_cursor: str | None


class BackofficeJob(BaseModel):
    name: str
    description: str
    schedule: str = Field(description="Five-field cron expression, UTC")
    state: JobState = Field(description="How its last run ended, or that there is none")
    started_at: datetime | None
    ended_at: datetime | None
    error_type: str | None = Field(description="The class of what the last run raised, never its message")
    error_code: str | None

    @classmethod
    def from_report(cls, report: JobReport) -> Self:
        return cls(
            name=report.name,
            description=report.description,
            schedule=report.schedule,
            state=report.state,
            started_at=report.started_at,
            ended_at=report.ended_at,
            error_type=report.error_type,
            error_code=report.error_code,
        )


class BackofficeJobs(BaseModel):
    items: list[BackofficeJob]


class BackofficeMigration(BaseModel):
    version: str
    state: MigrationState
    applied_at: datetime | None


class BackofficeMigrations(BaseModel):
    files_present: bool = Field(description="Whether this deployment carries the migration files")
    pending: int | None = Field(description="Migrations not applied yet; null where the files are not there")
    items: list[BackofficeMigration]

    @classmethod
    def from_report(cls, report: MigrationReport) -> Self:
        return cls(
            files_present=report.files_present,
            pending=report.pending,
            items=[
                BackofficeMigration(version=m.version, state=m.state, applied_at=m.applied_at)
                for m in report.migrations
            ],
        )


class Admission(RequestAdmission):
    """The gate of the console's reads (``kernel.http.admission``), of the same size and wait as request transactions
    (``module.py``).

    Each read is a short system transaction of its own, so no request-scoped one admits it. Without a gate, each of a
    burst would wait for a worker connection on a request thread, and those past the places to wait would be refused.
    """

    def __init__(self, places: int, wait_seconds: float) -> None:
        super().__init__(
            places,
            wait_seconds,
            timeout_event="backoffice_admission_timeout",
            busy_message="The server is busy. Try again shortly.",
            log=logger,
        )


def build_router(
    service: BackofficeService,
    auth: AuthDeps,
    may_use_operator_tools: Callable[[TenantContext], bool],
    admission: Admission,
) -> APIRouter:
    # The token is verified before a request takes its place.
    router = APIRouter(
        prefix="/backoffice",
        tags=["backoffice"],
        dependencies=[Depends(auth.authenticate), Depends(admission.place, scope="function")],
    )
    Personal = Annotated[TenantContext, Depends(auth.personal)]

    def operator(ctx: Personal) -> TenantContext:
        # A dependency, so that it refuses before any input is judged: whoever may not use the console gets the 404 a
        # missing route gets, whatever they send.
        if not may_use_operator_tools(ctx):
            raise NotFoundError()
        return ctx

    Operator = Annotated[TenantContext, Depends(operator)]
    reading = errors(401, 403, 404, 503)
    only_operators = requires(Access.OPERATOR)

    @router.get("/outbox", responses=reading, dependencies=[only_operators])
    def get_outbox_counts(ctx: Operator) -> BackofficeOutbox:
        """The outbox's events by state and type, and how old the oldest pending one is. Operators only."""
        return BackofficeOutbox.from_summary(service.outbox())

    @router.get("/outbox/dead-events", responses=errors(400, 401, 403, 404, 503), dependencies=[only_operators])
    def list_dead_events(
        ctx: Operator, limit: Limit = DEFAULT_PAGE_SIZE, cursor: Cursor = None
    ) -> BackofficeDeadEventPage:
        """The outbox's dead events, the most recent first, without their payloads. Operators only."""
        events = service.dead_events(limit, decode_cursor(cursor))
        last = events[-1] if len(events) == limit else None
        return BackofficeDeadEventPage(
            items=[BackofficeDeadEvent.from_event(event) for event in events],
            next_cursor=encode_cursor(last.occurred_at, last.id) if last else None,
        )

    @router.get("/job-runs", responses=reading, dependencies=[only_operators])
    def list_job_outcomes(ctx: Operator) -> BackofficeJobs:
        """Each registered job, with its schedule and how its last run ended. Operators only."""
        return BackofficeJobs(items=[BackofficeJob.from_report(report) for report in service.jobs()])

    @router.get("/migrations", responses=reading, dependencies=[only_operators])
    def list_migrations(ctx: Operator) -> BackofficeMigrations:
        """The migrations the database applied against those this deployment carries. Operators only."""
        return BackofficeMigrations.from_report(service.migrations())

    return router
