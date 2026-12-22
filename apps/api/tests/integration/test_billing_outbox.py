"""Billing's outbox event and scheduled job (ADR-0003), moved from test_outbox_jobs.py."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from app.kernel.notices import Notice
from app.modules.billing.domain import SubscriptionStatus
from tests.conftest import Harness, superuser_query
from tests.integration.test_billing import customer_of, event_payload, make_pro, send_webhook, snapshot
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


def test_reconcile_billing_job_reports_without_applying_by_default(cron: Harness) -> None:
    customer = make_pro(cron, "user_a")
    cron.billing.set_subscriptions(customer, [snapshot(customer, SubscriptionStatus.PAST_DUE)])
    r = cron.client.get("/api/v1/jobs/reconcile-billing", headers={"Authorization": f"Bearer {CRON_SECRET}"})
    assert r.json()["summary"] == {"customers": 1, "divergences": 1, "unlinked": 0, "rejected": 0, "applied": False}
    status = superuser_query(cron.database_url, "SELECT status FROM app.subscriptions")[0][0]
    assert status == "active"
