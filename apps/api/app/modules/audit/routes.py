"""The audit log's endpoints: your own entries of your personal context, and an organization's for its admins."""

# No ``from __future__ import annotations`` here: FastAPI must evaluate the dependency aliases defined inside the
# router factory at definition time.

from datetime import datetime
from typing import Annotated, Any, Self
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import AwareDatetime, BaseModel, Field

from app.kernel.http.auth import AuthDeps, requires
from app.kernel.http.schemas import StrictInput, errors
from app.kernel.pagination import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE
from app.kernel.request_context import request_id_var
from app.kernel.tenancy import TenantContext
from app.modules.audit.domain import (
    AUDIT_EXPORT,
    AUDIT_READ,
    AuditExportFormat,
    AuditOutcome,
    Entry,
    Filters,
    decode_position,
    encode_position,
)
from app.modules.audit.service import AuditService

_NO_NUL = r"^[^\x00]*$"  # PostgreSQL text cannot hold U+0000: a filter with one is invalid input, not a 500
Limit = Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)]
Cursor = Annotated[str | None, Query(max_length=200)]


class AuditLogEntry(BaseModel):
    # The entry's number, as text: a page's items are told apart by it.
    id: str
    occurred_at: datetime
    # The internal ID of the user who did it; null when none did (an operator's command) or once that user is gone.
    actor_user_id: UUID | None
    # Whether that user is you.
    you: bool
    action: str
    target_type: str | None
    target_id: str | None
    outcome: AuditOutcome
    request_id: str | None
    # Whether someone acted for the user when they did it.
    impersonated: bool

    @classmethod
    def from_record(cls, record: Entry, reader: UUID) -> Self:
        return cls(
            id=str(record.id),
            occurred_at=record.occurred_at,
            actor_user_id=record.actor_user_id,
            you=record.actor_user_id == reader,
            action=record.action,
            target_type=record.target_type,
            target_id=record.target_id,
            outcome=record.outcome,
            request_id=record.request_id,
            impersonated=record.impersonated,
        )


class AuditLogPage(BaseModel):
    items: list[AuditLogEntry]
    next_cursor: str | None


class AuditLogExportRequest(StrictInput):
    format: AuditExportFormat
    action: str | None = Field(default=None, min_length=1, max_length=200)
    actor: UUID | None = None
    target_type: str | None = Field(default=None, min_length=1, max_length=200)
    outcome: AuditOutcome | None = None
    # From this time on; 31 days before "until" when left out.
    since: AwareDatetime | None = None
    # Up to this time, itself left out; now when left out.
    until: AwareDatetime | None = None
    # next_cursor of the part before, to go on where it ended.
    cursor: str | None = Field(default=None, max_length=200)


class AuditLogExport(BaseModel):
    format: AuditExportFormat
    # A name for the file the content makes.
    filename: str
    # CSV with a header line, or JSON Lines: the entries, newest first.
    content: str
    entries: int
    # Whether the range holds more entries than this part: send the request again with next_cursor, and since and
    # until as given here.
    more: bool
    next_cursor: str | None
    since: datetime
    until: datetime


async def _filters(
    action: Annotated[str | None, Query(min_length=1, max_length=200, pattern=_NO_NUL)] = None,
    actor: Annotated[UUID | None, Query(description="The internal ID of the user who did it")] = None,
    target_type: Annotated[str | None, Query(min_length=1, max_length=200, pattern=_NO_NUL)] = None,
    outcome: AuditOutcome | None = None,
    since: Annotated[AwareDatetime | None, Query(description="From this time on")] = None,
    until: Annotated[AwareDatetime | None, Query(description="Up to this time, itself left out")] = None,
) -> Filters:
    return Filters(action, actor, target_type, outcome, since, until)


def build_router(service: AuditService, auth: AuthDeps, request_transaction: Any, write_limit: Any) -> APIRouter:
    # Database-only: each request is one request-scoped transaction. An export is a POST, so it is counted as a write.
    router = APIRouter(
        tags=["audit log"],
        dependencies=[Depends(auth.authenticate), Depends(request_transaction, scope="function"), write_limit],
    )
    Personal = Annotated[TenantContext, Depends(auth.personal)]
    Organization = Annotated[TenantContext, Depends(auth.organization)]
    Wanted = Annotated[Filters, Depends(_filters)]

    def page(ctx: TenantContext, wanted: Filters, limit: int, cursor: str | None) -> AuditLogPage:
        found = service.page(ctx, wanted, decode_position(cursor), limit)
        return AuditLogPage(
            items=[AuditLogEntry.from_record(entry, ctx.user_id) for entry in found.entries],
            next_cursor=encode_position(found.next) if found.next else None,
        )

    def export(ctx: TenantContext, body: AuditLogExportRequest) -> AuditLogExport:
        filters = Filters(body.action, body.actor, body.target_type, body.outcome, body.since, body.until)
        done = service.export(ctx, body.format, filters, decode_position(body.cursor), request_id_var.get())
        return AuditLogExport(
            format=done.format,
            filename=done.filename,
            content=done.content,
            entries=done.entries,
            more=done.next is not None,
            next_cursor=encode_position(done.next) if done.next else None,
            since=done.since,
            until=done.until,
        )

    # Each handler's name is its operation ID in the OpenAPI document, and its docstring the operation's description.
    @router.get("/audit-log", responses=errors(400, 401, 403, 503), dependencies=[requires(AUDIT_READ)])
    def list_audit_log(
        ctx: Personal, wanted: Wanted, limit: Limit = DEFAULT_PAGE_SIZE, cursor: Cursor = None
    ) -> AuditLogPage:
        """Your own entries of your personal context, newest first, one page at a time."""
        return page(ctx, wanted, limit, cursor)

    @router.post("/audit-log/export", responses=errors(400, 401, 403, 429, 503), dependencies=[requires(AUDIT_EXPORT)])
    def export_audit_log(body: AuditLogExportRequest, ctx: Personal) -> AuditLogExport:
        """Export your own entries of your personal context as CSV or JSON Lines: at most 31 days and 10,000 entries a
        time, at most 10 times an hour. The export is recorded in the log."""
        return export(ctx, body)

    @router.get(
        "/orgs/{org_id}/audit-log", responses=errors(400, 401, 403, 404, 503), dependencies=[requires(AUDIT_READ)]
    )
    def list_org_audit_log(
        ctx: Organization, wanted: Wanted, limit: Limit = DEFAULT_PAGE_SIZE, cursor: Cursor = None
    ) -> AuditLogPage:
        """The organization's entries, newest first, one page at a time. Administrators only."""
        return page(ctx, wanted, limit, cursor)

    @router.post(
        "/orgs/{org_id}/audit-log/export",
        responses=errors(400, 401, 403, 404, 429, 503),
        dependencies=[requires(AUDIT_EXPORT)],
    )
    def export_org_audit_log(body: AuditLogExportRequest, ctx: Organization) -> AuditLogExport:
        """Export the organization's entries as CSV or JSON Lines: at most 31 days and 10,000 entries a time, at most
        10 times an hour. Administrators only. The export is recorded in the log."""
        return export(ctx, body)

    return router
