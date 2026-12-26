"""Reads the audit log, and exports it (AUD-01 to AUD-07).

A read writes nothing. An export is an action of its own: it is counted per user and hour, checked again inside its
transaction under a lock on the caller's membership, and audited, done or refused, in either context (AUD-05).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime

from app.kernel.application.rate_limit import RateLimiter
from app.kernel.application.tenant_writes import require_member
from app.kernel.authorization import authorize, is_allowed
from app.kernel.errors import DomainError, ForbiddenError, NotFoundError
from app.kernel.ports import AuditEntry, Clock, Transactions
from app.kernel.tenancy import TenantContext
from app.modules.audit import domain
from app.modules.audit.domain import (
    AUDIT_EXPORT,
    AUDIT_READ,
    AuditExportFormat,
    Entry,
    Filters,
    Position,
    export_range,
    render,
    shown,
)
from app.modules.audit.ports import AuditRepository

_TARGET = "audit_log"
_HOUR = 60 * 60


@dataclass(frozen=True, slots=True)
class Page:
    entries: list[Entry]
    next: Position | None


@dataclass(frozen=True, slots=True)
class Export:
    format: AuditExportFormat
    filename: str
    content: str
    entries: int
    since: datetime
    until: datetime
    # Where the next part starts, when the range holds more than this one.
    next: Position | None


class AuditService:
    def __init__(self, *, tx: Transactions[AuditRepository], limiter: RateLimiter, clock: Clock) -> None:
        self._tx = tx
        self._limiter = limiter
        self._clock = clock

    def page(self, ctx: TenantContext, filters: Filters, after: Position | None, limit: int) -> Page:
        authorize(ctx, AUDIT_READ)
        with self._tx.as_tenant(ctx) as t:
            found = t.repo.entries(ctx, filters, after, limit + 1)
        return Page([shown(entry) for entry in found[:limit]], _next(found, limit))

    def export(
        self,
        ctx: TenantContext,
        export_format: AuditExportFormat,
        filters: Filters,
        after: Position | None,
        request_id: str | None,
    ) -> Export:
        since, until = export_range(filters.since, filters.until, self._clock.now())
        # An end the caller did not give bounds nothing: the database's clock, which dates the entries, may be ahead.
        bounded = replace(filters, since=since)
        if is_allowed(ctx, AUDIT_EXPORT):  # who may not is refused and audited below, and counted as any write
            self._limiter.hit(f"audit-export:{ctx.user_id}", domain.EXPORTS_PER_HOUR, _HOUR)
        refusal: DomainError | None = None
        with self._tx.as_tenant(ctx) as t:
            try:
                require_member(t, ctx, AUDIT_EXPORT)
            except (ForbiddenError, NotFoundError) as error:
                refusal = error
                t.audit(_entry(ctx, export_format, "denied", request_id))
            else:
                found = t.repo.entries(ctx, bounded, after, domain.EXPORT_MAX_ENTRIES + 1)
                content, count = render(export_format, [shown(entry) for entry in found])
                t.audit(_entry(ctx, export_format, "succeeded", request_id))
        if refusal is not None:
            raise refusal  # once the block has ended, so that the denial's entry is committed
        filename = f"audit-log-{since.date().isoformat()}-{until.date().isoformat()}.{export_format.value}"
        return Export(export_format, filename, content, count, since, until, _next(found, count))


def _next(found: list[Entry], count: int) -> Position | None:
    """Where the next page starts, when ``found`` holds more than the ``count`` answered."""
    if len(found) <= count:
        return None
    last = found[count - 1]
    return Position(last.occurred_at, last.id)


def _entry(ctx: TenantContext, export_format: AuditExportFormat, outcome: str, request_id: str | None) -> AuditEntry:
    # On what: the format asked for. What the export held is not stored: nothing is kept that was not kept before.
    return AuditEntry(ctx.user_id, ctx.org_id, AUDIT_EXPORT.name, _TARGET, export_format.value, outcome, request_id)
