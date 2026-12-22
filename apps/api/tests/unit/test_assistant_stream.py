"""The response that carries a run's events (AST-06): its end, its deadline and a shutdown."""

from __future__ import annotations

import contextlib
import json
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any
from uuid import uuid4

import anyio
import pytest

from app.modules.assistant.domain import RunEvent, RunStarted, RunText
from app.modules.assistant.routes import Runs, answer_stream

# Only a broken test waits this long: a passing one goes on as soon as what it waits for has happened.
GIVE_UP_SECONDS = 60.0


def started() -> RunStarted:
    return RunStarted(uuid4(), uuid4(), uuid4())


def served(events: Callable[[threading.Event], Iterator[RunEvent]], longest: float) -> list[dict[str, Any]]:
    """The events a client reads that stays until the response ends."""
    sent: list[bytes] = []

    async def receive() -> Any:
        await anyio.sleep_forever()

    async def send(message: Any) -> None:
        sent.append(message.get("body", b""))

    async def drive() -> None:
        response = await answer_stream(Runs(), events, lambda: None, lambda: None, longest)
        await response({"type": "http", "asgi": {"spec_version": "2.3"}}, receive, send)

    anyio.run(drive)
    blocks = b"".join(sent).decode().split("\n\n")
    return [json.loads(block.removeprefix("data: ")) for block in blocks if block.startswith("data: ")]


def test_a_run_past_the_deadline_is_ended_and_told_to_stop() -> None:
    told = threading.Event()

    def events(stop: threading.Event) -> Iterator[RunEvent]:
        yield started()
        if stop.wait(GIVE_UP_SECONDS):
            told.set()

    read = served(events, 0.3)
    assert [event["type"] for event in read] == ["started", "failed"]
    assert read[-1]["code"] == "interrupted"
    assert told.wait(GIVE_UP_SECONDS)


def test_the_deadline_counts_from_the_runs_start_not_from_its_first_event() -> None:
    longest = 1.0

    def events(_stop: threading.Event) -> Iterator[RunEvent]:
        time.sleep(longest + 0.1)  # the run's time is up before it says anything
        yield started()
        yield RunText("late")

    # Had the time counted from the first event, the text would have been sent too.
    assert [event["type"] for event in served(events, longest)] == ["started", "failed"]


def test_a_run_stopped_before_it_said_anything_ends_with_a_failure() -> None:
    """A shutdown: the last event is always one that ends."""

    def events(_stop: threading.Event) -> Iterator[RunEvent]:
        return iter(())

    assert [(event["type"], event["code"]) for event in served(events, 30)] == [("failed", "unavailable")]


def test_a_run_stopped_in_the_middle_ends_with_a_failure() -> None:
    def events(_stop: threading.Event) -> Iterator[RunEvent]:
        yield started()
        yield RunText("half")

    assert [event["type"] for event in served(events, 30)] == ["started", "text", "failed"]


def test_a_shutdown_stops_the_runs_under_way_and_waits_for_them(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.modules.assistant.routes._SHUTDOWN_SECONDS", GIVE_UP_SECONDS)
    runs, stop, ended = Runs(), threading.Event(), threading.Event()

    def work() -> None:
        stop.wait(GIVE_UP_SECONDS)
        ended.set()

    runs.start(work, stop)
    runs.stop_all()
    assert (stop.is_set(), ended.is_set()) == (True, True)


@pytest.mark.parametrize("why", ["no-thread", "cancelled"])
def test_the_place_of_a_run_that_cannot_start_is_given_back_though_its_cleanup_never_runs(
    why: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The messages are removed on a second thread. What stopped the run's own can stop that one too, and a request
    that is cancelled starts none; a place that is not given back then is lost until the process ends."""
    done: list[str] = []

    class NoThread(Runs):
        def start(self, work: Callable[[], None], stop: threading.Event) -> None:
            raise RuntimeError("can't start new thread")

    async def no_thread(*_args: object) -> None:
        raise RuntimeError("can't start new thread")

    async def drive() -> None:
        with anyio.CancelScope() as scope:
            if why == "cancelled":
                scope.cancel()
            else:
                monkeypatch.setattr(anyio.to_thread, "run_sync", no_thread)
            await answer_stream(
                NoThread(),
                lambda _stop: iter(()),
                lambda: done.append("released"),
                lambda: done.append("abandoned"),
                30,
            )

    with contextlib.suppress(RuntimeError):
        anyio.run(drive)
    assert done == ["released"]
