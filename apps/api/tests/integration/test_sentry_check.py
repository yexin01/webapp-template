"""The Sentry check of the /integrations page: it sends one test error and returns its event ID as the reference."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from tests.conftest import Harness
from tests.integration.test_diagnostics import FakeErrorReporter, check

pytestmark = pytest.mark.db

SANDBOX = {
    "diagnostics_operator_ids": "user_a",
    "error_reporting_mode": "sandbox",
    # A test-only placeholder, assembled at run time so secret scanners do not flag it.
    "sentry_dsn": "https://" + "d" * 32 + "@o1.ingest.sentry.invalid/2",
}


def test_the_sentry_check_returns_the_event_reference(make_harness: Callable[..., Harness]) -> None:
    reporter = FakeErrorReporter()
    h = make_harness(SANDBOX, error_reporter=reporter)
    body = check(h, "error_reporting")
    assert (body["outcome"], body["mode"]) == ("sent", "sandbox")
    assert body["reference"] == reporter.event_id
    assert reporter.sent == 1

    h2 = make_harness(SANDBOX, error_reporter=FakeErrorReporter(event_id=None))
    assert check(h2, "error_reporting")["outcome"] == "failed"
