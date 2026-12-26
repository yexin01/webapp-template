"""Scheduled and on-demand maintenance jobs.

Modules register jobs at composition. The same registry backs the CLI
(``python -m app.cli job <name>``) and the secret-protected HTTP endpoint that
Vercel Cron calls (``GET /api/v1/jobs/<name>``). A job must be safe to run
repeatedly, or concurrently with itself, and must bound its own work per run.
The registry logs a job that raises by name (``job_failed``) and raises it again.

It also tells a ``JobRecorder`` when each run starts and how it ends, over HTTP or from the command line. The port is
in every app: until something that keeps a record connects to it, nothing is recorded.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import Protocol

from app.kernel.errors import DomainError

logger = logging.getLogger(__name__)

_NAME = re.compile(r"^[a-z][a-z0-9-]{1,40}$")
_CRON = re.compile(r"^(\S+\s+){4}\S+$")

JobSummary = Mapping[str, int | str | bool]

# How long one run of a job may keep starting new work. It stays well inside
# the platform's function duration limit; the next run continues.
TIME_BUDGET_SECONDS = 60.0

# What notes the end of a run: None for a run that returned, else what it raised.
RunEnded = Callable[[Exception | None], None]


class JobRecorder(Protocol):
    def started(self, name: str) -> RunEnded:
        """A run of ``name`` starts; answers what to call when it ends.

        Neither call raises for a failure of its own: a run is never lost, nor failed, for its record. A run that a
        crash or an interrupt stops has a start and no end.
        """
        ...


class NoJobRecorder:
    """The port where nothing keeps a record of runs."""

    def started(self, name: str) -> RunEnded:
        return lambda error: None


@dataclass(frozen=True, slots=True)
class Job:
    name: str
    description: str
    schedule: str  # five-field cron expression, UTC
    run: Callable[[], JobSummary]

    def __post_init__(self) -> None:
        if not _NAME.fullmatch(self.name):
            raise ValueError(f"invalid job name: {self.name!r}")
        if not _CRON.fullmatch(self.schedule):
            raise ValueError(f"schedule must be a five-field cron expression: {self.schedule!r}")


def _naming_failures(name: str, run: Callable[[], JobSummary]) -> Callable[[], JobSummary]:
    """``run``, except that a job that raises is logged by name before the exception goes on."""

    def run_and_name_failures() -> JobSummary:
        started = time.monotonic()
        try:
            return run()
        except Exception as error:
            extra: dict[str, str | int] = {
                "job": name,
                "duration_ms": int((time.monotonic() - started) * 1000),
                "error_type": type(error).__name__,
            }
            if isinstance(error, DomainError):
                extra["error_code"] = error.code
            # A WARNING, not an ERROR: the caller reports the exception itself, once (the HTTP middleware's
            # ``unhandled_exception``, or the command line's traceback). An ERROR record would make a second
            # event at an error monitor that reports ERROR records, since the job runs in a worker thread whose
            # context its SDK's de-duplication does not share. Only the type and code are named: the exception's
            # text may hold what the job handled.
            logger.warning("job_failed", extra=extra)
            raise

    return run_and_name_failures


class JobRegistry:
    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}
        self._recorder: JobRecorder = NoJobRecorder()

    def connect(self, recorder: JobRecorder) -> None:
        """Record every later run with ``recorder``, of the jobs registered before this call too."""
        self._recorder = recorder

    def register(self, job: Job) -> None:
        if job.name in self._jobs:
            raise ValueError(f"job {job.name!r} is already registered")
        self._jobs[job.name] = replace(job, run=self._recorded(job.name, _naming_failures(job.name, job.run)))

    def _recorded(self, name: str, run: Callable[[], JobSummary]) -> Callable[[], JobSummary]:
        def run_and_record() -> JobSummary:
            ended = self._recorder.started(name)
            try:
                summary = run()
            except Exception as error:
                ended(error)
                raise
            ended(None)
            return summary

        return run_and_record

    def get(self, name: str) -> Job | None:
        return self._jobs.get(name)

    def all(self) -> list[Job]:
        return [self._jobs[name] for name in sorted(self._jobs)]
