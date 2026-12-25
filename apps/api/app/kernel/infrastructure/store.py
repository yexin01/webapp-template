"""PostgreSQL adapter for the kernel's own store: health, rate-limit counters,
the outbox, and job runs, plus the SQL behind the kernel facilities every
transaction offers (``Tx.record``, ``Tx.audit``, ``Tx.lock_my_role``). All SQL
uses bound parameters only."""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.kernel.errors import DependencyUnavailableError
from app.kernel.events import DomainEvent, StoredEvent
from app.kernel.ports import AuditEntry, ConnectionDescription, JobRun, LoginRole
from app.kernel.tenancy import Role

logger = logging.getLogger(__name__)

_MAX_ERROR_LENGTH = 500

# The tables this store reads and writes, and the one of keyed creates (``app.kernel.infrastructure.idempotency``). A
# schema ``app`` without one of them is not migrated (nothing migrates on deploy), and every route that needs it fails.
KERNEL_TABLES = ("idempotency_keys", "job_runs", "outbox", "rate_limit_counters")
# Which of KERNEL_TABLES schema ``app`` lacks, read from catalogs every role can read. Takes ``%(kernel_tables)s``.
_MISSING_KERNEL_TABLES_SQL = """ARRAY(
  SELECT t.name FROM unnest(%(kernel_tables)s::text[]) AS t(name)
  WHERE NOT EXISTS (
    SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'app' AND c.relname = t.name AND c.relkind IN ('r', 'p')
  )
  ORDER BY 1
)"""

# What the login role could do in a query that does not switch role. Reads catalogs every role can read.
# A member of a CREATEROLE role counts: before PostgreSQL 16 that role can add its members to any other role that
# is not a superuser, the owner of the tables included.
_LOGIN_ROLE_SQL = """
SELECT s.rolsuper AS superuser, s.rolbypassrls AS bypass_rls, s.rolcreaterole AS create_role,
  EXISTS (
    SELECT 1 FROM pg_roles r
    WHERE (r.rolsuper OR r.rolbypassrls OR r.rolcreaterole) AND r.oid <> s.oid AND pg_has_role(s.oid, r.oid, 'MEMBER')
  ) AS privileged_membership,
  ARRAY(
    SELECT c.relname::text FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'app' AND c.relkind IN ('r', 'p', 'v', 'm') AND pg_has_role(s.oid, c.relowner, 'MEMBER')
    ORDER BY 1
  ) AS owned_tables
FROM pg_roles s WHERE s.rolname = session_user
"""


def describe_login_role(conn: psycopg.Connection) -> LoginRole:
    """The role this connection logged in as, whatever role the transaction has switched to."""
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(_LOGIN_ROLE_SQL)
        row = cur.fetchone()
    if row is None:  # pragma: no cover - the login role is always in pg_roles
        raise RuntimeError("login role description unavailable")
    return LoginRole(
        superuser=row["superuser"],
        bypass_rls=row["bypass_rls"],
        create_role=row["create_role"],
        privileged_membership=row["privileged_membership"],
        owned_tables=tuple(row["owned_tables"]),
    )


def insert_outbox_event(conn: psycopg.Connection, event: DomainEvent, now: datetime | None) -> UUID:
    """Append ``event`` to the outbox in the connection's transaction, and return its ID.

    ``now`` is the application clock's time, which schedules outbox work (the
    database's clock does not), so occurrence, availability, leases, and
    backoff all use one timeline. Without a clock, the database's ``now()``
    stands in.
    """
    # The ID is generated here: RETURNING would need a SELECT policy, and
    # request roles may only append to the outbox.
    event_id = uuid4()
    conn.execute(
        """
        INSERT INTO app.outbox (id, event_type, payload, occurred_at, available_at)
        VALUES (%s, %s, %s, coalesce(%s, now()), coalesce(%s, now()))
        """,
        (event_id, event.event_type, Jsonb(event.payload()), now, now),
    )
    return event_id


_OUTBOX_PROBE = "INSERT INTO app.outbox (id, event_type, payload, occurred_at, available_at) "


class OutboxInsertNotGrantedError(Exception):
    """The role may not insert into app.outbox at all: its privilege, not a policy, is missing."""


def refused_outbox_event_types(conn: psycopg.Connection, event_types: Iterable[str]) -> list[str]:
    """Which of ``event_types`` the outbox insert policies refuse the connection's role, in its context; sorted.

    Each type is appended as ``insert_outbox_event`` appends an event, in a savepoint that is always rolled back:
    the policies decide, as for a request, and no row is kept or seen by another session. PostgreSQL refuses a
    missing privilege and a policy with the same error (``InsufficientPrivilege``), so the privilege is checked first,
    by an insert of no row, which no policy sees: without it, ``OutboxInsertNotGrantedError`` is raised before any
    type is tried. Any other error is raised as it is, so each type returned is one a policy refused.
    """
    try:
        with conn.transaction(force_rollback=True):
            conn.execute(_OUTBOX_PROBE + "SELECT NULL, NULL, NULL, NULL, NULL WHERE false")
    except psycopg.errors.InsufficientPrivilege as error:
        raise OutboxInsertNotGrantedError from error
    refused: list[str] = []
    for event_type in sorted(set(event_types)):
        try:
            with conn.transaction(force_rollback=True):
                conn.execute(_OUTBOX_PROBE + "VALUES (%s, %s, %s, now(), now())", (uuid4(), event_type, Jsonb({})))
        except psycopg.errors.InsufficientPrivilege:
            refused.append(event_type)
    return refused


def insert_audit_entry(conn: psycopg.Connection, entry: AuditEntry, impersonator_clerk_id: str | None) -> None:
    """Append ``entry`` to the audit log in the connection's transaction.

    ``impersonator_clerk_id`` names who acts as the user when the session was started by someone else.
    """
    conn.execute(
        """
        INSERT INTO app.audit_log
          (actor_user_id, org_id, action, target_type, target_id, outcome, request_id, impersonator_clerk_id)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            entry.actor_user_id,
            entry.org_id,
            entry.action,
            entry.target_type,
            entry.target_id,
            entry.outcome,
            entry.request_id,
            impersonator_clerk_id,
        ),
    )


def lock_my_membership(conn: psycopg.Connection, org_id: UUID) -> Role | None:
    """Re-read the caller's role in ``org_id`` and lock the membership until the transaction ends.

    None when the caller has no membership there.
    """
    row = conn.execute("SELECT app.lock_my_membership(%s)", (org_id,)).fetchone()
    return Role(row[0]) if row and row[0] else None


class PgKernelStore:
    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn

    def _one(self, query: str, params: Sequence[object] | Mapping[str, object] = ()) -> dict[str, Any] | None:
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(query, params)
            return cur.fetchone()

    def _all(self, query: str, params: Sequence[object] | Mapping[str, object] = ()) -> list[dict[str, Any]]:
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(query, params)
            return cur.fetchall()

    # -- Health ---------------------------------------------------------------

    def ping(self) -> None:
        """Raise unless the database answers and holds the kernel's tables.

        ``SELECT 1`` would also answer on a database nothing was migrated into, and readiness would say "ready"
        while every route failed on a missing table.
        """
        row = self._one(
            f"SELECT {_MISSING_KERNEL_TABLES_SQL} AS missing_tables",
            {"kernel_tables": list(KERNEL_TABLES)},
        )
        missing = list(row["missing_tables"]) if row else list(KERNEL_TABLES)
        if missing:
            logger.warning("database_not_migrated", extra={"missing_tables": ", ".join(missing)})
            raise DependencyUnavailableError("The database schema is not migrated.")

    def describe_connection(self) -> ConnectionDescription:
        # The catalogs read here are readable by every role, including app_api.
        row = self._one(
            f"""
            SELECT current_user AS role, current_setting('server_version') AS server_version,
              current_setting('row_security') = 'on' AS row_security,
              coalesce(current_setting('app.user_id', true), '') <> '' AS tenant_context_set,
              r.rolsuper AS superuser, r.rolbypassrls AS bypass_rls,
              ARRAY(
                SELECT c.relname::text FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'app' AND c.relkind IN ('r', 'p')
                  AND NOT (c.relrowsecurity AND c.relforcerowsecurity)
                ORDER BY 1
              ) AS unprotected_tables,
              ARRAY(
                SELECT c.relname::text FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'app' AND c.relkind IN ('r', 'p')
                  AND pg_has_role(current_user, c.relowner, 'USAGE')
                ORDER BY 1
              ) AS owned_tables,
              {_MISSING_KERNEL_TABLES_SQL} AS missing_tables
            FROM pg_roles r WHERE r.rolname = current_user
            """,  # noqa: S608 - a constant, no input
            {"kernel_tables": list(KERNEL_TABLES)},
        )
        if row is None:  # pragma: no cover - the current role is always in pg_roles
            raise RuntimeError("connection description unavailable")
        return ConnectionDescription(
            role=row["role"],
            server_version=row["server_version"].split(" ")[0],
            row_security=row["row_security"],
            tenant_context_set=row["tenant_context_set"],
            superuser=row["superuser"],
            bypass_rls=row["bypass_rls"],
            unprotected_tables=tuple(row["unprotected_tables"]),
            owned_tables=tuple(row["owned_tables"]),
            missing_tables=tuple(row["missing_tables"]),
            login=describe_login_role(self._conn),
        )

    # -- Rate limits ------------------------------------------------------------

    def increment_counter(self, bucket_key: str, window_start: datetime) -> int:
        row = self._one(
            """
            INSERT INTO app.rate_limit_counters (bucket_key, window_start, hits) VALUES (%s, %s, 1)
            ON CONFLICT (bucket_key, window_start) DO UPDATE SET hits = app.rate_limit_counters.hits + 1
            RETURNING hits
            """,
            (bucket_key, window_start),
        )
        return int(row["hits"]) if row else 0

    # pack:ocr:start
    def add_to_counter(self, bucket_key: str, window_start: datetime, amount: int, limit: int | None) -> int | None:
        # One statement: a concurrent add waits for this one's commit and checks its limit against the committed sum.
        row = self._one(
            """
            INSERT INTO app.rate_limit_counters AS c (bucket_key, window_start, hits)
            SELECT %(key)s, %(window)s, greatest(%(amount)s::int, 0)
            WHERE %(limit)s::int IS NULL OR %(amount)s::int <= %(limit)s::int
            ON CONFLICT (bucket_key, window_start) DO UPDATE SET hits = greatest(c.hits + %(amount)s::int, 0)
              WHERE %(limit)s::int IS NULL OR c.hits + %(amount)s::int <= %(limit)s::int
            RETURNING hits
            """,
            {"key": bucket_key, "window": window_start, "amount": amount, "limit": limit},
        )
        return int(row["hits"]) if row else None

    def read_counter(self, bucket_key: str, window_start: datetime) -> int:
        row = self._one(
            "SELECT hits FROM app.rate_limit_counters WHERE bucket_key = %s AND window_start = %s",
            (bucket_key, window_start),
        )
        return int(row["hits"]) if row else 0

    # pack:ocr:end

    def prune_counters(self, older_than: datetime, limit: int) -> int:
        with self._conn.cursor() as cur:
            cur.execute(
                """
                DELETE FROM app.rate_limit_counters WHERE (bucket_key, window_start) IN (
                  SELECT bucket_key, window_start FROM app.rate_limit_counters
                  WHERE window_start < %s LIMIT %s
                )
                """,
                (older_than, limit),
            )
            return cur.rowcount

    # -- Outbox -----------------------------------------------------------------

    def claim_outbox(
        self,
        *,
        limit: int,
        now: datetime,
        lease_seconds: int,
        max_attempts: int,
        ids: Sequence[UUID] | None,
        untried_since: datetime | None = None,
        only_types: Sequence[str] | None = None,
        without_types: Sequence[str] = (),
    ) -> list[StoredEvent]:
        """Lease up to ``limit`` pending, due events with attempts left, and return them in the order claimed.

        The events no worker has tried yet come first, then the retries, each kind in the order it fell due (ARCH-15;
        decided by the owner on 2026-12-16): no retry, not even one of an event that keeps killing its worker, holds
        back a first attempt. Among the retries the due time decides, so such an event still holds back the retries
        due after it. ``outbox_claim_order_idx`` (migration 20261216000300) has this order. With ``untried_since``,
        only the first kind is claimed, and of it only what fell due by then.

        ``only_types`` claims no event of another type, and ``without_types`` none of these: slow events are claimed
        apart from the others (``app.kernel.events``). The type is no column of the index, so a claim reads, and
        leaves, the events of the other kind that stand before the one it takes.

        A leased event is never re-leased here, even after its lease expired:
        ``expired_outbox_leases`` first turns it back into a retry (or a dead
        event), so the attempt limit holds.
        """
        # ``retried`` names the values of the index's first column, ``attempts > 0``: both of them, which every row
        # satisfies, or false alone. So PostgreSQL 17 reads each part of the index it needs from its start and stops
        # at the first event not yet due: a claim that finds nothing due reads a few index pages instead of every
        # pending event (tests/integration/test_outbox_claim_order.py).
        #
        # The claim is a materialized CTE, which is run once. As a sub-select of ``IN (...)`` it may be run once for
        # each row of the table, and ``SKIP LOCKED`` then hands every run the next event: more than ``limit`` were
        # leased, and only the first handled (the planner does so for a table its statistics show as empty).
        rows = self._all(
            """
            WITH due AS MATERIALIZED (
              SELECT id AS due_id FROM app.outbox
              WHERE status = 'pending' AND (attempts > 0) = ANY(%(retried)s::boolean[])
                AND available_at <= %(due_by)s AND attempts < %(max_attempts)s
                AND (%(ids)s::uuid[] IS NULL OR id = ANY(%(ids)s::uuid[]))
                AND (%(only_types)s::text[] IS NULL OR event_type = ANY(%(only_types)s::text[]))
                AND event_type <> ALL(%(without_types)s::text[])
              ORDER BY attempts > 0, available_at, id
              LIMIT %(limit)s
              FOR UPDATE SKIP LOCKED
            )
            UPDATE app.outbox o
            SET status = 'processing', attempts = o.attempts + 1, locked_until = %(lease_end)s
            FROM due
            WHERE o.id = due.due_id
            RETURNING o.id, o.event_type, o.payload, o.occurred_at, o.attempts, o.available_at
            """,
            {
                "lease_end": now + timedelta(seconds=lease_seconds),
                "due_by": now if untried_since is None else untried_since,
                "max_attempts": max_attempts,
                "ids": list(ids) if ids is not None else None,
                "only_types": list(only_types) if only_types is not None else None,
                "without_types": list(without_types),
                "retried": [False, True] if untried_since is None else [False],
                "limit": limit,
            },
        )
        # The claim's order: the update counted this attempt, so a first attempt now has 1.
        return [
            StoredEvent(r["id"], r["event_type"], r["payload"], r["occurred_at"], r["attempts"])
            for r in sorted(rows, key=lambda r: (r["attempts"] > 1, r["available_at"], r["id"]))
        ]

    # Completion and failure are fenced to the lease: a worker whose lease
    # expired (and whose event another worker re-leased) changes nothing.

    def complete_outbox(self, event_id: UUID, attempt: int, processed_at: datetime) -> bool:
        row = self._one(
            """
            UPDATE app.outbox SET status = 'processed', processed_at = %s, locked_until = NULL, last_error = NULL
            WHERE id = %s AND status = 'processing' AND attempts = %s RETURNING id
            """,
            (processed_at, event_id, attempt),
        )
        return row is not None

    def fail_outbox(self, event_id: UUID, attempt: int, error: str, retry_at: datetime | None) -> bool:
        row = self._one(
            """
            UPDATE app.outbox
            SET status = CASE WHEN %(retry_at)s::timestamptz IS NULL THEN 'dead' ELSE 'pending' END,
                available_at = coalesce(%(retry_at)s::timestamptz, available_at),
                locked_until = NULL,
                last_error = %(error)s
            WHERE id = %(id)s AND status = 'processing' AND attempts = %(attempt)s RETURNING id
            """,
            {"retry_at": retry_at, "error": error[:_MAX_ERROR_LENGTH], "id": event_id, "attempt": attempt},
        )
        return row is not None

    def put_off_outbox(self, event_id: UUID, attempt: int, error: str, until: datetime) -> bool:
        """Give the lease back as if it had never been taken: pending again, due at ``until``, without the attempt
        that the claim counted.

        The next claim therefore hands out the number ``attempt`` again, and the fence above still holds. A worker
        that may still be running with an earlier number lost its lease, and recording that loss counted the attempt:
        only the claim that is given back is uncounted, so an earlier number is never held again. And the worker that
        puts the event off records nothing after this.
        """
        row = self._one(
            """
            UPDATE app.outbox
            SET status = 'pending', attempts = attempts - 1, available_at = %(until)s, locked_until = NULL,
                last_error = %(error)s
            WHERE id = %(id)s AND status = 'processing' AND attempts = %(attempt)s RETURNING id
            """,
            {"until": until, "error": error[:_MAX_ERROR_LENGTH], "id": event_id, "attempt": attempt},
        )
        return row is not None

    def expired_outbox_leases(self, now: datetime, limit: int) -> list[tuple[UUID, int]]:
        """Leased events whose worker stopped (a crash or a platform timeout) before recording an outcome.

        The rows stay locked until the transaction ends, so concurrent drains
        skip them, and ``fail_outbox`` with the returned attempt is fenced as usual.
        """
        rows = self._all(
            """
            SELECT id, attempts FROM app.outbox
            WHERE status = 'processing' AND locked_until < %s
            ORDER BY locked_until, id
            LIMIT %s
            FOR UPDATE SKIP LOCKED
            """,
            (now, limit),
        )
        return [(r["id"], int(r["attempts"])) for r in rows]

    def dead_letter_exhausted_outbox(self, max_attempts: int, limit: int) -> int:
        """Pending events that already used ``max_attempts`` (it was lowered) can never be leased: mark them dead."""
        with self._conn.cursor() as cur:
            cur.execute(
                """
                WITH exhausted AS MATERIALIZED (
                  SELECT id FROM app.outbox
                  WHERE status = 'pending' AND attempts >= %s
                  LIMIT %s
                  FOR UPDATE SKIP LOCKED
                )
                UPDATE app.outbox o SET status = 'dead',
                  last_error = 'no attempts left: OUTBOX_MAX_ATTEMPTS is lower than the attempts already made'
                FROM exhausted
                WHERE o.id = exhausted.id
                """,
                (max_attempts, limit),
            )
            return cur.rowcount

    def prune_outbox(self, processed_before: datetime, limit: int) -> int:
        """Delete processed events past retention. Dead events stay for inspection."""
        with self._conn.cursor() as cur:
            cur.execute(
                """
                DELETE FROM app.outbox WHERE id IN (
                  SELECT id FROM app.outbox WHERE status = 'processed' AND processed_at < %s
                  ORDER BY processed_at LIMIT %s
                )
                """,
                (processed_before, limit),
            )
            return cur.rowcount

    # -- Job runs ---------------------------------------------------------------

    def claim_job_run(self, name: str, *, now: datetime, lease_until: datetime, spaced_before: datetime) -> bool:
        """One conditional upsert: of any number of concurrent claims, at most one finds the job free and spaced.

        A claim that finds the row held waits for the holder's commit, then re-checks the condition against
        the committed row, so it is refused instead of starting a second run.
        """
        row = self._one(
            """
            INSERT INTO app.job_runs AS j (job_name, started_at, lease_until)
            VALUES (%(name)s, %(now)s, %(lease_until)s)
            ON CONFLICT (job_name) DO UPDATE
              SET started_at = EXCLUDED.started_at, lease_until = EXCLUDED.lease_until
              WHERE j.lease_until <= %(now)s AND j.started_at <= %(spaced_before)s
            RETURNING j.job_name
            """,
            {"name": name, "now": now, "lease_until": lease_until, "spaced_before": spaced_before},
        )
        return row is not None

    def release_job_run(self, name: str, started_at: datetime, now: datetime) -> None:
        # Fenced to the run: one whose lease ran out, and whose job another run claimed since, changes nothing.
        self._one(
            """
            UPDATE app.job_runs SET lease_until = %(now)s
            WHERE job_name = %(name)s AND started_at = %(started_at)s AND lease_until > %(now)s
            RETURNING job_name
            """,
            {"name": name, "started_at": started_at, "now": now},
        )

    def job_run(self, name: str) -> JobRun | None:
        row = self._one("SELECT started_at, lease_until FROM app.job_runs WHERE job_name = %s", (name,))
        return JobRun(row["started_at"], row["lease_until"]) if row else None
