"""The PostHog adapter in the running API: a client that fails never breaks a request, an export PostHog does not
answer never holds the outbox's after-response dispatch slots for long (ARCH-15, ADR-0003, OBS-06), and the
analytics check of /integrations sends one allowlisted event. Loopback only: no external network access."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from app.bootstrap import create_app
from app.kernel.infrastructure.posthog import PostHogAnalytics
from app.modules.projects.domain import ProjectCreated
from tests.conftest import Harness, superuser_query
from tests.stub_server import Recorded, stub_server

pytestmark = pytest.mark.db

DIAGNOSTICS = "/api/v1/diagnostics/integrations"
SANDBOX = {
    "diagnostics_operator_ids": "user_a",
    "analytics_mode": "sandbox",
    "posthog_project_api_key": "phc_test_only",
}


def check_analytics(h: Harness) -> dict[str, Any]:
    response = h.client.post(f"{DIAGNOSTICS}/analytics/check", headers=h.login("user_a"))
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def test_analytics_check_sends_allowlisted_event_and_detects_export_failure(
    make_harness: Callable[..., Harness],
) -> None:
    h = make_harness(SANDBOX)
    assert check_analytics(h)["outcome"] == "passed"
    assert [(event, props) for _, event, props in h.analytics.events] == [("integration_test_sent", {"source": "api"})]
    h.analytics.export_ok = False
    body = check_analytics(h)
    assert body["outcome"] == "failed"
    assert body["error_code"] == "export_failed"
    # The check cannot tell a failed export from a queue that did not drain, so it names both.
    assert body["summary"] == (
        "Could not confirm that PostHog accepted the test event: an export failed, "
        "or this API instance's analytics queue did not drain within the flush timeout."
    )


def test_analytics_failure_does_not_break_requests(make_harness: Callable[..., Harness]) -> None:
    class Broken:
        def capture(self, *_args: Any, **_kwargs: Any) -> None:
            raise ConnectionError("analytics down")

        def shutdown(self) -> None:
            raise ConnectionError("analytics down")

    analytics = PostHogAnalytics(api_key="phc_test_not_real", host="http://127.0.0.1:1")
    analytics._client = Broken()  # type: ignore[assignment]
    h = make_harness(analytics=analytics)
    headers = h.login("user_a")
    assert h.client.post("/api/v1/projects", json={"name": "still works"}, headers=headers).status_code == 201
    assert h.client.get("/api/v1/billing/status", headers=headers).status_code == 200  # pack:stripe


def test_a_burst_well_above_the_dispatch_slots_is_dispatched_while_posthog_hangs(
    make_harness: Callable[..., Harness], caplog: pytest.LogCaptureFixture
) -> None:
    """While PostHog does not answer, only the first exports wait out the confirm timeout (2 s):
    the next ones fail fast until the cooldown is over. So the exports never hold the after-response
    dispatch slots (DATABASE_WORKER_POOL_MAX_SIZE - 1 per process, each waited for at most
    DATABASE_CONNECT_TIMEOUT_SECONDS) for more than one confirm timeout. At the default sizes and
    timeouts, a burst of eight times the slots has every event dispatched right after its response:
    every other handler runs, and each unconfirmed export is a failed attempt the outbox retries,
    instead of an event left for drain-outbox without an attempt."""
    answer = threading.Event()

    def hang(_request: Recorded) -> tuple[int, Any]:
        answer.wait(30)
        return 200, {"status": 1}

    with stub_server(hang) as stub:
        h = make_harness(analytics=PostHogAnalytics(api_key="phc_test_only", host=stub.url))
        slots = h.container.settings.database_worker_pool_max_size - 1
        writes = 8 * slots
        delivered: list[UUID] = []
        h.container.kernel.handlers.subscribe(ProjectCreated, "test.other_module", lambda e: delivered.append(e.id))
        headers = [h.login(f"user_{i}") for i in range(writes)]
        statuses: list[int] = []
        try:
            # One event loop for every request, as in one server process: they share the dispatch slots.
            with (
                caplog.at_level(logging.WARNING),
                TestClient(create_app(h.container), raise_server_exceptions=False) as client,
            ):
                together = threading.Barrier(writes)

                def write(i: int) -> None:
                    together.wait(10)
                    r = client.post("/api/v1/projects", json={"name": f"p{i}"}, headers=headers[i])
                    statuses.append(r.status_code)

                threads = [threading.Thread(target=write, args=(i,)) for i in range(writes)]
                for thread in threads:
                    thread.start()
                for thread in threads:
                    thread.join(30)
        finally:
            answer.set()
    assert statuses == [201] * writes
    rows = superuser_query(h.database_url, "SELECT status, attempts, last_error FROM app.outbox")
    assert [(status, attempts) for status, attempts, _ in rows] == [("pending", 1)] * writes
    assert all("projects.analytics" in error for _, _, error in rows)
    assert len(delivered) == writes
    assert [r for r in caplog.records if r.getMessage() == "after_response_dispatch_deferred"] == []
    assert len(stub.requests) <= slots  # one send per slot at most: the others failed fast
