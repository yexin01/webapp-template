"""Database maintenance commands: production-targeting guards (ENV-05), a migration runner that is
safe to point at a pooled, busy database (MIG-01), and the plan that shows what it would do and the two states it
refuses beyond a checksum mismatch: a database the Supabase CLI migrated, and a migration that names an INVALID index."""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlparse, urlunparse

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from app import cli
from app.kernel.infrastructure import migrations
from app.kernel.infrastructure.config import DatabaseSettings
from tests.conftest import grant_to_administrator, superuser_query
from tests.lock_waits import wait_for_lock_wait

pytestmark = pytest.mark.db

API_DIR = Path(__file__).resolve().parents[2]
UNREACHABLE_LOCAL_URL = "postgresql://u:p@127.0.0.1:1/none"  # local, so only APP_ENV or --yes can stop a reset


@pytest.fixture
def maintenance_env(monkeypatch: pytest.MonkeyPatch, db: str) -> str:
    monkeypatch.setitem(DatabaseSettings.model_config, "env_file", None)  # never the developer's .env
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("DATABASE_URL", db)
    return db


def seeded_users(url: str) -> int:
    return int(superuser_query(url, "SELECT count(*) FROM app.users")[0][0])


def test_seed_needs_explicit_confirmation(maintenance_env: str) -> None:
    assert cli.main(["seed"]) == 2
    assert seeded_users(maintenance_env) == 0
    assert cli.main(["seed", "--yes"]) == 0
    assert seeded_users(maintenance_env) > 0


def test_reset_needs_explicit_confirmation(maintenance_env: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", UNREACHABLE_LOCAL_URL)
    assert cli.main(["reset", "--seed"]) == 2  # refused before connecting


def test_seed_and_reset_need_app_env_set_explicitly(maintenance_env: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """An unset APP_ENV is not taken to mean local: a shell with a tunnelled DATABASE_URL must not pass."""
    monkeypatch.delenv("APP_ENV")
    assert cli.main(["seed", "--yes"]) == 1
    assert seeded_users(maintenance_env) == 0
    monkeypatch.setenv("DATABASE_URL", UNREACHABLE_LOCAL_URL)
    assert cli.main(["reset", "--yes"]) == 1


@pytest.mark.parametrize(
    "url",
    [
        "postgresql:///app?host=/var/run/postgresql",
        "postgresql:///app?host=/run/postgresql",
        "postgresql:///app?host=/tmp",
        "postgresql:///app?host=/private/tmp/",
    ],
)
def test_unix_sockets_in_well_known_local_directories_are_local(url: str) -> None:
    assert migrations.is_local_database(url)


@pytest.mark.parametrize(
    "url",
    [
        # The Cloud SQL Auth Proxy serves a remote database on a local socket.
        "postgresql:///app?host=/cloudsql/project:region:production",
        "postgresql:///app?host=/tmp/cloudsql/project:region:production",
        "postgresql:///app?host=/var/run/postgresql/../../cloudsql/project:region:production",
        "postgresql://u:p@localhost/app?host=/srv/sockets",
    ],
)
def test_other_unix_sockets_are_not_local(url: str) -> None:
    assert not migrations.is_local_database(url)


def test_a_socket_from_the_environment_counts_too(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PGHOST", "/cloudsql/project:region:production")
    assert not migrations.is_local_database("postgresql:///app")


# -- Migration runner --------------------------------------------------------------


@pytest.fixture
def scratch_url(db: str) -> Iterator[str]:
    """An empty database of its own: these tests apply their own migrations."""
    name = f"app_scratch_{uuid.uuid4().hex[:10]}"
    superuser_query(db, f'CREATE DATABASE "{name}"')
    yield urlunparse(urlparse(db)._replace(path=f"/{name}"))
    superuser_query(db, f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def run_migrate_command(url: str, *options: str) -> subprocess.CompletedProcess[str]:
    """``python -m app.cli migrate`` in a process of its own, configured by ``url`` alone (never the developer's .env)."""
    env = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONDONTWRITEBYTECODE": "1",
        "DATABASE_URL": url,
        "MIGRATION_DATABASE_URL": url,
    }
    return subprocess.run(  # noqa: S603 - this interpreter, the CLI module, and the options a test passes
        [sys.executable, "-m", "app.cli", "migrate", *options],
        cwd=API_DIR,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def test_the_migrate_command_applies_every_migration_to_an_empty_database_and_then_nothing(scratch_url: str) -> None:
    """MIG-03: what CI used to run as a step, ``pnpm db:migrate`` twice against an empty database, so that
    ``pnpm verify`` covers it too. The first run applies every migration; the second applies none and says so."""
    expected = [migration.path.name for migration in migrations.discover()]
    assert len(expected) >= 10
    first = run_migrate_command(scratch_url)
    assert first.returncode == 0, first.stderr[-2000:]
    assert json.loads(first.stdout) == {"applied": expected}
    second = run_migrate_command(scratch_url)
    assert second.returncode == 0, second.stderr[-2000:]
    assert json.loads(second.stdout) == {"applied": []}
    assert superuser_query(scratch_url, "SELECT count(*) FROM public.app_schema_migrations") == [(len(expected),)]


def test_the_runner_works_through_a_transaction_mode_pooler(db: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """No server-side prepared statements (a transaction-mode pooler does not support them), and a connect timeout."""
    seen: list[dict[str, Any]] = []
    connect = psycopg.connect

    def spy(*args: Any, **kwargs: Any) -> psycopg.Connection[Any]:
        conn = connect(*args, **kwargs)
        close = conn.close

        def inspect_then_close() -> None:
            if not conn.closed:
                prepared = conn.execute("SELECT count(*) FROM pg_prepared_statements").fetchone()
                seen.append({"prepared": prepared[0] if prepared else None, **conn.info.get_parameters()})
            close()

        conn.close = inspect_then_close  # type: ignore[method-assign]
        return conn

    monkeypatch.setattr(psycopg, "connect", spy)
    migrations.migrate(db)  # already applied: every migration repeats the same ledger queries
    assert len(migrations.discover()) >= 5  # enough repeats to reach psycopg's default prepare threshold
    assert [(s["prepared"], s["connect_timeout"]) for s in seen] == [(0, "10")]


def _write(directory: Path, name: str, sql: str) -> None:
    (directory / name).write_text(sql, encoding="utf-8")


def test_a_long_migration_is_not_cut_short_by_the_database_s_statement_timeout(
    scratch_url: str, tmp_path: Path
) -> None:
    """A host may give every session a statement timeout (Supabase caps its migration role at two minutes), and an
    index build or a backfill on a large table may run past it: the runner lifts it for its own transactions."""
    name = urlparse(scratch_url).path.removeprefix("/")
    superuser_query(scratch_url, f"ALTER DATABASE \"{name}\" SET statement_timeout = '1s'")
    _write(tmp_path, "1_slow.sql", "SELECT pg_sleep(1.5); CREATE TABLE public.probe (id int);")
    assert migrations.migrate(scratch_url, tmp_path) == ["1_slow.sql"]
    with psycopg.connect(scratch_url) as conn:  # and only for them: the database keeps its setting
        assert conn.execute("SHOW statement_timeout").fetchone() == ("1s",)


def test_a_migration_that_fails_is_named_and_the_ones_before_it_stay(scratch_url: str, tmp_path: Path) -> None:
    """PostgreSQL's error names the statement, never the file: an operator reading a deploy log needs both."""
    _write(tmp_path, "1_first.sql", "CREATE TABLE public.probe (id int);")
    _write(tmp_path, "2_broken.sql", "ALTER TABLE public.probe ADD COLUMN x int; SELECT 1 / 0;")
    with pytest.raises(psycopg.errors.DivisionByZero) as excinfo:
        migrations.migrate(scratch_url, tmp_path)
    assert excinfo.value.__notes__ == [
        "While applying 2_broken.sql. The files before it are applied; `migrate --plan` lists what is left."
    ]
    assert migrations.plan(scratch_url, tmp_path).pending == ("2_broken.sql",)


def test_a_migration_waiting_for_a_table_lock_gives_up(
    scratch_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A migration blocked by running traffic fails after the lock timeout, instead of queueing
    every later query on the table behind its exclusive lock."""
    monkeypatch.setattr(migrations, "_LOCK_TIMEOUT", "200ms")
    _write(tmp_path, "1_probe.sql", "CREATE TABLE public.probe (id int);")
    migrations.migrate(scratch_url, tmp_path)
    in_force = "DO $$ BEGIN ASSERT current_setting('lock_timeout') = '200ms'; END $$;"
    _write(tmp_path, "2_alter.sql", f"{in_force} ALTER TABLE public.probe ADD COLUMN x int;")
    outcome: dict[str, BaseException] = {}

    def run() -> None:
        try:
            migrations.migrate(scratch_url, tmp_path)
        except BaseException as exc:  # noqa: BLE001 - reported to the test
            outcome["error"] = exc

    with psycopg.connect(scratch_url) as traffic:
        traffic.execute("SELECT * FROM public.probe")  # an open transaction holds a lock on the table
        runner = threading.Thread(target=run, daemon=True)
        runner.start()
        runner.join(30)
        finished = not runner.is_alive()
    runner.join(10)
    assert finished, "the migration waited for the lock past the lock timeout"
    assert isinstance(outcome.get("error"), psycopg.errors.LockNotAvailable), outcome
    applied = superuser_query(scratch_url, "SELECT version FROM public.app_schema_migrations ORDER BY version")
    assert applied == [("1",)]


def test_a_concurrent_run_still_waits_for_the_migration_lock(
    scratch_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The lock timeout covers migration statements only; a second run waits for the first as long as it takes."""
    monkeypatch.setattr(migrations, "_LOCK_TIMEOUT", "200ms")
    _write(tmp_path, "1_probe.sql", "CREATE TABLE public.probe (id int);")
    applied: list[list[str]] = []
    errors: list[BaseException] = []

    def run() -> None:
        try:
            applied.append(migrations.migrate(scratch_url, tmp_path))
        except BaseException as exc:  # noqa: BLE001 - reported to the test
            errors.append(exc)

    with psycopg.connect(scratch_url) as first_run:
        first_run.execute(migrations._LOCK)  # another run holds the migration lock
        runner = threading.Thread(target=run, daemon=True)
        runner.start()
        wait_for_lock_wait(scratch_url)  # the runner is queued behind that lock, not still starting up
        runner.join(0.6)  # and stays there for three times the lock timeout: it ends early only if the timeout cut in
        assert runner.is_alive()
    runner.join(10)
    assert errors == []
    assert applied == [["1_probe.sql"]]


def test_a_run_started_during_another_waits_at_every_migration(
    scratch_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The second run waits for the lock at the ledger and again at each migration, which the runs
    take one at a time: no wait may be cut short by the lock timeout, and each migration is applied
    once, in order, by whichever run takes its lock first."""
    monkeypatch.setattr(migrations, "_LOCK_TIMEOUT", "200ms")
    _write(tmp_path, "1_slow.sql", "SELECT pg_sleep(1);")
    _write(tmp_path, "2_slow.sql", "SELECT pg_sleep(1);")
    outcome: dict[str, Any] = {}

    def run(name: str) -> None:
        try:
            outcome[name] = migrations.migrate(scratch_url, tmp_path)
        except BaseException as exc:  # noqa: BLE001 - reported to the test
            outcome[name] = exc

    first = threading.Thread(target=run, args=("first",), daemon=True)
    first.start()
    give_up = time.monotonic() + 10
    in_first_migration = (
        "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND state = 'active' AND query = %s"
    )
    while not superuser_query(scratch_url, in_first_migration, ("SELECT pg_sleep(1);",))[0][0]:
        assert time.monotonic() < give_up, "the first run never started its first migration"
        time.sleep(0.01)
    second = threading.Thread(target=run, args=("second",), daemon=True)
    second.start()
    first.join(15)
    second.join(15)
    assert set(outcome) == {"first", "second"}, "a run did not finish"
    assert not any(isinstance(result, BaseException) for result in outcome.values()), outcome
    assert outcome["first"][:1] == ["1_slow.sql"]  # it was inside that migration when the second run started
    assert outcome["first"] + outcome["second"] == ["1_slow.sql", "2_slow.sql"]


LINE_ENDINGS = {"LF": b"\n", "CRLF": b"\r\n"}
PROBE_SQL = b"CREATE TABLE public.probe (id int);\n-- a second line\n"


@pytest.mark.parametrize(("applied", "now"), [("LF", "CRLF"), ("CRLF", "LF")])
def test_a_migration_whose_line_endings_changed_is_not_reported_as_edited(
    scratch_url: str, tmp_path: Path, applied: str, now: str
) -> None:
    """The ledger holds a checksum of the file's bytes, so a checkout that converts LF to CRLF (or back) changes it
    for text that did not change. Telling the owner to create a new migration would be the wrong advice."""
    path = tmp_path / "1_probe.sql"
    path.write_bytes(PROBE_SQL.replace(b"\n", LINE_ENDINGS[applied]))
    assert migrations.migrate(scratch_url, tmp_path) == ["1_probe.sql"]
    path.write_bytes(PROBE_SQL.replace(b"\n", LINE_ENDINGS[now]))
    current = migrations.discover(tmp_path)[0].checksum
    with pytest.raises(migrations.MigrationError) as raised:
        migrations.migrate(scratch_url, tmp_path)
    message = str(raised.value)
    assert f"line endings changed since it was applied with {applied}" in message
    assert "1_probe.sql" in message
    assert current in message  # what to set the ledger to, to keep the new ones
    assert "modified after being applied" not in message
    assert "Create a new migration" not in message
    path.write_bytes(PROBE_SQL.replace(b"\n", LINE_ENDINGS[applied]))
    assert migrations.migrate(scratch_url, tmp_path) == []  # restoring them is the fix


@pytest.mark.parametrize("ending", ["LF", "CRLF"])
def test_a_migration_whose_text_changed_is_still_reported_as_edited(
    scratch_url: str, tmp_path: Path, ending: str
) -> None:
    """Changed line endings are not an excuse: the text changed too, so a new migration is the advice."""
    path = tmp_path / "1_probe.sql"
    path.write_bytes(PROBE_SQL)
    migrations.migrate(scratch_url, tmp_path)
    path.write_bytes(PROBE_SQL.replace(b"id int", b"id bigint").replace(b"\n", LINE_ENDINGS[ending]))
    with pytest.raises(migrations.MigrationError, match="modified after being applied") as raised:
        migrations.migrate(scratch_url, tmp_path)
    assert "line endings" not in str(raised.value)
    assert "Create a new migration" in str(raised.value)


# -- The plan, and the two states migrate refuses ----------------------------------------------------------------
#
# ``migrate --plan`` and ``migrate`` ask the same questions of each file, so the plan's problems are the messages
# ``migrate`` raises: each scenario below is a state that makes ``migrate`` refuse, and the tests that take every
# scenario check that the plan reports exactly that, and that the command exits 1 where ``migrate`` does.

CLI_LEDGER = "supabase_migrations.schema_migrations"
INVALID_INDEX = "dup_probe_v"
SQL_PROBE = "CREATE TABLE public.probe (id int);"


def ledger_versions(url: str) -> list[str]:
    return [version for (version,) in superuser_query(url, "SELECT version FROM public.app_schema_migrations")]


def relations(url: str) -> list[tuple[Any, ...]]:
    """Every relation outside the system schemas: what a command that creates and changes nothing leaves as it was."""
    return superuser_query(
        url,
        "SELECT n.nspname::text, c.relname::text FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname !~ '^(pg_|information_schema$)' ORDER BY 1, 2",
    )


def make_cli_ledger(url: str, versions: Sequence[str]) -> None:
    """The ledger ``supabase db push`` keeps (with the columns the CLI creates), listing ``versions``."""
    superuser_query(
        url,
        "CREATE SCHEMA supabase_migrations; "
        f"CREATE TABLE {CLI_LEDGER} (version text NOT NULL PRIMARY KEY, statements text[], name text)",
    )
    for version in versions:
        superuser_query(url, f"INSERT INTO {CLI_LEDGER} (version) VALUES (%s)", (version,))


def make_invalid_index(url: str) -> None:
    """Leave ``app.dup_probe_v`` INVALID, as a failed manual ``CREATE UNIQUE INDEX CONCURRENTLY`` over duplicate rows
    does (the build docs/operations.md prescribes for a large table), and show that PostgreSQL marks it so."""
    superuser_query(url, "CREATE SCHEMA IF NOT EXISTS app")
    superuser_query(url, "CREATE TABLE app.dup_probe (v int)")
    superuser_query(url, "INSERT INTO app.dup_probe VALUES (1), (1)")
    with pytest.raises(psycopg.errors.UniqueViolation):
        superuser_query(url, f"CREATE UNIQUE INDEX CONCURRENTLY {INVALID_INDEX} ON app.dup_probe (v)")
    valid = superuser_query(
        url, "SELECT indisvalid FROM pg_index WHERE indexrelid = %s::regclass", (f"app.{INVALID_INDEX}",)
    )
    assert valid == [(False,)]


@contextmanager
def scratch_role(url: str) -> Iterator[str]:
    """A uniquely named role: roles belong to the whole server, which other test sessions share."""
    role = f"app_test_role_{uuid.uuid4().hex[:10]}"
    superuser_query(url, f"CREATE ROLE {role} NOLOGIN")
    try:
        grant_to_administrator(url, role)  # so a session can switch to it
        yield role
    finally:
        superuser_query(url, f"DROP OWNED BY {role}")  # what it came to own in this database
        superuser_query(url, f"DROP ROLE {role}")


def as_role(url: str, role: str) -> str:
    """``url`` with every session switched to ``role`` as it connects (libpq's ``options``, PostgreSQL's ``role``)."""
    return make_conninfo(url, options=f"-c role={role}")


@pytest.fixture
def cli_on_scratch(monkeypatch: pytest.MonkeyPatch, scratch_url: str, tmp_path: Path) -> Path:
    """The CLI, in this process, aimed at the scratch database and at ``tmp_path`` instead of supabase/migrations."""
    monkeypatch.setitem(DatabaseSettings.model_config, "env_file", None)  # never the developer's .env
    monkeypatch.delenv("MIGRATION_DATABASE_URL", raising=False)
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("DATABASE_URL", scratch_url)
    monkeypatch.setattr(migrations, "repository_file", lambda *parts: tmp_path)
    return tmp_path


def edited_after_it_was_applied(url: str, directory: Path) -> None:
    _write(directory, "1_probe.sql", SQL_PROBE)
    migrations.migrate(url, directory)
    _write(directory, "1_probe.sql", "CREATE TABLE public.probe (id bigint);")


def line_endings_changed_after_it_was_applied(url: str, directory: Path) -> None:
    (directory / "1_probe.sql").write_bytes(PROBE_SQL)
    migrations.migrate(url, directory)
    (directory / "1_probe.sql").write_bytes(PROBE_SQL.replace(b"\n", b"\r\n"))


def numbered_before_the_latest_applied(url: str, directory: Path) -> None:
    _write(directory, "2_probe.sql", SQL_PROBE)
    migrations.migrate(url, directory)
    _write(directory, "1_early.sql", "SELECT 1;")


def numbered_before_one_this_run_applies_first(url: str, directory: Path) -> None:
    """Sorted by name, ``10_late.sql`` comes before ``9_early.sql``, which migrate then finds numbered before it."""
    _write(directory, "10_late.sql", "SELECT 1;")
    _write(directory, "9_early.sql", "SELECT 1;")


def migrated_by_the_supabase_cli(url: str, directory: Path) -> None:
    _write(directory, "1_probe.sql", SQL_PROBE)
    make_cli_ledger(url, ["1"])


def names_an_invalid_index(url: str, directory: Path) -> None:
    make_invalid_index(url)
    _write(directory, "1_probe.sql", f"CREATE INDEX IF NOT EXISTS {INVALID_INDEX} ON app.dup_probe (v);")


REFUSED_STATES: list[Callable[[str, Path], None]] = [
    edited_after_it_was_applied,
    line_endings_changed_after_it_was_applied,
    numbered_before_the_latest_applied,
    numbered_before_one_this_run_applies_first,
    migrated_by_the_supabase_cli,
    names_an_invalid_index,
]
STATE_IDS = [state.__name__ for state in REFUSED_STATES]


def test_a_plan_of_an_empty_database_lists_every_migration_and_creates_nothing(scratch_url: str) -> None:
    expected = tuple(migration.path.name for migration in migrations.discover())
    planned = migrations.plan(scratch_url)
    assert (planned.applied, planned.pending, planned.problems, planned.orphans) == (0, expected, (), ())
    assert (planned.invalid_indexes, planned.cli_ledger, planned.cli_overlap) == ((), "absent", ())
    assert relations(scratch_url) == []  # not even the ledger: it does not exist, so nothing in it is pending to read


def test_a_plan_lists_what_migrate_then_applies_and_nothing_after_it(scratch_url: str, tmp_path: Path) -> None:
    _write(tmp_path, "1_probe.sql", SQL_PROBE)
    _write(tmp_path, "2_alter.sql", "ALTER TABLE public.probe ADD COLUMN x int;")
    before = migrations.plan(scratch_url, tmp_path)
    assert (before.applied, before.pending, before.problems) == (0, ("1_probe.sql", "2_alter.sql"), ())
    assert migrations.migrate(scratch_url, tmp_path) == list(before.pending)
    after = migrations.plan(scratch_url, tmp_path)
    assert (after.applied, after.pending, after.problems, after.orphans) == (2, (), (), ())


def start_plan(url: str, directory: Path) -> tuple[threading.Thread, dict[str, Any]]:
    """``plan`` in a thread, and what it comes to (``plan`` or ``error``) once the thread has ended.

    A thread, so that a plan which queues behind a lock the test holds fails the test instead of hanging it: the test
    is the one that would release the lock."""
    outcome: dict[str, Any] = {}

    def run() -> None:
        try:
            outcome["plan"] = migrations.plan(url, directory)
        except BaseException as exc:  # noqa: BLE001 - reported to the test
            outcome["error"] = exc

    planner = threading.Thread(target=run, daemon=True)
    planner.start()
    return planner, outcome


def test_a_plan_takes_no_lock_and_reads_in_one_read_only_snapshot(
    scratch_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(tmp_path, "1_probe.sql", SQL_PROBE)
    migrations.migrate(scratch_url, tmp_path)
    _write(tmp_path, "2_alter.sql", "ALTER TABLE public.probe ADD COLUMN x int;")
    before = relations(scratch_url), ledger_versions(scratch_url)
    modes: list[tuple[str, str]] = []
    lock_timeouts: list[str] = []
    connect = psycopg.connect

    def spy(*args: Any, **kwargs: Any) -> psycopg.Connection[Any]:
        conn = connect(*args, **kwargs)
        execute = conn.execute

        def checked(query: Any, params: Any = None, **options: Any) -> Any:
            # The transaction as it stands before each statement the plan sends, so a write could not hide.
            row = execute("SELECT current_setting('transaction_read_only'), current_setting('transaction_isolation')")
            modes.append(tuple(row.fetchone() or ()))  # type: ignore[arg-type]
            lock_timeouts.extend(*execute("SELECT current_setting('lock_timeout')").fetchall())
            return execute(query, params, **options)

        conn.execute = checked  # type: ignore[method-assign]
        return conn

    with psycopg.connect(scratch_url) as running:
        running.execute(migrations._LOCK)  # another run holds the migration lock
        monkeypatch.setattr(psycopg, "connect", spy)
        planner, outcome = start_plan(scratch_url, tmp_path)
        planner.join(30)
        finished = not planner.is_alive()
    planner.join(10)
    assert finished, "the plan queued behind the migration lock"
    assert "error" not in outcome, outcome
    planned = outcome["plan"]
    assert (planned.applied, planned.pending, planned.problems) == (1, ("2_alter.sql",), ())
    assert modes
    assert set(modes) == {("on", "repeatable read")}
    assert lock_timeouts[-1] == migrations._LOCK_TIMEOUT
    assert (relations(scratch_url), ledger_versions(scratch_url)) == before


def test_a_plan_blocked_by_a_lock_on_the_ledger_gives_up_like_a_blocked_migration(
    scratch_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The plan only reads, but a read waits behind an exclusive lock too: it ends after the lock timeout."""
    monkeypatch.setattr(migrations, "_LOCK_TIMEOUT", "200ms")
    _write(tmp_path, "1_probe.sql", SQL_PROBE)
    migrations.migrate(scratch_url, tmp_path)
    with psycopg.connect(scratch_url) as maintenance:
        maintenance.execute("LOCK TABLE public.app_schema_migrations IN ACCESS EXCLUSIVE MODE")
        planner, outcome = start_plan(scratch_url, tmp_path)
        planner.join(30)
        finished = not planner.is_alive()
    planner.join(10)
    assert finished, "the plan waited for the lock past the lock timeout"
    assert isinstance(outcome.get("error"), psycopg.errors.LockNotAvailable), outcome


@pytest.mark.parametrize("state", REFUSED_STATES, ids=STATE_IDS)
def test_a_plan_reports_the_message_migrate_raises(
    state: Callable[[str, Path], None], scratch_url: str, tmp_path: Path
) -> None:
    state(scratch_url, tmp_path)
    planned = migrations.plan(scratch_url, tmp_path)
    with pytest.raises(migrations.MigrationError) as raised:
        migrations.migrate(scratch_url, tmp_path)
    assert planned.problems == (str(raised.value),)


@pytest.mark.parametrize("state", REFUSED_STATES, ids=STATE_IDS)
def test_the_plan_command_exits_1_where_the_migrate_command_refuses(
    state: Callable[[str, Path], None], cli_on_scratch: Path, scratch_url: str, capsys: pytest.CaptureFixture[str]
) -> None:
    state(scratch_url, cli_on_scratch)
    capsys.readouterr()
    assert cli.main(["migrate", "--plan"]) == 1
    planned = capsys.readouterr()
    assert cli.main(["migrate"]) == 1
    refused = capsys.readouterr()
    assert refused.err.strip()
    assert refused.err.strip() in planned.out  # the plan prints what migrate printed on stderr
    assert planned.err == ""


def test_a_plan_puts_a_file_numbered_before_the_latest_applied_among_the_problems_not_the_pending(
    scratch_url: str, tmp_path: Path
) -> None:
    numbered_before_the_latest_applied(scratch_url, tmp_path)
    _write(tmp_path, "3_next.sql", "SELECT 1;")
    planned = migrations.plan(scratch_url, tmp_path)
    assert (planned.applied, planned.pending) == (1, ("3_next.sql",))
    [problem] = planned.problems
    assert "1_early.sql is numbered before 2" in problem


def test_a_plan_follows_migrate_through_a_file_it_would_apply_first(scratch_url: str, tmp_path: Path) -> None:
    numbered_before_one_this_run_applies_first(scratch_url, tmp_path)
    planned = migrations.plan(scratch_url, tmp_path)
    assert planned.pending == ("10_late.sql",)
    [problem] = planned.problems
    assert "9_early.sql is numbered before 10" in problem
    with pytest.raises(migrations.MigrationError) as raised:
        migrations.migrate(scratch_url, tmp_path)
    assert str(raised.value) == problem
    assert ledger_versions(scratch_url) == ["10"]  # migrate applied what the plan said it would, then stopped


def test_a_ledger_row_without_a_file_is_a_warning_and_migrate_ignores_it(scratch_url: str, tmp_path: Path) -> None:
    _write(tmp_path, "1_probe.sql", SQL_PROBE)
    _write(tmp_path, "2_alter.sql", "ALTER TABLE public.probe ADD COLUMN x int;")
    migrations.migrate(scratch_url, tmp_path)
    (tmp_path / "1_probe.sql").unlink()
    planned = migrations.plan(scratch_url, tmp_path)
    assert (planned.applied, planned.pending, planned.problems, planned.orphans) == (1, (), (), ("1",))
    assert "no migration file here: 1." in planned.report()
    assert migrations.migrate(scratch_url, tmp_path) == []


def test_migrate_reports_applied_versions_whose_file_is_gone(
    scratch_url: str, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Applied migrations whose files are gone (an integration removed with its migrations after the database applied
    them, or a checkout older than the database): the plan lists their versions, and migrate names them in a warning
    that says what rebuilds a local database, then applies what is pending."""
    _write(tmp_path, "1_probe.sql", SQL_PROBE)
    _write(tmp_path, "2_alter.sql", "ALTER TABLE public.probe ADD COLUMN x int;")
    _write(tmp_path, "3_more.sql", "CREATE TABLE public.more (id int);")
    migrations.migrate(scratch_url, tmp_path)
    (tmp_path / "1_probe.sql").unlink()
    (tmp_path / "3_more.sql").unlink()
    _write(tmp_path, "4_new.sql", "CREATE TABLE public.newer (id int);")
    planned = migrations.plan(scratch_url, tmp_path)
    assert (planned.applied, planned.pending, planned.problems, planned.orphans) == (1, ("4_new.sql",), (), ("1", "3"))
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger=migrations.__name__):
        assert migrations.migrate(scratch_url, tmp_path) == ["4_new.sql"]
    [warning] = [record for record in caplog.records if record.name == migrations.__name__]
    assert warning.levelno == logging.WARNING
    message = warning.getMessage()
    assert "no migration file here: 1, 3." in message
    assert "`pnpm db:reset --yes`" in message
    assert "deletes" in message  # a reset is not free: it says what it costs
    assert f"  - {message}" in planned.report().splitlines()  # the plan's warning, word for word
    assert sorted(ledger_versions(scratch_url), key=int) == ["1", "2", "3", "4"]  # the rows stay as they were


def test_the_migrate_command_prints_the_warning_about_files_that_are_gone_and_goes_on(scratch_url: str) -> None:
    """``pnpm db:migrate`` configures no logging: the warning still reaches the terminal, on stderr."""
    expected = [migration.path.name for migration in migrations.discover()]
    assert json.loads(run_migrate_command(scratch_url).stdout) == {"applied": expected}
    gone = "20260101000000"  # before every file here, so it holds no file back
    superuser_query(
        scratch_url, "INSERT INTO public.app_schema_migrations (version, checksum) VALUES (%s, 'x')", (gone,)
    )
    again = run_migrate_command(scratch_url)
    assert again.returncode == 0, again.stderr[-2000:]
    assert json.loads(again.stdout) == {"applied": []}
    assert f"no migration file here: {gone}." in again.stderr
    assert "`pnpm db:reset --yes`" in again.stderr


def test_migrate_refuses_a_database_the_supabase_cli_migrated_and_applies_nothing(
    scratch_url: str, tmp_path: Path
) -> None:
    _write(tmp_path, "1_probe.sql", SQL_PROBE)
    _write(tmp_path, "2_more.sql", "CREATE TABLE public.more (id int);")
    make_cli_ledger(scratch_url, ["1", "2", "29991231000000"])  # two of ours, and a version that is not
    with pytest.raises(migrations.MigrationError) as raised:
        migrations.migrate(scratch_url, tmp_path)
    message = str(raised.value)
    assert CLI_LEDGER in message
    assert "lists 2 of this repository's migrations that public.app_schema_migrations lacks: 1, 2." in message
    assert "29991231000000" not in message
    assert "would fail on objects that already exist, or create them twice" in message
    assert "supabase/README.md forbids `supabase db push`" in message
    # Nothing was applied, and nothing written: not even the ledger.
    assert superuser_query(scratch_url, "SELECT to_regclass('public.app_schema_migrations')") == [(None,)]
    assert [name for (_, name) in relations(scratch_url) if name in ("probe", "more")] == []


def test_a_plan_reports_a_database_the_supabase_cli_migrated(scratch_url: str, tmp_path: Path) -> None:
    migrated_by_the_supabase_cli(scratch_url, tmp_path)
    before = relations(scratch_url)
    planned = migrations.plan(scratch_url, tmp_path)
    assert (planned.cli_ledger, planned.cli_overlap, planned.pending) == ("read", ("1",), ("1_probe.sql",))
    assert len(planned.problems) == 1
    assert "supabase db push" in planned.report()
    assert relations(scratch_url) == before  # reading it creates no ledger of ours


@pytest.mark.parametrize("versions", [[], ["29991231000000"]], ids=["empty", "none of ours"])
def test_a_supabase_cli_ledger_that_lists_nothing_of_ours_lets_migrate_go_on(
    scratch_url: str, tmp_path: Path, versions: list[str]
) -> None:
    _write(tmp_path, "1_probe.sql", SQL_PROBE)
    make_cli_ledger(scratch_url, versions)
    planned = migrations.plan(scratch_url, tmp_path)
    assert (planned.cli_ledger, planned.cli_overlap, planned.problems) == ("read", (), ())
    assert migrations.migrate(scratch_url, tmp_path) == ["1_probe.sql"]
    assert ledger_versions(scratch_url) == ["1"]


def test_a_supabase_cli_ledger_that_our_ledger_agrees_with_lets_migrate_go_on(scratch_url: str, tmp_path: Path) -> None:
    """What an adopted database looks like once both ledgers list a version: nothing is applied twice."""
    _write(tmp_path, "1_probe.sql", SQL_PROBE)
    assert migrations.migrate(scratch_url, tmp_path) == ["1_probe.sql"]
    make_cli_ledger(scratch_url, ["1"])
    _write(tmp_path, "2_alter.sql", "ALTER TABLE public.probe ADD COLUMN x int;")
    assert migrations.plan(scratch_url, tmp_path).cli_overlap == ()
    assert migrations.migrate(scratch_url, tmp_path) == ["2_alter.sql"]


def test_a_supabase_cli_ledger_this_role_cannot_read_is_reported_and_does_not_stop_migrate(
    scratch_url: str, tmp_path: Path
) -> None:
    """A permission error on the CLI's schema means the guard could not look, not that the run fails: the read is
    undone to a savepoint, so the transaction it ran in goes on."""
    _write(tmp_path, "1_probe.sql", SQL_PROBE)
    make_cli_ledger(scratch_url, ["1"])  # it lists ours, but the role below has no USAGE on the CLI's schema
    with scratch_role(scratch_url) as role:
        superuser_query(scratch_url, f"GRANT CREATE ON SCHEMA public TO {role}")  # for the ledger and the probe table
        url = as_role(scratch_url, role)
        planned = migrations.plan(url, tmp_path)
        assert (planned.cli_ledger, planned.cli_overlap, planned.problems) == ("unreadable", (), ())
        assert "cannot read it, so it was not checked" in planned.report()
        assert migrations.migrate(url, tmp_path) == ["1_probe.sql"]
        assert ledger_versions(scratch_url) == ["1"]


def test_migrate_refuses_a_migration_that_names_an_invalid_index_and_records_nothing(
    scratch_url: str, tmp_path: Path
) -> None:
    _write(tmp_path, "1_probe.sql", SQL_PROBE)
    migrations.migrate(scratch_url, tmp_path)
    make_invalid_index(scratch_url)
    _write(tmp_path, "2_index.sql", f"CREATE INDEX IF NOT EXISTS {INVALID_INDEX} ON app.dup_probe (v);")
    with pytest.raises(migrations.MigrationError) as raised:
        migrations.migrate(scratch_url, tmp_path)
    message = str(raised.value)
    assert "Migration 2_index.sql names the index app.dup_probe_v, which is INVALID" in message
    assert "DROP INDEX CONCURRENTLY app.dup_probe_v;" in message
    assert "build it again" in message
    assert "still running" in message  # a build in progress is invalid too
    assert ledger_versions(scratch_url) == ["1"]  # not recorded as applied: IF NOT EXISTS would have skipped the index


def test_the_repair_the_message_names_lets_the_same_migration_apply(scratch_url: str, tmp_path: Path) -> None:
    make_invalid_index(scratch_url)
    _write(tmp_path, "1_index.sql", f"CREATE INDEX IF NOT EXISTS {INVALID_INDEX} ON app.dup_probe (v);")
    with pytest.raises(migrations.MigrationError) as raised:
        migrations.migrate(scratch_url, tmp_path)
    assert f"DROP INDEX CONCURRENTLY app.{INVALID_INDEX};" in str(raised.value)
    superuser_query(scratch_url, f"DROP INDEX CONCURRENTLY app.{INVALID_INDEX}")
    assert migrations.migrate(scratch_url, tmp_path) == ["1_index.sql"]
    valid = superuser_query(
        scratch_url, "SELECT indisvalid FROM pg_index WHERE indexrelid = 'app.dup_probe_v'::regclass"
    )
    assert valid == [(True,)]


def test_a_plan_lists_an_invalid_index_a_pending_migration_names_as_a_problem(scratch_url: str, tmp_path: Path) -> None:
    names_an_invalid_index(scratch_url, tmp_path)
    planned = migrations.plan(scratch_url, tmp_path)
    assert planned.invalid_indexes == ("app.dup_probe_v",)
    assert planned.pending == ("1_probe.sql",)  # still pending: it is not applied, and it cannot be yet
    [problem] = planned.problems
    assert "Migration 1_probe.sql names the index app.dup_probe_v" in problem


def test_the_index_of_a_partitioned_table_is_invalid_by_design_and_is_no_reason_to_refuse(
    scratch_url: str, tmp_path: Path
) -> None:
    """``CREATE INDEX ... ON ONLY`` leaves the parent's index invalid until the partitions' indexes are attached, and
    the migration that attaches them names it: that is the intended path, so it goes through."""
    superuser_query(
        scratch_url,
        "CREATE SCHEMA app; CREATE TABLE app.events (at date) PARTITION BY RANGE (at); "
        "CREATE TABLE app.events_2026 PARTITION OF app.events FOR VALUES FROM ('2026-01-01') TO ('2027-01-01'); "
        "CREATE INDEX events_at ON ONLY app.events (at)",
    )
    valid = "SELECT indisvalid FROM pg_index WHERE indexrelid = 'app.events_at'::regclass"
    assert superuser_query(scratch_url, valid) == [(False,)]
    _write(
        tmp_path,
        "1_attach.sql",
        "CREATE INDEX events_2026_at ON app.events_2026 (at); ALTER INDEX app.events_at ATTACH PARTITION app.events_2026_at;",
    )
    planned = migrations.plan(scratch_url, tmp_path)
    assert (planned.problems, planned.invalid_indexes) == ((), ())
    assert migrations.migrate(scratch_url, tmp_path) == ["1_attach.sql"]
    assert superuser_query(scratch_url, valid) == [(True,)]


def test_an_invalid_index_that_an_applied_migration_names_is_no_reason_to_refuse(
    scratch_url: str, tmp_path: Path
) -> None:
    """Only a migration still to be applied is refused. One already recorded is skipped before any index is looked
    at: an index that went invalid after it was applied (a rebuild by hand that failed) must not stop every later one."""
    _write(
        tmp_path,
        "1_index.sql",
        "CREATE SCHEMA app; CREATE TABLE app.dup_probe (v int); "
        f"CREATE INDEX IF NOT EXISTS {INVALID_INDEX} ON app.dup_probe (v);",
    )
    assert migrations.migrate(scratch_url, tmp_path) == ["1_index.sql"]
    superuser_query(scratch_url, f"DROP INDEX app.{INVALID_INDEX}")
    superuser_query(scratch_url, "INSERT INTO app.dup_probe VALUES (1), (1)")
    with pytest.raises(psycopg.errors.UniqueViolation):
        superuser_query(scratch_url, f"CREATE UNIQUE INDEX CONCURRENTLY {INVALID_INDEX} ON app.dup_probe (v)")
    _write(tmp_path, "2_next.sql", "SELECT 1;")
    planned = migrations.plan(scratch_url, tmp_path)
    assert (planned.applied, planned.pending, planned.problems) == (1, ("2_next.sql",), ())
    assert planned.invalid_indexes == (f"app.{INVALID_INDEX}",)
    assert migrations.migrate(scratch_url, tmp_path) == ["2_next.sql"]


@pytest.mark.parametrize(
    "text",
    [
        "SELECT 1;",
        f"CREATE INDEX IF NOT EXISTS {INVALID_INDEX}2 ON app.dup_probe (v);",  # another name that starts with it
        f"CREATE INDEX IF NOT EXISTS old_{INVALID_INDEX} ON app.dup_probe (v);",  # and one that ends with it
    ],
    ids=["unrelated", "longer name", "prefixed name"],
)
def test_an_invalid_index_no_pending_migration_names_is_a_warning_only(
    scratch_url: str, tmp_path: Path, text: str
) -> None:
    make_invalid_index(scratch_url)
    _write(tmp_path, "1_other.sql", text)
    planned = migrations.plan(scratch_url, tmp_path)
    assert (planned.problems, planned.invalid_indexes, planned.pending) == ((), ("app.dup_probe_v",), ("1_other.sql",))
    assert "Schema app has INVALID indexes: app.dup_probe_v." in planned.report()
    assert migrations.migrate(scratch_url, tmp_path) == ["1_other.sql"]


def test_the_plan_command_exits_0_for_warnings_and_migrate_goes_on(
    cli_on_scratch: Path, scratch_url: str, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(cli_on_scratch, "1_probe.sql", SQL_PROBE)
    _write(cli_on_scratch, "2_alter.sql", "ALTER TABLE public.probe ADD COLUMN x int;")
    migrations.migrate(scratch_url, cli_on_scratch)
    (cli_on_scratch / "1_probe.sql").unlink()  # a ledger row without its file
    make_invalid_index(scratch_url)  # an invalid index no migration names
    make_cli_ledger(scratch_url, ["29991231000000"])  # a CLI ledger with nothing of ours in it
    _write(cli_on_scratch, "3_more.sql", "CREATE TABLE public.more (id int);")
    capsys.readouterr()
    assert cli.main(["migrate", "--plan"]) == 0
    out = capsys.readouterr().out
    assert "Applied: 1\nPending: 1\n  3_more.sql\n" in out
    assert "Problems" not in out
    assert "Warnings (migrate goes on): 2" in out
    assert "no migration file here: 1." in out
    assert "app.dup_probe_v" in out
    assert "present, and it lists nothing of ours" in out
    assert cli.main(["migrate"]) == 0
    assert json.loads(capsys.readouterr().out) == {"applied": ["3_more.sql"]}


def test_the_plan_command_prints_the_plan_changes_nothing_and_exits_0(scratch_url: str) -> None:
    expected = [migration.path.name for migration in migrations.discover()]
    planned = run_migrate_command(scratch_url, "--plan")
    assert planned.returncode == 0, planned.stderr[-2000:]
    lines = planned.stdout.splitlines()
    assert lines[:2] == ["Applied: 0", f"Pending: {len(expected)}"]
    assert lines[2 : 2 + len(expected)] == [f"  {name}" for name in expected]
    assert relations(scratch_url) == []  # no ledger either
    seen = planned.stdout + planned.stderr
    target = urlparse(scratch_url)
    assert scratch_url not in seen  # never the connection string,
    assert "@" not in seen  # nor the user and password in front of the host,
    assert f"{target.hostname}:{target.port}" not in seen  # nor where it points
    assert json.loads(run_migrate_command(scratch_url).stdout) == {"applied": expected}  # what the plan listed
    after = run_migrate_command(scratch_url, "--plan")
    assert after.returncode == 0, after.stderr[-2000:]
    assert after.stdout.splitlines()[:2] == [f"Applied: {len(expected)}", "Pending: 0"]


def test_the_plan_command_exits_1_for_a_database_the_supabase_cli_migrated(scratch_url: str) -> None:
    make_cli_ledger(scratch_url, [migration.version for migration in migrations.discover()])
    planned = run_migrate_command(scratch_url, "--plan")
    assert planned.returncode == 1
    assert "supabase db push" in planned.stdout
    refused = run_migrate_command(scratch_url)
    assert refused.returncode == 1
    assert refused.stdout == ""
    assert "supabase db push" in refused.stderr
    assert superuser_query(scratch_url, "SELECT to_regclass('public.app_schema_migrations')") == [(None,)]
