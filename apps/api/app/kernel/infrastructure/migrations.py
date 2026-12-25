"""Ordered, checksummed SQL migrations and production-targeting guards (MIG-01, ENV-05).

Applied migrations are recorded with a checksum of the file's bytes; editing a
migration after it has been applied is detected and refused (with its own
message when only the line endings changed), and so is a new migration numbered
before one already applied. Concurrent runs are serialized per migration with
a transaction-level advisory lock, which also works through a transaction-mode
pooler, as does everything else here: no server-side prepared statements, and
only transaction-local settings.

A migration statement that waits for a table lock (held by running traffic)
gives up after ``_LOCK_TIMEOUT`` instead of queueing every later query on that
table behind it. Waiting for a concurrent run's advisory lock is not limited.

``plan`` shows what ``migrate`` would do, and what would make it refuse, without
taking the lock or writing anything. ``migrate`` also refuses two states that would
otherwise go through without a word: a database the Supabase CLI migrated (its ledger
is not ours, so every file would be applied again), and a migration that names an index
a failed ``CREATE INDEX CONCURRENTLY`` left INVALID (``IF NOT EXISTS`` skips it, and the
migration is recorded as applied).
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from urllib.parse import quote

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from app.kernel.infrastructure.config import REPO_ROOT

APP_LOGIN_ROLE = "app_login"
LOGIN_PASSWORD_MIN_LENGTH = 16
# Supabase's shared pooler routes by "<role>.<project ref>", so the runtime login needs the same suffix.
_POOLER_HOST_SUFFIX = ".pooler.supabase.com"
# The pooler's transaction mode, which the API needs. Port 5432 there is the session mode (for migrations): it pins
# a server connection to each client and runs out of them under concurrency.
TRANSACTION_POOLER_PORT = 6543

LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "host.docker.internal"})
_LOCAL_ADDRESSES = frozenset({"127.0.0.1", "::1"})
# Directories where a local PostgreSQL server puts its Unix socket. Any other
# socket directory may belong to a proxy for a remote server (the Cloud SQL
# Auth Proxy uses /cloudsql/<instance>), so it does not count as local.
LOCAL_SOCKET_DIRECTORIES = frozenset(
    {"/tmp", "/private/tmp", "/var/run/postgresql", "/run/postgresql"}  # noqa: S108 - socket directories, not temp files
)

# The ledger lives in ``public`` so it exists before the first migration. On
# Supabase, ``public`` is exposed through the Data API, and new tables there
# default to full grants for anon, authenticated, and service_role. Row-level
# security (with no policies) keeps the first two out, but service_role
# bypasses it, so only revoking the grants keeps the ledger private.
_LEDGER_DDL = """
CREATE TABLE IF NOT EXISTS public.app_schema_migrations (
  version    text PRIMARY KEY,
  checksum   text NOT NULL,
  applied_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE public.app_schema_migrations ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.app_schema_migrations FROM PUBLIC;
DO $$
DECLARE r text;
BEGIN
  FOREACH r IN ARRAY ARRAY['anon', 'authenticated', 'service_role'] LOOP
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
      EXECUTE format('REVOKE ALL ON public.app_schema_migrations FROM %I', r);
    END IF;
  END LOOP;
END $$;
"""
_LOCK = "SELECT pg_advisory_xact_lock(hashtextextended('app_schema_migrations', 0))"
_LOCK_TIMEOUT = "5s"
# No statement timeout for the runner's transactions, whatever the database or the role sets (Supabase caps its
# migration role at two minutes): an index build or a backfill on a large table may run that long, and the wait for a
# concurrent run is bounded by that run. Waits for table locks stay bounded by _LOCK_TIMEOUT.
_NO_STATEMENT_TIMEOUT = "SET LOCAL statement_timeout = 0"
_CONNECT_TIMEOUT_SECONDS = 10

# The ledger of the Supabase CLI (``supabase db push``), which supabase/README.md forbids. Only its ``version``
# column is read: the others vary with the CLI's version.
_CLI_LEDGER_SCHEMA = "supabase_migrations"
_CLI_LEDGER_TABLE = "schema_migrations"
# How this role finds it: not there, there but unreadable (no privilege), or read.
CliLedgerState = Literal["absent", "unreadable", "read"]

logger = logging.getLogger(__name__)


class MigrationError(RuntimeError):
    pass


class UnsafeTargetError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class Migration:
    version: str
    path: Path
    checksum: str


def is_local_database(url: str) -> bool:
    """True only if every host libpq could connect to is this machine.

    The URL's host is not enough: ``host``/``hostaddr`` query parameters and the
    ``PGHOST``/``PGHOSTADDR``/``PGSERVICE`` environment variables override it,
    and a service file can name any server. A Unix socket counts only in one of
    ``LOCAL_SOCKET_DIRECTORIES``. A tunnel to a remote server on a local port
    still looks local, which is why destructive commands also need an explicit
    ``APP_ENV`` and a confirmation flag (ENV-05).
    """
    try:
        params = conninfo_to_dict(url)
    except psycopg.Error:
        return False
    if params.get("service") or os.environ.get("PGSERVICE"):
        return False
    hosts = str(params.get("host") or os.environ.get("PGHOST") or "localhost")
    addresses = str(params.get("hostaddr") or os.environ.get("PGHOSTADDR") or "")
    return all(h in LOCAL_HOSTS or _is_local_socket(h) for h in hosts.split(",")) and all(
        a in _LOCAL_ADDRESSES for a in addresses.split(",") if a
    )


def _is_local_socket(host: str) -> bool:
    return host.startswith("/") and os.path.normpath(host) in LOCAL_SOCKET_DIRECTORIES


def with_tls_default(url: str) -> str:
    """``url`` with ``sslmode=require`` added when it names a non-local server and nothing says anything about TLS.

    libpq's default, ``prefer``, goes on without encryption when the server (or someone in between) says it has
    none, and then sends the password. Anything stated explicitly is kept: the URL's ``sslmode`` (``verify-full``
    with ``sslrootcert`` is the setting that also checks who answers), ``requiressl``, ``sslrootcert=system``, the
    ``PGSSLMODE`` and ``PGREQUIRESSL`` variables, and a ``service`` entry, whose file this cannot read.
    """
    try:
        params = conninfo_to_dict(url)
    except psycopg.Error:
        return url
    stated = (
        "sslmode" in params
        or "requiressl" in params
        or "service" in params
        or params.get("sslrootcert") == "system"
        or any(os.environ.get(name) for name in ("PGSSLMODE", "PGREQUIRESSL", "PGSERVICE"))
    )
    if stated or is_local_database(url):
        return url
    return make_conninfo(url, sslmode="require")


def _connect(url: str, *, autocommit: bool = False) -> psycopg.Connection:
    # Transaction-mode poolers do not support server-side prepared statements.
    return psycopg.connect(
        with_tls_default(url), autocommit=autocommit, prepare_threshold=None, connect_timeout=_CONNECT_TIMEOUT_SECONDS
    )


def require_local_database(url: str, operation: str) -> None:
    """Refuse destructive or development-only operations on non-local databases."""
    if not is_local_database(url):
        raise UnsafeTargetError(
            f"Refusing to {operation}: the database host is not local. "
            "This operation is only permitted against a local development or test database."
        )


def repository_file(*parts: str) -> Path:
    """A path in the repository checkout. Migrations ship in supabase/, which a deployed bundle does not contain."""
    if REPO_ROOT is None:
        raise RuntimeError("Migrations run from a repository checkout, not from a deployed bundle.")
    return REPO_ROOT.joinpath(*parts)


def _line_endings_applied(path: Path, checksum: str) -> str | None:
    """``"LF"`` or ``"CRLF"`` if ``path`` hashes to ``checksum`` once all its line endings are that form, else None."""
    lf = path.read_bytes().replace(b"\r\n", b"\n")
    for ending, text in (("LF", lf), ("CRLF", lf.replace(b"\n", b"\r\n"))):
        if hashlib.sha256(text).hexdigest() == checksum:
            return ending
    return None


def discover(directory: Path | None = None) -> list[Migration]:
    migrations: list[Migration] = []
    for path in sorted((directory or repository_file("supabase", "migrations")).glob("*.sql")):
        version = path.name.split("_", 1)[0]
        if not version.isdigit():
            raise MigrationError(f"Migration file name must start with a numeric version: {path.name}")
        checksum = hashlib.sha256(path.read_bytes()).hexdigest()
        migrations.append(Migration(version, path, checksum))
    counted = Counter(m.version for m in migrations)
    if shared := [m.path.name for m in migrations if counted[m.version] > 1]:
        raise MigrationError(f"Migrations share a version: {', '.join(shared)}. Give each its own.")
    return migrations


def _read_ledger(conn: psycopg.Connection) -> dict[str, str]:
    """The ledger as ``{version: checksum}``."""
    rows = conn.execute("SELECT version, checksum FROM public.app_schema_migrations").fetchall()
    return {str(version): str(checksum) for version, checksum in rows}


def _table_exists(conn: psycopg.Connection, schema: str, table: str) -> bool:
    # The catalog, not to_regclass(): that raises "permission denied" for a schema the role has no USAGE on.
    row = conn.execute(
        "SELECT EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = %s AND c.relname = %s AND c.relkind IN ('r', 'p'))",
        (schema, table),
    ).fetchone()
    return bool(row and row[0])


def _is_applied(migration: Migration, ledger: Mapping[str, str]) -> bool:
    """True if ``migration`` is in ``ledger`` (version to checksum) unchanged, False if it is pending.

    Raises ``MigrationError`` for a file the ledger contradicts: edited after it was applied (with its own message
    when only the line endings changed), or new but numbered before the latest applied version. ``migrate`` asks it
    under the lock for each file, and ``plan`` for each file in turn, so what one refuses the other reports.
    """
    known = ledger.get(migration.version)
    if known is not None:
        if known == migration.checksum:
            return True
        if ending := _line_endings_applied(migration.path, known):
            raise MigrationError(
                f"Migration {migration.path.name}: line endings changed since it was applied with "
                f"{ending} (the text is the same, so it is not a new migration). Restore the {ending} "
                "line endings, or set its checksum in public.app_schema_migrations to "
                f"{migration.checksum} to keep the new ones."
            )
        raise MigrationError(
            f"Migration {migration.path.name} was modified after being applied. "
            "Create a new migration instead of editing an applied one."
        )
    latest = max(ledger, key=int, default=None)
    if latest is not None and int(migration.version) < int(latest):
        raise MigrationError(
            f"Migration {migration.path.name} is numbered before {latest}, which is already applied. "
            "Give it a version after the latest applied migration."
        )
    return False


def _read_cli_ledger(conn: psycopg.Connection) -> tuple[CliLedgerState, frozenset[str]]:
    """The versions in the Supabase CLI's ledger, or why there are none: it is absent, or this role cannot read it.

    An unreadable ledger is not an error: this is a guard against a mistake, and a role that cannot see the CLI's
    schema has not been shown to have made it.
    """
    if not _table_exists(conn, _CLI_LEDGER_SCHEMA, _CLI_LEDGER_TABLE):
        return "absent", frozenset()
    try:
        with conn.transaction():  # a savepoint inside the caller's transaction: a refused read must not abort it
            rows = conn.execute("SELECT version FROM supabase_migrations.schema_migrations").fetchall()
    except (psycopg.errors.InsufficientPrivilege, psycopg.errors.UndefinedColumn):
        return "unreadable", frozenset()
    return "read", frozenset(str(version) for (version,) in rows)


def _cli_overlap(files: Sequence[Migration], ledger: Collection[str], cli_versions: Collection[str]) -> tuple[str, ...]:
    """The versions of ``files`` that the Supabase CLI's ledger lists and ``ledger`` (ours) lacks, in file order."""
    return tuple(m.version for m in files if m.version in cli_versions and m.version not in ledger)


def _cli_refusal(versions: Sequence[str]) -> str:
    return (
        f"The Supabase CLI's ledger ({_CLI_LEDGER_SCHEMA}.{_CLI_LEDGER_TABLE}) lists {len(versions)} of this "
        f"repository's migrations that public.app_schema_migrations lacks: {', '.join(versions)}. The CLI recorded "
        "them as applied to this database, so applying them again would fail on objects that already exist, or "
        "create them twice. supabase/README.md forbids `supabase db push`: apply migrations only with "
        "`pnpm db:migrate`. To keep this database, check that it holds what those files create and record each in "
        "public.app_schema_migrations (its version and the SHA-256 of the file's bytes); otherwise start from an "
        "empty one."
    )


def _invalid_indexes(conn: psycopg.Connection) -> list[str]:
    """The names of the indexes in schema ``app`` that PostgreSQL marks invalid, in name order.

    A ``CREATE INDEX CONCURRENTLY`` that fails (a duplicate under a unique index, a deadlock) leaves its index
    behind, invalid: queries ignore it, writes still pay for it, and ``CREATE INDEX IF NOT EXISTS`` skips it. One
    still being built shows here too. A partitioned table's own index is invalid until its partitions are attached,
    by design (relkind ``I``), so only ordinary indexes count.
    """
    rows = conn.execute(
        "SELECT c.relname FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
        "JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'app' AND c.relkind = 'i' AND NOT i.indisvalid ORDER BY c.relname"
    ).fetchall()
    return [str(name) for (name,) in rows]


def _qualified(index: str) -> str:
    """``app.<index>``, quoted where the name needs it: the message tells the owner to paste it into a DROP INDEX."""
    if re.fullmatch(r"[a-z_][a-z0-9_]*", index):
        return f"app.{index}"
    return 'app."' + index.replace('"', '""') + '"'


def _names_index(text: str, index: str) -> bool:
    """True if ``text`` names the index ``app.<index>``: as a whole identifier, in any letter case, quoted or not,
    with ``app.`` before it or without. ``public.<index>`` is another index, and ``<index>_2`` another name.

    Comments and string literals count: a migration that mentions the index is one to look at.
    """
    pattern = rf'(?<![\w$])(?:(?P<schema>"[^"]*"|[\w$]+)\s*\.\s*)?"?{re.escape(index)}"?(?![\w$])'
    return any(
        (found["schema"] or "app").strip('"').lower() == "app" for found in re.finditer(pattern, text, re.IGNORECASE)
    )


def _refuse_invalid_index(migration: Migration, text: str, invalid: Sequence[str]) -> None:
    """Raise ``MigrationError`` if ``text``, the pending ``migration``, names an index of ``invalid``.

    Its ``CREATE INDEX IF NOT EXISTS`` would skip the broken index and the migration would be recorded as applied,
    with a table that has no index the planner can use.
    """
    for index in invalid:
        if _names_index(text, index):
            qualified = _qualified(index)
            raise MigrationError(
                f"Migration {migration.path.name} names the index {qualified}, which is INVALID in this database: an "
                "earlier CREATE INDEX CONCURRENTLY failed and left it behind, so queries ignore it while writes "
                "still pay for it, and CREATE INDEX IF NOT EXISTS would skip it and record this migration as "
                f"applied. Drop it with `DROP INDEX CONCURRENTLY {qualified};`, build it again, and run the "
                "migrations again. A CREATE INDEX CONCURRENTLY that is still running shows as INVALID too: let a "
                "running build finish first."
            )


@dataclass(frozen=True, slots=True)
class MigrationPlan:
    """What ``migrate`` would do, as ``plan`` found the database: a snapshot, not a promise.

    ``problems`` are the messages ``migrate`` would raise, in the order it would meet them (it stops at the first,
    the plan lists them all), and ``migrate`` refuses exactly when there is one: first the Supabase CLI's ledger, then
    the files in turn, each one the ledger contradicts or one that is pending and names an INVALID index.

    ``applied`` counts the files the ledger holds with their checksum, and ``pending`` names the files it has no
    row for, in the order ``migrate`` applies them. A file with a problem of its own (edited after it was applied,
    numbered before the latest applied one) is in neither.

    ``orphans`` (ledger versions with no file here) and ``invalid_indexes`` (every invalid index in schema ``app``,
    as ``app.<name>``) are warnings: they do not stop ``migrate``. ``cli_ledger`` is how the Supabase CLI's ledger was
    found, and ``cli_overlap`` the versions it lists that are ours and that our ledger lacks.
    """

    applied: int
    pending: tuple[str, ...]
    problems: tuple[str, ...]
    orphans: tuple[str, ...]
    invalid_indexes: tuple[str, ...]
    cli_ledger: CliLedgerState
    cli_overlap: tuple[str, ...]

    def report(self) -> str:
        """The plan as ``migrate --plan`` prints it: counts, file names, versions and index names. Never a URL."""
        lines = [f"Applied: {self.applied}", f"Pending: {len(self.pending)}", *(f"  {name}" for name in self.pending)]
        if self.problems:
            lines += [f"Problems (migrate would refuse): {len(self.problems)}", *(f"  - {p}" for p in self.problems)]
        warnings = self._warnings()
        if warnings:
            lines += [f"Warnings (migrate goes on): {len(warnings)}", *(f"  - {w}" for w in warnings)]
        lines.append(f"Supabase CLI ledger ({_CLI_LEDGER_SCHEMA}.{_CLI_LEDGER_TABLE}): {self._cli_ledger_line()}")
        return "\n".join(lines)

    def _warnings(self) -> list[str]:
        warnings: list[str] = []
        if self.orphans:
            warnings.append(_orphans_warning(self.orphans))
        if self.invalid_indexes:
            warnings.append(
                f"Schema app has INVALID indexes: {', '.join(self.invalid_indexes)}. Queries ignore an invalid index "
                "and writes still pay for it: drop it with DROP INDEX CONCURRENTLY and build it again, or let the "
                "CREATE INDEX CONCURRENTLY that is still running finish."
            )
        return warnings

    def _cli_ledger_line(self) -> str:
        if self.cli_ledger == "absent":
            return "not present."
        if self.cli_ledger == "unreadable":
            return "present, but this role cannot read it, so it was not checked."
        if self.cli_overlap:
            return (
                f"present; {len(self.cli_overlap)} of its versions are ours and missing from "
                "public.app_schema_migrations (see the problems)."
            )
        return "present, and it lists nothing of ours that public.app_schema_migrations lacks."


def _orphans(files: Sequence[Migration], ledger: Collection[str]) -> tuple[str, ...]:
    """The versions in ``ledger`` that no file of ``files`` has, in numeric order: applied migrations whose files are
    gone."""
    versions = {m.version for m in files}
    return tuple(sorted((v for v in ledger if v not in versions), key=int))


def _orphans_warning(orphans: Sequence[str]) -> str:
    """What ``plan`` reports and ``migrate`` logs for ``orphans``: a warning, which does not stop ``migrate``."""
    return (
        f"public.app_schema_migrations has versions with no migration file here: {', '.join(orphans)}. This checkout "
        "is older than the database, or a file was deleted (removing an integration deletes its migrations). "
        "`pnpm db:reset --yes` rebuilds a local database from the files here, and deletes its data."
    )


def _plan_from(
    files: Sequence[Migration],
    ledger: Mapping[str, str],
    cli_ledger: CliLedgerState,
    cli_versions: Collection[str],
    invalid: Sequence[str],
) -> MigrationPlan:
    """The plan for ``files`` against a database in this state: ``migrate``'s walk, without its writes.

    It asks each file the questions ``migrate`` asks, in its order, with the ledger as ``migrate`` would have it by
    then: a file ``migrate`` would apply is in the ledger for the files after it. It does not stop at the first
    problem, as ``migrate`` does, but lists them all.
    """
    problems: list[str] = []
    overlap = _cli_overlap(files, ledger, cli_versions)
    if overlap:
        problems.append(_cli_refusal(overlap))
    walked = dict(ledger)
    applied = 0
    pending: list[str] = []
    for migration in files:
        try:
            done = _is_applied(migration, walked)
        except MigrationError as problem:
            problems.append(str(problem))
            continue
        if done:
            applied += 1
            continue
        pending.append(migration.path.name)
        walked[migration.version] = migration.checksum
        try:
            _refuse_invalid_index(migration, migration.path.read_text(encoding="utf-8"), invalid)
        except MigrationError as problem:
            problems.append(str(problem))
    return MigrationPlan(
        applied=applied,
        pending=tuple(pending),
        problems=tuple(problems),
        orphans=_orphans(files, ledger),
        invalid_indexes=tuple(_qualified(index) for index in invalid),
        cli_ledger=cli_ledger,
        cli_overlap=overlap,
    )


def plan(url: str, directory: Path | None = None) -> MigrationPlan:
    """What ``migrate`` would do against ``url``, and what would make it refuse, without changing anything.

    One read-only transaction (a single snapshot of the ledger, the Supabase CLI's ledger and the indexes), no
    advisory lock, and no ledger DDL: a database without the ledger has every migration pending, and none is created.
    It is a snapshot all the same: a run that starts as this returns changes the answer, and nothing here holds it back.
    """
    files = discover(directory)
    with _connect(url) as conn:
        conn.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        conn.read_only = True
        conn.execute(f"SET LOCAL lock_timeout = '{_LOCK_TIMEOUT}'")  # a lock held on the ledger must not hang the plan
        ledger = _read_ledger(conn) if _table_exists(conn, "public", "app_schema_migrations") else {}
        cli_ledger, cli_versions = _read_cli_ledger(conn)
        invalid = _invalid_indexes(conn)
    return _plan_from(files, ledger, cli_ledger, cli_versions, invalid)


def migrate(url: str, directory: Path | None = None) -> list[str]:
    """Apply pending migrations in order, each in its own transaction.

    Refuses with ``MigrationError``, before it applies anything, when the Supabase CLI's ledger lists a migration of
    ours that our ledger lacks. Stops at, and does not apply, a file the ledger contradicts (``_is_applied``) and a
    pending migration that names an INVALID index (``_refuse_invalid_index``). ``plan`` reports all of these.

    Applied versions whose files are gone are logged as a warning, which names them and what rebuilds a local
    database (``plan`` lists them too), and the run goes on.
    """
    files = discover(directory)  # the CLI-ledger check below needs the versions before the first migration
    applied_now: list[str] = []
    with _connect(url, autocommit=True) as conn:
        with conn.transaction():
            conn.execute(_NO_STATEMENT_TIMEOUT)
            conn.execute(_LOCK)
            conn.execute(f"SET LOCAL lock_timeout = '{_LOCK_TIMEOUT}'")
            conn.execute(_LEDGER_DDL)
            _, cli_versions = _read_cli_ledger(conn)
            ledger = _read_ledger(conn)
            if overlap := _cli_overlap(files, ledger, cli_versions):
                raise MigrationError(_cli_refusal(overlap))
        if orphans := _orphans(files, ledger):
            logger.warning("%s", _orphans_warning(orphans))
        for migration in files:
            try:
                with conn.transaction():
                    # Serializes concurrent runs; the ledger is re-read under the lock.
                    conn.execute(_NO_STATEMENT_TIMEOUT)
                    conn.execute(_LOCK)
                    if _is_applied(migration, _read_ledger(conn)):
                        continue
                    text = migration.path.read_text(encoding="utf-8")
                    _refuse_invalid_index(migration, text, _invalid_indexes(conn))
                    conn.execute(f"SET LOCAL lock_timeout = '{_LOCK_TIMEOUT}'")  # after the advisory lock
                    conn.execute(text)
                    conn.execute(
                        "INSERT INTO public.app_schema_migrations (version, checksum) VALUES (%s, %s)",
                        (migration.version, migration.checksum),
                    )
            except psycopg.Error as error:
                error.add_note(
                    f"While applying {migration.path.name}. The files before it are applied; "
                    "`migrate --plan` lists what is left."
                )
                raise
            applied_now.append(migration.path.name)
    return applied_now


def seed(url: str, seed_file: Path | None = None) -> None:
    require_local_database(url, "seed synthetic data")
    seed_file = seed_file or repository_file("supabase", "seed.sql")
    # Runs as the local connecting role: seeding inserts rows into every
    # table, which neither runtime role is permitted to do.
    with _connect(url) as conn, conn.transaction():
        conn.execute(seed_file.read_text(encoding="utf-8"))


def reset(url: str) -> None:
    """Drop all application objects. Local databases only."""
    require_local_database(url, "reset the database")
    with _connect(url, autocommit=True) as conn:
        conn.execute("DROP SCHEMA IF EXISTS app CASCADE")
        conn.execute("DROP TABLE IF EXISTS public.app_schema_migrations")


def enable_api_login(url: str, password: str, role: str = APP_LOGIN_ROLE) -> None:
    """Let ``role`` log in with ``password``, which only a SCRAM-SHA-256 verifier computed here leaves this process.

    The role comes from the migrations, without LOGIN or a password. It is refused here if it has an attribute
    that would let a query skip row-level security, as the migrations refuse it. Run it again to rotate the password.
    """
    if len(password) < LOGIN_PASSWORD_MIN_LENGTH:
        raise MigrationError(f"The password for {role} must be at least {LOGIN_PASSWORD_MIN_LENGTH} characters.")
    with _connect(url) as conn:
        row = conn.execute(
            "SELECT rolsuper, rolbypassrls, rolcreaterole, rolreplication, rolinherit FROM pg_roles WHERE rolname = %s",
            (role,),
        ).fetchone()
        if row is None:
            raise MigrationError(f"The role {role} does not exist. Apply the migrations first: pnpm db:migrate.")
        unsafe = [
            name
            for name, present in zip(
                ("SUPERUSER", "BYPASSRLS", "CREATEROLE", "REPLICATION", "INHERIT"), row, strict=True
            )
            if present
        ]
        if unsafe:
            raise MigrationError(
                f"Refusing to enable {role}: it has {', '.join(unsafe)}. Run the migrations to see the fix."
            )
        verifier = conn.pgconn.encrypt_password(password.encode(), role.encode(), b"scram-sha-256").decode()
        conn.execute(sql.SQL("ALTER ROLE {} LOGIN PASSWORD {}").format(sql.Identifier(role), sql.Literal(verifier)))


def is_supabase_pooler(url: str) -> bool:
    """True if ``url`` names Supabase's shared pooler (``*.pooler.supabase.com``)."""
    return str(conninfo_to_dict(url).get("host") or "").endswith(_POOLER_HOST_SUFFIX)


def runtime_url_template(url: str, role: str = APP_LOGIN_ROLE) -> str | None:
    """Where the runtime ``DATABASE_URL`` goes: ``url``'s server and database, ``role``, and no password.

    On Supabase's shared pooler the port is the transaction mode's, whatever port ``url`` used: the owner
    connects to the session mode, and a runtime URL copied from it would pin a server connection per client.
    """
    params = conninfo_to_dict(url)
    host = str(params.get("host") or "")
    if not host or "," in host or host.startswith("/"):
        return None
    pooled = host.endswith(_POOLER_HOST_SUFFIX)
    ref = str(params.get("user") or "").partition(".")[2] if pooled else ""
    number = TRANSACTION_POOLER_PORT if pooled else params.get("port")
    port = f":{number}" if number else ""
    address = f"[{host}]" if ":" in host else host  # an IPv6 address
    database = quote(str(params.get("dbname") or ""), safe="")
    return f"postgresql://{role}{'.' + ref if ref else ''}:<password>@{address}{port}/{database}"
