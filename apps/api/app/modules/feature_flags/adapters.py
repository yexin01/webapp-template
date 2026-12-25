"""PostgreSQL adapter for the flags' rules.

Row-level security limits what each role reaches; the filters on the subject here are a second, independent guard
for a request's read, and what narrows the read of work without a request, which runs as the worker. All SQL uses bound
parameters only.
"""

from __future__ import annotations

from uuid import UUID

import psycopg

from app.modules.feature_flags.domain import Rule, StoredRule

_RULE = "key, org_id, user_id, enabled, share"
_SUBJECT = "key = %s AND org_id IS NOT DISTINCT FROM %s AND user_id IS NOT DISTINCT FROM %s"


class PgFlagRuleRepository:
    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn

    def visible_rules(self, user_id: UUID, org_id: UUID | None) -> list[Rule]:
        rows = self._conn.execute(
            f"SELECT {_RULE} FROM app.feature_flag_rules "  # noqa: S608 - constants
            "WHERE (org_id IS NULL AND user_id IS NULL) OR user_id = %s OR org_id = %s",
            (user_id, org_id),
        ).fetchall()
        return [Rule(*row) for row in rows]

    def lock_organization(self, org_id: UUID | None, clerk_org_id: str) -> tuple[UUID, str] | None:
        row = self._conn.execute(
            "SELECT id, clerk_org_id FROM app.organizations "
            "WHERE (id = %s OR clerk_org_id = %s) AND deleted_at IS NULL FOR SHARE",
            (org_id, clerk_org_id),
        ).fetchone()
        return None if row is None else (row[0], row[1])

    def lock_user(self, user_id: UUID) -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM app.users WHERE id = %s AND deleted_at IS NULL FOR SHARE", (user_id,)
        ).fetchone()
        return row is not None

    def lock_rule(self, key: str, org_id: UUID | None, user_id: UUID | None) -> Rule | None:
        # One change at a time for a key and a subject, so that the value before is the one this change replaces.
        self._conn.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"feature_flags:{key}:{org_id}:{user_id}",)
        )
        row = self._conn.execute(
            f"SELECT {_RULE} FROM app.feature_flag_rules WHERE {_SUBJECT}",  # noqa: S608 - constants
            (key, org_id, user_id),
        ).fetchone()
        return None if row is None else Rule(*row)

    def save_rule(self, rule: Rule) -> None:
        self._conn.execute(
            f"INSERT INTO app.feature_flag_rules ({_RULE}) VALUES (%s, %s, %s, %s, %s) "  # noqa: S608 - constants
            "ON CONFLICT (key, org_id, user_id) DO UPDATE SET enabled = excluded.enabled, share = excluded.share, "
            "set_at = now()",
            (rule.key, rule.org_id, rule.user_id, rule.enabled, rule.share),
        )

    def delete_rule(self, key: str, org_id: UUID | None, user_id: UUID | None) -> None:
        self._conn.execute(
            f"DELETE FROM app.feature_flag_rules WHERE {_SUBJECT}",  # noqa: S608 - constants
            (key, org_id, user_id),
        )

    def all_rules(self) -> list[StoredRule]:
        rows = self._conn.execute(
            """
            SELECT r.key, r.org_id, r.user_id, r.enabled, r.share, o.clerk_org_id, r.set_at
            FROM app.feature_flag_rules r LEFT JOIN app.organizations o ON o.id = r.org_id
            ORDER BY r.key, r.user_id IS NOT NULL, r.org_id IS NOT NULL, o.clerk_org_id, r.user_id
            """
        ).fetchall()
        return [StoredRule(Rule(*row[:5]), row[5], row[6]) for row in rows]
