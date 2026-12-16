"""The helpers the tests share: the loopback stub server, the Stripe SDK's retry delay, and ``wait_until``.

Each used to make tests wait for nothing. These pin what removed the wait, with no bound on elapsed time: that
would depend on the machine.
"""

from __future__ import annotations

import re
import subprocess
import sys
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
import stripe

from app.kernel.errors import DependencyUnavailableError
from app.modules.billing.adapters.stripe import StripeBillingProvider
from app.modules.billing.domain import PlanKey, PriceCatalog
from tests.stub_server import stub_server
from tests.waiting import wait_until

# What the SDK ships, read when this file is imported: before the fixture that removes the delay for a test runs.
SDK_INITIAL_DELAY = stripe.HTTPClient.INITIAL_DELAY
CATALOG = PriceCatalog({PlanKey.PRO_MONTHLY: "price_m", PlanKey.PRO_YEARLY: "price_y"}, "prod_pro")
FAKE_KEY = "sk_test_" + "0" * 24
API_DIR = Path(__file__).resolve().parents[2]

# A test of the CLI tests' shape: it patches what a fixture it uses calls in its teardown, as they patch
# harness.container.close.
PATCHING_PROBE = """
import pytest


class Container:
    closed = False

    def close(self):
        self.closed = True


@pytest.fixture
def harness():
    container = Container()
    yield container
    container.close()  # what make_harness does once the test is over
    assert container.closed, "the harness closed its container while the test's patch was still in place"


def test_a_test_patches_what_the_harness_calls_after_it(harness, monkeypatch):
    monkeypatch.setattr(harness, "close", lambda: None)
"""


def test_the_stub_server_polls_for_its_shutdown_often(monkeypatch: pytest.MonkeyPatch) -> None:
    """``shutdown()`` waits for the server's next poll, and ``serve_forever`` polls every 0.5 s unless told otherwise:
    every stub block would end with that much idle time."""
    intervals: list[float] = []
    serve_forever = ThreadingHTTPServer.serve_forever

    def spy(self: ThreadingHTTPServer, poll_interval: float = 0.5) -> None:
        intervals.append(poll_interval)
        serve_forever(self, poll_interval)

    monkeypatch.setattr(ThreadingHTTPServer, "serve_forever", spy)
    with stub_server(lambda req: (200, {})):
        wait_until(lambda: bool(intervals), "the stub server never started serving")
    assert len(intervals) == 1
    assert intervals[0] <= 0.05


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


def test_a_tests_own_patches_are_undone_before_the_fixtures_it_uses_end(tmp_path: Path) -> None:
    """An autouse fixture that takes the ``monkeypatch`` fixture sets it up before every other fixture, so a test's
    patches are undone after all of them: three CLI tests patch ``harness.container.close``, and the harness then
    closed nothing (review finding 2). The probe runs a test of their shape with every fixture of tests/conftest.py,
    the autouse ones included."""
    (tmp_path / "conftest.py").write_text('pytest_plugins = ["tests.conftest"]\n')
    (tmp_path / "test_probe.py").write_text(PATCHING_PROBE)
    result = subprocess.run(  # noqa: S603 - fixed arguments, our own interpreter
        [
            sys.executable,
            "-m",
            "pytest",
            "-p",
            "no:cacheprovider",
            "-c",
            str(API_DIR / "pyproject.toml"),
            "-q",
            "--setup-show",
            str(tmp_path / "test_probe.py"),
        ],
        cwd=API_DIR,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    output = result.stdout + result.stderr
    assert re.search(r"SETUP\s+F _stripe_retries_without_backoff", output), output  # the conftest's fixtures ran
    assert result.returncode == 0, output
    assert "1 passed" in output, output


@pytest.mark.sandbox
def test_the_sandbox_suite_keeps_the_sdks_own_delay() -> None:
    """The suite that talks to Stripe itself keeps the SDK's backoff: a real API is not asked again at once."""
    assert SDK_INITIAL_DELAY > 0
    assert stripe.HTTPClient.INITIAL_DELAY == SDK_INITIAL_DELAY


def test_wait_until_returns_once_the_condition_holds() -> None:
    polls: list[int] = []

    def third_time() -> bool:
        polls.append(1)
        return len(polls) == 3

    wait_until(third_time, "never true")
    assert len(polls) == 3  # it stopped polling when the condition held


def test_wait_until_fails_with_what_never_happened() -> None:
    with pytest.raises(AssertionError) as caught:
        wait_until(lambda: False, "the syncs never reached Stripe's read", seconds=0.05)
    assert str(caught.value) == "the syncs never reached Stripe's read"
