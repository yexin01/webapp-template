"""A key that is made tells its owner (KEY-12): who is told, in which words, and when nobody is. The port is stood in
for, so this holds in an app without the notifications pack too; what is stored for a user is
``test_api_keys_notifications.py``'s. Evidence: mocked (tokens, the membership directory), local (PostgreSQL)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from uuid import UUID, uuid4

import psycopg
import pytest
from psycopg.types.json import Jsonb

from app.kernel.notices import Notice
from tests.conftest import Harness, superuser_query
from tests.integration.test_api_keys import ACME, IN_ACME, ON, PERSONAL, make_key, world

pytestmark = pytest.mark.db


class Told:
    """The notifier's port: what the module said, in the order it said it."""

    def __init__(self) -> None:
        self.notices: list[Notice] = []

    def notify(self, notice: Notice) -> None:
        self.notices.append(notice)


@pytest.fixture(name="told")
def told_fixture() -> Told:
    return Told()


@pytest.fixture(name="harness")
def harness_fixture(make_harness: Callable[..., Harness], told: Told) -> Harness:
    return make_harness(settings_overrides=ON, notifier=told)


def record_again(harness: Harness, key_id: str | UUID) -> None:
    """An event as SQL of the request's role could write it: any key's ID. It is then handled."""
    superuser_query(
        harness.database_url,
        "INSERT INTO app.outbox (id, event_type, payload, occurred_at, available_at)"
        " VALUES (gen_random_uuid(), 'api_keys.created', %s, %s, %s)",
        (Jsonb({"key_id": str(key_id)}), harness.clock.now(), harness.clock.now()),
    )
    harness.container.kernel.outbox.drain()


def events(harness: Harness) -> list[tuple[dict[str, str], str]]:
    return superuser_query(
        harness.database_url,
        "SELECT payload, status FROM app.outbox WHERE event_type = 'api_keys.created' ORDER BY occurred_at",
    )


def test_a_user_is_told_that_a_key_was_made_in_their_name(harness: Harness, told: Told) -> None:
    _, bob = world(harness)
    own = make_key(harness, bob, name="Bob's laptop", expires_in_days=30)
    shared = make_key(harness, bob, IN_ACME, name="nightly export")
    context = harness.context("user_bob", ACME)

    until = harness.clock.now() + timedelta(days=30)
    [personal, organization] = told.notices
    assert personal == Notice(
        user_id=context.user_id,
        kind="api_keys.created",
        title="An API key was made in your name",
        body=f"It can read in your name until {until:%Y-%m-%d}. If you did not make it, revoke it.",
        link="/api-keys",
        key=f"api_keys.created:{own['id']}",
    )
    assert (organization.user_id, organization.org_id) == (context.user_id, context.org_id)
    assert organization.key == f"api_keys.created:{shared['id']}"


def test_neither_the_event_nor_the_notice_holds_what_was_typed(harness: Harness, told: Told) -> None:
    """An event carries internal IDs and small facts, and stays for days; and whoever made the key chose its name."""
    alice, _ = world(harness)
    made = make_key(harness, alice, name="Dana's laptop")
    assert events(harness) == [({"key_id": made["id"]}, "processed")]
    [notice] = told.notices
    assert "laptop" not in f"{notice.title} {notice.body}"


def test_a_key_that_was_not_made_tells_nobody(harness: Harness, told: Told) -> None:
    alice, _ = world(harness)
    body = {"name": "ci", "permissions": ["project:read"]}
    refused = harness.client.post(PERSONAL, json={**body, "permissions": ["no:read"]}, headers=alice)
    assert refused.status_code == 400
    assert events(harness) == []
    for _ in range(10):
        make_key(harness, alice)
    assert harness.client.post(PERSONAL, json=body, headers=alice).status_code == 409  # one too many
    assert len(events(harness)) == len(told.notices) == 10


def test_a_key_whose_event_cannot_be_recorded_is_not_made(
    harness: Harness, told: Told, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both in one transaction, so that no key is ever made that its owner is not told of."""
    alice, _ = world(harness)

    def refused(*_: object) -> None:
        raise psycopg.errors.InsufficientPrivilege("the outbox takes no event")

    monkeypatch.setattr("app.kernel.infrastructure.db.insert_outbox_event", refused)
    body = {"name": "ci", "permissions": ["project:read"]}
    assert harness.client.post(PERSONAL, json=body, headers=alice).status_code == 500
    assert superuser_query(harness.database_url, "SELECT count(*) FROM app.api_keys") == [(0,)]
    assert told.notices == []


def test_a_key_that_no_longer_works_when_its_event_is_handled_tells_nobody(harness: Harness, told: Told) -> None:
    alice, _ = world(harness)
    revoked, expired = make_key(harness, alice)["id"], make_key(harness, alice, expires_in_days=1)["id"]
    assert harness.client.delete(f"{PERSONAL}/{revoked}", headers=alice).status_code == 204
    harness.clock.advance(days=1)
    told.notices.clear()

    for key_id in (revoked, expired, uuid4()):  # the last is of a key that is gone, with its user
        record_again(harness, key_id)

    assert [status for _, status in events(harness)] == ["processed"] * 5
    assert told.notices == []


def test_an_event_tells_the_key_s_owner_whoever_recorded_it(harness: Harness, told: Told) -> None:
    """The database checks an event's type and not what it says, so the handler reads whose key it is. The same key's
    notice is the same notice: it is stored once."""
    _, bob = world(harness)
    made = make_key(harness, bob)
    record_again(harness, made["id"])
    [first, again] = told.notices
    assert again == first
    assert first.user_id == harness.context("user_bob").user_id
