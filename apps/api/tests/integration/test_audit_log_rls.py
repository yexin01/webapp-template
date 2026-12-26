"""The database decides who reads the audit log, on its own (AUD-02, DB-06, NT-08).

Raw SQL as the request role, with no application filter: each context reads its own entries and no one else's. The
rows name two organizations and two users: Alice administers Acme, where Bob is a member; Bob administers Globex.
"""

from __future__ import annotations

from typing import Any

import psycopg
import pytest

from app.kernel.infrastructure import migrations
from tests.conftest import superuser_query
from tests.integration.test_rls import ACME, ALICE, BOB, GLOBEX, as_role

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
