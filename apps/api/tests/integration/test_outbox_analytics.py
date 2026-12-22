"""Outbox analytics handlers: a redelivery is the same provider event, and an event counts as
processed only once its export is confirmed (ARCH-15, ADR-0003, OBS-06)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest

from app.kernel.events import StoredEvent
from app.kernel.tenancy import ContextKind, VerifiedIdentity
from app.modules.projects.domain import ProjectCreated
from tests.conftest import Harness, superuser_query

pytestmark = pytest.mark.db


class WorkerDied(BaseException):
    """The process running the handlers died, or the platform stopped it."""


def record_project_created(harness: Harness, user: str = "user_a") -> None:
    """Record one event outside any request, so nothing dispatches it."""
    ctx = harness.container.identity.resolver.personal(VerifiedIdentity(user))
    with harness.container.kernel.store.as_system() as t:
        t.record(ProjectCreated(project_id=uuid4(), user_id=ctx.user_id, org_id=None, context=ContextKind.PERSONAL))


def outbox_row(harness: Harness) -> tuple[Any, ...]:
    """The only outbox event: (id, occurred_at, status, attempts, available_at, last_error)."""
    (row,) = superuser_query(
        harness.database_url,
        "SELECT id, occurred_at, status, attempts, available_at, last_error FROM app.outbox",
    )
    return row


def test_an_unconfirmed_export_is_retried_with_backoff_then_processed(harness: Harness) -> None:
    """The handler waits for the analytics provider to confirm the export. Until it does, the event
    is a failed attempt, retried with backoff, and the retry is the same provider event: the outbox
    event's ID and the time it occurred, never the time of the retry."""
    record_project_created(harness)
    event_id, occurred_at, *_ = outbox_row(harness)
    outbox = harness.container.kernel.outbox
    harness.analytics.export_ok = False

    assert outbox.drain().summary() == {
        "claimed": 1,
        "processed": 0,
        "retried": 1,
        "dead": 0,
        "superseded": 0,
        "put_off": 0,
        "budget_spent": False,
    }
    _, _, status, attempts, available_at, error = outbox_row(harness)
    assert (status, attempts) == ("pending", 1)
    assert available_at == harness.clock.now() + timedelta(seconds=30)
    assert "projects.analytics" in error
    assert outbox.drain().claimed == 0  # backoff: not due yet

    harness.analytics.export_ok = True
    harness.clock.advance(seconds=30)
    assert outbox.drain().processed == 1
    assert outbox_row(harness)[2:4] == ("processed", 2)
    assert [e[1:] for e in harness.analytics.events] == [("project_created", {"context": "personal"})] * 2
    assert harness.analytics.identities == [(event_id, occurred_at)] * 2


def test_a_project_whose_export_is_unconfirmed_is_exported_later_as_the_same_event(harness: Harness) -> None:
    """After-response dispatch cannot confirm the export: the request still succeeds (OBS-06), the
    event stays pending, and drain-outbox sends it later, stamped with the time it occurred."""
    harness.analytics.export_ok = False
    r = harness.client.post("/api/v1/projects", json={"name": "tracked"}, headers=harness.login("user_a"))
    assert r.status_code == 201
    event_id, occurred_at, status, attempts, _, error = outbox_row(harness)
    assert (status, attempts) == ("pending", 1)
    assert "projects.analytics" in error

    harness.analytics.export_ok = True
    harness.clock.advance(minutes=5)
    assert harness.container.kernel.outbox.drain().processed == 1
    assert [e[1:] for e in harness.analytics.events] == [("project_created", {"context": "personal"})] * 2
    assert harness.analytics.identities == [(event_id, occurred_at)] * 2


def test_a_redelivery_after_the_worker_died_sends_the_same_event(harness: Harness) -> None:
    """The worker exported the event and died before recording the outcome. Once the lease expires
    the event is delivered again, as the same provider event, which the provider deduplicates."""
    kernel = harness.container.kernel
    died: list[StoredEvent] = []

    def die_once(event: StoredEvent) -> None:
        if not died:
            died.append(event)
            raise WorkerDied

    kernel.handlers.subscribe(ProjectCreated, "test.worker_dies", die_once)  # runs after projects.analytics
    record_project_created(harness)
    event_id, occurred_at, *_ = outbox_row(harness)
    with pytest.raises(WorkerDied):
        kernel.outbox.drain()
    harness.clock.advance(seconds=harness.container.settings.outbox_lease_seconds + 1)
    assert kernel.outbox.drain().retried == 1  # the expired lease is a failed attempt
    harness.clock.advance(seconds=30)
    assert kernel.outbox.drain().processed == 1
    assert [e[1] for e in harness.analytics.events] == ["project_created", "project_created"]
    assert harness.analytics.identities == [(event_id, occurred_at)] * 2
