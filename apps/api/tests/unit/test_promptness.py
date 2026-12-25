"""An answer "at once" is judged by the fastest of a few calls, never by one (``tests.promptness``).

The clock here is made up and only a call moves it, so these tests say the same on every machine, which is what they
are about.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator

import anyio
import pytest

from tests import promptness
from tests.promptness import ATTEMPTS, fastest, fastest_async


class Calls:
    """Calls that take what ``seconds`` says, one after the other; the last value is repeated."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *seconds: float) -> None:
        self.clock = 0.0
        self.made = 0
        self._seconds: Iterator[float] = iter(seconds)
        self._last = seconds[-1]
        monkeypatch.setattr(promptness, "_now", lambda: self.clock)

    def call(self) -> None:
        self.made += 1
        self._last = next(self._seconds, self._last)
        self.clock += self._last

    async def call_async(self) -> None:
        self.call()


def test_a_call_under_the_limit_is_made_once(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = Calls(monkeypatch, 0.02)

    assert fastest(calls.call, limit=0.5) == pytest.approx(0.02)
    assert calls.made == 1


def test_a_call_that_a_busy_machine_delayed_is_made_again(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = Calls(monkeypatch, 0.9, 0.7, 0.03, 0.01)

    assert fastest(calls.call, limit=0.5) == pytest.approx(0.03)
    assert calls.made == 3  # no call after the first one under the limit


def test_a_wait_in_the_code_is_in_every_call_and_in_the_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = Calls(monkeypatch, 1.2, 1.0, 1.1)

    seconds = fastest(calls.call, limit=0.5)

    assert seconds == pytest.approx(1.0)
    assert not seconds < 0.5  # what the calling test asserts, and it fails
    assert calls.made == ATTEMPTS


def test_the_number_of_calls_is_the_callers_to_set(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = Calls(monkeypatch, 2.0)

    assert fastest(calls.call, limit=0.5, attempts=2) == pytest.approx(2.0)
    assert calls.made == 2


@pytest.mark.parametrize("attempts", [0, -1])
def test_no_call_at_all_is_a_mistake_of_the_test(monkeypatch: pytest.MonkeyPatch, attempts: int) -> None:
    calls = Calls(monkeypatch, 0.01)

    with pytest.raises(ValueError, match="at least one call"):
        fastest(calls.call, limit=0.5, attempts=attempts)
    assert calls.made == 0


def test_a_call_that_fails_is_not_made_again(monkeypatch: pytest.MonkeyPatch) -> None:
    """The call asserts what it got: a wrong answer is a failure, however fast the next one would be."""
    calls = Calls(monkeypatch, 0.9)

    def refused() -> None:
        calls.call()
        raise AssertionError("503 was expected")

    with pytest.raises(AssertionError, match="503 was expected"):
        fastest(refused, limit=0.5)
    assert calls.made == 1


def run(measure: Callable[[], object]) -> float:
    async def main() -> float:
        return await measure()  # type: ignore[misc, no-any-return]

    return anyio.run(main)


def test_the_same_holds_for_a_call_that_is_awaited(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = Calls(monkeypatch, 0.9, 0.04)
    assert run(lambda: fastest_async(calls.call_async, limit=0.5)) == pytest.approx(0.04)
    assert calls.made == 2

    always = Calls(monkeypatch, 1.5)
    assert run(lambda: fastest_async(always.call_async, limit=0.5)) == pytest.approx(1.5)
    assert always.made == ATTEMPTS

    with pytest.raises(ValueError, match="at least one call"):
        run(lambda: fastest_async(always.call_async, limit=0.5, attempts=0))
