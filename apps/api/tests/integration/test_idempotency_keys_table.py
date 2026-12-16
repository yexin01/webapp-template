"""``app.idempotency_keys`` at the database level (API-05, DB-01, DB-06, DB-07, DB-11).

A stored response is what a client received, so it can hold personal data. As ``app_api``, a request reads, writes and
deletes only its own user's keys, in its own context, and an organization's keys only while the user is a member;
nobody updates a row. The worker reads two columns, what the prune needs, never a key or a body. The constraints keep
what the API accepts: a key of 1 to 255 visible ASCII characters, a SHA-256 fingerprint, a 2xx status, and a lifetime of
at most 24 hours. These run raw SQL as the roles, bypassing the application.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

import psycopg
import pytest
from psycopg import errors

from app.kernel.infrastructure.idempotency import PgIdempotencyKeys
from tests.conftest import superuser_query
from tests.database_roles import api_role, api_role_rolled_back
from tests.integration.test_rls import held
from tests.query_plans import sent_statements

pytestmark = pytest.mark.db

ALICE = "00000000-0000-4000-8000-00000000a11c"
BOB = "00000000-0000-4000-8000-0000000000b0"
ACME = "00000000-0000-4000-8000-0000000a0001"  # alice and bob are members
GLOBEX = "00000000-0000-4000-8000-0000000a0002"  # bob is a member; alice was one, and still has a key there
FINGERPRINT = "'\\x" + "ab" * 32 + "'::bytea"
COLUMNS = "user_id, org_id, method, route, idempotency_key, fingerprint, status, body, created_at, expires_at"


def key_row(user: str, org: str | None, key: str = "k", **values: str) -> str:
    """The VALUES of one key's row: valid, unless ``values`` replaces a column's (as SQL text)."""
    row = {
        "user_id": f"'{user}'",
        "org_id": f"'{org}'" if org else "NULL",
        "method": "'POST'",
        "route": "'/projects'",
        "idempotency_key": f"'{key}'",
        "fingerprint": FINGERPRINT,
        "status": "201",
        "body": "'{}'",
        "created_at": "now()",
        "expires_at": "now() + interval '24 hours'",
    }
    row.update(values)
    return f"({', '.join(row.values())})"


PARENTS = f"""
INSERT INTO app.users (id, clerk_user_id) VALUES ('{ALICE}', 'user_alice_keys'), ('{BOB}', 'user_bob_keys');
INSERT INTO app.organizations (id, clerk_org_id) VALUES ('{ACME}', 'org_acme_keys'), ('{GLOBEX}', 'org_globex_keys');
INSERT INTO app.organization_memberships (org_id, user_id, role)
VALUES ('{ACME}', '{ALICE}', 'member'), ('{ACME}', '{BOB}', 'member'), ('{GLOBEX}', '{BOB}', 'admin');
"""
# One key of each user in each context they have one in, named after it.
KEYS = f"""
INSERT INTO app.idempotency_keys ({COLUMNS}) VALUES
{key_row(ALICE, None, "alice")}, {key_row(ALICE, ACME, "alice-in-acme")}, {key_row(ALICE, GLOBEX, "alice-in-globex")},
{key_row(BOB, None, "bob")}, {key_row(BOB, ACME, "bob-in-acme")}, {key_row(BOB, GLOBEX, "bob-in-globex")};
"""


@pytest.fixture
def keyed(db: str) -> str:
    superuser_query(db, PARENTS + KEYS)
    return db


def keys(conn: psycopg.Connection[Any]) -> list[str]:
    return [key for (key,) in conn.execute("SELECT idempotency_key FROM app.idempotency_keys ORDER BY 1").fetchall()]


@contextmanager
def as_worker(url: str) -> Iterator[psycopg.Connection[Any]]:
    """The worker role, with everything rolled back."""
    with psycopg.connect(url) as conn, conn.transaction(force_rollback=True):
        conn.execute("SET LOCAL ROLE app_worker")
        yield conn


@pytest.mark.parametrize(
    ("context", "visible"),
    [
        pytest.param({}, [], id="no context"),
        pytest.param({"user_id": ALICE}, ["alice"], id="alice"),
        pytest.param({"user_id": ALICE, "org_id": ACME}, ["alice-in-acme"], id="alice in acme"),
        pytest.param({"user_id": ALICE, "org_id": GLOBEX}, [], id="alice in globex, where she is no member"),
        pytest.param({"user_id": BOB, "org_id": GLOBEX}, ["bob-in-globex"], id="bob in globex"),
        pytest.param({"org_id": ACME}, [], id="an organization without a user"),
    ],
)
def test_a_request_reads_only_its_users_keys_in_its_context(
    keyed: str, context: dict[str, str], visible: list[str]
) -> None:
    with api_role(keyed, **context) as conn:
        assert keys(conn) == visible


@pytest.mark.parametrize(
    ("context", "row"),
    [
        pytest.param({"user_id": ALICE}, key_row(BOB, None, "new"), id="for another user"),
        pytest.param(
            {"user_id": ALICE}, key_row(ALICE, ACME, "new"), id="for an organization, in the personal context"
        ),
        pytest.param(
            {"user_id": ALICE, "org_id": ACME}, key_row(ALICE, None, "new"), id="personal, in an organization"
        ),
        pytest.param({"user_id": ALICE, "org_id": ACME}, key_row(ALICE, GLOBEX, "new"), id="for another organization"),
        pytest.param({"user_id": ALICE, "org_id": GLOBEX}, key_row(ALICE, GLOBEX, "new"), id="where she is no member"),
        pytest.param({}, key_row(ALICE, None, "new"), id="without a context"),
    ],
)
def test_a_request_cannot_store_a_key_for_another_user_or_context(
    keyed: str, context: dict[str, str], row: str
) -> None:
    with pytest.raises(errors.InsufficientPrivilege), api_role_rolled_back(keyed, **context) as conn:
        conn.execute(f"INSERT INTO app.idempotency_keys ({COLUMNS}) VALUES {row}")


@pytest.mark.parametrize(
    ("context", "row"),
    [
        pytest.param({"user_id": ALICE}, key_row(ALICE, None, "new"), id="personal"),
        pytest.param({"user_id": ALICE, "org_id": ACME}, key_row(ALICE, ACME, "new"), id="in an organization"),
    ],
)
def test_a_request_stores_its_own_key(keyed: str, context: dict[str, str], row: str) -> None:
    with api_role_rolled_back(keyed, **context) as conn:
        assert conn.execute(f"INSERT INTO app.idempotency_keys ({COLUMNS}) VALUES {row}").rowcount == 1


def test_a_request_deletes_only_its_own_keys_in_its_context(keyed: str) -> None:
    # No WHERE and no RETURNING, so the SELECT policy cannot stand in for the DELETE policy.
    with api_role_rolled_back(keyed, user_id=ALICE) as conn:
        assert conn.execute("DELETE FROM app.idempotency_keys").rowcount == 1
        assert keys(conn) == []  # the one deleted was her personal key, not one of her organizations'
    with api_role_rolled_back(keyed, user_id=ALICE, org_id=ACME) as conn:
        assert conn.execute("DELETE FROM app.idempotency_keys").rowcount == 1
        assert keys(conn) == []
    with api_role_rolled_back(keyed, user_id=ALICE, org_id=GLOBEX) as conn:
        assert conn.execute("DELETE FROM app.idempotency_keys").rowcount == 0  # no longer a member


def test_the_request_role_never_updates_a_stored_response(keyed: str) -> None:
    assert held(keyed, "app_api", "idempotency_keys") == {"SELECT", "INSERT", "DELETE"}
    with pytest.raises(errors.InsufficientPrivilege), api_role_rolled_back(keyed, user_id=ALICE) as conn:
        conn.execute("UPDATE app.idempotency_keys SET body = '{}'")


def test_the_worker_reads_only_what_the_prune_needs(keyed: str) -> None:
    assert held(keyed, "app_worker", "idempotency_keys") == {"SELECT", "DELETE"}
    readable = superuser_query(
        keyed,
        """
        SELECT a.attname::text FROM pg_attribute a
        WHERE a.attrelid = 'app.idempotency_keys'::regclass AND a.attnum > 0 AND NOT a.attisdropped
          AND has_column_privilege('app_worker', a.attrelid, a.attnum, 'SELECT')
        ORDER BY 1
        """,
    )
    assert readable == [("expires_at",), ("id",)]
    with as_worker(keyed) as conn:
        assert conn.execute("SELECT count(*) FROM app.idempotency_keys WHERE expires_at > now()").fetchone() == (6,)
        assert conn.execute("DELETE FROM app.idempotency_keys WHERE expires_at > now()").rowcount == 6
    for column in ("idempotency_key", "body", "user_id", "org_id"):
        with pytest.raises(errors.InsufficientPrivilege), as_worker(keyed) as conn:
            conn.execute(f"SELECT {column} FROM app.idempotency_keys")


def plan_nodes(plan: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """Every node of an executed plan, root first."""
    yield plan
    for child in plan.get("Plans", []):
        yield from plan_nodes(child)


def test_a_prune_batch_finds_the_oldest_expired_keys_through_the_expiry_index(db: str) -> None:
    """prune-expired deletes a batch at a time, the oldest expired keys first. idempotency_keys_expires_idx hands them
    over in order and stops at the first live key, so finding a batch reads only what it deletes, with no sort, however
    many live keys the table holds. One key in 40 has expired, spread over the table as churn leaves them."""
    superuser_query(db, PARENTS)
    superuser_query(
        db,
        f"""
        INSERT INTO app.idempotency_keys ({COLUMNS})
        SELECT '{ALICE}', NULL, 'POST', '/projects', 'key-' || g, {FINGERPRINT}, 201, '{{}}',
               now() - make_interval(hours => CASE WHEN mod(g, 40) = 0 THEN 48 ELSE 0 END),
               now() + make_interval(hours => CASE WHEN mod(g, 40) = 0 THEN -24 ELSE 24 END)
        FROM generate_series(1, 20000) AS g
        """,
    )
    superuser_query(db, "ANALYZE app.idempotency_keys")
    [(query, params)] = sent_statements(lambda conn: PgIdempotencyKeys(conn).prune(datetime.now(UTC), 1_000))
    with as_worker(db) as conn:  # the job's role; the deletes are rolled back
        [(explained,)] = conn.execute("EXPLAIN (ANALYZE, FORMAT JSON) " + query, params).fetchall()
    nodes = list(plan_nodes(explained[0]["Plan"]))
    shape = [(node["Node Type"], node.get("Index Name")) for node in nodes]
    [limit] = [node for node in nodes if node["Node Type"] == "Limit"]
    [scan] = limit["Plans"]
    assert (scan["Node Type"], scan.get("Index Name")) == ("Index Scan", "idempotency_keys_expires_idx"), shape
    assert (scan["Actual Rows"], scan.get("Rows Removed by Filter", 0)) == (500, 0), shape
    assert "Sort" not in [node_type for node_type, _ in shape], shape


def test_a_users_keys_go_with_the_user_and_an_organizations_with_it(keyed: str) -> None:
    superuser_query(keyed, f"DELETE FROM app.organization_memberships WHERE org_id = '{GLOBEX}' OR user_id = '{ALICE}'")
    superuser_query(keyed, f"DELETE FROM app.organizations WHERE id = '{GLOBEX}'")
    superuser_query(keyed, f"DELETE FROM app.users WHERE id = '{ALICE}'")
    assert superuser_query(keyed, "SELECT idempotency_key FROM app.idempotency_keys ORDER BY 1") == [
        ("bob",),
        ("bob-in-acme",),
    ]


# -- Constraints (DB-01): each case inserts one row as the administrator, in a transaction that is rolled back ---------


def violation(url: str, row: str, error: type[psycopg.Error], *, before: str = "") -> psycopg.errors.Diagnostic:
    with psycopg.connect(url) as conn, conn.transaction(force_rollback=True):
        conn.execute(PARENTS + before)  # type: ignore[call-overload]
        with pytest.raises(error) as raised:
            conn.execute(f"INSERT INTO app.idempotency_keys ({COLUMNS}) VALUES {row}")  # type: ignore[call-overload]
    return raised.value.diag


def test_a_valid_row_is_accepted(database_url: str) -> None:
    """So each refusal below comes from the one value it changes."""
    with psycopg.connect(database_url) as conn, conn.transaction(force_rollback=True):
        conn.execute(PARENTS)  # type: ignore[call-overload]
        longest = "!" + "~" * 254
        conn.execute(f"INSERT INTO app.idempotency_keys ({COLUMNS}) VALUES {key_row(ALICE, None, longest)}")  # type: ignore[call-overload]


@pytest.mark.parametrize(
    ("values", "constraint"),
    [
        pytest.param({"method": "'GET'"}, "idempotency_keys_method_check", id="a read"),
        pytest.param({"route": "''"}, "idempotency_keys_route_check", id="an empty route"),
        pytest.param({"route": "repeat('r', 256)"}, "idempotency_keys_route_check", id="a long route"),
        pytest.param({"idempotency_key": "''"}, "idempotency_keys_idempotency_key_check", id="an empty key"),
        pytest.param(
            {"idempotency_key": "repeat('k', 256)"}, "idempotency_keys_idempotency_key_check", id="a long key"
        ),
        pytest.param({"idempotency_key": "'two words'"}, "idempotency_keys_idempotency_key_check", id="a space"),
        pytest.param({"idempotency_key": "E'tab\\there'"}, "idempotency_keys_idempotency_key_check", id="a tab"),
        pytest.param({"idempotency_key": "'clé'"}, "idempotency_keys_idempotency_key_check", id="not ASCII"),
        pytest.param({"fingerprint": "'\\x00'::bytea"}, "idempotency_keys_fingerprint_check", id="a short fingerprint"),
        pytest.param({"status": "500"}, "idempotency_keys_status_check", id="a failure"),
        pytest.param({"status": "199"}, "idempotency_keys_status_check", id="an informational status"),
        pytest.param(
            {"expires_at": "now() + interval '24 hours 1 second'"}, "idempotency_keys_lifetime", id="over 24 hours"
        ),
        pytest.param({"expires_at": "now()"}, "idempotency_keys_lifetime", id="expired when stored"),
    ],
)
def test_a_check_constraint_refuses_the_row(database_url: str, values: dict[str, str], constraint: str) -> None:
    assert violation(database_url, key_row(ALICE, None, **values), errors.CheckViolation).constraint_name == constraint


@pytest.mark.parametrize(
    "org", [pytest.param(None, id="in the personal context"), pytest.param(ACME, id="in an organization")]
)
def test_a_key_is_stored_once_per_user_context_method_and_route(database_url: str, org: str | None) -> None:
    first = f"INSERT INTO app.idempotency_keys ({COLUMNS}) VALUES {key_row(ALICE, org)};"
    diag = violation(database_url, key_row(ALICE, org), errors.UniqueViolation, before=first)
    assert diag.constraint_name == "idempotency_keys_one_per_key"


@pytest.mark.parametrize(
    ("row", "constraint"),
    [
        pytest.param(key_row("00000000-0000-4000-8000-0000000fffff", None), "idempotency_keys_user_id_fkey", id="user"),
        pytest.param(
            key_row(ALICE, "00000000-0000-4000-8000-0000000fffff"), "idempotency_keys_org_id_fkey", id="organization"
        ),
    ],
)
def test_a_key_belongs_to_a_user_and_organization_that_exist(database_url: str, row: str, constraint: str) -> None:
    assert violation(database_url, row, errors.ForeignKeyViolation).constraint_name == constraint


@pytest.mark.parametrize(
    "column",
    ["user_id", "method", "route", "idempotency_key", "fingerprint", "status", "body", "created_at", "expires_at"],
)
def test_a_required_column_refuses_null(database_url: str, column: str) -> None:
    diag = violation(database_url, key_row(ALICE, None, **{column: "NULL"}), errors.NotNullViolation)
    assert (diag.table_name, diag.column_name) == ("idempotency_keys", column)
