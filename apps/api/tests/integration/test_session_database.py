"""The database of a test session (tests/conftest.py): sessions create and migrate theirs one at a time, a session that
cannot migrate its database drops it, and the cleanup after each database test (the ``db`` fixture) empties every table
in schema app, read from the catalog, so a table a module adds is emptied without a list to keep up to date."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path

import psycopg
import pytest
from psycopg import sql

import tests.conftest as shared
from tests.conftest import (
    _SESSION_MIGRATION_LOCK,
    TransactionLeftOpenError,
    _admin_url,
    _Cleaner,
    app_tables,
    superuser_query,
)
from tests.waiting import wait_until

pytestmark = pytest.mark.db

API_DIR = Path(__file__).resolve().parents[2]
PROBE_CONFTEST = "from tests.conftest import database_url, db, pytest_addoption  # noqa: F401\n"
PROBE_TEST = "def test_with_a_database(db):\n    assert db\n"
WAITING_FOR_THE_LOCK = """
SELECT count(*) FROM pg_locks AS lock JOIN pg_stat_activity AS session ON session.pid = lock.pid
WHERE lock.locktype = 'advisory' AND NOT lock.granted AND session.application_name = %s
"""

# The probe's migration only checks, over a connection of its own, that the session holds the lock at that moment. libpq
# names every connection of the probe after PGAPPNAME.
PROBE_CONFTEST_LOCK_HELD = '''
import os

import psycopg

import tests.conftest as shared
from tests.conftest import database_url, db, pytest_addoption  # noqa: F401

HOLDING_THE_LOCK = """
SELECT count(*) FROM pg_locks AS lock JOIN pg_stat_activity AS session ON session.pid = lock.pid
WHERE lock.locktype = 'advisory' AND lock.granted AND session.application_name = %s
"""


def migrate_while_checking_the_lock(url):
    with psycopg.connect(shared._admin_url(), autocommit=True) as other:
        held = other.execute(HOLDING_THE_LOCK, (os.environ["PGAPPNAME"],)).fetchall()
    assert held == [(1,)], f"the session migrated its database without holding the lock: {held}"


shared.migrations.migrate = migrate_while_checking_the_lock
'''

# The probe's migration notes the name of the database it was given, then fails.
PROBE_CONFTEST_MIGRATION_FAILS = """
import os
from pathlib import Path
from urllib.parse import urlparse

import tests.conftest as shared
from tests.conftest import database_url, db, pytest_addoption  # noqa: F401


def a_migration_that_fails(url):
    Path(os.environ["PROBE_DATABASE"]).write_text(urlparse(url).path.lstrip("/"))
    raise RuntimeError("the probe's migration failed")


shared.migrations.migrate = a_migration_that_fails
"""


def run_probe(tmp_path: Path, conftest: str, *options: str, env: dict[str, str]) -> tuple[int, str]:
    """Run PROBE_TEST in a pytest session of its own, with the session fixtures of tests/conftest.py as ``conftest``
    changes them: its exit status and its output."""
    (tmp_path / "conftest.py").write_text(conftest)
    (tmp_path / "test_probe.py").write_text(PROBE_TEST)
    result = subprocess.run(  # noqa: S603 - fixed arguments, our own interpreter
        [
            sys.executable,
            "-m",
            "pytest",
            "-p",
            "no:cacheprovider",
            "-c",
            str(API_DIR / "pyproject.toml"),
            *options,
            str(tmp_path / "test_probe.py"),
        ],
        cwd=API_DIR,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    return result.returncode, result.stdout + result.stderr


@pytest.mark.usefixtures("database_url")  # skipped, or the run ended, like any database test when the server is down
def test_sessions_create_and_migrate_their_databases_one_at_a_time(tmp_path: Path) -> None:
    """Roles belong to the whole server: parallel workers on an empty one (CI) would race to create app_api. While one
    session holds the lock, another waits for it before it creates its database, then goes on."""
    (tmp_path / "conftest.py").write_text(PROBE_CONFTEST)
    (tmp_path / "test_probe.py").write_text(PROBE_TEST)
    name = f"lock-probe-{uuid.uuid4().hex[:8]}"  # libpq names the probe's connections after PGAPPNAME
    with psycopg.connect(_admin_url(), autocommit=True) as holder:
        holder.execute(_SESSION_MIGRATION_LOCK)
        probe = subprocess.Popen(  # noqa: S603 - fixed arguments, our own interpreter
            [
                sys.executable,
                "-m",
                "pytest",
                "-p",
                "no:cacheprovider",
                "-c",
                str(API_DIR / "pyproject.toml"),
                "--require-db",
                "-q",
                str(tmp_path / "test_probe.py"),
            ],
            cwd=API_DIR,
            env={**os.environ, "PGAPPNAME": name},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        try:
            wait_until(
                lambda: holder.execute(WAITING_FOR_THE_LOCK, (name,)).fetchall() == [(1,)],
                "the second session did not wait for the lock",
                seconds=60,
            )
        except BaseException:
            probe.kill()  # the failure says what went wrong; the probe's own run would only make it wait
            raise
        finally:
            try:
                holder.execute("SELECT pg_advisory_unlock_all()")
            finally:
                try:
                    output, _ = probe.communicate(timeout=180)
                finally:
                    probe.kill()  # a no-op once it has exited
    assert probe.returncode == 0, output
    assert "1 passed" in output


@pytest.mark.usefixtures("database_url")
def test_a_session_holds_the_lock_until_its_database_is_migrated(tmp_path: Path) -> None:
    """The race the lock prevents is inside the migration, which creates the roles: a lock released once the database
    exists would let two sessions migrate at once, and the test above, which only shows a second session waiting for
    the lock, would still pass."""
    status, output = run_probe(
        tmp_path,
        PROBE_CONFTEST_LOCK_HELD,
        "--require-db",
        "-q",
        env={**os.environ, "PGAPPNAME": f"lock-held-{uuid.uuid4().hex[:8]}"},
    )
    assert status == 0, output
    assert "1 passed" in output, output


@pytest.mark.usefixtures("database_url")
def test_a_session_whose_migration_fails_drops_the_database_it_created(tmp_path: Path) -> None:
    """A fixture that raises before it yields never reaches its teardown, so the database it created would stay on the
    server: one more for each worker of each run whose migration fails."""
    noted = tmp_path / "database"
    status, output = run_probe(
        tmp_path,
        PROBE_CONFTEST_MIGRATION_FAILS,
        "--require-db",
        "-q",
        "--tb=line",
        env={**os.environ, "PROBE_DATABASE": str(noted)},
    )
    assert noted.exists(), output  # the probe created its database and got as far as migrating it
    name = noted.read_text()
    assert re.fullmatch(r"app_test_[0-9a-f]{10}", name), name
    try:
        assert status == 1, output
        assert "RuntimeError: the probe's migration failed" in output, output
        with psycopg.connect(_admin_url(), autocommit=True) as conn:
            left = conn.execute("SELECT count(*) FROM pg_database WHERE datname = %s", (name,)).fetchall()
        assert left == [(0,)], f"the probe left its database {name} on the server"
    finally:
        with psycopg.connect(_admin_url(), autocommit=True) as conn:  # nothing is left behind, even when this fails
            conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))


@pytest.mark.usefixtures("database_url")
def test_an_error_once_the_server_answered_fails_the_database_tests_instead_of_skipping_them(tmp_path: Path) -> None:
    """Only a server that cannot be reached lets a local run skip the database tests. Once it has answered, an error
    while the session takes its lock or creates its database is a failure: a skip would pass a run that tested nothing,
    and "start it with pnpm db:up" would send the developer to the wrong fix. The probe's server ends the session at
    the lock statement, and nothing requires the database (no CI, TEST_DATABASE_URL or --require-db)."""
    environment = {key: value for key, value in os.environ.items() if key not in ("CI", "TEST_DATABASE_URL")}
    status, output = run_probe(
        tmp_path,
        "import os\n\n"
        "import tests.conftest as shared\n"
        "from tests.conftest import database_url, db, pytest_addoption  # noqa: F401\n\n"
        'shared.DEFAULT_TEST_DATABASE_URL = os.environ["PROBE_ADMIN_URL"]\n'
        'shared._SESSION_MIGRATION_LOCK = "SELECT pg_terminate_backend(pg_backend_pid())"\n',
        "-q",
        "-rs",
        "--tb=short",  # the fixture's source, which names `pnpm db:up` itself, stays out of the output
        env={**environment, "PROBE_ADMIN_URL": _admin_url()},
    )
    assert status == 1, output
    assert "1 error" in output, output
    assert "terminating connection due to administrator command" in output, output
    assert "skipped" not in output, output
    assert shared.DATABASE_UNAVAILABLE not in output, output  # the skip's reason, which -rs would print


def test_the_cleanup_empties_a_table_a_module_adds_and_numbers_its_rows_from_1_again(database_url: str) -> None:
    table = sql.Identifier("app", f"cleanup_probe_{uuid.uuid4().hex[:8]}")
    cleaner = _Cleaner(database_url)
    with psycopg.connect(database_url, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE TABLE {} (id bigint GENERATED ALWAYS AS IDENTITY, note text)").format(table))
        try:
            conn.execute(sql.SQL("INSERT INTO {} (note) VALUES ('one'), ('two')").format(table))
            cleaner.clean()
            assert conn.execute(sql.SQL("SELECT count(*) FROM {}").format(table)).fetchall() == [(0,)]
            conn.execute(sql.SQL("INSERT INTO {} (note) VALUES ('again')").format(table))
            assert conn.execute(sql.SQL("SELECT id FROM {}").format(table)).fetchall() == [(1,)]
        finally:
            cleaner.close()
            conn.execute(sql.SQL("DROP TABLE {}").format(table))


def test_a_table_whose_rows_a_migration_seeds_can_be_kept(database_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shared, "KEEP_ROWS", ("users",))
    with psycopg.connect(database_url) as conn:
        tables = app_tables(conn)
    assert "users" not in tables
    assert {"organizations", "projects", "audit_log", "outbox"} <= set(tables)


def test_the_cleanup_connects_again_when_a_test_ended_its_connection(database_url: str) -> None:
    """Tests of database faults end every connection to their database; the next cleanup must still run."""
    cleaner = _Cleaner(database_url)
    try:
        cleaner.clean()
        assert cleaner.conn is not None
        ended = cleaner.conn.info.backend_pid
        # The timeout makes the call wait until the server process has exited.
        assert superuser_query(database_url, "SELECT pg_terminate_backend(%s, 5000)", (ended,)) == [(True,)]
        cleaner.clean()
        assert cleaner.conn is not None
        assert cleaner.conn.info.backend_pid != ended
    finally:
        cleaner.close()


def test_a_cleanup_that_fails_again_once_connected_again_fails_the_test(
    database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cleaner connects again once. When the cleanup fails a second time, the error reaches the test, which fails:
    passed over, it would let the next test start with this one's rows. Here every reading of the tables fails as a
    connection the server ended would."""
    cleaner = _Cleaner(database_url)
    attempts: list[int] = []

    def connection_lost(conn: psycopg.Connection[object]) -> list[str]:
        attempts.append(conn.info.backend_pid)
        raise psycopg.OperationalError("the server closed the connection")

    monkeypatch.setattr(shared, "app_tables", connection_lost)
    try:
        with pytest.raises(psycopg.OperationalError, match="closed the connection"):
            cleaner.clean()
        assert len(set(attempts)) == 2  # one attempt on each of two connections
        assert cleaner.conn is None  # the connection it gave up on is closed
    finally:
        cleaner.close()


def test_a_transaction_a_test_left_open_is_ended_and_fails_that_test(database_url: str) -> None:
    """A transaction a test leaves open (a request scope it began and never ended) keeps locks the TRUNCATE needs: the
    cleanup used to wait for them for good, and the whole session with it. It waits at most its ``lock_wait``, then
    ends the session holding them, empties the tables, and fails the test; the next cleanup has nothing to wait for."""
    table = sql.Identifier("app", f"cleanup_probe_{uuid.uuid4().hex[:8]}")
    cleaner = _Cleaner(database_url, lock_wait="200ms")
    with psycopg.connect(database_url, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE TABLE {} (note text)").format(table))
        conn.execute(sql.SQL("INSERT INTO {} (note) VALUES ('committed')").format(table))
        left_open = psycopg.connect(database_url)
        try:
            left_open.execute(sql.SQL("INSERT INTO {} (note) VALUES ('never committed')").format(table))
            finished, error, _ = finishes_within(10, cleaner.clean)
            assert finished, "the cleanup waited for the open transaction instead of ending it"
            assert isinstance(error, TransactionLeftOpenError), repr(error)
            assert "1 session(s)" in str(error)
            with pytest.raises(psycopg.OperationalError):
                left_open.execute("SELECT 1")  # its session was ended
            assert conn.execute(sql.SQL("SELECT count(*) FROM {}").format(table)).fetchall() == [(0,)]
            cleaner.clean()
        finally:
            left_open.close()  # ends the transaction if the cleanup did not, so the DROP below cannot wait for it
            cleaner.close()
            conn.execute(sql.SQL("DROP TABLE {}").format(table))


def finishes_within(seconds: float, fn: Callable[[], object]) -> tuple[bool, BaseException | None, float]:
    """Run ``fn`` in a thread; report whether it finished in time, its exception, and the elapsed time."""
    outcome: dict[str, BaseException] = {}

    def run() -> None:
        try:
            fn()
        except BaseException as exc:  # noqa: BLE001 - reported to the test
            outcome["error"] = exc

    started = time.monotonic()
    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(seconds)
    return not worker.is_alive(), outcome.get("error"), time.monotonic() - started


def test_every_database_a_test_makes_is_dropped_with_force() -> None:
    """A plain drop needs the connections ended first, and PostgreSQL refuses to end an autovacuum worker for an
    administrator that is no superuser, as on Supabase's image: a run whose tests had all passed failed now and then
    while it cleaned up. FORCE ends the worker for any owner of the database."""
    drop = "DROP DATABASE" + " IF EXISTS"  # in two parts, so that this line is not one of them
    lines = [
        (f"{path.relative_to(API_DIR)}:{number}", line)
        for path in sorted((API_DIR / "tests").rglob("*.py"))
        for number, line in enumerate(path.read_text().splitlines(), 1)
        if drop in line
    ]
    assert len(lines) > 5, "no test drops a database any more: does this one still find them?"
    assert [where for where, line in lines if "(FORCE)" not in line] == []
