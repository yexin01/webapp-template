"""Threads of their own for slow work: a provider's call, a page read, a long answer.

FastAPI runs every synchronous route on the request threads (40 by default), which the requests waiting for a
database connection use too. Work that waits seconds for someone else's server must not take them: a few slow
providers would leave none for the rest of the API. A route that does such work is ``async def`` and awaits
``OwnThreads.run``, which runs it on a thread outside that pool, at most ``places`` at once per instance.

The bound is a setting of the module (``*_MAX_CONCURRENT_*``), declared as a ``Reservation`` of 0 request threads
(``app.kernel.infrastructure.reservations``). Past it the caller gets ``429`` at once: a queue would hide the load
from the client and hold its connection.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager

import anyio
import anyio.to_thread

from app.kernel.errors import RateLimitedError

_NO_REQUEST_THREAD = "takes_no_request_thread"


@contextmanager
def off_the_request_threads() -> Iterator[None]:
    """For work that the thread budget does not count, on a thread that takes none of the request threads or on one the
    budget leaves out (a job over HTTP): says so of the thread while the block runs. The database keeps its waiter
    places for the request threads it counts (``app.kernel.infrastructure.db``, which reads the attribute by name, so
    that this file needs no other to be taken elsewhere), so such a thread waits for a connection instead of being
    refused one."""
    thread = threading.current_thread()
    before = getattr(thread, _NO_REQUEST_THREAD, False)
    setattr(thread, _NO_REQUEST_THREAD, True)
    try:
        yield
    finally:
        setattr(thread, _NO_REQUEST_THREAD, before)


async def run_apart[T](work: Callable[[], T]) -> T:
    """What ``work()`` returns or raises, run on a thread the request pool does not lend.

    It keeps the request's context variables (the request ID in the logs, the record of what was authorized), since
    anyio copies them into the thread. A client that goes away does not interrupt work under way. Nothing here bounds
    how many run at once: the caller does, with ``OwnThreads`` or with a gate where the others wait
    (``app.kernel.http.admission``).
    """

    def apart() -> T:
        with off_the_request_threads():
            return work()

    # A limiter of its own: the default one counts the request threads.
    return await anyio.to_thread.run_sync(apart, limiter=anyio.CapacityLimiter(1))


class OwnThreads:
    """At most ``places`` pieces of blocking work at once, each run apart from the request threads (``run_apart``).
    A place is given back when the work ends, so ``places`` stays the bound on what this instance really does."""

    def __init__(self, places: int) -> None:
        if places < 1:
            raise ValueError(f"OwnThreads needs at least one place, not {places}")
        self._places = threading.BoundedSemaphore(places)

    async def run[T](self, work: Callable[[], T]) -> T:
        """What ``work()`` returns or raises; ``RateLimitedError`` (429) while every place is taken."""
        if not self._places.acquire(blocking=False):
            raise RateLimitedError(retry_after_seconds=1)
        try:
            return await run_apart(work)
        finally:
            self._places.release()
