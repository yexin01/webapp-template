"""Who may read and change a notification, asked of the database itself (NTF-01, DB-06).

Raw SQL as the runtime roles, past every filter of the application, so that what these find is the database's own
answer. ``alice`` is a member of ``acme``; ``bob`` of ``acme`` and ``globex``.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import psycopg
import pytest

from app.kernel.infrastructure import migrations
from tests.conftest import superuser_query

pytestmark = pytest.mark.db

ALICE = "00000000-0000-4000-8000-00000000a11c"
BOB = "00000000-0000-4000-8000-0000000000b0"
ACME = "00000000-0000-4000-8000-0000000a0001"
GLOBEX = "00000000-0000-4000-8000-0000000a0002"
TITLES = "SELECT title FROM app.notifications ORDER BY title"


@pytest.fixture(name="seeded")
def seeded_fixture(db: str) -> str:
    migrations.seed(db)
    for user, org, title in (
        (ALICE, None, "alice"),
        (ALICE, ACME, "alice in acme"),
        (ALICE, GLOBEX, "alice about globex"),
        (BOB, None, "bob"),
        (BOB, GLOBEX, "bob in globex"),
    ):
        superuser_query(
            db,
            "INSERT INTO app.notifications (user_id, org_id, kind, title, key, created_at) "
            "VALUES (%s, %s, 'tests.happened', %s, %s, now())",
            (user, org, title, title),
        )
    for user in (ALICE, BOB):
        superuser_query(
            db, "INSERT INTO app.notification_preferences (user_id, kind) VALUES (%s, 'tests.off')", (user,)
        )
    return db


@contextmanager
def as_role(url: str, role: str, user: str | None = None) -> Iterator[psycopg.Connection]:
    """A transaction of ``role`` for ``user``, rolled back."""
    with psycopg.connect(url) as conn, conn.transaction(force_rollback=True):
        conn.execute(f"SET LOCAL ROLE {role}")
        if user is not None:
            conn.execute("SELECT set_config('app.user_id', %s, true)", (user,))
        yield conn


def column(conn: psycopg.Connection, sql: str) -> list[Any]:
    return [row[0] for row in conn.execute(sql).fetchall()]


def test_without_a_user_the_api_role_sees_no_row(seeded: str) -> None:
    with as_role(seeded, "app_api") as conn:
        assert column(conn, TITLES) == []
        assert column(conn, "SELECT kind FROM app.notification_preferences") == []
        assert conn.execute("UPDATE app.notifications SET read_at = now()").rowcount == 0


def test_a_user_sees_their_own_and_an_organizations_only_while_a_member(seeded: str) -> None:
    """Alice has one about globex, of which she is no member: it was written when she was, or by a mistake."""
    with as_role(seeded, "app_api", ALICE) as conn:
        assert column(conn, TITLES) == ["alice", "alice in acme"]
    with as_role(seeded, "app_api", BOB) as conn:
        assert column(conn, TITLES) == ["bob", "bob in globex"]
    superuser_query(
        seeded, "DELETE FROM app.organization_memberships WHERE user_id = %s AND org_id = %s", (ALICE, ACME)
    )
    with as_role(seeded, "app_api", ALICE) as conn:
        assert column(conn, TITLES) == ["alice"]
        assert conn.execute("UPDATE app.notifications SET read_at = now()").rowcount == 1


def test_a_user_can_mark_their_own_as_read_and_change_nothing_else(seeded: str) -> None:
    with as_role(seeded, "app_api", ALICE) as conn:
        assert conn.execute("UPDATE app.notifications SET read_at = now()").rowcount == 2
    for statement in (
        "UPDATE app.notifications SET title = 'mine now'",
        "UPDATE app.notifications SET user_id = '00000000-0000-4000-8000-0000000000b0'",
        "DELETE FROM app.notifications",
        "INSERT INTO app.notifications (user_id, kind, title, key, created_at) "
        f"VALUES ('{ALICE}', 'tests.happened', 't', 'new', now())",
    ):
        with as_role(seeded, "app_api", ALICE) as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(statement)


def test_a_user_turns_kinds_off_and_on_for_themselves_only(seeded: str) -> None:
    with as_role(seeded, "app_api", ALICE) as conn:
        assert column(conn, "SELECT user_id::text FROM app.notification_preferences") == [ALICE]
        conn.execute("INSERT INTO app.notification_preferences (user_id, kind) VALUES (%s, 'tests.more')", (ALICE,))
        assert conn.execute("DELETE FROM app.notification_preferences").rowcount == 2
    with as_role(seeded, "app_api", ALICE) as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute("INSERT INTO app.notification_preferences (user_id, kind) VALUES (%s, 'tests.more')", (BOB,))


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT title FROM app.notifications",
        "SELECT body FROM app.notifications",
        "SELECT link FROM app.notifications",
        "UPDATE app.notifications SET read_at = now()",
        "DELETE FROM app.notification_preferences",
    ],
)
def test_the_worker_writes_and_prunes_without_reading_what_a_notice_says(seeded: str, statement: str) -> None:
    with as_role(seeded, "app_worker") as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute(statement)


def test_the_worker_writes_reads_what_it_needs_and_deletes(seeded: str) -> None:
    with as_role(seeded, "app_worker") as conn:
        inserted = conn.execute(
            "INSERT INTO app.notifications (user_id, kind, title, key, created_at) "
            "VALUES (%s, 'tests.happened', 't', 'alice', now()) ON CONFLICT (user_id, key) DO NOTHING RETURNING id",
            (ALICE,),
        )
        assert inserted.fetchall() == []  # the key is taken
        assert len(column(conn, "SELECT kind FROM app.notification_preferences")) == 2
        assert conn.execute("DELETE FROM app.notifications").rowcount == 5


@pytest.mark.parametrize(
    ("column_name", "value"),
    [
        ("title", ""),
        ("title", "x" * 121),
        ("body", "x" * 501),
        ("link", "https://evil.example"),
        ("link", "//evil.example"),
        ("link", "/\\evil.example"),
        ("kind", ""),
        ("key", ""),
        ("key", "k" * 201),
    ],
)
def test_the_table_refuses_what_the_port_refuses(seeded: str, column_name: str, value: str) -> None:
    """A second line of defence: whatever writes a row, it holds bounded text and no address outside the app."""
    row = {
        "user_id": ALICE,
        "kind": "tests.happened",
        "title": "t",
        "body": "",
        "link": "/",
        "key": "new",
        column_name: value,
    }
    with pytest.raises(psycopg.errors.CheckViolation):
        superuser_query(
            seeded,
            "INSERT INTO app.notifications (user_id, kind, title, body, link, key, created_at) "
            "VALUES (%(user_id)s, %(kind)s, %(title)s, %(body)s, %(link)s, %(key)s, now())",
            row,  # type: ignore[arg-type]
        )


def test_a_user_and_key_are_one_notification_and_an_organizations_rows_go_with_it(seeded: str) -> None:
    with pytest.raises(psycopg.errors.UniqueViolation):
        superuser_query(
            seeded,
            "INSERT INTO app.notifications (user_id, kind, title, key, created_at) "
            "VALUES (%s, 'tests.happened', 't', 'alice', now())",
            (ALICE,),
        )
    with psycopg.connect(seeded) as conn, conn.transaction(force_rollback=True):
        row = conn.execute("INSERT INTO app.organizations (clerk_org_id) VALUES ('org_gone') RETURNING id").fetchone()
        assert row is not None
        conn.execute(
            "INSERT INTO app.notifications (user_id, org_id, kind, title, key, created_at) "
            "VALUES (%s, %s, 'tests.happened', 'gone', 'gone', now())",
            (ALICE, row[0]),
        )
        conn.execute("DELETE FROM app.organizations WHERE id = %s", (row[0],))
        assert "gone" not in column(conn, TITLES)
