"""What the pass after a response does once the request's own events are handled (ARCH-15).

- What a handler records is handled in the same pass, step after step, under the ID of the request that began it.
- Then the pass takes what others left: events that no worker has tried although they have been due for longer than a
  request waits for a free slot. So a busy instance loses nothing to the schedule of ``drain-outbox``, and a pass does
  not take the events of a request that is about to handle them itself.
- Retries stay with that job, so an event that kills its worker never reaches an instance that answers requests a
  second time.

The slots themselves are held in ``test_outbox_jobs.py`` (``test_after_response_dispatch_never_holds_request_threads``),
and what a claim of untried events reads in ``test_outbox_claim_order.py``.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, ClassVar
from uuid import UUID, uuid4

import pytest

from app.kernel.application.outbox import OutboxDispatcher
from app.kernel.events import Delivered, DomainEvent, EventHandlers, StoredEvent
from app.kernel.http import middleware as middleware_module
from app.kernel.http import request_scope as request_scope_module
from app.kernel.infrastructure.observability import JsonFormatter
from app.kernel.request_context import (
    RequestTelemetry,
    note_unsent_telemetry,
    request_id_var,
    request_telemetry_var,
)
from app.modules.projects.domain import ProjectCreated
from tests.conftest import Harness
from tests.outbox_harness import Stopwatch, one_request, rows, seeded_event, stopwatch_for_the_pass

pytestmark = pytest.mark.db

# How long an event has been due, in seconds, before a pass takes it for one that its request left.
LEFT_AFTER = 5
CRON_SECRET = "cron-secret-test_only-0123456789abcdef0123"  # test-only value


@dataclass(frozen=True, slots=True, kw_only=True)
class StepDone(DomainEvent):
    """What a handler records when its part is done, for the handler of the next part."""

    event_type: ClassVar[str] = "chain.step_done"

    step: int


@pytest.fixture
def stopwatch(monkeypatch: pytest.MonkeyPatch) -> Stopwatch:
    return stopwatch_for_the_pass(monkeypatch)


def record_step(harness: Harness, step: int) -> None:
    """Record an event as a handler does, in a worker transaction of its own: no request dispatches it."""
    with harness.container.kernel.store.as_system() as t:
        t.record(StepDone(step=step))


def dispatcher(harness: Harness, handler: Callable[[Delivered[StepDone]], None]) -> OutboxDispatcher:
    handlers = EventHandlers()
    handlers.subscribe(StepDone, "test.handler", handler)
    return OutboxDispatcher(harness.container.kernel.store, handlers, harness.clock, max_attempts=3, lease_seconds=60)


def seeded(harness: Harness, *, due: timedelta = timedelta(0), attempts: int = 0) -> UUID:
    """A pending ``StepDone`` that falls due ``due`` from now and has been tried ``attempts`` times."""
    return seeded_event(harness, StepDone.event_type, due=due, tried=attempts)


def pass_over(harness: Harness, outbox: OutboxDispatcher, own: list[UUID], budget: float = 60) -> None:
    """The pass after the response of one request that recorded ``own``, with ``budget`` seconds."""
    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(request_scope_module, "TIME_BUDGET_SECONDS", budget)
        one_request(harness, outbox, [(event_id, StepDone) for event_id in own])


def test_what_a_handler_records_is_handled_in_the_same_pass_step_after_step(harness: Harness) -> None:
    """The text of an uploaded file is read by one handler and indexed by the next, say. The second one's event is no
    event of the request, which has ended by then."""
    steps: list[int] = []

    def begin(event: StoredEvent) -> None:
        record_step(harness, 1)

    def go_on(event: Delivered[StepDone]) -> None:
        steps.append(event.event.step)
        if event.event.step < 3:
            record_step(harness, event.event.step + 1)

    handlers = harness.container.kernel.handlers
    handlers.subscribe(ProjectCreated, "test.begin", begin)
    handlers.subscribe(StepDone, "test.go_on", go_on)
    created = harness.client.post("/api/v1/projects", json={"name": "chained"}, headers=harness.login("user_a"))
    assert created.status_code == 201
    assert steps == [1, 2, 3]
    assert list(rows(harness).values()) == [("processed", 1)] * 4


def test_what_a_handler_records_before_it_fails_is_handled_once_it_exists(harness: Harness) -> None:
    """A handler's own transaction decides whether its event exists: rolled back, there is nothing to handle."""
    handled: list[int] = []

    def handler(event: Delivered[StepDone]) -> None:
        handled.append(event.event.step)
        if event.event.step == 0:
            record_step(harness, 1)
            with harness.container.kernel.store.as_system() as t:
                t.record(StepDone(step=2))
                raise RuntimeError("after the second event, in its transaction")

    pass_over(harness, dispatcher(harness, handler), [seeded(harness)])
    assert handled == [0, 1]
    assert sorted(rows(harness).values()) == [("pending", 1), ("processed", 1)]


def test_a_pass_takes_what_others_left_and_leaves_the_retries(harness: Harness) -> None:
    """In the order they fell due. A retry is the job's, even one that fell due first: an event that keeps killing its
    worker does not take down one instance after another that answers requests."""
    own = seeded(harness)
    retry = seeded(harness, due=-timedelta(hours=1), attempts=1)
    later = seeded(harness, due=-timedelta(seconds=LEFT_AFTER))
    sooner = seeded(harness, due=-timedelta(minutes=2))
    not_due = seeded(harness, due=timedelta(minutes=1))
    handled: list[UUID] = []
    pass_over(harness, dispatcher(harness, lambda event: handled.append(event.id)), [own])
    assert handled == [own, sooner, later]
    done = ("processed", 1)
    assert rows(harness) == {own: done, sooner: done, later: done, retry: ("pending", 1), not_due: ("pending", 0)}


def test_a_pass_leaves_the_event_of_a_request_that_is_about_to_handle_it(harness: Harness) -> None:
    """Under steady traffic every pass would otherwise go on with the others' events until its time is spent, and
    handle them without the ID of the request they belong to."""
    own = seeded(harness)
    fresh = seeded(harness, due=-timedelta(seconds=LEFT_AFTER - 1))
    pass_over(harness, dispatcher(harness, lambda event: None), [own])
    assert rows(harness) == {own: ("processed", 1), fresh: ("pending", 0)}


def test_what_was_left_is_followed_through_its_steps_too(harness: Harness) -> None:
    own, left = seeded(harness), seeded(harness, due=-timedelta(minutes=1))
    handled: list[int] = []

    def go_on(event: Delivered[StepDone]) -> None:
        handled.append(event.event.step)
        if event.id == left or event.event.step == 1:
            record_step(harness, event.event.step + 1)

    pass_over(harness, dispatcher(harness, go_on), [own])
    assert handled == [0, 0, 1, 2]
    assert list(rows(harness).values()) == [("processed", 1)] * 4


def test_an_event_that_fails_in_a_pass_is_not_tried_again_by_it(harness: Harness) -> None:
    own, left = seeded(harness), seeded(harness, due=-timedelta(minutes=1))

    def fail(event: Delivered[StepDone]) -> None:
        raise RuntimeError("downstream down")

    pass_over(harness, dispatcher(harness, fail), [own])
    assert rows(harness) == {own: ("pending", 1), left: ("pending", 1)}


def test_the_requests_own_events_are_handled_whatever_the_time_left(
    harness: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    """Only what comes after them has a budget. A pass that runs out of it logs nothing: no schedule is behind, and
    another pass or the job takes the rest."""
    own = [seeded(harness), seeded(harness)]
    left = seeded(harness, due=-timedelta(minutes=1))
    handled: list[UUID] = []

    def handler(event: Delivered[StepDone]) -> None:
        handled.append(event.id)
        record_step(harness, 1)

    with caplog.at_level(logging.INFO):
        pass_over(harness, dispatcher(harness, handler), own, budget=0)
    assert sorted(handled) == sorted(own)
    assert rows(harness)[left] == ("pending", 0)
    assert sorted(rows(harness).values()) == [("pending", 0)] * 3 + [("processed", 1)] * 2
    assert [r.getMessage() for r in caplog.records] == []


@pytest.mark.parametrize("begun_by", ["the request", "another"])
def test_a_chain_without_an_end_stops_with_the_budget(harness: Harness, stopwatch: Stopwatch, begun_by: str) -> None:
    """Handlers that keep recording events keep no instance for ever: the last of them is left to another pass or to
    the job. Each takes 10 s here, the request's own the first 10 of the 60."""
    own = seeded(harness)
    left = seeded(harness, due=-timedelta(minutes=1))
    first = own if begun_by == "the request" else left

    def again(event: Delivered[StepDone]) -> None:
        stopwatch.now += 10
        if event.id == first or event.event.step > 0:
            record_step(harness, event.event.step + 1)

    pass_over(harness, dispatcher(harness, again), [own])
    pending = [("pending", 0)] * (2 if begun_by == "the request" else 1)
    assert sorted(rows(harness).values()) == pending + [("processed", 1)] * 6


def test_what_a_request_began_is_handled_under_its_id_and_what_others_left_under_none(harness: Harness) -> None:
    """A handler's log lines carry the ID, the user and the organization of the request that recorded the event, or
    whose event led to it. For an event that another request left they would name the wrong ones, so they carry none.
    What such a handler queues for analytics or error monitoring is still sent with the request, before the instance
    idles."""
    own, left = seeded(harness), seeded(harness, due=-timedelta(minutes=1))
    seen: list[tuple[int, dict[str, Any]]] = []

    def log(event: Delivered[StepDone]) -> None:
        line = JsonFormatter().format(logging.LogRecord("test", logging.INFO, "", 0, "handled", None, None))
        seen.append((event.event.step, {name: v for name, v in json.loads(line).items() if name.endswith("_id")}))
        if event.id == own:
            record_step(harness, 1)
        if event.id == left:
            record_step(harness, 2)
            note_unsent_telemetry()

    user = uuid4()
    telemetry = RequestTelemetry("req-own-events-1", user_id=user)
    id_token, telemetry_token = request_id_var.set("req-own-events-1"), request_telemetry_var.set(telemetry)
    try:
        pass_over(harness, dispatcher(harness, log), [own])
        after = (request_id_var.get(), request_telemetry_var.get())
    finally:
        request_telemetry_var.reset(telemetry_token)
        request_id_var.reset(id_token)
    of_the_request = {"request_id": "req-own-events-1", "user_id": str(user)}
    assert seen == [(0, of_the_request), (1, of_the_request), (0, {}), (2, {})]
    assert telemetry.unsent_telemetry
    assert after == ("req-own-events-1", telemetry)  # the pass changes nothing for what runs after it


def test_the_access_logs_duration_ends_with_the_response(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A pass can take a minute and more. The access log's line comes after it, and still says how long the caller
    waited."""
    watch = Stopwatch()
    monkeypatch.setattr(middleware_module, "time", watch)

    def slow(event: StoredEvent) -> None:
        watch.now += 90

    harness.container.kernel.handlers.subscribe(ProjectCreated, "test.slow", slow)
    headers = harness.login("user_a")
    with caplog.at_level(logging.INFO, logger="app.access"):
        response = harness.client.post("/api/v1/projects", json={"name": "slow to handle"}, headers=headers)
    assert response.status_code == 201
    assert watch.now == 1_090.0
    [line] = [record for record in caplog.records if record.getMessage() == "request"]
    assert (line.__dict__["status"], line.__dict__["duration_ms"]) == (201, 0)


@pytest.mark.parametrize("spent", [False, True], ids=["within its time", "out of time"])
def test_no_pass_follows_a_drain_over_http_for_what_its_handlers_recorded(
    make_harness: Callable[..., Harness], stopwatch: Stopwatch, monkeypatch: pytest.MonkeyPatch, spent: bool
) -> None:
    """The drain claims what its handlers record itself, since it is due at once, and what it leaves when its time is up
    waits like any other event. A pass after the job's response would have a budget of its own on top of the drain's,
    and the two together could outlast the function."""
    h = make_harness({"cron_secret": CRON_SECRET})
    kernel = h.container.kernel
    handled, passed = list[int](), list[str]()

    def part(event: Delivered[StepDone]) -> None:
        handled.append(event.event.step)
        if spent:
            stopwatch.now += 60
        if event.event.step == 0:
            record_step(h, 1)

    kernel.handlers.subscribe(StepDone, "test.handler", part)
    for name in ("dispatch", "dispatch_slow", "dispatch_left"):
        monkeypatch.setattr(kernel.outbox, name, lambda *args, _name=name, **kwargs: passed.append(_name))
    seeded_event(h, StepDone.event_type)
    response = h.client.get("/api/v1/jobs/drain-outbox", headers={"Authorization": f"Bearer {CRON_SECRET}"})
    assert response.status_code == 200, response.text
    assert passed == []
    assert handled == ([0] if spent else [0, 1])
    assert sorted(rows(h).values()) == ([("pending", 0), ("processed", 1)] if spent else [("processed", 1)] * 2)
