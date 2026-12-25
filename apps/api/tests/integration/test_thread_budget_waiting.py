"""Who waits for a database connection, and who is refused at once (``Database``, "The thread budget"; ARCH-07).

The waiter places are what the request threads leave over, so they are for request threads alone. The threads of the
pass after a response and those a module starts for itself take no request thread: they wait, the first for
``PASS_CONNECTION_WAIT_SECONDS`` in all, the others for the connect timeout.
"""

from __future__ import annotations

import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from concurrent.futures import wait as wait_for_futures
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, ClassVar

import pytest
from anyio.from_thread import BlockingPortal, start_blocking_portal

from app.kernel.errors import DependencyUnavailableError
from app.kernel.events import Delivered, DomainEvent
from app.kernel.http.own_threads import OwnThreads
from app.kernel.infrastructure import db as db_module
from app.kernel.infrastructure.db import API_ROLE, REQUEST_THREADS, WORKER_ROLE, Database
from app.kernel.jobs import Job
from tests.conftest import Harness, superuser_query
from tests.outbox_harness import rows, seeded_event
from tests.waiter_places import Crowd, select_one, waiting_for_a_connection
from tests.waiting import wait_until

pytestmark = pytest.mark.db

# For what must happen: a limit that only ends a broken test, so far past any pause of a busy machine.
CEILING_SECONDS = 60
# For what must not take a long wait, which is LONG_WAIT_SECONDS where a test has one: reaching this limit is the fault.
NOT_LONG_SECONDS = 60
LONG_WAIT_SECONDS = 600
CRON_SECRET = "cron-secret-test_only-0123456789abcdef0123"  # test-only value
# A job over HTTP beside a crowd: the crowd's threads, and what waits with them, give up after the connect timeout.
CROWDED = {"cron_secret": CRON_SECRET, "job_min_spacing_seconds": 0, "database_connect_timeout_seconds": 30}

# What a module's own threads and the pass do with tenant data goes through the other pool, with places of its own.
both_roles = pytest.mark.parametrize("role", [API_ROLE, WORKER_ROLE])


@dataclass(frozen=True, slots=True, kw_only=True)
class Noted(DomainEvent):
    event_type: ClassVar[str] = "budget.noted"


def one_waiter_place(url: str, *, connect_timeout: float = 30) -> Database:
    """One connection of each kind, and one waiter place."""
    database = Database(
        url,
        api_pool_size=1,
        worker_pool_size=1,
        connect_timeout=connect_timeout,
        statement_timeout_ms=5000,
        request_threads=2,
    )
    assert database.waiters_limit == 1
    return database


@contextmanager
def portal() -> Iterator[BlockingPortal]:
    with start_blocking_portal() as started:
        yield started


def on_a_thread_of_its_own(loop: BlockingPortal, work: Callable[[], Any]) -> Future[Any]:
    return loop.start_task_soon(OwnThreads(1).run, work)


class Thread(threading.Thread):
    """A thread that keeps what its work returned or raised."""

    def __init__(self, work: Callable[[], Any]) -> None:
        super().__init__(daemon=True)
        self._work = work
        self.outcome: Future[Any] = Future()
        self.start()

    def run(self) -> None:
        try:
            self.outcome.set_result(self._work())
        except BaseException as error:  # noqa: BLE001 - reported to the test
            self.outcome.set_exception(error)


def of_the_pass(database: Database, role: str = WORKER_ROLE) -> int:
    with database.keeping_a_worker_connection_free():
        return select_one(database, role)


@both_roles
def test_a_thread_of_a_modules_own_waits_where_a_request_thread_is_refused(db: str, role: str) -> None:
    database = one_waiter_place(db)
    try:
        with portal() as loop, Crowd(database, role) as crowd:
            with pytest.raises(DependencyUnavailableError):
                select_one(database, role)  # a request thread: no place, so refused at once
            own = on_a_thread_of_its_own(loop, lambda: select_one(database, role))
            with pytest.raises(TimeoutError):
                own.result(0.5)  # it waits
            crowd.disperse()
            assert own.result(CEILING_SECONDS) == 1
        assert crowd.refused == []
    finally:
        database.close()


@both_roles
def test_a_thread_of_the_pass_waits_where_a_request_thread_is_refused(db: str, role: str) -> None:
    database = one_waiter_place(db)
    try:
        with Crowd(database, role) as crowd:
            passing = Thread(lambda: of_the_pass(database, role))
            with pytest.raises(TimeoutError):
                passing.outcome.result(0.5)  # it waits
            crowd.disperse()
            assert passing.outcome.result(CEILING_SECONDS) == 1
    finally:
        database.close()


@both_roles
def test_a_thread_of_the_pass_waits_longer_than_the_connect_timeout(db: str, role: str) -> None:
    database = one_waiter_place(db, connect_timeout=1)
    pool = database._pool(role)
    held = pool.getconn(timeout=CEILING_SECONDS)  # one that is slow to open has longer than the connect timeout
    try:
        passing = Thread(lambda: of_the_pass(database, role))
        with pytest.raises(TimeoutError):
            passing.outcome.result(2)  # twice the connect timeout, and it still waits
        pool.putconn(held)
        held = None
        assert passing.outcome.result(CEILING_SECONDS) == 1
    finally:
        if held is not None:
            pool.putconn(held)
        database.close()


def test_a_transaction_inside_another_waits_no_longer_than_the_connect_timeout(
    db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The thread holds a connection meanwhile, so even a thread of the pass does not wait its long wait for a second
    one."""
    monkeypatch.setattr(db_module, "PASS_CONNECTION_WAIT_SECONDS", LONG_WAIT_SECONDS)
    database = one_waiter_place(db, connect_timeout=1)
    pool = database._pool(API_ROLE)
    held = pool.getconn(timeout=CEILING_SECONDS)

    def inside_a_system_transaction() -> int:
        with database.keeping_a_worker_connection_free(), database.transaction(WORKER_ROLE, {}):
            return select_one(database, API_ROLE)

    try:
        inner = Thread(inside_a_system_transaction)
        # It fails after the connect timeout of 1 s, not after the long wait of the pass.
        assert wait_for_futures([inner.outcome], NOT_LONG_SECONDS).done, (
            "the second connection got the pass's long wait"
        )
        with pytest.raises(DependencyUnavailableError):
            inner.outcome.result()
    finally:
        pool.putconn(held)
        database.close()


def test_a_request_thread_finds_the_waiter_places_free_with_own_threads_and_the_pass_waiting(db: str) -> None:
    """Neither takes a place away: with both in the pool's queue, a request thread still gets the only one, and the
    request thread after it is refused at once."""
    database = one_waiter_place(db)
    pool = database._pool(WORKER_ROLE)
    held = pool.getconn()
    try:
        with portal() as loop:
            own = on_a_thread_of_its_own(loop, lambda: select_one(database))
            passing = Thread(lambda: of_the_pass(database))
            wait_until(
                lambda: waiting_for_a_connection(database) == 2, "they did not both wait", seconds=CEILING_SECONDS
            )
            request = Thread(lambda: select_one(database))
            wait_until(
                lambda: waiting_for_a_connection(database) == 3,
                "the request thread did not get the place",
                seconds=CEILING_SECONDS,
            )
            with pytest.raises(DependencyUnavailableError):
                select_one(database)
            pool.putconn(held)
            held = None
            assert [own.result(CEILING_SECONDS), passing.outcome.result(CEILING_SECONDS)] == [1, 1]
            assert request.outcome.result(CEILING_SECONDS) == 1
    finally:
        if held is not None:
            pool.putconn(held)
        database.close()


def test_readiness_waits_for_a_connection_while_requests_take_every_waiter_place(
    make_harness: Callable[..., Harness],
) -> None:
    """Its check runs on a thread of its own, so it says that the database is busy no sooner than a request with a
    place does."""
    harness = make_harness({"database_connect_timeout_seconds": 30})  # what the crowd and the check wait at most
    with Crowd(harness.container.kernel.database) as crowd:
        answer = Thread(lambda: harness.client.get("/api/v1/ready").status_code)
        with pytest.raises(TimeoutError):
            answer.outcome.result(0.5)
        crowd.disperse()
        assert answer.outcome.result(CEILING_SECONDS) == 200


def test_a_job_over_http_is_not_refused_while_requests_take_every_waiter_place(
    make_harness: Callable[..., Harness],
) -> None:
    """A job runs once at a time, so the budget leaves its thread out: what it writes, and the release of its claim,
    wait for a connection. Refused, a handler that had run would run again and the job would stay claimed."""
    h = make_harness(CROWDED)
    crowd, gathered = Crowd(h.container.kernel.database), threading.Event()

    def while_the_crowd_gathers(event: Delivered[Noted]) -> None:
        crowd.gather()
        gathered.set()

    h.container.kernel.handlers.subscribe(Noted, "test.noted", while_the_crowd_gathers)
    event_id = seeded_event(h, Noted.event_type)

    def drain() -> int:
        headers = {"Authorization": f"Bearer {CRON_SECRET}"}
        return h.client.get("/api/v1/jobs/drain-outbox", headers=headers).status_code

    answer = Thread(drain)
    try:
        assert gathered.wait(CEILING_SECONDS)
        with pytest.raises(TimeoutError):
            answer.outcome.result(0.5)  # it waits
    finally:
        crowd.disperse()
    assert answer.outcome.result(CEILING_SECONDS) == 200
    assert rows(h) == {event_id: ("processed", 1)}
    assert drain() == 200  # the job's claim was released


def test_the_release_of_a_jobs_claim_waits_while_requests_take_every_waiter_place(
    make_harness: Callable[..., Harness],
) -> None:
    """The crowd gathers as the job's last act, so what still needs a connection is the release alone. Refused, the
    job would answer 409 until its lease ran out."""
    h = make_harness(CROWDED)
    crowd, gathered = Crowd(h.container.kernel.database), threading.Event()

    def run() -> dict[str, int]:
        if not gathered.is_set():
            crowd.gather()
            gathered.set()
        return {}

    h.container.kernel.jobs.register(Job("crowded", "A job of the test.", "0 1 * * *", run))

    def call() -> int:
        return h.client.get("/api/v1/jobs/crowded", headers={"Authorization": f"Bearer {CRON_SECRET}"}).status_code

    answer = Thread(call)
    try:
        assert gathered.wait(CEILING_SECONDS)
        with pytest.raises(TimeoutError):
            answer.outcome.result(0.5)  # the release waits
    finally:
        crowd.disperse()
    assert answer.outcome.result(CEILING_SECONDS) == 200
    assert call() == 200  # the claim was released


def test_calls_of_a_job_beside_one_that_waits_for_a_connection_hold_no_request_thread(
    make_harness: Callable[..., Harness],
) -> None:
    """The budget leaves a job's thread out because a job runs once at a time. So a call made while one waits is
    refused before it waits for anything, or whoever holds the secret could take every request thread."""
    h = make_harness(CROWDED)
    database, headers = h.container.kernel.database, {"Authorization": f"Bearer {CRON_SECRET}"}
    pool = database._pool(WORKER_ROLE)
    calls = REQUEST_THREADS + 5

    def drain() -> int:
        return h.client.get("/api/v1/jobs/drain-outbox", headers=headers).status_code

    # A call that waited for a connection would hold its request thread far longer than the test waits for one.
    pool.timeout = LONG_WAIT_SECONDS
    with h.client:  # one event loop for every request, with the request threads of a server
        held = [pool.getconn() for _ in range(pool.max_size)]
        try:
            made = [Thread(drain) for _ in range(calls)]

            def arrived() -> bool:
                waiting = waiting_for_a_connection(database)  # each of these holds a request thread
                return waiting == REQUEST_THREADS or waiting + sum(call.outcome.done() for call in made) == calls

            wait_until(arrived, "the calls did not arrive", seconds=CEILING_SECONDS)
            other = Thread(lambda: h.client.get("/api/v1/jobs/no-such-job", headers=headers).status_code)
            # It needs a request thread, and gets one without waiting for a call that waits for a connection.
            assert wait_for_futures([other.outcome], NOT_LONG_SECONDS).done, "waiting calls took every request thread"
            assert other.outcome.result() == 404
        finally:
            for connection in held:
                pool.putconn(connection)
        assert sorted(call.outcome.result(CEILING_SECONDS) for call in made) == [200] + [409] * (calls - 1)


class Watch:
    """In the place of the database's clock: it moves only when told to, and says who has asked it."""

    def __init__(self) -> None:
        self.now = 1_000.0
        self.asks: Counter[str] = Counter()  # by thread

    def monotonic(self) -> float:
        now = self.now  # read before it is counted: who has been counted has its answer
        self.asks[threading.current_thread().name] += 1
        return now


def test_a_thread_of_the_pass_waits_once_for_its_place_and_its_connection_together(
    db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What it spent waiting for a place is gone when it comes to the pool: it does not wait the connect timeout there,
    nor the whole time once more."""
    watch = Watch()
    monkeypatch.setattr(db_module, "time", watch)
    monkeypatch.setattr(db_module, "PASS_CONNECTION_WAIT_SECONDS", LONG_WAIT_SECONDS)
    database = Database(
        db, api_pool_size=1, worker_pool_size=2, connect_timeout=LONG_WAIT_SECONDS, statement_timeout_ms=5000
    )
    pool = database._pool(WORKER_ROLE)
    holding, release, thief_release = threading.Event(), threading.Event(), threading.Event()

    def hold() -> None:
        with database.keeping_a_worker_connection_free(), database.transaction(WORKER_ROLE, {}):
            holding.set()
            release.wait(2 * NOT_LONG_SECONDS)  # held for as long as the late thread is watched

    def take_what_comes_back() -> None:
        with database.transaction(WORKER_ROLE, {}):
            thief_release.wait(2 * NOT_LONG_SECONDS)

    other = pool.getconn()  # the second connection
    try:
        holder = Thread(hold)  # the only place of the pass, and the first connection
        assert holding.wait(CEILING_SECONDS)
        thief = Thread(take_what_comes_back)
        wait_until(
            lambda: waiting_for_a_connection(database) == 1,
            "nothing waits for the holder's connection",
            seconds=CEILING_SECONDS,
        )
        late = Thread(lambda: of_the_pass(database))  # waits for the place
        # It has read the clock twice: for the end of its wait, and for what it has left when it asks for the place.
        wait_until(lambda: watch.asks[late.name] == 2, "the late thread did not start to wait", seconds=CEILING_SECONDS)
        watch.now += db_module.PASS_CONNECTION_WAIT_SECONDS - 2  # two seconds of its wait are left
        started = time.monotonic()
        release.set()  # it gets the place; the connection goes to the thread ahead of it
        # Not after the connect timeout, and not after the whole time once more: both are the long wait here.
        assert wait_for_futures([late.outcome], NOT_LONG_SECONDS).done, (
            "the pool was waited for longer than what was left"
        )
        with pytest.raises(DependencyUnavailableError):
            late.outcome.result()
        assert time.monotonic() - started >= 1.5
        thief_release.set()
        for done in (holder, thief):
            done.outcome.result(CEILING_SECONDS)
    finally:
        release.set()
        thief_release.set()
        pool.putconn(other)
        database.close()


def test_a_lost_connection_does_not_give_a_thread_of_the_pass_its_wait_anew(
    db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A connection that died while idle is replaced, and the next one is waited for with what is left."""
    watch = Watch()
    monkeypatch.setattr(db_module, "time", watch)
    database = one_waiter_place(db)
    select_one(database)  # one idle connection in the pool
    superuser_query(
        db,
        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename = current_user "
        "AND datname = current_database() AND pid <> pg_backend_pid() AND state = 'idle'",
    )
    pool = database._pool(WORKER_ROLE)
    connection, asked = pool.connection, list[float | None]()

    def noting(timeout: float | None = None) -> Any:
        asked.append(timeout)
        watch.now += 10  # as if this attempt had taken ten seconds
        return connection(timeout)

    monkeypatch.setattr(pool, "connection", noting)
    try:
        assert of_the_pass(database) == 1
        assert asked == [db_module.PASS_CONNECTION_WAIT_SECONDS, db_module.PASS_CONNECTION_WAIT_SECONDS - 10]
    finally:
        database.close()
