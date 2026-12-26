"""Fixed-window rate limiting backed by shared PostgreSQL counters (DEC-011)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID

from app.kernel.application.outbox import prune_in_batches
from app.kernel.errors import BudgetExceededError, RateLimitedError
from app.kernel.ports import Clock, KernelStore, Transactions

_RETENTION = timedelta(days=2)
_PRUNE_BATCH = 1_000
_WRITE_WINDOW_SECONDS = 60
_MINUTE, _DAY = 60, 86_400


class RateLimiter:
    def __init__(self, tx: Transactions[KernelStore], clock: Clock) -> None:
        self._tx = tx
        self._clock = clock

    def hit(self, bucket: str, limit: int, window_seconds: int) -> None:
        """Count one hit; raise ``RateLimitedError`` once ``limit`` is exceeded.

        The counter is committed in its own worker transaction, so a failing
        request still consumes its allowance.
        """
        epoch = int(self._clock.now().timestamp())
        start = epoch - epoch % window_seconds
        with self._tx.as_system() as t:
            count = t.repo.increment_counter(bucket, datetime.fromtimestamp(start, UTC))
        if count > limit:
            raise RateLimitedError(retry_after_seconds=start + window_seconds - epoch)

    # pack:ocr:start
    def take(self, bucket: str, amount: int, limit: int, window_seconds: int) -> datetime:
        """Count ``amount`` at once, all of it or none: ``RateLimitedError``, and nothing counted, where the window
        would hold more than ``limit``. Returns the window it was counted in, for ``settle``. Committed in its own
        worker transaction, as ``hit`` is."""
        epoch = int(self._clock.now().timestamp())
        start = epoch - epoch % window_seconds
        window = datetime.fromtimestamp(start, UTC)
        with self._tx.as_system() as t:
            counted = t.repo.add_to_counter(bucket, window, amount, limit)
        if counted is None:
            raise RateLimitedError(retry_after_seconds=start + window_seconds - epoch)
        return window

    def settle(self, bucket: str, window_start: datetime, delta: int) -> None:
        """Correct what ``take`` counted, in its window: what was not used is given back (``delta`` below 0), what was
        used more is added, past the limit too."""
        if delta:
            with self._tx.as_system() as t:
                t.repo.add_to_counter(bucket, window_start, delta, None)

    def used(self, bucket: str, window_seconds: int) -> int:
        """What the current window of ``bucket`` holds."""
        epoch = int(self._clock.now().timestamp())
        with self._tx.as_system() as t:
            return t.repo.read_counter(bucket, datetime.fromtimestamp(epoch - epoch % window_seconds, UTC))

    # pack:ocr:end

    def prune(self, time_budget_seconds: float) -> int:
        """Delete windows older than two days (longer than any configured window), in batches."""
        cutoff = self._clock.now() - _RETENTION

        def batch() -> int:
            with self._tx.as_system() as t:
                return t.repo.prune_counters(cutoff, _PRUNE_BATCH)

        return prune_in_batches(batch, _PRUNE_BATCH, time_budget_seconds)


def say_exhausted(limiter: RateLimiter, name: str, seconds: int, log: logging.Logger) -> None:
    """Log ``<name>_budget_exhausted`` on ``log``, once a day on every instance together: everyone's day of ``name``
    is used up, for ``seconds`` more."""
    try:
        limiter.hit(f"{name}:exhausted", 1, _DAY)
    except RateLimitedError:
        return  # said today
    log.warning(f"{name}_budget_exhausted", extra={"scope": "global", "retry_after_seconds": seconds})


class DailyBudget:
    """The limits of a paid call: the caller's calls of a minute, their calls of a day, then everyone's calls of a day,
    counted in this order, so that a call past the caller's own uses none of what is everyone's (DEC-011).

    The counters are ``<name>:user:<id>``, ``<name>:user-day:<id>`` and ``<name>:global``. The first call that finds
    everyone's day used up is logged on ``log`` as ``<name>_budget_exhausted``, once a day on every instance together.
    """

    def __init__(
        self,
        limiter: RateLimiter,
        name: str,
        *,
        per_user_per_minute: int,
        per_user_per_day: int,
        global_per_day: int,
        own_day_message: str,
        log: logging.Logger,
        own_day_error: type[BudgetExceededError] = BudgetExceededError,
    ) -> None:
        self._limiter = limiter
        self._name = name
        self._per_minute = per_user_per_minute
        self._per_day = per_user_per_day
        self._global = global_per_day
        self._own_day_message = own_day_message
        self._own_day_error = own_day_error
        self._log = log

    def count(self, user_id: UUID) -> None:
        """Count one call of ``user_id``. ``RateLimitedError`` past their minute, ``own_day_error`` with
        ``own_day_message`` past their day, ``BudgetExceededError`` past everyone's."""
        self._limiter.hit(f"{self._name}:user:{user_id}", self._per_minute, _MINUTE)
        try:
            self._limiter.hit(f"{self._name}:user-day:{user_id}", self._per_day, _DAY)
        except RateLimitedError as refusal:
            raise self._own_day_error(refusal.retry_after_seconds, self._own_day_message) from refusal
        try:
            self._limiter.hit(f"{self._name}:global", self._global, _DAY)
        except RateLimitedError as refusal:
            say_exhausted(self._limiter, self._name, refusal.retry_after_seconds, self._log)
            raise BudgetExceededError(refusal.retry_after_seconds) from refusal


def hit_write_limit(limiter: RateLimiter, external_user_id: str, per_minute: int) -> None:
    """Count one of a user's writes, under the one counter and window that all of them share (SEC-09, DEC-011)."""
    limiter.hit(f"writes:user:{external_user_id}", per_minute, _WRITE_WINDOW_SECONDS)
