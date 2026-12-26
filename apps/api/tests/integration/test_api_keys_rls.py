"""Who may do what with app.api_keys and app.find_api_key (KEY-03, KEY-04, T-35, T-36): each runtime role against
the database itself, whatever the application's code does."""

from __future__ import annotations

import hashlib
from collections.abc import Iterator

import psycopg
import pytest

from app.kernel.infrastructure import migrations
from tests.conftest import superuser_query
from tests.integration.test_rls import as_role, as_role_rolled_back
from tests.integration.test_runtime_roles import UNSAFE_ATTRIBUTES, scratch_role

pytestmark = pytest.mark.db

MIGRATION = migrations.repository_file("supabase", "migrations", "20261226000100_api_keys.sql")
FIND = "app.find_api_key(bytea)"
OWNER = "app_api_key_lookup"
ALICE = "00000000-0000-4000-8000-00000000a11c"  # admin of Acme
BOB = "00000000-0000-4000-8000-0000000000b0"  # member of Acme, admin of Globex
ACME = "00000000-0000-4000-8000-0000000a0001"
GLOBEX = "00000000-0000-4000-8000-0000000a0002"
# name: (user, organization or None)
KEYS = {
    "alice-personal": (ALICE, None),
    "alice-acme": (ALICE, ACME),
    "bob-personal": (BOB, None),
    "bob-acme": (BOB, ACME),
    "bob-globex": (BOB, GLOBEX),
}


def digest(name: str) -> bytes:
    return hashlib.sha256(name.encode()).digest()


@pytest.fixture(name="seeded")
def seeded_fixture(db: str) -> str:
    migrations.seed(db)
    for name, (user, org) in KEYS.items():
        superuser_query(
            db,
            "INSERT INTO app.api_keys (user_id, org_id, name, scopes, key_digest, key_start, key_last_four, expires_at) "
            "VALUES (%s, %s, %s, ARRAY['project:read'], %s, 'uak_abcd', 'wxyz', now() + interval '1 day')",
            (user, org, name, digest(name)),
        )
    return db


def visible(url: str, user: str, org: str | None = None) -> set[str]:
    ctx = {"user_id": user, **({"org_id": org} if org else {})}
    with as_role(url, "app_api", **ctx) as conn:
        return {name for (name,) in conn.execute("SELECT name FROM app.api_keys").fetchall()}


def test_a_request_sees_its_own_keys_and_an_administrator_the_organizations(seeded: str) -> None:
    assert visible(seeded, ALICE) == {"alice-personal"}
    assert visible(seeded, BOB) == {"bob-personal"}
    assert visible(seeded, ALICE, ACME) == {"alice-acme", "bob-acme"}
    assert visible(seeded, BOB, ACME) == {"bob-acme"}
    assert visible(seeded, BOB, GLOBEX) == {"bob-globex"}
    assert visible(seeded, ALICE, GLOBEX) == set()  # not a member
    with as_role(seeded, "app_api") as conn:  # no context at all
        assert conn.execute("SELECT count(*) FROM app.api_keys").fetchone() == (0,)


def insert(conn: psycopg.Connection, user: str, org: str | None) -> None:
    conn.execute(
        "INSERT INTO app.api_keys (user_id, org_id, name, scopes, key_digest, key_start, key_last_four, created_at, "
        "expires_at) VALUES (%s, %s, 'x', ARRAY['project:read'], %s, 'uak_abcd', 'wxyz', now(), now() + interval '1 day')",
        (user, org, digest(f"{user}{org}")),
    )


@pytest.mark.parametrize(
    ("context", "row"),
    [
        ((ALICE, None), (BOB, None)),  # for somebody else
        ((ALICE, None), (ALICE, ACME)),  # an organization's key from the personal context
        ((ALICE, ACME), (ALICE, None)),  # and the reverse
        ((ALICE, ACME), (BOB, ACME)),  # an administrator makes no key in a member's name
        ((ALICE, GLOBEX), (ALICE, GLOBEX)),  # not a member there
    ],
    ids=["another-user", "org-from-personal", "personal-from-org", "admin-for-member", "not-a-member"],
)
def test_a_request_makes_keys_only_for_its_user_and_context(
    seeded: str, context: tuple[str, str | None], row: tuple[str, str | None]
) -> None:
    user, org = context
    ctx = {"user_id": user, **({"org_id": org} if org else {})}
    with (
        pytest.raises(psycopg.errors.InsufficientPrivilege, match="row-level security"),
        as_role_rolled_back(seeded, "app_api", **ctx) as conn,
    ):
        insert(conn, *row)


@pytest.mark.parametrize(
    ("user", "org"), [(ALICE, None), (ALICE, ACME), (BOB, ACME)], ids=["personal", "admin", "member"]
)
def test_a_request_makes_its_own_key(seeded: str, user: str, org: str | None) -> None:
    ctx = {"user_id": user, **({"org_id": org} if org else {})}
    with as_role_rolled_back(seeded, "app_api", **ctx) as conn:
        insert(conn, user, org)


def deleted(url: str, user: str, org: str | None, name: str) -> int:
    ctx = {"user_id": user, **({"org_id": org} if org else {})}
    with as_role_rolled_back(url, "app_api", **ctx) as conn:
        return conn.execute("DELETE FROM app.api_keys WHERE name = %s", (name,)).rowcount


def test_a_request_deletes_what_it_sees(seeded: str) -> None:
    assert deleted(seeded, ALICE, None, "alice-personal") == 1
    assert deleted(seeded, BOB, None, "alice-personal") == 0
    assert deleted(seeded, ALICE, ACME, "bob-acme") == 1  # an administrator revokes a member's
    assert deleted(seeded, BOB, ACME, "alice-acme") == 0  # a member does not revoke another's
    assert deleted(seeded, BOB, ACME, "bob-acme") == 1
    assert deleted(seeded, BOB, GLOBEX, "bob-acme") == 0
    assert deleted(seeded, ALICE, ACME, "alice-personal") == 0


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT key_digest FROM app.api_keys",
        "SELECT * FROM app.api_keys",
        "SELECT count(*) FROM app.api_keys WHERE key_digest IS NOT NULL",
        "UPDATE app.api_keys SET name = 'renamed'",
        "UPDATE app.api_keys SET scopes = ARRAY['project:delete']",
        "UPDATE app.api_keys SET expires_at = expires_at + interval '1 day'",
        "UPDATE app.api_keys SET last_used_at = now()",
        "SELECT * FROM app.find_api_key(sha256('x'))",
    ],
)
def test_no_request_reads_a_digest_changes_a_key_or_looks_one_up(seeded: str, statement: str) -> None:
    with pytest.raises(psycopg.errors.InsufficientPrivilege), as_role(seeded, "app_api", user_id=ALICE) as conn:
        conn.execute(statement)


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT key_digest FROM app.api_keys",
        "SELECT name FROM app.api_keys",
        "SELECT scopes FROM app.api_keys",
        "SELECT key_start FROM app.api_keys",
        "INSERT INTO app.api_keys (user_id) VALUES (gen_random_uuid())",
        "UPDATE app.api_keys SET scopes = ARRAY['project:delete']",
        "UPDATE app.api_keys SET expires_at = now() + interval '1 day'",
    ],
)
def test_the_worker_notes_a_use_and_deletes_and_nothing_else(seeded: str, statement: str) -> None:
    with pytest.raises(psycopg.errors.InsufficientPrivilege), as_role(seeded, "app_worker") as conn:
        conn.execute(statement)
    with as_role_rolled_back(seeded, "app_worker") as conn:
        assert conn.execute("UPDATE app.api_keys SET last_used_at = now()").rowcount == len(KEYS)
        assert conn.execute("DELETE FROM app.api_keys WHERE user_id = %s", (BOB,)).rowcount == 3


def found(url: str, name: str) -> list[tuple[object, ...]]:
    with as_role(url, "app_worker") as conn:
        return conn.execute(
            "SELECT external_user_id, external_org_id, scopes FROM app.find_api_key(%s)", (digest(name),)
        ).fetchall()


def test_the_lookup_returns_the_key_of_one_digest(seeded: str) -> None:
    assert found(seeded, "alice-personal") == [("user_seed_alice", None, ["project:read"])]
    assert found(seeded, "bob-globex") == [("user_seed_bob", "org_seedGlobex", ["project:read"])]
    assert found(seeded, "nothing") == []
    with as_role(seeded, "app_worker") as conn:  # the digest it was given does not outlive the call
        conn.execute("SELECT * FROM app.find_api_key(%s)", (digest("alice-personal"),))
        assert conn.execute("SELECT current_setting('app.key_digest', true)").fetchone() == ("",)


def test_the_lookup_finds_no_key_of_a_deleted_user_or_organization(seeded: str) -> None:
    superuser_query(seeded, "UPDATE app.organizations SET deleted_at = now() WHERE id = %s", (GLOBEX,))
    assert found(seeded, "bob-globex") == []
    assert found(seeded, "bob-acme") != []
    superuser_query(seeded, "UPDATE app.users SET deleted_at = now() WHERE id = %s", (BOB,))
    assert found(seeded, "bob-acme") == []
    assert found(seeded, "bob-personal") == []
    assert found(seeded, "alice-acme") != []


@pytest.fixture(name="lookup")
def lookup_fixture(seeded: str) -> Iterator[psycopg.Connection]:
    """A transaction as the lookup role, without a digest named."""
    with as_role(seeded, OWNER) as conn:
        yield conn


def test_the_lookup_role_sees_only_the_key_of_the_digest_named(lookup: psycopg.Connection) -> None:
    def counts() -> list[int]:
        return [
            lookup.execute(f"SELECT count(id) FROM app.{table}").fetchone()[0]  # type: ignore[index]
            for table in ("api_keys", "users", "organizations")
        ]

    assert counts() == [0, 0, 0]
    for name, expected in (("alice-personal", [1, 1, 0]), ("bob-globex", [1, 1, 1]), ("nothing", [0, 0, 0])):
        lookup.execute("SELECT set_config('app.key_digest', %s, true)", (digest(name).hex(),))
        assert counts() == expected, name


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT name FROM app.api_keys",
        "SELECT key_start FROM app.api_keys",
        "SELECT has_memberships FROM app.users",
        "SELECT * FROM app.projects",
        "SELECT * FROM app.organization_memberships",
        "DELETE FROM app.api_keys",
        "UPDATE app.api_keys SET last_used_at = now()",
    ],
)
def test_the_lookup_role_reaches_nothing_else(seeded: str, statement: str) -> None:
    with pytest.raises(psycopg.errors.InsufficientPrivilege), as_role(seeded, OWNER) as conn:
        conn.execute(statement)


def test_the_lookup_has_an_owner_of_its_own_and_one_caller(db: str) -> None:
    [attributes] = superuser_query(
        db,
        "SELECT r.rolname::text, r.rolcanlogin, r.rolsuper, r.rolbypassrls, r.rolcreaterole, r.rolcreatedb, "
        "r.rolreplication, r.rolinherit FROM pg_proc p JOIN pg_roles r ON r.oid = p.proowner "
        "WHERE p.oid = %s::regprocedure",
        (FIND,),
    )
    assert attributes == (OWNER, False, False, False, False, False, False, False)
    owned = superuser_query(
        db,
        "SELECT oid::regprocedure::text FROM pg_proc WHERE proowner = %s::regrole "
        "UNION ALL SELECT oid::regclass::text FROM pg_class WHERE relowner = %s::regrole",
        (OWNER, OWNER),
    )
    assert owned == [("app.find_api_key(bytea)",)]
    callers = superuser_query(
        db,
        "SELECT r.rolname::text FROM unnest(ARRAY['app_api', 'app_worker', 'app_login']) AS r(rolname) "
        "WHERE has_function_privilege(r.rolname, %s, 'EXECUTE') ORDER BY 1",
        (FIND,),
    )
    assert callers == [("app_worker",)]
    [(public,)] = superuser_query(
        db,
        "SELECT count(*) FROM pg_proc p, aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a "
        "WHERE p.oid = %s::regprocedure AND a.grantee = 0",
        (FIND,),
    )
    assert public == 0


def owner_problems(url: str, owner: str) -> str:
    """What the migration's last statement, its check of the owner, says with ``owner`` owning the function; all
    rolled back."""
    text = MIGRATION.read_text(encoding="utf-8")
    check = text[text.rindex("DO $$") :]
    with psycopg.connect(url) as conn, conn.transaction(force_rollback=True):
        conn.execute(f"GRANT CREATE ON SCHEMA app TO {owner}")
        conn.execute(f"ALTER FUNCTION {FIND} OWNER TO {owner}")
        conn.execute(f"REVOKE CREATE ON SCHEMA app FROM {owner}")
        try:
            with conn.transaction():
                conn.execute(check)
        except psycopg.errors.RaiseException as error:
            return error.diag.message_primary or ""
        return ""


@pytest.mark.parametrize("attribute", sorted(UNSAFE_ATTRIBUTES))
def test_the_migration_refuses_an_unsafe_owner(db: str, attribute: str) -> None:
    with scratch_role(db, attribute) as owner:
        expected = f"unsafe owner of app.find_api_key: {owner} {UNSAFE_ATTRIBUTES[attribute].format(role=owner)}"
        assert owner_problems(db, owner) == expected


def test_the_migration_refuses_an_owner_a_runtime_role_can_act_as(db: str) -> None:
    with scratch_role(db) as owner:
        assert owner_problems(db, owner) == ""
    with scratch_role(db) as owner, scratch_role(db) as middle:
        # app_worker is never altered: the membership is made and undone inside a transaction of its own.
        text = MIGRATION.read_text(encoding="utf-8")
        check = text[text.rindex("DO $$") :].replace("'app_worker'", f"'{middle}'")
        superuser_query(db, f"GRANT {owner} TO {middle}")
        with psycopg.connect(db) as conn, conn.transaction(force_rollback=True):
            conn.execute(f"GRANT CREATE ON SCHEMA app TO {owner}")
            conn.execute(f"ALTER FUNCTION {FIND} OWNER TO {owner}")
            conn.execute(f"REVOKE CREATE ON SCHEMA app FROM {owner}")
            with pytest.raises(psycopg.errors.RaiseException, match="can act as"), conn.transaction():
                conn.execute(check)
