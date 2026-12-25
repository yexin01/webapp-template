"""Outgoing webhooks: PostgreSQL, and the one way to request an address a customer gave.

Row-level security filters every statement by the transaction's role and context; the explicit tenant filters are a
second guard, and what lets a page walk its index (``app.kernel.infrastructure.tenant_sql``). All SQL uses bound
parameters only.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from app.kernel.errors import DependencyUnavailableError, InvalidRequestError
from app.kernel.infrastructure.public_http import CertificateError, PublicHttp, TooSlowError
from app.kernel.infrastructure.tenant_sql import KEYSET_ORDER, keyset_filter, owner_columns, tenant_filter
from app.kernel.pagination import PageCursor
from app.kernel.public_events import EventOwner
from app.kernel.tenancy import TenantContext
from app.modules.outgoing_webhooks.domain import (
    Delivery,
    DeliveryStatus,
    DisabledReason,
    DueDelivery,
    Endpoint,
    Failure,
    Sent,
)

_ENDPOINT = (
    "id, org_id, url, events, disabled_reason, disabled_at, secret_version, previous_secret_until, created_at, "
    "revision, paused_until"
)
_DELIVERY = (
    "id, endpoint_id, event_name, status, attempts, response_status, failure, duration_ms, created_at, "
    "last_attempt_at, redeliveries"
)
# Whether the owner of the endpoint ``e`` is marked deleted, as the identity module marks an organization or a user
# that Clerk has deleted: nobody can act for it any more, and nothing is sent in its name (HOOK-02). The mark is
# what counts for a user too: their endpoints are deleted by ``forget_user``, on an event of its own that is handled
# after the mark is committed, and that may wait or fail.
_OWNER_DELETED = (
    "(EXISTS (SELECT 1 FROM app.organizations o WHERE o.id = e.org_id AND o.deleted_at IS NOT NULL)"
    " OR EXISTS (SELECT 1 FROM app.users u WHERE u.id = e.owner_user_id AND u.deleted_at IS NOT NULL))"
)


def _endpoint(row: Mapping[str, Any]) -> Endpoint:
    reason = row["disabled_reason"]
    return Endpoint(
        id=row["id"],
        org_id=row["org_id"],
        url=row["url"],
        events=tuple(row["events"]),
        disabled_reason=None if reason is None else DisabledReason(reason),
        disabled_at=row["disabled_at"],
        secret_version=row["secret_version"],
        previous_secret_until=row["previous_secret_until"],
        created_at=row["created_at"],
        revision=row["revision"],
        paused_until=row["paused_until"],
    )


def _delivery(row: Mapping[str, Any]) -> Delivery:
    failure = row["failure"]
    return Delivery(
        id=row["id"],
        endpoint_id=row["endpoint_id"],
        event_name=row["event_name"],
        status=DeliveryStatus(row["status"]),
        attempts=row["attempts"],
        response_status=row["response_status"],
        failure=None if failure is None else Failure(failure),
        duration_ms=row["duration_ms"],
        created_at=row["created_at"],
        last_attempt_at=row["last_attempt_at"],
        redeliveries=row["redeliveries"],
    )


class PublicHttpSender:
    """The one way an outgoing webhook leaves: ``PublicHttp``, which connects to public addresses only, checked at
    every attempt. Only the status of an answer comes back, or in one word why there was none (HOOK-05)."""

    def __init__(self, http: PublicHttp, *, deadline_seconds: float) -> None:
        self._http = http
        self._deadline = deadline_seconds

    def send(self, url: str, *, body: bytes, headers: Mapping[str, str]) -> Sent:
        try:
            status = self._http.send(url, body=body, headers=headers, deadline_seconds=self._deadline)
        except TooSlowError:
            return Sent(None, Failure.TIMEOUT)
        except CertificateError:
            return Sent(None, Failure.CERTIFICATE)
        except (InvalidRequestError, DependencyUnavailableError):
            return Sent(None, Failure.UNREACHABLE)
        return Sent(status)


class PgWebhookRepository:
    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn

    def _rows(self, sql: str, params: list[Any] | tuple[Any, ...]) -> list[dict[str, Any]]:
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, params)
            return cur.fetchall()

    def _changed(self, sql: str, params: list[Any] | tuple[Any, ...]) -> int:
        with self._conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.rowcount

    def endpoints(self, ctx: TenantContext) -> list[Endpoint]:
        tenant, params = tenant_filter(ctx)
        sql = f"SELECT {_ENDPOINT} FROM app.webhook_endpoints WHERE {tenant} {KEYSET_ORDER}"  # noqa: S608
        return [_endpoint(row) for row in self._rows(sql, params)]

    def endpoint(self, ctx: TenantContext, endpoint_id: UUID, *, for_update: bool = False) -> Endpoint | None:
        tenant, params = tenant_filter(ctx)
        lock = "FOR UPDATE" if for_update else ""
        sql = f"SELECT {_ENDPOINT} FROM app.webhook_endpoints WHERE id = %s AND {tenant} {lock}"  # noqa: S608
        rows = self._rows(sql, [endpoint_id, *params])
        return _endpoint(rows[0]) if rows else None

    def count_for_new_endpoint(self, ctx: TenantContext) -> int:
        tenant, params = tenant_filter(ctx)
        owner = ctx.org_id or ctx.user_id
        self._conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"webhook_endpoints:{owner}",))
        sql = f"SELECT count(*) AS n FROM app.webhook_endpoints WHERE {tenant}"  # noqa: S608
        return int(self._rows(sql, params)[0]["n"])

    def create(self, ctx: TenantContext, url: str, events: tuple[str, ...], now: datetime) -> Endpoint:
        org_id, owner_user_id = owner_columns(ctx)
        sql = f"""
            INSERT INTO app.webhook_endpoints (org_id, owner_user_id, created_by, url, events, created_at)
            VALUES (%s, %s, %s, %s, %s, %s) RETURNING {_ENDPOINT}
        """  # noqa: S608 - the column list is a constant
        return _endpoint(self._rows(sql, (org_id, owner_user_id, ctx.user_id, url, list(events), now))[0])

    def change(
        self,
        endpoint_id: UUID,
        *,
        url: str,
        events: tuple[str, ...],
        disabled_reason: DisabledReason | None,
        disabled_at: datetime | None,
        forget_failures: bool,
    ) -> Endpoint:
        sql = f"""
            UPDATE app.webhook_endpoints SET url = %(url)s, events = %(events)s, disabled_reason = %(reason)s,
              disabled_at = %(disabled_at)s,
              revision = revision + CASE WHEN url = %(url)s AND events = %(events)s::text[] THEN 0 ELSE 1 END,
              consecutive_failures = CASE WHEN %(forget)s THEN 0 ELSE consecutive_failures END,
              failing_since = CASE WHEN %(forget)s THEN NULL ELSE failing_since END,
              paused_until = CASE WHEN %(forget)s THEN NULL ELSE paused_until END
            WHERE id = %(id)s RETURNING {_ENDPOINT}
        """  # noqa: S608 - the column list is a constant
        params = {
            "id": endpoint_id,
            "url": url,
            "events": list(events),
            "reason": None if disabled_reason is None else disabled_reason.value,
            "disabled_at": disabled_at,
            "forget": forget_failures,
        }
        with self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, params)
            row = cur.fetchone()
        if row is None:  # pragma: no cover - the caller holds the row's lock
            raise RuntimeError("the endpoint is gone")
        return _endpoint(row)

    def delete(self, ctx: TenantContext, endpoint_id: UUID) -> bool:
        tenant, params = tenant_filter(ctx)
        sql = f"DELETE FROM app.webhook_endpoints WHERE id = %s AND {tenant}"  # noqa: S608
        return self._changed(sql, [endpoint_id, *params]) == 1

    def rotate(self, ctx: TenantContext, endpoint_id: UUID, version: int, previous_until: datetime) -> Endpoint | None:
        tenant, params = tenant_filter(ctx)
        sql = f"""
            UPDATE app.webhook_endpoints SET secret_version = secret_version + 1, previous_secret_until = %s
            WHERE id = %s AND secret_version = %s AND {tenant} RETURNING {_ENDPOINT}
        """  # noqa: S608 - fragments are constants
        rows = self._rows(sql, [previous_until, endpoint_id, version, *params])
        return _endpoint(rows[0]) if rows else None

    def deliveries(
        self, ctx: TenantContext, endpoint_id: UUID, limit: int, after: PageCursor | None, since: datetime
    ) -> list[Delivery]:
        tenant, params = tenant_filter(ctx)
        cursor, cursor_params = keyset_filter(after)
        sql = f"""
            SELECT {_DELIVERY} FROM app.webhook_deliveries
            WHERE endpoint_id = %s AND {tenant} AND created_at >= %s {cursor}
            {KEYSET_ORDER} LIMIT %s
        """  # noqa: S608 - fragments are constants
        rows = self._rows(sql, [endpoint_id, *params, since, *cursor_params, limit])
        return [_delivery(row) for row in rows]

    def redeliver(self, ctx: TenantContext, endpoint_id: UUID, delivery_id: UUID, since: datetime) -> Delivery | None:
        tenant, params = tenant_filter(ctx)
        sql = f"""
            UPDATE app.webhook_deliveries SET status = 'pending', redeliveries = redeliveries + 1,
              response_status = NULL, failure = NULL, duration_ms = NULL
            WHERE id = %s AND endpoint_id = %s AND created_at >= %s AND {tenant}
            RETURNING {_DELIVERY}
        """  # noqa: S608 - fragments are constants
        rows = self._rows(sql, [delivery_id, endpoint_id, since, *params])
        return _delivery(rows[0]) if rows else None

    def add_delivery(
        self, endpoint_id: UUID, event_name: str, source_event_id: UUID, body: str, now: datetime
    ) -> Delivery | None:
        sql = f"""
            INSERT INTO app.webhook_deliveries (endpoint_id, event_name, source_event_id, body, created_at)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT ON CONSTRAINT webhook_deliveries_once DO NOTHING
            RETURNING {_DELIVERY}
        """  # noqa: S608 - the column list is a constant
        rows = self._rows(sql, (endpoint_id, event_name, source_event_id, body, now))
        return _delivery(rows[0]) if rows else None

    def subscribed(self, owner: EventOwner, event_name: str) -> list[UUID]:
        column, value = ("org_id", owner.org_id) if owner.org_id else ("owner_user_id", owner.user_id)
        sql = f"""
            SELECT id FROM app.webhook_endpoints e
            WHERE {column} = %s AND disabled_reason IS NULL AND %s = ANY (events) AND NOT {_OWNER_DELETED}
        """  # noqa: S608 - the column is one of two constants
        return [row["id"] for row in self._rows(sql, (value, event_name))]

    def due(self, delivery_id: UUID) -> DueDelivery | None:
        rows = self._rows(f"SELECT {_DELIVERY}, body FROM app.webhook_deliveries WHERE id = %s", (delivery_id,))  # noqa: S608
        if not rows:
            return None
        delivery = _delivery(rows[0])
        sql = f"""
            SELECT {_ENDPOINT}, {_OWNER_DELETED} AS owner_deleted
            FROM app.webhook_endpoints e WHERE id = %s
        """  # noqa: S608 - fragments are constants
        endpoints = self._rows(sql, (delivery.endpoint_id,))
        if not endpoints:
            return None
        endpoint = endpoints[0]
        return DueDelivery(delivery, rows[0]["body"], _endpoint(endpoint), endpoint["owner_deleted"])

    def finish(
        self,
        delivery_id: UUID,
        redeliveries: int,
        *,
        status: DeliveryStatus,
        attempted_at: datetime | None,
        response_status: int | None = None,
        failure: Failure | None = None,
        duration_ms: int | None = None,
    ) -> bool:
        sql = """
            UPDATE app.webhook_deliveries SET status = %(status)s, response_status = %(response)s,
              failure = %(failure)s, duration_ms = %(duration)s,
              attempts = attempts + CASE WHEN %(at)s::timestamptz IS NULL THEN 0 ELSE 1 END,
              last_attempt_at = COALESCE(%(at)s::timestamptz, last_attempt_at)
            WHERE id = %(id)s AND redeliveries = %(round)s AND status = 'pending'
        """
        params = {
            "id": delivery_id,
            "round": redeliveries,
            "status": status.value,
            "response": response_status,
            "failure": None if failure is None else failure.value,
            "duration": duration_ms,
            "at": attempted_at,
        }
        with self._conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.rowcount == 1

    def lock(self, endpoint_id: UUID) -> None:
        # NO KEY UPDATE is what a write of these columns takes, and lets a delivery be added to the endpoint meanwhile.
        self._conn.execute("SELECT 1 FROM app.webhook_endpoints WHERE id = %s FOR NO KEY UPDATE", (endpoint_id,))

    def put_aside(self, endpoint_id: UUID, url: str, until: datetime) -> None:
        sql = "UPDATE app.webhook_endpoints SET paused_until = %s WHERE id = %s AND url = %s"
        self._changed(sql, (until, endpoint_id, url))

    def heard(self, endpoint_id: UUID, url: str) -> None:
        sql = """
            UPDATE app.webhook_endpoints SET paused_until = NULL
            WHERE id = %s AND url = %s AND paused_until IS NOT NULL
        """
        self._changed(sql, (endpoint_id, url))

    def arrived(self, endpoint_id: UUID, url: str) -> None:
        sql = """
            UPDATE app.webhook_endpoints SET consecutive_failures = 0, failing_since = NULL
            WHERE id = %s AND url = %s AND consecutive_failures > 0
        """
        self._changed(sql, (endpoint_id, url))

    def failed(self, endpoint_id: UUID, url: str, now: datetime) -> tuple[int, datetime] | None:
        sql = """
            UPDATE app.webhook_endpoints
            SET consecutive_failures = consecutive_failures + 1, failing_since = COALESCE(failing_since, %s)
            WHERE id = %s AND url = %s AND disabled_reason IS NULL
            RETURNING consecutive_failures, failing_since
        """
        rows = self._rows(sql, (now, endpoint_id, url))
        return (rows[0]["consecutive_failures"], rows[0]["failing_since"]) if rows else None

    def turn_off(self, endpoint_id: UUID, url: str, reason: DisabledReason, now: datetime) -> None:
        sql = """
            UPDATE app.webhook_endpoints SET disabled_reason = %s, disabled_at = %s
            WHERE id = %s AND url = %s AND disabled_reason IS NULL
        """
        self._changed(sql, (reason.value, now, endpoint_id, url))

    def forget_user(self, user_id: UUID) -> int:
        return self._changed("DELETE FROM app.webhook_endpoints WHERE owner_user_id = %s", (user_id,))

    def prune(self, before: datetime, limit: int) -> int:
        sql = """
            DELETE FROM app.webhook_deliveries WHERE id IN (
              SELECT id FROM app.webhook_deliveries WHERE created_at < %s ORDER BY created_at LIMIT %s
            )
        """
        return self._changed(sql, (before, limit))
