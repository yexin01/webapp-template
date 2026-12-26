"""The notifications (design §11, NTF-01 to NTF-06): what a module sends through the kernel's port, what its user finds
and may do with it over HTTP, and how long it is kept.

The kinds here are the tests' own, so that these hold in an app without any module that sends a notice.
"""

from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any, cast

import psycopg
import pytest

from app.kernel.notices import Notice, NoticeKind
from app.kernel.tenancy import Role
from app.modules.identity.domain import ExternalMembership
from app.modules.notifications.adapters import PgNotificationRepository
from app.modules.notifications.domain import KEEP, KEEP_READ
from tests.conftest import Harness, superuser_query
from tests.waiting import wait_until

pytestmark = pytest.mark.db

API = "/api/v1/notifications"
HAPPENED = NoticeKind("tests.happened", "Something happened")
OTHER = NoticeKind("tests.other", "Something else happened")
GUARDS = NoticeKind("tests.guards", "Somebody changed your account", can_turn_off=False)
UNKNOWN_ID = "00000000-0000-4000-8000-000000000000"


@pytest.fixture
def app(harness: Harness) -> Harness:
    harness.container.kernel.notice_kinds.register([HAPPENED, OTHER])
    return harness


def user_id(h: Harness, external_user_id: str = "user_a") -> uuid.UUID:
    return h.context(external_user_id).user_id


def send(h: Harness, to: str = "user_a", **values: Any) -> None:
    key = values.pop("key", f"tests.happened:{uuid.uuid4()}")
    given = {"kind": HAPPENED.name, "title": "It happened", **values}
    h.container.kernel.notifier.notify(Notice(user_id=user_id(h, to), key=key, **given))


def listed(h: Harness, user: str = "user_a", **params: Any) -> Any:
    response = h.client.get(API, params=params, headers=h.login(user))
    assert response.status_code == 200, response.text
    return response.json()


def titles(h: Harness, user: str = "user_a") -> list[str]:
    return [item["title"] for item in listed(h, user)["items"]]


def stored(h: Harness) -> int:
    return superuser_query(h.database_url, "SELECT count(*) FROM app.notifications")[0][0]


def read_all(h: Harness, up_to: str, user: str = "user_a") -> Any:
    return h.client.post(f"{API}/read-all", json={"up_to": up_to}, headers=h.login(user))


def read_one(h: Harness, notification_id: str, user: str = "user_a") -> Any:
    return h.client.post(f"{API}/{notification_id}/read", headers=h.login(user))


def prefer(h: Harness, kind: str, enabled: bool, user: str = "user_a") -> Any:
    return h.client.put(f"{API}/preferences/{kind}", json={"enabled": enabled}, headers=h.login(user))


# -- Sending -----------------------------------------------------------------------------------------------------------


def test_a_notice_is_in_its_users_list_newest_first_and_counted_as_unread(app: Harness) -> None:
    send(app, title="first")
    app.clock.advance(seconds=1)
    send(app, title="second", body="More about it.", link="/dashboard", kind=OTHER.name)

    found = listed(app)

    assert (found["unread"], found["more_unread"], found["next_cursor"]) == (2, False, None)
    newest = found["items"][0]
    assert {k: newest[k] for k in ("kind", "title", "body", "link", "read_at")} == {
        "kind": OTHER.name,
        "title": "second",
        "body": "More about it.",
        "link": "/dashboard",
        "read_at": None,
    }
    assert [item["title"] for item in found["items"]] == ["second", "first"]
    assert datetime.fromisoformat(newest["created_at"]) == app.clock.now()


def test_the_same_key_for_the_same_user_is_one_notification(app: Harness) -> None:
    """NTF-02: an outbox handler runs at least once."""
    send(app, key="tests.happened:1", title="once")
    send(app, key="tests.happened:1", title="again")
    # The key is the user's, not the kind's: two kinds keyed by one event's id alone would be one notification.
    send(app, key="tests.happened:1", title="of another kind", kind=OTHER.name)
    assert titles(app) == ["once"]

    send(app, "user_b", key="tests.happened:1", title="theirs")
    assert titles(app, "user_b") == ["theirs"]


def test_the_same_key_sent_twice_at_once_is_one_notification(app: Harness) -> None:
    """Two deliveries of one event that overlap: each waits for the user's turn, and the second finds the key."""
    user_id(app)
    errors: list[BaseException] = []

    def deliver() -> None:
        try:
            send(app, key="tests.happened:twice")
        except BaseException as error:  # noqa: BLE001 - reported by the assertion below
            errors.append(error)

    with psycopg.connect(app.database_url) as held, held.transaction():
        held.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"notifications:{user_id(app)}",))
        threads = [threading.Thread(target=deliver) for _ in range(2)]
        for thread in threads:
            thread.start()
        wait_until(
            lambda: (
                superuser_query(
                    app.database_url,
                    "SELECT count(*) FROM pg_stat_activity "
                    "WHERE datname = current_database() AND wait_event_type = 'Lock'",
                )[0][0]
                == 2
            ),
            "both deliveries waiting for the user's turn",
        )
    for thread in threads:
        thread.join(timeout=10)

    assert errors == []
    assert stored(app) == 1


def test_a_notice_of_a_kind_its_user_turned_off_is_not_stored(app: Harness) -> None:
    """NTF-03: and it is asked when the notice is written, not when its event was recorded."""
    assert prefer(app, HAPPENED.name, False).json() == {
        "kind": HAPPENED.name,
        "label": HAPPENED.label,
        "enabled": False,
    }
    send(app, title="unwanted")
    send(app, title="wanted", kind=OTHER.name)
    send(app, "user_b", title="theirs")
    assert (titles(app), titles(app, "user_b")) == (["wanted"], ["theirs"])

    assert prefer(app, HAPPENED.name, True).status_code == 200
    send(app, title="wanted again")
    assert titles(app) == ["wanted again", "wanted"]


def test_a_notice_is_refused_while_a_requests_transaction_is_open(app: Harness) -> None:
    """NTF-02: it commits on its own. A request that then rolled back would have told its user of something that did
    not happen, and one that had just made the user's own row would tell nothing at all."""
    database = app.container.kernel.database
    ctx = app.context("user_a")
    scope = database.begin_request_scope()
    try:
        with app.container.kernel.transactions(PgNotificationRepository).as_tenant(ctx) as t:
            t.repo.turned_off(ctx.user_id)  # the request's transaction is open now
        with pytest.raises(RuntimeError, match="inside a request"):
            send(app)
    finally:
        if (commit := database.end_request_scope(scope, error=None)) is not None:
            commit()
    assert stored(app) == 0

    send(app)  # once the request's transaction is over, as from an outbox handler
    assert stored(app) == 1


def test_a_deleted_user_gets_nothing(app: Harness) -> None:
    """AUTH-07: an event of theirs may still be on its way."""
    deleted = user_id(app)
    superuser_query(app.database_url, "UPDATE app.users SET deleted_at = now() WHERE id = %s", (deleted,))
    app.container.kernel.notifier.notify(Notice(user_id=deleted, kind=HAPPENED.name, title="late", key="tests:late"))
    assert stored(app) == 0


def test_a_user_who_does_not_exist_gets_nothing(app: Harness) -> None:
    app.container.kernel.notifier.notify(Notice(user_id=uuid.uuid4(), kind=HAPPENED.name, title="t", key="tests:none"))
    assert stored(app) == 0


def test_a_notice_about_an_organization_reaches_members_only_and_is_shown_while_they_are(app: Harness) -> None:
    """NTF-01."""
    app.directory.set("user_a", [ExternalMembership("org_acme", Role.MEMBER)])
    org = app.context("user_a", "org_acme").org_id
    send(app, title="about acme", org_id=org)
    send(app, "user_b", title="not a member", org_id=org)
    assert (titles(app), titles(app, "user_b"), stored(app)) == (["about acme"], [], 1)

    superuser_query(app.database_url, "DELETE FROM app.organization_memberships WHERE org_id = %s", (org,))
    found = listed(app)
    assert (found["items"], found["unread"]) == ([], 0)


def test_a_notification_names_the_organization_it_is_about(app: Harness) -> None:
    """NTF-01: by its Clerk ID, as the /orgs/{org_id} paths do, so that the page can say which workspace it is about."""
    app.directory.set("user_a", [ExternalMembership("org_acme", Role.MEMBER)])
    send(app, title="about me")
    app.clock.advance(seconds=1)
    send(app, title="about acme", org_id=app.context("user_a", "org_acme").org_id)

    assert [(i["title"], i["org_id"]) for i in listed(app)["items"]] == [("about acme", "org_acme"), ("about me", None)]


def test_no_log_line_holds_what_a_notice_says(app: Harness, caplog: pytest.LogCaptureFixture) -> None:
    """NTF-06."""
    with caplog.at_level(logging.DEBUG):
        send(app, title="SECRET-TITLE", body="SECRET-BODY", link="/dashboard")
        found = listed(app)
        read_one(app, found["items"][0]["id"])
        read_all(app, found["items"][0]["id"])
    everything = " ".join(str(record.__dict__) for record in caplog.records)
    assert "SECRET" not in everything


# -- Reading -----------------------------------------------------------------------------------------------------------


def test_nobody_reads_or_marks_another_users_notification(app: Harness) -> None:
    """NTF-01: a notification of another is as one that does not exist."""
    send(app, title="mine")
    mine = listed(app)["items"][0]["id"]

    assert listed(app, "user_b") == {"items": [], "next_cursor": None, "unread": 0, "more_unread": False}
    assert read_one(app, mine, "user_b").status_code == 404
    assert read_all(app, mine, "user_b").status_code == 404
    assert listed(app)["unread"] == 1


def test_marking_one_as_read_answers_the_new_count_and_repeating_it_changes_nothing(app: Harness) -> None:
    send(app, title="first")
    send(app, title="second")
    first = listed(app)["items"][1]["id"]

    assert read_one(app, first).json() == {"unread": 1, "more_unread": False}
    read_at = listed(app)["items"][1]["read_at"]
    app.clock.advance(minutes=5)
    assert read_one(app, first).json() == {"unread": 1, "more_unread": False}
    assert listed(app)["items"][1]["read_at"] == read_at


def test_a_notification_that_is_gone_answers_404(app: Harness) -> None:
    response = read_one(app, UNKNOWN_ID)
    assert (response.status_code, response.json()["code"]) == (404, "NOT_FOUND")
    assert read_all(app, UNKNOWN_ID).status_code == 404


def test_mark_all_as_read_leaves_what_arrived_after_the_reader_looked(app: Harness) -> None:
    """NTF-05: the reader sends the newest one they saw. What is written later is newer, even at the same moment of
    the application's clock, and even if that clock ran back."""
    send(app, title="seen, older")
    send(app, title="seen, newest")
    newest_seen = listed(app)["items"][0]
    assert newest_seen["title"] == "seen, newest"
    send(app, title="arrived at the same moment")
    app.clock.advance(hours=-1)
    send(app, title="arrived from a clock that is behind")

    assert read_all(app, newest_seen["id"]).json() == {"unread": 2, "more_unread": False}

    assert [(item["title"], item["read_at"] is None) for item in listed(app)["items"]] == [
        ("arrived from a clock that is behind", True),
        ("arrived at the same moment", True),
        ("seen, newest", False),
        ("seen, older", False),
    ]


def test_the_unread_count_stops_at_99(app: Harness) -> None:
    """NTF-05: 99 is told as 99, and 100 as 99 and more, however many there are."""
    reader = user_id(app)

    def insert(count: int, start: int) -> None:
        superuser_query(
            app.database_url,
            "INSERT INTO app.notifications (user_id, kind, title, key, created_at) "
            "SELECT %s, 'tests.happened', 't', 'many:' || n, now() FROM generate_series(%s::int, %s::int) AS n",
            (reader, start, start + count - 1),
        )

    insert(99, 0)
    assert (listed(app, limit=1)["unread"], listed(app, limit=1)["more_unread"]) == (99, False)
    insert(1, 99)
    assert (listed(app, limit=1)["unread"], listed(app, limit=1)["more_unread"]) == (99, True)
    insert(4900, 100)
    found = listed(app, limit=1)
    assert (found["unread"], found["more_unread"], stored(app)) == (99, True, 5000)
    assert read_all(app, found["items"][0]["id"]).json() == {"unread": 0, "more_unread": False}


def test_a_long_list_is_read_in_pages(app: Harness) -> None:
    for number in range(5):
        send(app, title=str(number))
    seen: list[str] = []
    cursor = None
    while True:
        page = listed(app, limit=2, **({"cursor": cursor} if cursor else {}))
        seen += [item["title"] for item in page["items"]]
        if not (cursor := page["next_cursor"]):
            break
    assert seen == ["4", "3", "2", "1", "0"]


# -- Kinds -------------------------------------------------------------------------------------------------------------


def test_the_preferences_list_each_declared_kind(app: Harness) -> None:
    headers = app.login("user_a")
    before = app.client.get(f"{API}/preferences", headers=headers).json()["items"]
    assert [p for p in before if p["kind"].startswith("tests.")] == [
        {"kind": HAPPENED.name, "label": HAPPENED.label, "enabled": True},
        {"kind": OTHER.name, "label": OTHER.label, "enabled": True},
    ]
    declared = app.container.kernel.notice_kinds.all()
    assert [p["kind"] for p in before] == [kind.name for kind in declared if kind.can_turn_off]

    prefer(app, OTHER.name, False)
    prefer(app, OTHER.name, False)  # turning off what is off changes nothing
    after = app.client.get(f"{API}/preferences", headers=headers).json()["items"]
    assert {p["kind"]: p["enabled"] for p in after}[OTHER.name] is False
    theirs = app.client.get(f"{API}/preferences", headers=app.login("user_b")).json()["items"]
    assert all(p["enabled"] for p in theirs)


def test_a_kind_that_guards_the_account_cannot_be_turned_off(app: Harness) -> None:
    """NTF-03: whoever holds a user's open session would turn it off before doing what it tells of. A preference that
    is stored all the same, such as one from before the kind was declared so, holds nothing back."""
    app.container.kernel.notice_kinds.register([GUARDS])
    preferences = app.client.get(f"{API}/preferences", headers=app.login("user_a")).json()["items"]
    assert GUARDS.name not in [p["kind"] for p in preferences]
    assert [prefer(app, GUARDS.name, wanted).status_code for wanted in (False, True)] == [404, 404]
    superuser_query(
        app.database_url,
        "INSERT INTO app.notification_preferences (user_id, kind) VALUES (%s, %s), (%s, %s)",
        (user_id(app), GUARDS.name, user_id(app), HAPPENED.name),
    )
    send(app, title="kept", kind=GUARDS.name)
    send(app, title="turned off", kind=HAPPENED.name)
    assert titles(app) == ["kept"]


def test_a_kind_this_deployment_does_not_know_is_still_listed_and_has_no_switch(app: Harness) -> None:
    """A module was removed, or a later release wrote it: what it said stays readable."""
    reader = user_id(app)
    superuser_query(
        app.database_url,
        "INSERT INTO app.notifications (user_id, kind, title, key, created_at) "
        "VALUES (%s, 'gone.kind', 'from a removed module', 'gone:1', now())",
        (reader,),
    )
    superuser_query(
        app.database_url, "INSERT INTO app.notification_preferences (user_id, kind) VALUES (%s, 'gone.kind')", (reader,)
    )
    assert titles(app) == ["from a removed module"]
    preferences = app.client.get(f"{API}/preferences", headers=app.login("user_a")).json()["items"]
    assert "gone.kind" not in [p["kind"] for p in preferences]
    assert prefer(app, "gone.kind", True).status_code == 404


# -- Retention ---------------------------------------------------------------------------------------------------------


def test_read_ones_are_deleted_after_90_days_and_all_after_a_year(app: Harness) -> None:
    """NTF-06, by the age of the notification."""
    reader = user_id(app)
    now = app.clock.now()
    day = timedelta(days=1)
    for name, age, read in (
        ("read, 89 days", 89 * day, True),
        ("read, 91 days", 91 * day, True),
        ("unread, 91 days", 91 * day, False),
        ("unread, 364 days", 364 * day, False),
        ("unread, 366 days", 366 * day, False),
        ("read, 366 days", 366 * day, True),
    ):
        superuser_query(
            app.database_url,
            "INSERT INTO app.notifications (user_id, kind, title, key, created_at, read_at) "
            "VALUES (%s, 'tests.happened', %s, %s, %s, %s)",
            (reader, name, name, now - age, now if read else None),
        )
    job = app.container.kernel.jobs.get("prune-notifications")
    assert job is not None

    assert job.run() == {"notifications": 3}
    assert sorted(titles(app)) == ["read, 89 days", "unread, 364 days", "unread, 91 days"]
    assert job.run() == {"notifications": 0}


def test_one_prune_deletes_both_kinds_over_several_batches(app: Harness) -> None:
    """NTF-06: those over a year old and the read ones past 90 days, more of each than a batch holds together."""
    reader = user_id(app)
    now = app.clock.now()
    for name, days, read, count in (
        ("over a year, unread", 400, False, 1200),
        ("read, past 90 days", 100, True, 1200),
        ("unread, past 90 days", 200, False, 100),
    ):
        superuser_query(
            app.database_url,
            "INSERT INTO app.notifications (user_id, kind, title, key, created_at, read_at) "
            "SELECT %s, 'tests.happened', %s, %s || n, %s, %s FROM generate_series(1, %s::int) AS n",
            (reader, name, name, now - timedelta(days=days), now if read else None, count),
        )
    job = app.container.kernel.jobs.get("prune-notifications")
    assert job is not None

    assert job.run() == {"notifications": 2400}
    left = superuser_query(app.database_url, "SELECT title, count(*) FROM app.notifications GROUP BY title")
    assert left == [("unread, past 90 days", 100)]


class _Statements:
    """Stands in for the adapter's connection: it keeps what would be sent, and answers that no row was deleted."""

    rowcount = 0

    def __init__(self) -> None:
        self.sent: list[tuple[str, Any]] = []

    def execute(self, query: str, params: Any) -> _Statements:
        self.sent.append((query, params))
        return self


def rows_read_past(plan: dict[str, Any]) -> int:
    return plan.get("Rows Removed by Filter", 0) + sum(rows_read_past(node) for node in plan.get("Plans", []))


def test_the_prune_reads_no_notification_that_it_keeps(app: Harness) -> None:
    """NTF-06: what is unread stays a year, so many old ones are unread. The read ones past 90 days are found without
    reading through them: otherwise each batch costs as much as that backlog, and with enough of it outlasts its
    statement timeout, after which nothing is deleted again."""
    reader = user_id(app)
    now = app.clock.now()
    superuser_query(
        app.database_url,
        "INSERT INTO app.notifications (user_id, kind, title, key, created_at) "
        "SELECT %s, 'tests.happened', 't', 'unread:' || n, %s - n * interval '1 hour' "
        "FROM generate_series(2200, 3000) AS n",
        (reader, now),
    )
    superuser_query(
        app.database_url,
        "INSERT INTO app.notifications (user_id, kind, title, key, created_at, read_at) "
        "SELECT %s, 'tests.happened', 't', 'read:' || n, %s, %s FROM generate_series(1, 5) AS n",
        (reader, now - timedelta(days=91), now),
    )
    superuser_query(app.database_url, "ANALYZE app.notifications")
    statements = _Statements()
    PgNotificationRepository(cast(psycopg.Connection, statements)).prune(now - KEEP_READ, now - KEEP, 1000)

    with psycopg.connect(app.database_url) as conn, conn.transaction(force_rollback=True):
        conn.execute("SET LOCAL ROLE app_worker")
        # An index walk, oldest first, is what a batch of a large table takes, and what a table this small would not:
        # with whole-table and bitmap scans off, each statement must have an index that holds only what it deletes.
        conn.execute("SET LOCAL enable_seqscan = off")
        conn.execute("SET LOCAL enable_bitmapscan = off")
        assert len(statements.sent) == 2  # the read ones, and the old ones
        for query, params in statements.sent:
            [(explained,)] = conn.execute("EXPLAIN (ANALYZE, FORMAT JSON) " + query, params).fetchall()  # type: ignore[arg-type]
            assert rows_read_past(explained[0]["Plan"]) == 0, query


def test_the_prune_works_through_more_than_one_batch(make_harness: Callable[..., Harness]) -> None:
    h = make_harness()
    reader = user_id(h)
    superuser_query(
        h.database_url,
        "INSERT INTO app.notifications (user_id, kind, title, key, created_at) "
        "SELECT %s, 'tests.happened', 't', 'old:' || n, %s FROM generate_series(1, 2500) AS n",
        (reader, h.clock.now() - timedelta(days=400)),
    )
    job = h.container.kernel.jobs.get("prune-notifications")
    assert job is not None
    assert job.run() == {"notifications": 2500}
    assert stored(h) == 0
