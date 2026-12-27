"""Request-scoped transactions (ADR-0003).

Database-only routes run in one ``app_api`` transaction per request. It commits
before the response is sent, rolls back if a database block raises, re-applies
the tenant context whenever it changes, and never absorbs ``app_worker`` work.
"""

from __future__ import annotations

import contextlib
import contextvars
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any
from unittest import mock

import psycopg
import pytest

from app.kernel.errors import ConflictError, DependencyUnavailableError, DomainError
from app.kernel.infrastructure.db import API_ROLE, WORKER_ROLE, Database, RequestScope
from app.kernel.tenancy import Role
from app.modules.identity.domain import ExternalMembership
from tests.conftest import Harness, superuser_query

pytestmark = pytest.mark.db


@contextmanager
def counting_transactions() -> Iterator[dict[str, int]]:
    counter = {"n": 0}
    original = psycopg.Connection.transaction

    def transaction(self: psycopg.Connection[Any], *args: Any, **kwargs: Any) -> Any:
        counter["n"] += 1
        return original(self, *args, **kwargs)

    with mock.patch.object(psycopg.Connection, "transaction", transaction):
        yield counter


def transactions_for(request: Callable[[], Any], expect: int = 200) -> int:
    with counting_transactions() as counter:
        response = request()
    assert response.status_code == expect, response.text
    return counter["n"]


@pytest.fixture
def member(harness: Harness) -> dict[str, str]:
    harness.directory.set("user_a", [ExternalMembership("org_q", Role.ADMIN)])
    headers = harness.login("user_a")
    harness.client.get("/api/v1/orgs/org_q/projects", headers=headers)  # mirror memberships first
    return headers


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/me",
        "/api/v1/projects",
        "/api/v1/orgs/org_q/projects",
        "/api/v1/entitlement",  # pack:stripe
        "/api/v1/orgs/org_q/entitlement",  # pack:stripe
        "/api/v1/billing/status",  # pack:stripe
    ],
)
def test_database_only_routes_use_one_transaction(harness: Harness, member: dict[str, str], path: str) -> None:
    # Identity lookup, membership check, and the data query share one transaction.
    assert transactions_for(lambda: harness.client.get(path, headers=member)) == 1


def test_write_route_uses_one_transaction_and_commits(harness: Harness, member: dict[str, str]) -> None:
    n = transactions_for(
        lambda: harness.client.post("/api/v1/orgs/org_q/projects", json={"name": "scoped"}, headers=member), 201
    )
    # One request transaction, plus the worker transactions of after-response event dispatch.
    rows = superuser_query(harness.database_url, "SELECT count(*) FROM app.projects WHERE name = 'scoped'")
    assert rows[0][0] == 1
    assert n >= 1


def test_commit_failure_is_reported_before_the_response(harness: Harness, member: dict[str, str]) -> None:
    """The commit runs before the response is sent, so a failed commit can never look like success."""

    def failing_commit(self: RequestScope) -> None:
        self._rollback(RuntimeError("simulated commit failure"))
        raise DependencyUnavailableError("The database is temporarily unavailable.")

    with mock.patch.object(RequestScope, "commit", failing_commit):
        r = harness.client.post("/api/v1/projects", json={"name": "never-committed"}, headers=member)
    assert r.status_code == 503
    assert r.json()["code"] == "DEPENDENCY_UNAVAILABLE"
    rows = superuser_query(harness.database_url, "SELECT count(*) FROM app.projects WHERE name = 'never-committed'")
    assert rows[0][0] == 0


def _finish(database: Database, token: Any) -> None:
    commit = database.end_request_scope(token, error=None)
    if commit is not None:
        commit()


def _database(url: str) -> Database:
    return Database(url, api_pool_size=2, worker_pool_size=2, connect_timeout=3, statement_timeout_ms=5000)


def test_block_exception_rolls_back_pending_request_work(db: str) -> None:
    database = _database(db)
    try:
        with scoped(database) as token:
            with database.transaction(API_ROLE, {"app.clerk_user_id": "user_rollback"}) as conn:
                conn.execute("INSERT INTO app.users (clerk_user_id) VALUES ('user_rollback')")
            with (
                pytest.raises(ZeroDivisionError),
                database.transaction(API_ROLE, {"app.clerk_user_id": "user_rollback"}),
            ):
                _ = 1 / 0
            # The caller swallowed the error, but the first block's work is gone:
            # later blocks and a "successful" end of the request both fail loudly.
            with pytest.raises(RuntimeError, match="rolled back"), database.transaction(API_ROLE, {}):
                pass
            with pytest.raises(RuntimeError, match="rolled back"):
                _finish(database, token)
        assert superuser_query(db, "SELECT count(*) FROM app.users WHERE clerk_user_id = 'user_rollback'")[0][0] == 0
    finally:
        database.close()


def test_a_failed_context_switch_rolls_the_request_back(db: str) -> None:
    """Whatever error re-applying the context raises, the request transaction is rolled back, never left open."""
    database = _database(db)
    try:
        with scoped(database) as token:
            with database.transaction(API_ROLE, {"app.clerk_user_id": "user_switch"}) as conn:
                conn.execute("INSERT INTO app.users (clerk_user_id) VALUES ('user_switch')")
            # A value the driver refuses to send: the setup statement fails before reaching the server.
            with (
                pytest.raises(psycopg.DataError),
                database.transaction(API_ROLE, {"app.clerk_user_id": "bad\x00id"}),
            ):
                pass
            with pytest.raises(RuntimeError, match="rolled back"):
                _finish(database, token)
        assert superuser_query(db, "SELECT count(*) FROM app.users WHERE clerk_user_id = 'user_switch'")[0][0] == 0
    finally:
        database.close()


def mirrored(harness: Harness, mirror: str) -> dict[str, str]:
    """Sign in an admin of org_q whose membership mirror is ``mirror``: ``warm`` (read just now), ``cold`` (never
    read) or ``stale`` (read longer ago than the staleness bound). Resolving org_q then reads the memberships from the
    identity provider in the last two, which commits the request's transaction early (``Transactions.release``)."""
    harness.directory.set("user_a", [ExternalMembership("org_q", Role.ADMIN)])
    headers = harness.login("user_a")
    if mirror != "cold":
        assert harness.client.get("/api/v1/orgs/org_q/projects", headers=headers).status_code == 200
    if mirror == "stale":
        harness.clock.advance(seconds=harness.container.settings.membership_max_staleness_seconds + 1)
    harness.directory.calls = 0
    return headers


MIRRORS = pytest.mark.parametrize("mirror", ["warm", "cold", "stale"])


def projects_named(harness: Harness, name: str) -> int:
    rows = superuser_query(harness.database_url, "SELECT count(*) FROM app.projects WHERE name = %s", (name,))
    return int(rows[0][0])


def outbox_events(harness: Harness) -> int:
    return int(superuser_query(harness.database_url, "SELECT count(*) FROM app.outbox")[0][0])


@MIRRORS
def test_an_unexpected_error_after_a_write_rolls_the_request_back(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, mirror: str
) -> None:
    """A bug after the write is a 500, so neither the write nor its outbox event may commit:
    a client retrying the 500 would otherwise create the project twice. That holds too when the
    membership was read from the identity provider first (ARCH-14)."""
    headers = mirrored(harness, mirror)
    projects = harness.container.projects.service
    create = projects.create

    def create_then_fail(*args: Any, **kwargs: Any) -> Any:
        create(*args, **kwargs)
        raise RuntimeError("a bug after the write")

    monkeypatch.setattr(projects, "create", create_then_fail)
    r = harness.client.post("/api/v1/orgs/org_q/projects", json={"name": "half-done"}, headers=headers)
    assert r.status_code == 500
    assert harness.directory.calls == (0 if mirror == "warm" else 1)
    assert projects_named(harness, "half-done") == 0
    assert outbox_events(harness) == 0


@MIRRORS
def test_a_write_after_a_membership_read_commits_with_the_request(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, mirror: str
) -> None:
    """However the membership was resolved, the route's write joins the request's transaction: no other session
    sees it while the request runs, and it commits with its outbox event before the response."""
    headers = mirrored(harness, mirror)
    projects = harness.container.projects.service
    create = projects.create
    seen: list[tuple[int, int]] = []

    def create_and_look(*args: Any, **kwargs: Any) -> Any:
        created = create(*args, **kwargs)
        seen.append((projects_named(harness, "in-the-request"), outbox_events(harness)))  # from another session
        return created

    monkeypatch.setattr(projects, "create", create_and_look)
    r = harness.client.post("/api/v1/orgs/org_q/projects", json={"name": "in-the-request"}, headers=headers)
    assert r.status_code == 201
    assert harness.directory.calls == (0 if mirror == "warm" else 1)
    assert seen == [(0, 0)]
    assert (projects_named(harness, "in-the-request"), outbox_events(harness)) == (1, 1)


def test_a_domain_error_after_a_write_still_commits(db: str) -> None:
    """A domain error is an expected outcome: writes made for it, such as a denial's audit entry (NT-07), persist."""
    from app.kernel.errors import ForbiddenError

    database = _database(db)
    try:
        with scoped(database) as token:
            with database.transaction(API_ROLE, {"app.clerk_user_id": "user_denied"}) as conn:
                conn.execute("INSERT INTO app.users (clerk_user_id) VALUES ('user_denied')")
            finish = database.end_request_scope(token, error=ForbiddenError())
            assert finish is not None
            finish()
        assert superuser_query(db, "SELECT count(*) FROM app.users WHERE clerk_user_id = 'user_denied'")[0][0] == 1
    finally:
        database.close()


class _ArchivedError(ConflictError):
    code = "ARCHIVED"


class _GoneError(DomainError):
    code = "GONE"
    status = 410


class _UpstreamDownError(DomainError):
    code = "UPSTREAM_DOWN"
    status = 503


@pytest.mark.contract_exempt  # the project routes cannot raise these; the test is about the platform around them
@pytest.mark.parametrize(
    ("error", "status", "kept"),
    [
        pytest.param(_ArchivedError(), 409, True, id="a module error in a kernel category"),
        pytest.param(_GoneError(), 410, True, id="a module error with a status of its own"),
        pytest.param(_UpstreamDownError(), 503, True, id="a 503 the service chose"),
        pytest.param(DomainError(), 500, False, id="a bare DomainError, which is a 500"),
    ],
)
def test_a_module_error_keeps_the_requests_writes_unless_it_is_a_500(
    harness: Harness,
    member: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    error: DomainError,
    status: int,
    kept: bool,
) -> None:
    """The error's declared status decides: a 4xx or 503 is an expected outcome that keeps the writes
    made for it, a 500 never comes with committed writes or outbox events."""
    projects = harness.container.projects.service
    create = projects.create

    def create_then_raise(*args: Any, **kwargs: Any) -> Any:
        create(*args, **kwargs)
        raise error

    monkeypatch.setattr(projects, "create", create_then_raise)
    r = harness.client.post("/api/v1/orgs/org_q/projects", json={"name": "half-done"}, headers=member)
    assert r.status_code == status
    rows = superuser_query(harness.database_url, "SELECT count(*) FROM app.projects WHERE name = 'half-done'")
    assert rows[0][0] == (1 if kept else 0)
    assert superuser_query(harness.database_url, "SELECT count(*) FROM app.outbox")[0][0] == (1 if kept else 0)


def test_worker_blocks_never_join_and_commit_independently(db: str) -> None:
    database = _database(db)
    try:
        with scoped(database) as token:
            with database.transaction(API_ROLE, {"app.clerk_user_id": "user_scope"}) as conn:
                conn.execute("INSERT INTO app.users (clerk_user_id) VALUES ('user_scope')")
            with database.transaction(WORKER_ROLE, {}) as conn:
                assert conn.execute("SELECT current_user").fetchone() == ("app_worker",)
                conn.execute("INSERT INTO app.users (clerk_user_id) VALUES ('user_worker')")
            # The worker row is committed while the request transaction is still open.
            assert superuser_query(db, "SELECT count(*) FROM app.users WHERE clerk_user_id = 'user_worker'")[0][0] == 1
            assert superuser_query(db, "SELECT count(*) FROM app.users WHERE clerk_user_id = 'user_scope'")[0][0] == 0
            _finish(database, token)
        assert superuser_query(db, "SELECT count(*) FROM app.users WHERE clerk_user_id = 'user_scope'")[0][0] == 1
    finally:
        database.close()


def test_context_is_fully_reapplied_between_blocks(db: str) -> None:
    """No context value from an earlier block can leak into a later one."""
    database = _database(db)
    org_context = {"app.clerk_user_id": "u", "app.user_id": "00000000-0000-4000-8000-0000000000a1", "app.org_id": "x"}
    try:
        token = database.begin_request_scope()
        with database.transaction(API_ROLE, org_context) as conn:
            assert conn.execute("SELECT current_setting('app.org_id')").fetchone() == ("x",)
        with database.transaction(API_ROLE, {"app.clerk_user_id": "u"}) as conn:
            row = conn.execute(
                "SELECT current_setting('app.user_id'), current_setting('app.org_id'), current_user"
            ).fetchone()
            assert row == ("", "", "app_api")
        _finish(database, token)
    finally:
        database.close()


def test_release_commits_early_and_reopens(db: str) -> None:
    database = _database(db)
    try:
        with scoped(database) as token:
            with database.transaction(API_ROLE, {"app.clerk_user_id": "user_release"}) as conn:
                conn.execute("INSERT INTO app.users (clerk_user_id) VALUES ('user_release')")
            assert database.in_request_transaction()
            database.release_request_transaction()
            assert not database.in_request_transaction()
            assert superuser_query(db, "SELECT count(*) FROM app.users WHERE clerk_user_id = 'user_release'")[0][0] == 1
            with database.transaction(API_ROLE, {"app.clerk_user_id": "user_release"}) as conn:
                assert conn.execute("SELECT count(*) FROM app.users").fetchone() == (1,)
            _finish(database, token)
    finally:
        database.close()


def insert(database: Database, user: str) -> None:
    with database.transaction(API_ROLE, {"app.clerk_user_id": user}) as conn:
        conn.execute("INSERT INTO app.users (clerk_user_id) VALUES (%s)", (user,))


def committed(url: str, *users: str) -> list[str]:
    """Which of ``users`` another session sees."""
    rows = superuser_query(url, "SELECT clerk_user_id FROM app.users WHERE clerk_user_id = ANY(%s)", (list(users),))
    return sorted(row[0] for row in rows)


@contextmanager
def scoped(
    database: Database,
    on_release: Callable[[], None] | None = None,
    on_reopen: Callable[[], Callable[[], None] | None] | None = None,
) -> Iterator[contextvars.Token[RequestScope | None]]:
    """A request scope that a failing test cannot leave open: its transaction would keep its row locks, and the
    cleanup after the test would have to end it. A test that passes must have ended the scope itself: one still open
    at the end of the block is rolled back and fails the test, so the guard cannot hide a scope the code left open."""
    token = database.begin_request_scope(on_release=on_release, on_reopen=on_reopen)
    scope = database._scope.get()

    def roll_back() -> None:
        if scope is not None and scope.is_open:
            with contextlib.suppress(DependencyUnavailableError):
                scope.rollback(RuntimeError("the test ended inside the request"))

    try:
        yield token
    except BaseException:
        roll_back()
        raise
    left_open = scope is not None and scope.is_open
    roll_back()
    assert not left_open, "the request scope still had an open transaction at the end of the test's block"


def test_after_release_the_next_block_opens_a_new_request_transaction(db: str) -> None:
    """``release()`` commits what the request wrote so far and gives its admission place back (``on_release``). The
    next block takes a place again (``on_reopen``) and opens a new transaction in the scope: the blocks after it
    join that transaction, nobody sees their writes before the request ends, and the end commits them."""
    database = _database(db)
    calls: list[str] = []
    try:
        with scoped(
            database, on_release=lambda: calls.append("give back"), on_reopen=lambda: calls.append("take again")
        ) as token:
            insert(database, "user_before")
            database.release_request_transaction()
            assert calls == ["give back"]
            assert not database.in_request_transaction()
            assert committed(db, "user_before") == ["user_before"]
            insert(database, "user_after_1")
            assert calls == ["give back", "take again"]
            assert database.in_request_transaction()
            insert(database, "user_after_2")  # joins the new transaction: no second place is taken
            assert calls == ["give back", "take again"]
            assert committed(db, "user_after_1", "user_after_2") == []
            _finish(database, token)
        assert committed(db, "user_after_1", "user_after_2") == ["user_after_1", "user_after_2"]
    finally:
        database.close()


@pytest.mark.parametrize(
    ("error", "kept"),
    [
        pytest.param(None, True, id="completed"),
        pytest.param(ConflictError(), True, id="a domain error"),
        pytest.param(_UpstreamDownError(), True, id="a 503 the service chose"),
        pytest.param(RuntimeError("a bug"), False, id="an unexpected error"),
        pytest.param(DomainError(), False, id="a bare DomainError, which is a 500"),
    ],
)
def test_the_request_outcome_decides_what_it_wrote_after_a_release(
    db: str, error: BaseException | None, kept: bool
) -> None:
    """What the request wrote before ``release()`` is committed by it. What it wrote after commits or rolls back with
    the request, by the rule of a request that never released (ARCH-14)."""
    database = _database(db)
    try:
        with scoped(database) as token:
            insert(database, "user_before")
            database.release_request_transaction()
            insert(database, "user_after")
            finish = database.end_request_scope(token, error=error)
            assert finish is not None
            finish()
        assert committed(db, "user_before", "user_after") == (
            ["user_after", "user_before"] if kept else ["user_before"]
        )
    finally:
        database.close()


def test_a_block_that_raises_after_a_release_rolls_the_new_transaction_back(db: str) -> None:
    """As in the first transaction: the earlier blocks' work since the release is gone, so later blocks and a
    "successful" end of the request fail loudly. The work the release committed stays."""
    database = _database(db)
    try:
        with scoped(database) as token:
            insert(database, "user_before")
            database.release_request_transaction()
            insert(database, "user_after")
            with (
                pytest.raises(ZeroDivisionError),
                database.transaction(API_ROLE, {"app.clerk_user_id": "user_after"}),
            ):
                _ = 1 / 0
            with pytest.raises(RuntimeError, match="rolled back"), database.transaction(API_ROLE, {}):
                pass
            with pytest.raises(RuntimeError, match="rolled back"):
                _finish(database, token)
        assert committed(db, "user_before", "user_after") == ["user_before"]
    finally:
        database.close()


def test_each_release_commits_what_came_before_it_and_the_next_block_reopens(db: str) -> None:
    """A request may release more than once (two membership reads, for two organizations): each release commits the
    work before it and gives the place back, and each next block takes one again."""
    database = _database(db)
    calls: list[str] = []
    try:
        with scoped(
            database, on_release=lambda: calls.append("give back"), on_reopen=lambda: calls.append("take again")
        ) as token:
            insert(database, "user_1")
            database.release_request_transaction()
            insert(database, "user_2")
            database.release_request_transaction()
            insert(database, "user_3")
            finish = database.end_request_scope(token, error=RuntimeError("a bug"))
            assert finish is not None
            finish()
        assert calls == ["give back", "take again"] * 2
        assert committed(db, "user_1", "user_2", "user_3") == ["user_1", "user_2"]
    finally:
        database.close()


@pytest.mark.parametrize("refused_by", ["on_reopen", "the wait"])
def test_a_reopen_that_finds_no_place_opens_nothing_and_the_next_block_tries_again(db: str, refused_by: str) -> None:
    """No admission place came free in time: the block fails with 503 before it opens anything, so nothing is lost
    or left open, and the request's next block waits for a place again. ``on_reopen`` refuses at once (on the event
    loop's thread), or the wait it returns refuses after waiting (on a worker thread)."""
    database = _database(db)
    attempts: list[int] = []

    def attempt() -> None:
        attempts.append(len(attempts) + 1)
        if len(attempts) == 1:
            raise DependencyUnavailableError("The database is temporarily unavailable.")

    def take_again() -> Callable[[], None] | None:
        if refused_by == "on_reopen":
            attempt()
            return None
        return attempt

    try:
        with scoped(database, on_reopen=take_again) as token:
            insert(database, "user_before")
            database.release_request_transaction()
            with pytest.raises(DependencyUnavailableError):
                insert(database, "user_refused")
            assert not database.in_request_transaction()
            insert(database, "user_after")
            assert attempts == [1, 2]
            _finish(database, token)
        assert committed(db, "user_before", "user_refused", "user_after") == ["user_after", "user_before"]
    finally:
        database.close()


def test_a_thread_waiting_to_reopen_counts_as_a_connection_waiter(db: str) -> None:
    """It holds a request thread while it waits for its place, so it holds a connection waiter's place meanwhile
    (``Database``): another caller then finds one fewer, and past the budget the block fails at once, without
    waiting for a place."""
    database = Database(
        db, api_pool_size=2, worker_pool_size=2, connect_timeout=30, statement_timeout_ms=5000, request_threads=3
    )
    assert database.waiters_limit == 1
    # A refusal that is not "at once" takes the connect timeout: 30 s, far past any pause of a busy machine.
    refused: list[str] = []

    def unscoped_call() -> None:  # a thread of its own: no request scope
        try:
            with database.transaction(API_ROLE, {}) as conn:
                conn.execute("SELECT 1")
        except DependencyUnavailableError:
            refused.append("503")

    def wait_for_a_place() -> None:  # while this thread "waits" for its place, another caller is refused at once
        other = threading.Thread(target=unscoped_call)
        other.start()
        other.join(60)

    try:
        with scoped(database, on_reopen=lambda: wait_for_a_place) as token:
            insert(database, "user_before")
            database.release_request_transaction()
            insert(database, "user_after")
            assert refused == ["503"]
            _finish(database, token)
        unscoped_call()  # the place came back
        assert refused == ["503"]

        pool = database._pool(API_ROLE)
        held = [pool.getconn() for _ in range(pool.max_size)]
        waiter = threading.Thread(target=unscoped_call)  # takes the only waiter place, and waits for a connection
        calls: list[str] = []

        def take_back() -> Callable[[], None]:  # no place to take back at once: the block has to wait for one
            calls.append("take back")
            return lambda: calls.append("waited")

        try:
            waiter.start()
            deadline = time.monotonic() + 60
            while pool.get_stats().get("requests_waiting", 0) < 1:
                assert time.monotonic() < deadline, "the unscoped call never waited for a connection"
                time.sleep(0.01)
            with scoped(database, on_reopen=take_back) as token:
                database.release_request_transaction()
                started = time.monotonic()
                with pytest.raises(DependencyUnavailableError):
                    insert(database, "user_past_the_budget")
                assert time.monotonic() - started < 15  # at once, not after the connect timeout
                assert calls == ["take back"]  # it never waited for a place
                _finish(database, token)
        finally:
            for conn in held:
                pool.putconn(conn)
            waiter.join(60)
        assert committed(db, "user_past_the_budget") == []
    finally:
        database.close()


def test_a_thread_waiting_to_reopen_is_a_request_pool_waiter(db: str) -> None:
    """The wait is charged to the ``app_api`` waiters: while it lasts, an unscoped ``app_api`` call finds no place of
    its pool left and fails at once, and an ``app_worker`` call still finds the places kept for the worker pool.
    Charged to the worker pool instead, the wait would refuse the worker call (a membership mirror write, a rate
    limit) and leave the request pool's callers unbounded by it."""
    database = Database(
        db, api_pool_size=2, worker_pool_size=2, connect_timeout=3, statement_timeout_ms=5000, request_threads=4
    )
    assert database.waiters_limit == 2
    assert database.role_waiters_limits == {API_ROLE: 1, WORKER_ROLE: 1}
    outcomes: dict[str, str] = {}

    def call(role: str) -> None:  # a thread of its own: no request scope
        try:
            with database.transaction(role, {}) as conn:
                conn.execute("SELECT 1")
            outcomes[role] = "ok"
        except DependencyUnavailableError:
            outcomes[role] = "503"

    def wait_for_a_place() -> None:  # while this thread waits, one call on each pool
        for role in (API_ROLE, WORKER_ROLE):
            other = threading.Thread(target=call, args=(role,))
            other.start()
            other.join(60)

    try:
        with scoped(database, on_reopen=lambda: wait_for_a_place) as token:
            insert(database, "user_before")
            database.release_request_transaction()
            insert(database, "user_after")
            _finish(database, token)
        assert outcomes == {API_ROLE: "503", WORKER_ROLE: "ok"}
        assert committed(db, "user_before", "user_after") == ["user_after", "user_before"]
    finally:
        database.close()


def test_a_context_copied_inside_an_ended_request_no_longer_reaches_its_transaction(db: str) -> None:
    """Between the end of a failed request and its rollback, which runs on another thread, a task or thread the
    request started still sees the scope. It must not commit the request's transaction early (``release()``), is not
    inside it, and its blocks run on their own."""
    database = _database(db)
    try:
        with scoped(database) as token:
            insert(database, "user_failed")
            carried = contextvars.copy_context()
            rollback = database.end_request_scope(token, error=RuntimeError("a bug"))
            assert rollback is not None
            carried.run(database.release_request_transaction)
            assert not carried.run(database.in_request_transaction)
            carried.run(insert, database, "user_late")  # a transaction of its own, committed at once
            assert committed(db, "user_failed", "user_late") == ["user_late"]
            rollback()
        assert committed(db, "user_failed", "user_late") == ["user_late"]
    finally:
        database.close()


def test_stale_membership_refresh_releases_the_request_transaction(harness: Harness, member: dict[str, str]) -> None:
    """Before calling the identity provider, the resolver ends the request transaction."""
    harness.clock.advance(seconds=harness.container.settings.membership_max_staleness_seconds + 1)
    seen: list[bool] = []
    original = harness.directory.list_user_memberships

    def spy(external_user_id: str) -> list[ExternalMembership]:
        seen.append(harness.container.kernel.database.in_request_transaction())
        return original(external_user_id)

    harness.directory.list_user_memberships = spy  # type: ignore[method-assign]
    assert harness.client.get("/api/v1/orgs/org_q/projects", headers=member).status_code == 200
    assert seen == [False]


def test_nested_blocks_are_refused_inside_a_request_transaction(db: str) -> None:
    """Nesting would switch the shared transaction's context under the outer block."""
    database = _database(db)
    try:
        token = database.begin_request_scope()
        with (
            database.transaction(API_ROLE, {"app.clerk_user_id": "outer"}),
            pytest.raises(RuntimeError, match="Nested"),
            database.transaction(API_ROLE, {"app.clerk_user_id": "inner"}),
        ):
            pass
        _finish(database, token)
    finally:
        database.close()


def test_no_thread_hop_or_commit_when_no_transaction_was_opened(db: str) -> None:
    database = _database(db)
    try:
        token = database.begin_request_scope()
        assert database.end_request_scope(token, error=None) is None
    finally:
        database.close()


@pytest.mark.parametrize("in_scope", [False, True], ids=["transaction", "request-scope"])
def test_a_swallowed_statement_error_never_commits_silently(db: str, in_scope: bool) -> None:
    """After a caught SQL error PostgreSQL turns COMMIT into ROLLBACK without an error; we refuse instead."""
    database = _database(db)
    try:

        def swallow_an_error() -> None:
            with database.transaction(API_ROLE, {"app.clerk_user_id": "user_swallow"}) as conn:
                conn.execute("INSERT INTO app.users (clerk_user_id) VALUES ('user_swallow')")
                with contextlib.suppress(psycopg.errors.UniqueViolation):
                    conn.execute("INSERT INTO app.users (clerk_user_id) VALUES ('user_swallow')")

        with scoped(database) if in_scope else contextlib.nullcontext() as token:
            with pytest.raises(RuntimeError, match="cannot commit"):
                swallow_an_error()
            if token is not None:
                with pytest.raises(RuntimeError, match="rolled back"):
                    database.end_request_scope(token, error=None)
        assert superuser_query(db, "SELECT count(*) FROM app.users WHERE clerk_user_id = 'user_swallow'")[0][0] == 0
    finally:
        database.close()


def test_release_inside_a_block_is_refused(db: str) -> None:
    """Releasing would return the connection to the pool while the block still uses it."""
    database = _database(db)
    try:
        token = database.begin_request_scope()
        with database.transaction(API_ROLE, {"app.clerk_user_id": "user_inner"}) as conn:
            with pytest.raises(RuntimeError, match="inside a database block"):
                database.release_request_transaction()
            assert conn.execute("SELECT current_user").fetchone() == ("app_api",)
        _finish(database, token)
    finally:
        database.close()


def test_a_request_waiting_on_the_identity_provider_does_not_block_others(make_harness: Any) -> None:
    """``release()`` gives the admission place back, so a slow provider call
    stalls only the request that makes it (§16.4)."""
    import threading

    from fastapi.testclient import TestClient

    from app.bootstrap import create_app

    h = make_harness({"database_pool_max_size": 1})
    h.directory.set("user_slow", [ExternalMembership("org_slow", Role.MEMBER)])
    slow, fast = h.login("user_slow"), h.login("user_fast")
    in_provider, provider_answers = threading.Event(), threading.Event()
    original = h.directory.list_user_memberships

    def slow_directory(external_user_id: str) -> list[ExternalMembership]:
        in_provider.set()
        provider_answers.wait(120)
        return original(external_user_id)

    h.directory.list_user_memberships = slow_directory  # type: ignore[method-assign]
    results: list[int] = []
    fast_results: list[int] = []
    # One event loop, and so one admission gate, as in production. The harness client runs
    # each request on its own loop, where a request would never wait for another's place.
    with TestClient(create_app(h.container), raise_server_exceptions=False) as client:
        waiting = threading.Thread(
            target=lambda: results.append(client.get("/api/v1/orgs/org_slow/projects", headers=slow).status_code)
        )
        waiting.start()
        try:
            assert in_provider.wait(10)
            other = threading.Thread(
                target=lambda: fast_results.append(client.get("/api/v1/me", headers=fast).status_code), daemon=True
            )
            other.start()
            other.join(60)  # the provider call is still in progress
            assert fast_results == [200]
        finally:
            provider_answers.set()
            waiting.join(10)
    assert results == [200]
