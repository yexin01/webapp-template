"""The turns of requests with keys (``KeySignIn``, KEY-07): two of one key at once, a bound for all of them, a wait that
ends, and nothing left behind by keys that were made up."""

from __future__ import annotations

import gc
import logging
from collections import Counter
from typing import Any

import anyio
import pytest

from app.kernel.errors import DependencyUnavailableError
from app.kernel.http.api_keys import KeySignIn


class NoKeys:
    """The turns are taken here without signing anyone in."""

    def claims(self, token: str) -> bool:
        raise AssertionError("not asked")

    def admit(self, *_: Any) -> Any:
        raise AssertionError("not asked")

    def authenticate(self, *_: Any) -> Any:
        raise AssertionError("not asked")


def turns(places: int, wait_seconds: float = 5.0) -> KeySignIn:
    return KeySignIn(NoKeys(), places=places, wait_seconds=wait_seconds)


def peaks(sign_in: KeySignIn, tokens: list[str]) -> tuple[int, Counter[str]]:
    """The most that had a turn at once, of all the requests with ``tokens`` and of those with each."""

    async def main() -> tuple[int, Counter[str]]:
        inside: Counter[str] = Counter()
        most: Counter[str] = Counter()
        most_of_all = 0

        async def request(token: str) -> None:
            nonlocal most_of_all
            async with sign_in._turn(token):
                inside[token] += 1
                most[token] = max(most[token], inside[token])
                most_of_all = max(most_of_all, inside.total())
                await anyio.sleep(0.01)  # long enough for every other request to come as far as it can
                inside[token] -= 1

        with anyio.fail_after(30):
            async with anyio.create_task_group() as requests:
                for token in tokens:
                    requests.start_soon(request, token)
        return most_of_all, most

    return anyio.run(main)


def test_two_requests_of_one_key_have_a_turn_at_once_and_leave_the_rest_to_other_keys() -> None:
    of_all, of_each = peaks(turns(places=5), ["a"] * 8 + ["b", "c", "d"])
    assert of_all == 5
    assert of_each == {"a": 2, "b": 1, "c": 1, "d": 1}


def test_all_keys_together_have_no_more_turns_than_places() -> None:
    of_all, _ = peaks(turns(places=3), [f"made-up-{n}" for n in range(12)])
    assert of_all == 3


@pytest.mark.parametrize("held", [["a", "a"], ["b", "c", "d"]], ids=["its own key's turns", "every place"])
def test_a_turn_that_does_not_come_in_time_is_a_503_and_leaves_nothing_taken(
    held: list[str], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING)
    sign_in = turns(places=3, wait_seconds=0.05)

    async def main() -> str:
        leave = anyio.Event()

        async def hold(token: str) -> None:
            async with sign_in._turn(token):
                await leave.wait()

        with anyio.fail_after(30):
            async with anyio.create_task_group() as others:
                for token in held:
                    others.start_soon(hold, token)
                await anyio.sleep(0.01)
                with pytest.raises(DependencyUnavailableError) as refused:
                    async with sign_in._turn("a"):
                        pass  # never: no turn was free
                leave.set()
            async with sign_in._turn("a"), sign_in._turn("a"), sign_in._turn("b"):  # every turn came back
                return refused.value.public_message

    assert anyio.run(main) == "The server is busy. Try again shortly."
    noted = [(r.getMessage(), getattr(r, "limit", None)) for r in caplog.records]
    assert noted == [("api_key_admission_timeout", 3)]


def test_a_key_leaves_nothing_behind_once_its_last_request_is_done() -> None:
    sign_in = turns(places=4)

    async def main() -> tuple[int, int]:
        async def request(token: str) -> None:
            async with sign_in._turn(token):
                await anyio.sleep(0)

        async with sign_in._turn("known"):
            async with anyio.create_task_group() as requests:
                for n in range(50):
                    requests.start_soon(request, f"made-up-{n}")
            gc.collect()
            during = len(sign_in._gates_of_this_loop().by_key)
        gc.collect()
        return during, len(sign_in._gates_of_this_loop().by_key)

    assert anyio.run(main) == (1, 0)
