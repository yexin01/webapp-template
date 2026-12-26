"""The limits of a paid call (``DailyBudget``): a caller's minute and day, then everyone's day, in that order, so that
what is past the caller's own uses none of what is everyone's."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from app.kernel.application.rate_limit import DailyBudget, RateLimiter
from app.kernel.errors import BudgetExceededError, RateLimitedError

_NOON = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)
_USER = uuid4()


class Counters:
    """The counters, in memory: what each bucket's window reads after a hit."""

    def __init__(self) -> None:
        self.counts: dict[str, int] = {}

    def increment_counter(self, bucket: str, window_start: datetime) -> int:
        self.counts[bucket] = self.counts.get(bucket, 0) + 1
        return self.counts[bucket]

    @property
    def repo(self) -> Counters:
        return self

    @contextmanager
    def as_system(self) -> Iterator[Counters]:
        yield self


class Clock:
    def now(self) -> datetime:
        return _NOON


class OwnDayError(BudgetExceededError):
    """A caller's own day, told apart from everyone's."""


def budget(counters: Counters, *, minute: int = 9, day: int = 9, everyone: int = 9, **more: object) -> DailyBudget:
    return DailyBudget(
        RateLimiter(counters, Clock()),  # type: ignore[arg-type]
        "things",
        per_user_per_minute=minute,
        per_user_per_day=day,
        global_per_day=everyone,
        own_day_message="Your things for today are used up.",
        log=logging.getLogger("things"),
        **more,  # type: ignore[arg-type]
    )


def test_a_call_counts_once_in_each_window() -> None:
    counters = Counters()
    budget(counters).count(_USER)
    assert counters.counts == {f"things:user:{_USER}": 1, f"things:user-day:{_USER}": 1, "things:global": 1}


def test_past_the_minute_a_caller_is_asked_to_wait_and_nothing_else_is_counted() -> None:
    counters = Counters()
    limits = budget(counters, minute=1)
    limits.count(_USER)

    with pytest.raises(RateLimitedError) as refused:
        limits.count(_USER)

    assert not isinstance(refused.value, BudgetExceededError)
    assert (counters.counts[f"things:user-day:{_USER}"], counters.counts["things:global"]) == (1, 1)


@pytest.mark.parametrize("error", [BudgetExceededError, OwnDayError])
def test_past_their_own_day_a_caller_is_told_so_and_everyone_keeps_theirs(error: type[BudgetExceededError]) -> None:
    counters = Counters()
    limits = budget(counters, day=1, own_day_error=error)
    limits.count(_USER)

    with pytest.raises(error, match=r"Your things for today are used up\.") as refused:
        limits.count(_USER)

    assert type(refused.value) is error
    assert refused.value.retry_after_seconds == 12 * 3_600  # the rest of the day
    assert counters.counts["things:global"] == 1
    assert "things:exhausted" not in counters.counts


def test_everyones_day_used_up_is_said_once_a_day(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING, logger="things")
    counters = Counters()
    limits = budget(counters, everyone=1)
    limits.count(_USER)

    for _ in range(3):
        with pytest.raises(BudgetExceededError) as refused:
            limits.count(uuid4())
        assert refused.value.public_message == BudgetExceededError.default_message

    said = [record for record in caplog.records if record.name == "things"]
    assert [record.getMessage() for record in said] == ["things_budget_exhausted"]
    assert (vars(said[0])["scope"], vars(said[0])["retry_after_seconds"]) == ("global", 12 * 3_600)
