"""The console's statements, and where the release's migration files are read."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from app.kernel.infrastructure import config, migrations
from app.kernel.pagination import PageCursor
from app.modules.backoffice.domain import EventGroup, RunRecord, StoredDeadEvent

# One statement, four bounded reads, each in the order of the index that holds its state (migrations 20261014000002,
# 20261015000003 and 20261226000400), so none of them reads the rest of the table. The states are literals, not
# parameters, so that PostgreSQL can tell that each partial index covers them. No statement here reads ``payload``.
_OUTBOX_GROUPS = """
SELECT status, event_type, count(*) AS events, min(occurred_at) AS first_occurred_at
FROM (
  (SELECT status, event_type, occurred_at FROM app.outbox WHERE status = 'pending'
   ORDER BY occurred_at, id LIMIT %(cap)s)
  UNION ALL
  (SELECT status, event_type, occurred_at FROM app.outbox WHERE status = 'processing'
   ORDER BY locked_until LIMIT %(cap)s)
  UNION ALL
  (SELECT status, event_type, occurred_at FROM app.outbox WHERE status = 'processed'
   ORDER BY processed_at DESC LIMIT %(cap)s)
  UNION ALL
  (SELECT status, event_type, occurred_at FROM app.outbox WHERE status = 'dead'
   ORDER BY occurred_at DESC, id DESC LIMIT %(cap)s)
) AS counted
GROUP BY status, event_type
"""

_DEAD_COLUMNS = "id, event_type, attempts, occurred_at, available_at, last_error"
_DEAD_FIRST = (
    f"SELECT {_DEAD_COLUMNS} FROM app.outbox WHERE status = 'dead' "  # noqa: S608 - constants
    "ORDER BY occurred_at DESC, id DESC LIMIT %(limit)s"
)
_DEAD_AFTER = (
    f"SELECT {_DEAD_COLUMNS} FROM app.outbox WHERE status = 'dead' "  # noqa: S608 - constants
    "AND (occurred_at, id) < (%(after_at)s, %(after_id)s) ORDER BY occurred_at DESC, id DESC LIMIT %(limit)s"
)


def _dead(row: dict[str, Any]) -> StoredDeadEvent:
    return StoredDeadEvent(
        row["id"], row["event_type"], row["attempts"], row["occurred_at"], row["available_at"], row["last_error"]
    )


class PgBackofficeRepository:
    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn

    def outbox_groups(self, cap: int) -> list[EventGroup]:
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(_OUTBOX_GROUPS, {"cap": cap})
            return [EventGroup(**row) for row in cur.fetchall()]

    def dead_events(self, limit: int, after: PageCursor | None) -> list[StoredDeadEvent]:
        query = _DEAD_FIRST
        values: dict[str, object] = {"limit": limit}
        if after is not None:
            query = _DEAD_AFTER
            values |= {"after_at": after.created_at, "after_id": after.id}
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(query, values)
            return [_dead(row) for row in cur.fetchall()]

    def retry_dead(self, ids: Sequence[UUID], now: datetime) -> list[StoredDeadEvent]:
        # The rows are locked as they are read, so what is given back is what the update replaced.
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                WITH dead AS MATERIALIZED (
                  SELECT id, event_type, attempts, occurred_at, available_at, last_error FROM app.outbox
                  WHERE id = ANY(%(ids)s) AND status = 'dead'
                  FOR UPDATE
                )
                UPDATE app.outbox AS o
                SET status = 'pending', attempts = 0, available_at = %(now)s, locked_until = NULL,
                    processed_at = NULL, last_error = NULL
                FROM dead
                WHERE o.id = dead.id
                RETURNING dead.*
                """,
                {"ids": list(ids), "now": now},
            )
            return [_dead(row) for row in cur.fetchall()]

    def job_started(self, name: str, started_at: datetime, *, stale_after: datetime) -> None:
        self._conn.execute(
            """
            INSERT INTO app.job_outcomes AS o (job_name, started_at) VALUES (%(name)s, %(started_at)s)
            ON CONFLICT (job_name) DO UPDATE
              SET started_at = EXCLUDED.started_at, ended_at = NULL, outcome = NULL, error_type = NULL,
                  error_code = NULL
              WHERE o.started_at <= EXCLUDED.started_at OR o.started_at > %(stale_after)s
            """,
            {"name": name, "started_at": started_at, "stale_after": stale_after},
        )

    def job_ended(
        self,
        name: str,
        started_at: datetime,
        *,
        ended_at: datetime,
        outcome: str,
        error_type: str | None,
        error_code: str | None,
    ) -> None:
        self._conn.execute(
            """
            UPDATE app.job_outcomes
            SET ended_at = %(ended_at)s, outcome = %(outcome)s, error_type = %(error_type)s,
                error_code = %(error_code)s
            WHERE job_name = %(name)s AND started_at = %(started_at)s
            """,
            {
                "name": name,
                "started_at": started_at,
                "ended_at": ended_at,
                "outcome": outcome,
                "error_type": error_type,
                "error_code": error_code,
            },
        )

    def job_runs(self, names: Sequence[str]) -> list[RunRecord]:
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                "SELECT job_name AS name, started_at, ended_at, outcome, error_type, error_code "
                "FROM app.job_outcomes WHERE job_name = ANY(%(names)s)",
                {"names": list(names)},
            )
            return [RunRecord(**row) for row in cur.fetchall()]

    def applied_migrations(self) -> dict[str, datetime]:
        # A function of its own role reads the ledger, which no runtime role may (migration 20261226000400).
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute("SELECT version, applied_at FROM app.applied_migrations()")
            return {row["version"]: row["applied_at"] for row in cur.fetchall()}


class CheckoutMigrations:
    """The migration files of the repository this code runs from. A deployed bundle holds only the API package, so it
    has none (``app.kernel.infrastructure.config.REPO_ROOT``)."""

    def versions(self) -> list[str] | None:
        if config.REPO_ROOT is None:
            return None
        return [migration.version for migration in migrations.discover()]
