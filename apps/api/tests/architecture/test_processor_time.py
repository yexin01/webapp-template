"""A limit on processor time is held with ``within`` (``tests/cpu_budget.py``), never by reading the clock.

A test that reads the clock itself has the same limit on a machine half as fast, and one paid for the garbage that the
tests before it had left: it failed in four jobs of one push."""

from __future__ import annotations

import gc
import re
from pathlib import Path

import pytest

import tests.conftest as shared

TESTS = Path(__file__).resolve().parents[1]
CLOCK = re.compile(r"\b(?:thread|process)_time|CPUTIME_ID|\bgetrusage\b|\bos\.times\b")


def test_no_test_reads_the_processors_clock_itself() -> None:
    reading = {p.relative_to(TESTS).as_posix() for p in TESTS.rglob("*.py") if CLOCK.search(p.read_text())}

    assert reading - {"cpu_budget.py", "architecture/test_processor_time.py"} == set(), "use tests.cpu_budget.within"


def test_a_full_garbage_collection_runs_between_two_tests_and_never_starts_by_itself(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert gc.get_threshold()[2] >= 1_000_000
    full = []
    monkeypatch.setattr(gc, "collect", lambda: full.append(True))
    monkeypatch.setattr(shared, "_full_at", gc.get_stats()[1]["collections"])

    shared.pytest_runtest_logfinish()
    assert full == []
    monkeypatch.setattr(shared, "_full_at", gc.get_stats()[1]["collections"] - shared._FULL_AFTER)
    shared.pytest_runtest_logfinish()
    shared.pytest_runtest_logfinish()  # and not after every test from then on
    assert full == [True]
