"""The error reporter of /integrations' Sentry check: a synthetic, scrubbed error, and nothing while Sentry is off."""

from __future__ import annotations

import sentry_sdk
from sentry_sdk.envelope import Envelope
from sentry_sdk.transport import Transport

from app.kernel.infrastructure.sentry import SentryErrorReporter, scrub_event


class _CapturingTransport(Transport):
    def __init__(self) -> None:
        super().__init__()
        self.envelopes: list[Envelope] = []

    def capture_envelope(self, envelope: Envelope) -> None:
        self.envelopes.append(envelope)


class TestSentryErrorReporter:
    def test_returns_none_when_sentry_is_not_initialized(self) -> None:
        assert not sentry_sdk.is_initialized()
        assert SentryErrorReporter().send_test_event() is None

    def test_sends_scrubbed_synthetic_error(self) -> None:
        transport = _CapturingTransport()
        sentry_sdk.init(
            dsn="https://public@sentry.invalid/1",
            transport=transport,
            before_send=scrub_event,
            default_integrations=False,
        )
        try:
            event_id = SentryErrorReporter(flush_timeout_seconds=1).send_test_event()
        finally:
            sentry_sdk.get_client().close()
            sentry_sdk.get_global_scope().set_client(None)
        assert event_id
        events = [item.payload.json for env in transport.envelopes for item in env.items if item.type == "event"]
        assert len(events) == 1
        event = events[0]
        assert event["event_id"] == event_id
        assert event["exception"]["values"][0]["type"] == "IntegrationTestError"
        assert event["tags"]["integration_test"] == "true"
        assert "user" not in event
        assert not sentry_sdk.is_initialized()
