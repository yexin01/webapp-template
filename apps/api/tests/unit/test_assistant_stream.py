"""The response that carries a run's events (AST-06): its end, its deadline and a shutdown."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any
from uuid import uuid4

import anyio

from app.modules.assistant.domain import RunEvent, RunStarted, RunText
from app.modules.assistant.routes import Runs, answer_stream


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
    told: list[bool] = []

    def events(stop: threading.Event) -> Iterator[RunEvent]:
        yield started()
        told.append(stop.wait(5))

    read = served(events, 0.3)
    assert [event["type"] for event in read] == ["started", "failed"]
    assert read[-1]["code"] == "interrupted"
    for _ in range(100):
        if told:
            break
        time.sleep(0.05)
    assert told == [True]


def test_the_deadline_counts_from_the_runs_start_not_from_its_first_event() -> None:
    def events(stop: threading.Event) -> Iterator[RunEvent]:
        time.sleep(2.0)
        yield RunText("late")
        stop.wait(5)

    began = time.monotonic()
    read = served(events, 2.5)
    assert read[-1]["code"] == "interrupted"
    assert time.monotonic() - began < 3.8  # 4.5 if the time counted from the first event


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


def test_a_shutdown_stops_the_runs_under_way_and_waits_for_them() -> None:
    runs, stop, ended = Runs(), threading.Event(), threading.Event()

    def work() -> None:
        stop.wait(5)
        ended.set()

    runs.start(work, stop)
    runs.stop_all()
    assert (stop.is_set(), ended.is_set()) == (True, True)
