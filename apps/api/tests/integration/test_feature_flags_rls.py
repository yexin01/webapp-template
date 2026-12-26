"""Who may read and change a flag's rules, asked of the database itself (FLAG-04, T-35, DB-06).

Raw SQL as the runtime roles, past every filter of the application, so that what these find is the database's own
answer. ``alice`` is a member of ``acme``; ``bob`` of ``acme`` and ``globex``.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import psycopg
import pytest
from psycopg.errors import CheckViolation, InsufficientPrivilege, UniqueViolation

from app.kernel.infrastructure import migrations
from tests.conftest import superuser_query

pytestmark = pytest.mark.db

ALICE = "00000000-0000-4000-8000-00000000a11c"
BOB = "00000000-0000-4000-8000-0000000000b0"
ACME = "00000000-0000-4000-8000-0000000a0001"
GLOBEX = "00000000-0000-4000-8000-0000000a0002"
# Every rule, told as its key and its subject.
RULES = (
    "SELECT key || ' ' || coalesce('user ' || user_id::text, 'org ' || org_id::text, 'everyone') "
    "FROM app.feature_flag_rules ORDER BY 1"
)
INSERT = "INSERT INTO app.feature_flag_rules (key, org_id, user_id, enabled, share) VALUES (%s, %s, %s, true, %s)"


def add(url: str, key: str, org: str | None = None, user: str | None = None) -> None:
    superuser_query(url, INSERT, (key, org, user, 100 if org is None and user is None else None))


@pytest.fixture(name="seeded")
def seeded_fixture(db: str) -> str:
    migrations.seed(db)
    add(db, "projects.a")
    add(db, "projects.a", user=ALICE)
    add(db, "projects.a", user=BOB)
    add(db, "projects.a", org=ACME)
    add(db, "projects.a", org=GLOBEX)
    add(db, "projects.b", user=BOB)
    return db


@contextmanager
def as_role(url: str, role: str, user: str | None = None, org: str | None = None) -> Iterator[psycopg.Connection]:
    """A transaction of ``role`` in the context of ``user`` and ``org``, rolled back."""
    with psycopg.connect(url) as conn, conn.transaction(force_rollback=True):
        conn.execute(f"SET LOCAL ROLE {role}")
        if user is not None:
            conn.execute("SELECT set_config('app.user_id', %s, true)", (user,))
        if org is not None:
            conn.execute("SELECT set_config('app.org_id', %s, true)", (org,))
        yield conn


def column(conn: psycopg.Connection, sql: str) -> list[Any]:
    return [row[0] for row in conn.execute(sql).fetchall()]


EVERYONE = "projects.a everyone"
ALICES = f"projects.a user {ALICE}"
BOBS = [f"projects.a user {BOB}", f"projects.b user {BOB}"]
ACMES = f"projects.a org {ACME}"
GLOBEXS = f"projects.a org {GLOBEX}"


@pytest.mark.parametrize(
    ("user", "org", "seen"),
    [
        pytest.param(ALICE, None, [EVERYONE, ALICES], id="alice-personal"),
        pytest.param(BOB, None, [EVERYONE, *BOBS], id="bob-personal"),
        pytest.param(ALICE, ACME, [EVERYONE, ACMES, ALICES], id="alice-in-acme"),
        pytest.param(BOB, ACME, [EVERYONE, ACMES, *BOBS], id="bob-in-acme-a-member-of-both"),
        pytest.param(BOB, GLOBEX, [EVERYONE, GLOBEXS, *BOBS], id="bob-in-globex-a-member-of-both"),
        pytest.param(ALICE, GLOBEX, [EVERYONE, ALICES], id="alice-in-globex-not-a-member"),
        pytest.param(None, None, [], id="no-caller"),
        pytest.param(None, ACME, [], id="an-organization-without-a-caller"),
    ],
)
def test_the_api_role_reads_everyones_rules_the_callers_own_and_the_context_organizations(
    seeded: str, user: str | None, org: str | None, seen: list[str]
) -> None:
    with as_role(seeded, "app_api", user, org) as conn:
        assert column(conn, RULES) == sorted(seen)


@pytest.mark.parametrize(
    "statement",
    [
        f"INSERT INTO app.feature_flag_rules (key, user_id, enabled) VALUES ('projects.c', '{ALICE}', true)",
        f"INSERT INTO app.feature_flag_rules (key, org_id, enabled) VALUES ('projects.c', '{ACME}', true)",
        "INSERT INTO app.feature_flag_rules (key, enabled, share) VALUES ('projects.c', true, 100)",
        "UPDATE app.feature_flag_rules SET enabled = false",
        "UPDATE app.feature_flag_rules SET share = 100 WHERE org_id IS NULL AND user_id IS NULL",
        "DELETE FROM app.feature_flag_rules",
        "TRUNCATE app.feature_flag_rules",
    ],
)
def test_the_api_role_writes_no_rule_not_even_its_callers_own(seeded: str, statement: str) -> None:
    with pytest.raises(InsufficientPrivilege), as_role(seeded, "app_api", ALICE, ACME) as conn:
        conn.execute(statement)
    assert superuser_query(seeded, "SELECT count(*) FROM app.feature_flag_rules") == [(6,)]


def test_the_worker_role_reads_and_writes_every_rule(seeded: str) -> None:
    with as_role(seeded, "app_worker") as conn:
        assert len(column(conn, RULES)) == 6
        conn.execute(INSERT, ("projects.c", None, ALICE, None))
        assert conn.execute("UPDATE app.feature_flag_rules SET enabled = false").rowcount == 7
        assert conn.execute("DELETE FROM app.feature_flag_rules").rowcount == 7


@pytest.mark.parametrize(
    ("org", "user", "share"),
    [
        pytest.param(ACME, ALICE, None, id="two-subjects"),
        pytest.param(None, None, None, id="everyones-without-a-share"),
        pytest.param(ACME, None, 50, id="an-organizations-with-a-share"),
        pytest.param(None, ALICE, 50, id="a-users-with-a-share"),
        pytest.param(None, None, 101, id="a-share-over-100"),
        pytest.param(None, None, -1, id="a-share-below-0"),
    ],
)
def test_the_table_refuses_a_rule_that_is_not_one_subject_and_a_share_for_everyone_only(
    seeded: str, org: str | None, user: str | None, share: int | None
) -> None:
    with pytest.raises(CheckViolation):
        superuser_query(seeded, INSERT, ("projects.z", org, user, share))


@pytest.mark.parametrize(("key", "refused"), [("a" * 2, True), ("a" * 3, False), ("a" * 80, False), ("a" * 81, True)])
def test_a_key_of_3_to_80_characters_is_stored(db: str, key: str, refused: bool) -> None:
    if refused:
        with pytest.raises(CheckViolation):
            add(db, key)
    else:
        add(db, key)


@pytest.mark.parametrize(
    ("org", "user"), [(None, None), (ACME, None), (None, ALICE)], ids=["everyone", "organization", "user"]
)
def test_a_key_has_one_rule_for_a_subject(seeded: str, org: str | None, user: str | None) -> None:
    with pytest.raises(UniqueViolation):
        add(seeded, "projects.a", org=org, user=user)


def mark_deleted(url: str, table: str, row: str) -> None:
    """As identity marks a deleted user or organization: the worker, the deletion time on the row."""
    with psycopg.connect(url) as conn, conn.transaction():
        conn.execute("SET LOCAL ROLE app_worker")
        assert conn.execute(f"UPDATE app.{table} SET deleted_at = now() WHERE id = %s", (row,)).rowcount == 1


def test_a_deleted_users_rules_go_with_them(seeded: str) -> None:
    mark_deleted(seeded, "users", BOB)
    assert column_of(seeded, RULES) == sorted([EVERYONE, ACMES, GLOBEXS, ALICES])


def test_a_deleted_organizations_rules_go_with_it(seeded: str) -> None:
    mark_deleted(seeded, "organizations", ACME)
    assert column_of(seeded, RULES) == sorted([EVERYONE, GLOBEXS, ALICES, *BOBS])


def test_a_user_or_organization_removed_from_the_database_takes_their_rules(seeded: str) -> None:
    """The application never removes either; an operator who does takes their rules with them."""
    superuser_query(seeded, "DELETE FROM app.projects")
    superuser_query(seeded, "DELETE FROM app.organizations WHERE id = %s", (GLOBEX,))
    superuser_query(seeded, "DELETE FROM app.users WHERE id = %s", (BOB,))
    assert column_of(seeded, RULES) == sorted([EVERYONE, ACMES, ALICES])


def column_of(url: str, sql: str) -> list[Any]:
    return [row[0] for row in superuser_query(url, sql)]
