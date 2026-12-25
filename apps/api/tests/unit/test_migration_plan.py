"""The migration plan without a database: how a file stands against a ledger, the plan built from that, the index
check, and what ``migrate --plan`` prints and refuses to connect to. The same checks against PostgreSQL, and the two
refusals of ``migrate`` itself, are in tests/integration/test_maintenance_commands.py.

``plan`` and ``migrate`` ask every file the same question (``_is_applied``) and every pending one the same about
INVALID indexes (``_refuse_invalid_index``), so the cases here also pin what ``migrate`` refuses, message for message.
"""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

import pytest

from app import cli
from app.kernel.infrastructure import migrations
from app.kernel.infrastructure.config import DatabaseSettings
from app.kernel.infrastructure.migrations import Migration, MigrationError, MigrationPlan

LINE_ENDINGS = {"LF": b"\n", "CRLF": b"\r\n"}
SECRET = "not-a-real-password-just-a-marker"
# A local host, not the template's database port: init-template moves that port, and its check fails on any file
# that still holds it. Locality is decided by the host alone.
LOCAL = f"postgresql://someuser:{SECRET}@127.0.0.1:5432/app"
REMOTE = f"postgresql://someuser:{SECRET}@db.example.com:5432/app"
UNREACHABLE = f"postgresql://someuser:{SECRET}@127.0.0.1:1/none"  # nothing listens on port 1


def write(directory: Path, files: dict[str, str]) -> list[Migration]:
    for name, text in files.items():
        (directory / name).write_text(text, encoding="utf-8")
    return migrations.discover(directory)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def refusal(migration: Migration, ledger: dict[str, str]) -> str:
    with pytest.raises(MigrationError) as raised:
        migrations._is_applied(migration, ledger)
    return str(raised.value)


# -- How one file stands against the ledger ------------------------------------------------------------------------


def test_a_file_the_ledger_holds_with_its_checksum_is_applied(tmp_path: Path) -> None:
    [probe] = write(tmp_path, {"1_probe.sql": "SELECT 1;\n"})
    assert migrations._is_applied(probe, {"1": probe.checksum}) is True


@pytest.mark.parametrize("ledger", [{}, {"1": "x"}, {"1": "x", "2": "y"}], ids=["empty", "older", "all older"])
def test_a_file_without_a_row_and_after_the_latest_applied_is_pending(tmp_path: Path, ledger: dict[str, str]) -> None:
    [probe] = write(tmp_path, {"3_next.sql": "SELECT 1;\n"})
    assert migrations._is_applied(probe, ledger) is False


def test_a_file_edited_after_it_was_applied_is_refused_in_the_words_migrate_always_used(tmp_path: Path) -> None:
    [probe] = write(tmp_path, {"1_probe.sql": "SELECT 2;\n"})
    message = refusal(probe, {"1": sha256(b"SELECT 1;\n")})
    assert message == (
        "Migration 1_probe.sql was modified after being applied. "
        "Create a new migration instead of editing an applied one."
    )


@pytest.mark.parametrize(("applied", "now"), [("LF", "CRLF"), ("CRLF", "LF")])
def test_a_file_whose_line_endings_changed_gets_its_own_message(tmp_path: Path, applied: str, now: str) -> None:
    text = b"SELECT 1;\n-- a second line\n"
    (tmp_path / "1_probe.sql").write_bytes(text.replace(b"\n", LINE_ENDINGS[now]))
    [probe] = migrations.discover(tmp_path)
    message = refusal(probe, {"1": sha256(text.replace(b"\n", LINE_ENDINGS[applied]))})
    assert message == (
        f"Migration 1_probe.sql: line endings changed since it was applied with {applied} (the text is the same, "
        f"so it is not a new migration). Restore the {applied} line endings, or set its checksum in "
        f"public.app_schema_migrations to {probe.checksum} to keep the new ones."
    )


def test_a_new_file_numbered_before_the_latest_applied_is_refused_in_the_words_migrate_always_used(
    tmp_path: Path,
) -> None:
    [probe] = write(tmp_path, {"2_late_branch.sql": "SELECT 1;\n"})
    assert refusal(probe, {"1": "x", "3": "y"}) == (
        "Migration 2_late_branch.sql is numbered before 3, which is already applied. "
        "Give it a version after the latest applied migration."
    )


def test_versions_are_compared_as_numbers_not_as_text(tmp_path: Path) -> None:
    """As text, "9" sorts after "10"; as a version it is earlier, and a file numbered 9 is refused after 10."""
    [probe] = write(tmp_path, {"9_probe.sql": "SELECT 1;\n"})
    assert "is numbered before 10," in refusal(probe, {"10": "x"})


def test_files_that_share_a_version_are_named(tmp_path: Path) -> None:
    with pytest.raises(MigrationError) as raised:
        write(
            tmp_path, {"1_a.sql": "SELECT 1;", "1_b.sql": "SELECT 2;", "2_c.sql": "SELECT 3;", "3_d.sql": "SELECT 4;"}
        )
    assert str(raised.value) == "Migrations share a version: 1_a.sql, 1_b.sql. Give each its own."


# -- The plan built from a database's state ------------------------------------------------------------------------


def plan_of(
    files: list[Migration],
    ledger: dict[str, str] | None = None,
    *,
    cli_ledger: migrations.CliLedgerState = "absent",
    cli_versions: frozenset[str] = frozenset(),
    invalid: list[str] | None = None,
) -> MigrationPlan:
    return migrations._plan_from(files, ledger or {}, cli_ledger, cli_versions, invalid or [])


def test_every_file_of_an_empty_database_is_pending_in_the_order_migrate_applies_them(tmp_path: Path) -> None:
    files = write(tmp_path, {"1_a.sql": "SELECT 1;", "2_b.sql": "SELECT 2;", "3_c.sql": "SELECT 3;"})
    assert plan_of(files) == MigrationPlan(
        applied=0,
        pending=("1_a.sql", "2_b.sql", "3_c.sql"),
        problems=(),
        orphans=(),
        invalid_indexes=(),
        cli_ledger="absent",
        cli_overlap=(),
    )


def test_each_file_is_in_exactly_one_class_and_the_problems_come_in_the_order_migrate_meets_them(
    tmp_path: Path,
) -> None:
    """An applied file, one edited after it was applied, one numbered before the latest applied (which is a ledger
    row with no file here), and two new ones. Migrate would stop at the first problem; the plan lists them all."""
    files = write(
        tmp_path,
        {
            "0_early.sql": "SELECT 0;",
            "1_applied.sql": "SELECT 1;",
            "2_edited.sql": "SELECT 22;",
            "3_applied.sql": "SELECT 3;",
            "5_new.sql": "SELECT 5;",
            "6_new.sql": "SELECT 6;",
        },
    )
    by_name = {m.path.name: m for m in files}
    ledger = {
        "1": by_name["1_applied.sql"].checksum,
        "2": sha256(b"SELECT 2;"),
        "3": by_name["3_applied.sql"].checksum,
        "4": "recorded by a newer checkout",
    }
    planned = plan_of(files, ledger)
    assert planned.applied == 2
    assert planned.pending == ("5_new.sql", "6_new.sql")
    assert planned.orphans == ("4",)
    assert planned.problems == (
        refusal(by_name["0_early.sql"], ledger),  # numbered before 4, the orphan: it counts as applied
        refusal(by_name["2_edited.sql"], ledger),
    )
    assert "is numbered before 4," in planned.problems[0]
    assert planned.applied + len(planned.pending) + len(planned.problems) == len(files)


def test_a_file_the_plan_would_apply_counts_as_applied_for_the_files_after_it(tmp_path: Path) -> None:
    """Sorted by name, 10_late.sql comes before 9_early.sql: migrate applies it, then finds the next one numbered
    before it. A plan that asked every file against the ledger as it was found would call both pending."""
    files = write(tmp_path, {"10_late.sql": "SELECT 1;", "9_early.sql": "SELECT 2;"})
    planned = plan_of(files)
    assert planned.pending == ("10_late.sql",)
    assert len(planned.problems) == 1
    assert "9_early.sql is numbered before 10," in planned.problems[0]


def test_a_problem_does_not_hide_the_files_after_it(tmp_path: Path) -> None:
    files = write(tmp_path, {"1_edited.sql": "SELECT 11;", "2_new.sql": "SELECT 2;"})
    planned = plan_of(files, {"1": sha256(b"SELECT 1;")})
    assert (planned.applied, planned.pending) == (0, ("2_new.sql",))
    assert len(planned.problems) == 1


def test_orphans_are_the_ledger_versions_without_a_file_in_numeric_order(tmp_path: Path) -> None:
    files = write(tmp_path, {"5_here.sql": "SELECT 5;"})
    planned = plan_of(files, {"5": files[0].checksum, "100": "x", "20": "y", "7": "z"})
    assert planned.orphans == ("7", "20", "100")
    assert planned.applied == 1
    assert planned.problems == ()  # an orphan is a warning: migrate ignores the row


# -- The Supabase CLI's ledger ---------------------------------------------------------------------------------------


def test_the_overlap_is_the_versions_the_cli_lists_that_are_ours_and_our_ledger_lacks(tmp_path: Path) -> None:
    files = write(tmp_path, {"1_a.sql": "SELECT 1;", "2_b.sql": "SELECT 2;", "3_c.sql": "SELECT 3;"})
    cli_versions = frozenset({"1", "2", "99"})
    assert migrations._cli_overlap(files, {"1": "x"}, cli_versions) == ("2",)
    assert migrations._cli_overlap(files, {}, cli_versions) == ("1", "2")
    assert migrations._cli_overlap(files, {"1": "x", "2": "y"}, cli_versions) == ()
    assert migrations._cli_overlap(files, {}, frozenset()) == ()


def test_an_overlap_is_the_first_problem_and_the_state_the_plan_reports(tmp_path: Path) -> None:
    files = write(tmp_path, {"1_a.sql": "SELECT 1;", "2_b.sql": "SELECT 2;"})
    planned = plan_of(files, {"1": files[0].checksum}, cli_ledger="read", cli_versions=frozenset({"1", "2"}))
    assert planned.cli_ledger == "read"
    assert planned.cli_overlap == ("2",)
    assert planned.problems == (migrations._cli_refusal(("2",)),)
    assert (planned.applied, planned.pending) == (1, ("2_b.sql",))  # what our ledger says is still reported


def test_the_overlap_comes_before_the_problems_of_the_files(tmp_path: Path) -> None:
    """``migrate`` looks at the Supabase CLI's ledger before it looks at the first file."""
    files = write(tmp_path, {"1_edited.sql": "SELECT 11;", "2_cli.sql": "SELECT 2;"})
    ledger = {"1": sha256(b"SELECT 1;")}
    planned = plan_of(files, ledger, cli_ledger="read", cli_versions=frozenset({"2"}))
    assert planned.problems == (migrations._cli_refusal(("2",)), refusal(files[0], ledger))


@pytest.mark.parametrize("state", ["absent", "unreadable"])
def test_an_absent_or_unreadable_cli_ledger_is_no_problem(tmp_path: Path, state: migrations.CliLedgerState) -> None:
    files = write(tmp_path, {"1_a.sql": "SELECT 1;"})
    planned = plan_of(files, cli_ledger=state)
    assert (planned.cli_ledger, planned.cli_overlap, planned.problems) == (state, (), ())


def test_the_refusal_says_what_was_found_why_it_cannot_go_on_and_what_the_repository_forbids() -> None:
    message = migrations._cli_refusal(("20261014000001", "20261014000002"))
    assert (
        "Supabase CLI's ledger (supabase_migrations.schema_migrations) lists 2 of this repository's migrations"
        in message
    )
    assert "public.app_schema_migrations lacks: 20261014000001, 20261014000002." in message
    assert "would fail on objects that already exist, or create them twice" in message
    assert "supabase/README.md forbids `supabase db push`" in message
    assert "pnpm db:migrate" in message


# -- INVALID indexes ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "CREATE INDEX IF NOT EXISTS dup_probe_v ON app.dup_probe (v);",
        "create index if not exists DUP_PROBE_V on app.dup_probe (v);",
        "REINDEX INDEX app.dup_probe_v;",
        'REINDEX INDEX "app"."dup_probe_v";',
        "ALTER INDEX APP.Dup_Probe_V RENAME TO other;",
        "DROP INDEX IF EXISTS app . dup_probe_v;",
        "REINDEX INDEX mydb.app.dup_probe_v;",
        "-- rebuilds dup_probe_v by hand first\nSELECT 1;",
        "dup_probe_v",
        "SELECT 'dup_probe_v';",
    ],
    ids=[
        "unqualified",
        "any case",
        "qualified",
        "quoted",
        "qualified in another case",
        "spaces around the dot",
        "qualified with the database",
        "a comment",
        "the whole text",
        "a string",
    ],
)
def test_a_text_that_names_the_index_as_a_whole_identifier_is_refused(text: str) -> None:
    assert migrations._names_index(text, "dup_probe_v")


@pytest.mark.parametrize(
    "text",
    [
        "SELECT 1;",
        "CREATE INDEX IF NOT EXISTS dup_probe_v2 ON app.dup_probe (v);",
        "CREATE INDEX IF NOT EXISTS dup_probe_vx ON app.dup_probe (v);",
        "CREATE INDEX IF NOT EXISTS old_dup_probe_v ON app.dup_probe (v);",
        "CREATE INDEX IF NOT EXISTS dup_probe_v$1 ON app.dup_probe (v);",
        "ALTER INDEX public.dup_probe_v RENAME TO other;",
        'ALTER INDEX "public"."dup_probe_v" RENAME TO other;',
        "ALTER INDEX myapp.dup_probe_v RENAME TO other;",
        "ALTER INDEX public . dup_probe_v RENAME TO other;",
        'ALTER INDEX "my schema"."dup_probe_v" RENAME TO other;',
        "SELECT dup_probe FROM app.t;",
    ],
    ids=[
        "unrelated",
        "digit after it",
        "letter after it",
        "prefixed",
        "dollar after it",
        "another schema",
        "another quoted schema",
        "a schema ending in app",
        "another schema, spaces around the dot",
        "another schema with a space in it",
        "a prefix of it",
    ],
)
def test_a_text_that_does_not_name_the_index_is_not_refused(text: str) -> None:
    assert not migrations._names_index(text, "dup_probe_v")


@pytest.mark.parametrize(
    ("index", "text"),
    [
        ("MixedCase", 'CREATE INDEX "MixedCase" ON app.t (v);'),
        ("MixedCase", "REINDEX INDEX app.mixedcase;"),
        ("weird.name$", 'DROP INDEX app."weird.name$";'),
        ("with space", 'DROP INDEX app."with space";'),
    ],
)
def test_names_that_need_quoting_are_matched_as_written(index: str, text: str) -> None:
    assert migrations._names_index(text, index)


@pytest.mark.parametrize(
    ("index", "written"),
    [
        ("dup_probe_v", "app.dup_probe_v"),
        ("_private1", "app._private1"),
        ("MixedCase", 'app."MixedCase"'),
        ("1st", 'app."1st"'),
        ("with space", 'app."with space"'),
        ('has"quote', 'app."has""quote"'),
    ],
)
def test_the_index_is_written_so_that_the_drop_statement_in_the_message_drops_that_index(
    index: str, written: str
) -> None:
    assert migrations._qualified(index) == written


def test_the_message_names_the_index_and_the_file_and_says_how_to_repair_it(tmp_path: Path) -> None:
    [probe] = write(tmp_path, {"7_index.sql": "CREATE INDEX IF NOT EXISTS dup_probe_v ON app.dup_probe (v);"})
    with pytest.raises(MigrationError) as raised:
        migrations._refuse_invalid_index(probe, probe.path.read_text(encoding="utf-8"), ["other_idx", "dup_probe_v"])
    message = str(raised.value)
    assert message.startswith(
        "Migration 7_index.sql names the index app.dup_probe_v, which is INVALID in this database:"
    )
    assert "`DROP INDEX CONCURRENTLY app.dup_probe_v;`" in message
    assert "build it again" in message
    assert (
        "CREATE INDEX CONCURRENTLY that is still running shows as INVALID too: let a running build finish first"
        in message
    )


def test_no_invalid_index_means_no_refusal(tmp_path: Path) -> None:
    [probe] = write(tmp_path, {"1_a.sql": "CREATE INDEX IF NOT EXISTS dup_probe_v ON app.dup_probe (v);"})
    migrations._refuse_invalid_index(probe, probe.path.read_text(encoding="utf-8"), [])


def test_a_pending_file_that_names_an_invalid_index_is_a_problem_and_still_pending(tmp_path: Path) -> None:
    files = write(
        tmp_path,
        {"1_names_it.sql": "CREATE INDEX IF NOT EXISTS dup_probe_v ON app.dup_probe (v);", "2_other.sql": "SELECT 1;"},
    )
    planned = plan_of(files, invalid=["dup_probe_v", "never_named"])
    assert planned.pending == ("1_names_it.sql", "2_other.sql")
    assert planned.invalid_indexes == ("app.dup_probe_v", "app.never_named")  # every one of them is listed
    [problem] = planned.problems
    assert problem.startswith("Migration 1_names_it.sql names the index app.dup_probe_v,")


def test_only_pending_files_are_checked_for_the_index_they_name(tmp_path: Path) -> None:
    """A migration applied long ago may name an index that is invalid since: it is not run again."""
    files = write(tmp_path, {"1_old.sql": "CREATE INDEX IF NOT EXISTS dup_probe_v ON app.dup_probe (v);"})
    planned = plan_of(files, {"1": files[0].checksum}, invalid=["dup_probe_v"])
    assert (planned.applied, planned.pending, planned.problems) == (1, (), ())
    assert planned.invalid_indexes == ("app.dup_probe_v",)


def test_an_invalid_index_no_file_names_is_listed_and_is_no_problem(tmp_path: Path) -> None:
    files = write(tmp_path, {"1_a.sql": "SELECT 1;"})
    planned = plan_of(files, invalid=["dup_probe_v"])
    assert (planned.problems, planned.invalid_indexes) == ((), ("app.dup_probe_v",))


# -- What the command prints ---------------------------------------------------------------------------------------


def test_a_plan_with_nothing_to_report_prints_the_counts_and_the_state_of_the_cli_ledger() -> None:
    clean = MigrationPlan(
        applied=14, pending=(), problems=(), orphans=(), invalid_indexes=(), cli_ledger="absent", cli_overlap=()
    )
    assert clean.report() == (
        "Applied: 14\nPending: 0\nSupabase CLI ledger (supabase_migrations.schema_migrations): not present."
    )


def test_a_plan_prints_pending_files_problems_and_warnings_each_under_its_count() -> None:
    plan = MigrationPlan(
        applied=3,
        pending=("20261207000100_a.sql", "20261207000110_b.sql"),
        problems=("Migration x.sql was modified after being applied. Create a new migration instead.",),
        orphans=("20260101000000", "20260202000000"),
        invalid_indexes=("app.idx_a", 'app."Idx_B"'),
        cli_ledger="read",
        cli_overlap=(),
    )
    lines = plan.report().splitlines()
    assert lines[:5] == [
        "Applied: 3",
        "Pending: 2",
        "  20261207000100_a.sql",
        "  20261207000110_b.sql",
        "Problems (migrate would refuse): 1",
    ]
    assert lines[5] == "  - Migration x.sql was modified after being applied. Create a new migration instead."
    assert lines[6] == "Warnings (migrate goes on): 2"
    assert lines[7].startswith(
        "  - public.app_schema_migrations has versions with no migration file here: 20260101000000, 20260202000000."
    )
    assert lines[8].startswith('  - Schema app has INVALID indexes: app.idx_a, app."Idx_B".')
    assert lines[9] == (
        "Supabase CLI ledger (supabase_migrations.schema_migrations): present, and it lists nothing of ours "
        "that public.app_schema_migrations lacks."
    )
    assert len(lines) == 10


@pytest.mark.parametrize(
    ("state", "overlap", "said"),
    [
        ("absent", (), "not present."),
        ("unreadable", (), "present, but this role cannot read it, so it was not checked."),
        ("read", (), "present, and it lists nothing of ours that public.app_schema_migrations lacks."),
        ("read", ("1", "2"), "present; 2 of its versions are ours and missing from public.app_schema_migrations"),
    ],
)
def test_the_state_of_the_cli_ledger_is_said_in_one_line(
    state: migrations.CliLedgerState, overlap: tuple[str, ...], said: str
) -> None:
    plan = MigrationPlan(
        applied=0, pending=(), problems=(), orphans=(), invalid_indexes=(), cli_ledger=state, cli_overlap=overlap
    )
    assert (
        plan.report()
        .splitlines()[-1]
        .startswith(f"Supabase CLI ledger (supabase_migrations.schema_migrations): {said}")
    )


# -- The command: the same target and the same --allow-remote rule as migrate -----------------------------------------


@pytest.fixture(autouse=True)
def command_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(DatabaseSettings.model_config, "env_file", None)  # never the developer's .env
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("DATABASE_URL", LOCAL)
    monkeypatch.delenv("MIGRATION_DATABASE_URL", raising=False)


def stub_plan(monkeypatch: pytest.MonkeyPatch, result: MigrationPlan) -> list[str]:
    """``migrations.plan``, and ``migrate``, replaced: the first records the URL it is asked about, the second fails."""
    asked: list[str] = []

    def plan(url: str, directory: Path | None = None) -> MigrationPlan:
        asked.append(url)
        return result

    def migrate(url: str, directory: Path | None = None) -> list[str]:
        raise AssertionError("a plan must not apply anything")

    monkeypatch.setattr(migrations, "plan", plan)
    monkeypatch.setattr(migrations, "migrate", migrate)
    return asked


CLEAN = MigrationPlan(
    applied=2, pending=("3_next.sql",), problems=(), orphans=(), invalid_indexes=(), cli_ledger="absent", cli_overlap=()
)
REFUSED = MigrationPlan(
    applied=2,
    pending=(),
    problems=("Migration 1_a.sql was modified after being applied. Create a new migration instead.",),
    orphans=(),
    invalid_indexes=(),
    cli_ledger="absent",
    cli_overlap=(),
)
WARNED = MigrationPlan(
    applied=2,
    pending=(),
    problems=(),
    orphans=("1",),
    invalid_indexes=("app.idx_a",),
    cli_ledger="unreadable",
    cli_overlap=(),
)


@pytest.mark.parametrize(
    ("result", "status"), [(CLEAN, 0), (WARNED, 0), (REFUSED, 1)], ids=["clean", "warnings", "refused"]
)
def test_the_plan_command_prints_the_report_and_exits_1_only_where_migrate_would_refuse(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], result: MigrationPlan, status: int
) -> None:
    asked = stub_plan(monkeypatch, result)
    assert cli.main(["migrate", "--plan"]) == status
    captured = capsys.readouterr()
    assert captured.out == result.report() + "\n"
    assert captured.err == ""
    assert asked == [LOCAL]


def test_the_migrate_command_without_plan_still_applies(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def migrate(url: str, directory: Path | None = None) -> list[str]:
        return ["1_a.sql"]

    def plan(url: str, directory: Path | None = None) -> MigrationPlan:
        raise AssertionError("migrate does not plan first")

    monkeypatch.setattr(migrations, "migrate", migrate)
    monkeypatch.setattr(migrations, "plan", plan)
    assert cli.main(["migrate"]) == 0
    assert capsys.readouterr().out == '{"applied": ["1_a.sql"]}\n'


def test_the_plan_command_refuses_a_remote_database_without_allow_remote(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Reading a remote database needs the owner's authorization too: nothing connects, and the refusal says what to do."""
    monkeypatch.setenv("DATABASE_URL", REMOTE)
    asked = stub_plan(monkeypatch, CLEAN)
    assert cli.main(["migrate", "--plan"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.strip() == (
        "The database is not local. Re-run with --allow-remote only with explicit owner authorization."
    )
    assert asked == []


def test_the_plan_command_reads_a_remote_database_with_allow_remote_and_prints_no_credential(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("DATABASE_URL", REMOTE)
    asked = stub_plan(monkeypatch, WARNED)
    assert cli.main(["migrate", "--plan", "--allow-remote"]) == 0
    captured = capsys.readouterr()
    assert asked == [REMOTE]
    assert SECRET not in captured.out + captured.err
    assert "someuser" not in captured.out + captured.err
    assert "db.example.com" not in captured.out + captured.err


def test_the_plan_command_uses_the_migration_url_when_there_is_one(monkeypatch: pytest.MonkeyPatch) -> None:
    owner = f"postgresql://owner:{SECRET}@127.0.0.1:5432/app"
    monkeypatch.setenv("MIGRATION_DATABASE_URL", owner)
    asked = stub_plan(monkeypatch, CLEAN)
    assert cli.main(["migrate", "--plan"]) == 0
    assert asked == [owner]


def test_the_plan_command_says_where_an_unreachable_database_is_in_one_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("DATABASE_URL", UNREACHABLE)
    assert cli.main(["migrate", "--plan"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.strip() == (
        "Cannot connect to the database at 127.0.0.1:1. Start the local one with `pnpm db:up`; "
        "otherwise check MIGRATION_DATABASE_URL or DATABASE_URL in .env."
    )
    assert SECRET not in captured.err


def test_arguments_built_without_plan_do_not_plan(monkeypatch: pytest.MonkeyPatch) -> None:
    """``cmd_migrate`` is called by code that builds the arguments itself, which may not know the new option."""
    asked: list[str] = []

    def migrate(url: str, directory: Path | None = None) -> list[str]:
        asked.append(url)
        return []

    def plan(url: str, directory: Path | None = None) -> MigrationPlan:
        raise AssertionError("not asked for")

    monkeypatch.setattr(migrations, "migrate", migrate)
    monkeypatch.setattr(migrations, "plan", plan)
    assert cli.cmd_migrate(argparse.Namespace(allow_remote=False)) == 0
    assert asked == [LOCAL]
