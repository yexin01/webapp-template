"""The helpers the tests share: the loopback stub server, the conftest's patches, and ``wait_until``.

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

from tests.stub_server import stub_server
from tests.waiting import wait_until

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
    assert re.search(r"SETUP\s+F _contract_exempt", output), output  # the conftest's fixtures ran
    assert re.search(r"SETUP\s+F _stripe_retries_without_backoff", output), output  # pack:stripe
    assert result.returncode == 0, output
    assert "1 passed" in output, output


def test_wait_until_returns_once_the_condition_holds() -> None:
    polls: list[int] = []

    def third_time() -> bool:
        polls.append(1)
        return len(polls) == 3

    wait_until(third_time, "never true")
    assert len(polls) == 3  # it stopped polling when the condition held


def test_wait_until_fails_with_what_never_happened() -> None:
    with pytest.raises(AssertionError) as caught:
        wait_until(lambda: False, "the job never reached the provider", seconds=0.05)
    assert str(caught.value) == "the job never reached the provider"
