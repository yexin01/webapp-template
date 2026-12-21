"""OBS-06, OBS-07: the kernel's hooks for a 5xx the API chose, whichever error monitor an app has, or none.

The error handler consumes a ``DomainError``, so it hands each 5xx to ``report_server_error``, which hands it to
each of ``server_error_reports`` (an error monitoring adapter adds its own) and never raises. ``ErrorThrottle``
bounds how often a cause is reported, and how many causes are remembered (mocked: a recording hook).
"""

from __future__ import annotations

import logging
from typing import Any, Literal

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient

from app.kernel.errors import (
    ConflictError,
    DependencyUnavailableError,
    DomainError,
    NotConfiguredError,
    ProviderRejectedError,
)
from app.kernel.http.app import build_fastapi
from app.kernel.infrastructure import observability
from app.kernel.infrastructure.observability import ErrorThrottle, report_server_error
from tests.conftest import make_settings

Report = tuple[str, Literal["error", "warning"]]


@pytest.fixture
def reports(monkeypatch: pytest.MonkeyPatch) -> list[Report]:
    """The only hook: what it heard, as (code, level)."""
    heard: list[Report] = []
    monkeypatch.setattr(observability, "server_error_reports", [lambda exc, level: heard.append((exc.code, level))])
    return heard


def build_client() -> TestClient:
    router = APIRouter()

    @router.get("/not-configured")
    def not_configured() -> None:
        raise NotConfiguredError()

    @router.get("/provider-rejected")
    def provider_rejected() -> None:
        raise ProviderRejectedError("The provider is not configured correctly for this account.")

    @router.get("/unavailable")
    def unavailable() -> None:
        raise DependencyUnavailableError("The provider is temporarily unavailable.") from TimeoutError("down")

    @router.get("/bare")
    def bare() -> None:
        raise DomainError()

    @router.get("/conflict")
    def conflict() -> None:
        raise ConflictError()

    app = build_fastapi(settings=make_settings(), title="t", routers=[router], worker_threads=4)
    return TestClient(app, raise_server_exceptions=False)


def test_each_5xx_the_api_chose_reaches_the_hooks_with_its_level(reports: list[Report]) -> None:
    client = build_client()
    assert client.get("/api/v1/not-configured").status_code == 503
    assert client.get("/api/v1/provider-rejected").status_code == 503
    assert client.get("/api/v1/unavailable").status_code == 503
    assert client.get("/api/v1/bare").status_code == 500
    # Unset configuration is expected (a warning). A provider that rejects what is configured gets the same answer,
    # but an operator has to act, as for an outage: an error.
    assert reports == [
        ("NOT_CONFIGURED", "warning"),
        ("NOT_CONFIGURED", "error"),
        ("DEPENDENCY_UNAVAILABLE", "error"),
        ("INTERNAL_ERROR", "error"),
    ]


def test_a_client_error_reaches_no_hook(reports: list[Report]) -> None:
    assert build_client().get("/api/v1/conflict").status_code == 409
    assert reports == []


def test_without_a_hook_a_5xx_is_still_answered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(observability, "server_error_reports", [])
    response = build_client().get("/api/v1/unavailable")
    assert response.status_code == 503
    assert response.json()["code"] == "DEPENDENCY_UNAVAILABLE"


def test_a_failing_hook_never_changes_the_response_nor_stops_the_others(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    heard: list[str] = []

    def explode(*_args: Any) -> None:
        raise RuntimeError("the error monitor is broken")

    monkeypatch.setattr(observability, "server_error_reports", [explode, lambda exc, level: heard.append(exc.code)])
    with caplog.at_level(logging.WARNING):
        response = build_client().get("/api/v1/unavailable")
    assert response.status_code == 503
    assert response.json()["code"] == "DEPENDENCY_UNAVAILABLE"
    assert heard == ["DEPENDENCY_UNAVAILABLE"]
    assert "error_report_failed" in [r.getMessage() for r in caplog.records]


def test_reporting_directly_never_raises(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    def explode(*_args: Any) -> None:
        raise RuntimeError("the error monitor is broken")

    monkeypatch.setattr(observability, "server_error_reports", [explode])
    with caplog.at_level(logging.WARNING):
        report_server_error(DependencyUnavailableError("The provider is temporarily unavailable."), level="error")
    assert [r.getMessage() for r in caplog.records] == ["error_report_failed"]


def test_the_throttle_lets_one_report_of_a_key_through_per_interval() -> None:
    now = [0.0]
    throttle = ErrorThrottle(60.0, 3, lambda: now[0])
    assert throttle.allow(("a",)) is True
    now[0] += 60.0 - 0.1
    assert throttle.allow(("a",)) is False
    now[0] += 0.1
    assert throttle.allow(("a",)) is True


def test_the_throttle_is_bounded() -> None:
    now = [0.0]
    throttle = ErrorThrottle(60.0, 3, lambda: now[0])
    assert [throttle.allow(("a", "b", str(i))) for i in range(5)] == [True] * 5
    assert len(throttle) <= 3
    assert throttle.allow(("a", "b", "4")) is False
