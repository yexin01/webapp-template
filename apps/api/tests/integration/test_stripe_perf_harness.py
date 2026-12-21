"""perf/'s PERF-06 oracle, and the customers its dataset seeds and k6 addresses (moved from test_perf_harness.py).

The PERF-06 oracle must tell exactly-once processing from reprocessing. The
webhook ledger alone cannot: a duplicate delivery that runs the
synchronization again leaves the same final row (status and attempts). The
harness therefore also counts Stripe re-reads. These tests drive the harness's
own ``seed``, ``build_app``, and ``webhook_report`` with concurrent duplicate
deliveries, in this suite's throwaway database (never ``app_perf``). Stripe is
the harness's in-memory mock, ``app.state.providers["billing_provider"]``.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import time
from collections import Counter
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from types import ModuleType
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.kernel.webhooks import EventStatus
from app.modules.billing.adapters.repository import PgBillingRepository
from tests.integration.test_perf_harness import ORGS, USERS, _node, perf_server_fixture  # noqa: F401

# USERS: PERF-06's four customers are cus_perf0001, cus_perf0003, ...
EVENTS = 12
COPIES = 3  # concurrent deliveries of each event, as PERF-06 sends them
EVENTS_PER_CUSTOMER = 2  # distinct events that contend for one customer's lock
# One sync slot per copy (slots = worker pool - 1), so the copies of an event
# reach the ledger row together instead of queueing for admission.
WORKER_POOL = COPIES + 1


@pytest.fixture
def harness(perf_server: ModuleType, db: str) -> Iterator[tuple[TestClient, Any]]:
    perf_server.seed(db, USERS, ORGS, 1)
    app = perf_server.build_app(db, USERS, ORGS, 4, worker_pool_size=WORKER_POOL)
    yield TestClient(app, raise_server_exceptions=False), app.state.providers["billing_provider"]
    app.state.container.close()


@pytest.fixture(scope="module")
def k6_customers() -> list[str]:
    """The customer of each group of EVENTS_PER_CUSTOMER events, as perf/k6/scenarios.js chooses it."""
    groups = list(range(math.ceil(EVENTS / EVENTS_PER_CUSTOMER)))
    return list(_node("dataset.mjs", "args[0].map((g) => m.customerFor(g, args[1]))", groups, USERS))


def _payload(n: int, customers: list[str]) -> bytes:
    """The event perf/k6/scenarios.js sends for event ``n``."""
    customer = customers[n // EVENTS_PER_CUSTOMER]
    return json.dumps(
        {
            "id": f"evt_perf_{n:05d}",
            "object": "event",
            "type": "customer.subscription.updated",
            "created": int(time.time()),
            "data": {"object": {"id": f"sub_{customer[4:]}", "object": "subscription", "customer": customer}},
        }
    ).encode()


def _deliver_all(perf_server: ModuleType, client: TestClient, customers: list[str]) -> Counter[tuple[int, Any]]:
    """Every event COPIES times, consecutive copies at once. A 503 is retried, as Stripe would.

    Counts (HTTP status, ledger status in the body) per delivery.
    """
    secret = perf_server.WEBHOOK_SECRET.encode()

    def deliver(iteration: int) -> tuple[int, Any]:
        payload = _payload(iteration // COPIES, customers)
        for _ in range(20):
            stamp = int(time.time())
            digest = hmac.new(secret, f"{stamp}.".encode() + payload, hashlib.sha256).hexdigest()
            response = client.post(
                "/api/v1/webhooks/stripe",
                content=payload,
                headers={"Content-Type": "application/json", "Stripe-Signature": f"t={stamp},v1={digest}"},
            )
            if response.status_code != 503:
                return int(response.status_code), response.json().get("status")
            time.sleep(0.05)
        return 503, None

    with ThreadPoolExecutor(max_workers=2 * COPIES) as pool:
        return Counter(pool.map(deliver, range(EVENTS * COPIES)))


def test_k6_addresses_the_customers_the_server_seeds(perf_server: ModuleType) -> None:
    """perf/k6/dataset.mjs names perf/server.py's customers and the users it makes Pro, past the padding width too."""
    users, orgs = 10_002, 1_001
    indexes = [0, 1, 2, 999, 1_000, 1_001, 9_999, 10_000, 10_001]
    k6_users = _node("dataset.mjs", "args[0].map((i) => m.syntheticUser(i, args[1]))", indexes, orgs)
    for i, user in zip(indexes, k6_users, strict=True):
        assert user["pro"] is (i % 2 == 0)  # seed() gives the even-numbered users a subscription
    # PERF-06 cycles through the odd-numbered users' customers, which have no subscription.
    groups = [0, 1, 4_999, 5_000, 5_001]
    customers = _node("dataset.mjs", "args[0].map((g) => m.customerFor(g, args[1]))", groups, users)
    assert customers == [perf_server.customer_id(i) for i in (1, 3, 9_999, 10_001, 1)]


@pytest.mark.db
def test_concurrent_duplicates_resync_each_event_exactly_once(
    perf_server: ModuleType, harness: tuple[TestClient, Any], db: str, k6_customers: list[str]
) -> None:
    client, billing = harness
    assert _deliver_all(perf_server, client, k6_customers) == {(200, "processed"): EVENTS * COPIES}
    report = perf_server.webhook_report(db, billing)
    assert report["billing_events"] == {"processed": {"events": EVENTS, "claims": EVENTS * COPIES}}
    assert report["stripe_resyncs"] == EVENTS
    assert report["stripe_calls"] == {"list_customer_subscriptions": EVENTS}
    assert report["exactly_once"] is True


@pytest.mark.db
def test_a_deployed_mock_with_no_stripe_state_still_processes_every_delivery(
    perf_server: ModuleType, db: str, monkeypatch: pytest.MonkeyPatch, k6_customers: list[str]
) -> None:
    """A preview with mocked billing starts with an empty Stripe mock that nothing can fill.

    PERF-06's customers must not need it: a stored subscription that is not
    final would be re-read by its ID, rejected by the empty mock, and every
    delivery would come back needs_reconciliation.
    """
    monkeypatch.setattr(perf_server.InMemoryBillingProvider, "set_subscriptions", lambda *_: None)
    perf_server.seed(db, USERS, ORGS, 1)
    app = perf_server.build_app(db, USERS, ORGS, 4, worker_pool_size=WORKER_POOL)
    billing = app.state.providers["billing_provider"]
    try:
        delivered = _deliver_all(perf_server, TestClient(app, raise_server_exceptions=False), k6_customers)
    finally:
        app.state.container.close()
    assert delivered == {(200, "processed"): EVENTS * COPIES}
    assert perf_server.webhook_report(db, billing)["exactly_once"] is True


@pytest.mark.db
def test_reprocessed_duplicates_are_reported_although_the_ledger_looks_identical(
    perf_server: ModuleType,
    harness: tuple[TestClient, Any],
    db: str,
    monkeypatch: pytest.MonkeyPatch,
    k6_customers: list[str],
) -> None:
    """Control: a ledger claim that never sees the earlier delivery must fail the report."""
    claim = PgBillingRepository.claim_billing_event

    def forgetful_claim(self: PgBillingRepository, event: Any) -> EventStatus:
        claim(self, event)
        return EventStatus.RECEIVED

    monkeypatch.setattr(PgBillingRepository, "claim_billing_event", forgetful_claim)
    client, billing = harness
    assert _deliver_all(perf_server, client, k6_customers) == {(200, "processed"): EVENTS * COPIES}
    report = perf_server.webhook_report(db, billing)
    # Exactly what the correct run leaves behind ...
    assert report["billing_events"] == {"processed": {"events": EVENTS, "claims": EVENTS * COPIES}}
    # ... but every copy re-synchronized.
    assert report["stripe_resyncs"] == EVENTS * COPIES
    assert report["exactly_once"] is False
