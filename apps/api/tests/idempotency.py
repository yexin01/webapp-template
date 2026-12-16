"""``Idempotency-Key`` helpers for tests (API-05): a key still in flight, and a key's stored row.

The generated module test (``scripts/templates/module/test_module.py.tmpl``) imports these instead of copying them.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from uuid import UUID

import psycopg

from app.kernel.infrastructure.idempotency import KeyScope
from tests.conftest import superuser_query


def key_scope(url: str, *, user: str, route: str, key: str, org: str | None = None, method: str = "POST") -> KeyScope:
    """The scope of ``key`` for the Clerk user ``user`` (and the Clerk organization ``org``) on ``route``, the route
    template without ``/api/v1`` (``/projects``, ``/orgs/{org_id}/projects``): the request log's path."""
    [(user_id,)] = superuser_query(url, "SELECT id FROM app.users WHERE clerk_user_id = %s", (user,))
    org_id: UUID | None = None
    if org is not None:
        [(org_id,)] = superuser_query(url, "SELECT id FROM app.organizations WHERE clerk_org_id = %s", (org,))
    return KeyScope(user_id, org_id, method, route, key)


@contextmanager
def key_in_flight(url: str, scope: KeyScope) -> Iterator[None]:
    """Hold the advisory lock that a request with this key holds until its transaction ends, as a first request that
    is still running would. Written out here rather than taken from the application, so the two must agree."""
    with psycopg.connect(url) as conn, conn.transaction(force_rollback=True):
        conn.execute(
            "SELECT pg_advisory_xact_lock(hashtext('app.idempotency_keys'), hashtext(%s))", (scope.lock_name(),)
        )
        yield


def stored_keys(url: str) -> list[tuple[Any, ...]]:
    """Every stored key, as the administrator sees it: the key, method, route, status, body, and lifetime."""
    return superuser_query(
        url,
        "SELECT idempotency_key, method, route, status, body, created_at, expires_at FROM app.idempotency_keys "
        "ORDER BY id",
    )
