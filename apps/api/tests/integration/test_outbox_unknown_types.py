"""An event of a type this release does not know stays in the queue (ARCH-15).

A release records events of a new type and is rolled back: the release that runs after it has no class for them, and no
handler. Marked processed, they would be gone without a word, and pruned with the others. They wait instead, at no cost of
an attempt, for a release that knows them, and one that has waited as long as an event may be put off fails like any
other, so that it ends dead, where somebody sees it. A type that the code declares and nothing subscribes to is another
matter: nobody wants it, so it is processed.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import ClassVar
from uuid import UUID

import pytest

from app.kernel.application.outbox import OutboxDispatcher
from app.kernel.events import PUT_OFF_LIMIT, DomainEvent, EventHandlers
from tests.conftest import Harness, superuser_query
from tests.outbox_harness import seeded_event

pytestmark = pytest.mark.db

UNKNOWN = "vanished.happened"


@dataclass(frozen=True, slots=True, kw_only=True)
class Unheard(DomainEvent):
    """Declared, and nothing subscribes to it."""

    event_type: ClassVar[str] = "unknown_types.unheard"


def dispatcher(harness: Harness, registry: EventHandlers | None = None) -> OutboxDispatcher:
    return OutboxDispatcher(
        harness.container.kernel.store, registry or EventHandlers(), harness.clock, max_attempts=3, lease_seconds=60
    )


def row(harness: Harness, event_id: UUID) -> tuple[str, int, datetime, str | None]:
    [found] = superuser_query(
        harness.database_url,
        "SELECT status, attempts, available_at, last_error FROM app.outbox WHERE id = %s",
        (event_id,),
    )
    return found  # type: ignore[return-value]


def test_an_event_of_a_type_no_code_declares_waits(harness: Harness, caplog: pytest.LogCaptureFixture) -> None:
    event_id = seeded_event(harness, UNKNOWN)
    with caplog.at_level(logging.WARNING):
        report = dispatcher(harness).drain()
    assert report.counts() == {"claimed": 1, "processed": 0, "retried": 0, "dead": 0, "superseded": 0, "put_off": 1}
    assert report.failures == []
    status, attempts, available_at, error = row(harness, event_id)
    assert (status, attempts) == ("pending", 0)
    assert available_at == harness.clock.now() + timedelta(hours=1)
    assert error == "no code of this release declares the event type"
    [warning] = [r for r in caplog.records if r.getMessage() == "outbox_event_type_unknown"]
    assert (warning.levelno, warning.event_id, warning.event_type) == (  # type: ignore[attr-defined]
        logging.WARNING,
        str(event_id),
        UNKNOWN,
    )


def test_a_release_that_declares_the_type_handles_it(harness: Harness) -> None:
    """The release is deployed again: the event waited, with every attempt it had."""
    event_id = seeded_event(harness, "vanished.again")
    assert dispatcher(harness).drain().put_off == 1

    @dataclass(frozen=True, slots=True, kw_only=True)
    class Back(DomainEvent):
        event_type: ClassVar[str] = "vanished.again"

    seen: list[tuple[UUID, int]] = []
    registry = EventHandlers()
    registry.subscribe(Back, "test.back", lambda event: seen.append((event.id, event.attempts)))
    harness.clock.advance(hours=1)
    assert dispatcher(harness, registry).drain().processed == 1
    assert seen == [(event_id, 1)]
    assert row(harness, event_id)[:2] == ("processed", 1)


def test_one_too_old_to_wait_fails_and_ends_dead(harness: Harness, caplog: pytest.LogCaptureFixture) -> None:
    event_id = seeded_event(harness, UNKNOWN, age=PUT_OFF_LIMIT + timedelta(seconds=1))
    outbox = dispatcher(harness)
    with caplog.at_level(logging.WARNING):
        report = outbox.drain()
        assert (report.retried, report.put_off) == (1, 0)
        assert report.failures == [f"{UNKNOWN}:{event_id}"]
        for wait in (30, 60):
            harness.clock.advance(seconds=wait)
            outbox.drain()
    assert row(harness, event_id)[:2] == ("dead", 3)
    [dead] = [r for r in caplog.records if r.getMessage() == "outbox_event_dead"]
    assert (dead.event_id, dead.event_type) == (str(event_id), UNKNOWN)  # type: ignore[attr-defined]


def test_the_pass_after_a_response_keeps_it_too(harness: Harness) -> None:
    """It is one no worker has tried, so the pass takes it once it was left, as it takes any other."""
    event_id = seeded_event(harness, UNKNOWN, due=-timedelta(seconds=10))
    report = dispatcher(harness).dispatch_left(left_after=timedelta(seconds=5), deadline=time.monotonic() + 60)
    assert (report.put_off, report.processed) == (1, 0)
    assert row(harness, event_id)[:2] == ("pending", 0)


def test_it_holds_back_nothing(harness: Harness) -> None:
    unknown = seeded_event(harness, UNKNOWN, due=-timedelta(minutes=1))
    known = seeded_event(harness, Unheard.event_type)
    report = dispatcher(harness).drain()
    assert (report.put_off, report.processed) == (1, 1)
    assert row(harness, unknown)[0] == "pending"
    assert row(harness, known)[:2] == ("processed", 1)  # declared, so it is processed although nothing subscribes
