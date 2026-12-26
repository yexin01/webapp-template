"""Many requests with keys at once (KEY-07, T-39): each waits its turn to be signed in, and none takes the place of a
signed-in user's request.

A key is looked up in the database before anyone is known, so whoever can reach the API can ask for as many lookups as
they like, with keys they made up. Evidence: mocked (tokens, the membership directory), local (PostgreSQL).
"""

from __future__ import annotations

import logging
import threading
from collections import Counter
from collections.abc import Callable
from typing import Any
from uuid import uuid4

import anyio
import anyio.to_thread
import httpx
import pytest

from app.bootstrap import API_KEY_PREFIX
from app.kernel.api_keys import KeyIdentity
from app.kernel.authorization import Permission
from app.kernel.errors import AuthenticationError
from app.kernel.infrastructure.db import WORKER_ROLE
from app.modules.api_keys import domain as keys_domain
from tests.conftest import Harness
from tests.integration.test_api_keys import ON, PROJECTS, bearer, make_key, world
from tests.waiter_places import waiting_for_a_connection

pytestmark = pytest.mark.db

CEILING_SECONDS = 60  # only ends a broken test
Make = Callable[..., Harness]


@pytest.fixture(name="gates")
def gates_fixture(monkeypatch: pytest.MonkeyPatch) -> list[anyio.Semaphore]:
    """The gates made while the test runs, so that it can see a request waiting at one, where it holds neither a
    thread nor a connection."""
    made: list[anyio.Semaphore] = []
    semaphore = anyio.Semaphore

    def recorded(initial_value: int) -> anyio.Semaphore:
        made.append(semaphore(initial_value))
        return made[-1]

    monkeypatch.setattr(anyio, "Semaphore", recorded)
    return made


def at_the_gates(gates: list[anyio.Semaphore]) -> int:
    return sum(gate.statistics().tasks_waiting for gate in gates)


def client_of(harness: Harness) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=harness.client.app, raise_app_exceptions=False)
    return httpx.AsyncClient(transport=transport, base_url="http://test")


@pytest.mark.parametrize(("made_up", "answer"), [(False, 200), (True, 401)], ids=["one key", "made-up keys"])
def test_a_burst_of_keys_is_answered_and_refuses_no_write_of_a_signed_in_user(
    make_harness: Make, gates: list[anyio.Semaphore], made_up: bool, answer: int
) -> None:
    """Three times as many requests with keys as there are places to wait for a worker connection, while every such
    connection is taken: none is refused for the others, and the write of a session, which is counted on such a
    connection, still finds a place to wait (ARCH-08)."""
    harness = make_harness({**ON, "api_keys_requests_per_key_per_minute": 600, "database_connect_timeout_seconds": 30})
    alice, _ = world(harness)
    key = make_key(harness, alice)["key"]
    database = harness.container.kernel.database
    count = 3 * database.role_waiters_limits[WORKER_ROLE]
    keys = [keys_domain.new_key(API_KEY_PREFIX) if made_up else key for _ in range(count)]
    pool = database._pool(WORKER_ROLE)
    held = [pool.getconn() for _ in range(pool.max_size)]
    read: list[int] = []
    wrote: list[int] = []

    async def together() -> None:
        async with client_of(harness) as client:

            async def ask(token: str) -> None:
                read.append((await client.get(PROJECTS, headers=bearer(token))).status_code)

            async def write() -> None:
                wrote.append((await client.post(PROJECTS, json={"name": "mine"}, headers=alice)).status_code)

            with anyio.fail_after(CEILING_SECONDS):
                async with anyio.create_task_group() as requests:
                    for token in keys:
                        requests.start_soon(ask, token)
                    while len(read) + waiting_for_a_connection(database) + at_the_gates(gates) < count:
                        await anyio.sleep(0.01)
                    before = waiting_for_a_connection(database)
                    requests.start_soon(write)
                    while not wrote and waiting_for_a_connection(database) <= before:
                        await anyio.sleep(0.01)
                    while held:
                        pool.putconn(held.pop())

    try:
        anyio.run(together)
    finally:
        while held:
            pool.putconn(held.pop())
    assert wrote == [201], "the write of a signed-in user was refused for the keys sent at the same time"
    assert Counter(read) == {answer: count}


def test_a_key_that_nothing_has_to_be_read_for_is_refused_without_a_turn(
    make_harness: Make, caplog: pytest.LogCaptureFixture
) -> None:
    """A key on a route that takes none, and a mistyped one, are refused before anything is read (KEY-02): at once
    too while made-up keys have every place and wait for the database."""
    harness = make_harness({**ON, "clerk_max_concurrent_reads": 3, "database_connect_timeout_seconds": 30})
    alice, _ = world(harness)
    key = make_key(harness, alice)["key"]
    mistyped = key[:-1] + ("0" if key[-1] != "0" else "1")
    database = harness.container.kernel.database
    places = 3 + database.worker_pool_size
    pool = database._pool(WORKER_ROLE)
    held = [pool.getconn() for _ in range(pool.max_size)]
    caplog.set_level(logging.INFO)
    looked_up: list[int] = []

    async def together() -> tuple[int, int, int]:
        async with client_of(harness) as client:

            async def ask() -> None:
                made_up = keys_domain.new_key(API_KEY_PREFIX)
                looked_up.append((await client.get(PROJECTS, headers=bearer(made_up))).status_code)

            with anyio.fail_after(CEILING_SECONDS):
                async with anyio.create_task_group() as requests:
                    for _ in range(places):
                        requests.start_soon(ask)
                    while waiting_for_a_connection(database) < places:
                        await anyio.sleep(0.01)
                    no_key_here = await client.get("/api/v1/me", headers=bearer(key))
                    wrong_form = await client.get(PROJECTS, headers=bearer(mistyped))
                    still_waiting = waiting_for_a_connection(database)
                    while held:
                        pool.putconn(held.pop())
        return no_key_here.status_code, wrong_form.status_code, still_waiting

    try:
        assert anyio.run(together) == (401, 401, places)
    finally:
        while held:
            pool.putconn(held.pop())
    assert looked_up == [401] * places
    causes = Counter(getattr(r, "cause", None) for r in caplog.records if r.getMessage() == "api_key_refused")
    assert causes == {"route": 1, "malformed": 1, "unknown": places}


def test_past_the_places_a_key_waits_for_a_turn_no_longer_than_for_a_connection(
    make_harness: Make, caplog: pytest.LogCaptureFixture
) -> None:
    """Sign-ins that do not end hold every place: one more key is refused with ``503`` after the connect timeout, and
    said so in the log. None of them holds a request thread, so the sessions' requests are served."""
    # What a key waits. A session's request waits for its connection as long, and one can be slow to open.
    connect_timeout = 6
    harness = make_harness({**ON, "database_connect_timeout_seconds": connect_timeout, "clerk_max_concurrent_reads": 3})
    alice, _ = world(harness)
    places = 3 + harness.container.kernel.database.worker_pool_size
    release, inside = threading.Event(), []

    class Endless:
        """Keys whose lookup does not end before the test says so."""

        def claims(self, token: str) -> bool:
            return token.startswith(API_KEY_PREFIX)

        def admit(self, token: str, accepted: Permission | None) -> Permission:
            assert accepted is not None
            return accepted

        def authenticate(self, token: str, *_: Any) -> KeyIdentity:
            inside.append(token)
            release.wait(CEILING_SECONDS)
            raise AuthenticationError()

    outlet = harness.container.kernel.api_keys
    assert outlet is not None
    outlet.connect(Endless())
    caplog.set_level(logging.WARNING)
    answers: list[int] = []

    async def together() -> tuple[int, int, int, float]:
        async with client_of(harness) as client:

            async def ask() -> None:
                answers.append((await client.get(PROJECTS, headers=bearer(f"{API_KEY_PREFIX}{uuid4()}"))).status_code)

            with anyio.fail_after(CEILING_SECONDS):
                async with anyio.create_task_group() as requests:
                    for _ in range(places):
                        requests.start_soon(ask)
                    while len(inside) < places:
                        await anyio.sleep(0.01)
                    lent = anyio.to_thread.current_default_thread_limiter().borrowed_tokens
                    before = anyio.current_time()
                    one_more = await client.get(PROJECTS, headers=bearer(f"{API_KEY_PREFIX}{uuid4()}"))
                    waited = anyio.current_time() - before
                    session = await client.get(PROJECTS, headers=alice)
                    release.set()
        return int(lent), one_more.status_code, session.status_code, waited

    try:
        *answered, waited = anyio.run(together)
    finally:
        release.set()
    assert answered == [0, 503, 200]
    assert connect_timeout <= waited < connect_timeout + 4  # room for a slow machine, not for a second wait
    assert answers == [401] * places
    noted = [getattr(r, "limit", None) for r in caplog.records if r.getMessage() == "api_key_admission_timeout"]
    assert noted == [places]
