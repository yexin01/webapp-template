"""Who reaches which rows of a tenant table: app.projects, and a table made from the module template (DB-06, DB-07).

Every generated module copies its policies from scripts/templates/module/migration.sql.tmpl. Their membership check
names the context's organization, not the row's (so that it runs once per statement), so the condition
``org_id = (SELECT app.ctx_org_id())`` alone keeps a member of one organization out of another's rows, and the owner
check alone keeps one user out of another's personal rows. This decision table pins every branch of each command's
policy on app.projects, and on the template itself, rendered for a table made in a transaction that is rolled back.

No statement here reads a column of the table (no WHERE, no RETURNING, only constants), so only the command's own
policy applies. Reading a column brings in the SELECT policy as well, which makes the same checks and would hide a
check missing from the UPDATE or DELETE policy, or from UPDATE's WITH CHECK.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import psycopg
import pytest
from psycopg import sql

from app.kernel.infrastructure import migrations
from tests.module_template import module_migration

pytestmark = pytest.mark.db

ALICE = "00000000-0000-4000-8000-00000000a11c"
BOB = "00000000-0000-4000-8000-0000000000b0"
ACME = "00000000-0000-4000-8000-0000000a0001"  # alice admin, bob member
GLOBEX = "00000000-0000-4000-8000-0000000a0002"  # bob admin only
# The seed's one project per tenant (supabase/seed.sql), by tenant.
ROWS = {
    "00000000-0000-4000-8000-000000000101": "alice",
    "00000000-0000-4000-8000-000000000102": "bob",
    "00000000-0000-4000-8000-000000000201": "acme",
    "00000000-0000-4000-8000-000000000301": "globex",
}
# A new row in each tenant: its org_id and owner_user_id.
TENANTS = {"alice": (None, ALICE), "bob": (None, BOB), "acme": (ACME, None), "globex": (GLOBEX, None)}
PROBE = "template_policy_probe"
TABLES = ["projects", PROBE]

# Each context, and the tenant whose rows it reaches.
REACH = [
    pytest.param({"user_id": ALICE}, {"alice"}, id="alice-personal"),
    pytest.param({"user_id": BOB}, {"bob"}, id="bob-personal"),
    pytest.param({"user_id": ALICE, "org_id": ACME}, {"acme"}, id="alice-in-acme"),
    pytest.param({"user_id": BOB, "org_id": ACME}, {"acme"}, id="bob-in-acme-a-member-of-both"),
    pytest.param({"user_id": BOB, "org_id": GLOBEX}, {"globex"}, id="bob-in-globex-a-member-of-both"),
    pytest.param({"user_id": ALICE, "org_id": GLOBEX}, set(), id="alice-in-globex-not-a-member"),
    pytest.param({}, set(), id="no-context"),
]

# Updates that would move the caller's one row into another tenant: each must fail UPDATE's WITH CHECK.
MOVES = [
    pytest.param({"user_id": BOB, "org_id": ACME}, f"org_id = '{GLOBEX}'", id="to-another-organization-of-the-caller"),
    pytest.param({"user_id": BOB, "org_id": ACME}, f"org_id = NULL, owner_user_id = '{BOB}'", id="to-personal"),
    pytest.param({"user_id": ALICE}, f"owner_user_id = NULL, org_id = '{ACME}'", id="to-an-organization-of-the-caller"),
    pytest.param({"user_id": ALICE}, f"owner_user_id = '{BOB}'", id="to-another-user"),
]


@pytest.fixture
def seeded(db: str) -> str:
    migrations.seed(db)
    return db


def target(table: str) -> sql.Identifier:
    return sql.Identifier("app", table)


@contextmanager
def as_api(url: str, table: str, context: dict[str, str]) -> Iterator[psycopg.Connection]:
    """A transaction, rolled back, in which ``app_api`` runs on ``table`` in ``context``.

    The module template's table is made in it, with copies of the seeded projects. UPDATE is granted on the columns
    an adopter might let members edit, tenant keys included, so a refusal comes from a policy and not from a missing
    column privilege.
    """
    with psycopg.connect(url) as conn, conn.transaction(force_rollback=True):
        if table == PROBE:
            conn.execute(module_migration(PROBE))
            conn.execute(
                sql.SQL(
                    "INSERT INTO {} (id, org_id, owner_user_id, created_by, name, created_at) "
                    "SELECT id, org_id, owner_user_id, created_by, name, created_at FROM app.projects"
                ).format(target(table))
            )
        conn.execute(sql.SQL("GRANT UPDATE (name, org_id, owner_user_id) ON {} TO app_api").format(target(table)))
        conn.execute("SET LOCAL ROLE app_api")
        for key, value in context.items():
            conn.execute("SELECT set_config(%s, %s, true)", (f"app.{key}", value))
        yield conn


def tenants_of(conn: psycopg.Connection, query: sql.Composable) -> set[str]:
    return {ROWS[str(row_id)] for (row_id,) in conn.execute(query).fetchall()}


@pytest.mark.parametrize("table", TABLES)
@pytest.mark.parametrize(("context", "reached"), REACH)
def test_a_select_returns_the_rows_of_the_callers_tenant_only(
    seeded: str, table: str, context: dict[str, str], reached: set[str]
) -> None:
    with as_api(seeded, table, context) as conn:
        assert tenants_of(conn, sql.SQL("SELECT id FROM {}").format(target(table))) == reached


@pytest.mark.parametrize("table", TABLES)
@pytest.mark.parametrize(("context", "reached"), REACH)
def test_an_update_without_a_filter_reaches_the_callers_tenant_only(
    seeded: str, table: str, context: dict[str, str], reached: set[str]
) -> None:
    with as_api(seeded, table, context) as conn:
        conn.execute(sql.SQL("UPDATE {} SET name = 'reached'").format(target(table)))
        conn.execute("RESET ROLE")  # the administrator reads which rows changed
        assert tenants_of(conn, sql.SQL("SELECT id FROM {} WHERE name = 'reached'").format(target(table))) == reached


@pytest.mark.parametrize("table", TABLES)
@pytest.mark.parametrize(("context", "reached"), REACH)
def test_a_delete_without_a_filter_reaches_the_callers_tenant_only(
    seeded: str, table: str, context: dict[str, str], reached: set[str]
) -> None:
    with as_api(seeded, table, context) as conn:
        conn.execute(sql.SQL("DELETE FROM {}").format(target(table)))
        conn.execute("RESET ROLE")  # the administrator reads which rows are left
        left = tenants_of(conn, sql.SQL("SELECT id FROM {}").format(target(table)))
    assert set(ROWS.values()) - left == reached


def inserts(conn: psycopg.Connection, table: str, tenant: str, created_by: str) -> bool:
    org, owner = TENANTS[tenant]
    try:
        with conn.transaction():  # a savepoint: a refusal leaves the test's transaction usable
            conn.execute(
                sql.SQL("INSERT INTO {} (org_id, owner_user_id, created_by, name) VALUES (%s, %s, %s, 'new')").format(
                    target(table)
                ),
                (org, owner, created_by),
            )
    except psycopg.errors.InsufficientPrivilege:
        return False
    return True


@pytest.mark.parametrize("table", TABLES)
@pytest.mark.parametrize(("context", "reached"), REACH)
def test_an_insert_is_accepted_in_the_callers_tenant_only_and_only_as_its_creator(
    seeded: str, table: str, context: dict[str, str], reached: set[str]
) -> None:
    creator = context.get("user_id", ALICE)
    someone_else = BOB if creator == ALICE else ALICE
    with as_api(seeded, table, context) as conn:
        accepted = {tenant for tenant in TENANTS if inserts(conn, table, tenant, creator)}
        accepted_for_someone_else = {tenant for tenant in TENANTS if inserts(conn, table, tenant, someone_else)}
    assert accepted == reached
    assert accepted_for_someone_else == set()


@pytest.mark.parametrize("table", TABLES)
@pytest.mark.parametrize(("context", "change"), MOVES)
def test_an_update_without_a_filter_cannot_move_a_row_out_of_the_callers_tenant(
    seeded: str, table: str, context: dict[str, str], change: str
) -> None:
    """The caller reaches one row (test_an_update_without_a_filter_reaches_the_callers_tenant_only), so the update
    runs and only WITH CHECK can refuse it."""
    with (
        pytest.raises(psycopg.errors.InsufficientPrivilege, match="row-level security"),
        as_api(seeded, table, context) as conn,
    ):
        conn.execute(sql.SQL("UPDATE {} SET {}").format(target(table), sql.SQL(change)))
