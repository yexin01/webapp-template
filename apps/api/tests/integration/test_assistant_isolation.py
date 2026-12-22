"""Who reaches which conversation (AST-01, AST-09, T-32, DB-06): its own user only, in the context it was started in.

An administrator of the organization reads nobody else's, and a member who is removed reads none of their own there.
No statement here reads a column in a WHERE or a RETURNING, so only the command's own policy applies.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import psycopg
import pytest
from psycopg import sql

from app.kernel.infrastructure import migrations
from tests.conftest import superuser_query

pytestmark = pytest.mark.db

ALICE = "00000000-0000-4000-8000-00000000a11c"
BOB = "00000000-0000-4000-8000-0000000000b0"
ACME = "00000000-0000-4000-8000-0000000a0001"  # alice admin, bob member
GLOBEX = "00000000-0000-4000-8000-0000000a0002"  # bob admin only
# One conversation, with one message, per user and context: by its ID, who started it where.
ROWS = {
    "00000000-0000-4000-8000-00000000c001": (ALICE, None),
    "00000000-0000-4000-8000-00000000c002": (BOB, None),
    "00000000-0000-4000-8000-00000000c003": (ALICE, ACME),
    "00000000-0000-4000-8000-00000000c004": (BOB, ACME),
    "00000000-0000-4000-8000-00000000c005": (BOB, GLOBEX),
}
ALICE_PERSONAL, BOB_PERSONAL, ALICE_ACME, BOB_ACME, BOB_GLOBEX = ROWS
TABLES = {"assistant_conversations": "id", "assistant_messages": "conversation_id"}

REACH = [
    pytest.param({"user_id": ALICE}, {ALICE_PERSONAL}, id="alice-personal"),
    pytest.param({"user_id": BOB}, {BOB_PERSONAL}, id="bob-personal"),
    pytest.param({"user_id": ALICE, "org_id": ACME}, {ALICE_ACME}, id="alice-admin-in-acme-reads-no-members"),
    pytest.param({"user_id": BOB, "org_id": ACME}, {BOB_ACME}, id="bob-in-acme"),
    pytest.param({"user_id": BOB, "org_id": GLOBEX}, {BOB_GLOBEX}, id="bob-in-globex"),
    pytest.param({"user_id": ALICE, "org_id": GLOBEX}, set(), id="alice-in-globex-not-a-member"),
    pytest.param({}, set(), id="no-context"),
]


@pytest.fixture
def seeded(db: str) -> str:
    migrations.seed(db)
    for conversation, (user, org) in ROWS.items():
        superuser_query(
            db,
            "INSERT INTO app.assistant_conversations (id, user_id, org_id, created_at, updated_at) "
            "VALUES (%s, %s, %s, now(), now())",
            (conversation, user, org),
        )
        superuser_query(
            db,
            "INSERT INTO app.assistant_messages "
            "(conversation_id, id, user_id, org_id, position, role, parts, status, created_at) "
            "VALUES (%s, gen_random_uuid(), %s, %s, 1, 'user', '[]', 'complete', now())",
            (conversation, user, org),
        )
    return db


@contextmanager
def as_role(url: str, context: dict[str, str], role: str = "app_api") -> Iterator[psycopg.Connection]:
    with psycopg.connect(url) as conn, conn.transaction(force_rollback=True):
        conn.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(role)))
        for key, value in context.items():
            conn.execute("SELECT set_config(%s, %s, true)", (f"app.{key}", value))
        yield conn


def reached_by(conn: psycopg.Connection, table: str) -> set[str]:
    query = sql.SQL("SELECT {} FROM app.{}").format(sql.Identifier(TABLES[table]), sql.Identifier(table))
    return {str(row) for (row,) in conn.execute(query).fetchall()}


@pytest.mark.parametrize("table", TABLES)
@pytest.mark.parametrize(("context", "reached"), REACH)
def test_a_select_returns_only_the_callers_own_rows_in_this_context(
    seeded: str, table: str, context: dict[str, str], reached: set[str]
) -> None:
    with as_role(seeded, context) as conn:
        assert reached_by(conn, table) == reached


@pytest.mark.parametrize(("context", "reached"), REACH)
def test_a_member_removed_from_an_organization_reads_nothing_there(
    seeded: str, context: dict[str, str], reached: set[str]
) -> None:
    superuser_query(seeded, "DELETE FROM app.organization_memberships")
    personal = {row for row in reached if ROWS[row][1] is None}
    for table in TABLES:
        with as_role(seeded, context) as conn:
            assert reached_by(conn, table) == personal


@pytest.mark.parametrize(
    ("table", "statement"),
    [
        ("assistant_conversations", "UPDATE app.assistant_conversations SET title = 'reached'"),
        ("assistant_messages", "UPDATE app.assistant_messages SET error_code = 'reached'"),
    ],
)
@pytest.mark.parametrize(("context", "reached"), REACH)
def test_an_update_without_a_filter_changes_only_the_callers_own_rows(
    seeded: str, table: str, statement: str, context: dict[str, str], reached: set[str]
) -> None:
    column = "title" if table == "assistant_conversations" else "error_code"
    with as_role(seeded, context) as conn:
        conn.execute(statement)  # type: ignore[arg-type]
        conn.execute("RESET ROLE")
        query = sql.SQL("SELECT {} FROM app.{} WHERE {} = 'reached'").format(
            sql.Identifier(TABLES[table]), sql.Identifier(table), sql.Identifier(column)
        )
        assert {str(row) for (row,) in conn.execute(query).fetchall()} == reached


@pytest.mark.parametrize("table", TABLES)
@pytest.mark.parametrize(("context", "reached"), REACH)
def test_a_delete_without_a_filter_removes_only_the_callers_own_rows(
    seeded: str, table: str, context: dict[str, str], reached: set[str]
) -> None:
    with as_role(seeded, context) as conn:
        conn.execute(sql.SQL("DELETE FROM app.{}").format(sql.Identifier(table)))
        conn.execute("RESET ROLE")
        assert set(ROWS) - reached_by(conn, table) == reached


def inserts(conn: psycopg.Connection, user: str, org: str | None) -> bool:
    try:
        with conn.transaction():
            conn.execute(
                "INSERT INTO app.assistant_conversations (user_id, org_id, created_at, updated_at) "
                "VALUES (%s, %s, now(), now())",
                (user, org),
            )
    except psycopg.errors.InsufficientPrivilege:
        return False
    return True


@pytest.mark.parametrize(("context", "reached"), REACH)
def test_a_conversation_is_accepted_only_as_the_callers_own_in_this_context(
    seeded: str, context: dict[str, str], reached: set[str]
) -> None:
    own = {(user, org) for user, org in (ROWS[row] for row in reached)}
    everyone = set(ROWS.values()) | {(ALICE, GLOBEX)}
    with as_role(seeded, context) as conn:
        assert {pair for pair in everyone if inserts(conn, *pair)} == own


def adds(conn: psycopg.Connection, conversation: str, user: str, org: str | None, position: int = 2) -> bool:
    try:
        with conn.transaction():
            conn.execute(
                "INSERT INTO app.assistant_messages "
                "(conversation_id, id, user_id, org_id, position, role, parts, status, created_at) "
                "VALUES (%s, gen_random_uuid(), %s, %s, %s, 'user', '[]', 'complete', now())",
                (conversation, user, org, position),
            )
    except (psycopg.errors.InsufficientPrivilege, psycopg.errors.ForeignKeyViolation):
        return False
    return True


@pytest.mark.parametrize(("context", "reached"), REACH)
def test_a_message_goes_only_into_a_conversation_the_caller_reaches(
    seeded: str, context: dict[str, str], reached: set[str]
) -> None:
    user, org = context.get("user_id", ALICE), context.get("org_id")
    with as_role(seeded, context) as conn:
        assert {row for row in ROWS if adds(conn, row, user, org)} == reached
        # Nor under the other's name, which the composite key and the policy each refuse.
        assert not any(adds(conn, row, ROWS[row][0], ROWS[row][1], 3) for row in set(ROWS) - reached)


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE app.assistant_conversations SET user_id = '00000000-0000-4000-8000-0000000000b0'",
        "UPDATE app.assistant_conversations SET org_id = NULL",
        "UPDATE app.assistant_messages SET user_id = '00000000-0000-4000-8000-0000000000b0'",
        "UPDATE app.assistant_messages SET position = 9",
        "UPDATE app.assistant_messages SET role = 'assistant'",
        "UPDATE app.assistant_messages SET conversation_id = gen_random_uuid()",
    ],
)
def test_who_a_row_belongs_to_and_its_place_cannot_be_changed(seeded: str, statement: str) -> None:
    with as_role(seeded, {"user_id": ALICE}) as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute(statement)  # type: ignore[arg-type]


@pytest.mark.parametrize("table", TABLES)
def test_the_worker_role_reaches_no_conversation(seeded: str, table: str) -> None:
    with as_role(seeded, {}, "app_worker") as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute(sql.SQL("SELECT 1 FROM app.{}").format(sql.Identifier(table)))


def test_one_message_of_a_conversation_is_running_at_a_time(seeded: str) -> None:
    add = (
        "INSERT INTO app.assistant_messages "
        "(conversation_id, id, user_id, org_id, position, role, parts, status, created_at) "
        "VALUES (%s, gen_random_uuid(), %s, NULL, %s, 'assistant', '[]', 'running', now())"
    )
    superuser_query(seeded, add, (ALICE_PERSONAL, ALICE, 2))
    with pytest.raises(psycopg.errors.UniqueViolation):
        superuser_query(seeded, add, (ALICE_PERSONAL, ALICE, 3))
    superuser_query(seeded, add, (BOB_PERSONAL, BOB, 2))  # another conversation's is its own


@pytest.mark.parametrize(("parent", "key"), [("users", ALICE), ("organizations", ACME)])
def test_a_conversation_and_its_messages_go_with_their_user_and_organization(
    seeded: str, parent: str, key: str
) -> None:
    # The seeded projects restrict the deletion of their tenants; they are not what is tested here.
    superuser_query(seeded, "DELETE FROM app.projects")
    superuser_query(seeded, "DELETE FROM app.organization_memberships")
    superuser_query(seeded, f"DELETE FROM app.{parent} WHERE id = %s", (key,))  # noqa: S608 - from the parameters above
    for table, column in TABLES.items():
        left = {str(row) for (row,) in superuser_query(seeded, f"SELECT {column} FROM app.{table}")}  # noqa: S608
        gone = {row for row, (user, org) in ROWS.items() if key in (user, org)}
        assert left == set(ROWS) - gone
