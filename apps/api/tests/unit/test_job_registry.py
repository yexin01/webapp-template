"""The job registry names a job that fails, and hands every job over as it was declared (ARCH-16).

A job that raises reaches its caller: the HTTP route (``unhandled_exception``) or the command line (a traceback).
Neither names the job, so the registry logs a WARNING of its own, with the job, how long it ran and what it raised,
and then raises the same exception again. No database: the registry holds plain callables.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable

import pytest

from app.kernel import jobs as jobs_module
from app.kernel.errors import BudgetExceededError, ConflictError, DomainError
from app.kernel.infrastructure.observability import JsonFormatter
from app.kernel.jobs import Job, JobRegistry, JobSummary

SCHEDULE = "0 1 * * *"
# What every line carries, whatever it reports: the request's own IDs join it inside a request.
LINE_FIELDS = {"ts", "level", "logger", "msg", "request_id", "user_id", "org_id"}


class Stopwatch:
    """Stands in for ``time`` in the jobs module: it moves only when a job says that it took that long."""

    def __init__(self) -> None:
        self.now = 500.0

    def monotonic(self) -> float:
        return self.now

    def take(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def stopwatch(monkeypatch: pytest.MonkeyPatch) -> Stopwatch:
    watch = Stopwatch()
    monkeypatch.setattr(jobs_module, "time", watch)
    return watch


def registered(run: Callable[[], JobSummary], name: str = "sample-job") -> Job:
    """The job as the registry hands it out, which is the one the route and the command line run."""
    registry = JobRegistry()
    registry.register(Job(name, "A job of the test.", SCHEDULE, run))
    job = registry.get(name)
    assert job is not None
    return job


def failures(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.getMessage() == "job_failed"]


def written(record: logging.LogRecord) -> str:
    """The line as production writes it (``JsonFormatter``): its ``extra`` fields too, which ``caplog.text`` omits."""
    return JsonFormatter().format(record)


def fields_of(line: str) -> set[str]:
    """The fields a line has beyond those every line carries."""
    return set(json.loads(line)) - LINE_FIELDS


def failing_after(stopwatch: Stopwatch, seconds: float, error: BaseException) -> Callable[[], JobSummary]:
    def run() -> JobSummary:
        stopwatch.take(seconds)
        raise error

    return run


def test_a_failing_job_logs_its_name_and_duration_and_raises_the_same_exception(
    stopwatch: Stopwatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The line an operator looks for when a cron run fails: which job, how long it ran, what it raised.

    It is a WARNING, because the exception is reported once already, by whoever called the job. Only the type
    is named: the exception's own text can hold what the job was working on."""
    failure = RuntimeError("the provider is down for user_42")
    job = registered(failing_after(stopwatch, 1.5, failure))
    with caplog.at_level(logging.DEBUG, logger="app.kernel.jobs"), pytest.raises(RuntimeError) as raised:
        job.run()
    assert raised.value is failure
    [record] = failures(caplog)
    assert record.levelno == logging.WARNING
    assert (record.name, record.job, record.duration_ms, record.error_type) == (
        "app.kernel.jobs",
        "sample-job",
        1500,
        "RuntimeError",
    )
    assert not hasattr(record, "error_code")  # not a DomainError: it has no code
    assert "user_42" not in caplog.text
    line = written(record)
    assert fields_of(line) == {"job", "duration_ms", "error_type"}
    assert "user_42" not in line


@pytest.mark.parametrize(
    ("error", "code"),
    [(ConflictError(), "CONFLICT"), (BudgetExceededError(30), "BUDGET_EXCEEDED")],
    ids=["conflict", "budget-exceeded"],
)
def test_a_job_that_raises_a_domain_error_also_logs_its_code(
    stopwatch: Stopwatch, caplog: pytest.LogCaptureFixture, error: DomainError, code: str
) -> None:
    """The code is the error's own, not its parent's: a budget that ran out is not "RATE_LIMITED"."""
    job = registered(failing_after(stopwatch, 0.25, error))
    with caplog.at_level(logging.DEBUG, logger="app.kernel.jobs"), pytest.raises(DomainError) as raised:
        job.run()
    assert raised.value is error
    [record] = failures(caplog)
    assert (record.error_type, record.error_code, record.duration_ms) == (type(error).__name__, code, 250)
    assert fields_of(written(record)) == {"job", "duration_ms", "error_type", "error_code"}


class Stopped(BaseException):
    """The process is being stopped (as ``KeyboardInterrupt`` and ``SystemExit`` are): nothing the job did."""


def test_a_job_stopped_from_outside_goes_on_unnamed(stopwatch: Stopwatch, caplog: pytest.LogCaptureFixture) -> None:
    """Only an ``Exception`` is the job's failure. A ``BaseException`` goes on as it came, with no line that would
    blame the job for the stop."""
    stop = Stopped()
    job = registered(failing_after(stopwatch, 2, stop))
    with caplog.at_level(logging.DEBUG, logger="app.kernel.jobs"), pytest.raises(Stopped) as raised:
        job.run()
    assert raised.value is stop
    assert failures(caplog) == []


def test_a_job_that_succeeds_returns_its_summary_and_logs_nothing(caplog: pytest.LogCaptureFixture) -> None:
    """``job_completed`` is the route's line, and the command line prints the summary: the registry adds none."""
    job = registered(lambda: {"processed": 3, "complete": True})
    with caplog.at_level(logging.DEBUG):
        assert job.run() == {"processed": 3, "complete": True}
    assert [r for r in caplog.records if r.name == "app.kernel.jobs"] == []


def test_a_name_can_be_registered_once() -> None:
    registry = JobRegistry()
    registry.register(Job("sample-job", "The first.", SCHEDULE, lambda: {"which": "first"}))
    with pytest.raises(ValueError, match="already registered"):
        registry.register(Job("sample-job", "The second.", "0 2 * * *", lambda: {"which": "second"}))
    kept = registry.get("sample-job")
    assert kept is not None
    assert (kept.description, kept.schedule, dict(kept.run())) == ("The first.", SCHEDULE, {"which": "first"})


def test_a_registered_job_keeps_what_it_declares() -> None:
    """Name, description and schedule are what ``vercel.json``, the job list and the route read."""
    registry = JobRegistry()
    registry.register(Job("b-job", "The second job.", "30 3 * * *", lambda: {"n": 2}))
    registry.register(Job("a-job", "The first job.", "0 1 * * 1", lambda: {"n": 1}))
    assert [(job.name, job.description, job.schedule) for job in registry.all()] == [
        ("a-job", "The first job.", "0 1 * * 1"),
        ("b-job", "The second job.", "30 3 * * *"),
    ]
    assert [dict(job.run()) for job in registry.all()] == [{"n": 1}, {"n": 2}]
    assert registry.get("a-job") is registry.all()[0]
    assert registry.get("missing") is None


class Recorded:
    """A recorder that keeps what it is told, in the order it is told."""

    def __init__(self) -> None:
        self.told: list[tuple[str, str, BaseException | None]] = []

    def started(self, name: str) -> Callable[[Exception | None], None]:
        self.told.append(("started", name, None))
        return lambda error: self.told.append(("ended", name, error))


def test_a_connected_recorder_hears_of_each_start_and_end_of_jobs_registered_before_it() -> None:
    registry = JobRegistry()
    order: list[str] = []
    registry.register(Job("sample-job", "A job of the test.", SCHEDULE, lambda: order.append("ran") or {"n": 1}))
    recorder = Recorded()
    registry.connect(recorder)
    job = registry.get("sample-job")
    assert job is not None

    assert dict(job.run()) == {"n": 1}

    assert recorder.told == [("started", "sample-job", None), ("ended", "sample-job", None)]
    assert order == ["ran"]


def test_a_connected_recorder_hears_what_a_failed_run_raised_and_the_exception_goes_on() -> None:
    registry = JobRegistry()
    error = ConflictError("a run of the test failed")

    def run() -> JobSummary:
        raise error

    registry.register(Job("sample-job", "A job of the test.", SCHEDULE, run))
    recorder = Recorded()
    registry.connect(recorder)
    job = registry.get("sample-job")
    assert job is not None

    with pytest.raises(ConflictError) as raised:
        job.run()

    assert raised.value is error
    assert recorder.told == [("started", "sample-job", None), ("ended", "sample-job", error)]


def test_an_interrupted_run_has_a_start_and_no_end() -> None:
    registry = JobRegistry()

    def run() -> JobSummary:
        raise KeyboardInterrupt

    registry.register(Job("sample-job", "A job of the test.", SCHEDULE, run))
    recorder = Recorded()
    registry.connect(recorder)
    job = registry.get("sample-job")
    assert job is not None

    with pytest.raises(KeyboardInterrupt):
        job.run()

    assert recorder.told == [("started", "sample-job", None)]
