"""Request-thread reservations (ADR-0003): what the modules declare, and how startup refuses too many.

``tests/unit/test_thread_budget.py`` holds the sums and the budget they leave; the checks that every bound
is declared and every declaration called are in ``tests/architecture/test_settings.py``.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.bootstrap import build_container
from app.kernel.infrastructure.config import ConfigError
from app.kernel.infrastructure.db import REQUEST_THREADS
from app.kernel.infrastructure.reservations import Reservation
from app.settings import (
    CLERK_KEY_SET_THREADS,
    MIN_WAITER_PLACES,
    Settings,
    request_thread_reservations,
    reserved_request_threads,
    thread_budget_message,
)
from tests.conftest import make_settings
from tests.unit.test_thread_budget import KEY_SET

KEY_SET_LOOKUPS = Reservation(None, CLERK_KEY_SET_THREADS, "Clerk key-set lookups while CLERK_JWT_KEY is empty")


def test_a_reservation_holds_at_least_no_threads_and_names_its_setting_in_upper_case() -> None:
    assert Reservation("EMAIL_MAX_CONCURRENT_SENDS", 0, "none counted").threads == 0
    assert Reservation(None, 5, "key-set lookups").setting is None
    with pytest.raises(ValueError, match="at least 0 threads, not -1"):
        Reservation("LLM_MAX_CONCURRENT_CHECKS", -1, "LLM checks")
    with pytest.raises(ValueError, match="in upper case"):
        Reservation("llm_max_concurrent_checks", 4, "LLM checks")


def test_the_defaults_declare_each_bound_with_the_threads_it_holds() -> None:
    settings = make_settings()
    assert {r.setting: r.threads for r in request_thread_reservations(settings)} == {
        "CLERK_MAX_CONCURRENT_READS": 8,
        "BILLING_MAX_CONCURRENT_STRIPE_CALLS": 4,
        "DATABASE_WORKER_POOL_MAX_SIZE": 3 - 1,
        "EMAIL_MAX_CONCURRENT_SENDS": 0,
        "LLM_MAX_CONCURRENT_CHECKS": 4,
    }
    assert reserved_request_threads(settings) == 8 + 4 + (3 - 1) + 0 + 4


@pytest.mark.parametrize(("overrides", "key_set_lookups"), [({}, []), (KEY_SET, [KEY_SET_LOOKUPS])])
def test_key_set_lookups_are_the_one_reservation_that_no_setting_sizes(
    overrides: dict[str, Any], key_set_lookups: list[Reservation]
) -> None:
    reservations = request_thread_reservations(make_settings(**overrides))
    assert [r for r in reservations if r.setting is None] == key_set_lookups


@pytest.mark.parametrize("overrides", [{}, KEY_SET])
def test_every_reservation_says_why_and_names_a_setting_that_exists(overrides: dict[str, Any]) -> None:
    for reservation in request_thread_reservations(make_settings(**overrides)):
        assert reservation.reason.strip()
        assert reservation.setting is None or reservation.setting.lower() in Settings.model_fields


def test_email_sends_are_capped_but_hold_no_counted_thread() -> None:
    """Sends belong in outbox handlers, which run on threads of their own: the bound is declared with 0."""
    settings = make_settings(email_max_concurrent_sends=16)
    [email] = [r for r in request_thread_reservations(settings) if r.setting == "EMAIL_MAX_CONCURRENT_SENDS"]
    assert email.threads == 0
    assert reserved_request_threads(settings) == reserved_request_threads(make_settings())


@pytest.mark.parametrize("worker_pool", [2, 3, 10])
def test_billing_reserves_as_many_threads_as_it_gives_synchronizations_slots(worker_pool: int) -> None:
    """BILL-10: synchronizations hold all but one worker connection across Stripe calls."""
    settings = make_settings(database_worker_pool_max_size=worker_pool)
    [reserved] = [r for r in request_thread_reservations(settings) if r.setting == "DATABASE_WORKER_POOL_MAX_SIZE"]
    container = build_container(settings)
    try:
        assert container.billing.service.sync_slots == reserved.threads == worker_pool - 1
    finally:
        container.close()


REFUSAL_NAMES = (
    "DATABASE_POOL_MAX_SIZE, DATABASE_WORKER_POOL_MAX_SIZE, LLM_MAX_CONCURRENT_CHECKS, "
    "BILLING_MAX_CONCURRENT_STRIPE_CALLS and CLERK_MAX_CONCURRENT_READS"
)
REFUSAL_LEAVES_SEVEN = (
    f"leave 7 of the {REQUEST_THREADS} request threads for threads waiting for a database connection, "
    f"fewer than {MIN_WAITER_PLACES}: lower them by {MIN_WAITER_PLACES - 7} in total"
)


@pytest.mark.parametrize(
    ("overrides", "clause"),
    [
        ({"database_pool_max_size": 15}, " together"),
        (
            {**KEY_SET, "database_pool_max_size": 10},
            f", with the {CLERK_KEY_SET_THREADS} threads kept for Clerk key-set lookups while CLERK_JWT_KEY is empty,",
        ),
    ],
)
def test_startup_refuses_with_the_names_in_the_order_the_operations_guide_lists_them(
    overrides: dict[str, Any], clause: str
) -> None:
    """The pool sizes, then the bounds: the order of docs/operations.md (Connection pools)."""
    with pytest.raises(ConfigError) as excinfo:
        make_settings(**overrides)
    assert str(excinfo.value) == f"Invalid configuration: {REFUSAL_NAMES}{clause} {REFUSAL_LEAVES_SEVEN}"


def test_the_refusal_names_the_databases_own_settings_first_and_the_rest_in_the_order_declared() -> None:
    reservations = [
        Reservation("LLM_MAX_CONCURRENT_CHECKS", 4, "LLM checks"),
        Reservation("DATABASE_WORKER_POOL_MAX_SIZE", 2, "billing synchronizations"),
        Reservation("CLERK_MAX_CONCURRENT_READS", 8, "Clerk membership reads"),
    ]
    assert thread_budget_message(reservations, left=7).startswith(
        "DATABASE_POOL_MAX_SIZE, DATABASE_WORKER_POOL_MAX_SIZE, LLM_MAX_CONCURRENT_CHECKS "
        "and CLERK_MAX_CONCURRENT_READS together leave 7 of the"
    )


def test_the_refusal_names_what_holds_threads_and_what_no_setting_sizes() -> None:
    reservations = [
        Reservation("CLERK_MAX_CONCURRENT_READS", 8, "Clerk membership reads"),
        Reservation("EMAIL_MAX_CONCURRENT_SENDS", 0, "none counted"),
        Reservation("LLM_MAX_CONCURRENT_CHECKS", 4, "LLM checks"),
        KEY_SET_LOOKUPS,
    ]
    tail = (
        f"of the {REQUEST_THREADS} request threads for threads waiting for a database connection, "
        f"fewer than {MIN_WAITER_PLACES}: lower them by {MIN_WAITER_PLACES - 7} in total"
    )
    assert thread_budget_message(reservations, left=7) == (
        "DATABASE_POOL_MAX_SIZE, CLERK_MAX_CONCURRENT_READS and LLM_MAX_CONCURRENT_CHECKS, "
        f"with the {CLERK_KEY_SET_THREADS} threads kept for Clerk key-set lookups while CLERK_JWT_KEY is empty, "
        f"leave 7 {tail}"
    )
    without_key_set = thread_budget_message(reservations[:-1], left=7)
    assert without_key_set == (
        f"DATABASE_POOL_MAX_SIZE, CLERK_MAX_CONCURRENT_READS and LLM_MAX_CONCURRENT_CHECKS together leave 7 {tail}"
    )


def test_the_refusal_names_each_setting_once_and_each_unnamed_reservation_in_turn() -> None:
    reservations = [
        Reservation("DATABASE_WORKER_POOL_MAX_SIZE", 2, "billing synchronizations"),
        Reservation("DATABASE_WORKER_POOL_MAX_SIZE", 1, "another module's work on the worker pool"),
        Reservation(None, 5, "key-set lookups"),
        Reservation(None, 0, "something that holds no thread"),
        Reservation(None, 3, "another lookup"),
    ]
    message = thread_budget_message(reservations, left=-3)
    assert message.startswith(
        "DATABASE_POOL_MAX_SIZE and DATABASE_WORKER_POOL_MAX_SIZE, "
        "with the 5 threads kept for key-set lookups and the 3 threads kept for another lookup, "
        f"leave 0 of the {REQUEST_THREADS} request threads"
    )
    assert message.endswith(f"lower them by {MIN_WAITER_PLACES + 3} in total")
    assert thread_budget_message([], left=7).startswith("DATABASE_POOL_MAX_SIZE together leave 7 of the")


def test_a_bound_that_holds_no_thread_is_not_named_when_startup_refuses() -> None:
    """Lowering EMAIL_MAX_CONCURRENT_SENDS would free no thread, so the refusal does not ask for it."""
    with pytest.raises(ConfigError) as excinfo:
        make_settings(database_pool_max_size=15, email_max_concurrent_sends=16)
    assert "LLM_MAX_CONCURRENT_CHECKS" in str(excinfo.value)
    assert "EMAIL_MAX_CONCURRENT_SENDS" not in str(excinfo.value)
