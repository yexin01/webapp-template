"""Row-level security checks a membership once per statement, not once for every row a statement reads.

A policy whose subquery names the row (``m.org_id = projects.org_id``) runs as a correlated SubPlan for each row a
statement reaches, so an unpaged count, update or delete over a large organization pays for the membership check
once per row. Written against the context instead (``m.org_id = (SELECT app.ctx_org_id())``, with every
``app.ctx_*()`` call in a ``(SELECT ...)``), the check runs once per statement, as an InitPlan.

For every table in schema ``app`` and every command the request role may run on it, these tests read the plan of a
statement that names no row, as ``app_api`` in an organization's context, and refuse a SubPlan. A generated module's
table is covered as well: it is in the catalog when ``pnpm test:new-module`` runs the suite. So is every policy whose
command ``app_api`` may not run yet (UPDATE on ``app.projects`` and on a generated module's table, until an adopter
grants a column), and the module template's own policies: each is read with its command granted, in a transaction
that is rolled back.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import psycopg
import pytest
from psycopg import sql

from app.kernel.infrastructure.db import PgTransactions
from app.kernel.tenancy import ContextKind, Role, TenantContext
from tests.conftest import Harness, superuser_query
from tests.module_template import module_migration

pytestmark = pytest.mark.db

# A plan depends on how a policy is written, not on whose context it runs in, so no rows are needed.
CONTEXT = TenantContext(
    uuid.UUID(int=0xF0001),
    "user_policy_plan",
    ContextKind.ORGANIZATION,
    uuid.UUID(int=0xF0002),
    "org_policy",
    Role.MEMBER,
)
COMMANDS = ("SELECT", "INSERT", "UPDATE", "DELETE")
INSERTED_ROWS = 1_000  # an INSERT of many rows: a WITH CHECK that runs per row runs for each of them

# Policies that still check something for each row they read, and why each is left as it is. Every entry must still
# show its SubPlan (test_each_known_per_row_check_is_still_there), so it goes when its reason does.
KNOWN_PER_ROW = {
    ("organizations", "SELECT"): (
        "organizations_api_select asks whether the caller belongs to each organization row it reads. The template "
        "reads organizations by key (clerk_org_id, or id through a membership), so it runs for the rows the key "
        "selects; a statement that read every organization would pay for it per row."
    ),
    # pack:rag:start
    ("rag_documents", "INSERT"): (
        "rag_documents_api_insert asks whether the caller can see the file a document is made of: which file, only the "
        "row can say. It is one lookup by primary key, and a request inserts one document."
    ),
    # pack:rag:end
}

Explain = Callable[[sql.Composable], list[str]]
Rows = Callable[[str, tuple[Any, ...]], list[tuple[Any, ...]]]


def granted_commands(url: str) -> list[tuple[str, str]]:
    """``(table, command)`` for each table in schema ``app`` and each command ``app_api`` may run on it, in order.

    UPDATE counts when ``app_api`` may update any column, as a column grant allows.
    """
    rows = superuser_query(
        url,
        """
        SELECT c.relname::text, command
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        CROSS JOIN unnest(%s::text[]) AS command
        WHERE n.nspname = 'app' AND c.relkind IN ('r', 'p')
          AND CASE WHEN command = 'UPDATE' THEN has_any_column_privilege('app_api', c.oid, command)
                   ELSE has_table_privilege('app_api', c.oid, command) END
        ORDER BY 1, 2
        """,
        (list(COMMANDS),),
    )
    return [(str(table), str(command)) for table, command in rows]


def statement(rows: Rows, table: str, command: str) -> sql.Composed:
    """A ``command`` on ``app.<table>`` that names no row, so every row it reaches goes through the policy.

    ``rows`` reads the catalog, as the administrator.
    """
    target = sql.Identifier("app", table)
    if command == "SELECT":
        return sql.SQL("SELECT * FROM {}").format(target)
    if command == "DELETE":
        return sql.SQL("DELETE FROM {}").format(target)
    # The columns app_api may write with this command, and whether it may read each one.
    columns = rows(
        """
        SELECT a.attname::text, format_type(a.atttypid, a.atttypmod), a.attidentity = 'a',
               has_column_privilege('app_api', a.attrelid, a.attnum, 'SELECT')
        FROM pg_attribute a
        WHERE a.attrelid = format('%%I.%%I', 'app', %s::text)::regclass AND a.attnum > 0 AND NOT a.attisdropped
          AND a.attgenerated = '' AND has_column_privilege('app_api', a.attrelid, a.attnum, %s::text)
        ORDER BY a.attnum
        """,
        (table, command),
    )
    if command == "UPDATE":
        name, _, always_generated, readable = columns[0]
        value = sql.Identifier(name) if readable and not always_generated else sql.DEFAULT
        return sql.SQL("UPDATE {} SET {} = {}").format(target, sql.Identifier(name), value)
    inserted = [(name, type_) for name, type_, always_generated, _ in columns if not always_generated]
    return sql.SQL("INSERT INTO {} ({}) SELECT {} FROM generate_series(1, {})").format(
        target,
        sql.SQL(", ").join(sql.Identifier(name) for name, _ in inserted),
        sql.SQL(", ").join(sql.SQL("NULL::{}").format(sql.SQL(type_)) for _, type_ in inserted),
        sql.Literal(INSERTED_ROWS),
    )


def subplans(plan: dict[str, Any]) -> list[str]:
    """The names of the SubPlans in ``plan``: subqueries run again for each row their parent node handles."""
    found = [str(plan.get("Subplan Name"))] if plan.get("Parent Relationship") == "SubPlan" else []
    for child in plan.get("Plans", []):
        found += subplans(child)
    return found


def catalog(url: str) -> Rows:
    return lambda query, params: superuser_query(url, query, params)


def explain_on(conn: psycopg.Connection) -> Explain:
    def explain(query: sql.Composable) -> list[str]:
        row = conn.execute(sql.SQL("EXPLAIN (FORMAT JSON) {}").format(query)).fetchone()
        assert row is not None
        return subplans(row[0][0]["Plan"])

    return explain


@pytest.fixture
def explain(harness: Harness) -> Explain:
    """The SubPlans of a statement's plan, as the application's own transaction runs it for ``CONTEXT``."""
    transactions: PgTransactions[psycopg.Connection] = harness.container.kernel.transactions(lambda conn: conn)

    def explain(query: sql.Composable) -> list[str]:
        with transactions.as_tenant(CONTEXT) as t:  # EXPLAIN without ANALYZE runs nothing
            return explain_on(t.repo)(query)

    return explain


def test_no_policy_runs_a_subquery_for_each_row(harness: Harness, explain: Explain) -> None:
    granted = granted_commands(harness.database_url)
    # The tenant table every module copies is among them, so the test cannot pass by finding nothing to check.
    assert {("projects", "SELECT"), ("projects", "INSERT"), ("projects", "DELETE")} <= set(granted), granted
    per_row = {
        f"{command} app.{table}": found
        for table, command in granted
        if (table, command) not in KNOWN_PER_ROW
        and (found := explain(statement(catalog(harness.database_url), table, command)))
    }
    assert per_row == {}, (
        "These policies run a subquery once per row they reach (a correlated SubPlan). Check the membership of "
        "(SELECT app.ctx_org_id()), not of the row's org_id, and wrap every app.ctx_*() call in (SELECT ...), as the "
        "projects policies and the module template do.",
        per_row,
    )


def policy_commands(conn: psycopg.Connection) -> list[tuple[str, str]]:
    """``(table, command)`` for each table in schema ``app`` and each command a policy for ``app_api`` covers, in
    order, whether or not ``app_api`` may run it."""
    rows = conn.execute(
        """
        SELECT DISTINCT c.relname::text, command
        FROM pg_policy p
        JOIN pg_class c ON c.oid = p.polrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        CROSS JOIN unnest(CASE p.polcmd WHEN 'r' THEN ARRAY['SELECT'] WHEN 'a' THEN ARRAY['INSERT']
                               WHEN 'w' THEN ARRAY['UPDATE'] WHEN 'd' THEN ARRAY['DELETE'] ELSE %s::text[] END) AS command
        WHERE n.nspname = 'app' AND ('app_api'::regrole::oid = ANY (p.polroles) OR 0::oid = ANY (p.polroles))
        ORDER BY 1, 2
        """,
        (list(COMMANDS),),
    ).fetchall()
    return [(str(table), str(command)) for table, command in rows]


TEMPLATE_PROBE = "template_plan_probe"


def test_no_policy_runs_a_subquery_for_each_row_once_its_command_is_granted(db: str) -> None:
    """The test above reads only the commands ``app_api`` may run. Here a table is made from the module template, and
    every command a policy of ``app_api`` covers, on it and on every table in ``app``, is granted and its plan read,
    all in a transaction that is rolled back: a policy an adopter brings into use by a grant is checked as well."""
    with psycopg.connect(db) as conn:
        conn.execute(module_migration(TEMPLATE_PROBE))
        covered = [pair for pair in policy_commands(conn) if pair not in KNOWN_PER_ROW]
        # The UPDATE policies that no grant brings into use yet are among them, so the test cannot pass by missing them.
        expected = {("projects", "UPDATE")} | {(TEMPLATE_PROBE, command) for command in COMMANDS}
        assert expected <= set(covered), covered
        for table, command in covered:
            conn.execute(sql.SQL("GRANT {} ON {} TO app_api").format(sql.SQL(command), sql.Identifier("app", table)))
        statements = {
            f"{command} app.{table}": statement(
                lambda query, params: conn.execute(query, params).fetchall(), table, command
            )
            for table, command in covered
        }
        conn.execute(
            "SELECT set_config('role', 'app_api', true), set_config('app.user_id', %s, true), "
            "set_config('app.org_id', %s, true)",
            (str(CONTEXT.user_id), str(CONTEXT.org_id)),
        )
        per_row = {name: found for name, query in statements.items() if (found := explain_on(conn)(query))}
        conn.rollback()
    assert per_row == {}, (
        "These policies run a subquery once per row they reach (a correlated SubPlan) once their command is granted. "
        "Check the membership of (SELECT app.ctx_org_id()), not of the row's org_id, and wrap every app.ctx_*() call "
        "in (SELECT ...), as the projects policies and the module template do.",
        per_row,
    )


@pytest.mark.parametrize(("table", "command"), sorted(KNOWN_PER_ROW))
def test_each_known_per_row_check_is_still_there(harness: Harness, explain: Explain, table: str, command: str) -> None:
    """An entry of KNOWN_PER_ROW is removed, with its reason, once its policy no longer runs per row."""
    assert (table, command) in granted_commands(harness.database_url)
    assert explain(statement(catalog(harness.database_url), table, command)) != [], KNOWN_PER_ROW[(table, command)]


PROBE = "policy_plan_probe"
# The membership check two ways: comparing the membership with the row, and with the context.
PER_ROW = "EXISTS (SELECT 1 FROM app.organization_memberships m WHERE m.org_id = {table}.org_id AND m.user_id = {user})"
PER_STATEMENT = (
    "EXISTS (SELECT 1 FROM app.organization_memberships m WHERE m.org_id = (SELECT app.ctx_org_id()) "
    "AND m.user_id = (SELECT app.ctx_user_id()))"
)


@pytest.mark.parametrize("command", COMMANDS)
def test_a_membership_check_that_names_the_row_is_found_and_one_that_names_the_context_is_not(
    db: str, command: str
) -> None:
    """The check above, on a table made for it in a transaction that is rolled back: the command's policy names the
    row first (a SubPlan per row), then only the context (InitPlans)."""
    with psycopg.connect(db) as conn:
        table = sql.Identifier("app", PROBE)
        conn.execute(sql.SQL("CREATE TABLE {} (id int, org_id uuid, name text)").format(table))
        conn.execute(sql.SQL("ALTER TABLE {} ENABLE ROW LEVEL SECURITY").format(table))
        conn.execute(sql.SQL("GRANT SELECT, INSERT, UPDATE, DELETE ON {} TO app_api").format(table))
        if command != "SELECT":
            # An UPDATE that reads a column needs a SELECT policy too; without one, nothing would be read at all.
            conn.execute(sql.SQL("CREATE POLICY probe_read ON {} FOR SELECT TO app_api USING (true)").format(table))
        probe = statement(lambda query, params: conn.execute(query, params).fetchall(), PROBE, command)
        found: dict[str, list[str]] = {}
        for label, check in (
            ("per row", PER_ROW.format(table=PROBE, user="(SELECT app.ctx_user_id())")),
            ("per statement", PER_STATEMENT),
        ):
            conn.execute(sql.SQL("DROP POLICY IF EXISTS probe ON {}").format(table))
            clause = "WITH CHECK" if command == "INSERT" else "USING"
            conn.execute(
                sql.SQL("CREATE POLICY probe ON {} FOR {} TO app_api {} ({})").format(
                    table, sql.SQL(command), sql.SQL(clause), sql.SQL(check)
                )
            )
            conn.execute("SAVEPOINT as_app_api")
            conn.execute(
                "SELECT set_config('role', 'app_api', true), set_config('app.user_id', %s, true), "
                "set_config('app.org_id', %s, true)",
                (str(CONTEXT.user_id), str(CONTEXT.org_id)),
            )
            found[label] = explain_on(conn)(probe)
            conn.execute("ROLLBACK TO SAVEPOINT as_app_api")
        conn.rollback()
    assert found["per row"] != [], found
    assert found["per statement"] == [], found
