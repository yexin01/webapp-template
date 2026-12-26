"""PostgreSQL adapter for notifications.

Row-level security limits every statement to what the role may reach; the filters on ``user_id`` and on the
organization here are a second, independent guard, and let a page walk its index (DB-02). All SQL uses bound
parameters only.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from app.kernel.infrastructure.tenant_sql import KEYSET_ORDER
from app.kernel.notices import Notice
from app.kernel.pagination import PageCursor
from app.modules.notifications.domain import Notification

# The organization by its Clerk ID, which is how a session and the /orgs/{org_id} paths name one. Row-level security
# lets a request read the organizations it is a member of, and no notification of another is visible to it.
_COLUMNS = """id, kind, title, body, link, created_at, read_at, (
    SELECT organization.clerk_org_id FROM app.organizations organization
    WHERE organization.id = notifications.org_id) AS clerk_org_id"""
# The user's own, and of an organization only while they are its member (NTF-01).
_VISIBLE = """user_id = %(user)s AND (org_id IS NULL OR org_id IN (
    SELECT membership.org_id FROM app.organization_memberships membership WHERE membership.user_id = %(user)s))"""


class PgNotificationRepository:
    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn

    def add(self, notice: Notice, now: datetime, *, can_turn_off: bool) -> None:
        values = {
            "user": notice.user_id,
            "org": notice.org_id,
            "kind": notice.kind,
            "title": notice.title,
            "body": notice.body,
            "link": notice.link,
            "key": notice.key,
            "now": now,
            "can_turn_off": can_turn_off,
        }
        # One writer at a time for a user, until it commits: so each of a user's notifications is newer than the ones
        # before it, in the order they became visible, which "mark all as read" relies on.
        self._conn.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"notifications:{notice.user_id}",)
        )
        self._conn.execute(
            """
            INSERT INTO app.notifications (user_id, org_id, kind, title, body, link, key, created_at)
            SELECT %(user)s, %(org)s, %(kind)s, %(title)s, %(body)s, %(link)s, %(key)s,
              GREATEST(%(now)s, (SELECT max(created_at) FROM app.notifications WHERE user_id = %(user)s)
                                + interval '1 microsecond')
            WHERE EXISTS (SELECT 1 FROM app.users WHERE id = %(user)s AND deleted_at IS NULL)
              AND NOT (%(can_turn_off)s AND EXISTS (
                    SELECT 1 FROM app.notification_preferences WHERE user_id = %(user)s AND kind = %(kind)s))
              AND (%(org)s::uuid IS NULL OR EXISTS (
                    SELECT 1 FROM app.organization_memberships WHERE org_id = %(org)s AND user_id = %(user)s))
            ON CONFLICT (user_id, key) DO NOTHING
            """,
            values,
        )

    def page(self, user_id: UUID, limit: int, after: PageCursor | None) -> list[Notification]:
        values: dict[str, Any] = {"user": user_id, "limit": limit}
        cursor_sql = ""
        if after is not None:
            cursor_sql = "AND (created_at, id) < (%(after_at)s, %(after_id)s)"
            values |= {"after_at": after.created_at, "after_id": after.id}
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                f"SELECT {_COLUMNS} FROM app.notifications WHERE {_VISIBLE} {cursor_sql} "  # noqa: S608 - constants
                f"{KEYSET_ORDER} LIMIT %(limit)s",
                values,
            )
            return [_notification(row) for row in cur.fetchall()]

    def count_unread(self, user_id: UUID, limit: int) -> int:
        row = self._conn.execute(
            f"""
            SELECT count(*) FROM (
              SELECT 1 FROM app.notifications WHERE {_VISIBLE} AND read_at IS NULL LIMIT %(limit)s
            ) AS unread
            """,  # noqa: S608 - the fragment is a constant; values are bound parameters
            {"user": user_id, "limit": limit},
        ).fetchone()
        assert row is not None  # noqa: S101 - count(*) always answers one row
        return int(row[0])

    def mark_read(self, user_id: UUID, notification_id: UUID, now: datetime) -> bool:
        cur = self._conn.execute(
            f"UPDATE app.notifications SET read_at = COALESCE(read_at, %(now)s) "  # noqa: S608
            f"WHERE id = %(id)s AND {_VISIBLE}",
            {"user": user_id, "id": notification_id, "now": now},
        )
        return cur.rowcount == 1

    def mark_read_up_to(self, user_id: UUID, notification_id: UUID, now: datetime) -> bool:
        values = {"user": user_id, "id": notification_id, "now": now}
        row = self._conn.execute(
            f"SELECT created_at FROM app.notifications WHERE id = %(id)s AND {_VISIBLE}",  # noqa: S608
            values,
        ).fetchone()
        if row is None:
            return False
        self._conn.execute(
            f"UPDATE app.notifications SET read_at = %(now)s "  # noqa: S608
            f"WHERE read_at IS NULL AND created_at <= %(up_to)s AND {_VISIBLE}",
            {**values, "up_to": row[0]},
        )
        return True

    def turned_off(self, user_id: UUID) -> set[str]:
        rows = self._conn.execute("SELECT kind FROM app.notification_preferences WHERE user_id = %s", (user_id,))
        return {row[0] for row in rows.fetchall()}

    def turn_off(self, user_id: UUID, kind: str) -> None:
        self._conn.execute(
            "INSERT INTO app.notification_preferences (user_id, kind) VALUES (%s, %s) ON CONFLICT DO NOTHING",
            (user_id, kind),
        )

    def turn_on(self, user_id: UUID, kind: str) -> None:
        self._conn.execute("DELETE FROM app.notification_preferences WHERE user_id = %s AND kind = %s", (user_id, kind))

    def prune(self, read_before: datetime, all_before: datetime, limit: int) -> int:
        # Two statements, each walking an index that holds only what it deletes (the age one, and that of the read
        # ones). As one, the read ones past 90 days are reached only past every unread one of the same age, which stays
        # for a year: a batch then costs as much as that backlog, and with enough of it outlasts its timeout.
        cur = self._conn.execute(
            """
            DELETE FROM app.notifications WHERE id IN (
              SELECT id FROM app.notifications WHERE created_at < %(before)s ORDER BY created_at LIMIT %(limit)s
            )
            """,
            {"before": all_before, "limit": limit},
        )
        deleted = cur.rowcount
        if deleted < limit:
            cur = self._conn.execute(
                """
                DELETE FROM app.notifications WHERE id IN (
                  SELECT id FROM app.notifications WHERE read_at IS NOT NULL AND created_at < %(before)s
                  ORDER BY created_at LIMIT %(limit)s
                )
                """,
                {"before": read_before, "limit": limit - deleted},
            )
            deleted += cur.rowcount
        return deleted


def _notification(row: dict[str, Any]) -> Notification:
    return Notification(
        row["id"],
        row["kind"],
        row["title"],
        row["body"],
        row["link"],
        row["clerk_org_id"],
        row["created_at"],
        row["read_at"],
    )
