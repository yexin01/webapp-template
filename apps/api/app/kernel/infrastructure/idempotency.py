"""The stored responses of keyed creates, ``app.idempotency_keys`` (API-05): the SQL only.

``app.kernel.http.idempotency`` decides what a key means for a request. This repository reads and writes the key's
row: as ``app_api`` in the request's own transaction, where row-level security shows the caller's rows in the
request's context only, and as ``app_worker`` for the prune, which reads nothing but ``id`` and ``expires_at``. All
SQL uses bound parameters only.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

import psycopg

_FIND_PERSONAL = """
SELECT id, fingerprint, status, body, expires_at FROM app.idempotency_keys
WHERE user_id = %s AND org_id IS NULL AND method = %s AND route = %s AND idempotency_key = %s
"""
_FIND_IN_ORGANIZATION = """
SELECT id, fingerprint, status, body, expires_at FROM app.idempotency_keys
WHERE user_id = %s AND org_id = %s AND method = %s AND route = %s AND idempotency_key = %s
"""


@dataclass(frozen=True, slots=True)
class KeyScope:
    """What one key stands for: a key is one per user, context (an organization, or none), method and route."""

    user_id: UUID
    org_id: UUID | None
    method: str
    route: str
    key: str

    def lock_name(self) -> str:
        """The text whose ``hashtext`` names the key's advisory lock (``PgIdempotencyKeys.try_lock``). JSON, so no key
        can make two scopes read the same."""
        org = str(self.org_id) if self.org_id is not None else None
        parts = ["app.idempotency_keys", str(self.user_id), org, self.method, self.route, self.key]
        return json.dumps(parts, separators=(",", ":"))


@dataclass(frozen=True, slots=True)
class StoredResponse:
    """A key's row: the request it was first used for (its fingerprint), and the response that request got."""

    id: int
    fingerprint: bytes
    status: int
    body: str
    expires_at: datetime


class PgIdempotencyKeys:
    """The rows of ``app.idempotency_keys`` that the connection's role and context may see."""

    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn

    def try_lock(self, scope: KeyScope) -> str | None:
        """Take the key's transaction-level advisory lock, without waiting; ``None`` while another transaction holds
        it. Otherwise this transaction's ID, which ``save`` checks: the lock is released when the transaction ends,
        so the row must be written in the same one.

        The lock is a pair of 32-bit values, a key space PostgreSQL keeps apart from the single 64-bit values that the
        migration runner and modules lock (the ``hashtextextended`` of a name), so no key a client chooses can collide
        with theirs. The first value stands for this table, the second is the hash of the scope. Two scopes with the
        same hash only make the later one a 409 while the first is in flight: a row is read by its whole scope."""
        row = self._conn.execute(
            "SELECT CASE WHEN pg_try_advisory_xact_lock(hashtext('app.idempotency_keys'), hashtext(%s))"
            " THEN pg_current_xact_id()::text END",
            (scope.lock_name(),),
        ).fetchone()
        return None if row is None or row[0] is None else str(row[0])

    def find(self, scope: KeyScope) -> StoredResponse | None:
        """The key's row, if the caller may see it. Call it after ``try_lock``, in its own statement: read committed
        takes a snapshot per statement, so it sees the row of a transaction that committed before the lock was free."""
        if scope.org_id is None:
            params: tuple[object, ...] = (scope.user_id, scope.method, scope.route, scope.key)
            row = self._conn.execute(_FIND_PERSONAL, params).fetchone()
        else:
            params = (scope.user_id, scope.org_id, scope.method, scope.route, scope.key)
            row = self._conn.execute(_FIND_IN_ORGANIZATION, params).fetchone()
        if row is None:
            return None
        return StoredResponse(id=row[0], fingerprint=bytes(row[1]), status=row[2], body=row[3], expires_at=row[4])

    def forget(self, stored: StoredResponse) -> None:
        """Delete an expired row, so the key can be stored again."""
        self._conn.execute("DELETE FROM app.idempotency_keys WHERE id = %s", (stored.id,))

    def save(
        self,
        scope: KeyScope,
        *,
        fingerprint: bytes,
        status: int,
        body: str,
        created_at: datetime,
        expires_at: datetime,
    ) -> str:
        """Store the response of the request the key was first used for; returns this transaction's ID."""
        row = self._conn.execute(
            """
            INSERT INTO app.idempotency_keys
              (user_id, org_id, method, route, idempotency_key, fingerprint, status, body, created_at, expires_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING pg_current_xact_id()::text
            """,
            (
                scope.user_id,
                scope.org_id,
                scope.method,
                scope.route,
                scope.key,
                fingerprint,
                status,
                body,
                created_at,
                expires_at,
            ),
        ).fetchone()
        if row is None:  # an INSERT ... VALUES returns its row or raises
            raise RuntimeError("The idempotency key was not stored.")
        return str(row[0])

    def prune(self, now: datetime, limit: int) -> int:
        """As the worker: delete up to ``limit`` rows that expired at ``now`` or before, the oldest first."""
        with self._conn.cursor() as cur:
            cur.execute(
                """
                DELETE FROM app.idempotency_keys WHERE id IN (
                  SELECT id FROM app.idempotency_keys WHERE expires_at <= %s ORDER BY expires_at LIMIT %s
                )
                """,
                (now, limit),
            )
            return cur.rowcount
