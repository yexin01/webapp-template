"""PostgreSQL adapter for files (FILE-04, FILE-08).

A request's statements run as app_api: row-level security filters them by the transaction's context, and the
explicit tenant filters (``app.kernel.infrastructure.tenant_sql``) are a second, independent guard (DB-02). System
work runs as app_worker, whose statements name the row they work on and leave alone every row that is not in the state
they expect, so that a repeated or a late handler changes nothing. All SQL uses bound parameters only. Times that a
sweep compares come from the database's clock.
"""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from app.kernel.infrastructure.tenant_sql import KEYSET_ORDER, keyset_filter, owner_columns, tenant_filter
from app.kernel.pagination import PageCursor
from app.kernel.search_sources import Found, title_match  # pack:app-search
from app.kernel.tenancy import TenantContext
from app.modules.files.domain import File, FileCode, FilePart, FileStatus, FileText, StoredFile

_COLUMNS = (
    "id, org_id, owner_user_id, created_by, name, media_type, size_bytes, status, code, detected_type, characters, "
    "created_at"
)
_STORED = f"{_COLUMNS}, object_key, upload_expires_at"


def _file(row: dict[str, Any]) -> File:
    return File(
        id=row["id"],
        org_id=row["org_id"],
        owner_user_id=row["owner_user_id"],
        created_by=row["created_by"],
        name=row["name"],
        media_type=row["media_type"],
        size_bytes=row["size_bytes"],
        status=FileStatus(row["status"]),
        code=FileCode(row["code"]) if row["code"] is not None else None,
        detected_type=row["detected_type"],
        characters=row["characters"],
        created_at=row["created_at"],
    )


def _stored(row: dict[str, Any]) -> StoredFile:
    return StoredFile(_file(row), row["object_key"], row["upload_expires_at"])


class PgFileRepository:
    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn

    # -- A request -----------------------------------------------------------------------------------------------

    def list(self, ctx: TenantContext, limit: int, after: PageCursor | None) -> list[File]:
        tenant_sql, params = tenant_filter(ctx)
        cursor_sql, cursor_params = keyset_filter(after)
        rows = self._rows(
            f"SELECT {_COLUMNS} FROM app.files WHERE {tenant_sql} {cursor_sql} {KEYSET_ORDER} LIMIT %s",  # noqa: S608
            [*params, *cursor_params, limit],
        )
        return [_file(row) for row in rows]

    # pack:app-search:start
    def search_titles(self, ctx: TenantContext, query: str, limit: int) -> tuple[Found, ...]:
        """The files the list shows whose name holds every word of ``query``: the list's tenant predicate, with
        the kernel's match and order (FIND-02, FIND-04)."""
        tenant_sql, params = tenant_filter(ctx)
        match = title_match(query, "name", newest="created_at")
        rows = self._rows(
            f"""
            SELECT id, name, created_at FROM app.files
            WHERE {tenant_sql} AND {match.where}
            ORDER BY {match.order_by}
            LIMIT %s
            """,  # noqa: S608 - fragments are constants; values are bound parameters
            [*params, *match.where_params, *match.order_params, limit],
        )
        return tuple(Found(id=row["id"], title=row["name"], updated_at=row["created_at"]) for row in rows)

    # pack:app-search:end
    def get(self, ctx: TenantContext, file_id: UUID) -> File | None:
        stored = self.stored(ctx, file_id)
        return stored.file if stored else None

    def stored(self, ctx: TenantContext, file_id: UUID) -> StoredFile | None:
        tenant_sql, params = tenant_filter(ctx)
        rows = self._rows(
            f"SELECT {_STORED} FROM app.files WHERE id = %s AND {tenant_sql}",  # noqa: S608
            (file_id, *params),
        )
        return _stored(rows[0]) if rows else None

    def lock_quota(self, ctx: TenantContext) -> None:
        org_id, owner_user_id = owner_columns(ctx)
        owner = f"files:quota:{org_id or owner_user_id}"
        self._conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (owner,))

    def pending_uploads(self, ctx: TenantContext, now: datetime) -> int:
        tenant_sql, params = tenant_filter(ctx)
        rows = self._rows(
            f"""
            SELECT count(*) AS pending FROM app.files
            WHERE {tenant_sql} AND created_by = %s AND status = 'pending' AND upload_expires_at > %s
            """,  # noqa: S608
            [*params, ctx.user_id, now],
        )
        return int(rows[0]["pending"])

    def used_bytes(self, ctx: TenantContext) -> int:
        tenant_sql, params = tenant_filter(ctx)
        rows = self._rows(
            f"SELECT coalesce(sum(size_bytes), 0) AS used FROM app.files WHERE {tenant_sql}",  # noqa: S608
            params,
        )
        return int(rows[0]["used"])

    def insert(
        self,
        ctx: TenantContext,
        file_id: UUID,
        *,
        name: str,
        media_type: str,
        size_bytes: int,
        object_key: str,
        upload_expires_at: datetime,
    ) -> File:
        org_id, owner_user_id = owner_columns(ctx)
        rows = self._rows(
            f"""
            INSERT INTO app.files (id, org_id, owner_user_id, created_by, name, media_type, size_bytes, object_key,
                                   upload_expires_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING {_COLUMNS}
            """,  # noqa: S608 - column list is a constant
            (file_id, org_id, owner_user_id, ctx.user_id, name, media_type, size_bytes, object_key, upload_expires_at),
        )
        return _file(rows[0])

    def complete(self, ctx: TenantContext, file_id: UUID, object_key: str) -> File | None:
        tenant_sql, params = tenant_filter(ctx)
        rows = self._rows(
            f"""
            UPDATE app.files SET status = 'processing', object_key = %s, completed_at = now()
            WHERE id = %s AND {tenant_sql} AND status = 'pending'
            RETURNING {_COLUMNS}
            """,  # noqa: S608
            (object_key, file_id, *params),
        )
        return _file(rows[0]) if rows else None

    def delete(self, ctx: TenantContext, file_id: UUID) -> bool:
        tenant_sql, params = tenant_filter(ctx)
        deleted = self._conn.execute(
            f"DELETE FROM app.files WHERE id = %s AND {tenant_sql}",  # noqa: S608
            (file_id, *params),
        )
        return deleted.rowcount == 1

    def parts(self, ctx: TenantContext, file_id: UUID, after: int, limit: int) -> builtins.list[FilePart]:
        tenant_sql, params = tenant_filter(ctx)
        rows = self._rows(
            f"""
            SELECT position, label, text FROM app.file_parts
            WHERE file_id = %s AND position > %s AND {tenant_sql} ORDER BY position LIMIT %s
            """,  # noqa: S608
            (file_id, after, *params, limit),
        )
        return [FilePart(row["position"], row["label"], row["text"]) for row in rows]

    def queue_deletion(
        self, file_id: UUID, object_key: str, *, not_before: datetime | None = None, delay_seconds: int = 0
    ) -> UUID:
        rows = self._rows(
            """
            INSERT INTO app.file_deletions (file_id, object_key, not_before)
            VALUES (%s, %s, greatest(coalesce(%s::timestamptz, now()), now()) + make_interval(secs => %s))
            RETURNING id
            """,
            (file_id, object_key, not_before, delay_seconds),
        )
        entry: UUID = rows[0]["id"]
        return entry

    def cancel_deletion(self, entry_id: UUID) -> bool:
        return self._conn.execute("DELETE FROM app.file_deletions WHERE id = %s", (entry_id,)).rowcount == 1

    # -- System work ---------------------------------------------------------------------------------------------

    def load(self, file_id: UUID) -> StoredFile | None:
        rows = self._rows(f"SELECT {_STORED} FROM app.files WHERE id = %s", (file_id,))  # noqa: S608
        return _stored(rows[0]) if rows else None

    def begin_processing(self, file_id: UUID) -> bool:
        started = self._conn.execute(
            "UPDATE app.files SET processing_at = now() WHERE id = %s AND status = 'processing'", (file_id,)
        )
        return started.rowcount == 1

    # pack:ocr:start
    def has_owner(self, file_id: UUID) -> bool:
        statement = """
            SELECT 1 FROM app.files f
            LEFT JOIN app.users u ON u.id = f.owner_user_id
            LEFT JOIN app.organizations o ON o.id = f.org_id
            WHERE f.id = %s AND u.deleted_at IS NULL AND o.deleted_at IS NULL
        """
        return self._conn.execute(statement, (file_id,)).fetchone() is not None

    # pack:ocr:end
    def finish(
        self,
        file_id: UUID,
        *,
        status: FileStatus,
        code: FileCode | None,
        detected_type: str | None,
        characters: int | None,
        sha256: bytes | None,
    ) -> bool:
        finished = self._conn.execute(
            """
            UPDATE app.files
            SET status = %s, code = %s, detected_type = %s, characters = %s, sha256 = %s, processed_at = now()
            WHERE id = %s AND status = 'processing'
            """,
            (status.value, code.value if code else None, detected_type, characters, sha256, file_id),
        )
        return finished.rowcount == 1

    def add_parts(self, file_id: UUID, parts: Sequence[tuple[str, str]]) -> None:
        with self._conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO app.file_parts (file_id, position, label, text) VALUES (%s, %s, %s, %s)",
                [(file_id, position, label, text) for position, (label, text) in enumerate(parts, start=1)],
            )

    def ready_text(self, file_id: UUID) -> FileText | None:
        # One statement, so a file that is being deleted is either read whole or not at all.
        rows = self._rows(
            """
            SELECT f.id, f.org_id, f.owner_user_id, f.name, f.sha256, p.position, p.label, p.text
            FROM app.files f JOIN app.file_parts p ON p.file_id = f.id
            WHERE f.id = %s AND f.status = 'ready' ORDER BY p.position
            """,
            (file_id,),
        )
        if not rows:
            return None
        first = rows[0]
        return FileText(
            file_id=first["id"],
            org_id=first["org_id"],
            owner_user_id=first["owner_user_id"],
            name=first["name"],
            sha256=bytes(first["sha256"]).hex(),
            parts=tuple(FilePart(row["position"], row["label"], row["text"]) for row in rows),
        )

    def due_deletions(self, limit: int, file_id: UUID | None = None) -> builtins.list[tuple[UUID, str]]:
        only = "" if file_id is None else "AND file_id = %s"
        rows = self._rows(
            f"""
            SELECT id, object_key FROM app.file_deletions WHERE not_before <= now() {only}
            ORDER BY not_before, id LIMIT %s
            """,  # noqa: S608 - fragments are constants
            (limit,) if file_id is None else (file_id, limit),
        )
        return [(row["id"], row["object_key"]) for row in rows]

    def forget_deletion(self, entry_id: UUID) -> None:
        self._conn.execute("DELETE FROM app.file_deletions WHERE id = %s", (entry_id,))

    def postpone_deletion(self, entry_id: UUID, seconds: int) -> None:
        self._conn.execute(
            "UPDATE app.file_deletions SET not_before = now() + make_interval(secs => %s) WHERE id = %s",
            (seconds, entry_id),
        )

    def delete_unfinished_uploads(self, older_than_seconds: int, limit: int) -> int:
        deleted = self._conn.execute(
            """
            WITH unfinished AS MATERIALIZED (  -- run once: inside IN (...) the limit may bound nothing
              SELECT id AS unfinished_id FROM app.files
              WHERE status = 'pending' AND created_at < now() - make_interval(secs => %s)
              ORDER BY created_at LIMIT %s FOR UPDATE SKIP LOCKED
            )
            DELETE FROM app.files USING unfinished WHERE id = unfinished.unfinished_id
            """,
            (older_than_seconds, limit),
        )
        return deleted.rowcount

    def fail_stalled(self, older_than_seconds: int, limit: int) -> builtins.list[File]:
        rows = self._rows(
            f"""
            WITH stalled AS MATERIALIZED (
              SELECT id AS stalled_id FROM app.files
              WHERE status = 'processing' AND coalesce(processing_at, completed_at) < now() - make_interval(secs => %s)
              ORDER BY created_at LIMIT %s FOR UPDATE SKIP LOCKED
            )
            UPDATE app.files SET status = 'failed', code = 'processing_failed', processed_at = now()
            FROM stalled WHERE id = stalled.stalled_id
            RETURNING {_COLUMNS}
            """,  # noqa: S608 - column list is a constant
            (older_than_seconds, limit),
        )
        return [_file(row) for row in rows]

    def _rows(self, sql: str, params: Sequence[object]) -> builtins.list[dict[str, Any]]:
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, params)
            return cur.fetchall()
