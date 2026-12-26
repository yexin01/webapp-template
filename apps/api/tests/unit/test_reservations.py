"""Request-thread reservations (ADR-0003): what the modules declare, and how startup refuses too many.

``tests/unit/test_thread_budget.py`` holds the sums and the budget they leave; the checks that every bound
is declared and every declaration called are in ``tests/architecture/test_settings.py``.
"""

from __future__ import annotations

from typing import Any

import pytest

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
# The threads each bound of the default settings reserves.
DEFAULT_RESERVATIONS = {
    "CLERK_MAX_CONCURRENT_READS": 8,
    "BILLING_MAX_CONCURRENT_STRIPE_CALLS": 4,  # pack:stripe
    "DATABASE_WORKER_POOL_MAX_SIZE": 3 - 1,  # pack:stripe
    "EMAIL_MAX_CONCURRENT_SENDS": 0,  # pack:resend
    "FILES_MAX_CONCURRENT_STORE_CALLS": 0,  # pack:files
    "LLM_MAX_CONCURRENT_CHECKS": 4,  # pack:llm
    "WEBSEARCH_MAX_CONCURRENT_SEARCHES": 0,  # pack:websearch
    "SCRAPE_MAX_CONCURRENT_PAGES": 0,  # pack:scrape
    "SCHOLAR_MAX_CONCURRENT_SEARCHES": 0,  # pack:scholar
    # pack:rag:start
    "RAG_MAX_CONCURRENT_SEARCHES": 0,
    "RAG_MAX_CONCURRENT_ANSWERS": 0,
    "RAG_MAX_CONCURRENT_PAGES": 0,  # pack:scrape
    # pack:rag:end
    "NLP_MAX_CONCURRENT_RUNS": 0,  # pack:nlp
    "ASSISTANT_MAX_CONCURRENT_RUNS": 0,  # pack:assistant
    "LLM_MAX_CONCURRENT_CALLS": 0,  # pack:llm
    "RERANK_MAX_CONCURRENT_CALLS": 0,  # pack:rerank
    "OCR_MAX_CONCURRENT_CALLS": 0,  # pack:ocr
    "IMPORT_EXPORT_MAX_CONCURRENT_RUNS": 0,  # pack:import-export
    "CONNECTORS_MAX_CONCURRENT_CALLS": 0,  # pack:connectors
}


def test_a_reservation_holds_at_least_no_threads_and_names_its_setting_in_upper_case() -> None:
    assert Reservation("CLERK_MAX_CONCURRENT_READS", 0, "none counted").threads == 0
    assert Reservation(None, 5, "key-set lookups").setting is None
    with pytest.raises(ValueError, match="at least 0 threads, not -1"):
        Reservation("CLERK_MAX_CONCURRENT_READS", -1, "Clerk membership reads")
    with pytest.raises(ValueError, match="in upper case"):
        Reservation("clerk_max_concurrent_reads", 8, "Clerk membership reads")


def test_the_defaults_declare_each_bound_with_the_threads_it_holds() -> None:
    settings = make_settings()
    assert {r.setting: r.threads for r in request_thread_reservations(settings)} == DEFAULT_RESERVATIONS
    assert reserved_request_threads(settings) == sum(DEFAULT_RESERVATIONS.values())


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


# The pools' sizes, then the bounds that hold threads, in the order the modules declare them. The worker pool's is
# named while work holds threads for its connections.
REFUSAL_ORDER = [
    "DATABASE_POOL_MAX_SIZE",
    "DATABASE_WORKER_POOL_MAX_SIZE",  # pack:stripe
    "LLM_MAX_CONCURRENT_CHECKS",  # pack:llm
    "BILLING_MAX_CONCURRENT_STRIPE_CALLS",  # pack:stripe
    "CLERK_MAX_CONCURRENT_READS",
]
REFUSAL_NAMES = f"{', '.join(REFUSAL_ORDER[:-1])} and {REFUSAL_ORDER[-1]}"
# The request pool that leaves 7 request threads for the threads waiting for a connection, with the default bounds.
POOL_LEAVING_SEVEN = REQUEST_THREADS - sum(DEFAULT_RESERVATIONS.values()) - 7
REFUSAL_LEAVES_SEVEN = (
    f"leave 7 of the {REQUEST_THREADS} request threads for threads waiting for a database connection, "
    f"fewer than {MIN_WAITER_PLACES}: lower them by {MIN_WAITER_PLACES - 7} in total"
)


@pytest.mark.parametrize(
    ("overrides", "clause"),
    [
        ({"database_pool_max_size": POOL_LEAVING_SEVEN}, " together"),
        (
            {**KEY_SET, "database_pool_max_size": POOL_LEAVING_SEVEN - CLERK_KEY_SET_THREADS},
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
        Reservation("EXAMPLE_MAX_CONCURRENT_CALLS", 4, "example calls"),
        Reservation("DATABASE_WORKER_POOL_MAX_SIZE", 2, "work that holds worker connections"),
        Reservation("CLERK_MAX_CONCURRENT_READS", 8, "Clerk membership reads"),
    ]
    assert thread_budget_message(reservations, left=7).startswith(
        "DATABASE_POOL_MAX_SIZE, DATABASE_WORKER_POOL_MAX_SIZE, EXAMPLE_MAX_CONCURRENT_CALLS "
        "and CLERK_MAX_CONCURRENT_READS together leave 7 of the"
    )


def test_the_refusal_names_what_holds_threads_and_what_no_setting_sizes() -> None:
    reservations = [
        Reservation("CLERK_MAX_CONCURRENT_READS", 8, "Clerk membership reads"),
        Reservation("EXAMPLE_MAX_CONCURRENT_SENDS", 0, "work that holds no counted thread"),
        Reservation("EXAMPLE_MAX_CONCURRENT_CALLS", 4, "example calls"),
        KEY_SET_LOOKUPS,
    ]
    tail = (
        f"of the {REQUEST_THREADS} request threads for threads waiting for a database connection, "
        f"fewer than {MIN_WAITER_PLACES}: lower them by {MIN_WAITER_PLACES - 7} in total"
    )
    assert thread_budget_message(reservations, left=7) == (
        "DATABASE_POOL_MAX_SIZE, CLERK_MAX_CONCURRENT_READS and EXAMPLE_MAX_CONCURRENT_CALLS, "
        f"with the {CLERK_KEY_SET_THREADS} threads kept for Clerk key-set lookups while CLERK_JWT_KEY is empty, "
        f"leave 7 {tail}"
    )
    without_key_set = thread_budget_message(reservations[:-1], left=7)
    assert without_key_set == (
        f"DATABASE_POOL_MAX_SIZE, CLERK_MAX_CONCURRENT_READS and EXAMPLE_MAX_CONCURRENT_CALLS together leave 7 {tail}"
    )


def test_the_refusal_names_each_setting_once_and_each_unnamed_reservation_in_turn() -> None:
    reservations = [
        Reservation("DATABASE_WORKER_POOL_MAX_SIZE", 2, "work that holds worker connections"),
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
