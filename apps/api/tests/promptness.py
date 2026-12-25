"""Whether something answers at once, said so that a busy machine does not change the answer.

A test that a route "answers at once" while the test holds something else back reads a clock around one call and
compares it with a limit. The limit means "no wait for what is held back", and that stays held for seconds. On a
machine that runs other things beside the tests, one call takes longer than the limit with no wait in it. (It did in
December 2026, with a load of 52 on ten processors: a refusal that is bounded at half a second.)

A wait the code makes is in every call. What a busy machine adds comes and goes, and only ever adds. So the call is
made again, one at a time, while the test still holds everything back, and the fastest call is compared with the
limit: the nearest to what the call costs.

The times are elapsed time (``time.monotonic``): a wait is what is looked for, and a wait takes no processor time.
(For limits on processor time, see ``tests.cpu_budget``.)
"""

from __future__ import annotations

import math
import time
from collections.abc import Awaitable, Callable

# How often a call that is over its limit is made, the first time included.
ATTEMPTS = 5

# The clock, by a name of this module, so that the tests of this module can replace it.
_now = time.monotonic


def fastest(call: Callable[[], object], *, limit: float, attempts: int = ATTEMPTS) -> float:
    """Seconds the fastest of up to ``attempts`` calls of ``call`` took. No call is made after one under ``limit``.

    The caller asserts that the result is under its limit. ``call`` checks what it got itself: a call that raises is
    not made again.
    """
    _at_least_one(attempts)
    best = math.inf
    for _ in range(attempts):
        started = _now()
        call()
        best = min(best, _now() - started)
        if best < limit:
            break
    return best


async def fastest_async(call: Callable[[], Awaitable[object]], *, limit: float, attempts: int = ATTEMPTS) -> float:
    """``fastest`` for a call that is awaited."""
    _at_least_one(attempts)
    best = math.inf
    for _ in range(attempts):
        started = _now()
        await call()
        best = min(best, _now() - started)
        if best < limit:
            break
    return best


def _at_least_one(attempts: int) -> None:
    if attempts < 1:
        raise ValueError("The fastest call is the fastest of at least one call.")
