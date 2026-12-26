"""The operators' console over HTTP (spec section 10.21, BKO-01 onward).

Who may read it is the diagnostics operator policy and nothing else. What it shows is the system, never a tenant's
data: a marker planted in a payload, in a handler's and a job's error, and in a stored failure is in no answer.
"""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable, Mapping
from dataclasses import fields
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest

from app.bootstrap import declarations
from app.kernel.authorization import Access
from app.kernel.errors import ConflictError
from app.kernel.events import StoredEvent
from app.kernel.infrastructure import migrations
from app.kernel.infrastructure.db import WORKER_ROLE
from app.kernel.jobs import Job
from app.kernel.tenancy import ContextKind, VerifiedIdentity
from app.modules.backoffice import service as backoffice_service
from app.modules.backoffice.adapters import PgBackofficeRepository
from app.modules.projects.domain import ProjectCreated
from tests.conftest import Harness, superuser_query
from tests.integration.test_diagnostics_access import LOCAL, OPERATORS, asked
from tests.waiter_places import answers_to_a_burst

pytestmark = pytest.mark.db

BASE = "/api/v1/backoffice"
OUTBOX = f"{BASE}/outbox"
DEAD = f"{BASE}/outbox/dead-events"
JOBS = f"{BASE}/job-runs"
MIGRATIONS = f"{BASE}/migrations"
ROUTES = (OUTBOX, DEAD, JOBS, MIGRATIONS)
MARKER = "tenant-text-7f3a91c4"


@pytest.fixture
def operator(make_harness: Callable[..., Harness]) -> Harness:
    return make_harness(OPERATORS)


def read(h: Harness, path: str, user: str = "user_ops") -> Any:
    response = h.client.get(path, headers=h.login(user))
    assert response.status_code == 200, response.text
    return response.json()


def seed(
    h: Harness,
    status: str,
    event_type: str,
    count: int = 1,
    *,
    age: timedelta = timedelta(minutes=1),
    attempts: int = 1,
    last_error: str | None = None,
    payload: Mapping[str, object] | None = None,
) -> list[UUID]:
    """``count`` events in ``status``, each a second older than the one before, the first ``age`` old."""
    now = h.clock.now()
    ids = [uuid4() for _ in range(count)]
    for n, event_id in enumerate(ids):
        occurred = now - age - timedelta(seconds=n)
        superuser_query(
            h.database_url,
            "INSERT INTO app.outbox (id, event_type, payload, status, attempts, occurred_at, available_at, "
            "locked_until, processed_at, last_error) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                event_id,
                event_type,
                json.dumps(dict(payload or {})),
                status,
                attempts,
                occurred,
                occurred,
                now + timedelta(minutes=5) if status == "processing" else None,
                occurred if status == "processed" else None,
                last_error,
            ),
        )
    return ids


def outbox_row(h: Harness, event_id: UUID) -> tuple[Any, ...]:
    [row] = superuser_query(
        h.database_url,
        "SELECT status, attempts, available_at, locked_until, processed_at, last_error FROM app.outbox WHERE id = %s",
        (event_id,),
    )
    return row


def record_event(h: Harness, user: str = "user_a") -> None:
    """One ``projects.created`` recorded directly, outside any request, so nothing dispatches it."""
    ctx = h.container.identity.resolver.personal(VerifiedIdentity(user))
    with h.container.kernel.store.as_system() as t:
        t.record(ProjectCreated(project_id=uuid4(), user_id=ctx.user_id, org_id=None, context=ContextKind.PERSONAL))


def instant(value: str) -> datetime:
    return datetime.fromisoformat(value)


# -- Who may read it ---------------------------------------------------------------------------------------


def test_an_operator_reads_every_route(operator: Harness) -> None:
    assert [operator.client.get(p, headers=operator.login("user_ops")).status_code for p in ROUTES] == [200] * 4


@pytest.mark.parametrize(
    "request_of",
    [*ROUTES, f"{DEAD}?limit=0", f"{DEAD}?limit=9999", f"{DEAD}?cursor=not-a-cursor"],
)
@pytest.mark.parametrize(
    "settings",
    [OPERATORS, {**OPERATORS, "diagnostics_enabled": False}, {}],
    ids=["another account", "diagnostics off", "no operator listed"],
)
def test_whoever_is_no_operator_gets_the_404_the_diagnostics_give_whatever_they_send(
    make_harness: Callable[..., Harness], settings: dict[str, Any], request_of: str
) -> None:
    h = make_harness(settings)
    user = "user_a" if settings == OPERATORS else "user_ops"
    refused = h.client.get(request_of, headers=h.login(user))
    assert refused.status_code == 404, refused.text
    assert refused.headers["content-type"] == "application/problem+json"
    diagnostics = h.client.get("/api/v1/diagnostics/integrations", headers=h.login(user))
    drop = {"request_id"}
    assert {k: v for k, v in refused.json().items() if k not in drop} == {
        k: v for k, v in diagnostics.json().items() if k not in drop
    }
    assert refused.json()["code"] == "NOT_FOUND"


@pytest.mark.parametrize("path", ROUTES)
def test_without_a_session_it_is_401(operator: Harness, path: str) -> None:
    assert operator.client.get(path).status_code == 401
    assert operator.client.get(path, headers={"Authorization": "Bearer not-a-token"}).status_code == 401


@pytest.mark.parametrize(
    "settings",
    [
        OPERATORS,
        {**OPERATORS, "diagnostics_enabled": False},
        {},
        LOCAL,
        {**LOCAL, **OPERATORS},
        {**OPERATORS, "clerk_allow_impersonation": True},
    ],
    ids=["operators", "disabled", "none listed", "local", "local with operators", "actors"],
)
def test_it_answers_exactly_where_diagnostics_say_a_caller_may_use_them(
    make_harness: Callable[..., Harness], settings: dict[str, Any]
) -> None:
    h = make_harness(settings)
    for user, actor in [("user_ops", None), ("user_a", None), ("user_ops", "user_staff")]:
        if actor is not None and not settings.get("clerk_allow_impersonation"):
            continue  # the API refuses such a session before any route (403): there is nothing to compare
        for path in ROUTES:
            response = h.client.get(path, headers=h.login(user, actor))
            assert response.status_code in (200, 404), (user, actor, path, response.text)
            assert (response.status_code == 200) is asked(h, user, actor), (user, actor, path)


@pytest.mark.parametrize("path", ROUTES)
def test_no_route_changes_anything_and_none_is_a_write(operator: Harness, path: str) -> None:
    """Read-only over HTTP: no other method is routed, and a read writes no audit entry and no rate-limit counter."""
    headers = operator.login("user_ops")
    seed(operator, "dead", "projects.created", last_error="handlers failed: x")
    before = superuser_query(operator.database_url, "SELECT id, status, attempts, last_error FROM app.outbox")
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        assert operator.client.request(method, path, headers=headers).status_code == 405, method
    assert operator.client.get(path, headers=headers).status_code == 200
    assert superuser_query(operator.database_url, "SELECT id, status, attempts, last_error FROM app.outbox") == before
    assert superuser_query(operator.database_url, "SELECT count(*) FROM app.audit_log") == [(0,)]


def test_a_burst_of_reads_waits_at_its_gate_and_none_is_refused(
    make_harness: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each read is a transaction of the worker role. More at once than there are places to wait for its connections
    must queue on the event loop, not be refused, nor have others refused (ARCH-08)."""
    h = make_harness({**OPERATORS, "database_connect_timeout_seconds": 30})  # only ends a broken test
    operator = h.login("user_ops")
    assert h.client.get(JOBS, headers=operator).status_code == 200  # the user is known from here
    assert set(answers_to_a_burst(h, monkeypatch, ROUTES, operator, WORKER_ROLE)) == {200}


# -- The outbox --------------------------------------------------------------------------------------------


def test_the_counts_by_state_and_type_and_the_oldest_pending_event(operator: Harness) -> None:
    seed(operator, "pending", "projects.created", 3, age=timedelta(minutes=10))
    seed(operator, "pending", "files.removed", 1, age=timedelta(hours=2))
    seed(operator, "processing", "projects.created", 2, age=timedelta(days=1))
    seed(operator, "processed", "projects.created", 4, age=timedelta(days=2))
    seed(operator, "dead", "files.removed", 5, age=timedelta(days=3))
    body = read(operator, OUTBOX)
    assert body["states"] == [
        {"state": "pending", "events": 4, "more": False},
        {"state": "leased", "events": 2, "more": False},
        {"state": "processed", "events": 4, "more": False},
        {"state": "dead", "events": 5, "more": False},
    ]
    assert body["types"] == [
        {"event_type": "files.removed", "pending": 1, "leased": 0, "processed": 0, "dead": 5},
        {"event_type": "projects.created", "pending": 3, "leased": 2, "processed": 4, "dead": 0},
    ]
    # Older events of other states do not count as waiting.
    assert instant(body["oldest_pending_at"]) == operator.clock.now() - timedelta(hours=2)
    assert body["oldest_pending_age_seconds"] == 7200


def test_an_empty_outbox_has_every_state_at_zero_and_no_oldest_event(operator: Harness) -> None:
    body = read(operator, OUTBOX)
    assert [(s["state"], s["events"], s["more"]) for s in body["states"]] == [
        ("pending", 0, False),
        ("leased", 0, False),
        ("processed", 0, False),
        ("dead", 0, False),
    ]
    assert body["types"] == []
    assert body["oldest_pending_at"] is None
    assert body["oldest_pending_age_seconds"] is None


def test_counting_stops_at_the_cap_and_says_so_and_the_oldest_pending_event_stays_exact(
    operator: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(backoffice_service, "OUTBOX_COUNT_CAP", 5)
    seed(operator, "pending", "projects.created", 7, age=timedelta(minutes=1))  # the seventh is the oldest
    seed(operator, "dead", "projects.created", 3)
    body = read(operator, OUTBOX)
    assert body["states"][0] == {"state": "pending", "events": 5, "more": True}
    assert body["states"][3] == {"state": "dead", "events": 3, "more": False}
    assert instant(body["oldest_pending_at"]) == operator.clock.now() - timedelta(minutes=1, seconds=6)


# -- Dead events -------------------------------------------------------------------------------------------


def test_a_dead_event_shows_its_id_type_attempts_times_and_the_class_of_its_failure(operator: Harness) -> None:
    operator.container.kernel.handlers.subscribe(ProjectCreated, "test.boom", lambda event: None)
    [event_id] = seed(
        operator,
        "dead",
        "projects.created",
        age=timedelta(hours=1),
        attempts=10,
        last_error="handlers failed: test.boom",
    )
    body = read(operator, DEAD)
    assert body["next_cursor"] is None
    [item] = body["items"]
    assert set(item) == {"id", "event_type", "attempts", "occurred_at", "due_at", "failure", "handlers"}
    assert (item["id"], item["event_type"], item["attempts"]) == (str(event_id), "projects.created", 10)
    assert instant(item["occurred_at"]) == operator.clock.now() - timedelta(hours=1)
    assert instant(item["due_at"]) == instant(item["occurred_at"])
    assert (item["failure"], item["handlers"]) == ("handler_failed", ["test.boom"])


def test_only_dead_events_are_listed_newest_first_a_page_at_a_time(operator: Harness) -> None:
    dead = seed(operator, "dead", "projects.created", 5)  # newest first: the order they were seeded
    seed(operator, "pending", "projects.created", 2)
    seed(operator, "processed", "projects.created", 2)
    seen: list[str] = []
    cursor = ""
    pages = []
    while True:
        page = read(operator, f"{DEAD}?limit=2{cursor}")
        pages.append(len(page["items"]))
        seen += [item["id"] for item in page["items"]]
        if page["next_cursor"] is None:
            break
        cursor = f"&cursor={page['next_cursor']}"
    assert pages == [2, 2, 1]
    assert seen == [str(event_id) for event_id in dead]


def test_events_of_one_moment_are_each_listed_once(operator: Harness) -> None:
    """The keyset is the time and the ID, so a page boundary between equal times loses nothing."""
    now = operator.clock.now()
    ids = sorted(uuid4() for _ in range(5))
    for event_id in ids:
        superuser_query(
            operator.database_url,
            "INSERT INTO app.outbox (id, event_type, status, occurred_at) VALUES (%s, 'projects.created', 'dead', %s)",
            (event_id, now),
        )
    seen: list[str] = []
    cursor = ""
    for _ in range(5):
        page = read(operator, f"{DEAD}?limit=2{cursor}")
        seen += [item["id"] for item in page["items"]]
        if page["next_cursor"] is None:
            break
        cursor = f"&cursor={page['next_cursor']}"
    assert seen == [str(event_id) for event_id in reversed(ids)]


@pytest.mark.parametrize(
    "query", ["?limit=0", "?limit=101", "?limit=x", f"?cursor={'a' * 201}"], ids=["0", "101", "x", "long cursor"]
)
def test_a_page_is_bounded(operator: Harness, query: str) -> None:
    assert operator.client.get(DEAD + query, headers=operator.login("user_ops")).status_code == 422


def test_a_bad_cursor_is_a_bad_request(operator: Harness) -> None:
    response = operator.client.get(DEAD + "?cursor=not-a-cursor", headers=operator.login("user_ops"))
    assert (response.status_code, response.json()["code"]) == (400, "INVALID_REQUEST")


# -- What the console never shows --------------------------------------------------------------------------


def _dead_by_the_dispatcher(h: Harness) -> None:
    """One event that the real dispatcher gave up on: a handler raises with the marker in its message, and its
    payload holds the marker too."""

    def boom(event: StoredEvent) -> None:
        raise RuntimeError(f"provider said {MARKER}")

    h.container.kernel.handlers.subscribe(ProjectCreated, "test.boom", boom)
    record_event(h)
    superuser_query(h.database_url, "UPDATE app.outbox SET payload = payload || %s", (json.dumps({"note": MARKER}),))
    assert h.container.kernel.outbox.drain().dead == 1


def test_no_answer_carries_a_payload_or_the_text_of_a_failure(
    make_harness: Callable[..., Harness], caplog: pytest.LogCaptureFixture
) -> None:
    h = make_harness({**OPERATORS, "outbox_max_attempts": 1})
    _dead_by_the_dispatcher(h)
    # Stored failures that no code of this release writes, holding the marker in every place a message has.
    for last_error in (
        MARKER,
        f"handlers failed: {MARKER}",
        f"handlers failed: test.boom, {MARKER}",
        f"put off by: {MARKER}",
        f"no code of this release declares the event type {MARKER}",
        f"lease expired: the worker stopped or timed out ({MARKER})",
    ):
        seed(h, "dead", "projects.created", last_error=last_error, payload={"text": MARKER})
    for status in ("pending", "processing", "processed"):
        seed(h, status, "projects.created", last_error=MARKER, payload={"text": MARKER})

    def failing_job() -> Mapping[str, int | str | bool]:
        raise ConflictError(f"row of {MARKER}")

    h.container.kernel.jobs.register(Job("marker-job", "A job of the test.", "0 1 * * *", failing_job))
    job = h.container.kernel.jobs.get("marker-job")
    assert job is not None
    with pytest.raises(ConflictError):
        job.run()
    stored = superuser_query(
        h.database_url, "SELECT count(*) FROM app.outbox WHERE payload::text LIKE %s", (f"%{MARKER}%",)
    )
    assert stored == [(10,)]  # the marker is there to be shown, and is not

    caplog.clear()  # from here on, what reading the console logs
    caplog.set_level(logging.DEBUG)
    answers = [h.client.get(path, headers=h.login("user_ops")) for path in (*ROUTES, f"{DEAD}?limit=1")]
    assert [a.status_code for a in answers] == [200] * len(answers)
    for answer in answers:
        assert MARKER not in answer.text
        assert MARKER not in str(answer.headers)
    assert caplog.records, "the requests log their lines, which the next assertion reads"
    assert MARKER not in "".join(str(record.__dict__) for record in caplog.records)
    items = read(h, f"{DEAD}?limit=100")["items"]
    assert len(items) == 7
    assert sorted((i["failure"], tuple(i["handlers"])) for i in items) == sorted(
        [
            ("handler_failed", ("test.boom",)),  # the dispatcher's
            ("other", ()),
            ("handler_failed", ()),  # an unregistered name is dropped, not echoed
            ("handler_failed", ("test.boom",)),
            ("other", ()),
            ("other", ()),
            ("other", ()),
        ]
    )


def test_no_statement_of_the_console_reads_a_payload(operator: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[str] = []
    execute = psycopg.Cursor.execute

    def spy(self: psycopg.Cursor[Any], query: Any, *args: Any, **kwargs: Any) -> Any:
        sent.append(str(query))
        return execute(self, query, *args, **kwargs)

    seed(operator, "dead", "projects.created", payload={"text": MARKER})
    monkeypatch.setattr(psycopg.Cursor, "execute", spy)
    for path in ROUTES:
        read(operator, path)
    of_the_console = [q for q in sent if "app.outbox" in q]
    assert len(of_the_console) == 2  # the counts and the dead events
    assert not any("payload" in q or "*" in q.replace("count(*)", "") for q in of_the_console)


# -- The class of a failure, as the dispatcher writes it ---------------------------------------------------


def _only_dead_event(h: Harness) -> dict[str, Any]:
    [item] = read(h, DEAD)["items"]
    return item


@pytest.fixture
def quick(make_harness: Callable[..., Harness]) -> Harness:
    """One attempt, so that one failed round ends an event dead."""
    return make_harness({**OPERATORS, "outbox_max_attempts": 1})


def test_a_handler_that_fails_is_named(quick: Harness) -> None:
    def boom(event: StoredEvent) -> None:
        raise RuntimeError("down")

    quick.container.kernel.handlers.subscribe(ProjectCreated, "test.boom", boom)
    quick.container.kernel.handlers.subscribe(ProjectCreated, "test.fine", lambda event: None)
    record_event(quick)
    assert quick.container.kernel.outbox.drain().dead == 1
    item = _only_dead_event(quick)
    assert (item["failure"], item["handlers"]) == ("handler_failed", ["test.boom"])


def test_a_worker_that_died_is_an_expired_lease(quick: Harness) -> None:
    quick.container.kernel.handlers.subscribe(ProjectCreated, "test.fine", lambda event: None)
    record_event(quick)
    superuser_query(
        quick.database_url,
        "UPDATE app.outbox SET status = 'processing', attempts = 1, locked_until = %s",
        (quick.clock.now() - timedelta(seconds=1),),
    )
    assert quick.container.kernel.outbox.drain().claimed == 0
    assert _only_dead_event(quick)["failure"] == "lease_expired"


def test_an_event_of_a_type_no_code_declares_ends_as_unknown(quick: Harness) -> None:
    [event_id] = seed(quick, "pending", "gone.module", age=timedelta(days=8), attempts=0)
    superuser_query(quick.database_url, "UPDATE app.outbox SET available_at = %s", (quick.clock.now(),))
    assert quick.container.kernel.outbox.drain().dead == 1
    item = _only_dead_event(quick)
    assert (item["id"], item["failure"], item["handlers"]) == (str(event_id), "unknown_event_type", [])


def test_an_event_with_no_attempts_left_says_so(quick: Harness) -> None:
    quick.container.kernel.handlers.subscribe(ProjectCreated, "test.fine", lambda event: None)
    record_event(quick)
    superuser_query(quick.database_url, "UPDATE app.outbox SET attempts = 5")
    assert quick.container.kernel.outbox.drain().dead == 1
    assert _only_dead_event(quick)["failure"] == "attempts_exhausted"


# -- Jobs --------------------------------------------------------------------------------------------------

CRON = {"cron_secret": "cron-secret-test_only-0123456789abcdef0123"}
AUTH = {"Authorization": f"Bearer {CRON['cron_secret']}"}


def job_of(h: Harness, name: str) -> dict[str, Any]:
    [job] = [j for j in read(h, JOBS)["items"] if j["name"] == name]
    return job


def test_each_registered_job_is_listed_with_its_schedule_and_no_run_yet(operator: Harness) -> None:
    listed = read(operator, JOBS)["items"]
    assert [(j["name"], j["schedule"], j["description"]) for j in listed] == [
        (job.name, job.schedule, job.description) for job in operator.container.kernel.jobs.all()
    ]
    assert listed  # the core's own jobs at least
    for job in listed:
        assert job["state"] == "never"
        assert [job[key] for key in ("started_at", "ended_at", "error_type", "error_code")] == [None] * 4


def test_a_run_over_http_is_recorded_with_its_start_and_end(make_harness: Callable[..., Harness]) -> None:
    h = make_harness({**OPERATORS, **CRON})
    started = h.clock.now()
    assert h.client.get("/api/v1/jobs/prune-expired", headers=AUTH).status_code == 200
    job = job_of(h, "prune-expired")
    assert job["state"] == "succeeded"
    assert instant(job["started_at"]) == started
    assert instant(job["ended_at"]) == started
    assert (job["error_type"], job["error_code"]) == (None, None)


@pytest.mark.parametrize(
    ("error", "error_type", "error_code"),
    [(ConflictError(MARKER), "ConflictError", "CONFLICT"), (RuntimeError(MARKER), "RuntimeError", None)],
    ids=["an application error", "any other"],
)
def test_a_failed_run_is_recorded_with_the_class_and_code_of_what_it_raised(
    make_harness: Callable[..., Harness], error: Exception, error_type: str, error_code: str | None
) -> None:
    h = make_harness({**OPERATORS, **CRON})

    def fail() -> Mapping[str, int | str | bool]:
        h.clock.advance(seconds=3)
        raise error

    h.container.kernel.jobs.register(Job("sample-job", "A job of the test.", "0 1 * * *", fail))
    started = h.clock.now()
    assert h.client.get("/api/v1/jobs/sample-job", headers=AUTH).status_code >= 400
    job = job_of(h, "sample-job")
    assert (job["state"], job["error_type"], job["error_code"]) == ("failed", error_type, error_code)
    assert (instant(job["started_at"]), instant(job["ended_at"])) == (started, started + timedelta(seconds=3))


def test_a_run_shows_as_running_while_it_runs_and_the_next_one_replaces_it(operator: Harness) -> None:
    started, proceed = threading.Event(), threading.Event()

    def wait() -> Mapping[str, int | str | bool]:
        started.set()
        assert proceed.wait(60), "the test never let the job end"
        return {}

    operator.container.kernel.jobs.register(Job("sample-job", "A job of the test.", "0 1 * * *", wait))
    job = operator.container.kernel.jobs.get("sample-job")
    assert job is not None
    thread = threading.Thread(target=job.run)
    thread.start()
    try:
        assert started.wait(30)
        running = job_of(operator, "sample-job")
    finally:
        proceed.set()
        thread.join(30)
    assert (running["state"], running["ended_at"]) == ("running", None)
    assert job_of(operator, "sample-job")["state"] == "succeeded"


def test_a_run_with_no_end_longer_than_the_guards_lease_is_unfinished(operator: Harness) -> None:
    service = operator.container.backoffice.service
    service.started("prune-expired")  # and nothing ends it: the process was stopped
    operator.clock.advance(seconds=899)
    assert job_of(operator, "prune-expired")["state"] == "running"
    operator.clock.advance(seconds=1)
    assert job_of(operator, "prune-expired")["state"] == "unfinished"


def test_an_earlier_run_that_ends_late_does_not_overwrite_a_later_one(operator: Harness) -> None:
    """Two processes may run one job from the command line, which takes no lease: the record is the latest start."""
    service = operator.container.backoffice.service
    earlier = service.started("prune-expired")
    operator.clock.advance(seconds=1)
    later = service.started("prune-expired")
    earlier(RuntimeError("late"))
    assert job_of(operator, "prune-expired")["state"] == "running"
    later(None)
    assert job_of(operator, "prune-expired")["state"] == "succeeded"
    # And a start that is older than the stored one is not recorded either.
    operator.clock.advance(seconds=-10)
    service.started("prune-expired")
    assert job_of(operator, "prune-expired")["state"] == "succeeded"


def test_a_record_that_a_wrong_clock_dated_far_ahead_does_not_hide_the_runs_after_it(operator: Harness) -> None:
    """A process whose clock is a month ahead runs a job once. The runs after it must still be recorded: a console that
    went on showing that one would say "succeeded" about a job that has failed since."""
    service = operator.container.backoffice.service
    operator.clock.advance(days=30)
    service.started("prune-expired")(None)
    operator.clock.advance(days=-30)
    service.started("prune-expired")(RuntimeError("since"))
    job = job_of(operator, "prune-expired")
    assert (job["state"], job["error_type"]) == ("failed", "RuntimeError")
    assert instant(job["started_at"]) == operator.clock.now()


@pytest.mark.parametrize("phase", ["job_started", "job_ended"])
def test_a_job_runs_although_its_record_cannot_be_written(
    make_harness: Callable[..., Harness],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    phase: str,
) -> None:
    h = make_harness({**OPERATORS, **CRON})

    def down(*args: object, **kwargs: object) -> None:
        raise psycopg.OperationalError(MARKER)

    monkeypatch.setattr(PgBackofficeRepository, phase, down)
    response = h.client.get("/api/v1/jobs/prune-expired", headers=AUTH)
    assert response.status_code == 200
    assert response.json()["ok"] is True
    [line] = [r for r in caplog.records if r.message == "job_record_failed"]
    assert (line.levelname, line.job, line.error_type) == ("WARNING", "prune-expired", "DependencyUnavailableError")
    assert MARKER not in caplog.text


# -- Migrations --------------------------------------------------------------------------------------------


class Release:
    """The migration files a release carries, as the test says."""

    def __init__(self, versions: list[str] | None) -> None:
        self._versions = versions

    def versions(self) -> list[str] | None:
        return self._versions


def ledger(h: Harness) -> dict[str, datetime]:
    return dict(superuser_query(h.database_url, "SELECT version, applied_at FROM public.app_schema_migrations"))


def test_every_migration_of_the_checkout_is_applied_newest_first(operator: Harness) -> None:
    body = read(operator, MIGRATIONS)
    versions = [m.version for m in migrations.discover()]
    assert (body["files_present"], body["pending"]) == (True, 0)
    assert [item["version"] for item in body["items"]] == sorted(versions, reverse=True)
    assert {item["state"] for item in body["items"]} == {"applied"}
    applied = ledger(operator)
    assert all(instant(item["applied_at"]) == applied[item["version"]] for item in body["items"])


def test_a_file_the_database_has_not_applied_is_pending(make_harness: Callable[..., Harness]) -> None:
    versions = [m.version for m in migrations.discover()]
    h = make_harness(OPERATORS, release_migrations=Release([*versions, "20990101000000"]))
    body = read(h, MIGRATIONS)
    assert body["pending"] == 1
    assert body["items"][0] == {"version": "20990101000000", "state": "pending", "applied_at": None}
    assert {item["state"] for item in body["items"][1:]} == {"applied"}


def test_a_migration_applied_by_a_later_release_is_said_not_to_be_in_this_one(
    make_harness: Callable[..., Harness],
) -> None:
    versions = [m.version for m in migrations.discover()]
    h = make_harness(OPERATORS, release_migrations=Release(versions[:-1]))
    body = read(h, MIGRATIONS)
    assert body["pending"] == 0
    assert body["items"][0]["version"] == versions[-1]
    assert body["items"][0]["state"] == "not_in_release"
    assert {item["state"] for item in body["items"][1:]} == {"applied"}


def test_where_the_files_are_not_deployed_it_says_so_and_shows_what_is_applied(
    make_harness: Callable[..., Harness],
) -> None:
    h = make_harness(OPERATORS, release_migrations=Release(None))
    body = read(h, MIGRATIONS)
    assert (body["files_present"], body["pending"]) == (False, None)
    assert [item["version"] for item in body["items"]] == sorted(ledger(h), reverse=True)
    assert {item["state"] for item in body["items"]} == {"applied"}


# -- What the roles may do ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("role", "table", "privileges"),
    [
        ("app_api", "app.outbox", ["INSERT"]),
        ("app_api", "app.job_outcomes", []),
        ("app_api", "public.app_schema_migrations", []),
        ("app_worker", "public.app_schema_migrations", []),
        ("app_worker", "app.job_outcomes", ["SELECT", "INSERT", "UPDATE"]),
        ("app_ledger_reader", "app.outbox", []),
        ("app_ledger_reader", "app.job_outcomes", []),
    ],
)
def test_no_new_privilege_lets_a_request_read_the_outbox_or_the_consoles_tables(
    harness: Harness, role: str, table: str, privileges: list[str]
) -> None:
    held = [
        privilege
        for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE")
        if superuser_query(harness.database_url, "SELECT has_table_privilege(%s, %s, %s)", (role, table, privilege))[0][
            0
        ]
    ]
    assert held == privileges


@pytest.mark.parametrize("column", ["version", "applied_at", "checksum"])
def test_the_ledger_reader_reads_two_columns_of_the_ledger_and_not_the_third(harness: Harness, column: str) -> None:
    [(may,)] = superuser_query(
        harness.database_url,
        "SELECT has_column_privilege('app_ledger_reader', 'public.app_schema_migrations', %s, 'SELECT')",
        (column,),
    )
    assert may is (column != "checksum")


def test_only_system_work_may_call_the_ledger_function(harness: Harness) -> None:
    call = "SELECT count(*) FROM app.applied_migrations()"
    for role in ("app_api", "app_worker"):
        with psycopg.connect(harness.database_url) as conn:
            conn.execute(f"SET LOCAL ROLE {role}")
            if role == "app_api":
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    conn.execute(call)
            else:
                assert conn.execute(call).fetchone() == (len(ledger(harness)),)
    [(owner,)] = superuser_query(
        harness.database_url,
        "SELECT pg_get_userbyid(proowner) FROM pg_proc WHERE oid = 'app.applied_migrations()'::regprocedure",
    )
    assert owner == "app_ledger_reader"
    assert superuser_query(
        harness.database_url,
        "SELECT rolcanlogin, rolsuper, rolbypassrls, rolcreaterole FROM pg_roles WHERE rolname = 'app_ledger_reader'",
    ) == [(False, False, False, False)]


def test_the_console_is_offered_over_its_routes_alone(harness: Harness) -> None:
    """BKO-01: the pack offers no tool, resource, prompt or other way in: only its routes, each for operators, which
    no API key can be declared for."""
    offered = harness.container.backoffice.contribution

    assert [part.name for part in fields(offered) if getattr(offered, part.name)] == ["routers"]
    routes = {needed for _, needed in declarations([offered])}
    assert routes == {Access.OPERATOR}
