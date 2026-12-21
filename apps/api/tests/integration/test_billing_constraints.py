"""The integrity of billing's tables: CHECK, UNIQUE, FOREIGN KEY and NOT NULL constraints (DB-01).

The cases of ``test_constraints.py`` for the tables billing's migrations create (moved from it), and the same rules:
each case inserts one violating row as the migration role into a transaction that is rolled back, and expects the
constraint (or, for NOT NULL, the column) the migration declares. The parent rows are those of ``test_constraints.py``
and billing's own.
"""

from __future__ import annotations

import psycopg
import pytest
from psycopg import errors

from tests.integration.test_constraints import GONE, OTHER, PARENTS, USER, insert

pytestmark = pytest.mark.db

SUBSCRIPTION = "INSERT INTO app.subscriptions (stripe_subscription_id, user_id, stripe_customer_id, status, plan_key)"

# The parent rows of test_constraints.py, then the first user's billing customer and subscription, a checkout session,
# and billing's ledger.
BILLING_PARENTS = (
    PARENTS
    + f"""
INSERT INTO app.billing_customers (user_id, stripe_customer_id) VALUES ('{USER}', 'cus_c1');
{SUBSCRIPTION} VALUES ('sub_c1', '{USER}', 'cus_c1', 'active', 'pro_monthly');
INSERT INTO app.billing_checkout_sessions (user_id, stripe_session_id, idempotency_key) VALUES ('{USER}', 'cs_c1', 'k');
INSERT INTO app.billing_events (stripe_event_id, event_type, event_created_at, status) VALUES ('evt_c1', 'x', now(), 'received');
"""
)


def run(db: str, statement: str) -> None:
    with psycopg.connect(db) as conn, conn.transaction(force_rollback=True):
        conn.execute(BILLING_PARENTS)  # type: ignore[call-overload]
        conn.execute(statement)  # type: ignore[call-overload]


def violation(db: str, statement: str, error: type[psycopg.Error]) -> psycopg.errors.Diagnostic:
    with pytest.raises(error) as raised:
        run(db, statement)
    return raised.value.diag


def sub(identifier: str = "'sub_c2'", status: str = "'active'", plan: str = "'pro_monthly'") -> str:
    return f"{SUBSCRIPTION} VALUES ({identifier}, '{USER}', 'cus_c1', {status}, {plan})"


def event(status: str) -> str:
    return f"INSERT INTO app.billing_events (stripe_event_id, event_type, event_created_at, status) VALUES ('evt_c2', 'x', now(), {status})"


def session(identifier: str = "'cs_c2'", key: str = "'k'") -> str:
    return f"INSERT INTO app.billing_checkout_sessions (user_id, stripe_session_id, idempotency_key) VALUES ('{OTHER}', {identifier}, {key})"


CHECKS = [
    pytest.param(
        f"INSERT INTO app.billing_customers (user_id, stripe_customer_id) VALUES ('{OTHER}', 'bad_1')",
        "billing_customers_stripe_customer_id_check",
        id="customer id prefix",
    ),
    pytest.param(sub("'bad_1'"), "subscriptions_stripe_subscription_id_check", id="subscription id prefix"),
    pytest.param(sub(status="'bogus'"), "subscriptions_status_check", id="subscription status"),
    pytest.param(sub(plan="'enterprise'"), "subscriptions_plan_key_check", id="subscription plan"),
    pytest.param(event("'bogus'"), "billing_events_status_check", id="billing event status"),
    pytest.param(
        session("'bad'"), "billing_checkout_sessions_stripe_session_id_check", id="checkout session id prefix"
    ),
    pytest.param(session(key="''"), "billing_checkout_sessions_idempotency_key_check", id="idempotency key empty"),
    pytest.param(
        session(key="repeat('k', 201)"),
        "billing_checkout_sessions_idempotency_key_check",
        id="idempotency key too long",
    ),
]

UNIQUES = [
    pytest.param(
        f"INSERT INTO app.billing_customers (user_id, stripe_customer_id) VALUES ('{OTHER}', 'cus_c1')",
        "billing_customers_stripe_customer_id_key",
        id="Stripe customer",
    ),
    pytest.param(
        f"INSERT INTO app.billing_customers (user_id, stripe_customer_id) VALUES ('{USER}', 'cus_c2')",
        "billing_customers_pkey",
        id="one customer per user",
    ),
    pytest.param(sub("'sub_c1'"), "subscriptions_pkey", id="subscription"),
    pytest.param(session().replace(OTHER, USER), "billing_checkout_sessions_pkey", id="one open checkout per user"),
    pytest.param(
        "INSERT INTO app.billing_events (stripe_event_id, event_type, event_created_at, status) "
        "VALUES ('evt_c1', 'x', now(), 'received')",
        "billing_events_pkey",
        id="billing event",
    ),
]

FOREIGN_KEYS = [
    pytest.param(
        f"INSERT INTO app.billing_customers (user_id, stripe_customer_id) VALUES ('{GONE}', 'cus_c2')",
        "billing_customers_user_id_fkey",
        id="customer of a missing user",
    ),
    pytest.param(
        f"{SUBSCRIPTION} VALUES ('sub_c2', '{GONE}', 'cus_c1', 'active', 'pro_monthly')",
        "subscriptions_user_id_fkey",
        id="subscription of a missing user",
    ),
    pytest.param(
        session().replace(OTHER, GONE), "billing_checkout_sessions_user_id_fkey", id="checkout of a missing user"
    ),
]

# A valid row for each table, from which one column at a time is set to NULL, as in test_constraints.py.
BASE_ROWS = {
    "billing_customers": {"user_id": f"'{OTHER}'", "stripe_customer_id": "'cus_n'"},
    "subscriptions": {
        "stripe_subscription_id": "'sub_n'",
        "user_id": f"'{USER}'",
        "stripe_customer_id": "'cus_c1'",
        "status": "'active'",
        "plan_key": "'pro_monthly'",
    },
    "billing_events": {
        "stripe_event_id": "'evt_n'",
        "event_type": "'x'",
        "event_created_at": "now()",
        "status": "'received'",
    },
    "billing_checkout_sessions": {
        "user_id": f"'{OTHER}'",
        "stripe_session_id": "'cs_n'",
        "idempotency_key": "'k'",
    },
}
REQUIRED = {
    "billing_customers": ["stripe_customer_id", "created_at"],
    "subscriptions": [
        "user_id",
        "stripe_customer_id",
        "status",
        "plan_key",
        "cancel_at_period_end",
        "synced_at",
    ],
    "billing_events": ["event_type", "event_created_at", "received_at", "status", "attempts"],
    "billing_checkout_sessions": ["stripe_session_id", "idempotency_key", "created_at"],
}
NOT_NULLS = [
    pytest.param(table, column, id=f"{table}.{column}") for table, columns in REQUIRED.items() for column in columns
]


@pytest.mark.parametrize(("statement", "constraint"), CHECKS)
def test_a_check_constraint_refuses_the_row(database_url: str, statement: str, constraint: str) -> None:
    assert violation(database_url, statement, errors.CheckViolation).constraint_name == constraint


@pytest.mark.parametrize(("statement", "constraint"), UNIQUES)
def test_a_unique_constraint_refuses_the_duplicate(database_url: str, statement: str, constraint: str) -> None:
    assert violation(database_url, statement, errors.UniqueViolation).constraint_name == constraint


@pytest.mark.parametrize(("statement", "constraint"), FOREIGN_KEYS)
def test_a_foreign_key_refuses_the_row_or_the_delete(database_url: str, statement: str, constraint: str) -> None:
    assert violation(database_url, statement, errors.ForeignKeyViolation).constraint_name == constraint


# subscriptions.stripe_customer_id has no foreign key on purpose (ADR-0004 §21): when Stripe has deleted a customer, the
# row of billing_customers is relinked to a new one, and a subscription that ended keeps the customer it was bought
# under. Putting the key back must change this test and the ADR together.
@pytest.mark.parametrize(
    "statement",
    [
        pytest.param(
            f"{SUBSCRIPTION} VALUES ('sub_c2', '{USER}', 'cus_missing', 'canceled', 'pro_monthly')",
            id="a subscription of a customer with no row",
        ),
        pytest.param(
            f"UPDATE app.billing_customers SET stripe_customer_id = 'cus_c9' WHERE user_id = '{USER}'",
            id="relink a customer that has subscriptions",
        ),
    ],
)
def test_a_subscription_keeps_the_customer_it_was_bought_under(database_url: str, statement: str) -> None:
    run(database_url, statement)


@pytest.mark.parametrize("table", BASE_ROWS)
def test_the_rows_the_not_null_cases_start_from_are_valid(database_url: str, table: str) -> None:
    """So the refusals below come from the one column set to NULL."""
    run(database_url, insert(table, BASE_ROWS[table]))


@pytest.mark.parametrize(("table", "column"), NOT_NULLS)
def test_a_required_column_refuses_null(database_url: str, table: str, column: str) -> None:
    diag = violation(database_url, insert(table, {**BASE_ROWS[table], column: "NULL"}), errors.NotNullViolation)
    assert (diag.table_name, diag.column_name) == (table, column)
