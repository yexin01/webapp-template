"""The assistant's bounds (AST-02): their defaults, what a value may be, and the threads a run holds."""

from __future__ import annotations

from typing import Any

import pytest

from app.kernel.infrastructure.config import ConfigError
from app.settings import request_thread_reservations
from tests.conftest import make_settings


def test_the_defaults_bound_a_run() -> None:
    settings = make_settings()
    assert settings.assistant_instructions is None
    assert settings.assistant_max_steps == 8
    assert settings.assistant_run_seconds == 120
    assert settings.assistant_runs_per_user_per_minute == 10
    assert settings.assistant_max_concurrent_runs == 4


@pytest.mark.parametrize(
    "override",
    [
        {"assistant_max_steps": 0},
        {"assistant_max_steps": 17},
        {"assistant_run_seconds": 9},
        {"assistant_run_seconds": 601},
        {"assistant_runs_per_user_per_minute": 0},
        {"assistant_max_concurrent_runs": 0},
        {"assistant_max_concurrent_runs": 17},
        {"assistant_instructions": "x" * 4001},
    ],
    ids=lambda o: next(iter(o)),
)
def test_a_value_outside_its_bound_stops_startup(override: dict[str, Any]) -> None:
    with pytest.raises(ConfigError, match=next(iter(override)).upper()):
        make_settings(**override)


def test_a_run_holds_no_request_thread_but_declares_its_bound() -> None:
    [reservation] = [
        r for r in request_thread_reservations(make_settings()) if r.setting == "ASSISTANT_MAX_CONCURRENT_RUNS"
    ]
    assert reservation.threads == 0
    assert "thread of its own" in reservation.reason
