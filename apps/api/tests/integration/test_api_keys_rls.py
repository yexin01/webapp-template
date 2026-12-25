"""Who reaches which API key (DB-06, KEY-06): the API's role reads, adds and revokes the caller's own keys of the
caller's context; the worker's role reads any of them to sign a request in, notes its use, revokes them for the
operator and deletes. And what the table refuses to hold.

No application code runs here, and no statement names a row, so only the policy of its own command applies.
"""

from __future__ import annotations

import hashlib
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
# A key for every user in every context they have, and one Alice left in an organization she is no longer in.
ROWS = [(ALICE, None), (ALICE, ACME), (BOB, None), (BOB, ACME), (BOB, GLOBEX)]
LEFT = (ALICE, GLOBEX)

REACH = [
    pytest.param({"user_id": ALICE}, (ALICE, None), id="alice-personal"),
    pytest.param({"user_id": ALICE, "org_id": ACME}, (ALICE, ACME), id="alice-in-acme"),
    pytest.param({"user_id": BOB}, (BOB, None), id="bob-personal"),
    pytest.param({"user_id": BOB, "org_id": ACME}, (BOB, ACME), id="bob-in-acme"),
    pytest.param({"user_id": BOB, "org_id": GLOBEX}, (BOB, GLOBEX), id="bob-in-globex"),
    pytest.param({"user_id": ALICE, "org_id": GLOBEX}, None, id="alice-in-globex-not-a-member"),
    pytest.param({}, None, id="no-context"),
]
ALL_ROWS = "SELECT user_id::text, org_id::text FROM app.api_keys"
NEW = (
    "INSERT INTO app.api_keys (user_id, org_id, name, key_hash, hint, permissions, created_at, expires_at) "
    "VALUES (%s, %s, %s, %s, %s, %s, now(), now() + interval '90 days')"
)


def row(user_id: str, org_id: str | None, *, name: str = "a key", seed: str = "") -> tuple[Any, ...]:
    digest = hashlib.sha256(f"{user_id}{org_id}{name}{seed}".encode()).digest()
    return (user_id, org_id, name, digest, "abcd", ["project:read"])


@pytest.fixture
def seeded(db: str) -> str:
    migrations.seed(db)
    return db


@pytest.fixture
def keyed(seeded: str) -> str:
    for user_id, org_id in [*ROWS, LEFT]:
        superuser_query(seeded, NEW, row(user_id, org_id))
    return seeded


@pytest.mark.parametrize(("context", "own"), REACH)
def test_a_context_reads_the_callers_own_keys_of_it_alone(
    keyed: str, context: dict[str, str], own: tuple[str, str | None] | None
) -> None:
    with api_role(keyed, **context) as conn:
        assert conn.execute(ALL_ROWS).fetchall() == ([own] if own else [])


@pytest.mark.parametrize(("context", "own"), REACH)
def test_a_context_revokes_the_callers_own_keys_of_it_alone(
    keyed: str, context: dict[str, str], own: tuple[str, str | None] | None
) -> None:
    with api_role_rolled_back(keyed, **context) as conn:
        conn.execute("UPDATE app.api_keys SET revoked_at = now()")
        conn.execute("RESET ROLE")
        revoked = set(conn.execute(f"{ALL_ROWS} WHERE revoked_at IS NOT NULL").fetchall())

    assert revoked == ({own} if own else set())


def test_a_revoked_key_is_not_brought_back(keyed: str) -> None:
    superuser_query(keyed, "UPDATE app.api_keys SET revoked_at = now()")

    with api_role_rolled_back(keyed, user_id=ALICE) as conn:
        conn.execute("UPDATE app.api_keys SET revoked_at = NULL")
        conn.execute("RESET ROLE")
        assert conn.execute(f"{ALL_ROWS} WHERE revoked_at IS NULL").fetchall() == []


@pytest.mark.parametrize(("context", "own"), [case for case in REACH if case.values[1] is not None])
def test_a_context_adds_the_callers_own_key_of_it(
    seeded: str, context: dict[str, str], own: tuple[str, str | None]
) -> None:
    with api_role_rolled_back(seeded, **context) as conn:
        conn.execute(NEW, row(*own))


@pytest.mark.parametrize(
    ("context", "owner"),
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
def test_a_context_adds_no_other_key(seeded: str, context: dict[str, str], owner: tuple[str, str | None]) -> None:
    with pytest.raises(psycopg.errors.InsufficientPrivilege), api_role_rolled_back(seeded, **context) as conn:
        conn.execute(NEW, row(*owner))


@pytest.mark.parametrize("column", ["revoked_at", "last_used_at"])
def test_a_new_key_is_neither_used_nor_revoked(seeded: str, column: str) -> None:
    sql = (
        f"INSERT INTO app.api_keys (user_id, name, key_hash, hint, permissions, expires_at, {column}) "
        "VALUES (%s, 'x', %s, 'abcd', '{project:read}', now() + interval '1 day', now())"
    )
    with pytest.raises(psycopg.errors.InsufficientPrivilege), api_role_rolled_back(seeded, user_id=ALICE) as conn:
        conn.execute(sql, (ALICE, b"\x01" * 32))  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "statement",
    [
        "DELETE FROM app.api_keys",
        "UPDATE app.api_keys SET name = 'renamed'",
        "UPDATE app.api_keys SET permissions = '{project:read}'",
        "UPDATE app.api_keys SET expires_at = now() + interval '1 day'",
        "UPDATE app.api_keys SET last_used_at = now()",
        "UPDATE app.api_keys SET user_id = user_id",
    ],
    ids=["delete", "name", "permissions", "expiry", "last-used", "owner"],
)
def test_the_api_role_changes_nothing_but_the_revocation(keyed: str, statement: str) -> None:
    with pytest.raises(psycopg.errors.InsufficientPrivilege), api_role_rolled_back(keyed, user_id=ALICE) as conn:
        conn.execute(statement)  # type: ignore[arg-type]


def test_the_worker_reads_every_key_notes_its_use_revokes_and_deletes(keyed: str) -> None:
    with psycopg.connect(keyed) as conn, conn.transaction(force_rollback=True):
        conn.execute("SET LOCAL ROLE app_worker")
        assert len(conn.execute(ALL_ROWS).fetchall()) == len(ROWS) + 1
        assert conn.execute("UPDATE app.api_keys SET last_used_at = now()").rowcount == len(ROWS) + 1
        assert conn.execute("UPDATE app.api_keys SET revoked_at = now()").rowcount == len(ROWS) + 1
        assert conn.execute("DELETE FROM app.api_keys").rowcount == len(ROWS) + 1


def test_the_worker_brings_no_revoked_key_back(keyed: str) -> None:
    """The operator's command ends keys as the worker; nothing the worker does makes one work again."""
    superuser_query(keyed, "UPDATE app.api_keys SET revoked_at = now()")

    with psycopg.connect(keyed) as conn, conn.transaction(force_rollback=True):
        conn.execute("SET LOCAL ROLE app_worker")
        assert conn.execute("UPDATE app.api_keys SET revoked_at = NULL").rowcount == 0


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE app.api_keys SET permissions = '{project:read}'",
        "UPDATE app.api_keys SET key_hash = key_hash",
        f"INSERT INTO app.api_keys (user_id, name, key_hash, hint, permissions, expires_at) "
        f"VALUES ('{ALICE}', 'x', '\\x{'00' * 32}', 'abcd', '{{project:read}}', now() + interval '1 day')",
    ],
    ids=["permissions", "hash", "add"],
)
def test_the_worker_writes_nothing_else(keyed: str, statement: str) -> None:
    with psycopg.connect(keyed) as conn, conn.transaction(force_rollback=True):
        conn.execute("SET LOCAL ROLE app_worker")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(statement)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("name", ""),
        ("name", "x" * 101),
        ("key_hash", b"\x00" * 31),
        ("hint", "abc"),
        ("hint", "ab.d"),
        ("permissions", []),
        ("permissions", ["project:create"]),
        ("permissions", ["project:read", "project:delete"]),
        ("permissions", ["read"]),
        ("permissions", ["project:read project:delete"]),
        ("permissions", ["project:read", None]),
        ("permissions", ["project:read"] * 21),
    ],
)
def test_the_table_refuses_what_a_key_never_holds(seeded: str, column: str, value: object) -> None:
    fields: dict[str, object] = {
        "name": "x",
        "key_hash": b"\x02" * 32,
        "hint": "abcd",
        "permissions": ["project:read"],
    } | {column: value}
    with pytest.raises(psycopg.errors.CheckViolation):
        superuser_query(seeded, NEW, (ALICE, None, *fields.values()))


@pytest.mark.parametrize("days", ["-1 days", "0 days", "366 days"])
def test_the_table_refuses_an_expiry_outside_a_year(seeded: str, days: str) -> None:
    sql = (
        "INSERT INTO app.api_keys (user_id, name, key_hash, hint, permissions, created_at, expires_at) "
        f"VALUES (%s, 'x', %s, 'abcd', '{{project:read}}', now(), now() + interval '{days}')"
    )
    with pytest.raises(psycopg.errors.CheckViolation):
        superuser_query(seeded, sql, (ALICE, b"\x03" * 32))


def test_one_row_for_a_hash(seeded: str) -> None:
    superuser_query(seeded, NEW, row(ALICE, None))

    with pytest.raises(psycopg.errors.UniqueViolation):
        superuser_query(seeded, NEW, row(ALICE, None))


def test_the_keys_go_with_the_user_and_with_the_organization(seeded: str) -> None:
    [(user,)] = superuser_query(seeded, "INSERT INTO app.users (clerk_user_id) VALUES ('user_gone') RETURNING id::text")
    [(org,)] = superuser_query(
        seeded, "INSERT INTO app.organizations (clerk_org_id) VALUES ('org_gone') RETURNING id::text"
    )
    for owner in [(user, None), (user, ACME), (ALICE, org), (ALICE, None)]:
        superuser_query(seeded, NEW, row(*owner))

    superuser_query(seeded, "DELETE FROM app.organizations WHERE id = %s", (org,))
    assert set(superuser_query(seeded, ALL_ROWS)) == {(user, None), (user, ACME), (ALICE, None)}

    superuser_query(seeded, "DELETE FROM app.users WHERE id = %s", (user,))
    assert set(superuser_query(seeded, ALL_ROWS)) == {(ALICE, None)}
