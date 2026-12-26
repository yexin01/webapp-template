"""POST /llm/check follows the diagnostics operator policy (spec section 10, LLM-06; ADR-0004 section 23).

The check spends a daily budget that every account shares, so it is an operator tool like the Integrations page:
whoever may not use diagnostics gets the 404 the diagnostics routes give, and a refused call spends neither that
person's limit nor the shared budget. The policy itself is tests/unit/test_diagnostics_access.py; here it is
shown to be the same one.

An operator's run is audited as a run from the Integrations page is (ADM-01): one entry once the check is over, with
the outcome and the request ID. A call a limit or the operator policy refuses is no run, and writes nothing.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from app.modules.llm.adapters import MockLLMProvider
from tests.conftest import Harness, superuser_query
from tests.integration.test_diagnostics import audit_rows, check
from tests.integration.test_diagnostics_access import LOCAL, OPERATORS, asked

pytestmark = pytest.mark.db

CHECK = "/api/v1/llm/check"
INTEGRATIONS = "/api/v1/diagnostics/integrations"
# The integration's own check runs only in sandbox or live mode; the provider is still the harness's mock.
SANDBOX_LLM = {"llm_mode": "sandbox", "llm_model": "test-model", "llm_api_key": "llm-" + "k" * 30}


class Exploding:
    """A provider whose check raises, as a bug in an adapter would."""

    name = "boom"

    def check(self) -> Any:
        raise RuntimeError("the adapter broke")


def test_an_operator_runs_the_check(make_harness: Callable[..., Harness]) -> None:
    h = make_harness(OPERATORS)
    response = h.client.post(CHECK, headers=h.login("user_ops"))
    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "provider": "mock",
        "model": "mock-model",
        "latency_ms": 0,
        "error_code": None,
    }


def test_anyone_else_signed_in_gets_the_404_the_diagnostics_routes_give(make_harness: Callable[..., Harness]) -> None:
    h = make_harness(OPERATORS)
    refused = h.client.post(CHECK, headers=h.login("user_a"))
    assert refused.status_code == 404
    assert refused.headers["content-type"] == "application/problem+json"
    # The same problem as the diagnostics routes answer, apart from the request ID.
    diagnostics = h.client.get(INTEGRATIONS, headers=h.login("user_a"))
    drop = {"request_id"}
    assert {k: v for k, v in refused.json().items() if k not in drop} == {
        k: v for k, v in diagnostics.json().items() if k not in drop
    }
    assert refused.json()["code"] == "NOT_FOUND"


def test_a_refused_call_spends_nothing_so_outsiders_cannot_use_up_the_shared_budget(
    make_harness: Callable[..., Harness],
) -> None:
    h = make_harness({**OPERATORS, "llm_checks_per_user_per_minute": 2, "llm_checks_global_per_day": 3})
    outsider = h.login("user_a")
    assert [h.client.post(CHECK, headers=outsider).status_code for _ in range(10)] == [404] * 10
    assert superuser_query(h.database_url, "SELECT count(*) FROM app.rate_limit_counters") == [(0,)]
    assert superuser_query(h.database_url, "SELECT count(*) FROM app.audit_log") == [(0,)]
    assert h.analytics.events == []
    # The whole budget is still there for the operators.
    first, second = h.login("user_ops"), h.login("user_second")
    assert [h.client.post(CHECK, headers=first).status_code for _ in range(2)] == [200, 200]
    assert h.client.post(CHECK, headers=second).status_code == 200  # the third check of the day
    exhausted = h.client.post(CHECK, headers=second)
    assert (exhausted.status_code, exhausted.json()["code"]) == (429, "BUDGET_EXCEEDED")


@pytest.mark.parametrize(
    "settings",
    [
        OPERATORS,
        {**OPERATORS, "diagnostics_enabled": False},
        {**OPERATORS, "diagnostics_enabled": True},
        {},
        LOCAL,
        {**LOCAL, **OPERATORS},
        {**LOCAL, "diagnostics_enabled": False},
        {**OPERATORS, "clerk_allow_impersonation": True},
    ],
    ids=["operators", "disabled", "enabled", "none listed", "local", "local with operators", "local off", "actors"],
)
def test_it_answers_exactly_where_diagnostics_say_a_caller_may_use_them(
    make_harness: Callable[..., Harness], settings: dict[str, Any]
) -> None:
    """One policy: the check runs (200) where /diagnostics/access says available, and is a 404 everywhere else,
    for a listed operator, another listed one, an account that is no operator, and an operator's impersonated session."""
    h = make_harness(settings)
    for user, actor in [("user_ops", None), ("user_second", None), ("user_a", None), ("user_ops", "user_staff")]:
        if actor is not None and not settings.get("clerk_allow_impersonation"):
            continue  # the API refuses such a session before any route (403): there is nothing to compare
        response = h.client.post(CHECK, headers=h.login(user, actor))
        assert response.status_code in (200, 404), (user, actor, response.text)
        assert (response.status_code == 200) is asked(h, user, actor), (user, actor)


def test_the_check_still_needs_a_session(make_harness: Callable[..., Harness]) -> None:
    h = make_harness(OPERATORS)
    assert h.client.post(CHECK).status_code == 401
    assert h.client.post(CHECK, headers={"Authorization": "Bearer not-a-token"}).status_code == 401


# pack:api-keys:start
def test_an_operators_key_is_no_operators_session(make_harness: Callable[..., Harness]) -> None:
    """KEY-05: as on every operator route. No scope of a key stands for being an operator, and none is offered."""
    h = make_harness(OPERATORS)
    session = h.login("user_ops")
    offered = h.client.get("/api/v1/api-keys", headers=session).json()["scopes"]
    assert "llm:check" not in offered
    body = {"name": "ops", "scopes": offered, "expires_in_days": 1}
    key = h.client.post("/api/v1/api-keys", json=body, headers=session).json()["key"]
    response = h.client.post(CHECK, headers={"Authorization": f"Bearer {key}"})
    assert (response.status_code, response.json()["detail"]) == (
        403,
        "This operation does not accept a key. Sign in with a session.",
    )
    assert superuser_query(h.database_url, "SELECT count(*) FROM app.audit_log WHERE action = 'llm:check'") == [(0,)]


# pack:api-keys:end


# --- An operator's run is audited (ADM-01) -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("provider", "status", "outcome"),
    [
        (MockLLMProvider(), 200, "succeeded"),
        (MockLLMProvider(ok=False, error_code="auth_failed"), 200, "failed"),  # the provider answers: not ok
        (Exploding(), 500, "failed"),  # the call raises
    ],
    ids=["ok", "provider says no", "raised"],
)
def test_an_operators_run_is_audited_once_with_its_outcome_and_the_request_id(
    make_harness: Callable[..., Harness], provider: Any, status: int, outcome: str
) -> None:
    h = make_harness(OPERATORS, llm_provider=provider)
    response = h.client.post(CHECK, headers={**h.login("user_ops"), "X-Request-ID": "req-llm-0001"})
    assert response.status_code == status
    assert response.headers["x-request-id"] == "req-llm-0001"
    assert audit_rows(h) == [("user_ops", None, "llm:check", "integration", "llm", outcome, "req-llm-0001")]


def test_a_run_a_limit_refuses_writes_nothing(make_harness: Callable[..., Harness]) -> None:
    """The limits come before the audited part, as in diagnostics: a 429 is no run, so it is no entry."""
    h = make_harness({**OPERATORS, "llm_checks_per_user_per_minute": 1, "llm_checks_global_per_day": 2})
    headers = h.login("user_ops")
    assert h.client.post(CHECK, headers=headers).status_code == 200
    own = h.client.post(CHECK, headers=headers)
    assert (own.status_code, own.json()["code"]) == (429, "RATE_LIMITED")
    h.clock.advance(minutes=1)
    assert h.client.post(CHECK, headers=headers).status_code == 200  # the second run of the day
    h.clock.advance(minutes=1)
    spent = h.client.post(CHECK, headers=headers)
    assert (spent.status_code, spent.json()["code"]) == (429, "BUDGET_EXCEEDED")
    assert [row[5] for row in audit_rows(h)] == ["succeeded", "succeeded"]


def test_a_run_the_concurrency_bound_refuses_writes_nothing(make_harness: Callable[..., Harness]) -> None:
    h = make_harness({**OPERATORS, "llm_max_concurrent_checks": 1})
    service = h.container.llm.service
    assert service._in_flight.acquire(blocking=False)  # another check is in flight
    try:
        assert h.client.post(CHECK, headers=h.login("user_ops")).status_code == 429
    finally:
        service._in_flight.release()
    assert audit_rows(h) == []


def test_a_run_from_the_integrations_page_is_one_diagnostics_entry_and_the_direct_route_adds_its_own(
    make_harness: Callable[..., Harness],
) -> None:
    """The probe runs the check without the route's entry, so the page's run is not audited twice."""
    h = make_harness({**OPERATORS, **SANDBOX_LLM})
    operator = h.login("user_ops")
    page = h.client.post(f"{INTEGRATIONS}/llm/check", headers={**operator, "X-Request-ID": "req-page-0001"})
    assert (page.status_code, page.json()["outcome"]) == (200, "passed")  # the check ran: it was not skipped
    assert audit_rows(h) == [("user_ops", None, "diagnostics:run", "integration", "llm", "succeeded", "req-page-0001")]
    assert h.client.post(CHECK, headers={**operator, "X-Request-ID": "req-llm-0002"}).status_code == 200
    assert audit_rows(h) == [
        ("user_ops", None, "diagnostics:run", "integration", "llm", "succeeded", "req-page-0001"),
        ("user_ops", None, "llm:check", "integration", "llm", "succeeded", "req-llm-0002"),
    ]


def test_llm_check_reports_provider_failure(make_harness: Callable[..., Harness]) -> None:
    """The Integrations page reports the provider's refusal as a failed check."""
    h = make_harness({**OPERATORS, **SANDBOX_LLM}, llm_provider=MockLLMProvider(ok=False, error_code="auth_failed"))
    body = check(h, "llm", user="user_ops")
    assert body["outcome"] == "failed"
    assert body["error_code"] == "auth_failed"
