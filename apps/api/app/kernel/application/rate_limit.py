"""Fixed-window rate limiting backed by shared PostgreSQL counters (DEC-011)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from app.kernel.application.outbox import prune_in_batches
from app.kernel.errors import RateLimitedError
from app.kernel.ports import Clock, KernelStore, Transactions, Tx

_RETENTION = timedelta(days=2)
_PRUNE_BATCH = 1_000
_WRITE_WINDOW_SECONDS = 60


class RateLimiter:
    def __init__(self, tx: Transactions[KernelStore], clock: Clock) -> None:
        self._tx = tx
        self._clock = clock

    def hit(self, bucket: str, limit: int, window_seconds: int) -> None:
        """Count one hit; raise ``RateLimitedError`` once ``limit`` is exceeded.

        The counter is committed in its own worker transaction, so a failing
        request still consumes its allowance.
        """
        with self._tx.as_system() as t:
            wait = self._add(t.repo.increment_counter, bucket, limit, window_seconds)
        if wait is not None:
            raise RateLimitedError(retry_after_seconds=wait)

    def count(self, t: Tx[object], bucket: str, limit: int, window_seconds: int) -> int | None:
        """``hit`` inside a worker transaction (``as_system``) that is already open, for a caller whose other work
        belongs in it: only the worker role may write the counters. Returns the seconds to wait once ``limit`` is
        exceeded, else None, and raises nothing, so that the count commits with the block."""
        return self._add(t.count_hit, bucket, limit, window_seconds)

    def _add(
        self, increment: Callable[[str, datetime], int], bucket: str, limit: int, window_seconds: int
    ) -> int | None:
        epoch = int(self._clock.now().timestamp())
        start = epoch - epoch % window_seconds
        count = increment(bucket, datetime.fromtimestamp(start, UTC))
        return start + window_seconds - epoch if count > limit else None

    def prune(self, time_budget_seconds: float) -> int:
        """Delete windows older than two days (longer than any configured window), in batches."""
        cutoff = self._clock.now() - _RETENTION

        def batch() -> int:
            with self._tx.as_system() as t:
                return t.repo.prune_counters(cutoff, _PRUNE_BATCH)

        return prune_in_batches(batch, _PRUNE_BATCH, time_budget_seconds)


def hit_write_limit(limiter: RateLimiter, external_user_id: str, per_minute: int) -> None:
    """Count one of a user's writes, under the one counter and window that all of them share (SEC-09, DEC-011)."""
    limiter.hit(f"writes:user:{external_user_id}", per_minute, _WRITE_WINDOW_SECONDS)
