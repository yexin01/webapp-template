"""PostgreSQL adapter for projects.

Row-level security filters every statement by the transaction's role and
context; the explicit tenant filters (``app.kernel.infrastructure.tenant_sql``)
are a second, independent guard. They are also what lets a list page walk the
page index and stop at the limit: the access policy only filters the rows a
query reads (migration 20261015000004), so every query must keep them (DB-02).
All SQL uses bound parameters only.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from app.kernel.infrastructure.tenant_sql import KEYSET_ORDER, keyset_filter, owner_columns, tenant_filter
from app.kernel.pagination import PageCursor
from app.kernel.search_sources import Found, title_match  # pack:app-search
from app.kernel.tenancy import TenantContext
from app.modules.projects.domain import Project

_COLUMNS = "id, name, org_id, created_by, created_at"


def _project(row: dict[str, Any]) -> Project:
    return Project(row["id"], row["name"], row["org_id"], row["created_by"], row["created_at"])


class PgProjectRepository:
    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn

    def list(self, ctx: TenantContext, limit: int, after: PageCursor | None) -> list[Project]:
        tenant_sql, params = tenant_filter(ctx)
        cursor_sql, cursor_params = keyset_filter(after)
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                f"""
                SELECT {_COLUMNS} FROM app.projects
                WHERE {tenant_sql} {cursor_sql}
                {KEYSET_ORDER}
                LIMIT %s
                """,  # noqa: S608 - fragments are constants; values are bound parameters
                [*params, *cursor_params, limit],
            )
            return [_project(r) for r in cur.fetchall()]

    # pack:mcp:start
    def get(self, ctx: TenantContext, project_id: UUID) -> Project | None:
        tenant_sql, params = tenant_filter(ctx)
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                f"""
                SELECT {_COLUMNS} FROM app.projects
                WHERE id = %s AND {tenant_sql}
                """,  # noqa: S608 - fragments are constants; values are bound parameters
                [project_id, *params],
            )
            row = cur.fetchone()
        return _project(row) if row else None

    # pack:mcp:end
    # pack:app-search:start
    def search_titles(self, ctx: TenantContext, query: str, limit: int) -> tuple[Found, ...]:
        """The context's projects whose name holds every word of ``query``: the tenant filter of ``list``, with the
        kernel's one way to match a title and to order the hits (FIND-02, FIND-04)."""
        tenant_sql, params = tenant_filter(ctx)
        match = title_match(query, "name", newest="created_at")
        with self._conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT id, name, created_at FROM app.projects
                WHERE {tenant_sql} AND {match.where}
                ORDER BY {match.order_by}
                LIMIT %s
                """,  # noqa: S608 - fragments are constants; values are bound parameters
                [*params, *match.where_params, *match.order_params, limit],
            )
            return tuple(Found(id=row[0], title=row[1], updated_at=row[2]) for row in cur.fetchall())

    # pack:app-search:end
    def create(self, ctx: TenantContext, name: str) -> Project:
        org_id, owner_user_id = owner_columns(ctx)
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                f"""
                INSERT INTO app.projects (org_id, owner_user_id, created_by, name)
                VALUES (%s, %s, %s, %s)
                RETURNING {_COLUMNS}
                """,  # noqa: S608 - column list is a constant
                (org_id, owner_user_id, ctx.user_id, name),
            )
            row = cur.fetchone()
        if row is None:  # pragma: no cover
            raise RuntimeError("insert returned no row")
        return _project(row)

    def delete(self, ctx: TenantContext, project_id: UUID) -> bool:
        tenant_sql, params = tenant_filter(ctx)
        with self._conn.cursor() as cur:
            cur.execute(
                f"DELETE FROM app.projects WHERE id = %s AND {tenant_sql}",  # noqa: S608
                (project_id, *params),
            )
            return cur.rowcount == 1
