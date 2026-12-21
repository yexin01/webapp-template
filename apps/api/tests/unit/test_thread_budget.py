"""The request-thread budget (ADR-0003): scoped holders + connection waiters + bounded external work
(provider calls such as Clerk membership reads and key-set lookups, and the work an integration pack bounds)
never exceed the request threads."""

from __future__ import annotations

import base64
from collections.abc import Callable
from typing import Any

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app.bootstrap import build_container
from app.kernel.infrastructure.config import POOLS_MAX_TOTAL, ConfigError
from app.kernel.infrastructure.db import API_ROLE, REQUEST_THREADS, WORKER_ROLE, Database
from app.modules.identity import module as identity_module
from app.modules.identity.adapters import clerk
from app.modules.identity.adapters.clerk import ClerkTokenVerifier
from app.settings import CLERK_KEY_SET_THREADS, MIN_WAITER_PLACES, reserved_request_threads
from tests.conftest import make_settings

# The settings the refusal names: the worker pool's only while work holds threads for its connections.
NAMES = (
    "DATABASE_POOL_MAX_SIZE",
    "DATABASE_WORKER_POOL_MAX_SIZE",  # pack:stripe
    "LLM_MAX_CONCURRENT_CHECKS",  # pack:llm
    "BILLING_MAX_CONCURRENT_STRIPE_CALLS",  # pack:stripe
    "CLERK_MAX_CONCURRENT_READS",
)
# Each bulkhead's default, smallest and largest bound; it reserves a thread for each call it admits. One bulkhead per
# line: a bulkhead that an integration pack adds goes with the pack.
BULKHEADS = {
    "llm_max_concurrent_checks": (4, 1, 16),  # pack:llm
    "billing_max_concurrent_stripe_calls": (4, 1, 16),  # pack:stripe
    "clerk_max_concurrent_reads": (8, 3, 16),
}
# The threads that work holding worker connections reserves, for a worker pool of a given size. One entry per line,
# as above.
WORKER_HOLDS: list[Callable[[int], int]] = []
# Billing synchronizations hold every worker connection but one (BILL-10).  # pack:stripe
WORKER_HOLDS.append(lambda worker_pool: worker_pool - 1)  # pack:stripe
DEFAULT_BULKHEADS = {name: bounds[0] for name, bounds in BULKHEADS.items()}
SMALLEST_BULKHEADS = {name: bounds[1] for name, bounds in BULKHEADS.items()}
LARGEST_BULKHEADS = {name: bounds[2] for name, bounds in BULKHEADS.items()}
# The smallest bulkheads with the smallest worker pool.
SMALLEST = {**SMALLEST_BULKHEADS, "database_worker_pool_max_size": 2}


def reserved(worker_pool: int = 3, **bulkheads: int) -> int:
    """The threads that the default bulkheads, with ``bulkheads`` changed, and the work holding worker connections
    reserve, with a worker pool of ``worker_pool``."""
    return sum({**DEFAULT_BULKHEADS, **bulkheads}.values()) + sum(holds(worker_pool) for holds in WORKER_HOLDS)


DEFAULT_RESERVED = reserved()
SMALLEST_RESERVED = reserved(2, **SMALLEST_BULKHEADS)
# The largest request pool the smallest bounds allow, and the largest while Clerk key-set lookups keep threads: the
# threads the waiters' minimum leaves, unless the pools' own limit comes first beside the smallest worker pool (it does
# when the bulkheads that remain reserve few threads).
POOLS_LIMIT = POOLS_MAX_TOTAL - SMALLEST["database_worker_pool_max_size"]
LARGEST_POOL = min(REQUEST_THREADS - MIN_WAITER_PLACES - SMALLEST_RESERVED, POOLS_LIMIT)
LARGEST_POOL_WITH_KEY_SET = min(
    REQUEST_THREADS - MIN_WAITER_PLACES - SMALLEST_RESERVED - CLERK_KEY_SET_THREADS, POOLS_LIMIT
)
# The defaults with the largest request pool they allow: exactly MIN_WAITER_PLACES places for connection waiters.
AT_THE_LIMIT = {"database_pool_max_size": REQUEST_THREADS - MIN_WAITER_PLACES - DEFAULT_RESERVED}
PUBLISHABLE = "pk_test_" + base64.b64encode(b"example-app.clerk.accounts.dev$").decode()
# Session tokens verified with keys fetched from Clerk: CLERK_JWT_KEY is empty, as in .env.example.
KEY_SET = {"clerk_publishable_key": PUBLISHABLE, "clerk_authorized_parties": "http://localhost:3000"}
KEY_SET_LOOKUP_MESSAGE = f"with the {CLERK_KEY_SET_THREADS} threads kept for Clerk key-set lookups"


@pytest.fixture(scope="module")
def jwt_key() -> str:
    """A PEM public key for CLERK_JWT_KEY: tokens are then verified without fetching keys."""
    public = rsa.generate_private_key(public_exponent=65537, key_size=2048).public_key()
    return public.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()


def test_the_server_has_forty_request_threads() -> None:
    """The budget the other tests share: what each bound may take is measured against it."""
    assert REQUEST_THREADS == 40


def test_the_defaults_leave_the_threads_nothing_holds_to_connection_waiters() -> None:
    settings = make_settings()
    assert reserved_request_threads(settings) == DEFAULT_RESERVED
    container = build_container(settings)
    try:
        database = container.kernel.database
        left = REQUEST_THREADS - 5 - DEFAULT_RESERVED
        assert database.waiters_limit == left
        # Within the budget, each pool still keeps as many places as the other pool has connections.
        assert database.role_waiters_limits == {API_ROLE: left - 3, WORKER_ROLE: left - 5}
    finally:
        container.close()


def test_with_key_set_lookups_the_defaults_leave_fewer_places_for_connection_waiters() -> None:
    settings = make_settings(**KEY_SET)
    assert reserved_request_threads(settings) == DEFAULT_RESERVED + CLERK_KEY_SET_THREADS
    container = build_container(settings)
    try:
        database = container.kernel.database
        left = REQUEST_THREADS - 5 - DEFAULT_RESERVED - CLERK_KEY_SET_THREADS
        assert database.waiters_limit == left
        assert database.role_waiters_limits == {API_ROLE: left - 3, WORKER_ROLE: left - 5}
    finally:
        container.close()


@pytest.mark.parametrize(
    ("overrides", "reserved"),
    [
        ({"clerk_max_concurrent_reads": 16}, reserved(clerk_max_concurrent_reads=16)),
        ({"database_worker_pool_max_size": 10}, reserved(10)),
        ({"billing_max_concurrent_stripe_calls": 7}, reserved(billing_max_concurrent_stripe_calls=7)),  # pack:stripe
        ({"llm_max_concurrent_checks": 9}, reserved(llm_max_concurrent_checks=9)),  # pack:llm
        ({**SMALLEST, "database_pool_max_size": LARGEST_POOL}, SMALLEST_RESERVED),
        (
            {**SMALLEST, **KEY_SET, "database_pool_max_size": LARGEST_POOL_WITH_KEY_SET},
            SMALLEST_RESERVED + CLERK_KEY_SET_THREADS,
        ),
    ],
)
def test_the_app_database_keeps_the_threads_that_bounded_external_work_may_hold(
    overrides: dict[str, Any], reserved: int
) -> None:
    settings = make_settings(**overrides)
    assert reserved_request_threads(settings) == reserved
    container = build_container(settings)
    try:
        database = container.kernel.database
        assert database.waiters_limit == REQUEST_THREADS - settings.database_pool_max_size - reserved
        assert database.waiters_limit >= MIN_WAITER_PLACES
    finally:
        container.close()


@pytest.mark.parametrize(
    ("clerk_settings", "with_jwt_key", "fetches_keys"),
    [
        ({}, False, False),  # APP_ENV=test without Clerk: every token is refused
        ({"clerk_publishable_key": PUBLISHABLE}, False, False),  # likewise, without authorized parties
        (KEY_SET, False, True),
        (KEY_SET, True, False),
    ],
)
def test_key_set_lookups_are_kept_threads_exactly_when_the_verifier_fetches_keys(
    clerk_settings: dict[str, str], with_jwt_key: bool, fetches_keys: bool, jwt_key: str
) -> None:
    settings = make_settings(**clerk_settings, **({"clerk_jwt_key": jwt_key} if with_jwt_key else {}))
    verifier = identity_module._verifier(settings)
    assert (isinstance(verifier, ClerkTokenVerifier) and not verifier._public_key) is fetches_keys
    kept = CLERK_KEY_SET_THREADS if fetches_keys else 0
    assert reserved_request_threads(settings) == DEFAULT_RESERVED + kept


def test_the_threads_kept_for_key_set_lookups_match_the_identity_module_cap() -> None:
    """One fetch, and the requests that may wait for it while a usable key set is cached."""
    assert CLERK_KEY_SET_THREADS == 1 + clerk._JWKS_MAX_WAITERS


def test_reserved_threads_come_out_of_the_shared_waiter_budget() -> None:
    def build(api_pool_size: int = 5, **threads: int) -> Database:
        return Database(
            "postgresql://u:p@127.0.0.1:1/unused",
            api_pool_size=api_pool_size,
            worker_pool_size=3,
            connect_timeout=1,
            statement_timeout_ms=1000,
            **threads,
        )

    assert build().waiters_limit == REQUEST_THREADS - 5  # nothing reserved, as tests that build one directly
    reserved = build(reserved_threads=18)
    assert reserved.waiters_limit == 17
    assert reserved.role_waiters_limits == {API_ROLE: 14, WORKER_ROLE: 12}
    # Each pool keeps at most half of the budget that is left, never half of the threads before reserving.
    larger = build(api_pool_size=14, reserved_threads=18)
    assert larger.waiters_limit == 8
    assert larger.role_waiters_limits == {API_ROLE: 8 - 3, WORKER_ROLE: 8 - 8 // 2}
    assert build(request_threads=10, reserved_threads=9).waiters_limit == 1  # never below one place


def test_settings_that_leave_exactly_the_minimum_are_accepted() -> None:
    settings = make_settings(**AT_THE_LIMIT)
    assert REQUEST_THREADS - settings.database_pool_max_size - reserved_request_threads(settings) == MIN_WAITER_PLACES
    container = build_container(settings)
    try:
        database = container.kernel.database
        assert database.waiters_limit == MIN_WAITER_PLACES
        # The worker pool keeps its 3 places; the request pool, larger, keeps half the budget.
        assert database.role_waiters_limits == {API_ROLE: 8 - 3, WORKER_ROLE: 8 - 8 // 2}
    finally:
        container.close()
    assert make_settings(**SMALLEST, database_pool_max_size=LARGEST_POOL).database_pool_max_size == LARGEST_POOL


@pytest.mark.parametrize(
    "one_more",
    [
        {"database_pool_max_size": AT_THE_LIMIT["database_pool_max_size"] + 1},
        {"database_worker_pool_max_size": 4},  # pack:stripe
        {"llm_max_concurrent_checks": 5},  # pack:llm
        {"billing_max_concurrent_stripe_calls": 5},  # pack:stripe
        {"clerk_max_concurrent_reads": 9},
    ],
)
def test_one_more_thread_for_any_of_them_is_refused_by_name(one_more: dict[str, int]) -> None:
    """Each bound is valid on its own; together they must leave the connection waiters enough threads."""
    with pytest.raises(ConfigError) as excinfo:
        make_settings(**{**AT_THE_LIMIT, **one_more})
    message = str(excinfo.value)
    for name in NAMES:
        assert name in message
    assert f"leave {MIN_WAITER_PLACES - 1} of the {REQUEST_THREADS} request threads" in message
    assert "key-set" not in message


def test_key_set_lookups_leave_less_room_for_the_other_bounds(jwt_key: str) -> None:
    """While keys are fetched from Clerk, the default bulkheads allow a request pool smaller by the threads kept
    for the lookups. With CLERK_JWT_KEY set, nothing is fetched, and they allow AT_THE_LIMIT's."""
    largest = AT_THE_LIMIT["database_pool_max_size"] - CLERK_KEY_SET_THREADS
    assert make_settings(**KEY_SET, database_pool_max_size=largest).database_pool_max_size == largest
    with pytest.raises(ConfigError) as excinfo:
        make_settings(**KEY_SET, database_pool_max_size=largest + 1)
    message = str(excinfo.value)
    for name in NAMES:
        assert name in message
    assert f"{KEY_SET_LOOKUP_MESSAGE} while CLERK_JWT_KEY is empty" in message
    assert f"leave {MIN_WAITER_PLACES - 1} of the {REQUEST_THREADS} request threads" in message
    with_jwt_key = make_settings(**KEY_SET, clerk_jwt_key=jwt_key, **AT_THE_LIMIT)
    assert with_jwt_key.database_pool_max_size == AT_THE_LIMIT["database_pool_max_size"]


# pack:stripe:start
def test_bulkheads_at_their_maximum_cannot_take_every_request_thread() -> None:
    """External work alone would take more threads than the server has: 16 for each bulkhead, and 9
    synchronizations."""
    held = reserved(10, **LARGEST_BULKHEADS)
    assert held > REQUEST_THREADS
    with pytest.raises(ConfigError) as excinfo:
        make_settings(**LARGEST_BULKHEADS, database_worker_pool_max_size=10)
    message = str(excinfo.value)
    assert f"leave 0 of the {REQUEST_THREADS} request threads" in message
    assert f"lower them by {MIN_WAITER_PLACES + 5 + held - REQUEST_THREADS} in total" in message


# pack:stripe:end
def test_an_overdrawn_budget_leaves_no_thread_rather_than_fewer_than_none() -> None:
    """The largest request pool, beside the smallest worker pool, and every bulkhead at its largest would take more
    threads than the server has: the refusal says none are left, and by how much to lower them."""
    pool = 30 - 2  # the pools together have at most 30 connections, the worker pool at least 2
    held = reserved(2, **LARGEST_BULKHEADS)
    assert pool + held > REQUEST_THREADS
    with pytest.raises(ConfigError) as excinfo:
        make_settings(**LARGEST_BULKHEADS, database_pool_max_size=pool, database_worker_pool_max_size=2)
    message = str(excinfo.value)
    assert f"leave 0 of the {REQUEST_THREADS} request threads" in message
    assert f"lower them by {MIN_WAITER_PLACES + pool + held - REQUEST_THREADS} in total" in message
