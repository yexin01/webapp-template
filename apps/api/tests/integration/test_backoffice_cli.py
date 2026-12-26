"""The commands behind the console: ``outbox dead`` lists the dead events, ``outbox retry`` puts them back, and
``job`` records what the console shows. Each is run as an operator runs it, in a process of its own.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest

from app.kernel.events import StoredEvent
from app.modules.projects.domain import ProjectCreated
from tests.conftest import Harness, superuser_query
from tests.integration.test_backoffice import DEAD, MARKER, outbox_row, read, record_event, seed
from tests.integration.test_diagnostics import audit_rows
from tests.integration.test_diagnostics_access import OPERATORS

pytestmark = pytest.mark.db

API_DIR = Path(__file__).resolve().parents[2]


def run(url: str, *arguments: str) -> subprocess.CompletedProcess[str]:
    """``python -m app.cli`` in a process of its own, configured by the environment given here alone."""
    env = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONDONTWRITEBYTECODE": "1",
        "APP_ENV": "test",
        "DATABASE_URL": url,
    }
    return subprocess.run(  # noqa: S603 - this interpreter, the CLI module, and the arguments a test passes
        [sys.executable, "-m", "app.cli", *arguments],
        cwd=API_DIR,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def answer(done: subprocess.CompletedProcess[str]) -> Any:
    """The command's answer: the last line of its output. The lines before it are its log."""
    return json.loads(done.stdout.splitlines()[-1])


def logged(done: subprocess.CompletedProcess[str], message: str) -> list[dict[str, Any]]:
    lines = [json.loads(line) for line in done.stdout.splitlines()[:-1] if line.startswith("{")]
    return [line for line in lines if line.get("msg") == message]


@pytest.fixture
def operator(make_harness: Callable[..., Harness]) -> Harness:
    return make_harness(OPERATORS)


def test_dead_lists_the_dead_events_newest_first_without_a_payload(operator: Harness) -> None:
    ids = seed(
        operator,
        "dead",
        "projects.created",
        3,
        attempts=10,
        last_error=MARKER,
        payload={"text": MARKER},
    )
    seed(operator, "pending", "projects.created", 1)
    done = run(operator.database_url, "outbox", "dead")
    assert done.returncode == 0, done.stderr
    body = answer(done)
    assert body["more"] is False
    assert [e["id"] for e in body["events"]] == [str(i) for i in ids]
    first = body["events"][0]
    assert set(first) == {"id", "event_type", "attempts", "occurred_at", "due_at", "failure", "handlers"}
    assert (first["event_type"], first["attempts"], first["failure"], first["handlers"]) == (
        "projects.created",
        10,
        "other",
        [],
    )
    assert MARKER not in done.stdout + done.stderr
    [line] = logged(done, "outbox_dead_events_listed")
    assert line["events"] == 3


@pytest.mark.parametrize(("limit", "listed", "more"), [(2, 2, True), (3, 3, False), (100, 3, False)])
def test_dead_is_bounded_and_says_when_there_are_more(operator: Harness, limit: int, listed: int, more: bool) -> None:
    seed(operator, "dead", "projects.created", 3)
    done = run(operator.database_url, "outbox", "dead", "--limit", str(limit))
    assert done.returncode == 0, done.stderr
    body = answer(done)
    assert (len(body["events"]), body["more"]) == (listed, more)


@pytest.mark.parametrize("arguments", [["dead", "--limit", "0"], ["dead", "--limit", "101"], ["retry", "not-a-uuid"]])
def test_arguments_out_of_bounds_are_refused_before_anything_is_read(operator: Harness, arguments: list[str]) -> None:
    done = run(operator.database_url, "outbox", *arguments)
    assert done.returncode == 2
    assert done.stdout == ""


def test_retry_refuses_more_than_a_hundred_events_and_changes_none(operator: Harness) -> None:
    ids = seed(operator, "dead", "projects.created", 101)
    done = run(operator.database_url, "outbox", "retry", *[str(i) for i in ids])
    assert done.returncode == 2
    assert "At most 100" in done.stderr
    assert superuser_query(operator.database_url, "SELECT count(*) FROM app.outbox WHERE status = 'dead'") == [(101,)]
    assert audit_rows(operator) == []


def test_retry_puts_a_dead_event_back_and_a_drain_delivers_it(operator: Harness) -> None:
    delivered: list[StoredEvent] = []
    operator.container.kernel.handlers.subscribe(ProjectCreated, "test.ok", delivered.append)
    record_event(operator)
    [(event_id,)] = superuser_query(operator.database_url, "SELECT id FROM app.outbox")
    superuser_query(
        operator.database_url,
        "UPDATE app.outbox SET status = 'dead', attempts = 10, last_error = 'handlers failed: projects.analytics'",
    )
    done = run(operator.database_url, "outbox", "retry", str(event_id))
    assert done.returncode == 0, done.stderr
    assert answer(done) == {"retried": [str(event_id)], "not_dead": []}
    status, attempts, available_at, locked_until, processed_at, last_error = outbox_row(operator, event_id)
    assert (status, attempts, locked_until, processed_at, last_error) == ("pending", 0, None, None, None)
    # Due now, by the command's own clock.
    assert timedelta(0) <= datetime.now(UTC) - available_at < timedelta(minutes=2)
    [line] = logged(done, "outbox_event_retried")
    assert (line["event_id"], line["event_type"]) == (str(event_id), "projects.created")
    # What the retry clears from the row, kept in the log: how many attempts it had used, and why it was dead.
    assert (line["attempts"], line["failure"], line["handlers"]) == (10, "handler_failed", ["projects.analytics"])
    # ADM-01: one entry for what was changed, with no actor (nobody is signed in there) and no payload.
    assert audit_rows(operator) == [(None, None, "outbox:retry", "outbox_event", str(event_id), "succeeded", None)]
    operator.clock.current = available_at + timedelta(seconds=1)
    report = operator.container.kernel.outbox.drain()
    assert (report.processed, len(delivered)) == (1, 1)


def test_retry_leaves_what_is_not_dead_alone_and_says_so(operator: Harness) -> None:
    [dead] = seed(operator, "dead", "projects.created", 1)
    [pending] = seed(operator, "pending", "projects.created", 1, attempts=2)
    [processed] = seed(operator, "processed", "projects.created", 1)
    [leased] = seed(operator, "processing", "projects.created", 1)
    unknown = uuid4()
    before = [outbox_row(operator, i) for i in (pending, processed, leased)]
    asked = [dead, pending, processed, leased, unknown, dead, unknown]  # one asked twice counts once
    done = run(operator.database_url, "outbox", "retry", *[str(i) for i in asked])
    assert done.returncode == 1
    assert answer(done) == {
        "retried": [str(dead)],
        "not_dead": [str(i) for i in (pending, processed, leased, unknown)],
    }
    assert [outbox_row(operator, i) for i in (pending, processed, leased)] == before
    assert [row[4] for row in audit_rows(operator)] == [str(dead)]
    again = run(operator.database_url, "outbox", "retry", str(dead))
    assert (again.returncode, answer(again)) == (1, {"retried": [], "not_dead": [str(dead)]})
    assert len(audit_rows(operator)) == 1


def test_a_retried_event_is_no_longer_in_the_console_s_dead_events(operator: Harness) -> None:
    [event_id] = seed(operator, "dead", "projects.created", 1)
    assert len(read(operator, DEAD)["items"]) == 1
    assert run(operator.database_url, "outbox", "retry", str(event_id)).returncode == 0
    assert read(operator, DEAD)["items"] == []


@pytest.mark.parametrize("arguments", [["dead"], ["retry", "0f9d6f0e-6c1d-4a7a-9b1a-6b8e1f1c2d3e"]])
def test_a_database_that_is_not_local_is_refused_without_the_flag(arguments: list[str]) -> None:
    url = "postgresql://app:unused@db.example.invalid:5432/postgres"
    refused = run(url, "outbox", *arguments)
    assert refused.returncode == 1
    assert "not local" in refused.stderr
    assert refused.stdout == ""
    allowed = run(url, "outbox", *arguments, "--allow-remote")  # tries to connect, to a name that does not resolve
    assert allowed.returncode == 1
    assert "not local" not in allowed.stderr
    assert "Cannot connect to the database at db.example.invalid" in allowed.stderr


def test_a_database_that_is_down_is_reported_with_the_url_the_api_uses() -> None:
    done = run("postgresql://app:unused@127.0.0.1:1/unused", "outbox", "dead")
    assert done.returncode == 1
    assert "Cannot connect to the database at 127.0.0.1:1" in done.stderr
    assert "check DATABASE_URL in .env" in done.stderr
    assert "MIGRATION_DATABASE_URL" not in done.stderr


def test_the_job_command_records_the_run_the_console_shows(operator: Harness) -> None:
    done = run(operator.database_url, "job", "prune-expired")
    assert done.returncode == 0, done.stderr
    [job] = [j for j in read(operator, "/api/v1/backoffice/job-runs")["items"] if j["name"] == "prune-expired"]
    assert job["state"] == "succeeded"
    assert job["started_at"] is not None
    assert job["ended_at"] is not None


def test_nothing_the_commands_print_carries_a_payload_or_an_error(operator: Harness) -> None:
    ids = seed(operator, "dead", "projects.created", 2, last_error=f"handlers failed: {MARKER}", payload={"t": MARKER})
    for arguments in (["dead"], ["retry", str(ids[0])], ["retry", str(UUID(int=1))]):
        done = run(operator.database_url, "outbox", *arguments)
        assert MARKER not in done.stdout + done.stderr, arguments
