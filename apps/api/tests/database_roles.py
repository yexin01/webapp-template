"""The API's database role in tests: ``app_api`` with the ``app.*`` context a request sets, under row-level security.

The generated module test (``scripts/templates/module/test_module.py.tmpl``) and an adopter's own tests of a table's
policies import these instead of copying them.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any

import psycopg
from psycopg.sql import SQL, Identifier

from tests.conftest import superuser_query


def _act_as_api_role(conn: psycopg.Connection[Any], context: dict[str, str]) -> None:
    conn.execute("SET LOCAL ROLE app_api")
    for key, value in context.items():
        conn.execute("SELECT set_config(%s, %s, true)", (f"app.{key}", value))


@contextmanager
def api_role(url: str, **context: str) -> Iterator[psycopg.Connection[Any]]:
    """The request role with the given app.* context, bypassing the application's own filters."""
    with psycopg.connect(url) as conn, conn.transaction():
        _act_as_api_role(conn, context)
        yield conn


@contextmanager
def api_role_rolled_back(url: str, **context: str) -> Iterator[psycopg.Connection[Any]]:
    """``api_role`` with everything rolled back, for statements that change rows."""
    with psycopg.connect(url) as conn, conn.transaction(force_rollback=True):
        _act_as_api_role(conn, context)
        yield conn


@contextmanager
def api_role_with_update_grant(
    url: str, table: str, columns: Sequence[str], **context: str
) -> Iterator[psycopg.Connection[Any]]:
    """``api_role`` with UPDATE granted on ``columns`` of ``table`` (schema-qualified: ``app.projects``), and everything
    rolled back.

    Name the tenant keys among the columns when the test is about a policy: a refusal then comes from the policy,
    not from a missing column privilege.
    """
    grant = SQL("GRANT UPDATE ({}) ON {} TO app_api").format(
        SQL(", ").join(Identifier(column) for column in columns), Identifier(*table.split("."))
    )
    with psycopg.connect(url) as conn, conn.transaction(force_rollback=True):
        conn.execute(grant)
        _act_as_api_role(conn, context)
        yield conn


def one_id(url: str, sql: str, value: str) -> str:
    rows = superuser_query(url, sql, (value,))
    assert len(rows) == 1, (sql, value)
    return str(rows[0][0])
