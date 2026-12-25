"""The gate that admits the reads of the first steps (STEP-03). A read takes no request-scoped transaction, so that a
check refused inside its own transaction rolls back that one alone; a burst waits at the gate instead, as many at once
as request transactions. A change is one request-scoped transaction, as every counted write is."""

from __future__ import annotations

import logging
from contextlib import AbstractAsyncContextManager, asynccontextmanager

import anyio
import pytest

from app.bootstrap import build_container
from app.kernel.errors import DependencyUnavailableError
from app.modules.first_steps import routes
from app.modules.first_steps.routes import Admission
from tests.conftest import make_settings


def place(admission: Admission) -> AbstractAsyncContextManager[None]:
    return asynccontextmanager(admission.place)()


async def peak_inside(admission: Admission, requests: int) -> int:
    """Start ``requests`` at once; how many held a place together. One never given back times out, not hangs."""
    inside = peak = 0
    leave = anyio.Event()

    async def request() -> None:
        nonlocal inside, peak
        async with place(admission):
            inside += 1
            peak = max(peak, inside)
            await leave.wait()
            inside -= 1

    with anyio.fail_after(5):
        async with anyio.create_task_group() as tasks:
            for _ in range(requests):
                tasks.start_soon(request)
            await anyio.sleep(0.2)
            leave.set()
    return peak


@pytest.mark.parametrize("places", [1, 2, 5])
def test_at_most_as_many_requests_as_places_run_at_once(places: int) -> None:
    assert anyio.run(peak_inside, Admission(places, 5.0), places + 3) == places


def test_a_request_that_finds_no_place_in_time_is_refused_and_takes_none(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING, logger=routes.__name__)
    admission = Admission(1, 0.05)

    async def main() -> list[str]:
        seen: list[str] = []
        async with place(admission):
            with pytest.raises(DependencyUnavailableError):
                async with place(admission):
                    seen.append("inside")  # never: the only place is held
        with anyio.fail_after(5):  # the refused request holds nothing: the place is free again
            async with place(admission):
                seen.append("admitted")
        return seen

    assert anyio.run(main) == ["admitted"]
    noted = [(r.getMessage(), getattr(r, "limit", None)) for r in caplog.records if r.name == routes.__name__]
    assert noted == [("first_steps_admission_timeout", 1)]


def test_a_gate_has_at_least_one_place() -> None:
    with pytest.raises(ValueError, match="at least one place"):
        Admission(0, 1.0)


def test_each_read_takes_a_place_of_one_gate_and_each_change_a_request_transaction() -> None:
    """The place is taken once the token is verified, and the gate has the size and wait of request transactions."""
    container = build_container(make_settings(database_pool_max_size=2, database_connect_timeout_seconds=4))
    try:
        authenticate = container.identity.auth.authenticate
        [router] = container.first_steps.contribution.routers
        gates: list[Admission] = []
        changes = 0
        for route in router.routes:
            calls = [dependency.call for dependency in route.dependant.dependencies]  # type: ignore[attr-defined]
            taken = [i for i, call in enumerate(calls) if isinstance(getattr(call, "__self__", None), Admission)]
            scoped = [call for call in calls if getattr(call, "__qualname__", "").startswith("request_transaction.")]
            if "GET" in route.methods:  # type: ignore[attr-defined]
                assert not scoped, route.path  # type: ignore[attr-defined]
                assert calls.index(authenticate) < taken[0], route.path  # type: ignore[attr-defined]
                gates.append(calls[taken[0]].__self__)
            else:
                assert not taken, route.path  # type: ignore[attr-defined]
                assert scoped == [container.kernel.request_transaction], route.path  # type: ignore[attr-defined]
                changes += 1
        assert (len(gates), changes) == (2, 2)
        assert gates[0] is gates[1]
        assert (gates[0].places, gates[0].wait_seconds) == (2, 4)
    finally:
        container.close()
