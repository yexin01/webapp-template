"""The scheduled jobs of the container stack (spec §10.16, HOST-04): what Vercel Cron does on Vercel.

Reads the crons of vercel.json, the one copy of the schedule, and calls each job's route when its minute comes (UTC),
with ``Authorization: Bearer <CRON_SECRET>``. The API's job guard then applies as it does to Vercel Cron: a job that
is still running is refused (409), and so is one that was started less than JOB_MIN_SPACING_SECONDS ago (429). A
minute that passed while the process was not running is not run later, as Vercel does not run it later either.

    python scheduler.py              run until stopped
    python scheduler.py --list       the schedule, as JSON
    python scheduler.py --once NAME  run one job now (exit 0 when it answered 200)
    python scheduler.py --healthy    exit 0 when the running scheduler wrote its heartbeat lately (the health check)

Only the standard library: it runs in the API image and needs nothing of the API's code.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import signal
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from http.client import HTTPException, HTTPMessage
from pathlib import Path
from typing import IO

DEFAULT_CRONS = Path(__file__).resolve().with_name("vercel.json")
# The API in the same network namespace (docker/compose.yaml), as the web app reaches it.
DEFAULT_BASE_URL = "http://127.0.0.1:8000"
HEARTBEAT = Path(tempfile.gettempdir()) / "scheduler-heartbeat"
# The loop writes it at least once a minute.
HEARTBEAT_MAX_AGE_SECONDS = 180
# A job stops starting new work after 60 s; the answer is waited for longer, as Vercel's function may run that long.
CALL_TIMEOUT_SECONDS = 300
# The least the API accepts (kernel config), so a secret that could not work is refused here too.
MIN_SECRET_LENGTH = 32
# A clock set back further than this is followed, and the minutes it repeats are run again. A smaller correction
# repeats nothing: the schedule waits for the clock to pass the minute it last ran.
SET_BACK_SECONDS = 300

_RANGES = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 6))
_PART = re.compile(r"(?:(?P<all>\*)|(?P<first>\d+)(?:-(?P<last>\d+))?)(?:/(?P<step>\d+))?")
_JOB_NAME = re.compile(r"[a-z0-9][a-z0-9-]*")

logger = logging.getLogger("scheduler")


@dataclass(frozen=True)
class Schedule:
    """One cron expression: the values each of its five fields matches."""

    minutes: frozenset[int]
    hours: frozenset[int]
    days: frozenset[int]
    months: frozenset[int]
    weekdays: frozenset[int]  # 0 is Sunday, as cron counts

    def matches(self, moment: datetime) -> bool:
        return (
            moment.minute in self.minutes
            and moment.hour in self.hours
            and moment.day in self.days
            and moment.month in self.months
            and (moment.weekday() + 1) % 7 in self.weekdays
        )


@dataclass(frozen=True)
class Cron:
    path: str
    expression: str
    schedule: Schedule


def _field(text: str, low: int, high: int) -> frozenset[int]:
    values: set[int] = set()
    for part in text.split(","):
        match = _PART.fullmatch(part)
        if match is None:
            raise ValueError(f"not a cron field: {text!r}")
        if match["all"]:
            first, last = low, high
        else:
            first = int(match["first"])
            last = int(match["last"]) if match["last"] is not None else first
            # "5/10" is read differently by different crons, so it is refused; "5-59/10" says which.
            if match["step"] is not None and match["last"] is None:
                raise ValueError(f"a step needs * or a range: {text!r}")
        step = int(match["step"] or 1)
        if not (low <= first <= last <= high) or step < 1:
            raise ValueError(f"out of range: {text!r}")
        values.update(range(first, last + 1, step))
    return frozenset(values)


def parse_expression(expression: str) -> Schedule:
    """The five fields Vercel accepts: numbers, ``*``, ranges, lists and steps; no names.

    Vercel refuses an expression that restricts both the day of the month and the day of the week, whose meaning
    differs between crons, and so does this.
    """
    fields = expression.split()
    if len(fields) != 5:
        raise ValueError(f"a cron expression has five fields: {expression!r}")
    if fields[2] != "*" and fields[4] != "*":
        raise ValueError(f"the day of the month and the day of the week cannot both be restricted: {expression!r}")
    minutes, hours, days, months, weekdays = (_field(f, *bounds) for f, bounds in zip(fields, _RANGES, strict=True))
    return Schedule(minutes, hours, days, months, weekdays)


def load_crons(path: Path) -> list[Cron]:
    """The crons of a vercel.json. A schedule that cannot be read stops the start: a job is never skipped silently."""
    crons = json.loads(path.read_text(encoding="utf-8")).get("crons", [])
    return [Cron(item["path"], item["schedule"], parse_expression(item["schedule"])) for item in crons]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would take the secret somewhere else: the answer is the redirect itself."""

    def redirect_request(
        self, req: urllib.request.Request, fp: IO[bytes], code: int, msg: str, headers: HTTPMessage, newurl: str
    ) -> None:
        return None


def call(base_url: str, path: str, secret: str, timeout: float = CALL_TIMEOUT_SECONDS) -> int:
    """GET the job's route as Vercel Cron does, and return the status.

    No proxy of the environment and no redirect: the secret goes to the API's address and nowhere else.
    """
    request = urllib.request.Request(  # noqa: S310 - the base URL is configuration, checked to be http(s) below
        base_url.rstrip("/") + path, headers={"Authorization": f"Bearer {secret}"}, method="GET"
    )
    if request.type not in ("http", "https"):
        raise ValueError("the base URL must be http or https")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    try:
        with opener.open(request, timeout=timeout) as response:
            return int(response.status)
    except urllib.error.HTTPError as error:
        with error:
            return int(error.code)


def run_job(base_url: str, path: str, secret: str) -> bool:
    """Run one job and log how it ended, never with the secret. True when it answered 200."""
    started = time.monotonic()
    try:
        status = call(base_url, path, secret)
    except (OSError, ValueError, HTTPException) as error:  # refused, unreachable, timed out, a broken answer
        logger.error("job %s failed: %s", path, type(error).__name__)
        return False
    elapsed = int((time.monotonic() - started) * 1000)
    if status == 200:
        logger.info("job %s answered 200 in %d ms", path, elapsed)
    elif status in (409, 429):  # the job guard: it is running, or ran a moment ago
        logger.info("job %s was not started: the API answered %d", path, status)
    else:
        logger.error("job %s answered %d", path, status)
    return status == 200


def due(crons: Sequence[Cron], minute: float) -> list[Cron]:
    """The crons whose expression matches the minute that starts at ``minute`` (seconds since the epoch, UTC)."""
    moment = datetime.fromtimestamp(minute, UTC)
    return [cron for cron in crons if cron.schedule.matches(moment)]


def run_forever(
    crons: Sequence[Cron],
    fire: Callable[[Cron], None],
    *,
    stop: threading.Event,
    clock: Callable[[], float] = time.time,
    wait: Callable[[float], object] | None = None,
    beat: Callable[[], None] = lambda: None,
) -> None:
    """At each new minute, ``fire`` every cron that is due, until ``stop`` is set.

    The minute the process started in is not run: it may already have been, by the process before this one. A wake-up
    that comes late still runs the minute it waited for; one that comes minutes late (the machine was asleep) runs the
    minute it is in, and not the ones that passed.

    It waits to the next minute of the clock as it is now, never longer, so that a clock that changes is seen at once
    and the heartbeat goes on. A clock set back a long way (a host that started with a clock ahead, then corrected) is
    followed: waiting for it to pass the old time would stop every job for as long as it had been wrong.
    """
    wait = stop.wait if wait is None else wait
    done = clock() // 60 * 60
    beat()
    while not stop.is_set():
        wait(60 - clock() % 60)
        if stop.is_set():
            return
        current = clock() // 60 * 60
        if done - current > SET_BACK_SECONDS:
            logger.warning("the clock was set back %d s: the schedule follows it", done - current)
            done = current - 60
        beat()
        if current <= done:  # woken early, or the clock was set back a little
            continue
        done = current
        for cron in due(crons, current):
            fire(cron)


def heartbeat_is_fresh(path: Path, now: float) -> bool:
    try:
        return now - path.stat().st_mtime <= HEARTBEAT_MAX_AGE_SECONDS
    except OSError:
        return False


def _secret() -> str:
    value = os.environ.get("CRON_SECRET", "")
    if len(value) < MIN_SECRET_LENGTH or value != value.strip():
        raise SystemExit(f"CRON_SECRET must be set, at least {MIN_SECRET_LENGTH} characters, without outer spaces.")
    return value


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the jobs of vercel.json on their schedule.")
    parser.add_argument("--crons", type=Path, default=DEFAULT_CRONS, help="the vercel.json to read")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL, help="where the API is")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--list", action="store_true", help="print the schedule and end")
    action.add_argument("--once", metavar="NAME", help="run one job now and end")
    action.add_argument("--healthy", action="store_true", help="check the running scheduler's heartbeat and end")
    args = parser.parse_args(argv)

    if args.healthy:
        return 0 if heartbeat_is_fresh(HEARTBEAT, time.time()) else 1
    crons = load_crons(args.crons)
    if args.list:
        print(json.dumps([{"path": cron.path, "schedule": cron.expression} for cron in crons]))
        return 0
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stdout)
    secret = _secret()
    if args.once:
        if not _JOB_NAME.fullmatch(args.once):
            raise SystemExit("A job name is lower-case letters, digits and hyphens.")
        return 0 if run_job(args.base_url, f"/api/v1/jobs/{args.once}", secret) else 1

    stop = threading.Event()
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: stop.set())
    logger.info("scheduling %d jobs of %s", len(crons), args.crons.name)

    def fire(cron: Cron) -> None:
        # A thread of its own, so that a slow job does not delay the next minute's.
        threading.Thread(target=run_job, args=(args.base_url, cron.path, secret), daemon=True).start()

    run_forever(crons, fire, stop=stop, beat=HEARTBEAT.touch)
    return 0


if __name__ == "__main__":  # pragma: no cover - run as a program in the container
    sys.exit(main())
