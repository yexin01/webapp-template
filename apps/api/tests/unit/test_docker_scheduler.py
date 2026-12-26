"""The job scheduler of the container stack, docker/api/scheduler.py (spec §10.16, HOST-04, HOST-05).

It runs in the API image as a program of its own, so it is loaded here by path. The schedule it runs is vercel.json's:
there is no second copy, and test_vercel_cron_config_matches_the_job_registry (test_outbox_jobs.py) holds vercel.json
to the registered jobs.
"""

from __future__ import annotations

import importlib.util
import json
import logging
import os
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from app.kernel.infrastructure.config import CoreSettings, core_problems

REPO_ROOT = Path(__file__).resolve().parents[4]
SCHEDULER_PATH = REPO_ROOT / "docker" / "api" / "scheduler.py"
SECRET = "a-cron-secret-of-thirty-two-characters-or-more"


def load_scheduler() -> ModuleType:
    spec = importlib.util.spec_from_file_location("docker_scheduler", SCHEDULER_PATH)
    assert spec
    assert spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclass needs the module to be importable while it is read
    spec.loader.exec_module(module)
    return module


scheduler = load_scheduler()


def at(year: int, month: int, day: int, hour: int, minute: int) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


# -- The schedule ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("expression", "matching", "not_matching"),
    [
        ("15 2 * * *", [at(2026, 1, 1, 2, 15)], [at(2026, 1, 1, 2, 16), at(2026, 1, 1, 3, 15)]),
        ("*/15 * * * *", [at(2026, 1, 1, 0, 0), at(2026, 1, 1, 23, 45)], [at(2026, 1, 1, 0, 10)]),
        ("0 1-3,22 * * *", [at(2026, 1, 1, 2, 0), at(2026, 1, 1, 22, 0)], [at(2026, 1, 1, 4, 0)]),
        ("5-59/20 0 * * *", [at(2026, 1, 1, 0, 5), at(2026, 1, 1, 0, 45)], [at(2026, 1, 1, 0, 0)]),
        ("0 0 1 2 *", [at(2026, 2, 1, 0, 0)], [at(2026, 3, 1, 0, 0), at(2026, 2, 2, 0, 0)]),
        # 0 is Sunday: 2026-12-27 is a Sunday, the 28th a Monday.
        ("0 0 * * 0", [at(2026, 12, 27, 0, 0)], [at(2026, 12, 28, 0, 0)]),
        ("0 0 * * 1-5", [at(2026, 12, 28, 0, 0)], [at(2026, 12, 26, 0, 0), at(2026, 12, 27, 0, 0)]),
    ],
)
def test_a_cron_expression_matches_its_minutes(
    expression: str, matching: list[datetime], not_matching: list[datetime]
) -> None:
    schedule = scheduler.parse_expression(expression)
    assert all(schedule.matches(moment) for moment in matching)
    assert not any(schedule.matches(moment) for moment in not_matching)


@pytest.mark.parametrize(
    "expression",
    [
        "0 0 * *",
        "0 0 * * * *",
        "60 0 * * *",
        "0 24 * * *",
        "0 0 0 * *",
        "0 0 32 * *",
        "0 0 * 13 *",
        "0 0 * * 7",
        "0 0 * JAN *",
        "0 0 * * MON",
        "5/10 0 * * *",
        "*/0 0 * * *",
        "10-5 0 * * *",
        "1,,2 0 * * *",
        "-1 0 * * *",
        "0 0 1 * 1",  # Vercel refuses both the day of the month and the day of the week
        "0 0 1 * 0",
    ],
)
def test_an_expression_that_could_be_read_two_ways_is_refused(expression: str) -> None:
    with pytest.raises(ValueError, match=r"cron|range|step|restricted"):
        scheduler.parse_expression(expression)


def test_every_cron_of_vercel_json_is_scheduled_as_written() -> None:
    """The drift check of the two schedules: there is one. A schedule this cannot read fails here, not in a container."""
    declared = json.loads((REPO_ROOT / "vercel.json").read_text())["crons"]
    crons = scheduler.load_crons(REPO_ROOT / "vercel.json")
    assert [{"path": cron.path, "schedule": cron.expression} for cron in crons] == declared
    assert crons, "vercel.json schedules no job"
    for cron in crons:
        assert cron.schedule == scheduler.parse_expression(cron.expression)
        assert cron.path.startswith("/api/v1/jobs/")


def test_a_schedule_that_cannot_be_read_stops_the_start(tmp_path: Path) -> None:
    path = tmp_path / "vercel.json"
    path.write_text(json.dumps({"crons": [{"path": "/api/v1/jobs/x", "schedule": "@daily"}]}))
    with pytest.raises(ValueError, match="five fields"):
        scheduler.load_crons(path)


# -- The loop -------------------------------------------------------------------------------------------------------


class Time:
    """A clock that moves only when the loop waits, as far as asked (or further, as a sleeping machine would)."""

    def __init__(self, start: datetime, late: tuple[float, ...] = (), waits: int = 5) -> None:
        self.now = start.timestamp()
        self.late = list(late)  # how much later (or, negative, sooner) than asked each wait ends
        self.left = waits
        self.stop = threading.Event()

    def __call__(self) -> float:
        return self.now

    def wait(self, seconds: float) -> None:
        self.left -= 1
        self.now += seconds + (self.late.pop(0) if self.late else 0.0)
        if not self.left:
            self.stop.set()


def fired_by(crons: list[Any], clock: Time) -> list[tuple[str, str]]:
    fired: list[tuple[str, str]] = []

    def fire(cron: Any) -> None:
        fired.append((cron.path, datetime.fromtimestamp(clock.now, UTC).strftime("%H:%M")))

    scheduler.run_forever(crons, fire, stop=clock.stop, clock=clock, wait=clock.wait)
    return fired


def crons(**schedules: str) -> list[Any]:
    return [scheduler.Cron(f"/api/v1/jobs/{name}", s, scheduler.parse_expression(s)) for name, s in schedules.items()]


def test_each_job_fires_at_its_minute_and_once() -> None:
    clock = Time(at(2026, 1, 1, 2, 13), waits=6)
    fired = fired_by(crons(a="15 2 * * *", b="*/2 * * * *"), clock)
    assert fired == [
        ("/api/v1/jobs/b", "02:14"),
        ("/api/v1/jobs/a", "02:15"),
        ("/api/v1/jobs/b", "02:16"),
        ("/api/v1/jobs/b", "02:18"),
    ]


def test_the_minute_the_process_started_in_is_not_run_again() -> None:
    clock = Time(at(2026, 1, 1, 2, 15), waits=2)
    assert fired_by(crons(a="15 2 * * *"), clock) == []


def test_a_minute_that_passed_while_asleep_is_not_run_later() -> None:
    clock = Time(at(2026, 1, 1, 2, 0), late=(3600.0,), waits=2)
    assert fired_by(crons(a="15 2 * * *"), clock) == []


def test_a_wait_that_ends_early_waits_again() -> None:
    clock = Time(at(2026, 1, 1, 2, 14), late=(-30.0,), waits=3)
    assert fired_by(crons(a="15 2 * * *"), clock) == [("/api/v1/jobs/a", "02:15")]


def test_a_clock_set_back_is_followed_instead_of_waited_for() -> None:
    """A host whose clock ran ahead and is corrected. Without this, no job would run until the clock passed the old
    time again, which is as long as it was wrong, while the health check, fed by an old heartbeat, said all was well."""
    clock = Time(at(2026, 1, 2, 2, 10), late=(-86_400.0,), waits=7)  # set back a day during the first wait
    waited: list[float] = []
    fired: list[datetime] = []

    def wait(seconds: float) -> None:
        waited.append(seconds)
        clock.wait(seconds)

    scheduler.run_forever(
        crons(a="15 2 * * *"),
        lambda _: fired.append(datetime.fromtimestamp(clock.now, UTC)),
        stop=clock.stop,
        clock=clock,
        wait=wait,
    )
    assert fired == [at(2026, 1, 1, 2, 15)]
    assert max(waited) <= 60  # so the loop sees the clock, and writes its heartbeat, at least each minute


def test_a_small_correction_of_the_clock_repeats_no_job() -> None:
    clock = Time(at(2026, 1, 1, 2, 14), late=(0.0, -90.0), waits=5)  # 02:15 is run, then the clock says 02:14 again
    fired = fired_by(crons(a="15 2 * * *", b="* * * * *"), clock)
    assert fired.count(("/api/v1/jobs/a", "02:15")) == 1
    assert fired.count(("/api/v1/jobs/b", "02:15")) == 1
    assert ("/api/v1/jobs/b", "02:16") in fired  # and the schedule goes on


def test_the_minute_of_the_start_is_not_run_by_a_wait_that_ends_early() -> None:
    clock = Time(at(2026, 1, 1, 2, 15), late=(-30.0,), waits=2)
    assert fired_by(crons(a="15 2 * * *"), clock) == []


def test_each_wait_ends_where_the_next_minute_starts() -> None:
    """Not a minute after it began: the time the loop itself takes would add up until it passed a minute over."""
    clock = Time(at(2026, 1, 1, 2, 0).replace(second=40), waits=3)
    waited: list[float] = []

    def wait(seconds: float) -> None:
        waited.append(seconds)
        clock.wait(seconds)

    scheduler.run_forever([], lambda _: None, stop=clock.stop, clock=clock, wait=wait)
    assert waited == [20.0, 60.0, 60.0]


def test_a_clock_set_back_ten_minutes_is_followed_from_the_minute_it_lands_in() -> None:
    clock = Time(at(2026, 1, 1, 2, 30), late=(-660.0,), waits=3)  # 02:31 becomes 02:20
    assert fired_by(crons(a="20 2 * * *"), clock) == [("/api/v1/jobs/a", "02:20")]


def test_the_loop_writes_its_heartbeat_each_minute() -> None:
    clock = Time(at(2026, 1, 1, 0, 0), waits=3)
    beats: list[float] = []
    scheduler.run_forever(
        [], lambda _: None, stop=clock.stop, clock=clock, wait=clock.wait, beat=lambda: beats.append(clock.now)
    )
    assert len(beats) == 3  # at the start, and after each of the two waits that reached a new minute


def test_the_health_check_wants_a_recent_heartbeat(tmp_path: Path) -> None:
    path = tmp_path / "beat"
    assert not scheduler.heartbeat_is_fresh(path, 1000.0)
    path.touch()
    now = path.stat().st_mtime
    assert scheduler.heartbeat_is_fresh(path, now + scheduler.HEARTBEAT_MAX_AGE_SECONDS)
    assert not scheduler.heartbeat_is_fresh(path, now + scheduler.HEARTBEAT_MAX_AGE_SECONDS + 1)
    # It is written once a minute: a minute missed is no fault, and a loop that stopped is soon one.
    assert scheduler.heartbeat_is_fresh(path, now + 120)
    assert not scheduler.heartbeat_is_fresh(path, now + 600)


# -- The call -------------------------------------------------------------------------------------------------------


@contextmanager
def api(answers: dict[str, tuple[int, dict[str, str]]]) -> Iterator[tuple[str, list[dict[str, str]]]]:
    """A local server that answers each path as told, and records what it was sent."""
    seen: list[dict[str, str]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            seen.append({"path": self.path, **{key.lower(): value for key, value in self.headers.items()}})
            status, headers = answers.get(self.path, (404, {}))
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, format: str, *args: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", seen
    finally:
        server.shutdown()
        server.server_close()


def test_a_job_is_called_as_vercel_cron_calls_it() -> None:
    with api({"/api/v1/jobs/drain-outbox": (200, {})}) as (base, seen):
        assert scheduler.run_job(base, "/api/v1/jobs/drain-outbox", SECRET)
    assert [(request["path"], request["authorization"]) for request in seen] == [
        ("/api/v1/jobs/drain-outbox", f"Bearer {SECRET}")
    ]


@pytest.mark.parametrize("status", [302, 401, 404, 409, 429, 500])
def test_a_job_that_does_not_answer_200_did_not_run(status: int, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, "scheduler")
    with api({"/j": (status, {})}) as (base, _):
        assert not scheduler.run_job(base, "/j", SECRET)
    assert str(status) in caplog.text
    assert SECRET not in caplog.text


def test_a_redirect_is_not_followed_so_the_secret_goes_nowhere_else() -> None:
    with (
        api({"/elsewhere": (200, {})}) as (other, other_seen),
        api(
            {"/j": (302, {"Location": "http://127.0.0.1:1/elsewhere"}), "/k": (307, {"Location": f"{other}/elsewhere"})}
        ) as (base, _),
    ):
        assert scheduler.call(base, "/j", SECRET) == 302
        assert scheduler.call(base, "/k", SECRET) == 307
    assert other_seen == []


def test_the_environments_proxy_is_not_used(monkeypatch: pytest.MonkeyPatch) -> None:
    with api({"/j": (200, {})}) as (proxy, proxied), api({"/j": (200, {})}) as (base, seen):
        for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
            monkeypatch.setenv(name, proxy)
        for name in ("NO_PROXY", "no_proxy"):
            monkeypatch.delenv(name, raising=False)
        assert scheduler.call(base, "/j", SECRET) == 200
    assert proxied == []
    assert len(seen) == 1


def test_an_unreachable_api_is_logged_and_not_raised(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.ERROR, "scheduler")
    assert not scheduler.run_job("http://127.0.0.1:1", "/j", SECRET)
    assert "failed" in caplog.text
    assert SECRET not in caplog.text


@contextmanager
def answering(answer: Callable[[BaseHTTPRequestHandler], None]) -> Iterator[str]:
    """A local server that does with each request what ``answer`` does."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            answer(self)

        def log_message(self, format: str, *args: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()


def test_an_answer_that_is_no_http_is_a_failed_job(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.ERROR, "scheduler")
    with answering(lambda request: request.wfile.write(b"not an answer\r\n\r\n")) as base:
        assert not scheduler.run_job(base, "/j", SECRET)
    assert "failed" in caplog.text


def test_a_call_that_is_not_answered_in_time_is_given_up() -> None:
    """The server holds its answer until the test lets it go, so only the call's own deadline can end the call."""
    let_go = threading.Event()
    with answering(lambda _: let_go.wait(30)) as base:
        try:
            with pytest.raises(OSError, match="timed out"):
                scheduler.call(base, "/j", SECRET, timeout=0.2)
        finally:
            let_go.set()
    assert scheduler.CALL_TIMEOUT_SECONDS >= 300  # as long as a function of Vercel may take to answer


def test_only_http_addresses_are_called() -> None:
    with pytest.raises(ValueError, match="http or https"):
        scheduler.call("file:///etc/passwd", "", SECRET)


# -- The command ----------------------------------------------------------------------------------------------------


def run_command(*args: str, **env: str) -> subprocess.CompletedProcess[str]:
    clean = {key: value for key, value in os.environ.items() if key != "CRON_SECRET"}
    return subprocess.run(  # noqa: S603 - this repository's own script, with this interpreter
        [sys.executable, str(SCHEDULER_PATH), *args],
        env={**clean, **env},
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


def test_list_prints_the_schedule(tmp_path: Path) -> None:
    path = tmp_path / "vercel.json"
    path.write_text(json.dumps({"crons": [{"path": "/api/v1/jobs/a", "schedule": "1 2 * * *"}]}))
    listed = run_command("--crons", str(path), "--list")
    assert listed.returncode == 0, listed.stderr
    assert json.loads(listed.stdout) == [{"path": "/api/v1/jobs/a", "schedule": "1 2 * * *"}]


@pytest.mark.parametrize("secret", ["", "too-short", f" {SECRET}"])
def test_it_refuses_to_run_without_a_secret_the_api_would_accept(secret: str, tmp_path: Path) -> None:
    path = tmp_path / "vercel.json"
    path.write_text(json.dumps({"crons": []}))
    refused = run_command("--crons", str(path), "--once", "drain-outbox", CRON_SECRET=secret)
    assert refused.returncode != 0
    assert "CRON_SECRET must be set" in refused.stderr
    assert secret.strip() == "" or secret.strip() not in refused.stderr


def test_the_secrets_minimum_is_the_apis() -> None:
    """A secret the scheduler takes is one the API accepts, and the other way round."""

    def refused_by_the_api(secret_value: str) -> bool:
        settings = CoreSettings(_env_file=None, cron_secret=secret_value)
        return any("CRON_SECRET" in problem for problem in core_problems(settings))

    assert refused_by_the_api("x" * (scheduler.MIN_SECRET_LENGTH - 1))
    assert not refused_by_the_api("x" * scheduler.MIN_SECRET_LENGTH)


def test_once_calls_the_job_and_reports_it(tmp_path: Path) -> None:
    path = tmp_path / "vercel.json"
    path.write_text(json.dumps({"crons": []}))
    with api({"/api/v1/jobs/drain-outbox": (200, {})}) as (base, seen):
        done = run_command("--crons", str(path), "--base-url", base, "--once", "drain-outbox", CRON_SECRET=SECRET)
    assert done.returncode == 0, done.stderr
    assert "job /api/v1/jobs/drain-outbox answered 200" in done.stdout
    assert SECRET not in done.stdout + done.stderr
    assert len(seen) == 1
    for name in ("../x", "drain-outbox/../x"):
        refused = run_command("--crons", str(path), "--once", name, CRON_SECRET=SECRET)
        assert refused.returncode != 0
        assert "job name" in refused.stderr
    with api({}) as (base, _):  # no such job: 404
        failed = run_command("--crons", str(path), "--base-url", base, "--once", "gone", CRON_SECRET=SECRET)
    assert failed.returncode == 1, failed.stderr


def test_the_health_check_reads_the_heartbeat_where_the_loop_writes_it(tmp_path: Path) -> None:
    assert run_command("--healthy", TMPDIR=str(tmp_path)).returncode == 1
    (tmp_path / "scheduler-heartbeat").touch()
    assert run_command("--healthy", TMPDIR=str(tmp_path)).returncode == 0


def test_the_running_scheduler_writes_its_heartbeat_and_runs_each_job_beside_its_loop(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A slow job must not keep the loop from the next minute: each runs on a thread of its own."""
    path = tmp_path / "vercel.json"
    path.write_text(json.dumps({"crons": []}))
    ran_on: list[threading.Thread] = []
    ran = threading.Event()
    given: dict[str, Any] = {}

    def run_job(*_: str) -> bool:
        ran_on.append(threading.current_thread())
        ran.set()
        return True

    def run_forever(_crons: Any, fire: Callable[[Any], None], **options: Any) -> None:
        given.update(options)
        fire(scheduler.Cron("/api/v1/jobs/a", "* * * * *", scheduler.parse_expression("* * * * *")))

    monkeypatch.setenv("CRON_SECRET", SECRET)
    monkeypatch.setattr(scheduler, "run_job", run_job)
    monkeypatch.setattr(scheduler, "run_forever", run_forever)
    monkeypatch.setattr(scheduler.signal, "signal", lambda *_: None)
    monkeypatch.setattr(scheduler.logging, "basicConfig", lambda **_: None)

    assert scheduler.main(["--crons", str(path)]) == 0

    assert ran.wait(30)
    assert ran_on != [threading.current_thread()]
    assert given["beat"] == scheduler.HEARTBEAT.touch


# -- The code itself ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "command",
    [
        ["ruff", "check", "--config", "pyproject.toml"],
        ["ruff", "format", "--check", "--config", "pyproject.toml"],
        ["mypy", "--strict", "--config-file", "pyproject.toml"],
    ],
    ids=["ruff-check", "ruff-format", "mypy"],
)
def test_the_scheduler_holds_to_the_apis_code_rules(command: list[str]) -> None:
    """It lives outside apps/api, which the API's lint and type steps do not reach."""
    done = subprocess.run(  # noqa: S603 - the project's own tools, with this interpreter
        [sys.executable, "-m", *command, str(SCHEDULER_PATH)],
        cwd=REPO_ROOT / "apps" / "api",
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )
    assert done.returncode == 0, done.stdout + done.stderr
