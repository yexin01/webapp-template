"""OBS-07: an ERROR log line reaches Sentry once a minute per call site and failure, with searchable tags.

Sentry's logging integration turns every ERROR line into an event, so a failure that repeats with every request or
every outbox attempt would send one event each time. ``before_send`` drops an event made from a log line when the
same call site, failing the same way, sent one within the minute. Every line still reaches the logs. Mocked: a
capturing transport and Sentry's logging integration only (inert once the test's client is closed), so no other
library is patched for the rest of the run.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from functools import partial
from typing import Any

import pytest
import sentry_sdk
from fastapi import APIRouter
from fastapi.testclient import TestClient
from sentry_sdk.envelope import Envelope
from sentry_sdk.integrations.logging import LoggingIntegration
from sentry_sdk.transport import Transport

from app.kernel.errors import DependencyUnavailableError
from app.kernel.http.app import build_fastapi
from app.kernel.infrastructure import sentry as adapter
from app.kernel.infrastructure.observability import ErrorThrottle, report_server_error
from app.kernel.infrastructure.sentry import (
    LOG_EVENT_INTERVAL_SECONDS,
    SentryErrorReporter,
    before_send,
    sentry_options,
)
from app.kernel.request_context import RequestTelemetry, request_telemetry_var
from tests.conftest import make_settings

DSN = "https://public@o0.ingest.example/0"
log = logging.getLogger("tests.log_events")


class _Capture(Transport):
    def __init__(self) -> None:
        super().__init__()
        self.events: list[dict[str, Any]] = []

    def capture_envelope(self, envelope: Envelope) -> None:
        self.events += [item.payload.json for item in envelope.items if item.type == "event"]


@dataclass
class Sentry:
    transport: _Capture
    now: list[float]

    @property
    def events(self) -> list[dict[str, Any]]:
        sentry_sdk.flush(timeout=2)
        return self.transport.events


def start(options: dict[str, Any], transport: _Capture) -> None:
    sentry_sdk.init(**options, transport=transport, default_integrations=False, integrations=[LoggingIntegration()])


def stop() -> None:
    sentry_sdk.get_client().close()
    sentry_sdk.get_global_scope().set_client(None)


@pytest.fixture
def sentry(monkeypatch: pytest.MonkeyPatch) -> Iterator[Sentry]:
    """The production options, except that the log-event throttle reads a clock the test moves."""
    now = [1_000.0]
    monkeypatch.setattr(adapter, "_server_errors", ErrorThrottle(60.0, 256, lambda: now[0]))
    options = sentry_options(make_settings(error_reporting_mode="sandbox", sentry_dsn=DSN))
    options["before_send"] = before_send(ErrorThrottle(LOG_EVENT_INTERVAL_SECONDS, 256, lambda: now[0]))
    transport = _Capture()
    start(options, transport)
    try:
        yield Sentry(transport, now)
    finally:
        stop()


# Failures, each raised at a line of its own, and the logging calls that report them.


def fail_here() -> None:
    raise RuntimeError("the provider is down for user_42")


def fail_there() -> None:
    raise RuntimeError("the provider is down for user_42")


def fail_as(kind: type[Exception]) -> None:
    raise kind("the provider is down")


# Two bugs that end in one line of a library: the JSON decoder raises for both.


def parse_invoice(raw: str) -> None:
    json.loads(raw)


def parse_webhook(raw: str) -> None:
    json.loads(raw)


def report(fail: Callable[[], None]) -> None:
    try:
        fail()
    except Exception:
        log.exception("handler_failed")  # one call site for every failure


def report_elsewhere(fail: Callable[[], None]) -> None:
    try:
        fail()
    except Exception:
        log.exception("handler_failed")  # the same line of text, another call site


def messages(events: list[dict[str, Any]]) -> list[str]:
    return [e["logentry"]["message"] for e in events if "logentry" in e]


def raised_in(event: dict[str, Any]) -> tuple[str, str, int]:
    """The line that raised the event's exception: its file, function and line number."""
    frame = event["exception"]["values"][-1]["stacktrace"]["frames"][-1]
    return (frame["filename"], frame["function"], frame["lineno"])


def functions(event: dict[str, Any]) -> list[str]:
    return [frame["function"] for frame in event["exception"]["values"][-1]["stacktrace"]["frames"]]


def test_the_same_failure_at_one_call_site_within_a_minute_is_one_event(sentry: Sentry) -> None:
    for _ in range(3):
        report(fail_here)
    assert messages(sentry.events) == ["handler_failed"]


def test_a_failure_raised_at_another_line_is_another_event(sentry: Sentry) -> None:
    """The line that raised tells two failures apart: one bug does not hide another behind the same log line."""
    report(fail_here)
    report(fail_there)
    report(fail_there)
    events = sentry.events
    assert messages(events) == ["handler_failed"] * 2
    assert [e["exception"]["values"][-1]["stacktrace"]["frames"][-1]["function"] for e in events] == [
        "fail_here",
        "fail_there",
    ]


def test_another_exception_type_at_the_same_line_is_another_event(sentry: Sentry) -> None:
    for kind in (ValueError, KeyError, KeyError):
        report(partial(fail_as, kind))  # the same way to the same line each time: only the type differs
    assert [e["exception"]["values"][-1]["type"] for e in sentry.events] == ["ValueError", "KeyError"]


def test_two_bugs_that_fail_in_the_same_line_of_a_library_are_two_events(sentry: Sentry) -> None:
    """The way to the line that raised tells two failures apart, not that line alone: both of these end in the
    JSON decoder, and one logging call reports them."""
    report(partial(parse_invoice, "not json"))
    report(partial(parse_webhook, "not json either"))
    report(partial(parse_invoice, "still not json"))
    events = sentry.events
    assert messages(events) == ["handler_failed"] * 2
    assert len({raised_in(e) for e in events}) == 1  # one line of the library raised both
    assert [("parse_invoice" in functions(e), "parse_webhook" in functions(e)) for e in events] == [
        (True, False),
        (False, True),
    ]


def test_a_route_that_keeps_failing_is_one_event_and_another_failing_in_the_same_library_line_is_another(
    sentry: Sentry,
) -> None:
    """The flood OBS-07 is about, through the real request stack: each request to a broken route logs
    ``unhandled_exception`` from one line of the request middleware, by the same way through the routing and the
    worker thread, so a repeat is dropped. Another route that fails in the same line of a library is another bug."""
    router = APIRouter()

    @router.post("/invoices")
    def invoices() -> None:  # a worker thread runs it
        parse_invoice("not json")

    @router.post("/webhooks")
    async def webhooks() -> None:  # the event loop runs it
        parse_webhook("not json")

    app = build_fastapi(settings=make_settings(), title="t", routers=[router], worker_threads=2)
    paths = ["/api/v1/invoices", "/api/v1/invoices", "/api/v1/webhooks", "/api/v1/webhooks", "/api/v1/invoices"]
    with TestClient(app, raise_server_exceptions=False) as client:
        assert [client.post(path).status_code for path in paths] == [500] * 5
    events = sentry.events
    assert messages(events) == ["unhandled_exception"] * 2
    assert len({raised_in(e) for e in events}) == 1
    assert [("invoices" in functions(e), "webhooks" in functions(e)) for e in events] == [(True, False), (False, True)]


def test_another_call_site_is_another_event(sentry: Sentry) -> None:
    report(fail_here)
    report_elsewhere(fail_here)
    assert messages(sentry.events) == ["handler_failed"] * 2


def test_a_line_without_an_exception_is_throttled_by_its_call_site_whatever_it_quotes(sentry: Sentry) -> None:
    """The message's arguments can name what was handled: they do not make a line new."""
    for user in ("user_1", "user_2", "user_3"):
        log.error("billing_lookup_failed for %s", user)
    assert messages(sentry.events) == ["billing_lookup_failed for %s"]


def test_the_same_failure_is_sent_again_once_the_minute_is_over(sentry: Sentry) -> None:
    report(fail_here)
    sentry.now[0] += 60.0 - 0.1  # the minute operators are told about, not the constant: changing one changes both
    report(fail_here)
    assert len(sentry.events) == 1
    sentry.now[0] += 0.1
    report(fail_here)
    assert messages(sentry.events) == ["handler_failed"] * 2


def test_every_line_still_reaches_the_logs(sentry: Sentry, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.ERROR, logger="tests.log_events"):
        for _ in range(3):
            report(fail_here)
    assert [r.getMessage() for r in caplog.records] == ["handler_failed"] * 3
    assert len(sentry.events) == 1


def test_a_dropped_event_costs_its_request_no_flush(sentry: Sentry) -> None:
    """A request that queued an event flushes it after its response (OBS-06). One whose event was dropped queued
    nothing, so it does not wait for a flush."""
    marks = []
    for _ in range(2):
        telemetry = RequestTelemetry("req-throttle-0001")
        token = request_telemetry_var.set(telemetry)
        try:
            report(fail_here)
        finally:
            request_telemetry_var.reset(token)
        marks.append(telemetry.unsent_telemetry)
    assert marks == [True, False]
    assert len(sentry.events) == 1


def test_a_5xx_report_and_the_integration_test_event_come_from_no_log_line(sentry: Sentry) -> None:
    """They keep the rules they had: a 5xx the API chose once a minute per cause, a test event every time."""
    report(fail_here)
    report(fail_here)
    report_server_error(DependencyUnavailableError(), level="error")
    reporter = SentryErrorReporter(flush_timeout_seconds=2)
    assert reporter.send_test_event() is not None
    assert reporter.send_test_event() is not None
    events = sentry.events
    tags = [e.get("tags", {}) for e in events]
    assert messages(events) == ["handler_failed"]
    assert [t["error_code"] for t in tags if "error_code" in t] == ["DEPENDENCY_UNAVAILABLE"]
    assert [t.get("integration_test") for t in tags].count("true") == 2
    assert len(events) == 4


def test_the_fields_an_operator_searches_by_become_tags(sentry: Sentry) -> None:
    """Sentry searches tags, not ``extra``: the job, the event type, the handler and the error code are copied. They
    are internal names; nothing else in ``extra`` becomes a tag."""
    log.error(
        "outbox_handler_failed",
        extra={
            "job": "drain-outbox",
            "event_type": "billing.entitlement_changed",
            "handler": "analytics.export",
            "error_code": "DEPENDENCY_UNAVAILABLE",
            "event_id": "0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0",
            "attempt": 3,
        },
    )
    [event] = sentry.events
    assert {k: v for k, v in event["tags"].items() if k != "request_id"} == {
        "job": "drain-outbox",
        "event_type": "billing.entitlement_changed",
        "handler": "analytics.export",
        "error_code": "DEPENDENCY_UNAVAILABLE",
    }
    assert event["extra"]["event_id"] == "0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0"


@pytest.mark.parametrize(
    "value",
    ["jane doe", "jane@example.com", "x" * 101, "", 42, None],
    ids=["a space", "an address", "101 characters", "empty", "a number", "none"],
)
def test_only_a_value_shaped_like_an_internal_name_becomes_a_tag(sentry: Sentry, value: Any) -> None:
    log.error("job_release_failed", extra={"job": value})
    [event] = sentry.events
    assert "job" not in event.get("tags", {})


def test_a_tag_already_set_is_kept(sentry: Sentry) -> None:
    with sentry_sdk.new_scope() as scope:
        scope.set_tag("error_code", "INTERNAL_ERROR")
        log.error("job_release_failed", extra={"error_code": "SOMETHING_ELSE"})
    [event] = sentry.events
    assert event["tags"]["error_code"] == "INTERNAL_ERROR"


def test_the_production_hook_sends_a_repeat_once_a_minute_and_remembers_256_call_sites(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The fixture above hands the hook a throttle the test built. This is the one ``sentry_options`` builds, made
    to read a clock the test moves: one event a minute per key, and at most 256 keys, the oldest forgotten first."""
    now = [1_000.0]
    built: list[tuple[float, int]] = []

    class OnTheTestsClock(ErrorThrottle):
        def __init__(self, interval_seconds: float, max_keys: int) -> None:
            built.append((interval_seconds, max_keys))
            super().__init__(interval_seconds, max_keys, lambda: now[0])

    monkeypatch.setattr(adapter, "ErrorThrottle", OnTheTestsClock)
    hook = sentry_options(make_settings(error_reporting_mode="sandbox", sentry_dsn=DSN))["before_send"]
    assert built == [(60.0, 256)]  # the minute and the bound operators are told about

    def sent(line: int) -> bool:
        """An ERROR line logged at ``line`` of this file, as the logging integration hands it to the hook."""
        record = logging.LogRecord(log.name, logging.ERROR, __file__, line, "handler_failed", None, None)
        return hook({"extra": {}}, {"log_record": record}) is not None

    assert sent(1)
    now[0] += 60.0 - 0.1
    assert not sent(1)
    now[0] += 0.1
    assert sent(1)
    assert all(sent(line) for line in range(2, 258))  # 256 other call sites within that minute
    assert not sent(2)  # still remembered
    assert sent(1)  # forgotten when the 257th came


def test_the_production_options_give_each_client_a_throttle_of_its_own() -> None:
    """A repeat within one client is dropped; a new client (each test's, or a restarted process) starts afresh."""
    sent: list[int] = []
    for _ in range(2):
        transport = _Capture()
        start(sentry_options(make_settings(error_reporting_mode="sandbox", sentry_dsn=DSN)), transport)
        try:
            report(fail_here)
            report(fail_here)
            sentry_sdk.flush(timeout=2)
        finally:
            stop()
        sent.append(len(transport.events))
    assert sent == [1, 1]
