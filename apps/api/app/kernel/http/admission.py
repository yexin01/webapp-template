"""Admitting requests that no request-scoped transaction admits (ADR-0004 §17)."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import anyio
from anyio.lowlevel import RunVar

from app.kernel.errors import DependencyUnavailableError


class Admission:
    """At most ``places`` requests at once, per event loop (an ASGI server runs one per process).

    A route without a request-scoped transaction is not admitted by that transaction's gate, so it waits at one of its
    own, of the same size and wait. A request past the places waits here, holding no thread and no connection, before
    it takes a worker connection for its count; if no place frees within ``wait_seconds`` it gets a 503 with
    ``busy_message``, noted on ``log`` as ``timeout_event``, so a backlog cannot grow without bound. Without the gate,
    a burst would wait on request threads for connections, and the database would refuse the excess at once, other
    users' requests among them.
    """

    def __init__(
        self,
        places: int,
        wait_seconds: float,
        *,
        timeout_event: str,
        busy_message: str,
        log: logging.Logger,
    ) -> None:
        if places < 1:
            raise ValueError(f"An admission needs at least one place, not {places}")
        self.places = places
        self.wait_seconds = wait_seconds
        self._event = timeout_event
        self._busy = busy_message
        self._log = log
        self._gates: RunVar[anyio.Semaphore] = RunVar(f"{timeout_event}_{id(self)}")

    def _gate(self) -> anyio.Semaphore:
        try:
            return self._gates.get()
        except LookupError:
            gate = anyio.Semaphore(self.places)
            self._gates.set(gate)
            return gate

    async def place(self) -> AsyncIterator[None]:
        """Dependency: a place for one request, held until its answer is made."""
        async with self.admitted():
            yield

    @asynccontextmanager
    async def admitted(self) -> AsyncIterator[None]:
        """A place for one request while the block runs."""
        gate = self._gate()
        admitted = False
        with anyio.move_on_after(self.wait_seconds):
            await gate.acquire()
            admitted = True
        if not admitted:
            self._log.warning(self._event, extra={"limit": self.places})
            raise DependencyUnavailableError(self._busy)
        try:
            yield
        finally:
            gate.release()
