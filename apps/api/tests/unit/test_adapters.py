"""Adapter behavior: Stripe mapping, webhook signatures, LLM retries, redaction."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import time
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
import sentry_sdk
from sentry_sdk.envelope import Envelope
from sentry_sdk.integrations.logging import LoggingIntegration
from sentry_sdk.transport import Transport
from svix.webhooks import Webhook

from app.kernel.errors import InvalidRequestError, WebhookSignatureError
from app.kernel.infrastructure.observability import JsonFormatter, scrub_event, sentry_options
from app.kernel.infrastructure.redaction import REDACTED, redact, redact_text
from app.modules.billing.adapters.stripe import StripeWebhookVerifier, to_snapshot
from app.modules.billing.domain import PlanKey, PriceCatalog
from app.modules.identity.adapters.clerk import ClerkWebhookVerifier
from app.modules.llm import adapters as llm_adapters
from app.modules.llm.adapters import AnthropicProvider, MockLLMProvider, OpenAIProvider
from app.modules.llm.module import _provider, build_llm
from tests.conftest import make_settings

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


CLERK_SECRET = "whsec_" + base64.b64encode(b"test-only-clerk-signing-secret!!").decode()


def clerk_headers(payload: bytes, *, secret: str = CLERK_SECRET, timestamp: int | None = None) -> dict[str, str]:
    ts = int(time.time()) if timestamp is None else timestamp
    signature = Webhook(secret).sign("msg_1", datetime.fromtimestamp(ts, UTC), payload.decode())
    return {"svix-id": "msg_1", "svix-timestamp": str(ts), "svix-signature": signature}


class TestClerkWebhookVerifier:
    PAYLOAD = json.dumps({"type": "user.deleted", "data": {"id": "user_x"}, "object": "event"}).encode()

    def test_valid_signature(self) -> None:
        event = ClerkWebhookVerifier(CLERK_SECRET).verify(self.PAYLOAD, clerk_headers(self.PAYLOAD))
        assert (event.event_id, event.event_type, event.data) == ("msg_1", "user.deleted", {"id": "user_x"})

    @pytest.mark.parametrize("age", [3600, 600], ids=["an hour old", "ten minutes old"])
    def test_a_correctly_signed_message_from_the_past_is_a_replay(self, age: int) -> None:
        """SEC-13: the signature covers the timestamp, so a captured delivery stays valid only for svix's five minutes."""
        headers = clerk_headers(self.PAYLOAD, timestamp=int(time.time()) - age)
        with pytest.raises(WebhookSignatureError):
            ClerkWebhookVerifier(CLERK_SECRET).verify(self.PAYLOAD, headers)

    def test_a_message_dated_in_the_future_is_refused(self) -> None:
        headers = clerk_headers(self.PAYLOAD, timestamp=int(time.time()) + 3600)
        with pytest.raises(WebhookSignatureError):
            ClerkWebhookVerifier(CLERK_SECRET).verify(self.PAYLOAD, headers)

    def test_a_message_a_few_minutes_old_is_still_accepted(self) -> None:
        """Deliveries are retried and queued: the window is minutes, not seconds."""
        headers = clerk_headers(self.PAYLOAD, timestamp=int(time.time()) - 240)
        assert ClerkWebhookVerifier(CLERK_SECRET).verify(self.PAYLOAD, headers).event_id == "msg_1"

    @pytest.mark.parametrize(
        "forge",
        [
            lambda p: clerk_headers(
                p, secret="whsec_" + base64.b64encode(b"another-secret-0123456789abcdef!").decode()
            ),
            lambda p: {**clerk_headers(p), "svix-timestamp": str(int(time.time()) - 5)},  # re-dated after signing
            lambda p: {k: v for k, v in clerk_headers(p).items() if k != "svix-signature"},
        ],
        ids=["another secret", "re-dated after signing", "no signature"],
    )
    def test_a_forged_message_is_refused(self, forge: Any) -> None:
        with pytest.raises(WebhookSignatureError):
            ClerkWebhookVerifier(CLERK_SECRET).verify(self.PAYLOAD, forge(self.PAYLOAD))

    def test_a_body_altered_after_signing_is_refused(self) -> None:
        with pytest.raises(WebhookSignatureError):
            ClerkWebhookVerifier(CLERK_SECRET).verify(self.PAYLOAD + b" ", clerk_headers(self.PAYLOAD))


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


class TestLLMProviders:
    def make(self, cls: Any, handler: Any, timeout: float = 30.0, **options: Any) -> Any:
        """A provider whose client answers through ``handler``. It waits for nothing, and its delays are the exact
        exponential ones unless ``options`` say otherwise (``jitter=None`` keeps the provider's own jitter)."""
        options = {"sleep": lambda _s: None, "jitter": lambda delay: delay, **options}
        if options["jitter"] is None:
            del options["jitter"]
        provider = cls(api_key="sk-test-key-not-real-000", model="model-x", timeout_seconds=timeout, **options)
        provider._client = httpx.Client(base_url="https://llm.invalid", transport=httpx.MockTransport(handler))
        return provider

    @pytest.mark.parametrize("cls", [AnthropicProvider, OpenAIProvider])
    def test_success_uses_model_metadata_endpoint(self, cls: Any) -> None:
        seen: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request.url.path)
            return httpx.Response(200, json={"id": "model-x"})

        result = self.make(cls, handler).check()
        assert result.ok
        assert seen == ["/v1/models/model-x"]

    def test_auth_failure_is_not_retried(self) -> None:
        calls = 0

        def handler(_request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(401)

        result = self.make(AnthropicProvider, handler).check()
        assert not result.ok
        assert result.error_code == "auth_failed"
        assert calls == 1

    @pytest.mark.parametrize(
        ("response", "calls", "error"),
        [
            # Retried only with retry guidance short enough to honour (LLM-03).
            (lambda: httpx.Response(503, headers={"retry-after": "1"}), 3, "unavailable"),
            (lambda: httpx.Response(429, headers={"retry-after": "2"}), 3, "rate_limited"),
            (lambda: httpx.Response(429, headers={"retry-after": "60"}), 1, "rate_limited"),
            (lambda: httpx.Response(503), 1, "unavailable"),
            (lambda: httpx.Response(500), 1, "unavailable"),
            (lambda: httpx.Response(404), 1, "invalid_request"),
            # Retry-After takes ASCII digits only: other digits are no guidance, never an error.
            (lambda: httpx.Response(429, headers=[(b"retry-after", b"\xb2")]), 1, "rate_limited"),
            (lambda: httpx.Response(503, headers=[(b"retry-after", "\u0663".encode())]), 1, "unavailable"),
        ],
    )
    def test_retries_only_with_retry_guidance(self, response: Any, calls: int, error: str) -> None:
        seen = 0

        def handler(_request: httpx.Request) -> httpx.Response:
            nonlocal seen
            seen += 1
            return response()

        result = self.make(OpenAIProvider, handler).check()
        assert (seen, result.error_code) == (calls, error)

    def test_retries_fit_inside_the_checks_own_timeout(self) -> None:
        """LLM-03: a retry whose wait cannot fit in LLM_TIMEOUT_SECONDS is not made."""
        timeouts: list[float] = []

        def handler(request: httpx.Request) -> httpx.Response:
            timeouts.append(request.extensions["timeout"]["read"])
            return httpx.Response(429, headers={"retry-after": "2"})

        result = self.make(OpenAIProvider, handler, timeout=1.0).check()
        assert (len(timeouts), result.error_code) == (1, "rate_limited")  # a 2 s wait cannot fit in 1 s
        assert all(t <= 1.0 for t in timeouts)

    def test_a_retry_gets_only_what_is_left_of_the_timeout(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """LLM-03: attempts share LLM_TIMEOUT_SECONDS, so a late retry cannot run a full timeout past it."""
        now = [1_000.0]
        monkeypatch.setattr(llm_adapters, "time", SimpleNamespace(monotonic=lambda: now[0]))
        timeouts: list[dict[str, float]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            timeouts.append(request.extensions["timeout"])
            if len(timeouts) == 1:
                now[0] += 25.0  # the first attempt used 25 s of the 30 s budget
                return httpx.Response(503, headers={"retry-after": "1"})
            return httpx.Response(200)

        def sleep(seconds: float) -> None:
            now[0] += seconds

        provider = OpenAIProvider(
            api_key="sk-test-key-not-real-000", model="model-x", timeout_seconds=30.0, sleep=sleep, jitter=lambda d: d
        )
        provider._client = httpx.Client(base_url="https://llm.invalid", transport=httpx.MockTransport(handler))
        assert provider.check().ok
        left = 30.0 - 25.0 - 1.0
        assert [t["read"] for t in timeouts] == [pytest.approx(30.0), pytest.approx(left)]
        assert all(timeouts[1][phase] == pytest.approx(left) for phase in ("connect", "write", "pool"))

    def test_the_response_body_is_never_read(self) -> None:
        """A slow or endless body cannot hold the check: only the status and headers matter."""

        class EndlessBody(httpx.SyncByteStream):
            def __iter__(self) -> Any:
                raise AssertionError("the body was read")

        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, stream=EndlessBody())

        assert self.make(AnthropicProvider, handler).check().ok

    def test_connection_failures_before_sending_are_retried(self) -> None:
        seen = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal seen
            seen += 1
            raise httpx.ConnectError("refused", request=request)

        assert self.make(AnthropicProvider, handler).check().error_code == "unavailable"
        assert seen == 3

    def test_timeout_normalized_and_never_retried(self) -> None:
        """A read timeout may mean the provider accepted the request."""
        seen = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal seen
            seen += 1
            raise httpx.ReadTimeout("slow", request=request)

        assert self.make(AnthropicProvider, handler).check().error_code == "timeout"
        assert seen == 1

    @staticmethod
    def refused(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    @staticmethod
    def connect_timed_out(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("no answer to the connection", request=request)

    @pytest.mark.parametrize(
        ("failure", "error"),
        [("refused", "unavailable"), ("connect_timed_out", "timeout")],
        ids=["a refused connection", "a connection that timed out"],
    )
    @pytest.mark.parametrize("cls", [AnthropicProvider, OpenAIProvider])
    def test_the_default_backoff_has_jitter_between_half_and_all_of_the_exponential_delay(
        self, cls: Any, failure: str, error: str
    ) -> None:
        """Spec 15.3: exponential backoff with jitter, for both failures that are retried without the provider's
        guidance (nothing was sent). The exponential delay stays the upper bound, so the deadline logic and the
        longest wait are where they were."""
        waits: list[float] = []
        provider = self.make(cls, getattr(self, failure), sleep=waits.append, jitter=None)
        for _ in range(40):
            assert provider.check().error_code == error
        first, second = waits[0::2], waits[1::2]  # two retries a check
        assert len(first) == len(second) == 40
        assert all(0.25 <= wait <= 0.5 for wait in first)
        assert all(0.5 <= wait <= 1.0 for wait in second)
        assert len(set(first)) > 1  # spread, not one fixed delay

    def test_the_jitter_is_applied_to_the_exponential_delay_and_never_to_the_providers_own_retry_after(self) -> None:
        def halved(delay: float) -> float:
            return delay / 2

        guided: list[float] = []
        provider = self.make(
            OpenAIProvider,
            lambda request: httpx.Response(503, headers={"retry-after": "1"}),
            sleep=guided.append,
            jitter=halved,
        )
        assert provider.check().error_code == "unavailable"
        assert guided == [1.0, 1.0]  # the provider's own guidance, as given

        exponential: list[float] = []
        assert self.make(OpenAIProvider, self.refused, sleep=exponential.append, jitter=halved).check().ok is False
        assert exponential == [0.25, 0.5]

    @pytest.mark.parametrize("cls", [AnthropicProvider, OpenAIProvider])
    def test_close_closes_the_http_client(self, cls: Any) -> None:
        provider = self.make(cls, lambda request: httpx.Response(200))
        assert not provider._client.is_closed
        provider.close()
        assert provider._client.is_closed

    @staticmethod
    def failed_record(caplog: pytest.LogCaptureFixture) -> logging.LogRecord:
        [record] = [r for r in caplog.records if r.getMessage() == "llm_check_failed"]
        return record

    @pytest.mark.parametrize(
        ("cls", "header"),
        [(AnthropicProvider, "request-id"), (OpenAIProvider, "x-request-id")],
        ids=["anthropic", "openai"],
    )
    def test_a_failed_check_logs_the_request_id_the_provider_gave(
        self, cls: Any, header: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Its support asks for it. Each provider's own header: a class attribute, not a guess."""
        with caplog.at_level(logging.WARNING):
            result = self.make(
                cls, lambda request: httpx.Response(401, headers={header: "req_011CSdemo-Request.01"})
            ).check()
        assert result.error_code == "auth_failed"
        record = self.failed_record(caplog)
        assert record.provider_request_id == "req_011CSdemo-Request.01"  # type: ignore[attr-defined]
        line = json.loads(JsonFormatter().format(record))
        assert (line["msg"], line["provider"], line["error_code"]) == ("llm_check_failed", cls.name, "auth_failed")
        assert line["provider_request_id"] == "req_011CSdemo-Request.01"

    @pytest.mark.parametrize(
        ("cls", "header"),
        [(AnthropicProvider, "x-request-id"), (OpenAIProvider, "request-id")],
        ids=["anthropic reads no x-request-id", "openai reads no request-id"],
    )
    def test_a_request_id_in_the_other_providers_header_is_not_read(
        self, cls: Any, header: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING):
            self.make(cls, lambda request: httpx.Response(401, headers={header: "req_other"})).check()
        assert "provider_request_id" not in vars(self.failed_record(caplog))

    def test_a_response_without_a_request_id_leaves_the_key_out(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING):
            self.make(AnthropicProvider, lambda request: httpx.Response(401)).check()
        assert "provider_request_id" not in vars(self.failed_record(caplog))

    def test_a_failure_with_no_response_leaves_the_key_out(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING):
            self.make(AnthropicProvider, self.refused).check()
        assert "provider_request_id" not in vars(self.failed_record(caplog))

    def test_the_request_id_is_that_of_the_attempt_the_error_code_describes(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        answers = iter(
            [
                httpx.Response(503, headers={"retry-after": "1", "request-id": "req_first"}),
                httpx.Response(503, headers={"retry-after": "1", "request-id": "req_second"}),
                httpx.Response(503, headers={"request-id": "req_last"}),
            ]
        )
        with caplog.at_level(logging.WARNING):
            assert self.make(AnthropicProvider, lambda request: next(answers)).check().error_code == "unavailable"
        assert self.failed_record(caplog).provider_request_id == "req_last"  # type: ignore[attr-defined]

    def test_an_earlier_attempts_request_id_is_not_put_on_a_later_failure_that_had_no_response(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            if calls == 1:
                return httpx.Response(503, headers={"retry-after": "1", "request-id": "req_first"})
            raise httpx.ConnectError("refused", request=request)

        with caplog.at_level(logging.WARNING):
            assert self.make(AnthropicProvider, handler).check().error_code == "unavailable"
        assert calls == 3
        assert "provider_request_id" not in vars(self.failed_record(caplog))  # req_first is another request's

    @pytest.mark.parametrize(
        ("value", "logged"),
        [
            ("r" * 128, True),
            ("r" * 129, False),  # at most 128 characters
            ("req \x07", False),  # a control character
            ("req_\u00e9", False),  # not ASCII
            ("", False),
        ],
        ids=["128 characters", "129 characters", "control character", "not ASCII", "empty"],
    )
    def test_the_request_id_is_logged_only_when_it_is_printable_ascii_of_at_most_128_characters(
        self, value: str, logged: bool, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING):
            self.make(
                AnthropicProvider, lambda request: httpx.Response(401, headers=[(b"request-id", value.encode())])
            ).check()
        record = vars(self.failed_record(caplog))
        assert record.get("provider_request_id") == (value if logged else None)


LLM_KEY = "llm-key-not-real-" + "k" * 12


@pytest.fixture
def llm_wire(monkeypatch: pytest.MonkeyPatch) -> list[httpx.Request]:
    """Every request a provider sends. The provider is built through its own constructor, so its real base URL and
    headers are used; only the transport underneath is replaced, so nothing reaches the network."""
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json={"id": "model-x"})

    real_client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: real_client(**kwargs, transport=httpx.MockTransport(handler)))
    return sent


class TestLLMProvidersOnTheWire:
    def test_anthropic_sends_its_key_and_api_version_to_its_own_host(self, llm_wire: list[httpx.Request]) -> None:
        provider = AnthropicProvider(api_key=LLM_KEY, model="model-x", timeout_seconds=30.0)
        assert provider.check().ok
        [request] = llm_wire
        assert (request.method, str(request.url)) == ("GET", "https://api.anthropic.com/v1/models/model-x")
        assert request.headers["x-api-key"] == LLM_KEY
        assert request.headers["anthropic-version"] == "2023-06-01"
        assert "authorization" not in request.headers

    def test_openai_sends_its_key_as_a_bearer_token_to_its_own_host(self, llm_wire: list[httpx.Request]) -> None:
        provider = OpenAIProvider(api_key=LLM_KEY, model="model-x", timeout_seconds=30.0)
        assert provider.check().ok
        [request] = llm_wire
        assert (request.method, str(request.url)) == ("GET", "https://api.openai.com/v1/models/model-x")
        assert request.headers["authorization"] == f"Bearer {LLM_KEY}"
        assert "x-api-key" not in request.headers
        assert "anthropic-version" not in request.headers

    @pytest.mark.parametrize(
        ("provider", "host", "auth_header", "expected"),
        [
            ("anthropic", "api.anthropic.com", "x-api-key", LLM_KEY),
            ("openai", "api.openai.com", "authorization", f"Bearer {LLM_KEY}"),
        ],
        ids=["anthropic", "openai"],
    )
    def test_llm_provider_chooses_the_adapter_and_the_settings_reach_the_wire(
        self, llm_wire: list[httpx.Request], provider: str, host: str, auth_header: str, expected: str
    ) -> None:
        """LLM_PROVIDER, LLM_API_KEY and LLM_MODEL, from the settings to the request the provider receives."""
        settings = make_settings(llm_mode="sandbox", llm_provider=provider, llm_api_key=LLM_KEY, llm_model="model-y")
        chosen = _provider(settings)
        assert chosen is not None
        assert chosen.name == provider
        assert chosen.check().model == "model-y"
        [request] = llm_wire
        assert (request.url.host, request.url.path) == (host, "/v1/models/model-y")
        assert request.headers[auth_header] == expected


class TestLLMClosers:
    """A provider that holds an HTTP client is closed with the container, as Clerk's and Resend's are."""

    @staticmethod
    def build(settings: Any, **overrides: Any) -> Any:
        kernel = SimpleNamespace(rate_limiter=None, analytics=None, store=None)  # only handed on to the service
        auth = SimpleNamespace(personal=lambda: None)
        return build_llm(settings, kernel, auth, overrides, lambda ctx: True)

    @pytest.mark.parametrize("name", ["anthropic", "openai"])
    def test_an_http_providers_client_is_closed_by_the_container(self, name: str) -> None:
        module = self.build(make_settings(llm_mode="sandbox", llm_provider=name, llm_api_key=LLM_KEY, llm_model="m"))
        provider = module.service._provider
        assert provider.name == name
        assert module.contribution.closers == [provider.close]
        for closer in module.contribution.closers:
            closer()
        assert provider._client.is_closed

    @pytest.mark.parametrize(
        "settings",
        [make_settings(llm_mode="mock"), make_settings(llm_mode="disabled")],
        ids=["mock", "disabled"],
    )
    def test_the_mock_and_a_disabled_provider_hold_nothing_to_close(self, settings: Any) -> None:
        assert self.build(settings).contribution.closers == []

    def test_a_provider_a_test_hands_in_is_closed_only_when_it_holds_a_client(self) -> None:
        settings = make_settings(llm_mode="sandbox", llm_api_key=LLM_KEY, llm_model="m")
        http = AnthropicProvider(api_key=LLM_KEY, model="m", timeout_seconds=30.0)
        assert self.build(settings, llm_provider=http).contribution.closers == [http.close]
        http.close()
        assert self.build(settings, llm_provider=MockLLMProvider()).contribution.closers == []
        assert self.build(settings, llm_provider=None).contribution.closers == []


class _EventCapture(Transport):
    def __init__(self) -> None:
        super().__init__()
        self.events: list[dict[str, Any]] = []

    def capture_envelope(self, envelope: Envelope) -> None:
        self.events += [item.payload.json for item in envelope.items if item.type == "event"]


CANARIES = [
    "sk_" + "live_CANARY1234567890",
    "sk_test_CANARY1234567890",
    "whsec_CANARY1234567890",
    "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJjYW5hcnkifQ.c2lnbmF0dXJlY2FuYXJ5",
    "canary.person@example.com",
]


class TestRedaction:
    @pytest.mark.parametrize("canary", CANARIES)
    def test_text_patterns(self, canary: str) -> None:
        assert canary not in redact_text(f"value={canary} trailing")

    def test_dsn_password(self) -> None:
        assert "hunter2" not in redact_text("postgresql://user:hunter2@db.example:5432/app")

    def test_sensitive_keys(self) -> None:
        out = redact({"Authorization": "Bearer abc", "nested": {"prompt": "secret plan", "ok": "fine"}})
        assert out["Authorization"] == REDACTED
        assert out["nested"]["prompt"] == REDACTED
        assert out["nested"]["ok"] == "fine"

    def test_sentry_event_scrubbed(self) -> None:
        sentry_event: dict[str, Any] = {
            "request": {
                "headers": {"Authorization": f"Bearer {CANARIES[3]}", "Stripe-Signature": "t=1,v1=x", "Accept": "x"},
                "cookies": {"__session": CANARIES[3]},
                "data": {"email": CANARIES[4]},
                "query_string": f"token={CANARIES[0]}",
            },
            "user": {"email": CANARIES[4]},
            "exception": {
                "values": [
                    {
                        "value": f"failed for {CANARIES[4]} with {CANARIES[1]}",
                        "stacktrace": {"frames": [{"vars": {"key": CANARIES[2]}}]},
                    }
                ]
            },
            "extra": {"api_key": CANARIES[0]},
            # From a log record: the template, the text with its arguments filled in, and the arguments.
            "logentry": {
                "message": f"upload failed for %s ({CANARIES[2]})",
                "formatted": f"upload failed for {CANARIES[4]} ({CANARIES[2]})",
                "params": [CANARIES[4]],
            },
        }
        scrubbed = json.dumps(scrub_event(sentry_event, None))
        for canary in CANARIES:
            assert canary not in scrubbed

    def test_logged_error_reaches_sentry_scrubbed(self) -> None:
        """OBS-02: an ERROR log becomes an event whose filled-in message carries the log's arguments."""
        transport = _EventCapture()
        options = sentry_options(
            make_settings(error_reporting_mode="sandbox", sentry_dsn="https://public@o0.ingest.example/0")
        )
        # Only the logging integration, so no other library stays patched for the rest of the run.
        sentry_sdk.init(**options, transport=transport, default_integrations=False, integrations=[LoggingIntegration()])
        try:
            logging.getLogger("tests.library").error("upload failed for %s with key %s", CANARIES[4], CANARIES[0])
            sentry_sdk.flush(timeout=2)
        finally:
            sentry_sdk.get_client().close()
            sentry_sdk.get_global_scope().set_client(None)
        [event] = transport.events
        assert event["logentry"] == {
            "message": "upload failed for %s with key %s",
            "formatted": f"upload failed for {REDACTED} with key {REDACTED}",
        }
        assert not [canary for canary in CANARIES if canary in json.dumps(event)]

    def test_sentry_event_carries_the_request_id(self) -> None:
        """OBS-05: an operator can go from a response's X-Request-ID to the error event."""
        from app.kernel.request_context import request_id_var

        token = request_id_var.set("req-1234567890")
        try:
            event = scrub_event({"tags": {"handler": "x"}}, None)
        finally:
            request_id_var.reset(token)
        assert event["tags"] == {"handler": "x", "request_id": "req-1234567890"}


def test_sentry_collects_no_personal_or_request_data() -> None:
    from app.kernel.infrastructure.observability import scrub_breadcrumb, sentry_options
    from tests.conftest import make_settings

    settings = make_settings(error_reporting_mode="sandbox", sentry_dsn="https://public@o0.ingest.example/0")
    options = sentry_options(settings)
    collection = options["data_collection"]
    assert collection["user_info"] is False
    assert collection["http_bodies"] == []
    for key in ("cookies", "url_query_params"):
        assert collection[key] == {"mode": "off"}
    assert collection["http_headers"] == {"request": {"mode": "off"}}
    assert collection["stack_frame_variables"] is False
    # before_send is scrub_event behind the log-event throttle (OBS-07), which each client gets afresh.
    scrubbed = options["before_send"]({"user": {"id": "user_1"}, "extra": {"api_key": CANARIES[0]}}, {})
    assert scrubbed == {"extra": {"api_key": REDACTED}}
    assert options["before_send"] is not sentry_options(settings)["before_send"]
    assert options["before_breadcrumb"] is scrub_breadcrumb
