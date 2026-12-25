"""Waiting for something the test controls, instead of sleeping and hoping (TEST-01).

A test that starts threads, sleeps, and then asserts passes without testing anything when the machine is busy:
the threads have not got where the test assumes. ``wait_until`` polls for the state itself, so the assertions that
follow run once it holds.
"""

from __future__ import annotations

import time
from collections.abc import Callable


def wait_until(condition: Callable[[], bool], what: str, seconds: float = 60.0) -> None:
    """Return once ``condition()`` is true; after ``seconds`` fail with ``what``.

    The bound only ends a broken test: a passing one returns as soon as the condition holds. It is far past any pause
    of a busy machine, so that no passing test meets it.
    """
    give_up = time.monotonic() + seconds
    while not condition():
        if time.monotonic() >= give_up:
            raise AssertionError(what)
        time.sleep(0.01)
