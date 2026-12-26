"""PostgreSQL storage of API keys. Requests run under row-level security with the tenant predicate besides; the lookup
goes through ``app.find_api_key``."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from app.kernel.infrastructure.tenant_sql import KEYSET_ORDER, keyset_filter
from app.kernel.pagination import PageCursor
from app.kernel.tenancy import TenantContext
from app.modules.api_keys.domain import ApiKey, FoundKey, NewKey

_COLUMNS = "id, user_id, org_id, name, scopes, key_start, key_last_four, created_at, expires_at, last_used_at"


def _context_filter(ctx: TenantContext) -> tuple[str, list[Any]]:
    """The keys of the context: a personal key has no organization."""
    if ctx.org_id is None:
        return "org_id IS NULL AND user_id = %s", [ctx.user_id]
    return "org_id = %s", [ctx.org_id]


def _key(row: dict[str, Any]) -> ApiKey:
    return ApiKey(
        id=row["id"],
        user_id=row["user_id"],
        org_id=row["org_id"],
        name=row["name"],
        scopes=tuple(row["scopes"]),
        start=row["key_start"],
        last_four=row["key_last_four"],
        created_at=row["created_at"],
        expires_at=row["expires_at"],
        last_used_at=row["last_used_at"],
    )


class PgApiKeyRepository:
    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn

    def _rows(self, sql: str, params: list[Any] | tuple[Any, ...]) -> list[dict[str, Any]]:
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, params)
            return cur.fetchall()

    def page(self, ctx: TenantContext, only_user: UUID | None, limit: int, after: PageCursor | None) -> list[ApiKey]:
        where, params = _context_filter(ctx)
        if only_user is not None:
            where, params = f"{where} AND user_id = %s", [*params, only_user]
        cursor, cursor_params = keyset_filter(after)
        sql = f"SELECT {_COLUMNS} FROM app.api_keys WHERE {where} {cursor} {KEYSET_ORDER} LIMIT %s"  # noqa: S608
        return [_key(row) for row in self._rows(sql, [*params, *cursor_params, limit])]

    def find(self, ctx: TenantContext, key_id: UUID) -> ApiKey | None:
        where, params = _context_filter(ctx)
        sql = f"SELECT {_COLUMNS} FROM app.api_keys WHERE id = %s AND user_id = %s AND {where}"  # noqa: S608
        rows = self._rows(sql, [key_id, ctx.user_id, *params])
        return _key(rows[0]) if rows else None

    def count_for_new_key(self, ctx: TenantContext) -> int:
        bucket = f"api_keys:{ctx.user_id}:{ctx.org_id or ''}"
        self._conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (bucket,))
        where, params = _context_filter(ctx)
        sql = f"SELECT count(*) AS n FROM app.api_keys WHERE user_id = %s AND {where}"  # noqa: S608
        return int(self._rows(sql, [ctx.user_id, *params])[0]["n"])

    def add(self, ctx: TenantContext, key: NewKey) -> ApiKey:
        sql = f"""
            INSERT INTO app.api_keys (user_id, org_id, name, scopes, key_digest, key_start, key_last_four,
                                      created_at, expires_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING {_COLUMNS}
        """  # noqa: S608 - the column list is a constant
        values = (ctx.user_id, ctx.org_id, key.name, list(key.scopes), key.digest, key.start, key.last_four)
        return _key(self._rows(sql, (*values, key.created_at, key.expires_at))[0])

    def delete(self, ctx: TenantContext, key_id: UUID, only_user: UUID | None) -> bool:
        where, params = _context_filter(ctx)
        if only_user is not None:
            where, params = f"{where} AND user_id = %s", [*params, only_user]
        sql = f"DELETE FROM app.api_keys WHERE id = %s AND {where}"  # noqa: S608
        with self._conn.cursor() as cur:
            cur.execute(sql, [key_id, *params])
            return cur.rowcount == 1

    def lookup(self, digest: bytes) -> FoundKey | None:
        rows = self._rows("SELECT * FROM app.find_api_key(%s)", (digest,))
        if not rows:
            return None
        row = rows[0]
        return FoundKey(
            id=row["key_id"],
            external_user_id=row["external_user_id"],
            external_org_id=row["external_org_id"],
            scopes=tuple(row["scopes"]),
            digest=bytes(row["key_digest"]),
            expires_at=row["expires_at"],
            last_used_at=row["last_used_at"],
        )

    def note_use(self, key_id: UUID, now: datetime, unless_after: datetime) -> None:
        self._conn.execute(
            "UPDATE app.api_keys SET last_used_at = %s WHERE id = %s AND (last_used_at IS NULL OR last_used_at <= %s)",
            (now, key_id, unless_after),
        )

    def forget_user(self, user_id: UUID) -> int:
        return self._conn.execute("DELETE FROM app.api_keys WHERE user_id = %s", (user_id,)).rowcount

    def prune(self, expired_before: datetime, limit: int) -> int:
        sql = """
            DELETE FROM app.api_keys WHERE id IN (
              SELECT id FROM app.api_keys WHERE expires_at <= %s ORDER BY expires_at LIMIT %s)
        """
        with self._conn.cursor() as cur:
            cur.execute(sql, (expired_before, limit))
            return cur.rowcount
