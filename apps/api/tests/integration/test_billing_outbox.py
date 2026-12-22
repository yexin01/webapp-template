"""Billing's outbox event and scheduled job (ADR-0003), moved from test_outbox_jobs.py."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from typing import Any

import pytest

from app.kernel.notices import Notice
from app.modules.billing.domain import SubscriptionStatus
from tests.conftest import Harness, superuser_query
from tests.integration.test_billing import FUTURE, customer_of, event_payload, make_pro, send_webhook, snapshot
from tests.integration.test_outbox_jobs import CRON_SECRET, cron_fixture, outbox_rows  # noqa: F401

pytestmark = pytest.mark.db


def test_billing_sync_emits_entitlement_change_once(harness: Harness) -> None:
    customer = make_pro(harness, "user_a")
    rows = [r for r in outbox_rows(harness) if r[0] == "billing.entitlement_changed"]
    assert [(r[1], r[3]["plan"]) for r in rows] == [("processed", "pro")]
    assert ("plan_changed", {"plan": "pro"}) in [(e, p) for _, e, p in harness.analytics.events]

    # A duplicate or no-op sync changes nothing, so no new event.
    assert send_webhook(harness, event_payload(customer)).json()["status"] == "processed"
    assert len([r for r in outbox_rows(harness) if r[0] == "billing.entitlement_changed"]) == 1

    harness.billing.set_subscriptions(customer, [snapshot(customer, SubscriptionStatus.CANCELED)])
    assert send_webhook(harness, event_payload(customer)).json()["status"] == "processed"
    plans = [r[3]["plan"] for r in outbox_rows(harness) if r[0] == "billing.entitlement_changed"]
    assert plans == ["pro", "free"]
    assert customer_of(harness, "user_a") == customer


def test_a_change_of_plan_tells_the_user_once_for_each_change(make_harness: Callable[..., Harness]) -> None:
    """NTF-02: billing says it through the kernel's port, whatever is behind it. The key is the event's, so that a
    delivery that happens twice is one notice."""
    told: list[Notice] = []

    class Recording:
        def notify(self, notice: Notice) -> None:
            told.append(notice)

    harness = make_harness(notifier=Recording())
    customer = make_pro(harness, "user_a")
    harness.clock.advance(seconds=1)  # the two events are read in the order they were recorded
    harness.billing.set_subscriptions(customer, [snapshot(customer, SubscriptionStatus.CANCELED)])
    assert send_webhook(harness, event_payload(customer)).json()["status"] == "processed"

    events = superuser_query(
        harness.database_url,
        "SELECT id, payload->>'user_id' FROM app.outbox WHERE event_type = 'billing.entitlement_changed' "
        "ORDER BY occurred_at",
    )
    assert [(str(n.user_id), n.kind, n.title, n.link, n.org_id, n.key) for n in told] == [
        (user, "billing.plan_changed", f"Your plan is now {plan}", "/billing", None, f"billing.plan_changed:{event}")
        for (event, user), plan in zip(events, ("Pro", "Free"), strict=True)
    ]
    assert all(notice.body for notice in told)
    kinds = {kind.name: kind.label for kind in harness.container.kernel.notice_kinds.all()}
    assert kinds["billing.plan_changed"] == "Changes of your plan"


def synced(h: Harness, customer: str, status: SubscriptionStatus = SubscriptionStatus.ACTIVE, **row: Any) -> None:
    """Stripe holds the customer's subscription as given, and its webhook arrives."""
    h.billing.set_subscriptions(customer, [snapshot(customer, status, **row)])
    assert send_webhook(h, event_payload(customer)).json()["status"] == "processed"


def plans_recorded(h: Harness) -> list[str]:
    return [row[3]["plan"] for row in outbox_rows(h) if row[0] == "billing.entitlement_changed"]


SCHEDULED_ENDS = pytest.mark.parametrize(
    "scheduled", [{"cancel_at_period_end": True}, {"cancel_at": FUTURE}], ids=["at the period's end", "on a date"]
)


@SCHEDULED_ENDS
def test_a_cancellation_that_takes_effect_is_one_change_of_plan(harness: Harness, scheduled: dict[str, Any]) -> None:
    """BILL-15: nothing happens at the date itself. The first synchronization after it compares the plan with the one
    stored when the rows were last synchronized, so the end that passed since is a change."""
    customer = make_pro(harness, "user_a")
    synced(harness, customer, **scheduled)
    assert plans_recorded(harness) == ["pro"]

    harness.clock.advance(days=31)
    synced(harness, customer, SubscriptionStatus.CANCELED, ended_at=FUTURE, **scheduled)

    assert plans_recorded(harness) == ["pro", "free"]


@SCHEDULED_ENDS
def test_an_end_found_before_stripe_deletes_the_subscription_is_announced_once(
    harness: Harness, scheduled: dict[str, Any]
) -> None:
    customer = make_pro(harness, "user_a")
    synced(harness, customer, **scheduled)
    harness.clock.advance(days=31)

    synced(harness, customer, **scheduled)  # Stripe still calls it active: the date passed, the deletion is not here
    assert plans_recorded(harness) == ["pro", "free"]
    harness.clock.advance(minutes=5)
    synced(harness, customer, SubscriptionStatus.CANCELED, ended_at=FUTURE, **scheduled)

    assert plans_recorded(harness) == ["pro", "free"]


def test_a_renewal_is_no_change_of_plan(harness: Harness) -> None:
    customer = make_pro(harness, "user_a")
    harness.clock.advance(days=31)

    synced(harness, customer, current_period_end=FUTURE + timedelta(days=31))

    assert plans_recorded(harness) == ["pro"]


def test_a_plan_notice_that_is_no_longer_true_is_not_sent(make_harness: Callable[..., Harness]) -> None:
    """NTF-02: a delivery that is retried after the plan changed again would put the old plan on top."""
    told: list[str] = []
    down = [True]

    class Recording:
        def notify(self, notice: Notice) -> None:
            if down[0] and notice.title == "Your plan is now Free":
                raise RuntimeError("the store of notices is down")
            told.append(notice.title)

    harness = make_harness(notifier=Recording())
    customer = make_pro(harness, "user_a")
    harness.clock.advance(seconds=1)
    synced(harness, customer, SubscriptionStatus.CANCELED)  # Free is recorded, and its notice fails
    harness.clock.advance(seconds=1)
    synced(harness, customer)  # Pro again before the retry

    down[0] = False
    harness.clock.advance(minutes=5)
    harness.container.kernel.outbox.drain()

    assert told == ["Your plan is now Pro", "Your plan is now Pro"]
    assert [row[1] for row in outbox_rows(harness) if row[0] == "billing.entitlement_changed"] == ["processed"] * 3


def test_reconcile_billing_job_reports_without_applying_by_default(cron: Harness) -> None:
    customer = make_pro(cron, "user_a")
    cron.billing.set_subscriptions(customer, [snapshot(customer, SubscriptionStatus.PAST_DUE)])
    r = cron.client.get("/api/v1/jobs/reconcile-billing", headers={"Authorization": f"Bearer {CRON_SECRET}"})
    assert r.json()["summary"] == {"customers": 1, "divergences": 1, "unlinked": 0, "rejected": 0, "applied": False}
    status = superuser_query(cron.database_url, "SELECT status FROM app.subscriptions")[0][0]
    assert status == "active"
