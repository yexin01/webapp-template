"""The kernel's read-only transactions (``read_only_transactions`` in ``app/kernel/infrastructure/db.py``), on PostgreSQL.

Inside the block every transaction that opens, on either pool, in its thread or one given its context, starts read-only
(``transaction_read_only`` in the setup statement, transaction-local), so work that must never write fails, closed, if it
writes.

Evidence: local (PostgreSQL).
"""

from __future__ import annotations

import contextvars
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import anyio
import psycopg
import pytest
from starlette.concurrency import run_in_threadpool

from app.kernel.infrastructure.db import (
    API_ROLE,
    WORKER_ROLE,
    ReadOnlyTransactionError,
    read_only_transactions,
)
from tests.conftest import Harness, superuser_query

pytestmark = pytest.mark.db

WINDOW = datetime(2026, 12, 12, tzinfo=UTC)
WORK = "the test's work"


def counted(h: Harness, bucket: str) -> int:
    """The hits counted for ``bucket``, in every window."""
    query = "SELECT coalesce(sum(hits), 0)::int FROM app.rate_limit_counters WHERE bucket_key = %s"
    [(hits,)] = superuser_query(h.database_url, query, (bucket,))
    return int(hits)


def test_inside_read_only_transactions_every_transaction_starts_read_only_on_both_pools(harness: Harness) -> None:
    database = harness.container.kernel.database
    with read_only_transactions(WORK):
        for role in (API_ROLE, WORKER_ROLE):
            with database.transaction(role, {}) as conn:
                assert conn.execute("SHOW transaction_read_only").fetchone() == ("on",), role
    for role in (API_ROLE, WORKER_ROLE):  # and none outside: the setting is the transaction's own
        with database.transaction(role, {}) as conn:
            assert conn.execute("SHOW transaction_read_only").fetchone() == ("off",), role


def test_a_write_inside_is_refused_by_postgresql_and_raised_as_a_read_only_transaction_error(harness: Harness) -> None:
    """SQLSTATE 25006, mapped to an error that names the work and is no DomainError: an API caller gets a 500, the
    transaction is rolled back, and the same write outside commits."""
    store = harness.container.kernel.store
    with (
        read_only_transactions(WORK),
        pytest.raises(ReadOnlyTransactionError, match=WORK) as raised,
        store.as_system() as t,  # a worker transaction: the request counters' own
    ):
        t.repo.increment_counter("read-only-probe", WINDOW)
    cause = raised.value.__cause__
    assert isinstance(cause, psycopg.errors.ReadOnlySqlTransaction)
    assert cause.sqlstate == "25006"
    assert counted(harness, "read-only-probe") == 0
    with store.as_system() as t:
        assert t.repo.increment_counter("read-only-probe", WINDOW) == 1
    assert counted(harness, "read-only-probe") == 1


@pytest.mark.parametrize(
    "statement",
    ["SET TRANSACTION READ WRITE", "SELECT set_config('transaction_read_only', 'off', true)"],
)
def test_work_inside_cannot_make_its_transaction_writable_again(harness: Harness, statement: str) -> None:
    """PostgreSQL refuses to leave read-only mode once the transaction has run a query, as the setup statement is."""
    database = harness.container.kernel.database
    with (
        read_only_transactions(WORK),
        pytest.raises(psycopg.errors.ActiveSqlTransaction),  # 25001
        database.transaction(WORKER_ROLE, {}) as conn,
    ):
        conn.execute(statement)


def test_the_setup_statement_makes_a_transaction_read_only_in_its_one_round_trip(harness: Harness) -> None:
    database = harness.container.kernel.database
    plain_query, plain = database.setup_statement(API_ROLE, {})
    query, params = database.setup_statement(API_ROLE, {}, read_only=True)
    assert "transaction_read_only" not in plain
    assert params == ["role", API_ROLE, "transaction_read_only", "on", *plain[2:]]
    assert query.as_string() == plain_query.as_string().replace("SELECT ", "SELECT set_config(%s, %s, true), ", 1)


def test_read_only_work_never_joins_a_request_transaction(harness: Harness) -> None:
    """It would leave the rest of the request unable to write, or write itself: refused, whatever runs inside."""
    database = harness.container.kernel.database
    scope = database.begin_request_scope()
    try:
        with (
            read_only_transactions(WORK),
            pytest.raises(RuntimeError, match="request transaction"),
            database.transaction(API_ROLE, {}),
        ):
            pass
    finally:
        assert database.end_request_scope(scope, error=None) is None  # nothing was opened in it


def test_outside_it_a_transaction_read_only_for_another_reason_raises_what_postgresql_raised(
    harness: Harness,
) -> None:
    """A 25006 outside the block is no read-only work's write: the server itself may be read-only (a standby), or, as
    here, the transaction was made so by hand. It is raised as psycopg raised it, naming no work."""
    database = harness.container.kernel.database

    def write_after_making_it_read_only() -> None:
        with database.transaction(WORKER_ROLE, {}) as conn:
            conn.execute("SET TRANSACTION READ ONLY")  # allowed after a query: only the way back is refused
            conn.execute(
                "INSERT INTO app.rate_limit_counters (bucket_key, window_start, hits) VALUES (%s, %s, 1)",
                ("read-only-elsewhere", WINDOW),
            )

    with pytest.raises(psycopg.errors.ReadOnlySqlTransaction) as raised:
        write_after_making_it_read_only()
    assert not isinstance(raised.value, ReadOnlyTransactionError)
    assert raised.value.sqlstate == "25006"
    assert counted(harness, "read-only-elsewhere") == 0


def test_the_block_reaches_a_thread_given_its_context_and_no_other(harness: Harness) -> None:
    """The block is a context variable. Work handed to another thread with the context is inside it: starlette's
    ``run_in_threadpool`` and ``contextvars.copy_context().run``. Work on a thread given no context, a
    ``ThreadPoolExecutor``'s for one, is outside it: the limit ``read_only_transactions`` states, and why the work
    inside does its database work in the thread it runs in."""
    database = harness.container.kernel.database

    def transaction_read_only() -> str:
        with database.transaction(WORKER_ROLE, {}) as conn:
            [(setting,)] = conn.execute("SHOW transaction_read_only").fetchall()
            return str(setting)

    with read_only_transactions(WORK), ThreadPoolExecutor(max_workers=1) as pool:
        assert anyio.run(run_in_threadpool, transaction_read_only) == "on"
        assert pool.submit(contextvars.copy_context().run, transaction_read_only).result() == "on"
        assert pool.submit(transaction_read_only).result() == "off"
