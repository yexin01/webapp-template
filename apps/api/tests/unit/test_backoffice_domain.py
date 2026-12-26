"""The console's own rules: what class a failure is, and how runs and migrations read."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.modules.backoffice.domain import (
    OUTBOX_COUNT_CAP,
    EventGroup,
    Failure,
    FailureClass,
    JobState,
    MigrationState,
    RunRecord,
    classify_failure,
    compare_migrations,
    identifier,
    job_state,
    summarize,
)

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


def test_counting_stops_at_10_000_of_a_state() -> None:
    """docs/features/backoffice.md: the tests of the cap set it, so they would not notice another figure."""
    assert OUTBOX_COUNT_CAP == 10_000


def test_types_are_listed_by_name_and_no_event_is_younger_than_none() -> None:
    ahead = NOW + timedelta(seconds=3)  # an event that another machine's clock dated
    groups = [EventGroup("pending", "b.made", 1, ahead), EventGroup("dead", "a.made", 2, NOW)]
    summary = summarize(groups, NOW, 100)
    assert [counts.event_type for counts in summary.types] == ["a.made", "b.made"]
    assert summary.oldest_pending_age_seconds == 0
