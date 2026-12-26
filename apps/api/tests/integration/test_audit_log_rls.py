"""The database decides who reads the audit log, on its own (AUD-02, DB-06, NT-08).

Raw SQL as the request role, with no application filter: each context reads its own entries and no one else's. The
rows name two organizations and two users: Alice administers Acme, where Bob is a member; Bob administers Globex.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import psycopg
import pytest

from app.kernel.infrastructure import migrations
from app.kernel.pagination import DEFAULT_PAGE_SIZE
from app.kernel.tenancy import Role, TenantContext
from app.modules.audit.adapters import PgAuditRepository
from app.modules.audit.domain import Filters, Position
from tests.conftest import Harness, superuser_query
from tests.integration.test_rls import ACME, ALICE, BOB, GLOBEX, as_role
from tests.query_plans import ORG_CONTEXT, ORGS, PERSONAL_CONTEXT, ROWS, USERS

pytestmark = pytest.mark.db

# Each entry by its action: who did it, and in which organization (None: a personal context).
ENTRIES = {
    "acme:by-alice": (ALICE, ACME),
    "acme:by-bob": (BOB, ACME),
    "globex:by-bob": (BOB, GLOBEX),
    "personal:alice": (ALICE, None),
    "personal:bob": (BOB, None),
}


@pytest.fixture(name="logged")
def logged_fixture(db: str) -> str:
    migrations.seed(db)
    for action, (actor, org) in ENTRIES.items():
        superuser_query(
            db,
            "INSERT INTO app.audit_log (actor_user_id, org_id, action, outcome) VALUES (%s, %s, %s, 'succeeded')",
            (actor, org, action),
        )
    return db


def read(url: str, **context: str) -> list[str]:
    with as_role(url, "app_api", **context) as conn:
        return sorted(row[0] for row in conn.execute("SELECT action FROM app.audit_log").fetchall())


@pytest.mark.parametrize(
    ("context", "readable"),
    [
        # The administrator of an organization reads all of its entries, another member's among them.
        ({"user_id": ALICE, "org_id": ACME}, ["acme:by-alice", "acme:by-bob"]),
        # Its member reads none of them, their own included.
        ({"user_id": BOB, "org_id": ACME}, []),
        # Another organization's administrator reads their own, and nothing of this one.
        ({"user_id": BOB, "org_id": GLOBEX}, ["globex:by-bob"]),
        ({"user_id": ALICE, "org_id": GLOBEX}, []),
        # A personal context reads the user's own entries of no organization: not their organizations', not others'.
        ({"user_id": ALICE}, ["personal:alice"]),
        ({"user_id": BOB}, ["personal:bob"]),
        ({}, []),
    ],
    ids=[
        "acme-administrator",
        "acme-member",
        "globex-administrator",
        "not-a-member-of-globex",
        "alice-personal",
        "bob-personal",
        "no-context",
    ],
)
def test_the_request_role_reads_what_its_context_may_and_no_more(
    logged: str, context: dict[str, str], readable: list[str]
) -> None:
    assert superuser_query(logged, "SELECT count(*) FROM app.audit_log") == [(len(ENTRIES),)]

    assert read(logged, **context) == readable


@pytest.mark.parametrize("change", ["removed", "demoted"])
def test_an_administrator_reads_nothing_of_the_organization_once_no_longer_one(logged: str, change: str) -> None:
    """The role is read from the membership as it stands, not from the context."""
    assert read(logged, user_id=ALICE, org_id=ACME) != []
    statement: str = {
        "removed": "DELETE FROM app.organization_memberships WHERE org_id = %s AND user_id = %s",
        "demoted": "UPDATE app.organization_memberships SET role = 'member' WHERE org_id = %s AND user_id = %s",
    }[change]
    superuser_query(logged, statement, (ACME, ALICE))

    assert read(logged, user_id=ALICE, org_id=ACME) == []


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE app.audit_log SET outcome = 'allowed'",
        "DELETE FROM app.audit_log",
        "TRUNCATE app.audit_log",
    ],
)
def test_reading_the_log_lets_no_request_change_it(logged: str, statement: str) -> None:
    before: list[tuple[Any, ...]] = superuser_query(logged, "SELECT id, action, outcome FROM app.audit_log ORDER BY id")

    with (
        pytest.raises(psycopg.errors.InsufficientPrivilege),
        as_role(logged, "app_api", user_id=ALICE, org_id=ACME) as conn,
    ):
        conn.execute(statement)  # type: ignore[arg-type]

    assert superuser_query(logged, "SELECT id, action, outcome FROM app.audit_log ORDER BY id") == before


# -- A page is read from its index (DB-02) ----------------------------------------------------------------------------


def seed_many(url: str) -> None:
    """``TENANTS`` organizations, each with one user as its administrator, and ``ROWS`` entries for each organization
    and for each user's personal context, interleaved on disk as they would be written."""
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO app.users (id, clerk_user_id, has_memberships) "
            "SELECT id, 'user_plan_' || n, true FROM unnest(%s::uuid[]) WITH ORDINALITY AS t(id, n)",
            (USERS,),
        )
        conn.execute(
            "INSERT INTO app.organizations (id, clerk_org_id) "
            "SELECT id, 'org_plan_' || n FROM unnest(%s::uuid[]) WITH ORDINALITY AS t(id, n)",
            (ORGS,),
        )
        conn.execute(
            "INSERT INTO app.organization_memberships (org_id, user_id, role) "
            "SELECT o, u, 'admin' FROM unnest(%s::uuid[], %s::uuid[]) AS t(o, u)",
            (ORGS, USERS),
        )
        conn.execute(
            "INSERT INTO app.audit_log (actor_user_id, org_id, action, outcome, occurred_at) "
            "SELECT t.u, CASE WHEN k.personal THEN NULL ELSE t.o END, 'thing:done', 'succeeded', "
            "       timestamptz '2026-01-01' + make_interval(secs => g) "
            "FROM generate_series(1, %s) AS g, unnest(%s::uuid[], %s::uuid[]) WITH ORDINALITY AS t(o, u, n), "
            "     (VALUES (false), (true)) AS k(personal) "
            "ORDER BY g, t.n, k.personal",
            (ROWS, ORGS, USERS),
        )
        conn.execute("ANALYZE app.organization_memberships")
        conn.execute("ANALYZE app.audit_log")


class Explaining:
    """Stands in for the repository's connection: runs each statement as ``EXPLAIN ANALYZE`` and keeps the plan."""

    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn
        self.plan: dict[str, Any] = {}

    def cursor(self, **_: Any) -> Explaining:
        return self

    def __enter__(self) -> Explaining:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def execute(self, query: str, params: dict[str, Any]) -> None:
        explained = self._conn.execute("EXPLAIN (ANALYZE, FORMAT JSON) " + query, params).fetchone()  # type: ignore[arg-type]
        assert explained is not None
        self.plan = explained[0][0]["Plan"]

    def fetchall(self) -> list[Any]:
        return []


def scans(plan: dict[str, Any]) -> list[dict[str, Any]]:
    """Every node of the plan that reads the audit log."""
    found = [plan] if plan.get("Relation Name") == "audit_log" else []
    for child in plan.get("Plans", []):
        found += scans(child)
    return found


@pytest.mark.parametrize("page", ["first", "deep"])
@pytest.mark.parametrize(
    ("context", "index"),
    [(ORG_CONTEXT, "audit_log_org_idx"), (PERSONAL_CONTEXT, "audit_log_personal_page_idx")],
    ids=["organization", "personal"],
)
def test_a_page_of_the_log_is_read_from_the_index_of_its_context(
    harness: Harness, context: TenantContext, index: str, page: str
) -> None:
    """Whatever the log holds of others: the context's index is walked, newest first, and stops at the page."""
    seed_many(harness.database_url)
    ctx = replace(context, role=Role.ADMIN) if context.org_id else context
    transactions = harness.container.kernel.transactions(lambda conn: conn)
    after = None
    if page == "deep":
        with transactions.as_tenant(ctx) as t:
            last = PgAuditRepository(t.repo).entries(ctx, Filters(), None, ROWS // 2)[-1]
        after = Position(last.occurred_at, last.id)

    with transactions.as_tenant(ctx) as t:
        explaining = Explaining(t.repo)
        PgAuditRepository(explaining).entries(ctx, Filters(), after, DEFAULT_PAGE_SIZE + 1)  # type: ignore[arg-type]

    [scan] = scans(explaining.plan)
    assert scan.get("Index Name") == index, explaining.plan
    # Stopped at the page: a few rows more for the ties of one second, never the context's thousand.
    assert scan["Actual Rows"] + scan.get("Rows Removed by Filter", 0) <= 2 * DEFAULT_PAGE_SIZE, explaining.plan
