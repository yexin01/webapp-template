"""The replay window of the Stripe webhook is 300 seconds (SEC-13, BILL-08, T-07).

The signature covers the timestamp, so a captured delivery stays valid for exactly as long as the window is open.
``test_stripe_webhooks.py`` signs an hour back, which every window below an hour refuses alike. Here the clock is fixed,
and these two stand on the last second inside the window and the first outside it, so any other window fails one of them.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time

import pytest

from app.kernel.errors import WebhookSignatureError
from app.modules.billing.adapters.stripe import StripeWebhookVerifier

SECRET = "whsec_test_only_webhook_windows_0000000000"
PAYLOAD = json.dumps(
    {
        "id": "evt_window",
        "object": "event",
        "type": "customer.subscription.updated",
        "created": 1_780_000_000,
        "data": {"object": {"id": "sub_1", "object": "subscription", "customer": "cus_1"}},
    }
).encode()


# The second the clock stands at. Stripe's SDK reads ``time.time()`` when it checks the window.
NOW = 1_780_000_000


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(time, "time", lambda: float(NOW))


def sign(payload: bytes, timestamp: int, secret: str = SECRET) -> str:
    sig = hmac.new(secret.encode(), f"{timestamp}.".encode() + payload, hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={sig}"


def test_a_delivery_signed_300_seconds_ago_is_accepted() -> None:
    """Inside the window: refusing it would drop a real delivery that was queued for a few minutes."""
    event = StripeWebhookVerifier(SECRET).verify(PAYLOAD, sign(PAYLOAD, NOW - 300))
    assert event.event_id == "evt_window"


def test_a_delivery_signed_301_seconds_ago_is_a_replay() -> None:
    """Outside the window: a correct signature of a delivery this old is refused, whatever else is right about it."""
    with pytest.raises(WebhookSignatureError):
        StripeWebhookVerifier(SECRET).verify(PAYLOAD, sign(PAYLOAD, NOW - 301))
