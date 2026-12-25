"""Admission of request-scoped transactions, and the bound on threads waiting
for request connections (ADR-0003).

The dependency is driven as FastAPI drives it: entered before the handler,
and left with the handler's exception, if any.
"""

from __future__ import annotations

import contextvars
import logging
import socket
import threading
import time
from collections.abc import Awaitable, Callable, Iterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager, contextmanager, suppress
from typing import Any
from unittest import mock

import anyio
import httpx
import pytest
from fastapi.testclient import TestClient

from app.kernel.errors import DependencyUnavailableError, ForbiddenError
from app.kernel.http.app import build_fastapi
from app.kernel.http.request_scope import request_transaction
from app.kernel.infrastructure.db import API_ROLE, WORKER_ROLE, Database, RequestScope
from tests.conftest import Harness, make_settings, superuser_query
from tests.promptness import fastest_async

pytestmark = pytest.mark.db

POOL = 2
# Limits that only end a broken test (a place that never comes back, a thread that waits for good). A good run reaches
# neither, so they are far past any pause of a busy machine. CONNECT is what a call may wait for a connection or a place
# where the test measures no such wait; HUNG is past it, so that the product's own refusal comes first.
CONNECT = 30.0
HUNG = 60.0

Scope = Callable[[], AbstractAsyncContextManager[None]]


def make_database(
    url: str, *, pool: int = POOL, workers: int = 1, threads: int = 40, connect_timeout: float = CONNECT
) -> Database:
    return Database(
        url,
        api_pool_size=pool,
        worker_pool_size=workers,
        connect_timeout=connect_timeout,
        statement_timeout_ms=30_000,
        request_threads=threads,
    )


@pytest.fixture(name="gates")
def gates_fixture(monkeypatch: pytest.MonkeyPatch) -> list[anyio.Semaphore]:
    """The admission gates made while the test runs, so that it can see a request waiting at one."""
    made: list[anyio.Semaphore] = []
    semaphore = anyio.Semaphore

    def recorded(initial_value: int) -> anyio.Semaphore:
        made.append(semaphore(initial_value))
        return made[-1]

    monkeypatch.setattr(anyio, "Semaphore", recorded)
    return made


async def until(condition: Callable[[], object]) -> None:
    """Return once ``condition()`` holds; the caller's ``anyio.fail_after`` ends a wait that never does."""
    while not condition():
        await anyio.sleep(0.01)


@contextmanager
def silent_database() -> Iterator[str]:
    """The URL of a server that accepts connections and never answers, like a hung database or pooler."""
    listener = socket.create_server(("127.0.0.1", 0))
    held: list[socket.socket] = []

    def accept() -> None:
        while True:
            try:
                held.append(listener.accept()[0])
            except OSError:
                return

    threading.Thread(target=accept, daemon=True).start()
    try:
        yield f"postgresql://u:p@127.0.0.1:{listener.getsockname()[1]}/app"
    finally:
        listener.close()
        for conn in held:
            conn.close()


def insert(database: Database, user: str) -> None:
    with database.transaction(API_ROLE, {"app.clerk_user_id": user}) as conn:
        conn.execute("INSERT INTO app.users (clerk_user_id) VALUES (%s)", (user,))


def users(url: str, prefix: str) -> int:
    return int(
        superuser_query(url, "SELECT count(*) FROM app.users WHERE clerk_user_id LIKE %s", (prefix + "%",))[0][0]
    )


async def peak_inside(scope: Scope, requests: int) -> int:
    """Start ``requests`` scoped requests at once; return how many were inside together.

    A place that was never given back makes this fail instead of hanging.
    """
    inside = peak = 0
    leave = anyio.Event()

    async def request() -> None:
        nonlocal inside, peak
        async with scope():
            inside += 1
            peak = max(peak, inside)
            await leave.wait()
            inside -= 1

    with anyio.fail_after(HUNG):
        async with anyio.create_task_group() as tg:
            for _ in range(requests):
                tg.start_soon(request)
            await anyio.sleep(0.2)
            leave.set()
    return peak


def run_watched[T](main: Callable[[], Awaitable[T]], seconds: float = HUNG) -> T:
    """``anyio.run(main)`` on a thread of its own, for tests that run blocks on the event loop's thread.

    Were that thread ever to wait for its own loop, it would wait for good, and no ``anyio.fail_after`` could fire:
    the test then fails here instead of stalling the session (the blocked thread is left behind, as a daemon).
    """
    outcome: list[tuple[bool, Any]] = []

    def run() -> None:
        try:
            outcome.append((True, anyio.run(main)))
        except BaseException as exc:  # noqa: BLE001 - raised again in the test's thread
            outcome.append((False, exc))

    loop = threading.Thread(target=run, daemon=True)
    loop.start()
    loop.join(seconds)
    assert not loop.is_alive(), f"the event loop's thread was still blocked after {seconds:g} s"
    finished, result = outcome[0]
    if not finished:
        raise result
    return result


def release_on_a_plain_thread(database: Database) -> None:
    """``release()`` on a thread the route started, carrying the request's context: neither the event loop's thread
    nor an AnyIO worker thread, so it cannot reach the loop to give the request's place back."""
    thread = threading.Thread(target=contextvars.copy_context().run, args=(database.release_request_transaction,))
    thread.start()
    thread.join(HUNG)


def test_at_most_pool_size_scoped_requests_run_at_once(db: str) -> None:
    database = make_database(db)
    try:
        assert anyio.run(peak_inside, asynccontextmanager(request_transaction(database)), POOL + 1) == POOL
    finally:
        database.close()


def test_each_event_loop_has_its_own_admission_gate() -> None:
    """An AnyIO semaphore cannot wake a waiter that belongs to another event loop. Starlette's
    TestClient runs every request on its own loop, so one gate shared across loops could leave a
    request waiting forever after the place it waited for came back."""
    database = make_database("postgresql://u:p@127.0.0.1:1/unused", pool=1)  # no block opens a connection
    scope = asynccontextmanager(request_transaction(database))
    holding, leave, admitted = threading.Event(), threading.Event(), threading.Event()

    async def holder() -> None:
        async with scope():
            holding.set()
            await anyio.to_thread.run_sync(leave.wait, HUNG)

    async def other_loop() -> None:
        async with scope():
            admitted.set()

    first = threading.Thread(target=anyio.run, args=(holder,), daemon=True)
    first.start()
    try:
        assert holding.wait(HUNG / 2)
        threading.Thread(target=anyio.run, args=(other_loop,), daemon=True).start()
        assert admitted.wait(HUNG / 2), "a request waited for the place that a request of another loop holds"
    finally:
        leave.set()
        first.join(5)
        database.close()


@pytest.mark.parametrize(
    ("ending", "committed"),
    [("returned", True), ("released", True), ("domain-error", True), ("error", False), ("cancelled", False)],
)
def test_every_way_a_request_ends_gives_its_place_back(db: str, ending: str, committed: bool) -> None:
    database = make_database(db)
    scope = asynccontextmanager(request_transaction(database))

    async def request(user: str) -> None:
        with anyio.CancelScope() as client:
            async with scope():
                await anyio.to_thread.run_sync(insert, database, user)
                if ending == "released":
                    await anyio.to_thread.run_sync(database.release_request_transaction)
                elif ending == "domain-error":
                    raise ForbiddenError()
                elif ending == "error":
                    raise LookupError("a bug")
                elif ending == "cancelled":
                    client.cancel()  # the client disconnects, after the write
                    await anyio.sleep_forever()

    async def main() -> int:
        with anyio.fail_after(HUNG):  # a place that was never given back blocks the next request
            for i in range(POOL + 1):  # more requests than places, one after another
                with suppress(ForbiddenError, LookupError):
                    await request(f"user_{ending}_{i}")
        return await peak_inside(scope, POOL + 1)

    try:
        assert anyio.run(main) == POOL  # every place came back, and none twice
        assert users(db, f"user_{ending}_") == (POOL + 1 if committed else 0)
    finally:
        database.close()


def test_release_gives_the_place_back_before_the_request_ends(db: str) -> None:
    """With one place, a second request is admitted while the first is still running after
    ``release()``, as during a slow external call. Giving the place back only when the request
    ends would pass the test above, but not this one."""
    database = make_database(db, pool=1)
    scope = asynccontextmanager(request_transaction(database))

    async def main() -> bool:
        released, finish = anyio.Event(), anyio.Event()
        admitted = False

        async def first() -> None:
            async with scope():
                await anyio.to_thread.run_sync(insert, database, "user_first")
                await anyio.to_thread.run_sync(database.release_request_transaction)
                released.set()
                await finish.wait()

        async def second() -> None:
            nonlocal admitted
            await released.wait()
            try:
                # Admitted at once, or not before the first request ends, which waits for this one.
                with anyio.move_on_after(10):
                    async with scope():
                        admitted = True
            finally:
                finish.set()

        async with anyio.create_task_group() as tg:
            tg.start_soon(first)
            tg.start_soon(second)
        return admitted

    try:
        assert anyio.run(main), "the second request was not admitted while the first ran on after release()"
        assert users(db, "user_first") == 1
    finally:
        database.close()


def test_a_released_request_takes_a_place_again_before_its_next_block(db: str, gates: list[anyio.Semaphore]) -> None:
    """With one place: after the first request's ``release()``, a second request is admitted, and the first's next
    block waits until the second has left. It then writes in a new request transaction, which commits when the
    request ends (ARCH-14). Running that block beside the second request, as an unscoped transaction, would hold a
    second request connection where the admission gate allows one."""
    database = make_database(db, pool=1)
    scope = asynccontextmanager(request_transaction(database))
    order: list[str] = []

    async def main() -> int:
        released, second_inside = anyio.Event(), anyio.Event()

        async def first() -> None:
            async with scope():
                await anyio.to_thread.run_sync(insert, database, "user_first_1")
                await anyio.to_thread.run_sync(database.release_request_transaction)
                released.set()
                await second_inside.wait()
                await anyio.to_thread.run_sync(insert, database, "user_first_2")  # waits for the second to leave
                order.append("first wrote again")
                assert users(db, "user_first_") == 1  # the new transaction is open, not committed

        async def second() -> None:
            await released.wait()
            async with scope():
                second_inside.set()
                # Until the first request waits for the place; one that does not wait for it has written by then.
                await until(lambda: gates[0].statistics().tasks_waiting or order)
                order.append("second leaves")

        with anyio.fail_after(HUNG):
            async with anyio.create_task_group() as tg:
                tg.start_soon(first)
                tg.start_soon(second)
        return await peak_inside(scope, 2)

    try:
        assert anyio.run(main) == 1  # every place came back, and none twice
        assert order == ["second leaves", "first wrote again"]
        assert users(db, "user_first_") == 2
    finally:
        database.close()


def test_a_released_request_waits_for_a_place_again_no_longer_than_the_connect_timeout(
    db: str, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The wait for a place again is bounded like the first one: past the connect timeout the block fails with 503,
    having opened nothing. What the request wrote before ``release()`` stays committed."""
    connect_timeout = 0.5  # of the waits that are measured: a connection that is slow to open has CONNECT
    database = make_database(db, pool=1)
    scope = asynccontextmanager(request_transaction(database))
    waited: list[float] = []

    async def wait_in_vain() -> None:
        started = time.monotonic()
        with pytest.raises(DependencyUnavailableError):
            await anyio.to_thread.run_sync(insert, database, "user_first_2")
        waited.append(time.monotonic() - started)

    async def main() -> int:
        released, second_inside, first_done = anyio.Event(), anyio.Event(), anyio.Event()

        async def first() -> None:
            async with scope():
                await anyio.to_thread.run_sync(insert, database, "user_first_1")
                await anyio.to_thread.run_sync(database.release_request_transaction)
                released.set()
                await second_inside.wait()
                with monkeypatch.context() as patch:
                    patch.setattr(database, "_connect_timeout", connect_timeout)
                    # A failed wait opens nothing and the next block waits anew, so the fastest of a few is measured: a
                    # longer wait would be in each of them (tests.promptness).
                    await fastest_async(wait_in_vain, limit=connect_timeout + 1)
            first_done.set()

        async def second() -> None:
            await released.wait()
            async with scope():
                second_inside.set()
                await first_done.wait()  # holds the only place for longer than the first may wait

        with anyio.fail_after(HUNG):
            async with anyio.create_task_group() as tg:
                tg.start_soon(first)
                tg.start_soon(second)
        return await peak_inside(scope, 2)

    try:
        with caplog.at_level(logging.WARNING):
            assert anyio.run(main) == 1  # every place came back, and none twice
        assert min(waited) >= connect_timeout, f"gave up after {min(waited):.2f} s"
        assert min(waited) < connect_timeout + 1, f"each wait lasted {min(waited):.2f} s or more"
        assert users(db, "user_first_") == 1
        assert [r.getMessage() for r in caplog.records].count("database_admission_timeout") == len(waited)
    finally:
        database.close()


def test_a_request_cancelled_while_it_waits_for_a_place_again_leaks_none(db: str, gates: list[anyio.Semaphore]) -> None:
    """The client disconnects while its request waits to be admitted again: the wait ends with the request, not with
    the connect timeout, the request writes nothing more, and every place comes back once, none lost and none given
    twice."""
    database = make_database(db, pool=1)
    scope = asynccontextmanager(request_transaction(database))
    outcome: list[str] = []  # what the second block did: a wait that ends with its request does neither

    async def main() -> int:
        released, second_inside, first_gone = anyio.Event(), anyio.Event(), anyio.Event()

        async def disconnect(client: anyio.CancelScope) -> None:
            await until(lambda: gates[0].statistics().tasks_waiting)  # the request waits for its place again
            client.cancel()

        async def first() -> None:
            try:
                with anyio.CancelScope() as client:
                    async with scope():
                        await anyio.to_thread.run_sync(insert, database, "user_first_1")
                        await anyio.to_thread.run_sync(database.release_request_transaction)
                        released.set()
                        await second_inside.wait()
                        tg.start_soon(disconnect, client)
                        try:
                            await anyio.to_thread.run_sync(insert, database, "user_first_2")  # waits for a place
                            outcome.append("wrote")
                        except DependencyUnavailableError:
                            outcome.append("503")  # the wait went on, to the connect timeout
            finally:
                first_gone.set()

        async def second() -> None:
            await released.wait()
            async with scope():
                second_inside.set()
                await first_gone.wait()  # holds the only place until the first request is gone

        with anyio.fail_after(HUNG):
            async with anyio.create_task_group() as tg:
                tg.start_soon(first)
                tg.start_soon(second)
        return await peak_inside(scope, 2)

    try:
        assert anyio.run(main) == 1  # every place came back, and none twice
        assert outcome == [], "the wait for a place did not end with the request"
        assert users(db, "user_first_") == 1
    finally:
        database.close()


@pytest.mark.parametrize("free", [True, False], ids=["a place is free", "no place is free"])
def test_a_block_on_the_event_loops_own_thread_takes_a_place_again_without_waiting(
    db: str, free: bool, caplog: pytest.LogCaptureFixture
) -> None:
    """The event loop's own thread cannot wait for the loop: after ``release()`` there, the next block takes a free
    place at once, or fails with 503 at once, logged as the other admission timeouts are. The loop runs on a watched
    thread, so a block that waited for its own loop would fail the test instead of stalling the session."""
    database = make_database(db, pool=1)
    scope = asynccontextmanager(request_transaction(database))
    outcome: list[str] = []

    async def main() -> int:
        released, second_inside, first_done = anyio.Event(), anyio.Event(), anyio.Event()

        async def first() -> None:
            async with scope():
                insert(database, "user_loop_1")  # blocking calls on the loop's thread, as a careless route would
                database.release_request_transaction()
                released.set()
                if not free:
                    await second_inside.wait()
                try:
                    insert(database, "user_loop_2")
                    outcome.append("wrote")
                except DependencyUnavailableError:
                    outcome.append("503")
            first_done.set()

        async def second() -> None:
            await released.wait()
            if free:
                return
            async with scope():
                second_inside.set()
                await first_done.wait()

        with anyio.fail_after(HUNG):
            async with anyio.create_task_group() as tg:
                tg.start_soon(first)
                tg.start_soon(second)
        return await peak_inside(scope, 2)

    try:
        with caplog.at_level(logging.WARNING):
            assert run_watched(main) == 1  # every place came back, and none twice
        assert outcome == (["wrote"] if free else ["503"])
        assert users(db, "user_loop_") == (2 if free else 1)
        assert [r.getMessage() for r in caplog.records].count("database_admission_timeout") == (0 if free else 1)
    finally:
        database.close()


def test_a_release_on_a_thread_that_cannot_reach_the_loop_keeps_the_place(db: str) -> None:
    """``release()`` still commits on such a thread, but cannot give the place back, so the request keeps it: its next
    block takes no second place, and the end of the request gives the one back."""
    database = make_database(db, pool=2)
    scope = asynccontextmanager(request_transaction(database))

    async def main() -> int:
        async with scope():
            await anyio.to_thread.run_sync(insert, database, "user_kept_1")
            await anyio.to_thread.run_sync(release_on_a_plain_thread, database)
            assert users(db, "user_kept_1") == 1  # the release committed it
            await anyio.to_thread.run_sync(insert, database, "user_kept_2")
        return await peak_inside(scope, POOL + 1)

    try:
        assert anyio.run(main) == POOL  # every place came back, none twice and none lost
        assert users(db, "user_kept_") == 2
    finally:
        database.close()


def test_a_block_after_release_on_a_thread_that_cannot_reach_the_loop_fails_and_leaks_nothing(db: str) -> None:
    """After ``release()`` the next block must take a place again, which only the event loop's thread and AnyIO worker
    threads can do. On a thread the route started, carrying the request's context, it fails before it opens anything:
    nothing more is written, and every place comes back once."""
    database = make_database(db, pool=2)
    scope = asynccontextmanager(request_transaction(database))
    errors: list[BaseException] = []

    def insert_on_a_plain_thread(user: str) -> None:
        carried = contextvars.copy_context()

        def run() -> None:
            try:
                carried.run(insert, database, user)
            except BaseException as exc:  # noqa: BLE001 - reported to the test
                errors.append(exc)

        thread = threading.Thread(target=run)
        thread.start()
        thread.join(HUNG)

    async def main() -> int:
        async with scope():
            await anyio.to_thread.run_sync(insert, database, "user_plain_1")
            await anyio.to_thread.run_sync(database.release_request_transaction)
            await anyio.to_thread.run_sync(insert_on_a_plain_thread, "user_plain_2")
        return await peak_inside(scope, POOL + 1)

    try:
        assert anyio.run(main) == POOL  # every place came back, and none twice
        assert len(errors) == 1
        assert isinstance(errors[0], RuntimeError)
        assert "AnyIO worker thread" in str(errors[0])
        assert users(db, "user_plain_") == 1
    finally:
        database.close()


@pytest.mark.parametrize("path", ["on the event loop's thread", "after a release that kept the place"])
def test_a_block_that_need_not_wait_for_a_place_holds_no_waiters_place(db: str, path: str) -> None:
    """Only a thread that waits for a place counts as a connection waiter. With every waiter place taken (a worker call
    waits for the only worker connection), a block after ``release()`` that takes its place back at once still runs:
    on the event loop's own thread, with a place free, or after a release that could not give the place back."""
    database = make_database(db, pool=1, threads=2)
    assert database.waiters_limit == 1
    scope = asynccontextmanager(request_transaction(database))
    workers = database._pool(WORKER_ROLE)
    held = workers.getconn()
    refused: list[str] = []
    waiter = threading.Thread(target=unscoped_call, args=(database, WORKER_ROLE, refused))

    def take_every_waiter_place() -> None:
        waiter.start()
        wait_until(lambda: waiting(database, WORKER_ROLE) == 1, "the worker call did not wait for a connection")

    async def main() -> int:
        async with scope():
            if path == "on the event loop's thread":
                insert(database, "user_nowait_1")
                database.release_request_transaction()  # gives the place back: it is free now
                take_every_waiter_place()
                insert(database, "user_nowait_2")
            else:
                await anyio.to_thread.run_sync(insert, database, "user_nowait_1")
                await anyio.to_thread.run_sync(release_on_a_plain_thread, database)  # the request keeps its place
                await anyio.to_thread.run_sync(take_every_waiter_place)
                await anyio.to_thread.run_sync(insert, database, "user_nowait_2")
        workers.putconn(held)
        await anyio.to_thread.run_sync(waiter.join, HUNG)
        return await peak_inside(scope, 2)

    try:
        assert run_watched(main) == 1  # every place came back, and none twice
        assert users(db, "user_nowait_") == 2
        assert refused == []
    finally:
        if waiter.is_alive():
            workers.putconn(held)
            waiter.join(10)
        database.close()


@pytest.mark.parametrize("released", [True, False], ids=["released", "never released"])
def test_a_block_that_still_sees_an_ended_request_runs_on_its_own(db: str, released: bool) -> None:
    """A task or thread started in a request carries its context, request scope included. A block it runs once the
    request has ended is no part of the request: it commits on its own, takes no admission place, and leaves no
    transaction open. Joining the ended scope would take a place that nobody gives back (after a release), or open a
    transaction that nobody ends, holding a connection."""
    database = make_database(db, pool=1)
    scope = asynccontextmanager(request_transaction(database))
    seen: list[RequestScope | None] = []

    async def main() -> int:
        async with scope():
            await anyio.to_thread.run_sync(insert, database, "user_in")
            if released:
                await anyio.to_thread.run_sync(database.release_request_transaction)
            carried = contextvars.copy_context()  # what a task or thread started here carries
            seen.append(carried.run(database._scope.get))
        await anyio.to_thread.run_sync(carried.run, insert, database, "user_late")
        assert users(db, "user_late") == 1  # committed on its own
        async with scope():  # the next request finds the place and the only connection free
            await anyio.to_thread.run_sync(insert, database, "user_next")
        return await peak_inside(scope, 2)

    try:
        assert anyio.run(main) == 1  # every place came back, and none twice
        assert users(db, "user_") == 3
    finally:
        for ended in seen:  # a failing test must not leave a transaction open: the cleanup would wait for it for good
            if ended is not None and ended.is_open:
                with suppress(DependencyUnavailableError):
                    ended.rollback(RuntimeError("the test ended"))
        database.close()


def test_a_request_cancelled_while_committing_still_commits(db: str) -> None:
    """The commit is shielded: a client that disconnects cannot leave the transaction open or undone."""
    database = make_database(db)
    scope = asynccontextmanager(request_transaction(database))
    committing, disconnected = threading.Event(), threading.Event()
    commit = RequestScope.commit

    def slow_commit(self: RequestScope) -> None:
        committing.set()
        disconnected.wait(HUNG)  # the commit is under way until the client has disconnected
        time.sleep(0.3)  # and for a while after: a request that did not wait for it is over by then
        commit(self)

    async def request() -> None:
        async with scope():
            await anyio.to_thread.run_sync(insert, database, "user_cancelled")

    async def main() -> int:
        with mock.patch.object(RequestScope, "commit", slow_commit):
            async with anyio.create_task_group() as tg:
                tg.start_soon(request)
                assert await anyio.to_thread.run_sync(committing.wait, HUNG / 2), "the commit never started"
                tg.cancel_scope.cancel()
                disconnected.set()
        return await peak_inside(scope, POOL + 1)

    try:
        assert anyio.run(main) == POOL
        assert users(db, "user_cancelled") == 1
    finally:
        database.close()


def test_threads_waiting_for_connections_never_starve_a_scoped_request(db: str) -> None:
    """With every request connection held by a scoped request between two hops, a burst of unscoped
    calls must not take every thread: past the waiter bound they fail at once, so the scoped request
    gets a thread for its next hop and finishes, instead of waiting out the connection timeout."""
    threads = 3
    database = make_database(db, pool=1, threads=threads)
    scope = asynccontextmanager(request_transaction(database))
    outcomes: list[str] = []

    async def scoped(between_hops: anyio.Event) -> float:
        started = time.monotonic()
        async with scope():
            await anyio.to_thread.run_sync(insert, database, "user_scoped_1")  # takes the only connection
            between_hops.set()
            await anyio.sleep(0.3)
            await anyio.to_thread.run_sync(insert, database, "user_scoped_2")  # needs a thread again
        return time.monotonic() - started

    async def unscoped(i: int) -> None:
        try:
            await anyio.to_thread.run_sync(insert, database, f"user_unscoped_{i}")
            outcomes.append("ok")
        except DependencyUnavailableError:
            outcomes.append("503")

    async def main() -> float:
        anyio.to_thread.current_default_thread_limiter().total_tokens = threads  # as the app's lifespan does
        elapsed: list[float] = []
        between_hops = anyio.Event()

        async def run_scoped() -> None:
            elapsed.append(await scoped(between_hops))

        async with anyio.create_task_group() as tg:
            tg.start_soon(run_scoped)
            await between_hops.wait()
            for i in range(6):
                tg.start_soon(unscoped, i)
        return elapsed[0]

    try:
        elapsed = anyio.run(main)
        assert elapsed < CONNECT / 2, f"the scoped request took {elapsed:.1f} s"
        assert users(db, "user_scoped_") == 2
        limit = database.role_waiters_limits[API_ROLE]
        assert outcomes.count("ok") == limit  # the waiters got the connection afterwards
        assert outcomes.count("503") == 6 - limit  # the rest failed at once
    finally:
        database.close()


def test_threads_waiting_for_worker_connections_never_starve_a_scoped_request(
    db: str, caplog: pytest.LogCaptureFixture
) -> None:
    """Worker-pool waiters (rate limits, membership refreshes, readiness, webhook and job work) are
    bounded too: with every worker connection busy, a burst of worker calls past the bound fails at
    once, so a scoped request still gets a thread for its next hop."""
    threads, burst = 4, 8
    database = make_database(db, pool=1, workers=2, threads=threads)
    scope = asynccontextmanager(request_transaction(database))
    workers = database._pool(WORKER_ROLE)
    busy = [workers.getconn() for _ in range(workers.max_size)]  # e.g. webhook synchronization
    outcomes: list[str] = []

    def worker_call() -> None:
        with database.transaction(WORKER_ROLE, {}) as conn:
            conn.execute("SELECT 1")

    async def worker() -> None:
        try:
            await anyio.to_thread.run_sync(worker_call)
            outcomes.append("ok")
        except DependencyUnavailableError:
            outcomes.append("503")

    async def main() -> float:
        anyio.to_thread.current_default_thread_limiter().total_tokens = threads  # as the app's lifespan does
        between_hops = anyio.Event()
        elapsed: list[float] = []

        async def scoped() -> None:
            started = time.monotonic()
            async with scope():
                await anyio.to_thread.run_sync(insert, database, "user_scoped_1")
                between_hops.set()
                await anyio.sleep(0.3)
                await anyio.to_thread.run_sync(insert, database, "user_scoped_2")  # needs a thread again
            elapsed.append(time.monotonic() - started)
            for conn in busy:  # the busy worker connections come back
                workers.putconn(conn)

        async with anyio.create_task_group() as tg:
            tg.start_soon(scoped)
            await between_hops.wait()
            for _ in range(burst):
                tg.start_soon(worker)
        return elapsed[0]

    try:
        with caplog.at_level(logging.WARNING):
            elapsed = anyio.run(main)
        assert elapsed < CONNECT / 2, f"the scoped request took {elapsed:.1f} s"
        assert users(db, "user_scoped_") == 2
        limit = database.role_waiters_limits[WORKER_ROLE]
        assert outcomes.count("ok") == limit  # the waiters got a connection afterwards
        assert outcomes.count("503") == burst - limit  # the rest failed at once
        exhausted = [r for r in caplog.records if r.getMessage() == "database_waiters_exhausted"]
        assert {(r.role, r.limit) for r in exhausted} == {(WORKER_ROLE, limit)}
    finally:
        database.close()


@pytest.mark.parametrize(
    ("pool", "burst"),
    [(5, 12), (28, 6)],  # a large request pool leaves 12 places, and keeps 6 of them for itself
)
def test_a_burst_of_short_worker_transactions_is_served_not_refused(db: str, pool: int, burst: int) -> None:
    """Waiters of both pools share one budget: a burst of rate-limit hits larger than the worker pool,
    on a pool that still has to open its connections, waits briefly instead of failing with 503s. The
    places the request pool keeps for itself never take more than half the budget."""
    database = make_database(db, pool=pool)  # one worker connection, opened on first use
    outcomes: list[str] = []

    def worker_call() -> None:
        try:
            with database.transaction(WORKER_ROLE, {}) as conn:
                conn.execute("SELECT pg_sleep(0.05)")
            outcomes.append("ok")
        except DependencyUnavailableError:
            outcomes.append("503")

    async def main() -> None:
        async with anyio.create_task_group() as tg:
            for _ in range(burst):
                tg.start_soon(anyio.to_thread.run_sync, worker_call)

    try:
        anyio.run(main)
        assert outcomes == ["ok"] * burst
    finally:
        database.close()


def wait_until(condition: Callable[[], bool], what: str, seconds: float = HUNG / 2) -> None:
    give_up = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < give_up, what
        time.sleep(0.01)


def waiting(database: Database, role: str) -> int:
    """Threads blocked in the pool, waiting for a connection of ``role``."""
    return database._pool(role).get_stats().get("requests_waiting", 0)


def unscoped_call(database: Database, role: str, refused: list[str]) -> None:
    try:
        with database.transaction(role, {}) as conn:
            conn.execute("SELECT 1")
    except DependencyUnavailableError:
        refused.append(role)


@pytest.mark.parametrize("stalled", [WORKER_ROLE, API_ROLE])
def test_a_stalled_pool_never_refuses_calls_on_the_other(db: str, stalled: str) -> None:
    """Waiters of both pools share one budget, but neither pool can take all of it. While every
    connection of one pool is held (system work across slow provider calls, say) and its
    callers queue, a call on the other, idle pool still finds a waiter place and succeeds."""
    database = make_database(db, pool=2, workers=2, threads=6)
    healthy = API_ROLE if stalled == WORKER_ROLE else WORKER_ROLE
    pool = database._pool(stalled)
    held = [pool.getconn() for _ in range(pool.max_size)]
    refused: list[str] = []
    callers = [
        threading.Thread(target=unscoped_call, args=(database, stalled, refused), daemon=True)
        for _ in range(database.waiters_limit)  # enough to take every place, were nothing reserved
    ]
    try:
        for caller in callers:
            caller.start()
        wait_until(
            lambda: len(refused) + waiting(database, stalled) == len(callers), "callers neither queued nor refused"
        )
        unscoped_call(database, healthy, refused)
        assert healthy not in refused, f"an idle {healthy} pool refused a call while the {stalled} pool stalled"
        assert len(refused) == database.waiters_limit - database.role_waiters_limits[stalled]
    finally:
        for conn in held:
            pool.putconn(conn)
        for caller in callers:
            caller.join(10)
        database.close()


def test_the_waiters_of_both_pools_together_stay_within_one_budget(db: str) -> None:
    """Each pool's own limit leaves room for the other, but together they never exceed the shared
    budget, so scoped holders plus all waiters still fit in the request threads."""
    database = make_database(db, pool=1, threads=5)
    held = {role: database._pool(role).getconn() for role in (API_ROLE, WORKER_ROLE)}
    refused: list[str] = []
    callers: list[threading.Thread] = []

    def start(role: str, count: int) -> None:
        for _ in range(count):
            callers.append(threading.Thread(target=unscoped_call, args=(database, role, refused), daemon=True))
            callers[-1].start()

    try:
        assert database.role_waiters_limits[WORKER_ROLE] + database.role_waiters_limits[API_ROLE] > (
            database.waiters_limit
        )
        start(WORKER_ROLE, database.role_waiters_limits[WORKER_ROLE])
        wait_until(
            lambda: waiting(database, WORKER_ROLE) == database.role_waiters_limits[WORKER_ROLE],
            "the worker calls did not all queue",
        )
        start(API_ROLE, database.role_waiters_limits[API_ROLE])
        wait_until(
            lambda: len(refused) + waiting(database, API_ROLE) == database.role_waiters_limits[API_ROLE],
            "the request-pool calls neither queued nor refused",
        )
        assert waiting(database, WORKER_ROLE) + waiting(database, API_ROLE) == database.waiters_limit
        assert refused == [API_ROLE] * (
            database.role_waiters_limits[WORKER_ROLE] + database.role_waiters_limits[API_ROLE] - database.waiters_limit
        )
    finally:
        for role, conn in held.items():
            database._pool(role).putconn(conn)
        for caller in callers:
            caller.join(10)
        database.close()


def test_waiting_for_admission_is_bounded_by_the_connect_timeout(make_harness: Callable[..., Harness]) -> None:
    """While the database hangs, each admitted request holds its place until the pool timeout. A request
    queued behind them gets its 503 within the connect timeout, instead of waiting for every request
    ahead of it in turn (§16.4). All requests share one event loop, and so one gate, as in production."""
    connect_timeout, requests = 4.0, 12
    # An admitted request fails after one pool timeout; one admitted just before its bound, after two. It takes three
    # when the bound is twice as long, and six when there is none.
    limit = 2.5 * connect_timeout
    statuses: list[int] = []
    with silent_database() as url:
        h = make_harness(database=make_database(url, pool=2, connect_timeout=connect_timeout))
        logins = [h.login(f"user_{i}") for i in range(requests)]

        async def main() -> float:
            transport = httpx.ASGITransport(app=h.client.app)
            async with httpx.AsyncClient(transport=transport, base_url="http://api.test") as client:

                async def call(headers: dict[str, str]) -> None:
                    statuses.append((await client.get("/api/v1/me", headers=headers)).status_code)

                async def burst() -> None:
                    statuses.clear()
                    async with anyio.create_task_group() as tg:
                        for headers in logins:
                            tg.start_soon(call, headers)
                    assert statuses == [503] * requests

                # The burst ends with its slowest request. A wait the code makes is in every burst, a stall is not.
                return await fastest_async(burst, limit=limit)

        slowest = anyio.run(main)
    assert slowest < limit, f"the slowest request took {slowest:.1f} s"


def test_the_app_runs_blocking_work_on_the_thread_count_it_was_sized_for() -> None:
    app = build_fastapi(settings=make_settings(), title="t", routers=[], worker_threads=7)
    with TestClient(app) as client:
        tokens: Any = client.portal.call(lambda: anyio.to_thread.current_default_thread_limiter().total_tokens)
    assert tokens == 7
