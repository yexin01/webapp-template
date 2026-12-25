"""Who reaches which dismissal of the first steps (STEP-04, DB-06): the API's role reads, adds and deletes the caller's
own row of the caller's context, and nothing else; the worker's role reaches nothing.

No application code runs here, and no statement names a row (no WHERE, no RETURNING), so only the policy of its own
command applies.
"""

from __future__ import annotations

from typing import Any

import psycopg
import pytest

from app.kernel.infrastructure import migrations
from tests.conftest import superuser_query
from tests.database_roles import api_role, api_role_rolled_back

pytestmark = pytest.mark.db

ALICE = "00000000-0000-4000-8000-00000000a11c"
BOB = "00000000-0000-4000-8000-0000000000b0"
ACME = "00000000-0000-4000-8000-0000000a0001"  # alice admin, bob member
GLOBEX = "00000000-0000-4000-8000-0000000a0002"  # bob admin only
# A row for every user in every context they have: the personal one, and each organization of theirs.
ROWS = [(ALICE, None), (ALICE, ACME), (BOB, None), (BOB, ACME), (BOB, GLOBEX)]
# And one Alice left behind in an organization she is no longer in, which no context reaches.
LEFT = (ALICE, GLOBEX)

# Each context, and the one row it reaches.
REACH = [
    pytest.param({"user_id": ALICE}, (ALICE, None), id="alice-personal"),
    pytest.param({"user_id": ALICE, "org_id": ACME}, (ALICE, ACME), id="alice-in-acme"),
    pytest.param({"user_id": BOB}, (BOB, None), id="bob-personal"),
    pytest.param({"user_id": BOB, "org_id": ACME}, (BOB, ACME), id="bob-in-acme"),
    pytest.param({"user_id": BOB, "org_id": GLOBEX}, (BOB, GLOBEX), id="bob-in-globex"),
    pytest.param({"user_id": ALICE, "org_id": GLOBEX}, None, id="alice-in-globex-not-a-member"),
    pytest.param({}, None, id="no-context"),
]
ALL_ROWS = "SELECT user_id::text, org_id::text FROM app.first_steps_dismissals"


@pytest.fixture
def seeded(db: str) -> str:
    migrations.seed(db)
    return db


def add(url: str, user_id: str, org_id: str | None) -> None:
    superuser_query(url, "INSERT INTO app.first_steps_dismissals (user_id, org_id) VALUES (%s, %s)", (user_id, org_id))


def kept(url: str) -> set[tuple[str, str | None]]:
    return set(superuser_query(url, ALL_ROWS))  # type: ignore[arg-type]


@pytest.fixture
def dismissed(seeded: str) -> str:
    for user_id, org_id in [*ROWS, LEFT]:
        add(seeded, user_id, org_id)
    return seeded


@pytest.mark.parametrize(("context", "own"), REACH)
def test_a_context_reads_the_callers_own_row_of_it_alone(
    dismissed: str, context: dict[str, str], own: tuple[str, str | None] | None
) -> None:
    with api_role(dismissed, **context) as conn:
        assert conn.execute(ALL_ROWS).fetchall() == ([own] if own else [])


@pytest.mark.parametrize(("context", "own"), REACH)
def test_a_context_deletes_the_callers_own_row_of_it_alone(
    dismissed: str, context: dict[str, str], own: tuple[str, str | None] | None
) -> None:
    with api_role_rolled_back(dismissed, **context) as conn:
        conn.execute("DELETE FROM app.first_steps_dismissals")
        conn.execute("RESET ROLE")
        left = set(conn.execute(ALL_ROWS).fetchall())

    assert left == {*ROWS, LEFT} - {own}


@pytest.mark.parametrize(("context", "own"), [case for case in REACH if case.values[1] is not None])
def test_a_context_adds_the_callers_own_row_of_it(
    seeded: str, context: dict[str, str], own: tuple[str, str | None]
) -> None:
    with api_role_rolled_back(seeded, **context) as conn:
        conn.execute("INSERT INTO app.first_steps_dismissals (user_id, org_id) VALUES (%s, %s)", own)


@pytest.mark.parametrize(
    ("context", "row"),
    [
        pytest.param({"user_id": ALICE}, (BOB, None), id="another-users"),
        pytest.param({"user_id": ALICE}, (ALICE, ACME), id="personal-adds-an-organizations"),
        pytest.param({"user_id": ALICE, "org_id": ACME}, (ALICE, None), id="organization-adds-the-personal-one"),
        pytest.param({"user_id": ALICE, "org_id": ACME}, (BOB, ACME), id="another-members"),
        pytest.param({"user_id": BOB, "org_id": ACME}, (BOB, GLOBEX), id="another-organization-of-the-caller"),
        pytest.param({"user_id": ALICE, "org_id": GLOBEX}, (ALICE, GLOBEX), id="not-a-member"),
        pytest.param({}, (ALICE, None), id="no-context"),
    ],
)
def test_a_context_adds_no_other_row(seeded: str, context: dict[str, str], row: tuple[str, str | None]) -> None:
    with pytest.raises(psycopg.errors.InsufficientPrivilege), api_role_rolled_back(seeded, **context) as conn:
        conn.execute("INSERT INTO app.first_steps_dismissals (user_id, org_id) VALUES (%s, %s)", row)


def test_a_dismissal_cannot_be_changed(dismissed: str) -> None:
    with pytest.raises(psycopg.errors.InsufficientPrivilege), api_role_rolled_back(dismissed, user_id=ALICE) as conn:
        conn.execute("UPDATE app.first_steps_dismissals SET dismissed_at = now()")


@pytest.mark.parametrize(
    "statement",
    [
        ALL_ROWS,
        "DELETE FROM app.first_steps_dismissals",
        f"INSERT INTO app.first_steps_dismissals (user_id) VALUES ('{ALICE}')",
    ],
    ids=["read", "delete", "add"],
)
def test_the_worker_reaches_no_dismissal(dismissed: str, statement: str) -> None:
    with psycopg.connect(dismissed) as conn, conn.transaction(force_rollback=True):
        conn.execute("SET LOCAL ROLE app_worker")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(statement)  # type: ignore[arg-type]


@pytest.mark.parametrize("org_id", [None, ACME], ids=["personal", "organization"])
def test_one_row_for_a_user_and_a_context(seeded: str, org_id: str | None) -> None:
    add(seeded, ALICE, org_id)

    with pytest.raises(psycopg.errors.UniqueViolation):
        add(seeded, ALICE, org_id)


def test_the_rows_go_with_the_user_and_with_the_organization(seeded: str) -> None:
    [(user,)] = superuser_query(seeded, "INSERT INTO app.users (clerk_user_id) VALUES ('user_gone') RETURNING id::text")
    [(org,)] = superuser_query(
        seeded, "INSERT INTO app.organizations (clerk_org_id) VALUES ('org_gone') RETURNING id::text"
    )
    others: Any = {(ALICE, None), (ALICE, ACME)}
    for row in [(user, None), (user, ACME), (ALICE, org), *others]:
        add(seeded, *row)

    superuser_query(seeded, "DELETE FROM app.organizations WHERE id = %s", (org,))
    assert kept(seeded) == {(user, None), (user, ACME), *others}

    superuser_query(seeded, "DELETE FROM app.users WHERE id = %s", (user,))
    assert kept(seeded) == others
