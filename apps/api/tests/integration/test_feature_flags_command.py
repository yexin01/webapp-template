"""The operator's command, ``python -m app.cli flags`` (FLAG-03, ADM-01, ENV-05): what it changes and records, what
it refuses with nothing written, and what it prints.

The database is seeded: ``alice`` (admin of ``acme``) and ``bob`` (admin of ``globex``, a member of ``acme``). The
projects module also declares a public and a private flag, as a module of an application would.
"""

from __future__ import annotations

import re
import threading
from typing import Any

import pytest

from app import bootstrap, cli
from app.kernel.feature_flags import FeatureFlag
from app.kernel.infrastructure import db as database
from app.kernel.infrastructure import migrations
from app.kernel.infrastructure.config import DatabaseSettings
from tests.conftest import make_settings, superuser_query

pytestmark = pytest.mark.db

ALICE = "00000000-0000-4000-8000-00000000a11c"
BOB = "00000000-0000-4000-8000-0000000000b0"
ACME = "00000000-0000-4000-8000-0000000a0001"
EXAMPLE = "feature_flags.example"
BOARD = "projects.new_board"
ENGINE = "projects.new_engine"
REMOTE = "postgresql://owner:hunter2@db.example.com:5432/postgres"


@pytest.fixture
def seeded(db: str, monkeypatch: pytest.MonkeyPatch) -> str:
    """The command's environment: the seeded test database as ``DATABASE_URL``, and the application it builds."""
    migrations.seed(db)
    monkeypatch.setitem(DatabaseSettings.model_config, "env_file", None)  # never a .env on this machine
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("DATABASE_URL", db)
    build_projects = bootstrap.build_projects

    def with_flags(*args: Any) -> Any:
        module = build_projects(*args)
        module.contribution.feature_flags += [
            FeatureFlag(BOARD, "A public flag made for the tests.", public=True),
            FeatureFlag(ENGINE, "A private flag made\n for the tests."),
        ]
        return module

    monkeypatch.setattr(bootstrap, "build_projects", with_flags)
    monkeypatch.setattr(bootstrap, "bootstrap", lambda: bootstrap.build_container(make_settings(database_url=db)))
    return db


def run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
    """``python -m app.cli flags <argv>``: its exit status, output and error output."""
    status = cli.main(["flags", *argv])
    out, err = capsys.readouterr()
    return status, out, err


def ran(capsys: pytest.CaptureFixture[str], *argv: str) -> str:
    status, out, err = run(capsys, *argv)
    assert (status, err) == (0, ""), (status, out, err)
    return out


def rules(url: str) -> list[tuple[Any, ...]]:
    return superuser_query(
        url,
        "SELECT key, org_id::text, user_id::text, enabled, share FROM app.feature_flag_rules ORDER BY 1, 2, 3",
    )


def audit(url: str) -> list[tuple[Any, ...]]:
    return superuser_query(
        url,
        "SELECT action, actor_user_id::text, org_id::text, target_type, target_id, outcome FROM app.audit_log "
        "WHERE target_type = 'feature_flag' ORDER BY id",
    )


def entry(verb: str, target: str) -> tuple[Any, ...]:
    """The entry of a change. It has no organization, whoever the rule is for: an organization's administrators may read
    its entries, and a key can name a feature nobody was told of (T-35)."""
    return (f"feature_flags:{verb}", None, None, "feature_flag", target, "succeeded")


def test_list_shows_each_declared_flag_on_a_line_of_its_own(seeded: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert ran(capsys, "list").splitlines() == [
        f"{EXAMPLE}  flag  default=off  public=yes  One more line on the Feature flags page.",
        f"{BOARD}  flag  default=off  public=yes  A public flag made for the tests.",
        f"{ENGINE}  flag  default=off  public=no  A private flag made for the tests.",
    ]
    assert audit(seeded) == []


@pytest.mark.parametrize("module", ["identity", "diagnostics"])
def test_every_module_declares_flags_the_ones_the_container_builds_later_too(
    seeded: str, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, module: str
) -> None:
    """Identity is a field of the container; diagnostics is built from the other modules, when first asked."""
    build = getattr(bootstrap, f"build_{module}")

    def with_one_more(*args: Any) -> Any:
        built = build(*args)
        built.contribution.feature_flags.append(FeatureFlag(f"{module}.one_more", "Another flag."))
        return built

    monkeypatch.setattr(bootstrap, f"build_{module}", with_one_more)

    assert f"{module}.one_more  flag  default=off  public=no  Another flag.\n" in ran(capsys, "list")


def test_set_and_clear_change_one_rule_each_and_record_the_value_before_and_after(
    seeded: str, capsys: pytest.CaptureFixture[str]
) -> None:
    told = [
        ran(capsys, "set", BOARD, "on"),
        ran(capsys, "set", BOARD, "on"),
        ran(capsys, "set", BOARD, "on", "--percent", "25"),
        ran(capsys, "set", BOARD, "off"),
        ran(capsys, "clear", BOARD),
        ran(capsys, "clear", BOARD),
    ]
    assert told == [
        f"{BOARD}  everyone  none -> on percent=100\n",
        f"{BOARD}  everyone  unchanged: on percent=100\n",
        f"{BOARD}  everyone  on percent=100 -> on percent=25\n",
        f"{BOARD}  everyone  on percent=25 -> off\n",
        f"{BOARD}  everyone  off -> none\n",
        f"{BOARD}  everyone  unchanged: none\n",
    ]
    assert rules(seeded) == []
    assert audit(seeded) == [
        entry("set", f"{BOARD} everyone: none -> on percent=100"),
        entry("set", f"{BOARD} everyone: on percent=100 -> on percent=25"),
        entry("set", f"{BOARD} everyone: on percent=25 -> off"),
        entry("clear", f"{BOARD} everyone: off -> none"),
    ]


def test_a_rule_for_an_organization_or_a_user_names_them_by_the_ids_the_api_shows(
    seeded: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert (
        ran(capsys, "set", BOARD, "on", "--org", "org_seedAcme") == f"{BOARD}  organization=org_seedAcme  none -> on\n"
    )
    assert ran(capsys, "set", BOARD, "off", "--org", ACME) == f"{BOARD}  organization=org_seedAcme  on -> off\n"
    assert ran(capsys, "set", BOARD, "off", "--user", ALICE.upper()) == f"{BOARD}  user={ALICE}  none -> off\n"

    assert rules(seeded) == [(BOARD, ACME, None, False, None), (BOARD, None, ALICE, False, None)]
    assert audit(seeded) == [
        entry("set", f"{BOARD} organization=org_seedAcme: none -> on"),
        entry("set", f"{BOARD} organization=org_seedAcme: on -> off"),
        entry("set", f"{BOARD} user={ALICE}: none -> off"),
    ]


def test_list_shows_the_rules_of_each_key_everyones_first_and_no_name_or_address(
    seeded: str, capsys: pytest.CaptureFixture[str]
) -> None:
    ran(capsys, "set", BOARD, "off", "--user", BOB)
    ran(capsys, "set", BOARD, "on", "--org", "org_seedGlobex")
    ran(capsys, "set", BOARD, "on", "--org", "org_seedAcme")
    ran(capsys, "set", BOARD, "on", "--percent", "10")

    listed = ran(capsys, "list")

    board = [line for line in listed.splitlines() if line.startswith(BOARD)]
    assert [re.sub(r"  set=\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$", "", line) for line in board] == [
        f"{BOARD}  flag  default=off  public=yes  A public flag made for the tests.",
        f"{BOARD}  everyone  on percent=10",
        f"{BOARD}  organization=org_seedAcme  on",
        f"{BOARD}  organization=org_seedGlobex  on",
        f"{BOARD}  user={BOB}  off",
    ]
    assert all(re.search(r"  set=\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$", line) for line in board[1:])
    assert "user_seed" not in listed
    assert "example.com" not in listed


@pytest.mark.parametrize(
    ("argv", "told"),
    [
        (
            ["set", "projects.nothing", "on"],
            "No module declares the flag 'projects.nothing': `python -m app.cli flags list`",
        ),
        (
            ["clear", "projects.nothing"],
            "No module declares the flag 'projects.nothing': `python -m app.cli flags list`",
        ),
        (["set", BOARD, "on", "--org", "org_nobody"], "No organization has the ID 'org_nobody'"),
        (["set", BOARD, "on", "--org", "00000000-0000-4000-8000-0000000fffff"], "No organization has the ID"),
        (["clear", BOARD, "--org", "org_nobody"], "No organization has the ID 'org_nobody'"),
        (["set", BOARD, "on", "--user", "00000000-0000-4000-8000-0000000fffff"], "No user has the ID"),
        (["set", BOARD, "on", "--user", "user_seed_alice"], "the user_id of GET /api/v1/me"),
        (["clear", BOARD, "--user", "nobody"], "No user has the ID 'nobody'"),
        (["set", BOARD, "on", "--percent", "101"], "A share is 0 to 100 percent of users."),
        (["set", BOARD, "on", "--percent", "-1"], "A share is 0 to 100 percent of users."),
        (["set", BOARD, "off", "--percent", "50"], "A share goes with a rule that is on"),
        (["set", BOARD, "on", "--percent", "50", "--org", "org_seedAcme"], "everyone's rule only"),
        (["set", BOARD, "on", "--percent", "50", "--user", ALICE], "everyone's rule only"),
    ],
)
def test_a_change_that_is_refused_writes_nothing_and_says_why(
    seeded: str, capsys: pytest.CaptureFixture[str], argv: list[str], told: str
) -> None:
    status, out, err = run(capsys, *argv)

    assert (status, out) == (2, "")
    assert told in err, err
    assert err.count("\n") == 1  # one line, no traceback
    assert rules(seeded) == []
    assert audit(seeded) == []


@pytest.mark.parametrize(
    "argv",
    [
        ["set", BOARD, "on", "--org", "org_seedAcme", "--user", ALICE],
        ["clear", BOARD, "--org", "org_seedAcme", "--user", ALICE],
        ["set", BOARD, "maybe"],
        ["set", BOARD, "on", "--percent", "half"],
        ["set", BOARD],
    ],
)
def test_arguments_that_do_not_go_together_stop_the_command(
    seeded: str, capsys: pytest.CaptureFixture[str], argv: list[str]
) -> None:
    with pytest.raises(SystemExit) as stopped:
        cli.main(["flags", *argv])
    assert stopped.value.code == 2
    assert rules(seeded) == []
    assert audit(seeded) == []


@pytest.mark.parametrize("subject", ["users", "organizations"])
def test_a_deleted_user_or_organization_takes_no_rule(
    seeded: str, capsys: pytest.CaptureFixture[str], subject: str
) -> None:
    option, row = ("--user", ALICE) if subject == "users" else ("--org", ACME)
    superuser_query(seeded, f"UPDATE app.{subject} SET deleted_at = now() WHERE id = %s", (row,))

    status, _, err = run(capsys, "set", BOARD, "on", option, row)

    assert status == 2
    assert "has the ID" in err
    assert rules(seeded) == []


def test_the_rules_of_a_flag_that_was_removed_are_listed_and_cleared_only_as_such(
    seeded: str, capsys: pytest.CaptureFixture[str]
) -> None:
    superuser_query(
        seeded,
        "INSERT INTO app.feature_flag_rules (key, enabled, share) VALUES ('projects.gone', true, 100)",
    )
    listed = ran(capsys, "list")
    assert "projects.gone  undeclared  its rules are ignored\n" in listed
    assert "projects.gone  everyone  on percent=100  set=" in listed

    status, _, err = run(capsys, "set", "projects.gone", "off")
    assert status == 2, err
    status, _, err = run(capsys, "clear", "projects.gone")
    assert status == 2, err
    assert "--undeclared" in err
    assert len(rules(seeded)) == 1

    assert ran(capsys, "clear", "projects.gone", "--undeclared") == "projects.gone  everyone  on percent=100 -> none\n"
    assert rules(seeded) == []
    assert audit(seeded) == [entry("clear", "projects.gone everyone: on percent=100 -> none")]


@pytest.mark.parametrize("argv", [["list"], ["set", BOARD, "on"], ["clear", BOARD]], ids=["list", "set", "clear"])
def test_a_database_that_is_not_local_needs_allow_remote(
    seeded: str, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, argv: list[str]
) -> None:
    monkeypatch.setenv("DATABASE_URL", REMOTE)

    def never() -> Any:
        raise AssertionError("the application was built for a database that is not local")

    monkeypatch.setattr(bootstrap, "bootstrap", never)

    status, out, err = run(capsys, *argv)

    assert (status, out) == (1, "")
    assert "The database is not local. Re-run with --allow-remote only with explicit owner authorization." in err
    assert "hunter2" not in err


def test_allow_remote_lets_the_command_change_a_database_that_is_not_local(
    seeded: str, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATABASE_URL", REMOTE)  # what the guard reads; the application is still the test database's

    assert ran(capsys, "set", BOARD, "on", "--allow-remote") == f"{BOARD}  everyone  none -> on percent=100\n"
    assert len(rules(seeded)) == 1


def test_a_change_and_its_audit_entry_are_one_transaction(
    seeded: str, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def refused(*_: Any) -> None:
        raise RuntimeError("the audit log refused the entry")

    monkeypatch.setattr(database, "insert_audit_entry", refused)

    with pytest.raises(RuntimeError, match="the audit log refused"):
        cli.main(["flags", "set", BOARD, "on"])
    assert rules(seeded) == []


def test_changes_made_at_once_leave_one_rule_and_each_records_the_value_it_replaced(seeded: str) -> None:
    container = bootstrap.bootstrap()
    service = container.feature_flags.service
    together = threading.Barrier(8)
    failed: list[BaseException] = []

    def change(share: int) -> None:
        try:
            together.wait(10)
            service.set_rule(BOARD, on=True, percent=share)
        except BaseException as exc:  # noqa: BLE001 - kept, to fail the test with it
            failed.append(exc)

    threads = [threading.Thread(target=change, args=(10 * n,)) for n in range(8)]
    try:
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
    finally:
        container.close()

    assert failed == []
    [(_, _, _, _, share)] = rules(seeded)
    changes = [target.split(": ", 1)[1].split(" -> ") for *_, target, _ in audit(seeded)]
    assert changes[0][0] == "none"
    assert [before for before, _ in changes[1:]] == [after for _, after in changes[:-1]]
    assert changes[-1][1] == f"on percent={share}"
    assert len(changes) == 8
