"""The gate that admits searches (``Admission``, FIND-03, FIND-05).

The search routes have no request-scoped transaction, so the gate of that transaction does not bound them: without
one of their own, a burst of searches would wait on request threads for connections, and the database would refuse
the excess at once, other users' requests among them (ADR-0004). The gate is driven here as FastAPI drives the
dependency: entered before the handler, and left with the handler's exception, if any.
"""

from __future__ import annotations

import logging
import threading
from contextlib import AbstractAsyncContextManager, asynccontextmanager

import anyio
import pytest

from app.kernel.errors import DependencyUnavailableError
from app.modules.app_search import routes
from app.modules.app_search.routes import Admission


def place(admission: Admission) -> AbstractAsyncContextManager[None]:
    return asynccontextmanager(admission.place)()


async def peak_inside(admission: Admission, searches: int) -> int:
    """Start ``searches`` at once; how many held a place together. One never given back times out, not hangs."""
    inside = peak = 0
    leave = anyio.Event()

    async def search() -> None:
        nonlocal inside, peak
        async with place(admission):
            inside += 1
            peak = max(peak, inside)
            await leave.wait()
            inside -= 1

    with anyio.fail_after(5):
        async with anyio.create_task_group() as tasks:
            for _ in range(searches):
                tasks.start_soon(search)
            await anyio.sleep(0.2)
            leave.set()
    return peak


@pytest.mark.parametrize("places", [1, 2, 5])
def test_at_most_as_many_searches_as_places_run_at_once(places: int) -> None:
    assert anyio.run(peak_inside, Admission(places, 5.0), places + 3) == places


def test_a_search_that_finds_no_place_in_time_is_refused_and_takes_none(caplog: pytest.LogCaptureFixture) -> None:
    """A backlog cannot grow without bound: the wait is the one a request transaction has for its place."""
    caplog.set_level(logging.WARNING, logger=routes.__name__)
    admission = Admission(1, 0.05)

    async def main() -> list[str]:
        seen: list[str] = []
        async with place(admission):
            with pytest.raises(DependencyUnavailableError) as refused:
                async with place(admission):
                    seen.append("inside")  # never: the only place is held
            seen.append(type(refused.value).__name__)
        with anyio.fail_after(5):  # the refused search holds nothing: the place is free again
            async with place(admission):
                seen.append("admitted")
        return seen

    assert anyio.run(main) == ["DependencyUnavailableError", "admitted"]
    noted = [(r.getMessage(), getattr(r, "limit", None)) for r in caplog.records if r.name == routes.__name__]
    assert noted == [("app_search_admission_timeout", 1)]


def test_a_search_waits_for_a_place_that_frees_in_time() -> None:
    admission = Admission(1, 5.0)

    async def main() -> list[str]:
        order: list[str] = []
        first_inside = anyio.Event()

        async def first() -> None:
            async with place(admission):
                first_inside.set()
                await anyio.sleep(0.1)
                order.append("first left")

        async def second() -> None:
            await first_inside.wait()
            async with place(admission):
                order.append("second admitted")

        with anyio.fail_after(5):
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(first)
                tasks.start_soon(second)
        return order

    assert anyio.run(main) == ["first left", "second admitted"]


class SearchBrokeError(Exception):
    """What a search of these tests ends with."""


@pytest.mark.parametrize("ending", ["answered", "refused", "broke", "cancelled"])
def test_a_place_is_given_back_however_the_search_ends(ending: str) -> None:
    admission = Admission(1, 0.05)

    async def search() -> None:
        async with place(admission):
            if ending == "refused":
                raise DependencyUnavailableError("The database is unavailable.")
            if ending == "broke":
                raise SearchBrokeError
            if ending == "cancelled":
                await anyio.sleep(10)  # the client goes away meanwhile

    async def main() -> int:
        admitted = 0
        with anyio.fail_after(5):
            for _ in range(3):  # more searches than places, one after the other
                try:
                    with anyio.move_on_after(0.05 if ending == "cancelled" else 5):
                        await search()
                except (DependencyUnavailableError, SearchBrokeError):
                    pass
                async with place(admission):  # refused here if the search before kept its place
                    admitted += 1
        return admitted

    assert anyio.run(main) == 3


def test_each_event_loop_has_its_own_gate() -> None:
    """An AnyIO semaphore cannot wake a waiter of another event loop, and the tests' client runs every request on a
    loop of its own: one gate for all loops could leave a search waiting for a place that came back."""
    admission = Admission(1, 3.0)
    holding, leave, admitted = threading.Event(), threading.Event(), threading.Event()

    async def holder() -> None:
        async with place(admission):
            holding.set()
            await anyio.to_thread.run_sync(leave.wait, 60)

    async def other_loop() -> None:
        async with place(admission):
            admitted.set()

    first = threading.Thread(target=anyio.run, args=(holder,), daemon=True)
    first.start()
    try:
        assert holding.wait(30)
        threading.Thread(target=anyio.run, args=(other_loop,), daemon=True).start()
        assert admitted.wait(30)
    finally:
        leave.set()
        first.join(5)


@pytest.mark.parametrize("places", [0, -1])
def test_a_gate_without_a_place_cannot_be_built(places: int) -> None:
    """It would refuse every search after the wait: a mistake of the wiring, found when the module is built."""
    with pytest.raises(ValueError, match="at least one place"):
        Admission(places, 1.0)
