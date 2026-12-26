"""PostgreSQL adapter for the keys (DB-06).

Row-level security limits every statement of the API's role to the caller's own rows of the caller's context; the
predicates here are a second, independent guard (TEN-03). The statements without a context run as the worker's role.
All SQL uses bound parameters only.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from app.kernel.tenancy import TenantContext
from app.modules.api_keys.domain import ApiKey, SignInKey

_COLUMNS = "id, name, hint, org_id, permissions, created_at, expires_at, last_used_at, revoked_at"


def _own(ctx: TenantContext) -> tuple[str, tuple[Any, ...]]:
    """The predicate for the caller's keys of this context. The personal context is the rows with no organization."""
    if ctx.org_id is None:
        return "user_id = %s AND org_id IS NULL", (ctx.user_id,)
    return "user_id = %s AND org_id = %s", (ctx.user_id, ctx.org_id)


def _key(row: dict[str, Any]) -> ApiKey:
    return ApiKey(**{**row, "permissions": tuple(row["permissions"])})


class PgApiKeyRepository:
    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn

    def lock_owner(self, ctx: TenantContext) -> None:
        lock = f"api_keys:{ctx.user_id}:{ctx.org_id}"
        self._conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (lock,))

    def count_live(self, ctx: TenantContext, now: datetime) -> int:
        where, values = _own(ctx)
        statement = f"SELECT count(*) FROM app.api_keys WHERE {where} AND revoked_at IS NULL AND expires_at > %s"  # noqa: S608 - constant fragments
        [(count,)] = self._conn.execute(statement, (*values, now)).fetchall()
        return int(count)

    def add(
        self,
        ctx: TenantContext,
        *,
        name: str,
        key_hash: bytes,
        hint: str,
        permissions: Sequence[str],
        created_at: datetime,
        expires_at: datetime,
    ) -> ApiKey:
        statement = (
            "INSERT INTO app.api_keys (user_id, org_id, name, key_hash, hint, permissions, created_at, expires_at)"  # noqa: S608 - constant fragments
            f" VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING {_COLUMNS}"
        )
        with self._conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                statement,
                (ctx.user_id, ctx.org_id, name, key_hash, hint, list(permissions), created_at, expires_at),
            )
            [row] = cursor.fetchall()
        return _key(row)

    def listed(self, ctx: TenantContext, expired_after: datetime, limit: int) -> list[ApiKey]:
        where, values = _own(ctx)
        statement = (
            f"SELECT {_COLUMNS} FROM app.api_keys WHERE {where} AND revoked_at IS NULL AND expires_at > %s"  # noqa: S608 - constant fragments
            " ORDER BY created_at DESC, id DESC LIMIT %s"
        )
        with self._conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(statement, (*values, expired_after, limit))
            return [_key(row) for row in cursor.fetchall()]

    def revoke(self, ctx: TenantContext, key_id: UUID, now: datetime) -> bool:
        where, values = _own(ctx)
        statement = f"UPDATE app.api_keys SET revoked_at = %s WHERE id = %s AND {where} AND revoked_at IS NULL"  # noqa: S608 - constant fragments
        return self._conn.execute(statement, (now, key_id, *values)).rowcount == 1

    def find_by_hash(self, key_hash: bytes) -> SignInKey | None:
        statement = (
            "SELECT k.id, k.name, k.hint, k.org_id, k.permissions, k.created_at, k.expires_at, k.last_used_at,"
            " k.revoked_at, k.user_id, u.clerk_user_id AS external_user_id, o.clerk_org_id AS external_org_id,"
            " u.deleted_at IS NOT NULL AS owner_deleted, o.deleted_at IS NOT NULL AS organization_deleted"
            " FROM app.api_keys k JOIN app.users u ON u.id = k.user_id"
            " LEFT JOIN app.organizations o ON o.id = k.org_id WHERE k.key_hash = %s"
        )
        with self._conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(statement, (key_hash,))
            row = cursor.fetchone()
        if row is None:
            return None
        return SignInKey(**{**row, "permissions": tuple(row["permissions"])})

    def made(self, key_id: UUID) -> tuple[UUID, UUID | None, str] | None:
        statement = "SELECT user_id, org_id, name FROM app.api_keys WHERE id = %s"
        row = self._conn.execute(statement, (key_id,)).fetchone()
        return None if row is None else (row[0], row[1], row[2])

    def note_use(self, key_id: UUID, now: datetime, unless_after: datetime) -> None:
        self._conn.execute(
            "UPDATE app.api_keys SET last_used_at = %s WHERE id = %s AND (last_used_at IS NULL OR last_used_at <= %s)",
            (now, key_id, unless_after),
        )

    def delete_of_user(self, user_id: UUID) -> None:
        self._conn.execute("DELETE FROM app.api_keys WHERE user_id = %s", (user_id,))

    def find_user(self, user: str) -> UUID | None:
        value: UUID | str
        try:
            column, value = "id", UUID(user)
        except ValueError:
            column, value = "clerk_user_id", user
        statement = f"SELECT id FROM app.users WHERE {column} = %s"  # noqa: S608 - one of two constants
        row = self._conn.execute(statement, (value,)).fetchone()
        return None if row is None else row[0]

    def revoke_all_of_user(self, user_id: UUID, now: datetime) -> list[tuple[UUID, UUID | None]]:
        statement = (
            "UPDATE app.api_keys SET revoked_at = %s WHERE user_id = %s AND revoked_at IS NULL RETURNING id, org_id"
        )
        return [(key_id, org_id) for key_id, org_id in self._conn.execute(statement, (now, user_id)).fetchall()]
