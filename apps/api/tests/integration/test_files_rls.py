"""The database's own rules for files (FILE-04, FILE-08, DB-06, DB-07), proven with raw SQL as the runtime roles:
isolation between users and organizations, what a request and system work may change, and the queue that no deletion
of a row gets past."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from uuid import uuid4

import psycopg
import pytest

from app.kernel.infrastructure import migrations
from tests.conftest import superuser_query

pytestmark = pytest.mark.db

ALICE = "00000000-0000-4000-8000-00000000a11c"
BOB = "00000000-0000-4000-8000-0000000000b0"
ACME = "00000000-0000-4000-8000-0000000a0001"  # alice admin, bob member
GLOBEX = "00000000-0000-4000-8000-0000000a0002"  # bob admin only

ALICES = "00000000-0000-4000-8000-00000000f001"  # alice's personal file
ACMES = "00000000-0000-4000-8000-00000000f002"  # in acme, uploaded by alice
GLOBEXS = "00000000-0000-4000-8000-00000000f003"  # in globex, uploaded by bob
OWNERS = {ALICES: f"user/{ALICE}", ACMES: f"org/{ACME}", GLOBEXS: f"org/{GLOBEX}"}

_INSERT_FILE = """
    INSERT INTO app.files (id, org_id, owner_user_id, created_by, name, media_type, size_bytes, status, object_key,
                           upload_expires_at)
    VALUES (%s, %s, %s, %s, 'f.txt', 'text/plain', 1, %s, %s, now() + interval '10 minutes')
"""


@pytest.fixture(name="seeded")
def seeded_fixture(db: str) -> str:
    """Three files, one of each owner, each with one part of text, ready."""
    migrations.seed(db)
    with psycopg.connect(db, autocommit=True) as conn:
        for file_id, org_id, owner, creator in (
            (ALICES, None, ALICE, ALICE),
            (ACMES, ACME, None, ALICE),
            (GLOBEXS, GLOBEX, None, BOB),
        ):
            key = f"files/{OWNERS[file_id]}/{file_id}/{'0' * 32}"
            conn.execute(_INSERT_FILE, (file_id, org_id, owner, creator, "ready", key))
            conn.execute(
                "INSERT INTO app.file_parts (file_id, position, label, text) VALUES (%s, 1, 'Document', %s)",
                (file_id, f"text of {file_id}"),
            )
    return db


@contextmanager
def as_role(url: str, role: str, **ctx: str) -> Iterator[psycopg.Connection]:
    """A transaction as ``role`` with the given context, rolled back at the end."""
    with psycopg.connect(url) as conn, conn.transaction(force_rollback=True):
        conn.execute(f"SET LOCAL ROLE {role}")
        for key, value in ctx.items():
            conn.execute("SELECT set_config(%s, %s, true)", (f"app.{key}", value))
        yield conn


def ids(conn: psycopg.Connection, table: str = "files", column: str = "id") -> list[str]:
    return sorted(str(r[0]) for r in conn.execute(f"SELECT {column} FROM app.{table}").fetchall())


@pytest.mark.parametrize("table", ["files", "file_parts", "file_deletions"])
def test_without_a_context_a_request_sees_nothing(seeded: str, table: str) -> None:
    superuser_query(
        seeded,
        "INSERT INTO app.file_deletions (file_id, object_key) VALUES (%s, %s)",
        (ALICES, f"files/user/{ALICE}/{ALICES}/{'0' * 32}"),
    )
    with as_role(seeded, "app_api") as conn:
        assert conn.execute(f"SELECT count(*) FROM app.{table}").fetchone() == (0,)
        assert conn.execute("DELETE FROM app.files").rowcount == 0


@pytest.mark.parametrize(
    ("context", "seen"),
    [
        ({"user_id": ALICE}, [ALICES]),
        ({"user_id": BOB}, []),
        ({"user_id": ALICE, "org_id": ACME}, [ACMES]),
        ({"user_id": BOB, "org_id": ACME}, [ACMES]),
        ({"user_id": BOB, "org_id": GLOBEX}, [GLOBEXS]),
        ({"user_id": ALICE, "org_id": GLOBEX}, []),  # setting the context is not membership
    ],
)
def test_a_request_reads_its_own_owners_files_and_text_only(
    seeded: str, context: dict[str, str], seen: list[str]
) -> None:
    """FILE-04: files and their parts, and no others deleted."""
    with as_role(seeded, "app_api", **context) as conn:
        assert ids(conn) == seen
        assert ids(conn, "file_parts", "file_id") == seen
        assert conn.execute("DELETE FROM app.files").rowcount == len(seen)


@pytest.mark.parametrize(
    "row",
    [
        # (org, owner, creator, status, owner segment of the key)
        (None, BOB, ALICE, "pending", f"user/{BOB}"),
        (None, ALICE, BOB, "pending", f"user/{ALICE}"),
        (None, ALICE, ALICE, "ready", f"user/{ALICE}"),
        (GLOBEX, None, ALICE, "pending", f"org/{GLOBEX}"),
    ],
    ids=["for another user", "created by another", "already ready", "in an organization of another"],
)
def test_a_request_registers_only_pending_files_of_its_own(seeded: str, row: tuple[Any, ...]) -> None:
    org_id, owner, creator, status, segment = row
    file_id = str(uuid4())
    prefix = "staging" if status == "pending" else "files"
    context = {"user_id": ALICE} if org_id is None else {"user_id": ALICE, "org_id": org_id}
    with pytest.raises(psycopg.errors.InsufficientPrivilege), as_role(seeded, "app_api", **context) as conn:
        conn.execute(_INSERT_FILE, (file_id, org_id, owner, creator, status, f"{prefix}/{segment}/{file_id}"))


@pytest.mark.parametrize(
    "key",
    [
        f"staging/user/{BOB}/{{id}}",
        f"staging/org/{ACME}/{{id}}",
        f"files/user/{ALICE}/{{id}}",  # a pending file is only ever under staging/
        f"staging/user/{ALICE}/{ALICES}",
    ],
)
def test_a_row_names_only_objects_of_its_own_owner(seeded: str, key: str) -> None:
    """FILE-04: a key leads with its owner and ends with the file."""
    file_id = str(uuid4())
    with pytest.raises(psycopg.errors.CheckViolation):
        superuser_query(seeded, _INSERT_FILE, (file_id, None, ALICE, ALICE, "pending", key.format(id=file_id)))


def test_a_request_changes_only_a_completion(seeded: str) -> None:
    """A request moves its own pending file to processing under its final key, and nothing else."""
    file_id = str(uuid4())
    superuser_query(seeded, _INSERT_FILE, (file_id, None, ALICE, ALICE, "pending", f"staging/user/{ALICE}/{file_id}"))
    complete = "UPDATE app.files SET status = 'processing', object_key = %s, completed_at = now() WHERE id = %s"
    final = f"files/user/{ALICE}/{file_id}/{'1' * 32}"
    with as_role(seeded, "app_api", user_id=ALICE) as conn:
        assert conn.execute(complete, (final, file_id)).rowcount == 1
    with as_role(seeded, "app_api", user_id=BOB) as conn:
        assert conn.execute(complete, (final, file_id)).rowcount == 0
    with as_role(seeded, "app_api", user_id=ALICE) as conn:
        assert conn.execute("UPDATE app.files SET status = 'pending' WHERE id = %s", (ALICES,)).rowcount == 0
    for change in ("name = 'x'", "size_bytes = 1", "sha256 = NULL", "org_id = NULL", "owner_user_id = NULL"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege), as_role(seeded, "app_api", user_id=ALICE) as conn:
            conn.execute(f"UPDATE app.files SET {change} WHERE id = %s", (file_id,))
    with pytest.raises(psycopg.errors.InsufficientPrivilege), as_role(seeded, "app_api", user_id=ALICE) as conn:
        conn.execute("UPDATE app.files SET status = 'ready', object_key = %s WHERE id = %s", (final, file_id))


@pytest.mark.parametrize(
    ("role", "statement"),
    [
        ("app_api", "INSERT INTO app.file_parts (file_id, position, label, text) VALUES (%(id)s, 2, 'x', 'x')"),
        ("app_api", "UPDATE app.file_parts SET text = 'x'"),
        ("app_api", "DELETE FROM app.file_parts"),
        ("app_api", "UPDATE app.file_deletions SET not_before = now()"),
        ("app_worker", "INSERT INTO app.files (id) VALUES (%(id)s)"),
        ("app_worker", "UPDATE app.files SET name = 'x'"),
        ("app_worker", "UPDATE app.files SET object_key = 'x'"),
        ("app_worker", "UPDATE app.files SET org_id = NULL"),
        ("app_worker", "INSERT INTO app.file_deletions (file_id, object_key) VALUES (%(id)s, 'x')"),
        ("app_worker", "UPDATE app.file_deletions SET object_key = 'x'"),
        ("app_file_queue", "SELECT * FROM app.file_deletions"),
        ("app_file_queue", "DELETE FROM app.file_deletions"),
        ("app_file_queue", "SELECT * FROM app.files"),
    ],
)
def test_no_role_holds_more_than_its_work_needs(seeded: str, role: str, statement: str) -> None:
    with pytest.raises(psycopg.errors.InsufficientPrivilege), as_role(seeded, role, user_id=ALICE) as conn:
        conn.execute(statement, {"id": ALICES})


def test_the_queue_role_cannot_log_in(db: str) -> None:
    assert superuser_query(
        db,
        "SELECT rolcanlogin, rolsuper, rolbypassrls, rolinherit FROM pg_roles WHERE rolname = 'app_file_queue'",
    ) == [(False, False, False, False)]


def test_a_part_takes_its_owner_from_its_file(seeded: str) -> None:
    """The trigger writes the owner that the policies check: a part cannot be filed under another one."""
    with as_role(seeded, "app_worker") as conn:
        conn.execute(
            "INSERT INTO app.file_parts (file_id, position, label, text, org_id) VALUES (%s, 2, 'x', 'x', %s)",
            (ALICES, GLOBEX),
        )
        row = conn.execute(
            "SELECT org_id, owner_user_id FROM app.file_parts WHERE file_id = %s AND position = 2", (ALICES,)
        ).fetchone()
        assert row is not None
        assert (row[0], str(row[1])) == (None, ALICE)


@pytest.mark.parametrize(
    ("context", "key"),
    [
        ({"user_id": ALICE}, f"files/user/{BOB}/{ALICES}/{'0' * 32}"),
        ({"user_id": ALICE}, f"files/org/{ACME}/{ACMES}/{'0' * 32}"),
        ({"user_id": ALICE, "org_id": ACME}, f"files/org/{GLOBEX}/{GLOBEXS}/{'0' * 32}"),
        ({"user_id": ALICE, "org_id": GLOBEX}, f"files/org/{GLOBEX}/{GLOBEXS}/{'0' * 32}"),
    ],
)
def test_a_request_queues_only_its_own_owners_objects(seeded: str, context: dict[str, str], key: str) -> None:
    """A request could otherwise have another owner's object deleted."""
    with pytest.raises(psycopg.errors.InsufficientPrivilege), as_role(seeded, "app_api", **context) as conn:
        conn.execute("INSERT INTO app.file_deletions (file_id, object_key) VALUES (%s, %s)", (uuid4(), key))


@pytest.mark.parametrize("role", ["app_api", "app_worker"])
def test_every_deleted_row_queues_its_object_whoever_deletes_it(seeded: str, role: str) -> None:
    """FILE-08: the request's role and the worker's, which may not write the queue."""
    context = {"user_id": ALICE} if role == "app_api" else {}
    with as_role(seeded, role, **context) as conn:
        assert conn.execute("DELETE FROM app.files WHERE id = %s", (ALICES,)).rowcount == 1
        conn.execute("RESET ROLE")
        queued = conn.execute("SELECT object_key, not_before <= now() FROM app.file_deletions").fetchall()
    assert queued == [(f"files/user/{ALICE}/{ALICES}/{'0' * 32}", True)]


def test_a_pending_file_deleted_while_its_address_is_live_is_queued_again_for_later(db: str) -> None:
    """FILE-08: the bytes may still arrive after the row is gone."""
    migrations.seed(db)
    live, expired = str(uuid4()), str(uuid4())
    superuser_query(db, _INSERT_FILE, (live, None, ALICE, ALICE, "pending", f"staging/user/{ALICE}/{live}"))
    superuser_query(db, _INSERT_FILE, (expired, None, ALICE, ALICE, "pending", f"staging/user/{ALICE}/{expired}"))
    superuser_query(db, "UPDATE app.files SET upload_expires_at = now() - interval '2 hours' WHERE id = %s", (expired,))
    superuser_query(db, "DELETE FROM app.files")
    rows = superuser_query(
        db, "SELECT file_id::text, not_before > now() + interval '1 hour' FROM app.file_deletions ORDER BY 1, 2"
    )
    assert sorted(rows) == sorted([(live, False), (live, True), (expired, False)])
