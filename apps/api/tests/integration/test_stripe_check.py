"""The Stripe check, on the /integrations page and in ``app.cli diagnose``: the Pro prices, the Customer Portal and
the key's access to subscriptions, against the in-memory billing provider (moved from test_diagnostics.py and
test_diagnostics_cli.py, whose fixtures stock it)."""

from __future__ import annotations

import io
from collections.abc import Callable
from typing import Any

import pytest

from app import doctor
from app.kernel.errors import ForbiddenError, ProviderRejectedError
from app.modules.billing.domain import PortalConfiguration
from tests.conftest import PRICE_MONTHLY, PRICE_YEARLY, PRODUCT_PRO, Harness
from tests.integration.test_diagnostics import (
    SECRETS,
    _portal,
    _price,
    check,
    sandbox_fixture,  # noqa: F401 - the fixture "sandbox"
)
from tests.integration.test_diagnostics_cli import (
    FIXED,
    assert_no_secret,
    sandbox_container_fixture,  # noqa: F401 - "sandbox_container"
)

pytestmark = pytest.mark.db


def test_billing_check_verifies_both_prices(sandbox: Callable[..., Harness]) -> None:
    h = sandbox()
    body = check(h, "billing")
    assert body["outcome"] == "passed", body
    assert "monthly (month, eur)" in body["summary"]
    assert "yearly (year, eur)" in body["summary"]


@pytest.mark.parametrize(
    ("monthly", "expected"),
    [
        ({"recurring_interval": "year"}, "bills every year, expected every month"),
        ({"active": False}, "archived"),
        ({"livemode": True}, "belongs to live mode"),
        ({"currency": "usd"}, "different currencies"),
    ],
)
def test_billing_check_flags_misconfigured_prices(
    sandbox: Callable[..., Harness], monthly: dict[str, Any], expected: str
) -> None:
    h = sandbox()
    h.billing.set_price(_price(PRICE_MONTHLY, "month", **monthly))
    body = check(h, "billing")
    assert body["outcome"] == "failed"
    assert body["error_code"] == "price_mismatch"
    assert expected in body["summary"]


def test_billing_check_names_the_product_a_price_belongs_to_when_it_is_not_the_pro_product(
    sandbox: Callable[..., Harness],
) -> None:
    """The owner can copy the product ID from the message into STRIPE_PRODUCT_PRO."""
    h = sandbox()
    h.billing.set_price(_price(PRICE_MONTHLY, "month", product_id="prod_other"))
    body = check(h, "billing")
    assert body["outcome"] == "failed"
    assert body["error_code"] == "price_mismatch"
    assert f"Monthly price belongs to product prod_other, but STRIPE_PRODUCT_PRO is {PRODUCT_PRO}" in body["summary"]
    assert "Yearly price belongs to" not in body["summary"]


def test_billing_check_names_each_price_that_belongs_to_another_product(sandbox: Callable[..., Harness]) -> None:
    h = sandbox()
    h.billing.set_price(_price(PRICE_MONTHLY, "month", product_id="prod_a"))
    h.billing.set_price(_price(PRICE_YEARLY, "year", product_id=None))
    summary = check(h, "billing")["summary"]
    assert f"Monthly price belongs to product prod_a, but STRIPE_PRODUCT_PRO is {PRODUCT_PRO}" in summary
    assert f"Yearly price belongs to product ?, but STRIPE_PRODUCT_PRO is {PRODUCT_PRO}" in summary


def test_billing_check_passes_with_the_portal_verified_and_the_webhook_not_checked(
    sandbox: Callable[..., Harness],
) -> None:
    h = sandbox()
    body = check(h, "billing")
    assert body["outcome"] == "passed", body
    assert "Customer Portal default configuration matches DEC-010" in body["summary"]
    assert "Webhook endpoint and signing secret: not checked" in body["summary"]
    assert "describe_portal" in h.billing.calls


@pytest.mark.parametrize(
    ("portal", "expected"),
    [
        (None, "no default Customer Portal configuration"),
        (_portal(payment_method_update=False), "update their payment method"),
        (_portal(invoice_history=False), "invoice history"),
        (_portal(cancel_mode="immediately"), "cancels immediately"),
        (_portal(cancel_enabled=False), "does not let customers cancel"),
        (_portal(switch_enabled=False), "switch between the Pro prices"),
        (_portal(switch_prices=frozenset({PRICE_MONTHLY})), f"cannot switch to the pro_yearly price {PRICE_YEARLY}"),
        (
            _portal(switch_prices=frozenset({PRICE_MONTHLY, PRICE_YEARLY, "price_extra"})),
            "also offers price_extra, which checkout does not sell",
        ),
    ],
)
def test_billing_check_flags_a_portal_that_departs_from_the_policy(
    sandbox: Callable[..., Harness], portal: PortalConfiguration | None, expected: str
) -> None:
    h = sandbox()
    h.billing.set_portal(portal)
    body = check(h, "billing")
    assert body["outcome"] == "failed"
    assert body["error_code"] == "portal_mismatch"
    assert expected in body["summary"]


def test_billing_check_reports_prices_and_portal_together(sandbox: Callable[..., Harness]) -> None:
    h = sandbox()
    h.billing.set_price(_price(PRICE_MONTHLY, "month", active=False))
    h.billing.set_portal(_portal(invoice_history=False))
    body = check(h, "billing")
    assert body["error_code"] == "price_mismatch"
    assert "archived" in body["summary"]
    assert "invoice history" in body["summary"]


def test_billing_check_says_so_when_the_key_cannot_read_the_portal(sandbox: Callable[..., Harness]) -> None:
    """A restricted key without portal access still verifies the prices; the portal is reported as not checked."""
    h = sandbox()
    h.billing.set_portal(ForbiddenError("The Stripe API key cannot read Customer Portal configurations."))
    body = check(h, "billing")
    assert body["outcome"] == "passed"
    assert "Customer Portal: not checked" in body["summary"]


def test_billing_check_reads_subscriptions_and_says_so(sandbox: Callable[..., Harness]) -> None:
    h = sandbox()
    body = check(h, "billing")
    assert body["outcome"] == "passed", body
    assert "Subscriptions readable" in body["summary"]
    assert "check_subscriptions_readable" in h.billing.calls


def test_billing_check_says_it_does_not_test_write_access_to_subscriptions(sandbox: Callable[..., Harness]) -> None:
    """A key that reads subscriptions passes, and ending a deleted user's subscription needs more: a PASS that said
    nothing would let the first deletion be where a missing permission is found (BILL-16)."""
    h = sandbox()
    body = check(h, "billing")
    assert body["outcome"] == "passed", body
    assert (
        "Write access to Subscriptions, which BILLING_ON_USER_DELETED needs to end a deleted user's subscription, "
        "is not checked." in body["summary"]
    )
    written = [call for call in h.billing.calls if call.startswith(("cancel_", "expire_"))]
    assert written == [], "the check wrote to Stripe"


def test_billing_check_fails_when_the_key_cannot_read_subscriptions(sandbox: Callable[..., Harness]) -> None:
    """A restricted key can retrieve prices and still fail every synchronization (503): found here, not by a user."""
    h = sandbox()
    h.billing.refuse_subscriptions_access(ForbiddenError("The Stripe API key cannot read Subscriptions."))
    body = check(h, "billing")
    assert body["outcome"] == "failed"
    assert body["error_code"] == "permission_denied"
    assert "cannot read Subscriptions" in body["summary"]
    assert "Subscriptions readable" not in body["summary"]


def test_billing_check_reports_a_missing_permission_with_the_price_and_portal_problems(
    sandbox: Callable[..., Harness],
) -> None:
    h = sandbox()
    h.billing.refuse_subscriptions_access(ForbiddenError())
    h.billing.set_price(_price(PRICE_MONTHLY, "month", active=False))
    h.billing.set_portal(_portal(invoice_history=False))
    body = check(h, "billing")
    assert body["error_code"] == "price_mismatch"  # the first kind of problem names the failure
    for expected in ("archived", "invoice history", "cannot read Subscriptions"):
        assert expected in body["summary"]


def test_billing_check_reports_unknown_price(sandbox: Callable[..., Harness]) -> None:
    h = sandbox({"stripe_price_pro_yearly": "price_missing"})
    body = check(h, "billing")
    assert body["outcome"] == "failed"
    assert body["error_code"] == "invalid_request"


def test_a_failed_check_is_reported_and_fails_the_run(sandbox_container: Callable[..., Harness]) -> None:
    h = sandbox_container()
    h.billing.set_price(_price(PRICE_MONTHLY, "year"))  # bills yearly, expected monthly
    out = io.StringIO()
    assert doctor.run_diagnose(h.container, send_test_events=False, out=out, **FIXED) == 1
    text = out.getvalue()
    assert "FAIL     Stripe" in text
    assert "error code: price_mismatch" in text
    assert "Fix the FAIL lines above" in text


def test_a_failed_check_reports_its_public_message_and_not_the_key_its_provider_rejected(
    sandbox_container: Callable[..., Harness],
) -> None:
    """Stripe's own error can carry the key it refused. The adapter replaces it with a fixed message and keeps the
    original as the cause; the report prints the message only."""
    h = sandbox_container()
    rejected = ProviderRejectedError("Billing is not configured correctly for this Stripe account.")
    rejected.__cause__ = RuntimeError(f"Invalid API Key provided: {SECRETS['stripe_secret_key']}")
    h.billing.fail_with = lambda: rejected
    out = io.StringIO()
    assert doctor.run_diagnose(h.container, send_test_events=True, out=out, **FIXED) == 1
    text = out.getvalue()
    assert "FAIL     Stripe" in text
    assert "Billing is not configured correctly for this Stripe account." in text
    assert "error code: not_configured" in text
    assert_no_secret(text)
