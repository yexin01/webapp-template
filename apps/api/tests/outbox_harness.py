"""What the outbox tests share (ARCH-15): a stopwatch in place of the clock the pass reads, seeded events and their
rows, and a server process whose requests run the pass after their response.

Waits are on events, each with a time limit: a test that goes wrong fails within seconds instead of hanging.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator, Sequence
from concurrent.futures import Future
from contextlib import contextmanager
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import anyio
import pytest
from anyio.from_thread import BlockingPortal, start_blocking_portal

from app.kernel.application import outbox as outbox_module
from app.kernel.application.outbox import OutboxDispatcher, note_recorded_event
from app.kernel.events import DomainEvent
from app.kernel.http import request_scope as request_scope_module
from app.kernel.http.request_scope import AfterResponseDispatch
from tests.conftest import Harness, superuser_query

# How long a handler that hangs waits at most, and how long a test waits for what should happen. Both only end a broken
# test, so they are far past any pause of a busy machine.
HANG_SECONDS = 120
WAIT_SECONDS = 60

# An event as a request records it: its ID and its class, or its type's name.
Recorded = tuple[UUID, type[DomainEvent] | str]


class Stopwatch:
    """Stands in for a module's ``time``: it moves only when a handler says that it took that long."""

    def __init__(self) -> None:
        self.now = 1_000.0

    def monotonic(self) -> float:
        return self.now


def stopwatch_for_the_pass(monkeypatch: pytest.MonkeyPatch) -> Stopwatch:
    """A stopwatch in place of the time that the dispatcher and the pass read."""
    watch = Stopwatch()
    for module in (outbox_module, request_scope_module):
        monkeypatch.setattr(module, "time", watch)
    return watch


def seeded_event(
    harness: Harness,
    event_type: str,
    *,
    age: timedelta = timedelta(0),
    due: timedelta = timedelta(0),
    tried: int = 0,
) -> UUID:
    """A pending event that was recorded ``age`` ago, falls due ``due`` from now and has been tried ``tried`` times.
    Its payload holds ``step`` 0, which a type without that field ignores."""
    event_id, now = uuid4(), harness.clock.now()
    superuser_query(
        harness.database_url,
        "INSERT INTO app.outbox (id, event_type, payload, occurred_at, available_at, attempts) "
        "VALUES (%s, %s, '{\"step\": 0}', %s, %s, %s)",
        (event_id, event_type, now - age, now + due, tried),
    )
    return event_id


def rows(harness: Harness) -> dict[UUID, tuple[str, int]]:
    """The status and the attempts of every event."""
    found = superuser_query(harness.database_url, "SELECT id, status, attempts FROM app.outbox")
    return {event_id: (status, attempts) for event_id, status, attempts in found}


def _request(records: Sequence[Recorded]) -> dict[str, Any]:
    named = [(event_id, event if isinstance(event, str) else event.event_type) for event_id, event in records]
    return {"type": "http", "records": named}


def middleware_for(harness: Harness, outbox: OutboxDispatcher) -> AfterResponseDispatch:
    """The pass after a response, around an application that records the events its scope names."""

    async def app(scope: Any, receive: Any, send: Any) -> None:
        for event_id, event_type in scope["records"]:
            note_recorded_event(event_id, event_type)

    return AfterResponseDispatch(app, dispatcher=outbox, database=harness.container.kernel.database)


def one_request(harness: Harness, outbox: OutboxDispatcher, records: Sequence[Recorded]) -> None:
    """One request whose response records ``records``, on a server of its own, with what runs after it. It runs on
    this thread's context, so what the test has set in it (a request ID, say) is the request's."""
    anyio.run(middleware_for(harness, outbox), _request(records), None, None)


class Hang:
    """A handler that waits, as one does for a server that does not answer, until the test lets go of it."""

    def __init__(self) -> None:
        self.release = threading.Event()
        self.entered = threading.Semaphore(0)
        self.seen: list[UUID] = []

    def __call__(self, event: Any) -> None:
        self.seen.append(event.id)
        self.entered.release()
        self.release.wait(HANG_SECONDS)

    def await_entered(self, count: int) -> None:
        for n in range(count):
            assert self.entered.acquire(timeout=WAIT_SECONDS), f"only {n} of {count} handlers started"


class Server:
    """Requests to one server process: each call of ``request`` is one request, whose response records ``records``,
    and whose future is done once what comes after the response is."""

    def __init__(self, portal: BlockingPortal, harness: Harness, outbox: OutboxDispatcher) -> None:
        self._portal = portal
        self._middleware = middleware_for(harness, outbox)

    def request(self, *records: Recorded) -> Future[None]:
        return self._portal.start_task_soon(self._middleware, _request(records), None, None)


@contextmanager
def server(harness: Harness, outbox: OutboxDispatcher, *hangs: Hang) -> Iterator[Server]:
    """A server whose hanging handlers are let go when the block ends, however it ends."""
    with start_blocking_portal() as portal:
        try:
            yield Server(portal, harness, outbox)
        finally:
            for hang in hangs:
                hang.release.set()
