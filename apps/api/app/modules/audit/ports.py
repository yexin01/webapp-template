"""What the service needs from storage."""

from __future__ import annotations

from typing import Protocol

from app.kernel.tenancy import TenantContext
from app.modules.audit.domain import Entry, Filters, Position


class AuditRepository(Protocol):
    def entries(self, ctx: TenantContext, filters: Filters, after: Position | None, limit: int) -> list[Entry]:
        """The context's entries that pass ``filters``, newest first, older than ``after``, as the rows hold them: an
        organization's in its context, the caller's own of no organization in the personal one."""
        ...
