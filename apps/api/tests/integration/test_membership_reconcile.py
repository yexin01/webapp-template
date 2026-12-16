"""The reconcile-memberships job reads none of the users who hold no membership, however many there are.

The job takes the users with a stale membership, least recently tried or read
first (``list_users_with_stale_memberships``). A user read once who holds no
membership (in no organization, deleted, or removed from every organization)
never needs it, and ``users.has_memberships`` keeps such users out of the
index the job walks, ``users_memberships_reconcile_live_idx``. The writes of
memberships keep the flag, so a user without it holds no membership.
"""

from __future__ import annotations

import secrets
import shutil
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse, urlunparse
from uuid import UUID

import psycopg
import pytest

from app.kernel.infrastructure import migrations
from app.kernel.tenancy import Role
from app.modules.identity.adapters.repository import PgIdentityRepository
from app.modules.identity.domain import ExternalMembership
from tests.conftest import Harness, require_superuser, superuser_query
from tests.query_plans import sent_statements

pytestmark = pytest.mark.db

FLAG_MIGRATION = "20261207000110"  # the first migration of the flag: the ones before it run on a database without it
BACKFILL_MIGRATION = "20261207000120"  # the flag's backfill: the ones before it leave every user without the flag
BATCH = 50  # the job's default batch size (MEMBERSHIP_RECONCILE_BATCH_SIZE)
MEMBERLESS = 20_000  # users read once who hold no membership; the job walked past each of them every run
FRESH = 500  # members read recently
STALE = 200  # members whose last read is older than the cutoff


def flags(url: str) -> dict[str, tuple[bool, bool]]:
    """Each user's flag, and whether the user holds a membership."""
    rows = superuser_query(
        url,
        "SELECT u.clerk_user_id, u.has_memberships, "
        "EXISTS (SELECT 1 FROM app.organization_memberships m WHERE m.user_id = u.id) FROM app.users u",
    )
    return {user: (flag, holds) for user, flag, holds in rows}


def test_the_writes_of_memberships_keep_the_flag(harness: Harness) -> None:
    """A read that finds memberships sets the flag and one that finds none clears it. Neither a refused read, nor
    an organization's deletion, nor a user's deletion leaves a user without the flag who holds a membership."""
    url, start = harness.database_url, harness.clock.now()
    tx = harness.container.kernel.transactions(PgIdentityRepository)

    def read(user: UUID, *orgs: str, seconds: int) -> bool:
        listed = [ExternalMembership(org, Role.MEMBER) for org in orgs]
        with tx.as_system() as t:
            return t.repo.replace_user_memberships(user, listed, start + timedelta(seconds=seconds))

    with tx.as_system() as t:
        alice, bob = t.repo.ensure_user("user_alice"), t.repo.ensure_user("user_bob")
    assert flags(url) == {"user_alice": (False, False), "user_bob": (False, False)}  # a new user holds nothing

    assert read(alice, "org_a", "org_b", seconds=1)
    assert read(bob, "org_a", seconds=1)
    assert flags(url) == {"user_alice": (True, True), "user_bob": (True, True)}

    assert read(alice, seconds=2)  # alice left both organizations
    assert flags(url) == {"user_alice": (False, False), "user_bob": (True, True)}  # bob's flag is his own

    assert not read(alice, "org_a", seconds=1)  # an older read is refused, and changes nothing
    assert flags(url)["user_alice"] == (False, False)

    with tx.as_system() as t:
        t.repo.mark_org_deleted("org_b")
    assert read(alice, "org_b", seconds=3)  # a read that lists only a deleted organization writes no membership
    assert flags(url)["user_alice"] == (False, False)

    assert read(alice, "org_a", "org_b", seconds=4)
    assert flags(url)["user_alice"] == (True, True)

    with tx.as_system() as t:
        t.repo.mark_org_deleted("org_a")  # the last organization of both
    # The deletion may leave a flag set, which is harmless (the job also needs a stale membership): the next read
    # clears it.
    assert {user: holds for user, (_, holds) in flags(url).items()} == {"user_alice": False, "user_bob": False}
    assert read(alice, seconds=5)
    assert flags(url)["user_alice"] == (False, False)

    assert read(bob, "org_c", seconds=5)
    assert flags(url)["user_bob"] == (True, True)
    with tx.as_system() as t:
        t.repo.remove_user_memberships(bob, start + timedelta(seconds=6))  # user.deleted
    assert flags(url)["user_bob"] == (False, False)


@pytest.fixture
def scratch_database(db: str) -> Iterator[str]:
    """An empty database of its own: the test applies the migrations itself."""
    name = f"app_scratch_{uuid.uuid4().hex[:10]}"
    superuser_query(db, f'CREATE DATABASE "{name}"')
    yield urlunparse(urlparse(db)._replace(path=f"/{name}"))
    superuser_query(
        db,
        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid()",
        (name,),
    )
    superuser_query(db, f'DROP DATABASE IF EXISTS "{name}"')


def migrate_before(url: str, version: str, directory: Path) -> None:
    """Apply the migrations numbered before ``version``, from a copy of them in ``directory``."""
    for path in sorted(migrations.repository_file("supabase", "migrations").glob("*.sql")):
        if path.name < version:
            shutil.copy(path, directory)
    migrations.migrate(url, directory)


def migrations_through(version: str, directory: Path) -> Path:
    """``directory``, made, with copies of the migrations numbered up to ``version`` and none after it."""
    directory.mkdir()
    for path in sorted(migrations.repository_file("supabase", "migrations").glob("*.sql")):
        if path.name.split("_", 1)[0] <= version:
            shutil.copy(path, directory)
    return directory


def test_the_migration_flags_the_users_who_already_hold_a_membership(scratch_database: str, tmp_path: Path) -> None:
    """Applied to a database in use: users who hold a membership then get the flag, and only they do."""
    migrate_before(scratch_database, FLAG_MIGRATION, tmp_path)
    superuser_query(
        scratch_database,
        """
        WITH users AS (
          INSERT INTO app.users (clerk_user_id) VALUES ('user_member'), ('user_memberless') RETURNING id, clerk_user_id
        ), orgs AS (
          INSERT INTO app.organizations (clerk_org_id) VALUES ('org_a') RETURNING id
        )
        INSERT INTO app.organization_memberships (org_id, user_id, role)
        SELECT orgs.id, users.id, 'member' FROM orgs, users WHERE users.clerk_user_id = 'user_member'
        """,
    )
    migrations.migrate(scratch_database)  # the flag's migrations, and any later
    assert flags(scratch_database) == {"user_member": (True, True), "user_memberless": (False, False)}


def test_the_seed_flags_the_users_it_makes_members(db: str) -> None:
    """The seed writes memberships with plain SQL, so it sets the flag itself, as the application's writes do."""
    migrations.seed(db)
    assert flags(db) == {"user_seed_alice": (True, True), "user_seed_bob": (True, True)}


def blocked_by(url: str, pid: int) -> list[int]:
    """The server processes that wait for a lock the process ``pid`` holds."""
    rows = superuser_query(url, "SELECT pid FROM pg_stat_activity WHERE %s = ANY (pg_blocking_pids(pid))", (pid,))
    return [blocked for (blocked,) in rows]


def wait_until(ready: Callable[[], bool], what: str, seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while not ready():
        assert time.monotonic() < deadline, what
        time.sleep(0.01)


# Writes of a member that the application runs while the migrations are applied, before the new code is deployed.
# Each takes a lock on app.users and then waits for the member's row: a membership read locks the row first
# (ROW SHARE on the table, repository.py's replace_user_memberships); a membership webhook ensures the user exists,
# and the job marks a user checked, with statements that write the table (ROW EXCLUSIVE).
WRITES_OF_A_MEMBER = [
    pytest.param(
        "SELECT memberships_verified_at FROM app.users WHERE id = %(id)s FOR NO KEY UPDATE", id="a membership read"
    ),
    pytest.param(
        "INSERT INTO app.users (clerk_user_id) VALUES (%(clerk)s) ON CONFLICT (clerk_user_id) DO NOTHING",
        id="a membership webhook",
    ),
    pytest.param(
        "UPDATE app.users SET memberships_checked_at = now() WHERE id = %(id)s", id="the job marks the user checked"
    ),
]


@pytest.mark.parametrize("write", WRITES_OF_A_MEMBER)
def test_a_write_of_a_member_while_the_flag_is_backfilled_ends_in_no_deadlock(
    scratch_database: str, tmp_path: Path, write: str
) -> None:
    """The backfill holds each member's row until its transaction ends, and a write of that member waits for it
    while it holds a lock on app.users. A lock on the table that the backfill's transaction asked for after that
    (an index build's SHARE, a DROP INDEX's ACCESS EXCLUSIVE) would wait for the write, which waits for the backfill:
    PostgreSQL would end one of them. Here the backfill is held once it has locked the first member (a transaction
    holds the second member's row), the write comes, and then the backfill goes on."""
    migrate_before(scratch_database, BACKFILL_MIGRATION, tmp_path)
    first, second = uuid.UUID(int=0xD001), uuid.UUID(int=0xD002)  # stored, and backfilled, in this order
    superuser_query(
        scratch_database,
        """
        WITH users AS (
          INSERT INTO app.users (id, clerk_user_id) VALUES (%s, 'user_first'), (%s, 'user_second') RETURNING id
        ), orgs AS (
          INSERT INTO app.organizations (clerk_org_id) VALUES ('org_a') RETURNING id
        )
        INSERT INTO app.organization_memberships (org_id, user_id, role) SELECT orgs.id, users.id, 'member' FROM orgs, users
        """,
        (first, second),
    )
    failures: dict[str, BaseException] = {}

    def run(name: str, work: Callable[[], object]) -> threading.Thread:
        def target() -> None:
            try:
                work()
            except BaseException as exc:  # noqa: BLE001 - reported by the assertion below
                failures[name] = exc

        thread = threading.Thread(target=target, daemon=True)
        thread.start()
        return thread

    with psycopg.connect(scratch_database) as holder, psycopg.connect(scratch_database) as writer:
        holder.execute("SELECT 1 FROM app.users WHERE id = %s FOR NO KEY UPDATE", (second,))
        migrating = run("migrations", lambda: migrations.migrate(scratch_database))
        # The runner's 5 s lock timeout starts once the backfill waits: everything until the holder lets go fits in it.
        wait_until(lambda: blocked_by(scratch_database, holder.info.backend_pid) != [], "the backfill waits", 10)
        [migration] = blocked_by(scratch_database, holder.info.backend_pid)
        writing = run(
            "write",
            lambda: (writer.execute(write, {"id": first, "clerk": "user_first"}), writer.commit()),
        )
        wait_until(
            lambda: writer.info.backend_pid in blocked_by(scratch_database, migration),
            "the write waits for the backfill's lock on the first member",
            2,
        )
        holder.rollback()  # the backfill goes on
        migrating.join(30)
        writing.join(30)
    assert not migrating.is_alive()
    assert not writing.is_alive()
    assert failures == {}, failures
    assert flags(scratch_database) == {"user_first": (True, True), "user_second": (True, True)}


def login_url(url: str, role: str, password: str) -> str:
    parsed = urlparse(url)
    return urlunparse(parsed._replace(netloc=f"{role}:{quote(password, safe='')}@{parsed.hostname}:{parsed.port}"))


@pytest.mark.parametrize("acts_as_worker", [True, False], ids=["a member of app_worker", "not a member of app_worker"])
def test_a_migration_role_that_does_not_bypass_row_level_security(
    scratch_database: str, tmp_path: Path, acts_as_worker: bool
) -> None:
    """Row-level security is forced on app.users and app.organization_memberships, so a migration role that is
    neither a superuser nor BYPASSRLS reads their rows only through the runtime roles' policies (migration 1 makes
    the role that runs it a member of both). The backfill runs as app_worker, the role that keeps the flag at
    runtime: a migration role that cannot act as app_worker gets an error, where the UPDATE alone would have
    flagged nobody and the migration would have been recorded as applied."""
    require_superuser(scratch_database)
    migrate_before(scratch_database, BACKFILL_MIGRATION, tmp_path)
    # Up to the backfill only: the role owns just the tables it touches, and a later migration (a generated module's,
    # under pnpm test:new-module) needs more than that.
    through_the_backfill = migrations_through(BACKFILL_MIGRATION, tmp_path / "through_the_backfill")
    superuser_query(
        scratch_database,
        """
        WITH users AS (
          INSERT INTO app.users (clerk_user_id) VALUES ('user_member'), ('user_memberless') RETURNING id, clerk_user_id
        ), orgs AS (
          INSERT INTO app.organizations (clerk_org_id) VALUES ('org_a') RETURNING id
        )
        INSERT INTO app.organization_memberships (org_id, user_id, role)
        SELECT orgs.id, users.id, 'member' FROM orgs, users WHERE users.clerk_user_id = 'user_member'
        """,
    )
    role, password = f"app_test_role_{uuid.uuid4().hex[:10]}", secrets.token_urlsafe(24)
    superuser_query(scratch_database, f"CREATE ROLE {role} LOGIN PASSWORD '{password}' NOSUPERUSER NOBYPASSRLS")
    try:
        for statement in (
            f"ALTER TABLE app.users OWNER TO {role}",
            f"ALTER TABLE app.organization_memberships OWNER TO {role}",
            f"ALTER TABLE public.app_schema_migrations OWNER TO {role}",
            f"GRANT USAGE, CREATE ON SCHEMA app TO {role}",  # an index is built with CREATE on its table's schema
            f"GRANT USAGE, CREATE ON SCHEMA public TO {role}",  # the runner's CREATE TABLE IF NOT EXISTS of the ledger
        ):
            superuser_query(scratch_database, statement)
        if acts_as_worker:
            superuser_query(scratch_database, f"GRANT app_worker TO {role}")
            applied = migrations.migrate(login_url(scratch_database, role, password), through_the_backfill)
            assert [name.split("_", 1)[0] for name in applied] == [BACKFILL_MIGRATION]
            assert flags(scratch_database) == {"user_member": (True, True), "user_memberless": (False, False)}
        else:
            with pytest.raises(psycopg.errors.InsufficientPrivilege, match="app_worker"):
                migrations.migrate(login_url(scratch_database, role, password), through_the_backfill)
            assert flags(scratch_database) == {"user_member": (False, True), "user_memberless": (False, False)}
            ledger = superuser_query(scratch_database, "SELECT version FROM public.app_schema_migrations")
            assert FLAG_MIGRATION in {version for (version,) in ledger}  # the ledger holds versions
            assert BACKFILL_MIGRATION not in {version for (version,) in ledger}
    finally:
        [(administrator,)] = superuser_query(scratch_database, "SELECT current_user::text")
        superuser_query(scratch_database, f'REASSIGN OWNED BY {role} TO "{administrator}"')
        superuser_query(scratch_database, f"DROP OWNED BY {role}")
        superuser_query(scratch_database, f"DROP ROLE {role}")


def rows_read(plan: dict[str, Any]) -> dict[str, int]:
    """The rows each table's scans read in an executed plan, over all their loops: returned or filtered out."""
    read: dict[str, int] = {}
    if "Relation Name" in plan:
        per_loop = plan["Actual Rows"] + plan.get("Rows Removed by Filter", 0)
        per_loop += plan.get("Rows Removed by Index Recheck", 0)
        read[plan["Relation Name"]] = round(per_loop * plan["Actual Loops"])
    for child in plan.get("Plans", []):
        for table, rows in rows_read(child).items():
            read[table] = read.get(table, 0) + rows
    return read


def shape(plan: dict[str, Any]) -> str:
    """The executed plan's nodes, for a failure message."""
    name = plan["Node Type"] + (f"({plan['Index Name']})" if "Index Name" in plan else "")
    children = ", ".join(shape(child) for child in plan.get("Plans", []))
    return f"{name}[{children}]" if children else name


def seed_members(harness: Harness, prefix: str, count: int, read_at: datetime) -> None:
    """``count`` users, each a member of one of ten organizations, read at ``read_at`` through the repository's own
    write (which sets the flag), one second apart."""
    with harness.container.kernel.transactions(PgIdentityRepository).as_system() as t:
        for n in range(count):
            user = t.repo.ensure_user(f"{prefix}_{n}")
            listed = [ExternalMembership(f"org_{n % 10}", Role.MEMBER)]
            assert t.repo.replace_user_memberships(user, listed, read_at + timedelta(seconds=n))


def run_explained(harness: Harness, stale: int) -> tuple[dict[str, Any], list[str]]:
    """MEMBERLESS users read a month ago who hold no membership, ``stale`` members read two days ago, and FRESH
    members read an hour ago; then the executed plan of the job's statement, as the worker runs it, and the users
    it takes."""
    url, now = harness.database_url, harness.clock.now()
    cutoff = now - timedelta(days=1)
    superuser_query(  # each read once, before any member, and in no organization
        url,
        "INSERT INTO app.users (clerk_user_id, memberships_verified_at) "
        "SELECT 'user_memberless_' || g, %s + make_interval(secs => g) FROM generate_series(1, %s) AS g",
        (now - timedelta(days=30), MEMBERLESS),
    )
    seed_members(harness, "user_stale", stale, cutoff - timedelta(days=1))
    seed_members(harness, "user_fresh", FRESH, now - timedelta(hours=1))
    superuser_query(url, "ANALYZE app.users")
    superuser_query(url, "ANALYZE app.organization_memberships")

    def batch(conn: psycopg.Connection) -> list[tuple[UUID, str]]:
        return PgIdentityRepository(conn).list_users_with_stale_memberships(cutoff, BATCH)

    ((query, params),) = sent_statements(batch)
    with harness.container.kernel.transactions(lambda conn: conn).as_system() as t:
        [(explained,)] = t.repo.execute("EXPLAIN (ANALYZE, FORMAT JSON) " + query, params).fetchall()
        taken = batch(t.repo)
    return explained[0]["Plan"], sorted(external for _, external in taken)


def test_a_run_reads_none_of_the_users_who_hold_no_membership(harness: Harness) -> None:
    """They all come first in the job's order, and the job used to walk past every one of them, each run, before
    it found a stale membership. With this few members the plan reads them all; with many more, it walks
    users_memberships_reconcile_live_idx and stops after one batch."""
    plan, taken = run_explained(harness, STALE)
    assert taken == sorted(f"user_stale_{n}" for n in range(BATCH))  # the least recently read first
    read = rows_read(plan)
    assert read.get("users", 0) <= STALE + FRESH, (read, shape(plan))


def test_a_run_when_nothing_is_stale_reads_at_most_a_batch(harness: Harness) -> None:
    """organization_memberships_verified_idx shows that no membership is stale, where the job used to read every
    membership. Its cost is on the write side: every refresh changes verified_at, so no update of a membership is
    heap-only any more (measured, and put to the owner, in ADR-0005's open questions)."""
    plan, taken = run_explained(harness, 0)
    assert taken == []
    read = rows_read(plan)
    assert sum(read.values()) <= BATCH, (read, shape(plan))
