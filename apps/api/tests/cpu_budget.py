"""Limits on processor time that mean the same on a fast machine and on a slow or a busy one.

A test that some work grows no faster than its input runs the work on the largest input the application takes and
bounds the processor time that took: well above what work that grows with the input needs, well below what work that
grows with the square of it needs. A bound in seconds says that only on the machine it was measured on. A runner of the
continuous integration is two to three times slower, a laptop that runs other things beside the tests is slower still,
and there correct code fails by the clock. (It did in December 2026: on the runner, and on Linux in a container while
the machine was busy.)

So a limit given to ``within`` is in seconds of the reference machine, and it is stretched by how many times slower
this machine is at this moment: by what a fixed piece of work, the yardstick, takes here, measured right after the
work that is limited. Work that takes five times too long takes five times too long on every machine, because the
yardstick slows down with it. An attempt that something else on the machine disturbed is made again: disturbance only
ever adds time, so the least of the attempts is the nearest to what the work costs.

All times are processor time of the calling thread (``time.thread_time``): waiting, and what other threads and
processes do, is not counted.

Coverage is paused while the limited work runs (``pnpm test:coverage``). It traces the application and not the
yardstick, so the work would take several times longer while the limit did not stretch with it. What the work alone
runs is therefore not counted as covered.

The garbage collections that the work causes count, and they go over what the work made. A full collection goes over
every object of the process, in whichever thread makes the one object too many: at the end of a whole run, that is what
thousands of other tests left. So everything that was there before the work is set aside while it runs (``gc.freeze``).
What a caller had set aside itself is not set aside any more afterwards. (In December 2026 a test with a limit of 0.1 s
took 0.95 s on the runner, where no collection was timed. On another machine a full one took 0.86 s at the end of a
run.)
"""

from __future__ import annotations

import gc
import re
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager

# What the yardstick takes on the machine the limits of the tests were measured on (Apple M5, CPython 3.12). A limit
# is never shortened: a machine on which the yardstick is faster gets what the limit says.
REFERENCE_SECONDS = 0.008
# How often work that is over its limit is run, the first time included.
ATTEMPTS = 3
# Work this many times over its limit is not disturbed, it is wrong: it is not run again. What grows with the square of
# a large input then fails after one run that takes minutes, not after three.
_HOPELESS = 4.0
# When the work's garbage is collected: the thresholds of Python 3.12, with which the limits were measured. A suite may
# have set others.
_THRESHOLDS = (700, 10, 10)

_TEXT = ("The quick brown fox jumps over the lazy dog, 1234567890 times. " * 16 + "\n") * 320
_WORD = re.compile(r"[A-Za-z]+|[0-9]+")

# The clock, by a name of this module, so that the tests of this module can replace it.
_now = time.thread_time


def _yardstick() -> int:
    """A fixed piece of the kinds of work the limited code does: a regular expression over a text, a loop of the
    interpreter, slicing, joining, searching and copying text."""
    total = 0
    for word in _WORD.findall(_TEXT):
        total += len(word)
    pieces = [_TEXT[start : start + 64] for start in range(0, len(_TEXT), 64)]
    joined = "".join(pieces)
    return total + joined.count("fox") + len(joined.encode("utf-8").decode("utf-8"))


def _seconds_of(work: Callable[[], object]) -> float:
    started = _now()
    work()
    return _now() - started


def slowness() -> float:
    """How many times slower than the reference machine this thread runs at this moment; never less than 1.

    The least of three measurements: one that was disturbed says the machine is slower than it is, and would allow
    more than the limit means.
    """
    return max(1.0, min(_seconds_of(_yardstick) for _ in range(3)) / REFERENCE_SECONDS)


@contextmanager
def _untraced() -> Iterator[None]:
    # Taken from the run that has loaded it, never imported: this file goes with a feature's tests into codebases that
    # do not have the package.
    coverage = sys.modules.get("coverage")
    running = coverage.Coverage.current() if coverage else None
    if running is None:
        yield
        return
    running.stop()
    try:
        yield
    finally:
        running.start()


@contextmanager
def _others_set_aside() -> Iterator[None]:
    thresholds = gc.get_threshold()
    gc.freeze()
    # Goes over nothing. But Python puts a full collection off by how many old objects the last one found, and now that is
    # none, as in a new process.
    gc.collect()
    gc.set_threshold(*_THRESHOLDS)
    try:
        yield
    finally:
        gc.set_threshold(*thresholds)
        gc.unfreeze()


@_untraced()
@_others_set_aside()
def within[T](seconds: float, work: Callable[[], T]) -> T:
    """What ``work()`` returns, once it took no more processor time than ``seconds`` of the reference machine allow on
    this one. Otherwise an ``AssertionError`` that says what it took and what was allowed.

    ``work`` is called up to ``ATTEMPTS`` times, so it starts from the same state each time: it builds what it changes.
    One call at a time: not inside another one, and not in two threads.
    """
    attempts: list[str] = []
    for _ in range(ATTEMPTS):
        started = _now()
        result = work()
        spent = _now() - started
        if spent <= seconds:  # the common case, which measures nothing more
            return result
        slower = slowness()
        allowed = seconds * slower
        if spent <= allowed:
            return result
        attempts.append(f"{spent:.3f} s where {allowed:.3f} s were allowed (this machine: {slower:.1f} times slower)")
        if spent > allowed * _HOPELESS:
            break
    raise AssertionError(
        f"The work took more processor time than {seconds} s of the reference machine allow: " + "; ".join(attempts)
    )
