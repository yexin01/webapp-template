"""The gate of the routes without a request-scoped transaction (``Admission``, ADR-0004 §17): as many requests at once
as it has places, the others waiting, and one that finds no place in time refused."""

from __future__ import annotations

import logging

import anyio
import pytest

from app.kernel.errors import DependencyUnavailableError
from app.kernel.http.admission import Admission


def gate(places: int, wait_seconds: float = 5.0) -> Admission:
    return Admission(
        places,
        wait_seconds,
        timeout_event="things_admission_timeout",
        busy_message="The server is busy with other things. Try again shortly.",
        log=logging.getLogger("things"),
    )


@pytest.mark.parametrize("places", [1, 3])
def test_at_most_as_many_requests_as_places_run_at_once(places: int) -> None:
    admission = gate(places)

    async def main() -> int:
        inside = peak = 0
        leave = anyio.Event()

        async def request() -> None:
            nonlocal inside, peak
            async with admission.admitted():
                inside += 1
                peak = max(peak, inside)
                await leave.wait()
                inside -= 1

        with anyio.fail_after(5):
            async with anyio.create_task_group() as tasks:
                for _ in range(places + 3):
                    tasks.start_soon(request)
                await anyio.sleep(0.2)
                leave.set()
        return peak

    assert anyio.run(main) == places


def test_a_request_that_finds_no_place_in_time_is_told_the_gates_words(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING, logger="things")
    admission = gate(1, wait_seconds=0.05)

    async def main() -> str:
        async with admission.admitted():
            with pytest.raises(DependencyUnavailableError) as refused:
                async with admission.admitted():
                    pass  # never: the only place is held
        with anyio.fail_after(5):  # the refused request holds nothing: the place is free again
            async with admission.admitted():
                return refused.value.public_message

    assert anyio.run(main) == "The server is busy with other things. Try again shortly."
    noted = [(r.getMessage(), getattr(r, "limit", None)) for r in caplog.records if r.name == "things"]
    assert noted == [("things_admission_timeout", 1)]


@pytest.mark.parametrize("places", [0, -1])
def test_a_gate_without_a_place_cannot_be_built(places: int) -> None:
    """It would refuse every request after the wait: a mistake of the wiring, found when it is built."""
    with pytest.raises(ValueError, match="at least one place"):
        gate(places)
