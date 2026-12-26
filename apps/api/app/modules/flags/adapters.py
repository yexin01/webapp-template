"""PostgreSQL adapter for the flags' overrides.

Only the worker role reads and writes them (the migration grants a request nothing): an evaluation runs on a
connection of its own, so a failed read leaves the request's transaction as it was, and the operator routes come
here after their policy. All SQL uses bound parameters only.
"""

from __future__ import annotations

from collections.abc import Collection
from datetime import datetime
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from app.modules.flags.domain import Match, Override, Rule


class PgFlagRepository:
    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn

    def match(self, keys: Collection[str], user_id: UUID, org_id: UUID | None) -> dict[str, Match]:
        # One read by the primary key, which says of each target list only whether the caller is in it.
        cursor = self._conn.cursor(row_factory=dict_row)
        rows = cursor.execute(
            """
            SELECT key, everyone, percentage,
                   %(user)s = ANY (users) AS targets_user,
                   coalesce(%(org)s::uuid = ANY (organizations), false) AS targets_organization
              FROM app.flag_overrides
             WHERE key = ANY (%(keys)s)
            """,
            {"user": user_id, "org": org_id, "keys": list(keys)},
        ).fetchall()
        return {
            row["key"]: Match(
                everyone=row["everyone"],
                percentage=row["percentage"],
                targets_user=row["targets_user"],
                targets_organization=row["targets_organization"],
            )
            for row in rows
        }

    def overrides(self) -> list[Override]:
        cursor = self._conn.cursor(row_factory=dict_row)
        rows = cursor.execute(
            "SELECT key, everyone, percentage, users, organizations, changed_at, revision"
            " FROM app.flag_overrides ORDER BY key"
        ).fetchall()
        return [
            Override(
                row["key"],
                Rule(row["everyone"], row["percentage"], tuple(row["users"]), tuple(row["organizations"])),
                row["changed_at"],
                row["revision"],
            )
            for row in rows
        ]

    def revision(self, key: str) -> UUID | None:
        row = self._conn.execute("SELECT revision FROM app.flag_overrides WHERE key = %s", (key,)).fetchone()
        return None if row is None else row[0]

    def create(self, override: Override) -> bool:
        created = self._conn.execute(
            """
            INSERT INTO app.flag_overrides (key, everyone, percentage, users, organizations, changed_at, revision)
            VALUES (%(key)s, %(everyone)s, %(percentage)s, %(users)s::uuid[], %(organizations)s::uuid[], %(now)s,
                    %(revision)s)
            ON CONFLICT (key) DO NOTHING
            """,
            _values(override),
        )
        return created.rowcount == 1

    def replace(self, override: Override, replaces: UUID) -> bool:
        # One statement, so that of two writers who read the same revision only the first changes anything.
        replaced = self._conn.execute(
            """
            UPDATE app.flag_overrides
               SET everyone = %(everyone)s, percentage = %(percentage)s, users = %(users)s::uuid[],
                   organizations = %(organizations)s::uuid[], changed_at = %(now)s, revision = %(revision)s
             WHERE key = %(key)s AND revision = %(replaces)s
            """,
            {**_values(override), "replaces": replaces},
        )
        return replaced.rowcount == 1

    def delete(self, key: str, replaces: UUID | None = None) -> bool:
        deleted = self._conn.execute(
            "DELETE FROM app.flag_overrides WHERE key = %(key)s"
            " AND (%(replaces)s::uuid IS NULL OR revision = %(replaces)s)",
            {"key": key, "replaces": replaces},
        )
        return deleted.rowcount == 1

    def forget_user(self, user_id: UUID, now: datetime) -> None:
        self._conn.execute(
            "UPDATE app.flag_overrides SET users = array_remove(users, %(user)s), changed_at = %(now)s,"
            " revision = gen_random_uuid() WHERE %(user)s = ANY (users)",
            {"user": user_id, "now": now},
        )
        self._conn.execute(
            "DELETE FROM app.flag_overrides"
            " WHERE everyone IS NULL AND percentage IS NULL AND users = '{}' AND organizations = '{}'"
        )


def _values(override: Override) -> dict[str, object]:
    rule = override.rule
    return {
        "key": override.key,
        "everyone": rule.everyone,
        "percentage": rule.percentage,
        "users": list(rule.users),
        "organizations": list(rule.organizations),
        "now": override.changed_at,
        "revision": override.revision,
    }
