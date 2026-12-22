"""The database's own rules for outgoing webhooks (HOOK-01, T-34, DB-06, DB-07), proven with raw SQL as the runtime
roles: isolation between users and organizations, and what a request and system work may change."""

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

ALICES = "00000000-0000-4000-8000-00000000e001"  # alice's personal endpoint
ACMES = "00000000-0000-4000-8000-00000000e002"  # acme's
GLOBEXS = "00000000-0000-4000-8000-00000000e003"  # globex's
OWNERS = {ALICES: (None, ALICE), ACMES: (ACME, None), GLOBEXS: (GLOBEX, None)}

_ENDPOINT = """
    INSERT INTO app.webhook_endpoints (id, org_id, owner_user_id, created_by, url, events)
    VALUES (%s, %s, %s, %s, 'https://example.com/hooks', ARRAY['project.created'])
"""
_DELIVERY = """
    INSERT INTO app.webhook_deliveries (endpoint_id, event_name, source_event_id, body)
    VALUES (%s, 'endpoint.test', gen_random_uuid(), '{}')
"""


@pytest.fixture(name="seeded")
def seeded_fixture(db: str) -> str:
    """One endpoint of each owner, each with one delivery."""
    migrations.seed(db)
    with psycopg.connect(db, autocommit=True) as conn:
        for endpoint_id, (org_id, owner) in OWNERS.items():
            conn.execute(_ENDPOINT, (endpoint_id, org_id, owner, owner or ALICE))
            conn.execute(_DELIVERY, (endpoint_id,))
    return db


@contextmanager
def as_role(url: str, role: str, **ctx: str) -> Iterator[psycopg.Connection]:
    """A transaction as ``role`` with the given context, rolled back at the end."""
    with psycopg.connect(url) as conn, conn.transaction(force_rollback=True):
        conn.execute(f"SET LOCAL ROLE {role}")
        for key, value in ctx.items():
            conn.execute("SELECT set_config(%s, %s, true)", (f"app.{key}", value))
        yield conn


def endpoints_seen(conn: psycopg.Connection) -> list[str]:
    return sorted(str(r[0]) for r in conn.execute("SELECT id FROM app.webhook_endpoints").fetchall())


def deliveries_seen(conn: psycopg.Connection) -> list[str]:
    return sorted(str(r[0]) for r in conn.execute("SELECT endpoint_id FROM app.webhook_deliveries").fetchall())


@pytest.mark.parametrize("table", ["webhook_endpoints", "webhook_deliveries"])
def test_without_a_context_a_request_sees_nothing(seeded: str, table: str) -> None:
    with as_role(seeded, "app_api") as conn:
        assert conn.execute(f"SELECT count(*) FROM app.{table}").fetchone() == (0,)
        assert conn.execute("DELETE FROM app.webhook_endpoints").rowcount == 0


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
def test_a_request_reaches_its_own_owners_endpoints_and_deliveries_only(
    seeded: str, context: dict[str, str], seen: list[str]
) -> None:
    with as_role(seeded, "app_api", **context) as conn:
        assert endpoints_seen(conn) == seen
        assert deliveries_seen(conn) == seen
        resent = conn.execute("UPDATE app.webhook_deliveries SET status = 'pending', redeliveries = 1")
        assert resent.rowcount == len(seen)
        assert conn.execute("UPDATE app.webhook_endpoints SET secret_version = 2").rowcount == len(seen)
        assert conn.execute("DELETE FROM app.webhook_endpoints").rowcount == len(seen)


@pytest.mark.parametrize(
    "row",
    [
        # (org, owner, creator), from alice's context
        (None, BOB, ALICE),
        (None, ALICE, BOB),
        (GLOBEX, None, ALICE),
    ],
    ids=["for another user", "created by another", "in an organization of another"],
)
def test_a_request_registers_only_endpoints_of_its_own(seeded: str, row: tuple[Any, ...]) -> None:
    org_id, owner, creator = row
    context = {"user_id": ALICE} if org_id is None else {"user_id": ALICE, "org_id": org_id}
    with pytest.raises(psycopg.errors.InsufficientPrivilege), as_role(seeded, "app_api", **context) as conn:
        conn.execute(_ENDPOINT, (str(uuid4()), org_id, owner, creator))


@pytest.mark.parametrize(
    ("context", "endpoint"),
    [({"user_id": ALICE}, ACMES), ({"user_id": ALICE}, GLOBEXS), ({"user_id": BOB, "org_id": GLOBEX}, ACMES)],
)
def test_a_request_cannot_file_a_delivery_under_another_owners_endpoint(
    seeded: str, context: dict[str, str], endpoint: str
) -> None:
    """The trigger reads the endpoint as the role that inserts, which sees none but its own."""
    with pytest.raises(psycopg.errors.NoDataFound), as_role(seeded, "app_api", **context) as conn:
        conn.execute(_DELIVERY, (endpoint,))


def test_a_delivery_takes_its_owner_from_its_endpoint(seeded: str) -> None:
    with as_role(seeded, "app_worker") as conn:
        conn.execute(
            "INSERT INTO app.webhook_deliveries (endpoint_id, org_id, event_name, source_event_id, body) "
            "VALUES (%s, %s, 'project.created', gen_random_uuid(), '{}')",
            (ALICES, GLOBEX),
        )
        rows = conn.execute(
            "SELECT DISTINCT org_id::text, owner_user_id::text FROM app.webhook_deliveries WHERE endpoint_id = %s",
            (ALICES,),
        ).fetchall()
        assert rows == [(None, ALICE)]


def test_one_outbox_event_makes_one_delivery_of_a_name_for_an_endpoint(seeded: str) -> None:
    insert = (
        "INSERT INTO app.webhook_deliveries (endpoint_id, event_name, source_event_id, body) "
        "VALUES (%s, 'project.created', %s, '{}') ON CONFLICT DO NOTHING RETURNING id"
    )
    source = uuid4()
    with as_role(seeded, "app_worker") as conn:
        assert conn.execute(insert, (ALICES, source)).rowcount == 1
        assert conn.execute(insert, (ALICES, source)).rowcount == 0
        assert conn.execute(insert, (ACMES, source)).rowcount == 1


@pytest.mark.parametrize(
    ("role", "statement"),
    [
        ("app_api", "UPDATE app.webhook_endpoints SET org_id = NULL"),
        ("app_api", "UPDATE app.webhook_endpoints SET owner_user_id = NULL"),
        ("app_api", "UPDATE app.webhook_endpoints SET created_by = NULL"),
        ("app_api", "DELETE FROM app.webhook_deliveries"),
        ("app_api", "UPDATE app.webhook_deliveries SET body = 'x'"),
        ("app_api", "UPDATE app.webhook_deliveries SET endpoint_id = endpoint_id"),
        ("app_api", "UPDATE app.webhook_deliveries SET attempts = 0"),
        ("app_worker", "INSERT INTO app.webhook_endpoints (url) VALUES ('https://example.com/')"),
        ("app_worker", "UPDATE app.webhook_endpoints SET url = 'https://example.com/'"),
        ("app_worker", "UPDATE app.webhook_endpoints SET events = ARRAY['x']"),
        ("app_worker", "UPDATE app.webhook_endpoints SET org_id = NULL"),
        ("app_worker", "UPDATE app.webhook_endpoints SET secret_version = 2"),
        ("app_worker", "UPDATE app.webhook_endpoints SET revision = 2"),
        ("app_worker", "UPDATE app.webhook_deliveries SET body = 'x'"),
        ("app_worker", "UPDATE app.webhook_deliveries SET endpoint_id = endpoint_id"),
    ],
)
def test_no_role_holds_more_than_its_work_needs(seeded: str, role: str, statement: str) -> None:
    with pytest.raises(psycopg.errors.InsufficientPrivilege), as_role(seeded, role, user_id=ALICE) as conn:
        conn.execute(statement)


def test_a_request_can_add_a_delivery_only_as_a_fresh_one(seeded: str) -> None:
    with pytest.raises(psycopg.errors.InsufficientPrivilege), as_role(seeded, "app_api", user_id=ALICE) as conn:
        conn.execute(
            "INSERT INTO app.webhook_deliveries (endpoint_id, event_name, source_event_id, body, status) "
            "VALUES (%s, 'endpoint.test', gen_random_uuid(), '{}', 'delivered')",
            (ALICES,),
        )


def test_a_request_cannot_mark_a_delivery_delivered(seeded: str) -> None:
    with pytest.raises(psycopg.errors.InsufficientPrivilege), as_role(seeded, "app_api", user_id=ALICE) as conn:
        conn.execute("UPDATE app.webhook_deliveries SET status = 'delivered'")


@pytest.mark.parametrize(
    "columns",
    [
        "disabled_reason = 'gone'",
        "disabled_at = now()",
        "consecutive_failures = 1",
        "failing_since = now()",
        "url = 'http://example.com/'",
        "url = 'https://example.com/' || repeat('a', 2048)",
        "events = '{}'",
    ],
)
def test_the_database_refuses_a_row_that_contradicts_itself(seeded: str, columns: str) -> None:
    with pytest.raises(psycopg.errors.CheckViolation):
        superuser_query(seeded, f"UPDATE app.webhook_endpoints SET {columns} WHERE id = %s", (ALICES,))


def test_an_endpoint_takes_its_deliveries_with_it_and_an_owner_their_endpoints(seeded: str) -> None:
    """An organization of its own: the seeded ones hold projects, which refuse their deletion."""
    initech, endpoint = str(uuid4()), str(uuid4())
    superuser_query(seeded, "INSERT INTO app.organizations (id, clerk_org_id) VALUES (%s, 'org_initech')", (initech,))
    superuser_query(seeded, _ENDPOINT, (endpoint, initech, None, ALICE))
    superuser_query(seeded, _DELIVERY, (endpoint,))

    superuser_query(seeded, "DELETE FROM app.webhook_endpoints WHERE id = %s", (ACMES,))
    superuser_query(seeded, "DELETE FROM app.organizations WHERE id = %s", (initech,))

    left = sorted([(ALICES,), (GLOBEXS,)])
    assert superuser_query(seeded, "SELECT DISTINCT endpoint_id::text FROM app.webhook_deliveries ORDER BY 1") == left
    assert superuser_query(seeded, "SELECT id::text FROM app.webhook_endpoints ORDER BY 1") == left
