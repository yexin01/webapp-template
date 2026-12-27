"""A limit on processor time stretches with the machine and never with the work (``tests.cpu_budget``).

The machines here are made up: a clock that only work moves, and a yardstick that takes what a machine so many times
slower would take. So these tests say the same on every machine, which is what they are about.
"""

from __future__ import annotations

import gc
import math
import time
from collections.abc import Callable, Iterator

import pytest

from tests import cpu_budget
from tests.cpu_budget import ATTEMPTS, REFERENCE_SECONDS, within


class Machine:
    """A machine ``slower`` times slower than the reference one."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, slower: float = 1.0) -> None:
        self.slower = slower
        self.clock = 0.0
        self.runs = 0
        # What something else on the machine adds to each run of the work, and to each run of the yardstick.
        self.disturbances: Iterator[float] = iter(())
        self.yardstick_disturbances: Iterator[float] = iter(())
        monkeypatch.setattr(cpu_budget, "_now", lambda: self.clock)
        monkeypatch.setattr(cpu_budget, "_yardstick", self._yardstick)

    def _yardstick(self) -> None:
        self.clock += REFERENCE_SECONDS * self.slower + next(self.yardstick_disturbances, 0.0)

    def work(self, reference_seconds: float, result: str = "done") -> Callable[[], str]:
        """Work that takes ``reference_seconds`` on the reference machine."""

        def run() -> str:
            self.runs += 1
            self.clock += reference_seconds * self.slower + next(self.disturbances, 0.0)
            return result

        return run


def test_work_within_its_limit_is_run_once_and_gives_its_result(monkeypatch: pytest.MonkeyPatch) -> None:
    machine = Machine(monkeypatch)

    assert within(1.0, machine.work(0.5, "the result")) == "the result"
    assert machine.runs == 1


def test_work_over_its_limit_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    machine = Machine(monkeypatch)

    with pytest.raises(AssertionError, match=r"1\.500 s where 1\.000 s were allowed"):
        within(1.0, machine.work(1.5))
    assert machine.runs == ATTEMPTS


@pytest.mark.parametrize("slower", [2.5, 10.0, 80.0])
def test_a_slower_machine_gets_as_much_more_time_as_it_is_slower(
    monkeypatch: pytest.MonkeyPatch, slower: float
) -> None:
    machine = Machine(monkeypatch, slower)

    assert within(1.0, machine.work(0.9)) == "done"
    assert machine.runs == 1


@pytest.mark.parametrize("slower", [2.5, 10.0, 80.0])
def test_work_that_takes_too_long_takes_too_long_on_a_slower_machine_too(
    monkeypatch: pytest.MonkeyPatch, slower: float
) -> None:
    machine = Machine(monkeypatch, slower)

    with pytest.raises(AssertionError, match=rf"this machine: {slower:.1f} times slower"):
        within(1.0, machine.work(1.5))


def test_a_faster_machine_gets_what_the_limit_says_and_no_less(monkeypatch: pytest.MonkeyPatch) -> None:
    machine = Machine(monkeypatch, slower=0.25)

    assert within(1.0, machine.work(3.9)) == "done"  # 0.975 s here
    with pytest.raises(AssertionError, match=r"1\.125 s where 1\.000 s were allowed"):
        within(1.0, machine.work(4.5))


def test_an_attempt_that_was_disturbed_is_made_again(monkeypatch: pytest.MonkeyPatch) -> None:
    machine = Machine(monkeypatch)
    machine.disturbances = iter([0.5, 0.5])

    assert within(1.0, machine.work(0.8)) == "done"
    assert machine.runs == 3


def test_work_far_over_its_limit_is_not_run_again(monkeypatch: pytest.MonkeyPatch) -> None:
    machine = Machine(monkeypatch)

    with pytest.raises(AssertionError):
        within(1.0, machine.work(4.5))
    assert machine.runs == 1


def test_a_disturbed_yardstick_allows_no_more_than_its_least_measurement(monkeypatch: pytest.MonkeyPatch) -> None:
    """Two of the three measurements say the machine is five times slower than it is."""
    machine = Machine(monkeypatch)
    machine.yardstick_disturbances = iter([4 * REFERENCE_SECONDS, 0.0, 4 * REFERENCE_SECONDS] * ATTEMPTS)

    with pytest.raises(AssertionError, match=r"this machine: 1\.0 times slower"):
        within(1.0, machine.work(1.5))


def test_the_failure_names_every_attempt(monkeypatch: pytest.MonkeyPatch) -> None:
    machine = Machine(monkeypatch, slower=2.0)
    machine.disturbances = iter([1.0])

    with pytest.raises(AssertionError) as caught:
        within(1.0, machine.work(1.5))

    message = str(caught.value)
    assert message.startswith("The work took more processor time than 1.0 s of the reference machine allow: ")
    assert message.count("were allowed") == ATTEMPTS
    assert "4.000 s where 2.000 s were allowed" in message  # the disturbed one
    assert message.count("3.000 s where 2.000 s were allowed") == ATTEMPTS - 1


def test_an_error_of_the_work_is_the_tests_error(monkeypatch: pytest.MonkeyPatch) -> None:
    Machine(monkeypatch)

    def work() -> None:
        raise LookupError("not found")

    with pytest.raises(LookupError):
        within(1.0, work)


class Left:
    """What another test left behind, or what the work makes."""


def collected() -> set[int]:
    """The objects that a garbage collection would go over now, by their address."""
    return {id(found) for found in gc.get_objects() if type(found) is Left}


def test_a_garbage_collection_in_the_work_goes_over_what_the_work_made_and_nothing_else() -> None:
    left = Left()
    assert id(left) in collected()

    def work() -> tuple[Left, set[int], bool]:
        made = Left()
        return made, collected(), gc.isenabled()

    made, seen, collecting = within(1.0, work)

    assert (seen, collecting) == ({id(made)}, True)
    assert {id(left), id(made)} <= collected()


def test_the_work_is_collected_as_often_beside_many_objects_as_in_a_new_process() -> None:
    def full_collections() -> int:
        before = gc.get_stats()[2]["collections"]
        kept = [[number] for number in range(200_000)]
        return gc.get_stats()[2]["collections"] - before if kept else 0

    alone = within(10.0, full_collections)
    others = [[number] for number in range(1_000_000)]
    gc.collect()

    assert within(10.0, full_collections) == alone > 0
    assert others


def test_the_work_is_collected_with_pythons_own_thresholds_and_all_is_as_before_after_it() -> None:
    of_the_suite = gc.get_threshold()
    left = Left()
    gc.set_threshold(12_345, 6, 7)
    try:
        assert within(1.0, gc.get_threshold) == (700, 10, 10)
        assert gc.get_threshold() == (12_345, 6, 7)

        with pytest.raises(ZeroDivisionError):
            within(1.0, lambda: 1 / 0)
        assert gc.get_threshold() == (12_345, 6, 7)
        assert id(left) in collected()
    finally:
        gc.set_threshold(*of_the_suite)


def test_waiting_costs_no_processor_time() -> None:
    """On the real clock: a limit far below the time that passes."""
    within(0.05, lambda: time.sleep(0.3))


def test_the_yardstick_is_long_enough_for_the_clock_to_measure_it() -> None:
    """On the real clock and the real yardstick: some milliseconds, and a slowness that is a number to multiply by."""
    assert cpu_budget._seconds_of(cpu_budget._yardstick) > 0.001
    slower = cpu_budget.slowness()
    assert slower >= 1.0
    assert math.isfinite(slower)
