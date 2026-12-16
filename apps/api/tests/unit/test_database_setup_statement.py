"""The statement that opens every transaction: role, timeouts, and tenant context in one round trip."""

from __future__ import annotations

from app import bootstrap
from app.kernel.infrastructure.db import API_ROLE, CONTEXT_KEYS, WORKER_ROLE, Database
from tests.conftest import make_settings

IDLE_KEY = "idle_in_transaction_session_timeout"


def make_database(**options: int) -> Database:
    # No pool opens until a transaction starts, so the address is never used.
    return Database(
        "postgresql://unused:unused@127.0.0.1:1/unused",
        api_pool_size=1,
        worker_pool_size=2,
        connect_timeout=1,
        statement_timeout_ms=5000,
        **options,
    )


def test_the_setup_statement_sets_no_idle_in_transaction_limit_unless_one_is_configured() -> None:
    """A transaction-local '0' would switch off a limit an operator put on the role or the database. Leaving the
    setting out keeps whatever the server has in force."""
    for database in (make_database(), make_database(idle_in_transaction_timeout_ms=0)):
        for role in (API_ROLE, WORKER_ROLE):
            query, params = database.setup_statement(role, {})
            assert params[0::2] == ["role", "statement_timeout", *CONTEXT_KEYS]
            assert query.as_string().count("%s") == len(params)  # a placeholder for every name and value


def test_a_configured_idle_in_transaction_limit_follows_the_statement_timeout() -> None:
    database = make_database(idle_in_transaction_timeout_ms=5000)
    for role in (API_ROLE, WORKER_ROLE):
        query, params = database.setup_statement(role, {"app.user_id": "someone"})
        assert params[0::2] == ["role", "statement_timeout", IDLE_KEY, *CONTEXT_KEYS]
        assert dict(zip(params[0::2], params[1::2], strict=True)) == {
            "role": role,
            "statement_timeout": "5000",
            IDLE_KEY: "5000",
            "app.clerk_user_id": "",
            "app.user_id": "someone",
            "app.org_id": "",
        }
        assert query.as_string().count("%s") == len(params)


def test_the_application_database_takes_the_configured_limit_from_the_settings() -> None:
    """DATABASE_IDLE_IN_TRANSACTION_TIMEOUT_MS reaches the database the application builds, and its default sets
    nothing."""
    for configured, expected in ((90_000, "90000"), (None, None)):
        overrides = {} if configured is None else {"database_idle_in_transaction_timeout_ms": configured}
        database = bootstrap._database(make_settings(**overrides))  # no pool opens until a transaction starts
        try:
            for role in (API_ROLE, WORKER_ROLE):
                _, params = database.setup_statement(role, {})
                assert dict(zip(params[0::2], params[1::2], strict=True)).get(IDLE_KEY) == expected
        finally:
            database.close()
