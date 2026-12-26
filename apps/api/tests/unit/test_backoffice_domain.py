"""The console's own rules: what class a failure is, how runs and migrations read, and what a deployed bundle has."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.modules.backoffice.adapters import CheckoutMigrations
from app.modules.backoffice.domain import (
    Failure,
    FailureClass,
    JobState,
    MigrationState,
    RunRecord,
    classify_failure,
    compare_migrations,
    identifier,
    job_state,
)

API_DIR = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 26, 12, tzinfo=UTC)
SECRET = "tenant-text-7f3a91c4"


@pytest.mark.parametrize(
    ("last_error", "failure"),
    [
        (None, None),
        ("handlers failed: mail.send", Failure(FailureClass.HANDLER_FAILED, ("mail.send",))),
        ("handlers failed: mail.send, audit.note", Failure(FailureClass.HANDLER_FAILED, ("mail.send", "audit.note"))),
        ("handlers failed: " + SECRET, Failure(FailureClass.HANDLER_FAILED, ())),
        (f"handlers failed: {SECRET}, audit.note", Failure(FailureClass.HANDLER_FAILED, ("audit.note",))),
        # A list cut short where the column ends: the half name is no handler's.
        ("handlers failed: mail.send, audit.no", Failure(FailureClass.HANDLER_FAILED, ("mail.send",))),
        ("lease expired: the worker stopped or timed out", Failure(FailureClass.LEASE_EXPIRED)),
        ("no code of this release declares the event type", Failure(FailureClass.UNKNOWN_EVENT_TYPE)),
        (
            "no attempts left: OUTBOX_MAX_ATTEMPTS is lower than the attempts already made",
            Failure(FailureClass.ATTEMPTS_EXHAUSTED),
        ),
        # Only the whole message is a class: the same words with more after them may be anything.
        (f"lease expired: the worker stopped or timed out {SECRET}", Failure(FailureClass.OTHER)),
        (f"put off by: {SECRET}", Failure(FailureClass.OTHER)),
        (SECRET, Failure(FailureClass.OTHER)),
        ("", Failure(FailureClass.OTHER)),
    ],
)
def test_a_failure_is_a_class_and_the_handlers_this_release_registers(
    last_error: str | None, failure: Failure | None
) -> None:
    found = classify_failure(last_error, ["mail.send", "audit.note"])
    assert found == failure
    assert SECRET not in repr(found)


@pytest.mark.parametrize(
    ("value", "kept"),
    [
        ("RuntimeError", True),
        ("psycopg.errors.UniqueViolation", True),
        ("NOT_FOUND", True),
        ("a" * 80, True),
        ("a" * 81, False),
        ("two words", False),
        ("id=42", False),
        ("1st", False),
        ("", False),
        (None, False),
    ],
)
def test_only_an_identifier_is_shown_as_a_class_or_code(value: str | None, kept: bool) -> None:
    assert identifier(value) == (value if kept else None)


def run(outcome: str | None, age: timedelta) -> RunRecord:
    return RunRecord("sample-job", NOW - age, NOW - age if outcome else None, outcome, None, None)


@pytest.mark.parametrize(
    ("record", "state"),
    [
        (None, JobState.NEVER),
        (run("succeeded", timedelta(days=30)), JobState.SUCCEEDED),
        (run("failed", timedelta(days=30)), JobState.FAILED),
        (run(None, timedelta()), JobState.RUNNING),
        (run(None, timedelta(minutes=15) - timedelta(microseconds=1)), JobState.RUNNING),
        (run(None, timedelta(minutes=15)), JobState.UNFINISHED),
    ],
)
def test_a_run_with_no_end_is_running_until_no_run_could_still_be(record: RunRecord | None, state: JobState) -> None:
    assert job_state(record, NOW, timedelta(minutes=15)) is state


def test_the_migrations_a_release_carries_against_those_applied() -> None:
    applied = {"20260101000000": NOW, "20260301000000": NOW}
    report = compare_migrations(applied, ["20260101000000", "20260201000000", "20260401000000"])
    assert (report.files_present, report.pending) == (True, 2)
    assert [(m.version, m.state) for m in report.migrations] == [
        ("20260401000000", MigrationState.PENDING),
        ("20260301000000", MigrationState.NOT_IN_RELEASE),
        ("20260201000000", MigrationState.PENDING),
        ("20260101000000", MigrationState.APPLIED),
    ]
    assert [m.applied_at for m in report.migrations] == [None, NOW, None, NOW]


def test_without_the_files_nothing_is_said_to_be_pending() -> None:
    report = compare_migrations({"20260101000000": NOW}, None)
    assert (report.files_present, report.pending) == (False, None)
    assert [(m.version, m.state) for m in report.migrations] == [("20260101000000", MigrationState.APPLIED)]


def test_a_checkout_has_its_migration_files() -> None:
    versions = CheckoutMigrations().versions()
    assert versions is not None
    assert versions == sorted(versions)
    assert "20261226000400" in versions


def test_a_deployed_bundle_has_none_and_says_so_without_failing(tmp_path: Path) -> None:
    """A bundle holds only the API package (DEC-001), so the console has nothing to compare what is applied with."""
    task = tmp_path / "var" / "task"
    shutil.copytree(API_DIR / "app", task / "app", ignore=shutil.ignore_patterns("__pycache__"))
    probe = (
        "from app.modules.backoffice.adapters import CheckoutMigrations\n"
        f"assert __import__('app').__file__.startswith({str(task)!r})\n"
        "print(CheckoutMigrations().versions())\n"
    )
    done = subprocess.run(  # noqa: S603 (fixed interpreter and script)
        [sys.executable, "-c", probe],
        cwd=task,
        env={"PATH": os.environ.get("PATH", ""), "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-3000:]
    assert done.stdout.strip() == "None"
