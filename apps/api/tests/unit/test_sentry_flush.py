"""OBS-06 with Sentry: an error event Sentry queued is sent before a serverless instance can idle.

Sentry sends in the background, and a serverless platform may freeze the instance once the invocation ends. An error
Sentry queued marks its request, which then hands a flush to the kernel after its response; Sentry's flush is one of
the kernel's (``telemetry_flushes``). The middleware's flush itself (no thread hop without telemetry, the budget, a
failing flush) and its harness are the core tests of test_telemetry_flush.py; these add only what Sentry changes
(mocked: a capturing transport and fakes). The harness is imported from there: its journal, its routes and its short
budget, an autouse fixture.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from typing import Any

import pytest
import sentry_sdk
from fastapi.testclient import TestClient
from sentry_sdk.envelope import Envelope
from sentry_sdk.integrations.logging import LoggingIntegration
from sentry_sdk.transport import Transport

from app.kernel.infrastructure import sentry as adapter
from app.kernel.infrastructure.observability import flush_telemetry
from app.kernel.infrastructure.sentry import sentry_options
from tests.conftest import make_settings
from tests.unit.test_telemetry_flush import BUDGET, Journal, application, journal_fixture, short_budget  # noqa: F401

DSN = "https://public@o0.ingest.example/0"


class _Capture(Transport):
    def __init__(self) -> None:
        super().__init__()
        self.events: list[dict[str, Any]] = []

    def capture_envelope(self, envelope: Envelope) -> None:
        self.events += [item.payload.json for item in envelope.items if item.type == "event"]


@pytest.fixture
def sentry() -> Iterator[_Capture]:
    """Production options with a capturing transport and the logging integration only (no library stays patched)."""
    transport = _Capture()
    options = sentry_options(make_settings(error_reporting_mode="sandbox", sentry_dsn=DSN))
    sentry_sdk.init(**options, transport=transport, default_integrations=False, integrations=[LoggingIntegration()])
    yield transport
    sentry_sdk.get_client().close()
    sentry_sdk.get_global_scope().set_client(None)


def test_an_error_request_flushes_once_after_its_500_is_sent(journal: Journal, sentry: _Capture) -> None:
    """The route queues nothing itself: the error Sentry captured is what marks the request for a flush."""
    client = TestClient(application(journal), raise_server_exceptions=False)
    assert client.get("/api/v1/ok").status_code == 200
    assert client.get("/api/v1/missing").status_code == 404  # a 4xx the API chose is not reported
    assert journal.entries == ["response sent", "response sent"]
    response = client.get("/api/v1/boom")
    assert response.status_code == 500
    assert response.json()["code"] == "INTERNAL_ERROR"
    assert journal.entries == ["response sent", "response sent", "response sent", "flush"]
    assert [e["level"] for e in sentry.events] == ["error"]


def test_the_production_flush_sends_what_sentry_and_the_analytics_provider_queued(
    sentry: _Capture, monkeypatch: pytest.MonkeyPatch
) -> None:
    journal = Journal()

    class Idle:
        def flush(self) -> bool:
            journal.entries.append("analytics flush")
            return True

    monkeypatch.setattr(adapter.sentry_sdk, "flush", lambda timeout: journal.entries.append(f"sentry flush {timeout}"))
    app = application(journal, lambda seconds: flush_telemetry(Idle(), seconds))  # type: ignore[arg-type]
    response = TestClient(app, raise_server_exceptions=False).get("/api/v1/boom")
    assert response.status_code == 500
    assert [e["level"] for e in sentry.events] == ["error"]
    assert sentry.events[0]["tags"]["request_id"] == response.headers["x-request-id"]
    assert journal.entries == ["response sent", f"sentry flush {BUDGET}", "analytics flush"]


def test_flushing_never_raises(
    sentry: _Capture, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    class Down:
        def flush(self) -> bool:
            raise RuntimeError("the analytics provider is down")

    def failing(timeout: float) -> None:
        raise RuntimeError("Sentry is down")

    monkeypatch.setattr(adapter.sentry_sdk, "flush", failing)
    with caplog.at_level(logging.WARNING):
        flush_telemetry(Down(), 1.0)  # type: ignore[arg-type]
    assert [r.getMessage() for r in caplog.records] == ["telemetry_flush_failed"] * 2
    # Each failure names its client: Sentry's by the key it registered its flush under, the analytics client by its
    # job, whichever provider an app has.
    assert [r.__dict__["service"] for r in caplog.records] == ["sentry", "analytics"]
