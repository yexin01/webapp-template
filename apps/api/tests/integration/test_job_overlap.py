"""Every job tolerates a concurrent run of itself (ARCH-16).

``app.kernel.jobs`` states the rule: "A job must be safe to run repeatedly, or concurrently with itself". The
guard that single-flights a job covers the HTTP route only: the command line starts a job unguarded, so it can
overlap a scheduled run or another command. The test goes through the registry, so a job that a module adds later
is held to the rule as soon as it is registered.
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.kernel.jobs import Job
from app.kernel.tenancy import ContextKind, Role, VerifiedIdentity
from app.modules.identity.domain import ExternalMembership
from app.modules.projects.domain import ProjectCreated
from tests.conftest import Harness, superuser_query

pytestmark = pytest.mark.db

OLD = datetime(2026, 1, 1, tzinfo=UTC)  # long before the harness's clock (June 2026), so past every retention
BACKLOG = 2_500  # rows past retention: more than two prune batches, so two runs overlap while they delete


def seed_work(h: Harness) -> None:
    """Give every job something to do: events to dispatch and to prune, windows and idempotency keys to prune, and the
    work of each module's own job, such as an organization membership that is stale."""
    for i in range(10):
        ctx = h.container.identity.resolver.personal(VerifiedIdentity(f"user_{i}"))
        with h.container.kernel.store.as_system() as t:
            t.record(
                ProjectCreated(project_id=uuid.uuid4(), user_id=ctx.user_id, org_id=None, context=ContextKind.PERSONAL)
            )
    superuser_query(
        h.database_url,
        "INSERT INTO app.outbox (id, event_type, payload, occurred_at, available_at, status, attempts, processed_at) "
        "SELECT gen_random_uuid(), 'projects.created', '{}'::jsonb, %s, %s, 'processed', 1, %s "
        "FROM generate_series(1, %s)",
        (OLD, OLD, OLD, BACKLOG),
    )
    superuser_query(
        h.database_url,
        "INSERT INTO app.rate_limit_counters (bucket_key, window_start, hits) SELECT 'k' || g, %s, 1 "
        "FROM generate_series(1, %s) g",
        (OLD, BACKLOG),
    )
    superuser_query(
        h.database_url,
        "INSERT INTO app.idempotency_keys (user_id, method, route, idempotency_key, fingerprint, status, body, "
        "created_at, expires_at) SELECT %s, 'POST', '/projects', 'k' || g, sha256(g::text::bytea), 201, '{}', %s, %s "
        "FROM generate_series(1, %s) g",
        (ctx.user_id, OLD - timedelta(hours=24), OLD, BACKLOG),
    )
    # pack:stripe:start
    # A customer for reconcile-billing to compare with Stripe.
    checkout = h.client.post(
        "/api/v1/billing/checkout",
        json={"plan": "pro_monthly"},
        headers={**h.login("user_payer"), "Idempotency-Key": uuid.uuid4().hex},
    )
    assert checkout.status_code == 200
    # pack:stripe:end
    h.directory.set("user_member", [ExternalMembership("org_q", Role.MEMBER)])
    assert h.client.get("/api/v1/orgs/org_q/projects", headers=h.login("user_member")).status_code == 200
    h.directory.set("user_member", [])  # removed in the identity provider, and the mirror is now past its staleness
    h.clock.advance(seconds=h.container.settings.membership_max_staleness_seconds + 1)


def outstanding(h: Harness) -> dict[str, int]:
    """The work the jobs were given, counted: all of it is done once every job has run."""

    def count(sql: str, *params: Any) -> int:
        return int(superuser_query(h.database_url, sql, params)[0][0])

    return {
        "pending events": count("SELECT count(*) FROM app.outbox WHERE status = 'pending'"),
        "events past retention": count("SELECT count(*) FROM app.outbox WHERE processed_at <= %s", OLD),
        "windows past retention": count("SELECT count(*) FROM app.rate_limit_counters WHERE window_start <= %s", OLD),
        "expired keys": count("SELECT count(*) FROM app.idempotency_keys WHERE expires_at <= %s", OLD),
        "stale memberships": count("SELECT count(*) FROM app.organization_memberships"),
    }


def run_twice_at_once(job: Job) -> list[Mapping[str, Any] | BaseException]:
    """What each of two simultaneous runs of the job returned, or raised."""
    outcomes: list[Mapping[str, Any] | BaseException] = []
    together = threading.Barrier(2)

    def run() -> None:
        try:
            together.wait(10)
            outcomes.append(job.run())
        except BaseException as error:  # noqa: BLE001 - kept as the outcome, so the test can name the job that failed
            outcomes.append(error)

    threads = [threading.Thread(target=run) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(120)
    assert [thread for thread in threads if thread.is_alive()] == [], f"{job.name} did not finish"
    return outcomes


def test_every_registered_job_tolerates_a_concurrent_run_of_itself(harness: Harness) -> None:
    """Two simultaneous runs of each job both end without an error, and between them leave none of the work undone."""
    jobs = harness.container.kernel.jobs.all()
    assert jobs, "no job is registered: the test would hold nothing"
    seed_work(harness)
    assert all(outstanding(harness).values()), outstanding(harness)  # every kind of work is there to be done
    outcomes = {job.name: run_twice_at_once(job) for job in jobs}
    failures = [
        f"{name}: {outcome!r}"
        for name, each in outcomes.items()
        for outcome in each
        if isinstance(outcome, BaseException)
    ]
    assert failures == []
    assert {name: len(each) for name, each in outcomes.items()} == {job.name: 2 for job in jobs}
    assert outstanding(harness) == {
        "pending events": 0,
        "events past retention": 0,
        "windows past retention": 0,
        "expired keys": 0,
        "stale memberships": 0,
    }
