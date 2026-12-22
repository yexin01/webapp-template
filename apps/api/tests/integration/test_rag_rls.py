"""The database's own rules for the knowledge base (RAG-01, DB-06, T-32), proven with raw SQL as the runtime roles:
isolation between users and organizations, what a request and system work may change, and a passage's owner."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from urllib.parse import urlparse, urlunparse
from uuid import uuid4

import psycopg
import pytest

from app.kernel.infrastructure import migrations
from app.modules.llm.domain import EMBEDDING_DIMENSIONS
from tests.conftest import superuser_query

pytestmark = pytest.mark.db

ALICE = "00000000-0000-4000-8000-00000000a11c"
BOB = "00000000-0000-4000-8000-0000000000b0"
ACME = "00000000-0000-4000-8000-0000000a0001"  # alice admin, bob member
GLOBEX = "00000000-0000-4000-8000-0000000a0002"  # bob admin only

ALICES = "00000000-0000-4000-8000-00000000d001"  # alice's own
ACMES = "00000000-0000-4000-8000-00000000d002"  # in acme, added by alice
GLOBEXS = "00000000-0000-4000-8000-00000000d003"  # in globex, added by bob

_DOCUMENT = """
    INSERT INTO app.rag_documents (id, org_id, owner_user_id, created_by, requested_by, source, title, status, code,
                                   embedding_model, chunk_count, embedded_count)
    VALUES (%s, %s, %s, %s, %s, 'text', 'Document', %s, %s, 'mock/mock-embedding', 1, 1)
"""
_VECTOR = "[1" + ",0" * (EMBEDDING_DIMENSIONS - 1) + "]"


@pytest.fixture(name="seeded")
def seeded_fixture(db: str) -> str:
    """One ready document of each owner, each with one passage and its vector."""
    migrations.seed(db)
    for document_id, org_id, owner, creator in (
        (ALICES, None, ALICE, ALICE),
        (ACMES, ACME, None, ALICE),
        (GLOBEXS, GLOBEX, None, BOB),
    ):
        superuser_query(db, _DOCUMENT, (document_id, org_id, owner, creator, creator, "ready", None))
        superuser_query(
            db,
            "INSERT INTO app.rag_chunks (document_id, position, label, text, overlap, embedding) "
            "VALUES (%s, 1, '', %s, 0, %s::vector)",
            (document_id, f"text of {document_id}", _VECTOR),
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


def ids(conn: psycopg.Connection, table: str, column: str) -> list[str]:
    return sorted(str(r[0]) for r in conn.execute(f"SELECT {column} FROM app.{table}").fetchall())


@pytest.mark.parametrize(
    ("context", "seen"),
    [
        ({}, []),
        ({"user_id": ALICE}, [ALICES]),
        ({"user_id": BOB}, []),
        ({"user_id": ALICE, "org_id": ACME}, [ACMES]),
        ({"user_id": BOB, "org_id": ACME}, [ACMES]),
        ({"user_id": BOB, "org_id": GLOBEX}, [GLOBEXS]),
        ({"user_id": ALICE, "org_id": GLOBEX}, []),  # setting the context is not membership
    ],
)
def test_a_request_reads_its_own_owners_documents_and_passages_only(
    seeded: str, context: dict[str, str], seen: list[str]
) -> None:
    with as_role(seeded, "app_api", **context) as conn:
        assert ids(conn, "rag_documents", "id") == seen
        assert ids(conn, "rag_chunks", "document_id") == seen
        assert conn.execute("DELETE FROM app.rag_documents").rowcount == len(seen)
        assert ids(conn, "rag_chunks", "document_id") == []  # the passages go with their document


def test_every_passage_carries_its_documents_owner(seeded: str) -> None:
    rows = superuser_query(seeded, "SELECT document_id, org_id, owner_user_id FROM app.rag_chunks ORDER BY 1")
    assert [tuple(map(str, row)) for row in rows] == [
        (ALICES, "None", ALICE),
        (ACMES, ACME, "None"),
        (GLOBEXS, GLOBEX, "None"),
    ]
    # Whatever an insert says: the trigger takes the document's.
    with as_role(seeded, "app_worker") as conn:
        conn.execute(
            "INSERT INTO app.rag_chunks (document_id, position, label, text, overlap, org_id, owner_user_id) "
            "VALUES (%s, 2, '', 'x', 0, %s, %s)",
            (ALICES, GLOBEX, BOB),
        )
        row = conn.execute(
            "SELECT org_id, owner_user_id FROM app.rag_chunks WHERE document_id = %s AND position = 2", (ALICES,)
        ).fetchone()
        assert row is not None
        assert (row[0], str(row[1])) == (None, ALICE)


_NEW = """
    INSERT INTO app.rag_documents (id, org_id, owner_user_id, created_by, requested_by, source, title, status,
                                   chunk_count)
    VALUES (%s, %s, %s, %s, %s, 'text', 'x', %s, %s)
"""


@pytest.mark.parametrize(
    "row",
    [
        (None, BOB, ALICE, ALICE, "processing", None),
        (None, ALICE, BOB, ALICE, "processing", None),
        (None, ALICE, ALICE, BOB, "processing", None),
        (None, ALICE, ALICE, ALICE, "ready", None),
        (None, ALICE, ALICE, ALICE, "processing", 3),
        (GLOBEX, None, ALICE, ALICE, "processing", None),
    ],
    ids=["for another", "created by another", "asked by another", "already ready", "already cut", "elsewhere"],
)
def test_a_request_adds_only_a_new_document_of_its_own(seeded: str, row: tuple[Any, ...]) -> None:
    org_id, owner, creator, requester, status, chunk_count = row
    context = {"user_id": ALICE} if org_id is None else {"user_id": ALICE, "org_id": org_id}
    with pytest.raises(psycopg.errors.InsufficientPrivilege), as_role(seeded, "app_api", **context) as conn:
        conn.execute(_NEW, (str(uuid4()), org_id, owner, creator, requester, status, chunk_count))


def test_a_document_is_not_made_of_another_tenants_file(seeded: str) -> None:
    file_id = str(uuid4())
    superuser_query(
        seeded,
        "INSERT INTO app.files (id, owner_user_id, created_by, name, media_type, size_bytes, status, object_key, "
        "upload_expires_at) VALUES (%s, %s, %s, 'f.txt', 'text/plain', 1, 'ready', %s, now())",
        (file_id, BOB, BOB, f"files/user/{BOB}/{file_id}/{'0' * 32}"),
    )
    insert = (
        "INSERT INTO app.rag_documents (owner_user_id, created_by, requested_by, source, file_id, title, status) "
        "VALUES (%s, %s, %s, 'file', %s, 'x', 'processing')"
    )
    with pytest.raises(psycopg.errors.InsufficientPrivilege), as_role(seeded, "app_api", user_id=ALICE) as conn:
        conn.execute(insert, (ALICE, ALICE, ALICE, file_id))
    with as_role(seeded, "app_api", user_id=BOB) as conn:
        assert conn.execute(insert, (BOB, BOB, BOB, file_id)).rowcount == 1


def test_a_request_changes_only_a_failed_document_to_be_tried_again(seeded: str) -> None:
    retry = (
        "UPDATE app.rag_documents SET status = 'processing', code = NULL, requested_by = %s, step = step + 1 "
        "WHERE id = %s"
    )
    with as_role(seeded, "app_api", user_id=ALICE) as conn:
        assert conn.execute(retry, (ALICE, ALICES)).rowcount == 0  # it is ready
        with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
            conn.execute("UPDATE app.rag_documents SET title = 'mine' WHERE id = %s", (ALICES,))
        with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
            conn.execute("UPDATE app.rag_chunks SET embedding = NULL")
        with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
            conn.execute(
                "INSERT INTO app.rag_chunks (document_id, position, label, text, overlap) VALUES (%s, 2, '', 'x', 0)",
                (ALICES,),
            )
    superuser_query(
        seeded, "UPDATE app.rag_documents SET status = 'failed', code = 'embedding_failed' WHERE id = %s", (ALICES,)
    )
    with as_role(seeded, "app_api", user_id=BOB) as conn:
        assert conn.execute(retry, (BOB, ALICES)).rowcount == 0  # not theirs
    with as_role(seeded, "app_api", user_id=ALICE) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
            conn.execute(retry, (BOB, ALICES))  # the cost would be another's
        with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
            conn.execute("UPDATE app.rag_documents SET status = 'ready', code = NULL WHERE id = %s", (ALICES,))
        assert conn.execute(retry, (ALICE, ALICES)).rowcount == 1


def test_system_work_changes_what_ingestion_writes_and_nothing_of_whose_it_is(seeded: str) -> None:
    with as_role(seeded, "app_worker") as conn:
        assert (
            conn.execute(
                "UPDATE app.rag_documents SET status = 'processing', step = 3, embedded_count = 0 WHERE id = %s",
                (ALICES,),
            ).rowcount
            == 1
        )
        for statement in (
            "UPDATE app.rag_documents SET owner_user_id = NULL, org_id = %s",
            "UPDATE app.rag_documents SET title = 'x' WHERE id = %s",
            "UPDATE app.rag_documents SET file_id = %s",
            "DELETE FROM app.rag_documents WHERE id = %s",
            "UPDATE app.rag_chunks SET text = 'x' WHERE document_id = %s",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
                conn.execute(statement, (ACME,))
        with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
            conn.execute(
                "INSERT INTO app.rag_documents (owner_user_id, source, title, status) "
                "VALUES (%s, 'text', 'x', 'processing')",
                (ALICE,),
            )


@pytest.mark.parametrize(("event_type", "allowed"), [("rag.document_added", True), ("rag.passages_stored", False)])
def test_a_request_records_only_that_a_document_was_added(seeded: str, event_type: str, allowed: bool) -> None:
    insert = (
        "INSERT INTO app.outbox (id, event_type, payload, occurred_at, available_at) "
        "VALUES (gen_random_uuid(), %s, '{}'::jsonb, now(), now())"
    )
    with as_role(seeded, "app_api", user_id=ALICE) as conn:
        if allowed:
            assert conn.execute(insert, (event_type,)).rowcount == 1
        else:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(insert, (event_type,))


@pytest.mark.parametrize(
    ("columns", "values"),
    [
        ("status, code", ("failed", None)),  # a failed document says why
        ("status, code", ("ready", "no_text")),  # a ready one has nothing to say
        ("status, code", ("waiting", "no_text")),
    ],
)
def test_a_documents_reason_goes_with_its_status(seeded: str, columns: str, values: tuple[str, str | None]) -> None:
    with pytest.raises(psycopg.errors.CheckViolation):
        superuser_query(seeded, f"UPDATE app.rag_documents SET ({columns}) = (%s, %s) WHERE id = %s", (*values, ALICES))


@pytest.fixture(name="misplaced")
def misplaced_fixture(db: str) -> Iterator[str]:
    """An empty database where the extension vector is installed already, in a schema the knowledge base cannot use."""
    name = f"app_rag_vector_{uuid4().hex[:10]}"
    superuser_query(db, f'CREATE DATABASE "{name}"')
    url = urlunparse(urlparse(db)._replace(path=f"/{name}"))
    superuser_query(url, "CREATE SCHEMA elsewhere")
    superuser_query(url, "CREATE EXTENSION vector WITH SCHEMA elsewhere")
    yield url
    superuser_query(db, f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def test_vector_in_another_schema_stops_the_migration_with_what_to_do(misplaced: str) -> None:
    with pytest.raises(psycopg.errors.RaiseException) as raised:
        migrations.migrate(misplaced)

    message = str(raised.value)
    assert 'installed in the schema "elsewhere"' in message
    assert "ALTER EXTENSION vector SET SCHEMA public" in message
    # Nothing of the knowledge base was made: the migration is one transaction.
    assert superuser_query(misplaced, "SELECT to_regclass('app.rag_documents')") == [(None,)]
