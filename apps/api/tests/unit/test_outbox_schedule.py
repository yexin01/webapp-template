"""The outbox's retry schedule, expressed in time (ARCH-15; decided by the owner on 2026-12-16).

A failed attempt is retried 30 seconds later, twice as long after each attempt, and never more than an hour later. The
schedule sets the earliest time of each retry: a drain that runs less often retries at its next run (the cadence is
DEC-001's). ``tests/integration/test_outbox_guards.py`` holds the same delays as the dispatcher stores them.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.kernel.application.outbox import retry_delay
from tests.conftest import make_settings


def test_a_retry_waits_30_seconds_then_twice_as_long_after_each_attempt_and_at_most_an_hour() -> None:
    """The cap is reached on the 8th attempt: 30 s * 2**7 would be 3,840 s."""
    delays = [retry_delay(attempt) for attempt in range(1, 11)]
    assert [delay.total_seconds() for delay in delays] == [30, 60, 120, 240, 480, 960, 1_920, 3_600, 3_600, 3_600]


def test_the_default_attempts_span_about_three_hours_of_a_frequent_drain() -> None:
    """With ``OUTBOX_MAX_ATTEMPTS``'s default of 10, an event waits after each of its first nine attempts, and the
    tenth failed attempt makes it dead: 3 h 3 min 30 s from the first attempt when the drain runs every few seconds.
    The schedule it replaced, 2**attempt seconds, spanned 17 minutes."""
    attempts = make_settings().outbox_max_attempts
    assert attempts == 10
    window = sum((retry_delay(attempt) for attempt in range(1, attempts)), timedelta())
    assert window == timedelta(hours=3, minutes=3, seconds=30)


@pytest.mark.parametrize("attempt", [100, 10**9], ids=["the-largest-limit", "absurd"])
def test_a_late_attempt_waits_an_hour(attempt: int) -> None:
    """``OUTBOX_MAX_ATTEMPTS`` allows 100, and an operator may set any count by hand: the delay stays an hour, and no
    power of two of that size is computed."""
    assert retry_delay(attempt) == timedelta(hours=1)


@pytest.mark.parametrize("attempt", [0, -1])
def test_an_attempt_below_one_waits_as_the_first(attempt: int) -> None:
    """Attempts count from 1 (the claim counts the attempt before the handlers run); nothing earlier waits less."""
    assert retry_delay(attempt) == timedelta(seconds=30)
