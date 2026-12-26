"""PostgreSQL adapter for the dismissals (DB-06).

Row-level security limits every statement to the caller's own rows of the caller's context; the predicates here are a
second, independent guard (TEN-03). All SQL uses bound parameters only.
"""

from __future__ import annotations

from typing import Any

import psycopg

from app.kernel.tenancy import TenantContext


def _own(ctx: TenantContext) -> tuple[str, tuple[Any, ...]]:
    """The predicate for the caller's row in this context. The personal context is the rows with no organization."""
    if ctx.org_id is None:
        return "user_id = %s AND org_id IS NULL", (ctx.user_id,)
    return "user_id = %s AND org_id = %s", (ctx.user_id, ctx.org_id)


class PgDismissalRepository:
    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn

    def is_dismissed(self, ctx: TenantContext) -> bool:
        where, values = _own(ctx)
        statement = f"SELECT 1 FROM app.first_steps_dismissals WHERE {where}"  # noqa: S608 - constant fragments
        return self._conn.execute(statement, values).fetchone() is not None

    def dismiss(self, ctx: TenantContext) -> None:
        self._conn.execute(
            "INSERT INTO app.first_steps_dismissals (user_id, org_id) VALUES (%s, %s)"
            " ON CONFLICT (user_id, org_id) DO NOTHING",
            (ctx.user_id, ctx.org_id),
        )

    def restore(self, ctx: TenantContext) -> None:
        where, values = _own(ctx)
        statement = f"DELETE FROM app.first_steps_dismissals WHERE {where}"  # noqa: S608 - constant fragments
        self._conn.execute(statement, values)
