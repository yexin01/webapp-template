"""The LLM check's limits and resilience: an outage stays inside the feature, the caller's own limit is told apart
from the budget every account shares (LLM-02), and a per-instance bound caps the checks in flight (LLM-05)."""

from __future__ import annotations

from typing import Any

import pytest

from app.modules.llm.adapters import MockLLMProvider

pytestmark = pytest.mark.db

# The LLM check is an operator tool (the diagnostics policy): the users of these tests are operators.
OPERATOR_A = {"diagnostics_operator_ids": "user_a"}
OPERATORS_A_AND_B = {"diagnostics_operator_ids": "user_a,user_b"}


def test_llm_outage_only_affects_llm_feature(make_harness: Any) -> None:
    h = make_harness(OPERATOR_A, llm_provider=MockLLMProvider(ok=False, error_code="unavailable"))
    headers = h.login("user_a")
    body = h.client.post("/api/v1/llm/check", headers=headers).json()
    assert body["ok"] is False
    assert body["error_code"] == "unavailable"
    assert h.client.get("/api/v1/projects", headers=headers).status_code == 200


def test_llm_per_user_and_global_limits(make_harness: Any) -> None:
    h = make_harness({"llm_checks_per_user_per_minute": 2, "llm_checks_global_per_day": 3, **OPERATORS_A_AND_B})
    a, b = h.login("user_a"), h.login("user_b")
    responses = [h.client.post("/api/v1/llm/check", headers=a) for _ in range(3)]
    assert [r.status_code for r in responses] == [200, 200, 429]
    assert responses[2].json()["code"] == "RATE_LIMITED"  # the caller's own limit
    assert h.client.post("/api/v1/llm/check", headers=b).status_code == 200  # global count reaches 3
    exhausted = h.client.post("/api/v1/llm/check", headers=b)
    assert exhausted.status_code == 429
    assert exhausted.json()["code"] == "BUDGET_EXCEEDED"  # LLM-02: told apart from the caller's own limit
    assert int(exhausted.headers["Retry-After"]) > 60
    h.clock.advance(minutes=1)
    still_over = h.client.post("/api/v1/llm/check", headers=a)
    assert still_over.json()["code"] == "BUDGET_EXCEEDED"  # the daily budget outlasts the per-user window


def test_llm_check_refused_by_the_concurrency_bound_uses_no_quota(make_harness: Any) -> None:
    h = make_harness({"llm_checks_per_user_per_minute": 1, "llm_max_concurrent_checks": 1, **OPERATOR_A})
    headers = h.login("user_a")
    service = h.container.llm.service
    assert service._in_flight.acquire(blocking=False)  # another check is in flight
    try:
        assert h.client.post("/api/v1/llm/check", headers=headers).status_code == 429
    finally:
        service._in_flight.release()
    assert h.client.post("/api/v1/llm/check", headers=headers).status_code == 200  # the quota is untouched


def test_llm_checks_in_flight_are_bounded_per_instance(make_harness: Any) -> None:
    """LLM-05: a per-instance concurrency bound, on top of the per-user and global limits."""
    import threading

    from app.modules.llm.domain import LLMCheckResult

    entered, release = threading.Event(), threading.Event()

    class Slow:
        name = "slow"

        def check(self) -> LLMCheckResult:
            entered.set()
            assert release.wait(10)
            return LLMCheckResult(ok=True, provider="slow", model="m", latency_ms=1, error_code=None)

    h = make_harness({"llm_max_concurrent_checks": 1, **OPERATORS_A_AND_B}, llm_provider=Slow())
    codes: list[int] = []
    first = threading.Thread(
        target=lambda: codes.append(h.client.post("/api/v1/llm/check", headers=h.login("user_a")).status_code)
    )
    first.start()
    assert entered.wait(10)
    second = h.client.post("/api/v1/llm/check", headers=h.login("user_b"))
    release.set()
    first.join(10)
    assert second.status_code == 429
    assert codes == [200]
