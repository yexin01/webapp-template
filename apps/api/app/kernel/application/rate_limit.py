"""Fixed-window rate limiting backed by shared PostgreSQL counters (DEC-011)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.kernel.application.outbox import prune_in_batches
from app.kernel.errors import RateLimitedError
from app.kernel.ports import Clock, KernelStore, Transactions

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


def hit_write_limit(limiter: RateLimiter, external_user_id: str, per_minute: int) -> None:
    """Count one of a user's writes, under the one counter and window that all of them share (SEC-09, DEC-011)."""
    limiter.hit(f"writes:user:{external_user_id}", per_minute, _WRITE_WINDOW_SECONDS)
