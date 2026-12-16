"""Runtime roles that would escape row-level security stop the migrations (DB-06).

The core schema creates ``app_api`` and ``app_worker`` only when they are
missing, so a role that already existed on the server keeps the attributes and
memberships it had. Roles belong to the whole server, which other test sessions share, so the
check's own SQL runs here against uniquely named scratch roles in their place;
``app_api`` and ``app_worker`` themselves are never altered.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlparse, urlunparse

import psycopg
import pytest

from app.kernel.infrastructure import migrations
from tests.conftest import grant_to_administrator, require_superuser, superuser_query

pytestmark = pytest.mark.db

CHECK = migrations.repository_file("supabase", "migrations", "20261015000006_assert_runtime_roles.sql")
# A database that already applied this migration refuses a new one numbered before it.
LATEST_BEFORE_CHECK = 20261015000005
PREFIX = "unsafe runtime roles: "

UNSAFE_ATTRIBUTES = {
    "SUPERUSER": "is a superuser (ALTER ROLE {role} NOSUPERUSER)",
    "BYPASSRLS": "has BYPASSRLS (ALTER ROLE {role} NOBYPASSRLS)",
    "LOGIN": "has LOGIN (ALTER ROLE {role} NOLOGIN)",
}
MEMBER_OF_OWNER = (
    "{role} can act as the owner of relations in schema app through its membership in {through} "
    "(REVOKE {through} FROM {role})"
)
MEMBER_OF_POLICY_ROLE = (
    "{role} can use the row-level security policies for other roles through its membership in {through} "
    "(REVOKE {through} FROM {role})"
)

# kind: (the keyword its statements use, its definition)
OBJECTS = {
    "TABLE": ("TABLE", "(id integer PRIMARY KEY)"),
    "PARTITIONED TABLE": ("TABLE", "(id integer) PARTITION BY RANGE (id)"),
    "IDENTITY TABLE": ("TABLE", "(id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY)"),
    "SERIAL TABLE": ("TABLE", "(id serial PRIMARY KEY)"),
    "VIEW": ("VIEW", "AS SELECT 1 AS id"),
    "MATERIALIZED VIEW": ("MATERIALIZED VIEW", "AS SELECT 1 AS id"),
    "SEQUENCE": ("SEQUENCE", ""),
    "COMPOSITE TYPE": ("TYPE", "AS (id integer)"),
}


def check_sql(api: str = "app_api", worker: str = "app_worker") -> str:
    """The migration's SQL, checking the roles named here in place of app_api and app_worker."""
    text = CHECK.read_text(encoding="utf-8")
    assert text.count("'app_api'") == text.count("'app_worker'") == 1, "each role name must be replaced exactly once"
    return text.replace("'app_api'", f"'{api}'").replace("'app_worker'", f"'{worker}'")


def run_check(url: str, api: str = "app_api", worker: str = "app_worker") -> None:
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(check_sql(api, worker))


def migration_user(url: str) -> str:
    [(user,)] = superuser_query(url, "SELECT current_user::text")
    return str(user)


@contextmanager
def scratch_role(url: str, attributes: str = "", *, inherit: bool = False) -> Iterator[str]:
    """A uniquely named role created as the core schema creates the runtime roles, plus ``attributes``.

    Dropping it also revokes every membership it has or grants.
    """
    if "SUPERUSER" in attributes:
        require_superuser(url)
    role = f"app_test_role_{uuid.uuid4().hex[:10]}"
    superuser_query(url, f"CREATE ROLE {role} {'INHERIT' if inherit else 'NOINHERIT'} {attributes}")
    try:
        grant_to_administrator(url, role)  # so the relations below can be handed to it
        yield role
    finally:
        superuser_query(url, f"DROP ROLE {role}")


@contextmanager
def owned_relation(url: str, owner: str, kind: str, schema: str = "app") -> Iterator[str]:
    """A throwaway object of one of the ``OBJECTS`` kinds, owned by ``owner``; the real tables stay untouched."""
    keyword, definition = OBJECTS[kind]
    name = f"{schema}.roles_scratch_{uuid.uuid4().hex[:10]}"
    superuser_query(url, f"CREATE {keyword} {name} {definition}")
    try:
        # Without superuser rights, the new owner needs CREATE on the schema, as in the core schema's own hand-over.
        superuser_query(url, f"GRANT CREATE ON SCHEMA {schema} TO {owner}")
        try:
            superuser_query(url, f"ALTER {keyword} {name} OWNER TO {owner}")
        finally:
            superuser_query(url, f"REVOKE CREATE ON SCHEMA {schema} FROM {owner}")
        yield name
    finally:
        superuser_query(url, f"DROP {keyword} {name}")


@contextmanager
def policy_table(url: str, role: str, schema: str = "app") -> Iterator[str]:
    """A throwaway table owned by the migration role, with a policy that lets ``role`` through every row, as the
    worker's policies do."""
    name = f"{schema}.roles_scratch_{uuid.uuid4().hex[:10]}"
    superuser_query(url, f"CREATE TABLE {name} (id integer PRIMARY KEY)")
    try:
        superuser_query(url, f"ALTER TABLE {name} ENABLE ROW LEVEL SECURITY, FORCE ROW LEVEL SECURITY")
        superuser_query(url, f"CREATE POLICY everything ON {name} FOR ALL TO {role} USING (true) WITH CHECK (true)")
        yield name
    finally:
        superuser_query(url, f"DROP TABLE {name}")


@contextmanager
def empty_database(url: str) -> Iterator[str]:
    """A new database on the same server, dropped afterwards."""
    name = f"app_test_{uuid.uuid4().hex[:10]}"
    superuser_query(url, f'CREATE DATABASE "{name}"')
    try:
        yield urlunparse(urlparse(url)._replace(path=f"/{name}"))
    finally:
        superuser_query(url, f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def stand_in_migrations(directory: Path, api: str, worker: str, login: str, lock: str) -> list[migrations.Migration]:
    """Every migration, written to ``directory`` with the roles named here in place of app_api, app_worker,
    app_login, and app_membership_lock. The login role is created by the migrations: the caller drops it."""
    stand_ins = {"app_api": api, "app_worker": worker, "app_login": login, "app_membership_lock": lock}
    for migration in migrations.discover():
        text = migration.path.read_text(encoding="utf-8")
        for role, stand_in in stand_ins.items():
            text = re.sub(rf"\b{role}\b", stand_in, text)
        (directory / migration.path.name).write_text(text, encoding="utf-8")
    return migrations.discover(directory)


def problems(error: psycopg.errors.RaiseException) -> list[str]:
    message = error.diag.message_primary or ""
    assert message.startswith(PREFIX)
    return sorted(message.removeprefix(PREFIX).split("; "))


def test_the_runtime_roles_as_migrated_pass(db: str) -> None:
    [check] = [m for m in migrations.discover() if m.path == CHECK]
    assert int(check.version) > LATEST_BEFORE_CHECK
    applied = superuser_query(
        db, "SELECT version FROM public.app_schema_migrations WHERE version = %s", (check.version,)
    )
    assert applied == [(check.version,)]
    # A NOLOGIN role of its own owns this function, not a runtime role (DB-06); a function is not a relation.
    owner = superuser_query(
        db, "SELECT proowner::regrole::text FROM pg_proc WHERE oid = 'app.lock_my_membership(uuid)'::regprocedure"
    )
    assert owner == [("app_membership_lock",)]
    run_check(db)


def test_roles_created_as_the_core_schema_creates_them_pass(db: str) -> None:
    with scratch_role(db) as api, scratch_role(db) as worker:
        run_check(db, api, worker)


@pytest.mark.parametrize("slot", ["api", "worker"])
@pytest.mark.parametrize("attribute", sorted(UNSAFE_ATTRIBUTES))
def test_a_runtime_role_with_an_unsafe_attribute_is_refused(db: str, attribute: str, slot: str) -> None:
    with scratch_role(db) as safe, scratch_role(db, attribute) as unsafe:
        api, worker = (unsafe, safe) if slot == "api" else (safe, unsafe)
        with pytest.raises(psycopg.errors.RaiseException) as raised:
            run_check(db, api, worker)
    assert raised.value.diag.message_primary == f"{PREFIX}{unsafe} {UNSAFE_ATTRIBUTES[attribute].format(role=unsafe)}"


@pytest.mark.parametrize("kind", [kind for kind in OBJECTS if kind != "COMPOSITE TYPE"])
def test_a_runtime_role_that_owns_a_relation_in_app_is_refused(db: str, kind: str) -> None:
    """Listed by relation, and the printed fix works for each kind.

    A table's indexes and the sequences behind its identity or serial column always have the table's owner and
    move with it, so they are left out.
    """
    with scratch_role(db) as api, scratch_role(db) as worker, owned_relation(db, worker, kind) as relation:
        with pytest.raises(psycopg.errors.RaiseException) as raised:
            run_check(db, api, worker)
        fix = f"ALTER TABLE <relation> OWNER TO {migration_user(db)}"
        assert raised.value.diag.message_primary == f"{PREFIX}{worker} owns {relation} ({fix})"

        superuser_query(db, fix.replace("<relation>", relation))
        run_check(db, api, worker)


@pytest.mark.parametrize(
    ("kind", "schema"), [("TABLE", "public"), ("COMPOSITE TYPE", "app")], ids=["table outside app", "type in app"]
)
def test_what_cannot_switch_off_row_level_security_in_app_does_not_count(db: str, kind: str, schema: str) -> None:
    """Owned directly or by a role the runtime role is a member of. A composite type has no rows to protect."""
    with (
        scratch_role(db) as owner,
        scratch_role(db) as api,
        scratch_role(db) as worker,
        owned_relation(db, owner, kind, schema),
        owned_relation(db, worker, kind, schema),
    ):
        superuser_query(db, f"GRANT {owner} TO {api}")
        run_check(db, api, worker)


@pytest.mark.parametrize(
    ("inherit", "grant_options"),
    [(True, ""), (False, "WITH INHERIT TRUE"), (False, "")],
    ids=["INHERIT role", "WITH INHERIT TRUE grant", "SET-only grant to a NOINHERIT role"],
)
def test_a_runtime_role_that_is_a_member_of_an_owner_is_refused(db: str, inherit: bool, grant_options: str) -> None:
    """A member that inherits the owner's privileges acts as the owner directly. One that does not, which is what
    a plain grant gives a role created like the runtime roles, can still hand the owner a SECURITY DEFINER
    function that then runs as the owner, so either one can switch row-level security off."""
    with (
        scratch_role(db) as owner,
        scratch_role(db, inherit=inherit) as api,
        scratch_role(db) as worker,
        owned_relation(db, owner, "TABLE"),
    ):
        superuser_query(db, f"GRANT {owner} TO {api} {grant_options}")
        with pytest.raises(psycopg.errors.RaiseException) as raised:
            run_check(db, api, worker)
        assert raised.value.diag.message_primary == PREFIX + MEMBER_OF_OWNER.format(role=api, through=owner)

        superuser_query(db, f"REVOKE {owner} FROM {api}")
        run_check(db, api, worker)


def test_membership_through_another_role_names_the_membership_to_revoke(db: str) -> None:
    """Revoking the owner from the runtime role would do nothing: the runtime role is a member of the role between."""
    with (
        scratch_role(db) as owner,
        scratch_role(db, inherit=True) as middle,
        scratch_role(db, inherit=True) as api,
        scratch_role(db) as worker,
        owned_relation(db, owner, "TABLE"),
    ):
        superuser_query(db, f"GRANT {owner} TO {middle}")
        superuser_query(db, f"GRANT {middle} TO {api}")
        with pytest.raises(psycopg.errors.RaiseException) as raised:
            run_check(db, api, worker)
        assert raised.value.diag.message_primary == PREFIX + MEMBER_OF_OWNER.format(role=api, through=middle)

        superuser_query(db, f"REVOKE {middle} FROM {api}")
        run_check(db, api, worker)


@pytest.mark.parametrize(
    ("inherit", "grant_options"),
    [(True, ""), (False, "WITH INHERIT TRUE"), (False, "")],
    ids=["INHERIT role", "WITH INHERIT TRUE grant", "SET-only grant to a NOINHERIT role"],
)
def test_a_runtime_role_that_is_a_member_of_a_policy_role_is_refused(
    db: str, inherit: bool, grant_options: str
) -> None:
    """A policy for a role applies to the members that inherit its privileges, so with inheritance every query of
    the API role passes the worker's policies, which let every row through; without it, a SET ROLE does the same."""
    with scratch_role(db, inherit=inherit) as api, scratch_role(db) as worker, policy_table(db, worker):
        superuser_query(db, f"GRANT {worker} TO {api} {grant_options}")
        with pytest.raises(psycopg.errors.RaiseException) as raised:
            run_check(db, api, worker)
        assert raised.value.diag.message_primary == PREFIX + MEMBER_OF_POLICY_ROLE.format(role=api, through=worker)

        superuser_query(db, f"REVOKE {worker} FROM {api}")
        run_check(db, api, worker)


def test_policies_reached_through_another_role_name_the_membership_to_revoke(db: str) -> None:
    with (
        scratch_role(db, inherit=True) as middle,
        scratch_role(db, inherit=True) as api,
        scratch_role(db) as worker,
        policy_table(db, worker),
    ):
        superuser_query(db, f"GRANT {worker} TO {middle}")
        superuser_query(db, f"GRANT {middle} TO {api}")
        with pytest.raises(psycopg.errors.RaiseException) as raised:
            run_check(db, api, worker)
        assert raised.value.diag.message_primary == PREFIX + MEMBER_OF_POLICY_ROLE.format(role=api, through=middle)

        superuser_query(db, f"REVOKE {middle} FROM {api}")
        run_check(db, api, worker)


def test_the_worker_role_may_not_use_the_policies_for_the_api_role_either(db: str) -> None:
    """The core schema gives neither runtime role any membership."""
    with scratch_role(db) as api, scratch_role(db, inherit=True) as worker, policy_table(db, api):
        superuser_query(db, f"GRANT {api} TO {worker}")
        with pytest.raises(psycopg.errors.RaiseException) as raised:
            run_check(db, api, worker)
        assert raised.value.diag.message_primary == PREFIX + MEMBER_OF_POLICY_ROLE.format(role=worker, through=api)

        superuser_query(db, f"REVOKE {api} FROM {worker}")
        run_check(db, api, worker)


def test_policies_outside_app_do_not_count(db: str) -> None:
    with (
        scratch_role(db) as other,
        scratch_role(db, inherit=True) as api,
        scratch_role(db) as worker,
        policy_table(db, other, "public"),
    ):
        superuser_query(db, f"GRANT {other} TO {api}")
        run_check(db, api, worker)


def test_a_runtime_role_that_is_a_member_of_a_superuser_is_refused(db: str) -> None:
    """A superuser counts as a member of every role, so the membership reaches the owner of the tables in app and
    the roles their policies are for."""
    with scratch_role(db, "SUPERUSER") as boss, scratch_role(db) as api, scratch_role(db) as worker:
        superuser_query(db, f"GRANT {boss} TO {api}")
        with pytest.raises(psycopg.errors.RaiseException) as raised:
            run_check(db, api, worker)
        assert raised.value.diag.message_primary == PREFIX + "; ".join(
            [MEMBER_OF_OWNER.format(role=api, through=boss), MEMBER_OF_POLICY_ROLE.format(role=api, through=boss)]
        )

        superuser_query(db, f"REVOKE {boss} FROM {api}")
        run_check(db, api, worker)


def test_every_problem_is_reported_at_once(db: str) -> None:
    with (
        scratch_role(db) as owner,
        scratch_role(db) as peer,
        scratch_role(db, "SUPERUSER") as api,
        scratch_role(db, "LOGIN BYPASSRLS") as worker,
        owned_relation(db, owner, "TABLE"),
        owned_relation(db, worker, "TABLE") as table,
        owned_relation(db, worker, "SEQUENCE") as sequence,
        policy_table(db, peer),
    ):
        superuser_query(db, f"GRANT {owner}, {peer} TO {api}")
        superuser_query(db, f"GRANT {owner}, {peer} TO {worker} WITH INHERIT TRUE")
        with pytest.raises(psycopg.errors.RaiseException) as raised:
            run_check(db, api, worker)
    owned = ", ".join(sorted((table, sequence)))
    assert problems(raised.value) == sorted(
        [
            f"{api} is a superuser (ALTER ROLE {api} NOSUPERUSER)",
            MEMBER_OF_OWNER.format(role=api, through=owner),
            MEMBER_OF_POLICY_ROLE.format(role=api, through=peer),
            f"{worker} has BYPASSRLS (ALTER ROLE {worker} NOBYPASSRLS)",
            f"{worker} has LOGIN (ALTER ROLE {worker} NOLOGIN)",
            f"{worker} owns {owned} (ALTER TABLE <relation> OWNER TO {migration_user(db)})",
            MEMBER_OF_OWNER.format(role=worker, through=owner),
            MEMBER_OF_POLICY_ROLE.format(role=worker, through=peer),
        ]
    )
    diag = raised.value.diag
    assert diag.message_detail
    assert "run the migrations again" in (diag.message_hint or "")


@pytest.mark.parametrize(
    ("unsafe", "fix", "problem"),
    [
        (
            "ALTER ROLE {worker} BYPASSRLS",
            "ALTER ROLE {worker} NOBYPASSRLS",
            "{worker} " + UNSAFE_ATTRIBUTES["BYPASSRLS"].format(role="{worker}"),
        ),
        (
            "GRANT {worker} TO {api}",
            "REVOKE {worker} FROM {api}",
            MEMBER_OF_POLICY_ROLE.format(role="{api}", through="{worker}"),
        ),
    ],
    ids=["worker with BYPASSRLS", "API role inheriting the worker's policies"],
)
def test_migrations_stop_at_an_unsafe_role_until_it_is_fixed(
    db: str, tmp_path: Path, unsafe: str, fix: str, problem: str
) -> None:
    """The scratch roles stand in for the runtime roles in every migration, so the real policies are checked. The
    migrations before the check still apply; the check is not recorded, so it runs again after the fix."""
    login = f"app_test_login_{uuid.uuid4().hex[:10]}"
    with (
        scratch_role(db) as lock,  # dropped after the database, which holds what the migrations grant it
        scratch_role(db, inherit=True) as api,
        scratch_role(db) as worker,
        empty_database(db) as url,
    ):
        try:
            superuser_query(db, unsafe.format(api=api, worker=worker))
            every = stand_in_migrations(tmp_path, api, worker, login, lock)
            [check] = [m for m in every if m.path.name == CHECK.name]
            with pytest.raises(psycopg.errors.RaiseException) as raised:
                migrations.migrate(url, tmp_path)
            assert raised.value.diag.message_primary == PREFIX + problem.format(api=api, worker=worker)
            recorded = superuser_query(url, "SELECT version FROM public.app_schema_migrations ORDER BY version")
            assert recorded == [(m.version,) for m in every if int(m.version) < int(check.version)]

            superuser_query(db, fix.format(api=api, worker=worker))
            applied = migrations.migrate(url, tmp_path)
            assert applied == [m.path.name for m in every if int(m.version) >= int(check.version)]
        finally:
            superuser_query(db, f"DROP ROLE IF EXISTS {login}")


# -- The owner of app.lock_my_membership (DB-06) --------------------------------------------------------------------
# The function runs with its owner's rights (SECURITY DEFINER), and its owner can change what it does, or drop it. A
# NOLOGIN role of its own owns it. The migration that hands it over ends in a check of that owner, which runs here in
# a transaction that is rolled back, with the function handed to scratch roles, and with scratch roles in place of
# the runtime roles where a membership is needed.

OWNER_MIGRATION = migrations.repository_file("supabase", "migrations", "20261212000100_narrower_runtime_privileges.sql")
LOCK = "app.lock_my_membership(uuid)"
LOCK_OWNER = "app_membership_lock"
OWNER_PREFIX = "unsafe owner of app.lock_my_membership: "
OWNS_LOCK = "{role} owns app.lock_my_membership (ALTER FUNCTION app.lock_my_membership(uuid) OWNER TO {owner})"
MEMBER_OF_LOCK_OWNER = (
    "{role} can act as {owner}, the owner of app.lock_my_membership, through its membership in {through} "
    "(REVOKE {through} FROM {role})"
)


def owner_check_sql(api: str = "app_api", worker: str = "app_worker", login: str = "app_login") -> str:
    """The migration's last statement, its check of the function's owner, for the roles named here."""
    text = OWNER_MIGRATION.read_text(encoding="utf-8")
    check = text[text.rindex("DO $$") :]
    for literal, role in (("'app_api'", api), ("'app_worker'", worker), ("'app_login'", login)):
        assert check.count(literal) == 1, f"{literal} must be replaced exactly once"
        check = check.replace(literal, f"'{role}'")
    return check


def owner_problems(url: str, owner: str | None = None, **roles: str) -> list[str]:
    """What the check reports with ``owner`` owning the function (the owner as migrated if None), all rolled back."""
    with psycopg.connect(url) as conn, conn.transaction(force_rollback=True):
        if owner is not None:
            # As in the migration: without superuser rights, the new owner needs CREATE on the schema.
            conn.execute(f"GRANT CREATE ON SCHEMA app TO {owner}")
            conn.execute(f"ALTER FUNCTION {LOCK} OWNER TO {owner}")
            conn.execute(f"REVOKE CREATE ON SCHEMA app FROM {owner}")
        try:
            with conn.transaction():
                conn.execute(owner_check_sql(**roles))
        except psycopg.errors.RaiseException as error:
            diag = error.diag
        else:
            return []
    message = diag.message_primary or ""
    assert message.startswith(OWNER_PREFIX)
    assert diag.message_detail
    assert "run the migrations again" in (diag.message_hint or "")
    return sorted(message.removeprefix(OWNER_PREFIX).split("; "))


def test_the_membership_lock_has_an_owner_of_its_own(db: str) -> None:
    [attributes] = superuser_query(
        db,
        """
        SELECT r.rolname::text, r.rolcanlogin, r.rolsuper, r.rolbypassrls, r.rolcreaterole, r.rolcreatedb,
               r.rolreplication, r.rolinherit
        FROM pg_proc p JOIN pg_roles r ON r.oid = p.proowner WHERE p.oid = %s::regprocedure
        """,
        (LOCK,),
    )
    assert attributes == (LOCK_OWNER, False, False, False, False, False, False, False)
    owned = superuser_query(
        db,
        "SELECT oid::regprocedure::text FROM pg_proc WHERE proowner = %s::regrole "
        "UNION ALL SELECT oid::regclass::text FROM pg_class WHERE relowner = %s::regrole",
        (LOCK_OWNER, LOCK_OWNER),
    )
    assert owned == [("app.lock_my_membership(uuid)",)]
    # Requests call it, and nothing else may: the worker never takes a membership lock.
    callers = superuser_query(
        db,
        "SELECT r.rolname::text FROM unnest(ARRAY['app_api', 'app_worker', 'app_login']) AS r(rolname) "
        "WHERE has_function_privilege(r.rolname, %s, 'EXECUTE') ORDER BY 1",
        (LOCK,),
    )
    assert callers == [("app_api",)]
    assert owner_problems(db) == []


@pytest.mark.parametrize("role", ["app_api", "app_worker"])
@pytest.mark.parametrize(
    "statement",
    [
        f"ALTER FUNCTION {LOCK} SECURITY INVOKER",
        f"ALTER FUNCTION {LOCK} RESET search_path",
        f"ALTER FUNCTION {LOCK} OWNER TO {{role}}",
        f"DROP FUNCTION {LOCK}",
        "CREATE OR REPLACE FUNCTION app.lock_my_membership(p_org_id uuid) RETURNS text LANGUAGE sql "
        "SECURITY DEFINER SET search_path = '' AS $$ SELECT 'admin' $$",
    ],
    ids=["security invoker", "search_path", "owner", "drop", "replace"],
)
def test_no_runtime_role_can_change_or_drop_the_membership_lock(db: str, role: str, statement: str) -> None:
    """Owning the function, the worker role could drop it, or replace it with one that answers "admin" for every
    caller. Only ownership may refuse each statement here: the role is first given CREATE on the schema, which
    CREATE OR REPLACE needs as well, so a missing schema privilege cannot pass the test in its place."""
    with psycopg.connect(db) as conn, conn.transaction(force_rollback=True):
        conn.execute(f"GRANT CREATE ON SCHEMA app TO {role}")
        conn.execute(f"SET LOCAL ROLE {role}")
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="must be owner of"), conn.transaction():
            conn.execute(statement.format(role=role))


def test_a_safe_owner_passes(db: str) -> None:
    with scratch_role(db) as owner:
        assert owner_problems(db, owner) == []


@pytest.mark.parametrize("attribute", sorted(UNSAFE_ATTRIBUTES))
def test_an_owner_with_an_unsafe_attribute_is_refused(db: str, attribute: str) -> None:
    with scratch_role(db, attribute) as owner:
        assert owner_problems(db, owner) == [f"{owner} {UNSAFE_ATTRIBUTES[attribute].format(role=owner)}"]


@pytest.mark.parametrize("slot", ["api", "worker", "login"])
def test_an_owner_a_runtime_role_can_act_as_is_refused(db: str, slot: str) -> None:
    with scratch_role(db) as owner, scratch_role(db) as api, scratch_role(db) as worker, scratch_role(db) as login:
        roles = {"api": api, "worker": worker, "login": login}
        superuser_query(db, f"GRANT {owner} TO {roles[slot]}")
        problem = MEMBER_OF_LOCK_OWNER.format(role=roles[slot], owner=owner, through=owner)
        assert owner_problems(db, owner, **roles) == [problem]

        superuser_query(db, f"REVOKE {owner} FROM {roles[slot]}")
        assert owner_problems(db, owner, **roles) == []


def test_membership_through_another_role_names_the_membership_to_revoke_for_the_owner(db: str) -> None:
    with (
        scratch_role(db) as owner,
        scratch_role(db) as middle,
        scratch_role(db) as api,
        scratch_role(db) as worker,
        scratch_role(db) as login,
    ):
        superuser_query(db, f"GRANT {owner} TO {middle}")
        superuser_query(db, f"GRANT {middle} TO {api}")
        problem = MEMBER_OF_LOCK_OWNER.format(role=api, owner=owner, through=middle)
        assert owner_problems(db, owner, api=api, worker=worker, login=login) == [problem]


def test_a_runtime_role_that_owns_the_membership_lock_is_refused(db: str) -> None:
    """As the core schema left it: owned by the worker role."""
    with scratch_role(db) as api, scratch_role(db) as worker, scratch_role(db) as login:
        problem = OWNS_LOCK.format(role=worker, owner=LOCK_OWNER)
        assert owner_problems(db, worker, api=api, worker=worker, login=login) == [problem]


def test_every_owner_problem_is_reported_at_once(db: str) -> None:
    with (
        scratch_role(db, "LOGIN BYPASSRLS") as owner,
        scratch_role(db) as api,
        scratch_role(db) as worker,
        scratch_role(db) as login,
    ):
        superuser_query(db, f"GRANT {owner} TO {worker}")
        assert owner_problems(db, owner, api=api, worker=worker, login=login) == sorted(
            [
                f"{owner} has BYPASSRLS (ALTER ROLE {owner} NOBYPASSRLS)",
                f"{owner} has LOGIN (ALTER ROLE {owner} NOLOGIN)",
                MEMBER_OF_LOCK_OWNER.format(role=worker, owner=owner, through=owner),
            ]
        )


def test_the_migration_stops_at_an_unsafe_owner_until_it_is_fixed(db: str, tmp_path: Path) -> None:
    """The role may exist before the migration runs, with whatever attributes it was given. The migration then
    stops, and nothing of it is kept: the function stays with the worker role until the role is fixed."""
    login = f"app_test_login_{uuid.uuid4().hex[:10]}"
    with (
        scratch_role(db, "LOGIN") as lock,  # dropped after the database, which holds what the migrations grant it
        scratch_role(db) as api,
        scratch_role(db) as worker,
        empty_database(db) as url,
    ):
        try:
            every = stand_in_migrations(tmp_path, api, worker, login, lock)
            [handover] = [m for m in every if m.path.name == OWNER_MIGRATION.name]
            with pytest.raises(psycopg.errors.RaiseException) as raised:
                migrations.migrate(url, tmp_path)
            assert raised.value.diag.message_primary == f"{OWNER_PREFIX}{lock} has LOGIN (ALTER ROLE {lock} NOLOGIN)"
            recorded = superuser_query(url, "SELECT version FROM public.app_schema_migrations ORDER BY version")
            assert recorded == [(m.version,) for m in every if int(m.version) < int(handover.version)]
            owner = f"SELECT proowner::regrole::text FROM pg_proc WHERE oid = '{LOCK}'::regprocedure"
            assert superuser_query(url, owner) == [(worker,)]

            superuser_query(db, f"ALTER ROLE {lock} NOLOGIN")
            applied = migrations.migrate(url, tmp_path)
            assert applied == [m.path.name for m in every if int(m.version) >= int(handover.version)]
            assert superuser_query(url, owner) == [(lock,)]
        finally:
            superuser_query(db, f"DROP ROLE IF EXISTS {login}")
