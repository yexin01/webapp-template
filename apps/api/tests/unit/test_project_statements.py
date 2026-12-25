"""Every statement a project repository sends is scoped to the caller's tenant (DB-02).

A read and a delete carry their own tenant predicate, and an insert names its owner. Row-level security filters
each statement as well, so behavior tests cannot tell the two guards apart: a statement that lost its predicate
still returns the right rows. The predicate is the second, independent guard, and it is what lets a list page walk
the page index, so these tests read the statements themselves.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from app.kernel.infrastructure.tenant_sql import owner_columns, tenant_filter
from app.kernel.tenancy import ContextKind, Role, TenantContext
from app.modules.projects.adapters import PgProjectRepository

USER, ORG, PROJECT = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
PERSONAL = TenantContext(USER, "user_a", ContextKind.PERSONAL)
ORGANIZATION = TenantContext(USER, "user_a", ContextKind.ORGANIZATION, ORG, "org_x", Role.MEMBER)
CONTEXTS = pytest.mark.parametrize("ctx", [PERSONAL, ORGANIZATION], ids=["personal", "organization"])


class RecordingCursor:
    rowcount = 1

    def __init__(self, statements: list[tuple[str, tuple[Any, ...]]]) -> None:
        self._statements = statements

    def __enter__(self) -> RecordingCursor:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def execute(self, query: str, params: Any) -> None:
        self._statements.append((" ".join(query.split()), tuple(params)))

    def fetchall(self) -> list[Any]:
        return []

    def fetchone(self) -> dict[str, Any]:
        return {"id": PROJECT, "name": "named", "org_id": None, "created_by": USER, "created_at": None}


class RecordingConnection:
    def __init__(self) -> None:
        self.statements: list[tuple[str, tuple[Any, ...]]] = []

    def cursor(self, **_: Any) -> RecordingCursor:
        return RecordingCursor(self.statements)


@CONTEXTS
def test_the_list_statement_names_the_callers_tenant(ctx: TenantContext) -> None:
    connection = RecordingConnection()
    PgProjectRepository(connection).list(ctx, 10, None)  # type: ignore[arg-type]
    [(sql, values)] = connection.statements
    predicate, params = tenant_filter(ctx)
    assert f"WHERE {predicate}" in sql
    assert values[: len(params)] == params


# pack:mcp:start
@CONTEXTS
def test_the_statement_for_one_project_names_the_callers_tenant(ctx: TenantContext) -> None:
    connection = RecordingConnection()
    PgProjectRepository(connection).get(ctx, PROJECT)  # type: ignore[arg-type]
    [(sql, values)] = connection.statements
    predicate, params = tenant_filter(ctx)
    assert f"WHERE id = %s AND {predicate}" in sql
    assert values == (PROJECT, *params)


# pack:mcp:end
@CONTEXTS
def test_the_delete_statement_names_the_callers_tenant(ctx: TenantContext) -> None:
    connection = RecordingConnection()
    PgProjectRepository(connection).delete(ctx, PROJECT)  # type: ignore[arg-type]
    [(sql, values)] = connection.statements
    predicate, params = tenant_filter(ctx)
    assert f"WHERE id = %s AND {predicate}" in sql
    assert values == (PROJECT, *params)


@CONTEXTS
def test_the_insert_names_the_callers_tenant_as_the_owner(ctx: TenantContext) -> None:
    connection = RecordingConnection()
    PgProjectRepository(connection).create(ctx, "named")  # type: ignore[arg-type]
    [(sql, values)] = connection.statements
    assert sql.startswith("INSERT INTO app.projects (org_id, owner_user_id, created_by, name) VALUES (%s, %s, %s, %s)")
    assert values == (*owner_columns(ctx), USER, "named")
