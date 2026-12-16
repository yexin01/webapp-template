"""Row-level security tested directly at the database level (DB-06, DB-07, NT-08).

These run raw SQL as the runtime roles, bypassing application filters, to
prove the database enforces isolation on its own.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import psycopg
import pytest
from psycopg.types.json import Jsonb

from app.doctor import WORKER_EVENT_TYPES, declared_event_types, request_event_types
from app.kernel.infrastructure import migrations
from app.kernel.infrastructure.store import refused_outbox_event_types
from tests.conftest import superuser_query

pytestmark = pytest.mark.db

ALICE = "00000000-0000-4000-8000-00000000a11c"
BOB = "00000000-0000-4000-8000-0000000000b0"
ACME = "00000000-0000-4000-8000-0000000a0001"  # alice admin, bob member
GLOBEX = "00000000-0000-4000-8000-0000000a0002"  # bob admin only
ACME_ROADMAP = "00000000-0000-4000-8000-000000000201"  # created by alice, in acme
GLOBEX_PLAN = "00000000-0000-4000-8000-000000000301"  # created by bob, in globex
ALICE_PERSONAL = "00000000-0000-4000-8000-000000000101"
EDIT_GRANT = "GRANT UPDATE (name, org_id, owner_user_id) ON app.projects TO app_api"


@pytest.fixture
def seeded(db: str) -> str:
    migrations.seed(db)
    return db


@pytest.fixture
def billed(seeded: str) -> str:
    """The seed plus a customer and an active subscription for each of Alice and Bob (the seed has none)."""
    with psycopg.connect(seeded) as conn, conn.transaction():
        for user, name in ((ALICE, "alice"), (BOB, "bob")):
            conn.execute(
                "INSERT INTO app.billing_customers (user_id, stripe_customer_id) VALUES (%s, %s)", (user, f"cus_{name}")
            )
            conn.execute(
                "INSERT INTO app.subscriptions (stripe_subscription_id, user_id, stripe_customer_id, status, plan_key) "
                "VALUES (%s, %s, %s, 'active', 'pro_monthly')",
                (f"sub_{name}", user, f"cus_{name}"),
            )
    return seeded


@contextmanager
def as_role(url: str, role: str, **ctx: str) -> Iterator[psycopg.Connection]:
    with psycopg.connect(url) as conn, conn.transaction():
        conn.execute(f"SET LOCAL ROLE {role}")
        for key, value in ctx.items():
            conn.execute("SELECT set_config(%s, %s, true)", (f"app.{key}", value))
        yield conn


@contextmanager
def as_role_rolled_back(url: str, role: str, **ctx: str) -> Iterator[psycopg.Connection]:
    """``as_role`` with everything rolled back, for statements that change rows."""
    with psycopg.connect(url) as conn, conn.transaction(force_rollback=True):
        conn.execute(f"SET LOCAL ROLE {role}")
        for key, value in ctx.items():
            conn.execute("SELECT set_config(%s, %s, true)", (f"app.{key}", value))
        yield conn


@contextmanager
def as_role_with_edit_grant(url: str, role: str, **ctx: str) -> Iterator[psycopg.Connection]:
    """``as_role`` with UPDATE granted on the columns an adopter would let members edit, and everything rolled back.

    The grant covers the tenant keys too, so a refusal comes from the policy, not from a missing column privilege.
    """
    with psycopg.connect(url) as conn, conn.transaction(force_rollback=True):
        conn.execute(EDIT_GRANT)
        conn.execute(f"SET LOCAL ROLE {role}")
        for key, value in ctx.items():
            conn.execute("SELECT set_config(%s, %s, true)", (f"app.{key}", value))
        yield conn


def names(conn: psycopg.Connection, sql: str = "SELECT name FROM app.projects ORDER BY name") -> list[Any]:
    return [r[0] for r in conn.execute(sql).fetchall()]


def test_api_role_without_context_sees_nothing(billed: str) -> None:
    tables = ("users", "organizations", "organization_memberships", "projects", "billing_customers", "subscriptions")
    with psycopg.connect(billed) as conn:  # every table has rows, so the zero counts below come from RLS
        empty = [table for table in tables if conn.execute(f"SELECT count(*) FROM app.{table}").fetchone() == (0,)]
    assert empty == []
    with as_role(billed, "app_api") as conn:
        for table in tables:
            assert conn.execute(f"SELECT count(*) FROM app.{table}").fetchone() == (0,), table
        assert conn.execute("DELETE FROM app.projects").rowcount == 0


@pytest.mark.parametrize(
    ("sql", "alices", "bobs"),
    [
        ("SELECT stripe_subscription_id FROM app.subscriptions", [("sub_alice",)], [("sub_bob",)]),
        ("SELECT stripe_customer_id FROM app.billing_customers", [("cus_alice",)], [("cus_bob",)]),
        ("SELECT id::text FROM app.organizations", [(ACME,)], [(ACME,), (GLOBEX,)]),
        (
            "SELECT org_id::text, user_id::text, role FROM app.organization_memberships",
            [(ACME, ALICE, "admin")],
            [(ACME, BOB, "member"), (GLOBEX, BOB, "admin")],
        ),
    ],
    ids=["subscriptions", "billing_customers", "organizations", "organization_memberships"],
)
def test_reads_return_only_the_callers_rows(
    billed: str, sql: str, alices: list[tuple[str, ...]], bobs: list[tuple[str, ...]]
) -> None:
    """DB-07: each user's context reads its own rows (permitted) and never the other user's (wrong context)."""
    for user, expected in ((ALICE, alices), (BOB, bobs)):
        with as_role(billed, "app_api", user_id=user) as conn:
            assert sorted(conn.execute(sql).fetchall()) == sorted(expected), user


def test_personal_context_sees_only_own_personal_projects(seeded: str) -> None:
    with as_role(seeded, "app_api", user_id=ALICE) as conn:
        assert names(conn) == ["Alice personal project"]


def test_org_context_requires_membership(seeded: str) -> None:
    with as_role(seeded, "app_api", user_id=ALICE, org_id=ACME) as conn:
        assert names(conn) == ["Acme roadmap"]
    # Alice is not a member of Globex: setting the context is not enough.
    with as_role(seeded, "app_api", user_id=ALICE, org_id=GLOBEX) as conn:
        assert names(conn) == []


def test_cannot_insert_into_other_tenant(seeded: str) -> None:
    with pytest.raises(psycopg.errors.InsufficientPrivilege), as_role(seeded, "app_api", user_id=ALICE) as conn:
        conn.execute("INSERT INTO app.projects (owner_user_id, created_by, name) VALUES (%s, %s, 'x')", (BOB, ALICE))
    with (
        pytest.raises(psycopg.errors.InsufficientPrivilege),
        as_role(seeded, "app_api", user_id=ALICE, org_id=GLOBEX) as conn,
    ):
        conn.execute("INSERT INTO app.projects (org_id, created_by, name) VALUES (%s, %s, 'x')", (GLOBEX, ALICE))


def test_cannot_insert_rows_created_by_someone_else(seeded: str) -> None:
    """DB-07: in both branches of the projects policy, the creator is the caller."""
    with pytest.raises(psycopg.errors.InsufficientPrivilege), as_role(seeded, "app_api", user_id=ALICE) as conn:
        conn.execute("INSERT INTO app.projects (owner_user_id, created_by, name) VALUES (%s, %s, 'x')", (ALICE, BOB))
    with (
        pytest.raises(psycopg.errors.InsufficientPrivilege),
        as_role(seeded, "app_api", user_id=ALICE, org_id=ACME) as conn,
    ):
        conn.execute("INSERT INTO app.projects (org_id, created_by, name) VALUES (%s, %s, 'x')", (ACME, BOB))


def test_an_insert_cannot_name_another_organization_of_the_same_user(seeded: str) -> None:
    """DB-07: Bob belongs to both organizations. With Acme's context he may not write a Globex row, so the
    policy compares the row's organization with the context, not only with the caller's memberships."""
    with (
        pytest.raises(psycopg.errors.InsufficientPrivilege),
        as_role(seeded, "app_api", user_id=BOB, org_id=ACME) as conn,
    ):
        conn.execute("INSERT INTO app.projects (org_id, created_by, name) VALUES (%s, %s, 'x')", (GLOBEX, BOB))


def test_a_member_may_update_a_row_another_member_created(seeded: str) -> None:
    """The creator is checked on INSERT only: a FOR ALL policy would have refused Bob here."""
    with as_role_with_edit_grant(seeded, "app_api", user_id=BOB, org_id=ACME) as conn:
        renamed = conn.execute(
            "UPDATE app.projects SET name = 'Acme roadmap v2' WHERE org_id = app.ctx_org_id() AND id = %s",
            (ACME_ROADMAP,),
        )
        assert renamed.rowcount == 1
        assert conn.execute("SELECT name, created_by::text FROM app.projects").fetchall() == [
            ("Acme roadmap v2", ALICE)
        ]


@pytest.mark.parametrize(
    ("context", "project", "change"),
    [
        ({"user_id": BOB, "org_id": ACME}, ACME_ROADMAP, f"org_id = '{GLOBEX}'"),  # Bob is a member of both
        ({"user_id": BOB, "org_id": ACME}, ACME_ROADMAP, f"org_id = NULL, owner_user_id = '{BOB}'"),
        ({"user_id": ALICE}, ALICE_PERSONAL, f"owner_user_id = NULL, org_id = '{ACME}'"),
        ({"user_id": ALICE}, ALICE_PERSONAL, f"owner_user_id = '{BOB}'"),
    ],
    ids=[
        "organization to another organization",
        "organization to personal",
        "personal to organization",
        "personal to another user",
    ],
)
def test_an_update_cannot_move_a_row_out_of_the_callers_tenant(
    seeded: str, context: dict[str, str], project: str, change: str
) -> None:
    with (
        pytest.raises(psycopg.errors.InsufficientPrivilege, match="row-level security"),
        as_role_with_edit_grant(seeded, "app_api", **context) as conn,
    ):
        conn.execute(f"UPDATE app.projects SET {change} WHERE id = %s", (project,))


@pytest.mark.parametrize(
    ("context", "project"),
    [
        ({"user_id": ALICE, "org_id": GLOBEX}, ACME_ROADMAP),  # a context that is not the row's organization
        ({"user_id": ALICE, "org_id": GLOBEX}, GLOBEX_PLAN),  # the row's organization, but not a member of it
        ({"user_id": ALICE}, ACME_ROADMAP),  # an organization row in the personal context
        ({"user_id": BOB, "org_id": ACME}, ALICE_PERSONAL),  # a personal row in an organization context
        ({"user_id": BOB}, ALICE_PERSONAL),  # someone else's personal row
        ({}, ACME_ROADMAP),  # no context
    ],
    ids=[
        "other organization",
        "not a member",
        "wrong context kind",
        "personal row in organization",
        "other user",
        "no context",
    ],
)
def test_an_update_matches_nothing_outside_the_callers_tenant(
    seeded: str, context: dict[str, str], project: str
) -> None:
    with as_role_with_edit_grant(seeded, "app_api", **context) as conn:
        assert conn.execute("UPDATE app.projects SET name = 'x' WHERE id = %s", (project,)).rowcount == 0


def test_tenant_keys_are_never_updatable_by_the_request_role(seeded: str) -> None:
    """RLS cannot keep these columns unchanged; only the absence of a column grant does. A table-wide UPDATE grant
    on a tenant table fails here."""
    with psycopg.connect(seeded) as conn:
        for column in ("id", "org_id", "owner_user_id", "created_by", "created_at"):
            row = conn.execute("SELECT has_column_privilege('app_api', 'app.projects', %s, 'UPDATE')", (column,))
            assert row.fetchone() == (False,), column


def test_cannot_delete_other_tenant_rows(seeded: str) -> None:
    with as_role(seeded, "app_api", user_id=ALICE) as conn:
        deleted = conn.execute("DELETE FROM app.projects WHERE owner_user_id = %s", (BOB,)).rowcount
        assert deleted == 0
    with as_role(seeded, "app_api", user_id=BOB) as conn:
        assert names(conn) == ["Bob personal project"]


# What an UPDATE or DELETE with no WHERE clause reaches, per caller: the seed has one personal project for each of
# Alice and Bob, one for Acme and one for Globex. With no column in the statement, only the UPDATE or DELETE
# policy applies. A `WHERE id = ...` also brings the SELECT policy in, which makes the same checks and would hide a
# check missing from the other policy.
UNFILTERED_REACH = [
    pytest.param({"user_id": ALICE, "org_id": GLOBEX}, 0, id="names an organization she is not a member of"),
    pytest.param({"user_id": ALICE, "org_id": ACME}, 1, id="a member: the organization's row"),
    pytest.param({"user_id": BOB, "org_id": ACME}, 1, id="a member of both: the named organization's row only"),
    pytest.param({"user_id": BOB, "org_id": GLOBEX}, 1, id="a member of both: the other organization's row only"),
    pytest.param({"user_id": ALICE}, 1, id="personal context: the personal row only"),
    pytest.param({}, 0, id="no context"),
]


@pytest.mark.parametrize(("context", "reached"), UNFILTERED_REACH)
def test_an_update_without_a_filter_reaches_only_the_callers_tenant(
    seeded: str, context: dict[str, str], reached: int
) -> None:
    with as_role_with_edit_grant(seeded, "app_api", **context) as conn:
        assert conn.execute("UPDATE app.projects SET name = 'renamed'").rowcount == reached


@pytest.mark.parametrize(("context", "reached"), UNFILTERED_REACH)
def test_a_delete_without_a_filter_reaches_only_the_callers_tenant(
    seeded: str, context: dict[str, str], reached: int
) -> None:
    with as_role_rolled_back(seeded, "app_api", **context) as conn:
        assert conn.execute("DELETE FROM app.projects").rowcount == reached


def test_a_member_may_delete_a_row_of_their_organization_by_id(seeded: str) -> None:
    """The permitted case in the shape the adapter uses, next to the denials above."""
    with as_role_rolled_back(seeded, "app_api", user_id=ALICE, org_id=ACME) as conn:
        deleted = conn.execute("DELETE FROM app.projects WHERE id = %s AND org_id = %s", (ACME_ROADMAP, ACME))
        assert deleted.rowcount == 1


def test_api_role_cannot_modify_memberships_or_subscriptions(seeded: str) -> None:
    with pytest.raises(psycopg.errors.InsufficientPrivilege), as_role(seeded, "app_api", user_id=BOB) as conn:
        conn.execute("UPDATE app.organization_memberships SET role = 'admin' WHERE user_id = %s", (BOB,))
    with pytest.raises(psycopg.errors.InsufficientPrivilege), as_role(seeded, "app_api", user_id=BOB) as conn:
        conn.execute(
            "INSERT INTO app.subscriptions (stripe_subscription_id, user_id, stripe_customer_id, status, plan_key) "
            "VALUES ('sub_x', %s, 'cus_x', 'active', 'pro_monthly')",
            (BOB,),
        )


def test_api_role_cannot_read_audit_or_ledgers(seeded: str) -> None:
    for table in ("audit_log", "billing_events", "identity_events"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege), as_role(seeded, "app_api", user_id=ALICE) as conn:
            conn.execute(f"SELECT * FROM app.{table}")


@pytest.fixture
def with_open_checkouts(seeded: str) -> str:
    """The seed plus an open Checkout Session for each of Alice and Bob (DEC-013)."""
    with psycopg.connect(seeded) as conn, conn.transaction():
        for user, name in ((ALICE, "alice"), (BOB, "bob")):
            conn.execute(
                "INSERT INTO app.billing_checkout_sessions (user_id, stripe_session_id, idempotency_key) "
                "VALUES (%s, %s, 'key')",
                (user, f"cs_test_{name}"),
            )
    return seeded


def test_each_user_reaches_only_their_own_open_checkout_session(with_open_checkouts: str) -> None:
    for user, name in ((ALICE, "alice"), (BOB, "bob")):
        with as_role(with_open_checkouts, "app_api", user_id=user) as conn:
            assert conn.execute("SELECT stripe_session_id FROM app.billing_checkout_sessions").fetchall() == [
                (f"cs_test_{name}",)
            ]
    with as_role(with_open_checkouts, "app_api") as conn:  # no user in the context
        assert conn.execute("SELECT count(*) FROM app.billing_checkout_sessions").fetchone() == (0,)


def test_a_user_cannot_change_or_delete_another_users_open_checkout_session(with_open_checkouts: str) -> None:
    with as_role(with_open_checkouts, "app_api", user_id=ALICE) as conn:
        assert conn.execute("UPDATE app.billing_checkout_sessions SET stripe_session_id = 'cs_x'").rowcount == 1
        assert conn.execute("DELETE FROM app.billing_checkout_sessions WHERE user_id = %s", (BOB,)).rowcount == 0
    with as_role(with_open_checkouts, "app_api", user_id=BOB) as conn:
        assert conn.execute("SELECT stripe_session_id FROM app.billing_checkout_sessions").fetchall() == [
            ("cs_test_bob",)
        ]


@pytest.mark.parametrize("user", [BOB, None])
def test_a_user_cannot_save_an_open_checkout_session_for_someone_else(seeded: str, user: str | None) -> None:
    context = {"user_id": user} if user else {}
    with (
        pytest.raises(psycopg.errors.InsufficientPrivilege),
        as_role(seeded, "app_api", **context) as conn,
    ):
        conn.execute(
            "INSERT INTO app.billing_checkout_sessions (user_id, stripe_session_id, idempotency_key) "
            "VALUES (%s, 'cs_test_x', 'key')",
            (ALICE,),
        )


def test_the_worker_role_has_no_access_to_open_checkout_sessions(with_open_checkouts: str) -> None:
    with pytest.raises(psycopg.errors.InsufficientPrivilege), as_role(with_open_checkouts, "app_worker") as conn:
        conn.execute("SELECT * FROM app.billing_checkout_sessions")


def test_open_checkout_sessions_are_removed_with_their_user(with_open_checkouts: str) -> None:
    with psycopg.connect(with_open_checkouts) as conn, conn.transaction():
        conn.execute("DELETE FROM app.projects WHERE owner_user_id = %s OR created_by = %s", (BOB, BOB))
        conn.execute("DELETE FROM app.organization_memberships WHERE user_id = %s", (BOB,))
        conn.execute("DELETE FROM app.users WHERE id = %s", (BOB,))
        assert conn.execute("SELECT user_id::text FROM app.billing_checkout_sessions").fetchall() == [(ALICE,)]


def test_users_visible_only_to_themselves(seeded: str) -> None:
    with as_role(seeded, "app_api", user_id=ALICE) as conn:
        rows = conn.execute("SELECT id::text FROM app.users").fetchall()
    assert rows == [(ALICE,)]


def test_runtime_roles_cannot_bypass_rls(seeded: str) -> None:
    rows = (
        psycopg.connect(seeded)
        .execute(
            "SELECT rolname, rolbypassrls, rolsuper, rolcanlogin FROM pg_roles WHERE rolname IN ('app_api','app_worker') ORDER BY 1"
        )
        .fetchall()
    )
    assert rows == [("app_api", False, False, False), ("app_worker", False, False, False)]


def test_every_app_table_has_forced_rls(seeded: str) -> None:
    rows = (
        psycopg.connect(seeded)
        .execute(
            "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'app' AND c.relkind IN ('r', 'p')"
        )
        .fetchall()
    )
    assert rows, "no tables found"
    assert all(enabled and forced for _, enabled, forced in rows), rows


def test_membership_lock_only_returns_callers_role(seeded: str) -> None:
    with as_role(seeded, "app_api", user_id=BOB) as conn:
        assert conn.execute("SELECT app.lock_my_membership(%s)", (ACME,)).fetchone() == ("member",)
        assert conn.execute("SELECT app.lock_my_membership(%s)", (GLOBEX,)).fetchone() == ("admin",)
    with as_role(seeded, "app_api", user_id=ALICE) as conn:
        assert conn.execute("SELECT app.lock_my_membership(%s)", (GLOBEX,)).fetchone() == (None,)


# The NOLOGIN role that owns app.lock_my_membership, whose rights the function runs with (DB-06).
LOCK_OWNER = "app_membership_lock"


@pytest.mark.parametrize(
    ("context", "memberships", "organizations"),
    [
        pytest.param({"user_id": BOB}, [(ACME, "member"), (GLOBEX, "admin")], [(ACME,), (GLOBEX,)], id="bob"),
        pytest.param({"user_id": ALICE}, [(ACME, "admin")], [(ACME,)], id="alice"),
        pytest.param({"user_id": ALICE, "org_id": GLOBEX}, [(ACME, "admin")], [(ACME,)], id="alice-naming-globex"),
        pytest.param({}, [], [], id="no-context"),
    ],
)
def test_the_membership_lock_owner_reads_only_the_callers_memberships(
    seeded: str, context: dict[str, str], memberships: list[tuple[str, str]], organizations: list[tuple[str]]
) -> None:
    """DB-07 for the policies of the function's owner: the function locks the caller's own membership, so its owner
    reads the caller's memberships and their organizations, and nothing of anyone else's."""
    with as_role(seeded, LOCK_OWNER, **context) as conn:
        assert conn.execute("SELECT org_id::text, role FROM app.organization_memberships ORDER BY 1").fetchall() == (
            memberships
        )
        assert conn.execute("SELECT id::text FROM app.organizations ORDER BY 1").fetchall() == organizations


def test_the_membership_lock_owner_can_lock_a_membership_but_never_change_one(seeded: str) -> None:
    """FOR SHARE needs UPDATE on a column of the row, so the owner holds one (verified_at); its UPDATE policy lets
    it lock the caller's own rows and refuses every new row, so no membership can be changed through it."""
    lock = "SELECT role FROM app.organization_memberships WHERE org_id = %s AND user_id = %s FOR SHARE"
    with as_role(seeded, LOCK_OWNER, user_id=BOB) as conn:
        assert conn.execute(lock, (ACME, BOB)).fetchall() == [("member",)]
        assert conn.execute(lock, (ACME, ALICE)).fetchall() == []  # another user's membership: wrong context
    with as_role(seeded, LOCK_OWNER) as conn:
        assert conn.execute(lock, (ACME, BOB)).fetchall() == []  # no context
    with (
        pytest.raises(psycopg.errors.InsufficientPrivilege, match="row-level security"),
        as_role(seeded, LOCK_OWNER, user_id=BOB) as conn,
    ):
        conn.execute("UPDATE app.organization_memberships SET verified_at = now() WHERE user_id = %s", (BOB,))
    with pytest.raises(psycopg.errors.InsufficientPrivilege), as_role(seeded, LOCK_OWNER, user_id=BOB) as conn:
        conn.execute("UPDATE app.organization_memberships SET role = 'admin' WHERE user_id = %s", (BOB,))


# What the owner may do to schema app and to its tables, columns and sequences, however it was granted: read the columns
# the function reads, UPDATE the one column that lets it lock a row FOR SHARE, and use the schema.
LOCK_OWNER_PRIVILEGES = [
    ("app.organization_memberships.org_id", "SELECT"),
    ("app.organization_memberships.role", "SELECT"),
    ("app.organization_memberships.user_id", "SELECT"),
    ("app.organization_memberships.verified_at", "UPDATE"),
    ("app.organizations.deleted_at", "SELECT"),
    ("app.organizations.id", "SELECT"),
    ("schema app", "USAGE"),
]


def test_the_membership_lock_owner_holds_only_what_the_function_reads(db: str) -> None:
    """The policies above limit the rows; this limits the rest, which they do not: row-level security filters none of
    TRUNCATE, TRIGGER and REFERENCES, CREATE on the schema adds objects, and a default privilege reaches tables made
    later. The owner is a member of no role, so nothing reaches it through another role either."""
    held_anywhere = superuser_query(
        db,
        """
        SELECT 'app.' || c.relname::text || '.' || a.attname::text, p.privilege
        FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
        CROSS JOIN unnest(ARRAY['SELECT', 'INSERT', 'UPDATE', 'REFERENCES']) AS p(privilege)
        WHERE c.relnamespace = 'app'::regnamespace AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
          AND has_column_privilege(%s, c.oid, a.attnum, p.privilege)
        UNION ALL
        SELECT 'app.' || c.relname::text, p.privilege
        FROM pg_class c CROSS JOIN unnest(ARRAY['DELETE', 'TRUNCATE', 'TRIGGER']) AS p(privilege)
        WHERE c.relnamespace = 'app'::regnamespace AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
          AND has_table_privilege(%s, c.oid, p.privilege)
        UNION ALL
        SELECT 'app.' || c.relname::text, p.privilege
        FROM pg_class c CROSS JOIN unnest(ARRAY['USAGE', 'SELECT', 'UPDATE']) AS p(privilege)
        WHERE c.relnamespace = 'app'::regnamespace
          AND CASE WHEN c.relkind = 'S' THEN has_sequence_privilege(%s, c.oid, p.privilege) END
        UNION ALL
        SELECT 'schema app', p.privilege FROM unnest(ARRAY['USAGE', 'CREATE']) AS p(privilege)
        WHERE has_schema_privilege(%s, 'app', p.privilege)
        UNION ALL
        SELECT 'default privileges', a.privilege_type
        FROM pg_default_acl d CROSS JOIN LATERAL aclexplode(d.defaclacl) a WHERE a.grantee = %s::regrole::oid
        ORDER BY 1, 2
        """,
        (LOCK_OWNER,) * 5,
    )
    assert held_anywhere == LOCK_OWNER_PRIVILEGES
    member_of = superuser_query(
        db, "SELECT roleid::regrole::text FROM pg_auth_members WHERE member = %s::regrole::oid", (LOCK_OWNER,)
    )
    assert member_of == []


@pytest.mark.parametrize(
    ("sql", "params"),
    [
        # users: a request may create only its own user row.
        (
            "INSERT INTO app.users (clerk_user_id) VALUES (%s)",
            ("user_new_by_alice",),
        ),
        # billing_customers: only the caller's own customer link.
        (
            "INSERT INTO app.billing_customers (user_id, stripe_customer_id) VALUES (%s, 'cus_wrongctx')",
            (BOB,),
        ),
        # audit_log: entries are attributed to the caller only.
        (
            "INSERT INTO app.audit_log (actor_user_id, action, target_type, outcome) "
            "VALUES (%s, 'x', 'project', 'allowed')",
            (BOB,),
        ),
        # outbox: only fresh, pending events, and only while acting for a user.
        (
            "INSERT INTO app.outbox (id, event_type, status, attempts) "
            "VALUES (gen_random_uuid(), 'projects.created', 'processed', 0)",
            (),
        ),
    ],
    ids=["users", "billing_customers", "audit_log", "outbox"],
)
def test_insert_policies_reject_wrong_context(seeded: str, sql: str, params: tuple[Any, ...]) -> None:
    """DB-07: a wrong context is denied for every insert policy, not only for reads."""
    with (
        pytest.raises(psycopg.errors.InsufficientPrivilege),
        as_role(seeded, "app_api", user_id=ALICE, clerk_user_id="user_alice_other") as conn,
    ):
        conn.execute(sql, params)


@pytest.mark.parametrize(
    ("context", "sql", "params"),
    [
        ({"clerk_user_id": "user_new"}, "INSERT INTO app.users (clerk_user_id) VALUES ('user_new')", ()),
        (
            {"user_id": ALICE},
            "INSERT INTO app.projects (owner_user_id, created_by, name) VALUES (%s, %s, 'x')",
            (ALICE, ALICE),
        ),
        (
            {"user_id": ALICE, "org_id": ACME},
            "INSERT INTO app.projects (org_id, created_by, name) VALUES (%s, %s, 'x')",
            (ACME, ALICE),
        ),
        (
            {"user_id": ALICE},
            "INSERT INTO app.billing_customers (user_id, stripe_customer_id) VALUES (%s, 'cus_own')",
            (ALICE,),
        ),
        (
            {"user_id": ALICE},
            "INSERT INTO app.audit_log (actor_user_id, action, target_type, outcome) VALUES (%s, 'x', 'p', 'allowed')",
            (ALICE,),
        ),
        (
            {"user_id": ALICE},
            "INSERT INTO app.outbox (id, event_type) VALUES (gen_random_uuid(), 'projects.created')",
            (),
        ),
    ],
    ids=["users", "projects_personal", "projects_organization", "billing_customers", "audit_log", "outbox"],
)
def test_insert_policies_permit_the_callers_own_rows(
    seeded: str, context: dict[str, str], sql: str, params: tuple[Any, ...]
) -> None:
    """DB-07: the permitted case, so the denials around it are not just a policy that refuses everything."""
    with as_role(seeded, "app_api", **context) as conn:
        assert conn.execute(sql, params).rowcount == 1


def test_insert_policies_reject_missing_context(seeded: str) -> None:
    for sql, params in (
        (
            "INSERT INTO app.audit_log (actor_user_id, action, target_type, outcome) VALUES (%s, 'x', 'p', 'allowed')",
            (ALICE,),
        ),
        ("INSERT INTO app.outbox (id, event_type) VALUES (gen_random_uuid(), 'projects.created')", ()),
        ("INSERT INTO app.billing_customers (user_id, stripe_customer_id) VALUES (%s, 'cus_noctx')", (ALICE,)),
        ("INSERT INTO app.users (clerk_user_id) VALUES ('user_noctx')", ()),
        ("INSERT INTO app.projects (owner_user_id, created_by, name) VALUES (%s, %s, 'x')", (ALICE, ALICE)),
        ("INSERT INTO app.projects (org_id, created_by, name) VALUES (%s, %s, 'x')", (ACME, ALICE)),
    ):
        with pytest.raises(psycopg.errors.InsufficientPrivilege), as_role(seeded, "app_api") as conn:
            conn.execute(sql, params)


# -- Privileges ---------------------------------------------------------------------------------------------------
# Row-level security filters rows; it does not decide what a role may do to a table. These read the privileges from
# the catalog, so a later migration that widens one fails here.

RUNTIME_ROLES = ("app_api", "app_worker")
PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER")


def held(url: str, role: str, table: str) -> set[str]:
    """The privileges ``role`` holds on ``app.<table>``, a column-level grant included."""
    rows = superuser_query(
        url,
        """
        SELECT p FROM unnest(%s::text[]) AS p
        WHERE CASE WHEN p IN ('SELECT', 'INSERT', 'UPDATE', 'REFERENCES')
                   THEN has_any_column_privilege(%s, %s::regclass, p)
                   ELSE has_table_privilege(%s, %s::regclass, p) END
        """,
        (list(PRIVILEGES), role, f"app.{table}", role, f"app.{table}"),
    )
    return {privilege for (privilege,) in rows}


def test_the_runtime_roles_hold_no_privilege_that_row_level_security_does_not_filter(db: str) -> None:
    """TRUNCATE ignores row-level security, so a request role that holds it empties every tenant's rows. TRIGGER lets
    a role run code as whoever writes the table. REFERENCES lets it test for keys it cannot read, because foreign key
    checks skip row security. No table in app grants any of them to a runtime role (DB-06, DB-07)."""
    assert "SELECT" in held(db, "app_api", "projects")  # the catalog functions below do see grants
    offending = superuser_query(
        db,
        """
        SELECT r.rolname::text, c.relname::text, p.privilege
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        CROSS JOIN unnest(%s::text[]) AS r(rolname)
        CROSS JOIN unnest(ARRAY['TRUNCATE', 'TRIGGER', 'REFERENCES']) AS p(privilege)
        WHERE n.nspname = 'app' AND c.relkind IN ('r', 'p')
          AND CASE WHEN p.privilege = 'REFERENCES' THEN has_any_column_privilege(r.rolname, c.oid, p.privilege)
                   ELSE has_table_privilege(r.rolname, c.oid, p.privilege) END
        ORDER BY 1, 2, 3
        """,
        (list(RUNTIME_ROLES),),
    )
    assert offending == []


def public_grants(db: str, schema: str) -> list[tuple[Any, ...]]:
    """What PUBLIC holds on ``schema`` and on each relation in it."""
    return superuser_query(
        db,
        """
        SELECT 'relation ' || n.nspname::text || '.' || c.relname::text, a.privilege_type
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        CROSS JOIN LATERAL aclexplode(c.relacl) a
        WHERE n.nspname = %s AND a.grantee = 0
        UNION ALL
        SELECT 'schema ' || n.nspname::text, a.privilege_type
        FROM pg_namespace n CROSS JOIN LATERAL aclexplode(n.nspacl) a
        WHERE n.nspname = %s AND a.grantee = 0
        ORDER BY 1, 2
        """,
        (schema, schema),
    )


def test_public_holds_nothing_in_app(db: str) -> None:
    """Granted to PUBLIC, a privilege reaches every role on the server, the client roles of a hosted project among
    them. The schema grants PUBLIC nothing either, which keeps its functions out of reach."""
    # The control: PUBLIC holds USAGE on pg_catalog and SELECT on its catalogs, so the query sees PUBLIC's grants.
    assert {("schema pg_catalog", "USAGE"), ("relation pg_catalog.pg_class", "SELECT")} <= set(
        public_grants(db, "pg_catalog")
    )
    assert public_grants(db, "app") == []


@pytest.mark.parametrize(
    ("role", "table", "allowed"),
    [
        # The audit trail is append-only for the application: requests write, the worker also reads, nobody rewrites.
        ("app_api", "audit_log", {"INSERT"}),
        ("app_worker", "audit_log", {"SELECT", "INSERT"}),
        # Requests append events and never read, change, or delete them; the worker dispatches them.
        ("app_api", "outbox", {"INSERT"}),
        ("app_worker", "outbox", {"SELECT", "INSERT", "UPDATE", "DELETE"}),
    ],
    ids=["api on audit_log", "worker on audit_log", "api on outbox", "worker on outbox"],
)
def test_the_audit_trail_and_the_outbox_grant_exactly_what_the_design_needs(
    db: str, role: str, table: str, allowed: set[str]
) -> None:
    """The worker's policies let every row through, so for these tables the grant is the only limit."""
    assert held(db, role, table) == allowed


# -- What the worker role reaches (DB-11) ---------------------------------------------------------------------------
# No webhook, job, synchronization or outbox handler reads a tenant's resources, and of a user the worker writes three
# stamps and the deletion mark, and nothing else. The worker's policies let every row through, so its grants are all
# that limits what SQL run as the worker can reach.


def tenant_tables(url: str) -> list[str]:
    """Tables shaped like app.projects, whose rows belong to one user or one organization: the example module's, and
    each one the module template makes (a generated module's is in the catalog when `pnpm test:new-module` runs)."""
    rows = superuser_query(
        url,
        """
        SELECT c.relname::text FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'app' AND c.relkind IN ('r', 'p')
          AND (SELECT count(*) FROM pg_attribute a
               WHERE a.attrelid = c.oid AND a.attname IN ('org_id', 'owner_user_id') AND NOT a.attisdropped) = 2
        ORDER BY 1
        """,
    )
    return [str(table) for (table,) in rows]


def test_the_worker_role_reaches_no_tenant_resource(db: str) -> None:
    tables = tenant_tables(db)
    assert "projects" in tables  # the example module's table: the test cannot pass by finding nothing
    assert {table: held(db, "app_worker", table) for table in tables} == {table: set() for table in tables}
    policies = superuser_query(
        db,
        """
        SELECT c.relname::text, p.polname::text FROM pg_policy p JOIN pg_class c ON c.oid = p.polrelid
        WHERE c.relnamespace = 'app'::regnamespace AND c.relname = ANY (%s::text[])
          AND 'app_worker'::regrole::oid = ANY (p.polroles)
        """,
        (tables,),
    )
    assert policies == []


def test_the_worker_role_cannot_read_a_tenants_projects(seeded: str) -> None:
    with pytest.raises(psycopg.errors.InsufficientPrivilege), as_role(seeded, "app_worker") as conn:
        conn.execute("SELECT count(*) FROM app.projects")


# What the worker writes of a user (identity/adapters/repository.py): when a membership read was taken and whether the
# user then holds a membership (a refresh, a user's deletion), when the reconcile job last tried the user, and when the
# user was deleted (the mark that refuses the user's remaining tokens, migration 20261216000100).
WORKER_USER_COLUMNS = ["deleted_at", "has_memberships", "memberships_checked_at", "memberships_verified_at"]


def test_the_worker_role_may_change_only_the_users_columns_it_writes(db: str) -> None:
    updatable = superuser_query(
        db,
        """
        SELECT a.attname::text FROM pg_attribute a
        WHERE a.attrelid = 'app.users'::regclass AND a.attnum > 0 AND NOT a.attisdropped
          AND has_column_privilege('app_worker', a.attrelid, a.attnum, 'UPDATE')
        ORDER BY 1
        """,
    )
    assert [column for (column,) in updatable] == WORKER_USER_COLUMNS


def test_the_worker_role_writes_a_users_stamps_but_not_who_the_user_is(seeded: str) -> None:
    """The permitted case in the shapes the code uses, a refresh's row lock among them, next to the denial: the
    external user ID ties the row, and every row that references it, to a Clerk account."""
    with as_role_rolled_back(seeded, "app_worker") as conn:
        locked = conn.execute("SELECT memberships_verified_at FROM app.users WHERE id = %s FOR NO KEY UPDATE", (BOB,))
        assert locked.rowcount == 1
        stamped = conn.execute(
            "UPDATE app.users SET memberships_verified_at = now(), memberships_checked_at = now(), "
            "has_memberships = true WHERE id = %s",
            (BOB,),
        )
        assert stamped.rowcount == 1
    with pytest.raises(psycopg.errors.InsufficientPrivilege), as_role(seeded, "app_worker") as conn:
        conn.execute("UPDATE app.users SET clerk_user_id = 'user_seed_mallory' WHERE id = %s", (BOB,))


# -- Which events a request may append (DB-06) ----------------------------------------------------------------------
# Handlers act on an event after commit, as the worker: billing ends the subscription of the user an
# identity.user_deleted names. So app_api may append only the event types requests record: the outbox insert policy
# for app_api lists them, and each module made with `pnpm new:module` adds a policy that lists its own. The declared
# types, and those only system work records (WORKER_EVENT_TYPES), come from the doctor, which compares them with the
# policies too (`pnpm check:setup`, decided by the owner on 2026-12-16).

REQUEST_EVENT_TYPES = sorted(request_event_types())


def appends(
    url: str,
    event_type: str,
    *,
    context: dict[str, str] | None = None,
    payload: dict[str, Any] | None = None,
    status: str = "pending",
    attempts: int = 0,
) -> bool:
    """Whether app_api in ``context`` (Alice's personal context unless given) may append this event. Nothing is kept."""
    with as_role_rolled_back(url, "app_api", **({"user_id": ALICE} if context is None else context)) as conn:
        try:
            with conn.transaction():
                conn.execute(
                    "INSERT INTO app.outbox (id, event_type, payload, status, attempts) "
                    "VALUES (gen_random_uuid(), %s, %s, %s, %s)",
                    (event_type, Jsonb(payload or {}), status, attempts),
                )
        except psycopg.errors.InsufficientPrivilege:
            return False
    return True


# What the CHECK on app.outbox.event_type allows. A type outside it is refused by that constraint whatever the
# policies say, so it would show nothing about them.
EVENT_TYPE_FORMAT = re.compile(r"[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*")


def near_misses(event_type: str) -> set[str]:
    """Types that a pattern, a prefix, a suffix or a range would let through with ``event_type``: a policy that lists
    the type refuses each, one written as LIKE 'projects.%' or as an unanchored match does not."""
    namespace, name = event_type.split(".")
    return {
        f"{namespace}.forged",
        f"forged.{name}",
        f"{namespace}.{name}x",
        f"{namespace}.x{name}",
        f"{namespace}x.{name}",
        f"x{namespace}.{name}",
    }


def test_a_request_may_append_only_the_event_types_requests_record(db: str) -> None:
    """Every event type a module declares is either one a request records, which app_api may append, or one only
    system work records (WORKER_EVENT_TYPES), which it may not; nor may it append a type no module declares, a near
    miss of a declared one among them, so the policies list types rather than match them. A module that records a new
    type in a request lists it in its outbox insert policy (the module template's migration shows how); one that
    records it only in system work lists it in WORKER_EVENT_TYPES (apps/api/app/doctor.py)."""
    declared = set(declared_event_types())
    assert set(WORKER_EVENT_TYPES) <= declared, "a type in WORKER_EVENT_TYPES is no longer declared"
    assert "projects.created" in declared
    misses = {miss for event_type in declared for miss in near_misses(event_type)}
    undeclared = {"attacker.forged"} | (misses - declared)
    assert [t for t in sorted(declared | undeclared) if not EVENT_TYPE_FORMAT.fullmatch(t)] == []
    accepted = {event_type for event_type in declared | undeclared if appends(db, event_type)}
    assert accepted == declared - set(WORKER_EVENT_TYPES)


def test_the_doctor_finds_refused_exactly_the_types_a_request_may_not_append(db: str) -> None:
    """The doctor's check (``refused_outbox_event_types``, as app_api in a personal context) agrees with ``appends``
    on every declared type, every near miss of one, and a type no module declares."""
    declared = set(declared_event_types())
    candidates = declared | {"attacker.forged"} | {miss for event_type in declared for miss in near_misses(event_type)}
    with as_role_rolled_back(db, "app_api", user_id=ALICE) as conn:
        refused = refused_outbox_event_types(conn, candidates)
    assert refused == sorted(event_type for event_type in candidates if not appends(db, event_type))
    assert set(refused) == candidates - set(request_event_types())


def test_a_request_cannot_append_another_users_deletion(db: str) -> None:
    """After commit, billing would end the subscription of the user the event names (BILL-16)."""
    assert not appends(db, "identity.user_deleted", payload={"user_id": BOB})


@pytest.mark.parametrize("event_type", REQUEST_EVENT_TYPES)
def test_an_event_a_request_records_is_appended_fresh_and_only_while_acting_for_a_user(
    db: str, event_type: str
) -> None:
    """Every policy that lets a request append a type keeps the rest of the rule: a pending event, never attempted,
    appended while acting for a user."""
    assert appends(db, event_type)
    assert not appends(db, event_type, context={})
    assert not appends(db, event_type, context={"clerk_user_id": "user_alice"})
    assert not appends(db, event_type, status="processed")
    assert not appends(db, event_type, attempts=1)


# -- Which organization an audit entry names (DB-06) ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("context", "org_id", "accepted"),
    [
        pytest.param({"user_id": ALICE, "org_id": ACME}, ACME, True, id="the organization the request resolved"),
        pytest.param({"user_id": ALICE}, None, True, id="none in a personal request"),
        pytest.param({"user_id": ALICE, "org_id": GLOBEX}, GLOBEX, True, id="the resolved one after the caller left"),
        pytest.param({"user_id": BOB, "org_id": ACME}, GLOBEX, False, id="another organization of the caller"),
        pytest.param({"user_id": ALICE, "org_id": ACME}, GLOBEX, False, id="one the caller is not in"),
        pytest.param({"user_id": ALICE, "org_id": ACME}, None, False, id="none in an organization request"),
        pytest.param({"user_id": ALICE}, ACME, False, id="one in a personal request"),
    ],
)
def test_an_audit_entry_names_the_organization_the_request_resolved(
    seeded: str, context: dict[str, str], org_id: str | None, accepted: bool
) -> None:
    """The application files an entry under the context's organization (kernel/application/tenant_writes.py), and the
    policy holds a request to it. The context binds, not a membership: a write refused because the caller was removed
    meanwhile is audited under that organization (TEN-05), and the entry must still commit."""
    with as_role_rolled_back(seeded, "app_api", **context) as conn:
        try:
            with conn.transaction():
                conn.execute(
                    "INSERT INTO app.audit_log (actor_user_id, org_id, action, target_type, outcome) "
                    "VALUES (%s, %s, 'project:delete', 'project', 'denied')",
                    (context["user_id"], org_id),
                )
            inserted = True
        except psycopg.errors.InsufficientPrivilege:
            inserted = False
    assert inserted is accepted
