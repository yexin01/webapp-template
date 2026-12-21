"""The Stripe SDK's retry delay in the tests (moved from test_shared_test_helpers.py).

It used to make tests wait for nothing. These pin what removed the wait, with no bound on elapsed time: that would
depend on the machine.
"""

from __future__ import annotations

import pytest
import stripe

from app.kernel.errors import DependencyUnavailableError
from app.modules.billing.adapters.stripe import StripeBillingProvider
from app.modules.billing.domain import PlanKey, PriceCatalog
from tests.stub_server import stub_server

# What the SDK ships, read when this file is imported: before the fixture that removes the delay for a test runs.
SDK_INITIAL_DELAY = stripe.HTTPClient.INITIAL_DELAY
CATALOG = PriceCatalog({PlanKey.PRO_MONTHLY: "price_m", PlanKey.PRO_YEARLY: "price_y"}, "prod_pro")
FAKE_KEY = "sk_test_" + "0" * 24


def test_the_stripe_sdk_retries_without_waiting_between_tries() -> None:
    """The SDK sleeps between a request's retries (``INITIAL_DELAY``, 0.5 s and doubling): against a loopback stub that
    is lost time. The retries themselves stay."""
    assert stripe.HTTPClient.INITIAL_DELAY == 0
    outage = {"error": {"type": "api_error", "message": "Stripe could not answer"}}
    with stub_server(lambda req: (500, outage)) as stub:
        provider = StripeBillingProvider(secret_key=FAKE_KEY, catalog=CATALOG, api_base=stub.url)
        with pytest.raises(DependencyUnavailableError):
            provider.list_customer_subscriptions("cus_1")
    assert len(stub.requests) == 3  # a server error is retried at most twice


@pytest.mark.sandbox
def test_the_sandbox_suite_keeps_the_sdks_own_delay() -> None:
    """The suite that talks to Stripe itself keeps the SDK's backoff: a real API is not asked again at once."""
    assert SDK_INITIAL_DELAY > 0
    assert stripe.HTTPClient.INITIAL_DELAY == SDK_INITIAL_DELAY
