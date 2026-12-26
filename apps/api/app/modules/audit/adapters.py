"""PostgreSQL adapter for reading the audit log.

Row-level security limits the request role to what the context may read (the pack's migration); the filter on the
context here is a second, independent guard, and lets a page walk its index (DB-02). All values are bound parameters.
"""

from __future__ import annotations

from typing import Any

import psycopg
from psycopg.rows import dict_row

from app.kernel.tenancy import ContextKind, TenantContext
from app.modules.audit.domain import AuditOutcome, Entry, Filters, Position

# Who acted for the user is not read: only that someone did (ADM-03).
_COLUMNS = """id, occurred_at, actor_user_id, action, target_type, target_id, outcome, request_id,
    impersonator_clerk_id IS NOT NULL AS impersonated"""


class PgAuditRepository:
    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn

    def entries(self, ctx: TenantContext, filters: Filters, after: Position | None, limit: int) -> list[Entry]:
        if ctx.kind is ContextKind.ORGANIZATION:
            clauses = ["org_id = %(org)s"]
        else:
            clauses = ["org_id IS NULL", "actor_user_id = %(user)s"]
        values: dict[str, Any] = {"org": ctx.org_id, "user": ctx.user_id, "limit": limit}
        for clause, name, value in (
            ("action = %(action)s", "action", filters.action),
            ("actor_user_id = %(actor)s", "actor", filters.actor),
            ("target_type = %(target_type)s", "target_type", filters.target_type),
            ("outcome = %(outcome)s", "outcome", filters.outcome),
            ("occurred_at >= %(since)s", "since", filters.since),
            ("occurred_at < %(until)s", "until", filters.until),
        ):
            if value is not None:
                clauses.append(clause)
                values[name] = value
        if after is not None:
            clauses.append("(occurred_at, id) < (%(after_at)s, %(after_id)s)")
            values |= {"after_at": after.occurred_at, "after_id": after.id}
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                f"SELECT {_COLUMNS} FROM app.audit_log WHERE {' AND '.join(clauses)} "  # noqa: S608 - constants
                "ORDER BY occurred_at DESC, id DESC LIMIT %(limit)s",
                values,
            )
            return [Entry(**{**row, "outcome": AuditOutcome(row["outcome"])}) for row in cur.fetchall()]
