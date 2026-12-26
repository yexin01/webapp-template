"""A crowd that takes every waiter place of a database (``Database``, "The thread budget"), for tests of what other
threads get meanwhile, and a burst of requests that asks for more places than there are."""

from __future__ import annotations

import threading
from collections.abc import Mapping, Sequence
from types import TracebackType
from typing import TYPE_CHECKING, Self

import anyio
import httpx
import pytest

from app.kernel.errors import DependencyUnavailableError
from app.kernel.infrastructure.db import WORKER_ROLE, Database
from tests.waiting import wait_until

if TYPE_CHECKING:
    from tests.conftest import Harness


def waiting_for_a_connection(database: Database, role: str = WORKER_ROLE) -> int:
    """Threads blocked in the pool of ``role``."""
    return database._pool(role).get_stats().get("requests_waiting", 0)


def select_one(database: Database, role: str = WORKER_ROLE) -> int:
    with database.transaction(role, {}) as conn:
        [(one,)] = conn.execute("SELECT 1").fetchall()
    return one


def answers_to_a_burst(
    h: Harness, monkeypatch: pytest.MonkeyPatch, paths: Sequence[str], headers: Mapping[str, str], role: str
) -> list[int]:
    """The statuses of three times as many GET requests at once as ``role`` has waiter places, over ``paths`` in turn.

    Every connection of ``role`` is held until each request has been answered, waits for a connection, or waits for its
    turn on the event loop. ``h`` needs a long connect timeout: here it only ends a broken test."""
    database = h.container.kernel.database
    burst = 3 * database.role_waiters_limits[role]
    gates: list[anyio.Semaphore] = []
    semaphore = anyio.Semaphore

    def recorded(initial_value: int) -> anyio.Semaphore:
        gates.append(semaphore(initial_value))
        return gates[-1]

    monkeypatch.setattr(anyio, "Semaphore", recorded)
    pool = database._pool(role)
    held = [pool.getconn() for _ in range(pool.max_size)]
    answered: list[int] = []

    def settled() -> int:
        queued = sum(gate.statistics().tasks_waiting for gate in gates)
        return len(answered) + waiting_for_a_connection(database, role) + queued

    async def together() -> None:
        transport = httpx.ASGITransport(app=h.client.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:

            async def ask(path: str) -> None:
                answered.append((await client.get(path, headers=dict(headers))).status_code)

            with anyio.fail_after(60):  # only ends a broken test
                async with anyio.create_task_group() as group:
                    for n in range(burst):
                        group.start_soon(ask, paths[n % len(paths)])
                    while settled() < burst:
                        await anyio.sleep(0.01)
                    while held:
                        pool.putconn(held.pop())

    try:
        anyio.run(together)
    finally:
        while held:
            pool.putconn(held.pop())
    assert len(answered) == burst
    return answered


class Crowd:
    """Every connection of ``role`` held, and as many request threads waiting for one as the role has waiter places.
    ``refused`` counts those of the crowd that got no connection in the end."""

    def __init__(self, database: Database, role: str = WORKER_ROLE) -> None:
        self._database, self._role = database, role
        self._held: list[object] = []
        self._threads: list[threading.Thread] = []
        self.refused: list[str] = []
        self.size = database.role_waiters_limits[role]

    def gather(self) -> None:
        pool = self._database._pool(self._role)
        self._held = [pool.getconn() for _ in range(pool.max_size)]
        self._threads = [threading.Thread(target=self._request, daemon=True) for _ in range(self.size)]
        for thread in self._threads:
            thread.start()
        wait_until(
            lambda: waiting_for_a_connection(self._database, self._role) >= self.size,
            "the crowd did not gather",
            seconds=60,  # only ends a broken test: a busy machine takes long to start so many threads
        )

    def disperse(self) -> None:
        """Give the connections back: whoever waits is then served."""
        pool = self._database._pool(self._role)
        while self._held:
            pool.putconn(self._held.pop())  # type: ignore[arg-type]
        for thread in self._threads:
            thread.join(10)

    def __enter__(self) -> Self:
        self.gather()
        return self

    def __exit__(
        self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None
    ) -> None:
        self.disperse()

    def _request(self) -> None:
        try:
            select_one(self._database, self._role)
        except DependencyUnavailableError:
            self.refused.append(self._role)
