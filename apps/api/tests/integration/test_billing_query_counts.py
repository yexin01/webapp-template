"""ARCH-08 for billing: the billing status makes a bounded number of database round trips that does not grow with
the subscription history (moved from test_query_counts.py, whose counter it uses)."""

from __future__ import annotations

import pytest

from app.modules.billing.domain import SubscriptionStatus
from tests.conftest import Harness
from tests.integration.test_billing import event_payload, make_pro, send_webhook, snapshot
from tests.integration.test_query_counts import MAX_ROUND_TRIPS_PER_REQUEST, round_trips_for

pytestmark = pytest.mark.db


def test_billing_status_query_count_is_independent_of_subscription_history(harness: Harness) -> None:
    customer = make_pro(harness, "user_a")
    headers = harness.login("user_a")
    small = round_trips_for(harness, lambda: harness.client.get("/api/v1/billing/status", headers=headers))

    history = [
        snapshot(customer, SubscriptionStatus.CANCELED, stripe_subscription_id=f"sub_old_{i}") for i in range(40)
    ]
    harness.billing.set_subscriptions(customer, [snapshot(customer, SubscriptionStatus.ACTIVE), *history])
    assert send_webhook(harness, event_payload(customer)).json()["status"] == "processed"
    large = round_trips_for(harness, lambda: harness.client.get("/api/v1/billing/status", headers=headers))
    assert large == small
    assert 0 < small <= MAX_ROUND_TRIPS_PER_REQUEST
