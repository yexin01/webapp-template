"""Every statement on the dismissals names the caller and the caller's context (TEN-03): row-level security filters
each as well, so behavior tests cannot tell the two guards apart."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from app.kernel.tenancy import ContextKind, Role, TenantContext
from app.modules.first_steps.adapters import PgDismissalRepository

USER, ORG = uuid.uuid4(), uuid.uuid4()
PERSONAL = TenantContext(USER, "user_a", ContextKind.PERSONAL)
ORGANIZATION = TenantContext(USER, "user_a", ContextKind.ORGANIZATION, ORG, "org_x", Role.MEMBER)
CONTEXTS = pytest.mark.parametrize(
    ("ctx", "predicate", "values"),
    [
        (PERSONAL, "user_id = %s AND org_id IS NULL", (USER,)),
        (ORGANIZATION, "user_id = %s AND org_id = %s", (USER, ORG)),
    ],
    ids=["personal", "organization"],
)


class Connection:
    def __init__(self) -> None:
        self.statements: list[tuple[str, tuple[Any, ...]]] = []

    def execute(self, query: str, params: Any) -> Any:
        self.statements.append((" ".join(query.split()), tuple(params)))
        return self

    def fetchone(self) -> None:
        return None


def sent(call: str, ctx: TenantContext) -> tuple[str, tuple[Any, ...]]:
    connection = Connection()
    getattr(PgDismissalRepository(connection), call)(ctx)  # type: ignore[arg-type]
    [statement] = connection.statements
    return statement


@CONTEXTS
def test_the_read_and_the_delete_name_the_caller(ctx: TenantContext, predicate: str, values: tuple[Any, ...]) -> None:
    for call, verb in (("is_dismissed", "SELECT"), ("restore", "DELETE")):
        sql, params = sent(call, ctx)
        assert sql.startswith(verb)
        assert f"FROM app.first_steps_dismissals WHERE {predicate}" in sql
        assert params == values


def test_the_insert_names_the_caller_and_the_organization_or_none_and_keeps_one_row() -> None:
    for ctx, org in ((PERSONAL, None), (ORGANIZATION, ORG)):
        sql, params = sent("dismiss", ctx)

        assert sql.startswith("INSERT INTO app.first_steps_dismissals (user_id, org_id) VALUES (%s, %s)")
        assert sql.endswith("ON CONFLICT (user_id, org_id) DO NOTHING")
        assert params == (USER, org)
