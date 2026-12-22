"""Slow work runs outside the request threads, at most so many pieces at once (design R2, SEC-09)."""

from __future__ import annotations

import threading
from contextvars import ContextVar

import anyio
import anyio.to_thread
import pytest

from app.kernel.errors import NotFoundError, RateLimitedError
from app.kernel.http.own_threads import OwnThreads, off_the_request_threads

marker: ContextVar[str] = ContextVar("marker", default="unset")


def test_work_runs_on_another_thread_with_the_callers_context() -> None:
    async def main() -> tuple[int, str]:
        marker.set("request")
        return await OwnThreads(1).run(lambda: (threading.get_ident(), marker.get()))

    ident, seen = anyio.run(main)
    assert ident != threading.get_ident()
    assert seen == "request"


def test_work_takes_no_request_thread() -> None:
    """While the work runs, the default limiter, which counts the request threads, lends none."""

    async def main() -> float:
        started, release = threading.Event(), threading.Event()
        borrowed = -1.0

        def work() -> None:
            started.set()
            release.wait(5)

        async with anyio.create_task_group() as group:
            group.start_soon(OwnThreads(1).run, work)
            while not started.is_set():
                await anyio.sleep(0.001)
            borrowed = anyio.to_thread.current_default_thread_limiter().borrowed_tokens
            release.set()
        return borrowed

    assert anyio.run(main) == 0


def marked() -> bool:
    """Whether this thread is said to be no request thread, as the database reads it."""
    return getattr(threading.current_thread(), "takes_no_request_thread", False)


def test_the_thread_is_said_to_be_no_request_thread_for_the_work_and_no_longer() -> None:
    """anyio lends the same threads to requests later, so the mark goes with the work, also when it raises."""

    async def main() -> bool:
        return await OwnThreads(1).run(marked)

    def fails_after_a_block_inside_its_own() -> None:
        with off_the_request_threads():
            with off_the_request_threads():
                assert marked()
            assert marked()  # still the outer block's
            raise NotFoundError()

    assert anyio.run(main)
    assert not marked()
    with pytest.raises(NotFoundError):
        fails_after_a_block_inside_its_own()
    assert not marked()


def test_past_the_bound_the_caller_is_refused_at_once_and_a_place_comes_back() -> None:
    async def main() -> None:
        threads = OwnThreads(1)
        started, release = threading.Event(), threading.Event()

        def work() -> None:
            started.set()
            release.wait(5)

        async with anyio.create_task_group() as group:
            group.start_soon(threads.run, work)
            while not started.is_set():
                await anyio.sleep(0.001)
            with pytest.raises(RateLimitedError) as refused:
                await threads.run(lambda: None)
            assert refused.value.retry_after_seconds == 1
            release.set()
        assert await threads.run(lambda: "free again") == "free again"

    anyio.run(main)


def test_an_error_reaches_the_caller_and_gives_the_place_back() -> None:
    def fails() -> None:
        raise NotFoundError()

    async def main() -> None:
        threads = OwnThreads(1)
        for _ in range(2):  # a place that was kept would make the second one a 429
            with pytest.raises(NotFoundError):
                await threads.run(fails)

    anyio.run(main)


def test_a_cancelled_caller_keeps_its_place_until_the_work_ends() -> None:
    """The bound is on the work this instance does, so a client that leaves cannot make room for more of it."""

    async def main() -> None:
        threads = OwnThreads(1)
        started, release, ended = threading.Event(), threading.Event(), threading.Event()

        def work() -> None:
            started.set()
            release.wait(5)
            ended.set()

        async with anyio.create_task_group() as group:

            async def caller() -> None:
                with anyio.CancelScope() as scope:
                    group.start_soon(cancel_soon, scope)
                    await threads.run(work)

            async def cancel_soon(scope: anyio.CancelScope) -> None:
                while not started.is_set():
                    await anyio.sleep(0.001)
                scope.cancel()
                await anyio.sleep(0.01)
                with pytest.raises(RateLimitedError):
                    await threads.run(lambda: None)
                assert not ended.is_set()
                release.set()

            group.start_soon(caller)
        assert ended.is_set()
        assert await threads.run(lambda: "free again") == "free again"

    anyio.run(main)


def test_it_needs_a_place() -> None:
    with pytest.raises(ValueError, match="at least one place"):
        OwnThreads(0)
