"""The kernel's shorter statement timeout for one piece of work (``statement_timeout`` in
``app/kernel/infrastructure/db.py``), on PostgreSQL: what lets a search give each statement of a source two seconds (FIND-05).

Inside the block every transaction that opens, on either pool, in its thread or one given its context, starts with
that statement timeout (in the setup statement, transaction-local), never a longer one than the configured
``DATABASE_STATEMENT_TIMEOUT_MS``. A statement that runs longer is cancelled by the server, and the transaction ends
as a database that is unavailable does: nothing committed, the connection given back.

Evidence: local (PostgreSQL).
"""

from __future__ import annotations

import contextvars
import time
from concurrent.futures import ThreadPoolExecutor

import anyio
import psycopg
import pytest
from starlette.concurrency import run_in_threadpool

from app.kernel.errors import DependencyUnavailableError
from app.kernel.infrastructure.db import API_ROLE, WORKER_ROLE, Database, read_only_transactions, statement_timeout
from tests.conftest import Harness

pytestmark = pytest.mark.db

CONFIGURED = 10_000  # the default of DATABASE_STATEMENT_TIMEOUT_MS, which the tests' settings keep


def in_force(database: Database, role: str = API_ROLE) -> int:
    """The statement timeout of a transaction opened now, in milliseconds."""
    with database.transaction(role, {}) as conn:
        [(value,)] = conn.execute("SELECT setting::int FROM pg_settings WHERE name = 'statement_timeout'").fetchall()
        return int(value)


def test_inside_the_block_every_transaction_has_the_shorter_timeout_on_both_pools(harness: Harness) -> None:
    database = harness.container.kernel.database
    assert harness.container.settings.database_statement_timeout_ms == CONFIGURED
    with statement_timeout(250):
        for role in (API_ROLE, WORKER_ROLE):
            assert in_force(database, role) == 250, role
    for role in (API_ROLE, WORKER_ROLE):  # and none outside: the setting is the transaction's own
        assert in_force(database, role) == CONFIGURED, role


def test_the_block_never_lengthens_the_configured_timeout(harness: Harness) -> None:
    """The client-side deadline of a round trip is made of the configured one: a longer statement would outlive it."""
    database = harness.container.kernel.database
    with statement_timeout(CONFIGURED + 5_000):
        assert in_force(database) == CONFIGURED


def test_a_block_inside_another_never_lengthens_the_outer_one(harness: Harness) -> None:
    database = harness.container.kernel.database
    with statement_timeout(300):
        with statement_timeout(2_000):
            assert in_force(database) == 300
        with statement_timeout(100):
            assert in_force(database) == 100
        assert in_force(database) == 300
    assert in_force(database) == CONFIGURED


@pytest.mark.parametrize("milliseconds", [0, -1])
def test_a_timeout_is_at_least_a_millisecond(milliseconds: int) -> None:
    """Zero would switch the timeout off."""
    with pytest.raises(ValueError, match="millisecond"), statement_timeout(milliseconds):
        pass


def test_a_statement_that_runs_longer_is_cancelled_and_the_next_transaction_works(harness: Harness) -> None:
    """SQLSTATE 57014. psycopg files it under the errors that mean a session may be lost, so the transaction reports
    the database as unavailable; the connection itself is healthy and goes back to the pool."""
    database = harness.container.kernel.database
    started = time.monotonic()
    with (
        statement_timeout(100),
        pytest.raises(DependencyUnavailableError) as raised,
        database.transaction(API_ROLE, {}) as conn,
    ):
        conn.execute("SELECT pg_sleep(30)")
    assert time.monotonic() - started < 10  # cancelled by the server, long before the sleep or the configured timeout
    cause = raised.value.__cause__
    assert isinstance(cause, psycopg.errors.QueryCanceled)
    assert cause.sqlstate == "57014"
    with database.transaction(API_ROLE, {}) as conn:
        assert conn.execute("SELECT 1").fetchone() == (1,)


def test_the_setup_statement_carries_the_shorter_timeout_in_its_one_round_trip(harness: Harness) -> None:
    """No statement more, and the statement's shape is the one it has outside the block."""
    database = harness.container.kernel.database
    plain_query, plain = database.setup_statement(API_ROLE, {})
    with statement_timeout(250):
        query, params = database.setup_statement(API_ROLE, {})
    assert query.as_string() == plain_query.as_string()
    assert params[0::2] == plain[0::2]
    changed = {
        name: value
        for name, value, before in zip(params[0::2], params[1::2], plain[1::2], strict=True)
        if value != before
    }
    assert changed == {"statement_timeout": "250"}


def test_it_goes_with_read_only_transactions(harness: Harness) -> None:
    """What a search asks of each source: read only, and each statement for two seconds at most."""
    database = harness.container.kernel.database
    with read_only_transactions("the test's work"), statement_timeout(250), database.transaction(API_ROLE, {}) as conn:
        assert conn.execute("SHOW transaction_read_only").fetchone() == ("on",)
        [(value,)] = conn.execute("SELECT setting::int FROM pg_settings WHERE name = 'statement_timeout'").fetchall()
        assert value == 250


def test_the_block_reaches_a_thread_given_its_context_and_no_other(harness: Harness) -> None:
    """A context variable, like ``read_only_transactions``: work handed to a thread with the context is inside the
    block, work on a thread given no context is outside it."""
    database = harness.container.kernel.database

    with statement_timeout(250), ThreadPoolExecutor(max_workers=1) as pool:
        assert anyio.run(run_in_threadpool, in_force, database) == 250
        assert pool.submit(contextvars.copy_context().run, in_force, database).result() == 250
        assert pool.submit(in_force, database).result() == CONFIGURED
