"""Stripe's adapter: webhook signatures and the subscription mapping (moved from test_adapters.py)."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
from typing import Any

import pytest

from app.kernel.errors import InvalidRequestError, WebhookSignatureError
from app.modules.billing.adapters.stripe import StripeWebhookVerifier, to_snapshot
from app.modules.billing.domain import PlanKey, PriceCatalog

SECRET = "whsec_test_only_not_a_real_secret_000000"
PRODUCT = "prod_pro"
CATALOG = PriceCatalog({PlanKey.PRO_MONTHLY: "price_m", PlanKey.PRO_YEARLY: "price_y"}, PRODUCT)


def sign(payload: bytes, secret: str = SECRET, timestamp: int | None = None) -> str:
    ts = timestamp if timestamp is not None else int(time.time())
    sig = hmac.new(secret.encode(), f"{ts}.".encode() + payload, hashlib.sha256).hexdigest()
    return f"t={ts},v1={sig}"


def event(event_type: str = "customer.subscription.updated", customer: str = "cus_1") -> bytes:
    return json.dumps(
        {
            "id": "evt_1",
            "object": "event",
            "type": event_type,
            "created": 1_780_000_000,
            "data": {"object": {"id": "sub_1", "object": "subscription", "customer": customer}},
        }
    ).encode()


THIN = json.dumps(
    {
        "id": "evt_thin",
        "object": "v2.core.event",
        "type": "v1.customer.subscription.updated",
        "created": "2026-10-30T10:00:00.000Z",
        "related_object": {"id": "sub_1", "type": "subscription", "url": "/v1/subscriptions/sub_1"},
    }
).encode()


class TestStripeWebhookVerifier:
    def test_valid_signature(self) -> None:
        payload = event()
        parsed = StripeWebhookVerifier(SECRET).verify(payload, sign(payload))
        assert parsed.event_id == "evt_1"
        assert parsed.customer_id == "cus_1"

    def test_customer_event_uses_object_id(self) -> None:
        payload = json.dumps(
            {
                "id": "evt_2",
                "object": "event",
                "type": "customer.updated",
                "created": 1,
                "data": {"object": {"id": "cus_9", "object": "customer"}},
            }
        ).encode()
        assert StripeWebhookVerifier(SECRET).verify(payload, sign(payload)).customer_id == "cus_9"

    @pytest.mark.parametrize(
        "header_factory",
        [
            lambda p: None,
            lambda p: "",
            lambda p: sign(p, secret="whsec_wrong_secret_000000000000"),
            lambda p: sign(p, timestamp=int(time.time()) - 3600),  # replay outside tolerance
            lambda p: sign(p + b" "),  # body altered after signing
            lambda p: "t=1,v1=deadbeef",
        ],
    )
    def test_invalid_signatures(self, header_factory: Any) -> None:
        payload = event()
        with pytest.raises(WebhookSignatureError):
            StripeWebhookVerifier(SECRET).verify(payload, header_factory(payload))

    @pytest.mark.parametrize(
        "header_factory",
        [
            lambda p: f"t={int(time.time())},v1=" + "é" * 64,
            # after a signature that is only wrong:
            lambda p: sign(p, secret="whsec_wrong_secret_000000000000") + ",v1=é",
            # the rest of Latin-1, C1 controls and ÿ:
            lambda p: f"t={int(time.time())},v1=\x80\x9f\xff",
        ],
        ids=["a signature of non-ASCII text", "a second signature of non-ASCII text", "bytes 0x80 to 0xFF"],
    )
    def test_a_signature_header_that_is_not_ascii_is_a_forgery_not_a_crash(
        self, header_factory: Any, caplog: pytest.LogCaptureFixture
    ) -> None:
        """BILL-08, SEC-13: Starlette decodes header bytes as Latin-1, so any byte reaches the verifier, and the SDK compares
        signatures with hmac.compare_digest, which raises TypeError for text that is not ASCII: a 500 and an error log for
        anyone who sends the header. It is refused like any other forgery: a warning, never the header."""
        payload = event()
        header = header_factory(payload)
        with caplog.at_level(logging.WARNING), pytest.raises(WebhookSignatureError):
            StripeWebhookVerifier(SECRET).verify(payload, header)
        [record] = [r for r in caplog.records if r.name == "app.modules.billing.adapters.stripe"]
        assert (record.levelno, record.getMessage(), record.reason) == (  # type: ignore[attr-defined]
            logging.WARNING,
            "stripe_webhook_rejected",
            "malformed_signature",
        )
        assert not any(header in str(value) for value in vars(record).values())  # never the header

    def test_a_signed_thin_payload_is_named_not_called_forged(self, caplog: pytest.LogCaptureFixture) -> None:
        """A destination created with the Thin payload format delivers v2 notifications this API cannot read."""
        payload = THIN
        with caplog.at_level(logging.WARNING), pytest.raises(InvalidRequestError, match="Snapshot") as caught:
            StripeWebhookVerifier(SECRET).verify(payload, sign(payload))
        assert not isinstance(caught.value, WebhookSignatureError)
        [record] = [r for r in caplog.records if r.name == "app.modules.billing.adapters.stripe"]
        assert (record.levelno, record.getMessage()) == (logging.ERROR, "stripe_webhook_unsupported_payload")
        assert (record.object, record.event_type) == ("v2.core.event", "v1.customer.subscription.updated")  # type: ignore[attr-defined]
        assert "evt_thin" not in caplog.text  # never the body

    @pytest.mark.parametrize(
        "header_factory",
        [
            lambda p: None,
            lambda p: sign(p, secret="whsec_wrong_secret_000000000000"),
            lambda p: sign(p, timestamp=int(time.time()) - 3600),
            lambda p: sign(p + b" "),
        ],
    )
    def test_a_thin_payload_without_a_valid_signature_is_still_a_forgery(
        self, header_factory: Any, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING), pytest.raises(WebhookSignatureError):
            StripeWebhookVerifier(SECRET).verify(THIN, header_factory(THIN))
        assert [r.levelno for r in caplog.records] == [logging.WARNING]  # anyone can send these, so never an error

    @pytest.mark.parametrize("body", [b"not json", b"[1]", b'"event"', b"{}", b'{"object": "list"}'])
    def test_a_signed_body_that_is_not_an_event_is_unsupported(self, body: bytes) -> None:
        with pytest.raises(InvalidRequestError, match="Snapshot"):
            StripeWebhookVerifier(SECRET).verify(body, sign(body))


class TestSubscriptionMapping:
    def raw(self, **kw: Any) -> dict[str, Any]:
        base: dict[str, Any] = {
            "id": "sub_1",
            "customer": "cus_1",
            "status": "active",
            "cancel_at_period_end": False,
            "cancel_at": None,
            "ended_at": None,
            "items": {"data": [{"price": {"id": "price_y"}, "current_period_end": 1_790_000_000}]},
        }
        base.update(kw)
        return base

    def test_period_end_from_item(self) -> None:
        snap = to_snapshot(self.raw(), CATALOG)
        assert snap.plan_key is PlanKey.PRO_YEARLY
        assert snap.current_period_end is not None
        assert int(snap.current_period_end.timestamp()) == 1_790_000_000

    def test_a_pending_update_changes_nothing_until_stripe_applies_it(self) -> None:
        """Spec 9.5: while a change awaits payment confirmation, entitlement follows the current items, not the pending."""
        pending = {
            "expires_at": 1_790_100_000,
            "subscription_items": [{"price": {"id": "price_other"}, "quantity": 1}],
        }
        current = {"data": [{"price": {"id": "price_m"}, "current_period_end": 1_790_000_000}]}
        snap = to_snapshot(self.raw(items=current, pending_update=pending), CATALOG)
        assert (snap.plan_key, snap.price_id) == (PlanKey.PRO_MONTHLY, "price_m")
        assert snap.current_period_end is not None
        assert int(snap.current_period_end.timestamp()) == 1_790_000_000
        assert snap == to_snapshot(self.raw(items=current), CATALOG)  # the pending update leaves no trace

    def test_unknown_price_is_unknown_plan(self) -> None:
        raw = self.raw(items={"data": [{"price": {"id": "price_other"}, "current_period_end": 1}]})
        assert to_snapshot(raw, CATALOG).plan_key is PlanKey.UNKNOWN

    @pytest.mark.parametrize("status", ["something_new", "", None], ids=["a new one", "empty", "missing"])
    def test_a_status_the_code_does_not_know_is_refused_not_guessed(
        self, status: str | None, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A guess is stored, and a guessed ``incomplete`` took Pro from a customer who was paying. The read is refused as
        any other Stripe rejects, so every caller keeps what is stored, and the status is named in an ERROR
        (ADR-0004 section 27). It replaces the earlier rule, an unknown status mapped to ``incomplete``."""
        with caplog.at_level(logging.ERROR), pytest.raises(InvalidRequestError):
            to_snapshot(self.raw(status=status), CATALOG)
        records = [r for r in caplog.records if r.getMessage() == "stripe_unknown_subscription_status"]
        assert len(records) == 1, "an operator is told of the status at ERROR"
        assert (records[0].levelname, records[0].status, records[0].stripe_subscription_id) == (  # type: ignore[attr-defined]
            "ERROR",
            str(status),
            "sub_1",
        )

    @staticmethod
    def priced(
        price_id: str, product: str | dict[str, Any] | None = PRODUCT, interval: str = "month", count: int | None = 1
    ) -> dict[str, Any]:
        """A subscription item as Stripe returns it: the full price, with its product and recurring terms."""
        recurring = {"interval": interval} if count is None else {"interval": interval, "interval_count": count}
        price = {"id": price_id, "product": product, "recurring": recurring}
        return {"data": [{"price": price, "current_period_end": 1}]}

    def test_an_older_price_of_the_pro_product_keeps_its_plan_but_is_not_sold(self) -> None:
        monthly = self.raw(items=self.priced("price_old"))
        yearly = self.raw(items=self.priced("price_old_y", interval="year"))
        assert to_snapshot(monthly, CATALOG).plan_key is PlanKey.PRO_MONTHLY
        assert to_snapshot(yearly, CATALOG).plan_key is PlanKey.PRO_YEARLY
        assert to_snapshot(monthly, CATALOG).price_id == "price_old"
        assert CATALOG.price_for(PlanKey.PRO_MONTHLY) == "price_m"  # checkout still sells only the current price
        # Without the product a price change drops Pro, which is what the product setting prevents.
        assert to_snapshot(monthly, PriceCatalog(CATALOG.prices)).plan_key is PlanKey.UNKNOWN

    def test_the_product_may_come_expanded(self) -> None:
        raw = self.raw(items=self.priced("price_old", product={"id": PRODUCT, "object": "product"}))
        assert to_snapshot(raw, CATALOG).plan_key is PlanKey.PRO_MONTHLY

    @pytest.mark.parametrize(
        ("product", "interval", "count"),
        [
            ("prod_other", "month", 1),  # another product
            (None, "month", 1),
            (PRODUCT, "week", 1),
            (PRODUCT, "month", 3),  # every three months
            (PRODUCT, "year", 2),
            (PRODUCT, "month", None),  # no interval count: not assumed to be one
        ],
    )
    def test_any_other_price_is_unknown(self, product: str | None, interval: str, count: int | None) -> None:
        raw = self.raw(items=self.priced("price_old", product, interval, count))
        assert to_snapshot(raw, CATALOG).plan_key is PlanKey.UNKNOWN

    def test_a_price_with_no_recurring_terms_is_unknown(self) -> None:
        one_time = {"data": [{"price": {"id": "price_once", "product": PRODUCT, "recurring": None}}]}
        assert to_snapshot(self.raw(items=one_time), CATALOG).plan_key is PlanKey.UNKNOWN

    def test_the_plan_comes_from_the_item_of_the_pro_product(self) -> None:
        addon = {"price": {"id": "price_addon", "product": "prod_addon", "recurring": {"interval": "month"}}}
        older = {
            "price": {"id": "price_old", "product": PRODUCT, "recurring": {"interval": "year", "interval_count": 1}},
            "current_period_end": 1_790_000_000,
        }
        snap = to_snapshot(self.raw(items={"data": [addon, older]}), CATALOG)
        assert (snap.plan_key, snap.price_id) == (PlanKey.PRO_YEARLY, "price_old")
        assert snap.current_period_end is not None
        assert int(snap.current_period_end.timestamp()) == 1_790_000_000

    def test_the_plan_comes_from_the_item_with_a_known_price(self) -> None:
        raw = self.raw(
            items={
                "data": [
                    {"price": {"id": "price_addon"}, "current_period_end": 1},
                    {"price": {"id": "price_y"}, "current_period_end": 1_790_000_000},
                ]
            }
        )
        snap = to_snapshot(raw, CATALOG)
        assert (snap.plan_key, snap.price_id) == (PlanKey.PRO_YEARLY, "price_y")
        assert snap.current_period_end is not None
        assert int(snap.current_period_end.timestamp()) == 1_790_000_000
