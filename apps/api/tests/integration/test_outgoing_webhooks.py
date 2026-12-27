"""Outgoing webhooks (HOOK-01 to HOOK-08, T-34), through the routes and the outbox, against a receiver of their own.

The receiver is an HTTPS server on the loopback address (``tests/public_web.py``) under a name that only the tests'
resolver knows, with a certificate of an authority made for the run, so the client under test is ``PublicHttp`` as the
product uses it, allowed that one loopback address. Nothing leaves the machine.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

import psycopg
import pytest

from app.kernel.infrastructure.public_http import PublicHttp
from app.kernel.tenancy import ContextKind, Role, VerifiedIdentity
from app.modules.identity.adapters.repository import PgIdentityRepository
from app.modules.identity.api import UserDeleted
from app.modules.identity.domain import ExternalMembership
from app.modules.outgoing_webhooks import domain as webhooks_domain
from app.modules.outgoing_webhooks.domain import DELIVERY_TIMEOUT_SECONDS
from app.modules.projects.domain import ProjectCreated
from tests.conftest import Harness, superuser_query
from tests.public_web import Authority, Names, Seen, client, reply, web_server

pytestmark = pytest.mark.db

ACME = "org_acme"
PERSONAL = "/api/v1/webhook-endpoints"
IN_ACME = f"/api/v1/orgs/{ACME}/webhook-endpoints"
SIGNING_KEY = "test-only-signing-key-not-a-secret-000000"
SANDBOX = {"outgoing_webhooks_mode": "sandbox", "outgoing_webhooks_signing_key": SIGNING_KEY}
CREATED = "project.created"


@dataclass
class Receiver:
    """The customer's server: it keeps what it is sent, and answers with the statuses given, then 200."""

    http: PublicHttp
    url: str
    names: Names
    statuses: list[int] = field(default_factory=list)
    requests: list[Seen] = field(default_factory=list)
    # How many seconds to take before each of the next answers.
    takes: list[float] = field(default_factory=list)
    # What answers a request for /hang instead, for a test whose endpoint never answers.
    hang: Callable[[Seen], bytes] | None = None

    def __call__(self, seen: Seen) -> bytes:
        if seen.target == "/hang" and self.hang is not None:
            return self.hang(seen)
        self.requests.append(seen)
        if self.takes:
            time.sleep(self.takes.pop(0))
        return reply(self.statuses.pop(0) if self.statuses else 200)


@pytest.fixture
def receiver() -> Iterator[Receiver]:
    authority = Authority()
    holder: list[Receiver] = []
    with web_server(lambda seen: holder[0](seen), tls=authority.server_context("hooks.test")) as site:
        names = Names({"hooks.test": ["127.0.0.1"]})
        http = client(names, https=site, trust=authority.client_context())
        holder.append(Receiver(http, f"https://hooks.test:{site.port}/in", names))
        yield holder[0]


Make = Callable[..., Harness]


@pytest.fixture
def harness(make_harness: Make, receiver: Receiver) -> Harness:
    return make_harness(SANDBOX, outgoing_webhook_http=receiver.http)


def world(harness: Harness) -> tuple[dict[str, str], dict[str, str]]:
    """Alice administers Acme and Bob is a member of it."""
    harness.directory.set("user_alice", [ExternalMembership(ACME, Role.ADMIN)])
    harness.directory.set("user_bob", [ExternalMembership(ACME, Role.MEMBER)])
    return harness.login("user_alice"), harness.login("user_bob")


def register(
    harness: Harness, headers: dict[str, str], url: str, events: list[str] | None = None, path: str = PERSONAL
) -> dict[str, Any]:
    response = harness.client.post(path, json={"url": url, "events": events or [CREATED]}, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def make_project(harness: Harness, headers: dict[str, str], name: str = "first", path: str = "/api/v1/projects") -> str:
    response = harness.client.post(path, json={"name": name}, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()["id"]


def deliveries(harness: Harness, headers: dict[str, str], endpoint: str, path: str = PERSONAL) -> list[dict[str, Any]]:
    response = harness.client.get(f"{path}/{endpoint}/deliveries", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["items"]


def secret_of(harness: Harness, headers: dict[str, str], endpoint: str, path: str = PERSONAL) -> str:
    response = harness.client.post(f"{path}/{endpoint}/secret", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["secret"]


def signed_by(secret: str, seen: Seen) -> bool:
    """What a receiver does, written from the specification and not from the product's signer."""
    key = base64.b64decode(secret.removeprefix("whsec_"))
    signed = f"{seen.headers['webhook-id']}.{seen.headers['webhook-timestamp']}.".encode() + seen.body
    expected = "v1," + base64.b64encode(hmac.new(key, signed, hashlib.sha256).digest()).decode()
    return any(hmac.compare_digest(expected, given) for given in seen.headers["webhook-signature"].split(" "))


def drain(harness: Harness, **advance: float) -> None:
    harness.clock.advance(**(advance or {"hours": 2}))
    harness.container.kernel.outbox.drain()


def audit(harness: Harness) -> list[tuple[str, str]]:
    return superuser_query(
        harness.database_url,
        "SELECT action, outcome FROM app.audit_log WHERE action LIKE 'webhook_endpoint:%%' ORDER BY id",
    )


# ------------------------------------------------------------------------------------------------------- the routes


def test_an_endpoint_is_registered_listed_changed_and_deleted(harness: Harness, receiver: Receiver) -> None:
    alice, _ = world(harness)
    created = register(harness, alice, receiver.url)
    assert created == {
        "id": created["id"],
        "url": receiver.url,
        "events": [CREATED],
        "enabled": True,
        "disabled_reason": None,
        "disabled_at": None,
        "secret_version": 1,
        "previous_secret_valid_until": None,
        "organization_scoped": False,
        "created_at": "2026-06-01T12:00:00Z",
        "revision": 1,
        "paused_until": None,
    }
    listed = harness.client.get(PERSONAL, headers=alice).json()
    assert listed["items"] == [created]
    assert listed["can"] == {"manage": True}
    assert listed["sending"] == "on"
    assert {"name": CREATED, "description": "A project was created."} in listed["events"]

    change = {"url": f"{receiver.url}?v=2", "events": [CREATED], "enabled": False}
    changed = harness.client.post(f"{PERSONAL}/{created['id']}", json=change, headers=alice).json()
    assert (changed["url"], changed["enabled"], changed["disabled_reason"]) == (change["url"], False, "owner")

    assert harness.client.delete(f"{PERSONAL}/{created['id']}", headers=alice).status_code == 204
    assert harness.client.get(PERSONAL, headers=alice).json()["items"] == []
    assert audit(harness) == [
        ("webhook_endpoint:create", "succeeded"),
        ("webhook_endpoint:change", "succeeded"),
        ("webhook_endpoint:delete", "succeeded"),
    ]


def test_only_an_administrator_manages_an_organizations_endpoints(harness: Harness, receiver: Receiver) -> None:
    alice, bob = world(harness)
    shared = register(harness, alice, receiver.url, path=IN_ACME)
    assert shared["organization_scoped"] is True
    body = {"url": receiver.url, "events": [CREATED]}
    one = f"{IN_ACME}/{shared['id']}"
    for response in [
        harness.client.get(IN_ACME, headers=bob),
        harness.client.post(IN_ACME, json=body, headers=bob),
        harness.client.post(one, json={**body, "enabled": True}, headers=bob),
        harness.client.delete(one, headers=bob),
        harness.client.post(f"{one}/secret", headers=bob),
        harness.client.post(f"{one}/rotate-secret", json={"version": 1}, headers=bob),
        harness.client.post(f"{one}/test", headers=bob),
        harness.client.get(f"{one}/deliveries", headers=bob),
        harness.client.post(f"{one}/deliveries/{uuid.uuid4()}/redeliver", headers=bob),
    ]:
        assert response.status_code == 403, (response.request.method, response.request.url, response.text)
    assert receiver.requests == []
    stranger = harness.login("user_stranger")
    assert harness.client.get(IN_ACME, headers=stranger).status_code == 404
    refused = [action for action, outcome in audit(harness) if outcome == "denied"]
    assert refused == [
        "webhook_endpoint:create",
        "webhook_endpoint:change",
        "webhook_endpoint:delete",
        "webhook_endpoint:show_secret",
        "webhook_endpoint:rotate_secret",
    ]


@pytest.mark.parametrize("path", [PERSONAL, IN_ACME], ids=["personal", "organization"])
def test_every_operation_works_in_each_context(harness: Harness, receiver: Receiver, path: str) -> None:
    alice, _ = world(harness)
    endpoint = register(harness, alice, receiver.url, path=path)["id"]
    one = f"{path}/{endpoint}"
    change = {"url": receiver.url, "events": [CREATED], "enabled": True}
    assert harness.client.post(one, json=change, headers=alice).status_code == 200
    assert harness.client.post(f"{one}/secret", headers=alice).status_code == 200
    assert harness.client.post(f"{one}/rotate-secret", json={"version": 1}, headers=alice).status_code == 200
    test = harness.client.post(f"{one}/test", headers=alice)
    assert test.status_code == 200
    again_path = f"{one}/deliveries/{test.json()['id']}/redeliver"
    assert harness.client.post(again_path, headers=alice).status_code == 200
    assert len(deliveries(harness, alice, endpoint, path=path)) == 1
    assert len(receiver.requests) == 2
    bad = harness.client.post(one, json={**change, "url": "http://example.com/"}, headers=alice)
    assert (bad.status_code, bad.json()["code"]) == (400, "INVALID_REQUEST")
    refused = harness.client.post(path, json={"url": "http://example.com/", "events": [CREATED]}, headers=alice)
    assert refused.status_code == 400
    assert harness.client.delete(one, headers=alice).status_code == 204
    assert harness.client.delete(one, headers=alice).status_code == 404
    assert harness.client.post(one, json=change, headers=alice).status_code == 404


def test_someone_outside_an_organization_learns_nothing_of_it(harness: Harness, receiver: Receiver) -> None:
    world(harness)
    stranger = harness.login("user_stranger")
    body = {"url": receiver.url, "events": [CREATED]}
    assert harness.client.post(IN_ACME, json=body, headers=stranger).status_code == 404


@pytest.mark.parametrize("path", [PERSONAL, IN_ACME], ids=["personal", "organization"])
def test_no_tenant_reaches_anothers_endpoint(harness: Harness, receiver: Receiver, path: str) -> None:
    alice, _ = world(harness)
    harness.directory.set("user_carol", [ExternalMembership("org_other", Role.ADMIN)])
    carol = harness.login("user_carol")
    endpoint = register(harness, alice, receiver.url, path=path)["id"]
    harness.client.post(f"{path}/{endpoint}/test", headers=alice)
    [delivery] = deliveries(harness, alice, endpoint, path=path)
    theirs = PERSONAL if path == PERSONAL else "/api/v1/orgs/org_other/webhook-endpoints"
    one = f"{theirs}/{endpoint}"
    body = {"url": receiver.url, "events": [CREATED], "enabled": True}
    for response in [
        harness.client.post(one, json=body, headers=carol),
        harness.client.delete(one, headers=carol),
        harness.client.post(f"{one}/secret", headers=carol),
        harness.client.post(f"{one}/rotate-secret", json={"version": 1}, headers=carol),
        harness.client.post(f"{one}/test", headers=carol),
        harness.client.get(f"{one}/deliveries", headers=carol),
        harness.client.post(f"{one}/deliveries/{delivery['id']}/redeliver", headers=carol),
    ]:
        assert response.status_code == 404, (response.request.method, response.request.url, response.text)
    assert harness.client.get(theirs, headers=carol).json()["items"] == []
    assert len(receiver.requests) == 1
    # Alice's own delivery under another endpoint of hers is not that endpoint's.
    other = register(harness, alice, receiver.url, path=path)["id"]
    wrong = harness.client.post(f"{path}/{other}/deliveries/{delivery['id']}/redeliver", headers=alice)
    assert wrong.status_code == 404


def test_an_address_must_be_https_and_public(make_harness: Make) -> None:
    h = make_harness(SANDBOX)  # the real client: the loopback address is not allowed
    alice = h.login("user_alice")
    for url, says in [
        ("http://example.com/hook", "https"),
        ("https://127.0.0.1/hook", "public web server"),
        ("https://10.1.2.3/hook", "public web server"),
        ("https://169.254.169.254/latest", "public web server"),
        ("https://[::1]/hook", "public web server"),
        ("https://localhost/hook", "public web server"),
        ("https://intranet/hook", "public web server"),
        ("https://user:pw@example.com/hook", "user name or password"),
        ("https://example.com:8443/hook", "port 443"),
        ("not an address", "spaces"),
    ]:
        response = h.client.post(PERSONAL, json={"url": url, "events": [CREATED]}, headers=alice)
        assert response.status_code == 400, (url, response.text)
        assert says in response.json()["detail"], url
    saved = register(h, alice, "  HTTPS://Example.com:443/Hook#part  ")
    assert saved["url"] == "https://example.com/Hook"


def test_events_must_be_offered_and_chosen(harness: Harness, receiver: Receiver) -> None:
    alice, _ = world(harness)
    unknown = harness.client.post(PERSONAL, json={"url": receiver.url, "events": ["user.deleted"]}, headers=alice)
    assert unknown.status_code == 400
    none = harness.client.post(PERSONAL, json={"url": receiver.url, "events": []}, headers=alice)
    assert (none.status_code, none.json()["detail"]) == (400, "Choose at least one event.")
    test_event = harness.client.post(PERSONAL, json={"url": receiver.url, "events": ["endpoint.test"]}, headers=alice)
    assert test_event.status_code == 400
    endpoint = register(harness, alice, receiver.url, [CREATED, CREATED])
    assert endpoint["events"] == [CREATED]


def test_an_endpoint_keeps_an_event_that_is_no_longer_offered(harness: Harness, receiver: Receiver) -> None:
    # A module that offered it has left the application. Its endpoints can still be changed and turned off and on.
    alice, _ = world(harness)
    endpoint = register(harness, alice, receiver.url)["id"]
    superuser_query(harness.database_url, "UPDATE app.webhook_endpoints SET events = ARRAY['gone.event']")

    def change(events: list[str], enabled: bool) -> tuple[int, Any]:
        body = {"url": receiver.url, "events": events, "enabled": enabled}
        response = harness.client.post(f"{PERSONAL}/{endpoint}", json=body, headers=alice)
        return response.status_code, response.json()

    assert change(["gone.event"], False)[0] == 200
    status, saved = change(["gone.event", CREATED], True)
    assert (status, saved["events"]) == (200, ["gone.event", CREATED])
    # Kept, not offered: once left out it cannot be chosen again, and no other such name was ever to be chosen.
    assert change(["gone.event", "user.deleted"], True)[0] == 400
    assert change([CREATED], True)[0] == 200
    assert change(["gone.event"], True)[0] == 400


def test_endpoints_per_owner_are_bounded(harness: Harness, receiver: Receiver) -> None:
    alice, _ = world(harness)
    for _ in range(10):
        register(harness, alice, receiver.url)
    one_more = harness.client.post(PERSONAL, json={"url": receiver.url, "events": [CREATED]}, headers=alice)
    assert one_more.status_code == 409
    assert "10" in one_more.json()["detail"]
    for _ in range(10):  # an organization has its own count
        register(harness, alice, receiver.url, path=IN_ACME)
    full = harness.client.post(IN_ACME, json={"url": receiver.url, "events": [CREATED]}, headers=alice)
    assert full.status_code == 409


def test_a_create_sent_twice_with_one_key_makes_one_endpoint(harness: Harness, receiver: Receiver) -> None:
    alice, _ = world(harness)
    headers = {**alice, "Idempotency-Key": "create-once"}
    body = {"url": receiver.url, "events": [CREATED]}
    first = harness.client.post(PERSONAL, json=body, headers=headers)
    again = harness.client.post(PERSONAL, json=body, headers=headers)
    assert (first.status_code, again.status_code, again.json()) == (201, 201, first.json())
    assert len(harness.client.get(PERSONAL, headers=alice).json()["items"]) == 1


def test_deliveries_are_listed_a_page_at_a_time(harness: Harness, receiver: Receiver) -> None:
    alice, _ = world(harness)
    endpoint = register(harness, alice, receiver.url)["id"]
    for _ in range(3):
        harness.clock.advance(seconds=1)
        harness.client.post(f"{PERSONAL}/{endpoint}/test", headers=alice)
    first = harness.client.get(f"{PERSONAL}/{endpoint}/deliveries?limit=2", headers=alice).json()
    rest = harness.client.get(
        f"{PERSONAL}/{endpoint}/deliveries?limit=2&cursor={first['next_cursor']}", headers=alice
    ).json()
    assert [len(first["items"]), len(rest["items"]), rest["next_cursor"]] == [2, 1, None]
    assert first["can"] == {"manage": True}
    assert harness.client.get(f"{PERSONAL}/{endpoint}/deliveries?cursor=nonsense", headers=alice).status_code == 400


# --------------------------------------------------------------------------------------------------------- sending


def test_an_event_is_sent_signed_to_the_endpoint_that_subscribes(harness: Harness, receiver: Receiver) -> None:
    alice, _ = world(harness)
    endpoint = register(harness, alice, receiver.url)["id"]
    secret = secret_of(harness, alice, endpoint)
    project = make_project(harness, alice)
    [seen] = receiver.requests
    assert (seen.method, seen.target) == ("POST", "/in")
    assert seen.headers["content-type"] == "application/json"
    assert seen.headers["webhook-timestamp"] == str(int(harness.clock.now().timestamp()))
    assert signed_by(secret, seen)
    assert json.loads(seen.body) == {
        "type": CREATED,
        "timestamp": "2026-06-01T12:00:00Z",
        "data": {"project_id": project},
    }
    [delivery] = deliveries(harness, alice, endpoint)
    assert delivery["webhook_id"] == seen.headers["webhook-id"]
    assert {k: delivery[k] for k in ("event", "status", "attempts", "response_status", "failure")} == {
        "event": CREATED,
        "status": "delivered",
        "attempts": 1,
        "response_status": 200,
        "failure": None,
    }
    assert audit(harness)[1:] == [("webhook_endpoint:show_secret", "succeeded")]


def test_only_the_owners_endpoints_receive_its_events(harness: Harness, receiver: Receiver) -> None:
    alice, bob = world(harness)
    own = register(harness, alice, receiver.url)["id"]
    acme = register(harness, alice, receiver.url, path=IN_ACME)["id"]
    bobs = register(harness, bob, receiver.url)["id"]
    make_project(harness, alice)
    assert [len(deliveries(harness, alice, own)), len(deliveries(harness, bob, bobs))] == [1, 0]
    assert deliveries(harness, alice, acme, path=IN_ACME) == []
    make_project(harness, bob, path=f"/api/v1/orgs/{ACME}/projects")
    [shared] = deliveries(harness, alice, acme, path=IN_ACME)
    assert [len(deliveries(harness, alice, own)), len(deliveries(harness, bob, bobs))] == [1, 0]
    assert shared["status"] == "delivered"
    assert len(receiver.requests) == 2


def test_an_endpoint_that_is_off_gets_nothing(harness: Harness, receiver: Receiver) -> None:
    alice, _ = world(harness)
    endpoint = register(harness, alice, receiver.url)["id"]
    off = {"url": receiver.url, "events": [CREATED], "enabled": False}
    assert harness.client.post(f"{PERSONAL}/{endpoint}", json=off, headers=alice).status_code == 200
    make_project(harness, alice)
    assert (receiver.requests, deliveries(harness, alice, endpoint)) == ([], [])


def test_a_delivery_waiting_when_its_endpoint_is_turned_off_is_not_sent(harness: Harness, receiver: Receiver) -> None:
    alice, _ = world(harness)
    endpoint = register(harness, alice, receiver.url)["id"]
    receiver.statuses = [500]
    make_project(harness, alice)

    off = {"url": receiver.url, "events": [CREATED], "enabled": False}
    assert harness.client.post(f"{PERSONAL}/{endpoint}", json=off, headers=alice).status_code == 200
    drain(harness)

    [ended] = deliveries(harness, alice, endpoint)
    assert (ended["status"], ended["failure"], ended["attempts"], len(receiver.requests)) == (
        "failed",
        "endpoint_off",
        1,
        1,
    )


def test_a_delivery_waiting_when_its_organization_is_marked_deleted_is_not_sent(
    harness: Harness, receiver: Receiver
) -> None:
    """HOOK-02: nobody can act for it any more. What was asked for by hand does not go out either, what is given up
    is not held against the endpoint, an event of the organization that is handled later makes no delivery, and a
    person's own endpoint is as before."""
    alice, _ = world(harness)
    endpoint = register(harness, alice, receiver.url, path=IN_ACME)["id"]
    register(harness, alice, receiver.url.replace("/in", "/own"))
    receiver.statuses = [500, 500]
    make_project(harness, alice, path="/api/v1/orgs/org_acme/projects")
    assert harness.client.post(f"{IN_ACME}/{endpoint}/test", headers=alice).status_code == 200
    assert [seen.target for seen in receiver.requests] == ["/in", "/in"]

    with harness.container.kernel.transactions(PgIdentityRepository).as_system() as t:
        t.repo.mark_org_deleted("org_acme")
    drain(harness)

    assert len(receiver.requests) == 2
    assert superuser_query(harness.database_url, "SELECT status, failure, attempts FROM app.webhook_deliveries") == [
        ("failed", "endpoint_off", 1),
        ("failed", "endpoint_off", 1),
    ]
    assert superuser_query(
        harness.database_url,
        "SELECT consecutive_failures, disabled_reason FROM app.webhook_endpoints WHERE id = %s",
        (endpoint,),
    ) == [(0, None)]

    # Something recorded before the mark, or by a job, may be handled after it. No request can act for the
    # organization now, so the event is recorded as a module records one.
    [(org_id, user_id)] = superuser_query(
        harness.database_url, "SELECT org_id, created_by FROM app.webhook_endpoints WHERE id = %s", (endpoint,)
    )
    with harness.container.kernel.transactions(PgIdentityRepository).as_system() as t:
        t.record(
            ProjectCreated(project_id=uuid.uuid4(), user_id=user_id, org_id=org_id, context=ContextKind.ORGANIZATION)
        )
    drain(harness)
    assert superuser_query(harness.database_url, "SELECT count(*) FROM app.webhook_deliveries") == [(2,)]
    assert superuser_query(harness.database_url, "SELECT count(*) FROM app.outbox WHERE status <> 'processed'") == [
        (0,)
    ]

    make_project(harness, alice, "mine")
    assert [seen.target for seen in receiver.requests] == ["/in", "/in", "/own"]


def test_a_delivery_waiting_when_its_user_is_marked_deleted_is_not_sent(harness: Harness, receiver: Receiver) -> None:
    """HOOK-02: as for an organization, and by the mark alone. What deletes the endpoints of a deleted user
    (``forget_user``) is an event of its own, handled after the mark is committed, and it may wait or fail. Until
    then what was asked for by hand does not go out, what is given up is not held against the endpoint, an event of
    the user that is handled later makes no delivery, and an organization's endpoint is as before."""
    alice, bob = world(harness)
    endpoint = register(harness, alice, receiver.url)["id"]
    register(harness, alice, receiver.url.replace("/in", "/acme"), path=IN_ACME)
    receiver.statuses = [500, 500]
    make_project(harness, alice)
    assert harness.client.post(f"{PERSONAL}/{endpoint}/test", headers=alice).status_code == 200
    assert [seen.target for seen in receiver.requests] == ["/in", "/in"]

    [(user_id,)] = superuser_query(
        harness.database_url, "SELECT owner_user_id FROM app.webhook_endpoints WHERE id = %s", (endpoint,)
    )
    # The mark without the event, as it stands between the identity module's commit and the handling of UserDeleted.
    with harness.container.kernel.transactions(PgIdentityRepository).as_system() as t:
        t.repo.mark_user_deleted(user_id, harness.clock.now())
    drain(harness)

    assert len(receiver.requests) == 2
    assert superuser_query(harness.database_url, "SELECT status, failure, attempts FROM app.webhook_deliveries") == [
        ("failed", "endpoint_off", 1),
        ("failed", "endpoint_off", 1),
    ]
    assert superuser_query(
        harness.database_url,
        "SELECT consecutive_failures, disabled_reason FROM app.webhook_endpoints WHERE id = %s",
        (endpoint,),
    ) == [(0, None)]

    # Something of the user recorded before the mark, or by a job, may be handled after it.
    with harness.container.kernel.transactions(PgIdentityRepository).as_system() as t:
        t.record(ProjectCreated(project_id=uuid.uuid4(), user_id=user_id, org_id=None, context=ContextKind.PERSONAL))
    drain(harness)
    assert superuser_query(harness.database_url, "SELECT count(*) FROM app.webhook_deliveries") == [(2,)]
    assert superuser_query(harness.database_url, "SELECT count(*) FROM app.outbox WHERE status <> 'processed'") == [
        (0,)
    ]

    make_project(harness, bob, path=f"/api/v1/orgs/{ACME}/projects")
    assert [seen.target for seen in receiver.requests] == ["/in", "/in", "/acme"]


def test_an_event_handled_twice_makes_one_delivery(harness: Harness, receiver: Receiver) -> None:
    alice, _ = world(harness)
    endpoint = register(harness, alice, receiver.url)["id"]
    make_project(harness, alice)
    again = superuser_query(
        harness.database_url,
        "UPDATE app.outbox SET status = 'pending', attempts = 0, processed_at = NULL "
        "WHERE event_type = 'projects.created' RETURNING id",
    )
    assert len(again) == 1
    drain(harness)
    assert len(receiver.requests) == 1
    assert len(deliveries(harness, alice, endpoint)) == 1


def test_a_failed_attempt_is_retried_with_the_same_id_and_a_new_timestamp(
    harness: Harness, receiver: Receiver, caplog: pytest.LogCaptureFixture
) -> None:
    alice, _ = world(harness)
    endpoint = register(harness, alice, receiver.url)["id"]
    secret = secret_of(harness, alice, endpoint)
    receiver.statuses = [500]
    with caplog.at_level(logging.INFO):
        make_project(harness, alice)
        [waiting] = deliveries(harness, alice, endpoint)
        assert (waiting["status"], waiting["attempts"], waiting["response_status"], waiting["failure"]) == (
            "pending",
            1,
            500,
            "status",
        )
        drain(harness, seconds=30)
    first, second = receiver.requests
    assert first.headers["webhook-id"] == second.headers["webhook-id"]
    assert int(second.headers["webhook-timestamp"]) == int(first.headers["webhook-timestamp"]) + 30
    assert first.body == second.body
    assert signed_by(secret, second)
    [done] = deliveries(harness, alice, endpoint)
    assert (done["status"], done["attempts"], done["response_status"]) == ("delivered", 2, 200)
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert [r.getMessage() for r in caplog.records].count("outbox_handler_retry") == 1


def test_one_endpoint_that_fails_holds_back_no_other(harness: Harness, receiver: Receiver) -> None:
    alice, _ = world(harness)
    two = [register(harness, alice, receiver.url)["id"] for _ in range(2)]
    receiver.statuses = [500]  # whichever is sent to first

    make_project(harness, alice)
    first_round = sorted(deliveries(harness, alice, endpoint)[0]["status"] for endpoint in two)
    drain(harness)

    assert first_round == ["delivered", "pending"]
    ids = [seen.headers["webhook-id"] for seen in receiver.requests]
    assert (len(ids), len(set(ids))) == (3, 2)  # only the one that failed is sent again


def test_a_redirect_is_not_followed_and_counts_as_a_failure(harness: Harness, receiver: Receiver) -> None:
    alice, _ = world(harness)
    endpoint = register(harness, alice, receiver.url)["id"]
    receiver.statuses = [302]
    make_project(harness, alice)
    [waiting] = deliveries(harness, alice, endpoint)
    assert (waiting["response_status"], waiting["failure"], len(receiver.requests)) == (302, "redirect", 1)


def test_an_endpoint_that_answers_410_is_turned_off_at_once(harness: Harness, receiver: Receiver) -> None:
    alice, _ = world(harness)
    endpoint = register(harness, alice, receiver.url)["id"]
    receiver.statuses = [503, 410]
    make_project(harness, alice, "one")
    harness.clock.advance(seconds=1)
    make_project(harness, alice, "two")
    [shown] = harness.client.get(PERSONAL, headers=alice).json()["items"]
    assert (shown["enabled"], shown["disabled_reason"]) == (False, "gone")
    assert shown["disabled_at"] is not None
    drain(harness)  # the first delivery was waiting for its retry
    assert len(receiver.requests) == 2
    newest, oldest = deliveries(harness, alice, endpoint)
    assert (newest["failure"], newest["status"]) == ("gone", "failed")
    assert (oldest["failure"], oldest["status"]) == ("endpoint_off", "failed")
    make_project(harness, alice, "three")
    assert len(deliveries(harness, alice, endpoint)) == 2  # none for an endpoint that is off


def test_an_endpoint_deleted_while_a_delivery_waits_is_sent_nothing(harness: Harness, receiver: Receiver) -> None:
    alice, _ = world(harness)
    endpoint = register(harness, alice, receiver.url)["id"]
    receiver.statuses = [500]
    make_project(harness, alice)
    assert harness.client.delete(f"{PERSONAL}/{endpoint}", headers=alice).status_code == 204
    drain(harness)
    assert len(receiver.requests) == 1
    assert superuser_query(harness.database_url, "SELECT count(*) FROM app.outbox WHERE status <> 'processed'") == [
        (0,)
    ]


def test_a_name_that_starts_to_lead_to_a_private_address_is_sent_nothing(harness: Harness, receiver: Receiver) -> None:
    alice, _ = world(harness)
    endpoint = register(harness, alice, receiver.url)["id"]
    receiver.names.point("hooks.test", "10.0.0.9")
    make_project(harness, alice)
    [waiting] = deliveries(harness, alice, endpoint)
    assert (waiting["failure"], waiting["response_status"], receiver.requests) == ("unreachable", None, [])


def test_a_test_event_is_sent_even_to_an_endpoint_that_is_off(harness: Harness, receiver: Receiver) -> None:
    alice, _ = world(harness)
    endpoint = register(harness, alice, receiver.url)["id"]
    off = {"url": receiver.url, "events": [CREATED], "enabled": False}
    harness.client.post(f"{PERSONAL}/{endpoint}", json=off, headers=alice)
    response = harness.client.post(f"{PERSONAL}/{endpoint}/test", headers=alice)
    assert (response.status_code, response.json()["event"], response.json()["status"]) == (
        200,
        "endpoint.test",
        "pending",
    )
    [seen] = receiver.requests
    assert json.loads(seen.body) == {
        "type": "endpoint.test",
        "timestamp": "2026-06-01T12:00:00Z",
        "data": {"endpoint_id": endpoint},
    }
    assert signed_by(secret_of(harness, alice, endpoint), seen)


def test_a_delivery_is_sent_again_with_the_same_id(harness: Harness, receiver: Receiver) -> None:
    alice, _ = world(harness)
    endpoint = register(harness, alice, receiver.url)["id"]
    make_project(harness, alice)
    [delivery] = deliveries(harness, alice, endpoint)
    again_path = f"{PERSONAL}/{endpoint}/deliveries/{delivery['id']}/redeliver"
    harness.clock.advance(hours=1)
    again = harness.client.post(again_path, headers=alice)
    assert (again.status_code, again.json()["status"]) == (200, "pending")
    first, second = receiver.requests
    assert (second.headers["webhook-id"], second.body) == (first.headers["webhook-id"], first.body)
    [shown] = deliveries(harness, alice, endpoint)
    assert (shown["status"], shown["attempts"]) == ("delivered", 2)

    harness.clock.advance(days=31)
    assert harness.client.post(again_path, headers=alice).status_code == 404
    assert deliveries(harness, alice, endpoint) == []
    unknown = f"{PERSONAL}/{endpoint}/deliveries/{uuid.uuid4()}/redeliver"
    assert harness.client.post(unknown, headers=alice).status_code == 404


def test_a_redelivery_ends_the_round_of_retries_before_it(harness: Harness, receiver: Receiver) -> None:
    alice, _ = world(harness)
    endpoint = register(harness, alice, receiver.url)["id"]
    receiver.statuses = [500, 200]
    make_project(harness, alice)
    [waiting] = deliveries(harness, alice, endpoint)
    harness.client.post(f"{PERSONAL}/{endpoint}/deliveries/{waiting['id']}/redeliver", headers=alice)
    drain(harness)  # the retry of the first round: there is nothing left for it to do
    assert len(receiver.requests) == 2
    [done] = deliveries(harness, alice, endpoint)
    assert (done["status"], done["attempts"]) == ("delivered", 2)


# ----------------------------------------------------------------------------------------------- turning off itself


@pytest.fixture
def one_attempt(make_harness: Make, receiver: Receiver) -> Harness:
    """Every failed attempt is the last one, so a delivery that fails is given up at once."""
    return make_harness({**SANDBOX, "outbox_max_attempts": 1}, outgoing_webhook_http=receiver.http)


def fail_times(harness: Harness, headers: dict[str, str], times: int, spaced: timedelta, receiver: Receiver) -> None:
    for number in range(times):
        receiver.statuses = [500]
        harness.clock.advance(seconds=spaced.total_seconds())
        make_project(harness, headers, f"p{number}-{uuid.uuid4().hex[:6]}")


def enabled(harness: Harness, headers: dict[str, str]) -> tuple[bool, str | None]:
    [shown] = harness.client.get(PERSONAL, headers=headers).json()["items"]
    return shown["enabled"], shown["disabled_reason"]


def test_an_endpoint_that_keeps_failing_for_a_day_is_turned_off(one_attempt: Harness, receiver: Receiver) -> None:
    h = one_attempt
    alice = h.login("user_alice")
    register(h, alice, receiver.url)
    fail_times(h, alice, 19, timedelta(hours=2), receiver)
    assert enabled(h, alice) == (True, None)
    fail_times(h, alice, 1, timedelta(hours=1), receiver)
    assert enabled(h, alice) == (False, "failing")


def test_many_failures_within_one_day_leave_the_endpoint_on(one_attempt: Harness, receiver: Receiver) -> None:
    h = one_attempt
    alice = h.login("user_alice")
    register(h, alice, receiver.url)
    fail_times(h, alice, 25, timedelta(seconds=2), receiver)
    assert enabled(h, alice) == (True, None)
    fail_times(h, alice, 1, timedelta(days=1), receiver)
    assert enabled(h, alice) == (False, "failing")


def test_a_success_and_turning_on_again_start_the_run_anew(one_attempt: Harness, receiver: Receiver) -> None:
    h = one_attempt
    alice = h.login("user_alice")
    endpoint = register(h, alice, receiver.url)["id"]
    fail_times(h, alice, 19, timedelta(hours=2), receiver)
    make_project(h, alice, "it works")
    fail_times(h, alice, 19, timedelta(hours=2), receiver)
    assert enabled(h, alice) == (True, None)
    fail_times(h, alice, 1, timedelta(hours=2), receiver)  # the 20th in a row
    assert enabled(h, alice) == (False, "failing")
    on = {"url": receiver.url, "events": [CREATED], "enabled": True}
    turned_on = h.client.post(f"{PERSONAL}/{endpoint}", json=on, headers=alice).json()
    assert (turned_on["enabled"], turned_on["disabled_reason"], turned_on["disabled_at"]) == (True, None, None)
    fail_times(h, alice, 19, timedelta(hours=2), receiver)
    assert enabled(h, alice) == (True, None)


def test_tests_and_redeliveries_that_fail_are_not_held_against_the_endpoint(
    one_attempt: Harness, receiver: Receiver
) -> None:
    h = one_attempt
    alice = h.login("user_alice")
    endpoint = register(h, alice, receiver.url)["id"]
    for _ in range(21):
        receiver.statuses = [500]
        h.clock.advance(hours=2)
        h.client.post(f"{PERSONAL}/{endpoint}/test", headers=alice)
    assert enabled(h, alice) == (True, None)


# ------------------------------------------------------------------------------------- what a change says it changes


def test_only_what_a_change_gives_is_changed(harness: Harness, receiver: Receiver) -> None:
    """A "Turn off" from a page that is out of date must not bring back an address that someone else replaced."""
    alice, _ = world(harness)
    endpoint = register(harness, alice, receiver.url)["id"]
    one = f"{PERSONAL}/{endpoint}"
    moved = harness.client.post(one, json={"url": f"{receiver.url}?v=2"}, headers=alice).json()
    assert (moved["url"], moved["events"], moved["enabled"], moved["revision"]) == (
        f"{receiver.url}?v=2",
        [CREATED],
        True,
        2,
    )
    off = harness.client.post(one, json={"enabled": False}, headers=alice).json()
    assert (off["url"], off["disabled_reason"], off["revision"]) == (f"{receiver.url}?v=2", "owner", 2)
    on = harness.client.post(one, json={"enabled": True}, headers=alice).json()
    assert (on["enabled"], on["revision"]) == (True, 2)


def test_a_save_after_someone_elses_change_is_refused(harness: Harness, receiver: Receiver) -> None:
    alice, _ = world(harness)
    endpoint = register(harness, alice, receiver.url, path=IN_ACME)["id"]
    one = f"{IN_ACME}/{endpoint}"
    theirs = {"url": f"{receiver.url}?theirs", "events": [CREATED], "revision": 1}
    assert harness.client.post(one, json=theirs, headers=alice).status_code == 200

    mine = {"url": f"{receiver.url}?mine", "events": [CREATED], "revision": 1}
    refused = harness.client.post(one, json=mine, headers=alice)
    assert (refused.status_code, refused.json()["code"]) == (409, "CONFLICT")
    assert refused.json()["detail"] == "This endpoint was changed meanwhile. Load it again before saving."
    [shown] = harness.client.get(IN_ACME, headers=alice).json()["items"]
    assert (shown["url"], shown["revision"]) == (theirs["url"], 2)
    assert harness.client.post(one, json={**mine, "revision": 2}, headers=alice).status_code == 200


def test_a_save_does_not_turn_on_what_the_server_turned_off(harness: Harness, receiver: Receiver) -> None:
    alice, _ = world(harness)
    endpoint = register(harness, alice, receiver.url)["id"]
    receiver.statuses = [410]
    make_project(harness, alice)
    saved = {"url": f"{receiver.url}?v=2", "events": [CREATED], "revision": 1}
    changed = harness.client.post(f"{PERSONAL}/{endpoint}", json=saved, headers=alice).json()
    assert (changed["enabled"], changed["disabled_reason"], changed["revision"]) == (False, "gone", 2)


# ----------------------------------------------------------------------------- an endpoint that does not answer


def silent(receiver: Receiver) -> None:
    """The receiver's name now leads to an address no request is made to: an attempt ends without an answer, at once."""
    receiver.names.point("hooks.test", "10.0.0.9")


def answering(receiver: Receiver) -> None:
    receiver.names.point("hooks.test", "127.0.0.1")


def states(harness: Harness, headers: dict[str, str], endpoint: str) -> list[tuple[str, str | None, int]]:
    """Each delivery as (status, failure, attempts made), the oldest first."""
    shown = deliveries(harness, headers, endpoint)
    return [(d["status"], d["failure"], d["attempts"]) for d in reversed(shown)]


def test_an_endpoint_that_does_not_answer_is_left_alone_for_five_minutes(harness: Harness, receiver: Receiver) -> None:
    alice, _ = world(harness)
    endpoint = register(harness, alice, receiver.url)["id"]
    silent(receiver)
    make_project(harness, alice, "one")
    answering(receiver)
    assert paused_until(harness, alice) == "2026-06-01T12:05:00Z"

    harness.clock.advance(minutes=4, seconds=59)
    make_project(harness, alice, "two")
    assert receiver.requests == []  # neither the second event nor the first one's retry, which is due
    assert states(harness, alice, endpoint) == [("pending", "unreachable", 1), ("pending", None, 0)]

    harness.clock.advance(seconds=1)
    make_project(harness, alice, "three")
    drain(harness)
    assert len(receiver.requests) == 3
    assert [status for status, _, _ in states(harness, alice, endpoint)] == ["delivered"] * 3


def test_any_answer_ends_the_pause_and_a_test_goes_out_during_it(harness: Harness, receiver: Receiver) -> None:
    alice, _ = world(harness)
    endpoint = register(harness, alice, receiver.url)["id"]
    silent(receiver)
    make_project(harness, alice, "one")
    answering(receiver)

    receiver.statuses = [500]  # an answer all the same
    assert harness.client.post(f"{PERSONAL}/{endpoint}/test", headers=alice).status_code == 200
    assert len(receiver.requests) == 1
    make_project(harness, alice, "two")
    assert len(receiver.requests) == 2


def test_a_retry_of_a_test_waits_as_any_delivery_does(harness: Harness, receiver: Receiver) -> None:
    """A person's test or redelivery goes out once whatever the pause says. Its retries are the server's."""
    alice, _ = world(harness)
    endpoint = register(harness, alice, receiver.url)["id"]
    silent(receiver)
    assert harness.client.post(f"{PERSONAL}/{endpoint}/test", headers=alice).status_code == 200
    answering(receiver)
    drain(harness, seconds=30)
    assert receiver.requests == []
    assert states(harness, alice, endpoint) == [("pending", "unreachable", 1)]


def test_a_redelivery_goes_out_during_a_pause(harness: Harness, receiver: Receiver) -> None:
    alice, _ = world(harness)
    endpoint = register(harness, alice, receiver.url)["id"]
    make_project(harness, alice, "one")
    [delivered] = deliveries(harness, alice, endpoint)
    silent(receiver)
    make_project(harness, alice, "two")
    answering(receiver)
    again = f"{PERSONAL}/{endpoint}/deliveries/{delivered['id']}/redeliver"
    assert harness.client.post(again, headers=alice).status_code == 200
    assert len(receiver.requests) == 2


def paused_until(harness: Harness, headers: dict[str, str]) -> str | None:
    [shown] = harness.client.get(PERSONAL, headers=headers).json()["items"]
    until: str | None = shown["paused_until"]
    return until


def rest_left(harness: Harness) -> float | None:
    """How many seconds the only endpoint is still left alone; None when it never was."""
    [(until,)] = superuser_query(harness.database_url, "SELECT paused_until FROM app.webhook_endpoints")
    return None if until is None else (until - harness.clock.now()).total_seconds()


@pytest.mark.parametrize(
    ("answer", "first"), [(200, ("delivered", None, 1)), (500, ("pending", "status", 1))], ids=["took it", "did not"]
)
def test_an_endpoint_that_answers_slowly_rests_three_times_as_long(
    harness: Harness, receiver: Receiver, answer: int, first: tuple[str, str | None, int]
) -> None:
    """Whatever it said: an endpoint that answers just within the deadline would otherwise hold a place for that long
    with every delivery. It holds a quarter of the time at most, and a rest of some seconds is nobody's concern."""
    alice, _ = world(harness)
    endpoint = register(harness, alice, receiver.url)["id"]
    receiver.takes, receiver.statuses = [1.2], [answer]
    make_project(harness, alice, "one")
    rest = rest_left(harness)
    assert rest is not None
    assert 3.6 <= rest < 6
    assert paused_until(harness, alice) is None  # not for the page: some seconds

    harness.clock.advance(seconds=1)
    make_project(harness, alice, "two")
    assert len(receiver.requests) == 1
    assert states(harness, alice, endpoint) == [first, ("pending", None, 0)]

    drain(harness, seconds=40)  # past the rest, and past the retry of the one the endpoint did not take
    assert len(receiver.requests) == (2 if answer == 200 else 3)
    assert [status for status, _, _ in states(harness, alice, endpoint)] == ["delivered", "delivered"]


@pytest.mark.parametrize("answer", [429, 502, 504])
def test_an_endpoint_that_asks_for_less_rests_and_nothing_is_spent_on_it(
    harness: Harness, receiver: Receiver, answer: int
) -> None:
    """A receiver with a limit of its own answers at once, so no rest came of the time it took: every delivery that
    waited was sent against the limit and spent an attempt on it, until none was left."""
    alice, _ = world(harness)
    endpoint = register(harness, alice, receiver.url)["id"]
    receiver.statuses = [answer]
    make_project(harness, alice, "one")
    harness.clock.advance(seconds=1)  # the list's order is that of creation
    make_project(harness, alice, "two")

    assert len(receiver.requests) == 1
    assert states(harness, alice, endpoint) == [("pending", "status", 1), ("pending", None, 0)]
    assert paused_until(harness, alice) is None  # not for the page: some seconds

    drain(harness, seconds=31)
    assert len(receiver.requests) == 3
    assert [status for status, _, _ in states(harness, alice, endpoint)] == ["delivered", "delivered"]


def test_an_endpoint_that_refuses_one_delivery_is_sent_the_next_at_once(harness: Harness, receiver: Receiver) -> None:
    alice, _ = world(harness)
    endpoint = register(harness, alice, receiver.url)["id"]
    receiver.statuses = [500]
    make_project(harness, alice, "one")
    harness.clock.advance(seconds=1)
    make_project(harness, alice, "two")

    assert states(harness, alice, endpoint) == [("pending", "status", 1), ("delivered", None, 1)]


def test_a_prompt_answer_takes_an_endpoint_back_from_its_rest(harness: Harness, receiver: Receiver) -> None:
    alice, _ = world(harness)
    endpoint = register(harness, alice, receiver.url)["id"]
    receiver.takes = [1.2]
    make_project(harness, alice, "one")
    assert rest_left(harness) is not None

    assert harness.client.post(f"{PERSONAL}/{endpoint}/test", headers=alice).status_code == 200
    assert rest_left(harness) is None
    make_project(harness, alice, "two")
    assert len(receiver.requests) == 3


def arrivals(harness: Harness) -> dict[str, int]:
    """How many deliveries have each status."""
    sql = "SELECT status, count(*) FROM app.webhook_deliveries GROUP BY status"
    return dict(superuser_query(harness.database_url, sql))


@pytest.fixture
def slow_receiver(receiver: Receiver, monkeypatch: pytest.MonkeyPatch) -> Receiver:
    """Its every answer counts as slow, and is a 2xx: it works, and takes its time."""
    monkeypatch.setattr(webhooks_domain, "SLOW_ANSWER_SECONDS", 0.05)
    receiver.takes = [0.1] * 200
    return receiver


def test_a_slow_receiver_gets_every_one_of_thirty_deliveries_made_at_once(
    harness: Harness, slow_receiver: Receiver
) -> None:
    """The drain runs every minute. A round that finds the endpoint resting is put off: it spends no attempt, so no
    delivery is given up for waiting its turn."""
    alice, _ = world(harness)
    register(harness, alice, slow_receiver.url)
    for number in range(30):
        make_project(harness, alice, f"p{number}")
    for _ in range(35):
        drain(harness, minutes=1)
    assert arrivals(harness) == {"delivered": 30}
    assert len(slow_receiver.requests) == 30


def test_a_slow_receiver_gets_every_one_of_an_hours_deliveries_at_one_a_minute(
    harness: Harness, slow_receiver: Receiver
) -> None:
    alice, _ = world(harness)
    register(harness, alice, slow_receiver.url)
    for number in range(60):
        make_project(harness, alice, f"p{number}")
        drain(harness, minutes=1)
    drain(harness, minutes=1)
    assert arrivals(harness) == {"delivered": 60}


def outbox_of_deliveries(harness: Harness) -> list[tuple[str, int]]:
    """(status, attempts counted) of every event that sends a delivery, the oldest first."""
    return superuser_query(
        harness.database_url,
        "SELECT status, attempts FROM app.outbox WHERE event_type = 'outgoing_webhooks.delivery_due'"
        " ORDER BY occurred_at, id",
    )


def test_a_round_put_off_writes_nothing_and_spends_no_attempt(harness: Harness, receiver: Receiver) -> None:
    alice, _ = world(harness)
    endpoint = register(harness, alice, receiver.url)["id"]
    silent(receiver)
    make_project(harness, alice, "one")
    before = deliveries(harness, alice, endpoint)

    harness.clock.advance(seconds=31)  # the retry is due, and the endpoint is left alone
    report = harness.container.kernel.outbox.drain()

    assert report.put_off == 1
    assert deliveries(harness, alice, endpoint) == before
    assert outbox_of_deliveries(harness) == [("pending", 1)]


def test_ten_real_sends_however_many_rounds_were_put_off(harness: Harness, receiver: Receiver) -> None:
    alice, _ = world(harness)
    endpoint = register(harness, alice, receiver.url)["id"]
    silent(receiver)
    for name in ("one", "two", "three"):
        make_project(harness, alice, name)
    put_off = 0
    for _ in range(12 * 60):  # the drain every minute, for twelve hours
        harness.clock.advance(minutes=1)
        put_off += harness.container.kernel.outbox.drain().put_off

    assert put_off > 10  # more rounds than a delivery has attempts
    assert states(harness, alice, endpoint) == [("failed", "unreachable", 10)] * 3
    assert outbox_of_deliveries(harness) == [("processed", 10)] * 3


# ------------------------------------------------------------------------------- an end by age (GIVE_UP_AFTER)


def failures_in_a_row(harness: Harness) -> int:
    """What the only endpoint's count towards being turned off stands at."""
    [(count,)] = superuser_query(harness.database_url, "SELECT consecutive_failures FROM app.webhook_endpoints")
    return count


def left_alone_again(harness: Harness, headers: dict[str, str], endpoint: str, receiver: Receiver) -> None:
    """A test by hand that gets no answer: the endpoint is left alone for the next five minutes."""
    silent(receiver)
    assert harness.client.post(f"{PERSONAL}/{endpoint}/test", headers=headers).status_code == 200


def not_tests(harness: Harness, headers: dict[str, str], endpoint: str) -> list[tuple[str, str | None, int]]:
    shown = deliveries(harness, headers, endpoint)
    return [(d["status"], d["failure"], d["attempts"]) for d in reversed(shown) if d["event"] != "endpoint.test"]


def test_a_delivery_that_has_not_arrived_in_three_days_is_given_up_without_being_sent(
    harness: Harness, receiver: Receiver
) -> None:
    """Sent before, it fails with what that attempt met and counts against the endpoint. Never sent, it fails as
    ``paused`` and says nothing about the endpoint."""
    alice, _ = world(harness)
    endpoint = register(harness, alice, receiver.url)["id"]
    silent(receiver)
    make_project(harness, alice, "one")
    harness.clock.advance(seconds=1)
    make_project(harness, alice, "two")

    harness.clock.advance(hours=71, minutes=58)
    left_alone_again(harness, alice, endpoint, receiver)
    harness.container.kernel.outbox.drain()
    assert not_tests(harness, alice, endpoint) == [("pending", "unreachable", 1), ("pending", None, 0)]

    harness.clock.advance(minutes=6)  # both are past three days, and past the wait they were put off to
    left_alone_again(harness, alice, endpoint, receiver)
    harness.container.kernel.outbox.drain()

    assert not_tests(harness, alice, endpoint) == [("failed", "unreachable", 1), ("failed", "paused", 0)]
    assert failures_in_a_row(harness) == 1


def test_a_delivery_three_days_old_is_given_up_when_its_attempt_fails(harness: Harness, receiver: Receiver) -> None:
    alice, _ = world(harness)
    endpoint = register(harness, alice, receiver.url)["id"]
    receiver.statuses = [500, 503]
    make_project(harness, alice, "one")
    drain(harness, hours=72)
    [shown] = deliveries(harness, alice, endpoint)
    assert (shown["status"], shown["failure"], shown["response_status"], shown["attempts"]) == (
        "failed",
        "status",
        503,
        2,
    )
    assert outbox_of_deliveries(harness) == [("processed", 2)]


def test_a_delivery_asked_for_again_has_three_days_more(harness: Harness, receiver: Receiver) -> None:
    alice, _ = world(harness)
    endpoint = register(harness, alice, receiver.url)["id"]
    make_project(harness, alice, "one")
    [first] = deliveries(harness, alice, endpoint)
    harness.clock.advance(days=4)
    receiver.statuses = [500]
    again = f"{PERSONAL}/{endpoint}/deliveries/{first['id']}/redeliver"
    assert harness.client.post(again, headers=alice).status_code == 200
    assert states(harness, alice, endpoint) == [("pending", "status", 2)]


def test_a_dead_endpoint_with_a_long_queue_is_turned_off_by_what_was_sent(
    harness: Harness, receiver: Receiver, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What was sent and is given up by age counts. What waited behind it and never was does not."""
    monkeypatch.setattr(webhooks_domain, "TURN_OFF_AFTER_FAILURES", 3)
    monkeypatch.setattr(webhooks_domain, "TURN_OFF_AFTER", timedelta(0))
    alice, _ = world(harness)
    endpoint = register(harness, alice, receiver.url)["id"]
    silent(receiver)
    for name in ("one", "two", "three"):  # each is sent once: the wait after the one before is over
        harness.clock.advance(minutes=6)
        make_project(harness, alice, name)
    for name in ("four", "five", "six", "seven"):  # behind the wait: never sent
        harness.clock.advance(seconds=1)
        make_project(harness, alice, name)
    assert enabled(harness, alice) == (True, None)

    harness.clock.advance(hours=72)
    left_alone_again(harness, alice, endpoint, receiver)
    harness.container.kernel.outbox.drain()

    assert enabled(harness, alice) == (False, "failing")
    assert not_tests(harness, alice, endpoint) == [("failed", "unreachable", 1)] * 3 + [("failed", "paused", 0)] * 4
    assert failures_in_a_row(harness) == 3


@pytest.mark.parametrize("bad_day", [4, 5])
def test_a_working_endpoint_stays_on_after_a_backlog_given_up_by_age_and_one_failure(
    one_attempt: Harness, slow_receiver: Receiver, monkeypatch: pytest.MonkeyPatch, bad_day: int
) -> None:
    """Behind the daily drain a slow endpoint's backlog is given up unsent. That is no failure of the endpoint, so the
    one request it fails a day or more later does not turn it off."""
    monkeypatch.setattr(webhooks_domain, "TURN_OFF_AFTER_FAILURES", 3)
    harness = one_attempt  # the failed request is its delivery's last attempt, whichever delivery it is
    alice, _ = world(harness)
    register(harness, alice, slow_receiver.url)
    for day in range(1, bad_day + 1):
        for number in range(8):
            make_project(harness, alice, f"d{day}-{number}")
        if day == bad_day:
            slow_receiver.statuses = [500]  # the drain's one request of that day, and only that one
        drain(harness, days=1)

    sql = "SELECT count(*) FROM app.webhook_deliveries WHERE status = 'failed' AND attempts = 0"
    [(never_sent,)] = superuser_query(harness.database_url, sql)
    assert never_sent >= 3  # enough to have turned it off, had they counted
    assert failures_in_a_row(harness) == 1
    assert enabled(harness, alice) == (True, None)


@pytest.mark.parametrize(
    "change", [{"url": "?v=2"}, {"enabled": False}], ids=["another address", "turned off and on again"]
)
def test_another_address_or_turning_on_again_ends_the_pause(
    harness: Harness, receiver: Receiver, change: dict[str, Any]
) -> None:
    alice, _ = world(harness)
    endpoint = register(harness, alice, receiver.url)["id"]
    one = f"{PERSONAL}/{endpoint}"
    silent(receiver)
    make_project(harness, alice, "one")
    answering(receiver)

    if "url" in change:
        change = {"url": receiver.url + change["url"]}
    assert harness.client.post(one, json=change, headers=alice).status_code == 200
    if "enabled" in change:
        assert harness.client.post(one, json={"enabled": True}, headers=alice).status_code == 200
    make_project(harness, alice, "two")
    assert len(receiver.requests) == 1


def test_a_hanging_endpoint_does_not_hold_up_another_owners_event(make_harness: Make, receiver: Receiver) -> None:
    """Alice's endpoint takes the request and never answers. Carol's event, raised meanwhile, is sent meanwhile; and
    once Alice's attempt has ended without an answer, her next events are not sent to it at all."""
    reached, release = threading.Event(), threading.Event()
    hung: list[str] = []

    def hang(seen: Seen) -> bytes:
        hung.append(seen.target)
        reached.set()
        release.wait(timeout=30)
        return reply(200)

    receiver.hang = hang
    harness = make_harness(SANDBOX, outgoing_webhook_http=receiver.http)
    alice, carol = harness.login("user_alice"), harness.login("user_carol")
    hanging = register(harness, alice, receiver.url.replace("/in", "/hang"))["id"]
    carols = register(harness, carol, receiver.url)["id"]
    first = threading.Thread(target=make_project, args=(harness, alice, "one"))
    started = time.monotonic()
    try:
        first.start()
        assert reached.wait(timeout=10)
        make_project(harness, carol, "carol's")
        took = time.monotonic() - started
        assert took < DELIVERY_TIMEOUT_SECONDS, "Carol's event waited until Alice's attempt had ended"
        assert [d["status"] for d in deliveries(harness, carol, carols)] == ["delivered"]
        first.join(timeout=30)
        for name in ("two", "three"):  # a second apart, so that they are listed in this order
            harness.clock.advance(seconds=1)
            make_project(harness, alice, name)
        drain(harness, seconds=60)  # the retries of all three, within the pause
    finally:
        release.set()
        first.join(timeout=30)

    assert hung == ["/hang"]  # asked once
    assert states(harness, alice, hanging) == [
        ("pending", "timeout", 1),
        ("pending", None, 0),
        ("pending", None, 0),
    ]


def test_sending_by_hand_is_limited_to_ten_a_minute_a_person(harness: Harness, receiver: Receiver) -> None:
    alice, _ = world(harness)
    endpoint = register(harness, alice, receiver.url)["id"]
    shared = register(harness, alice, receiver.url, path=IN_ACME)["id"]
    carol = harness.login("user_carol")
    carols = register(harness, carol, receiver.url)["id"]
    test = f"{PERSONAL}/{endpoint}/test"

    make_project(harness, alice)
    [delivery] = deliveries(harness, alice, endpoint)
    again = f"{PERSONAL}/{endpoint}/deliveries/{delivery['id']}/redeliver"
    for path in [test] * 4 + [again] * 4 + [f"{IN_ACME}/{shared}/test"] * 2:  # one count over all of them
        assert harness.client.post(path, headers=alice).status_code == 200, path
    for path in [test, again, f"{IN_ACME}/{shared}/test"]:
        refused = harness.client.post(path, headers=alice)
        assert (refused.status_code, refused.json()["code"]) == (429, "RATE_LIMITED"), path
        assert int(refused.headers["retry-after"]) > 0
    assert len(receiver.requests) == 11  # the project's event and the ten
    assert harness.client.post(f"{PERSONAL}/{carols}/test", headers=carol).status_code == 200

    harness.clock.advance(seconds=60)
    assert harness.client.post(test, headers=alice).status_code == 200


def test_a_delete_while_an_attempt_is_recorded_deadlocks_nobody(
    harness: Harness, receiver: Receiver, caplog: pytest.LogCaptureFixture
) -> None:
    """A delete locks the endpoint and then its deliveries. What records an attempt must lock them in that order."""
    alice, _ = world(harness)
    endpoint = register(harness, alice, receiver.url)["id"]
    receiver.statuses = [500, 410]  # 410 writes to the endpoint too
    make_project(harness, alice)
    [delivery] = deliveries(harness, alice, endpoint)
    retry = threading.Thread(target=drain, args=(harness,), kwargs={"seconds": 30})
    with psycopg.connect(harness.database_url) as deleting:
        deleting.execute("SELECT 1 FROM app.webhook_endpoints WHERE id = %s FOR UPDATE", (endpoint,))
        retry.start()
        wait_for_a_lock(harness.database_url)
        deleting.execute("SELECT 1 FROM app.webhook_deliveries WHERE id = %s FOR UPDATE NOWAIT", (delivery["id"],))
        deleting.execute("DELETE FROM app.webhook_endpoints WHERE id = %s", (endpoint,))
        deleting.commit()
    retry.join(timeout=30)
    assert not retry.is_alive()
    assert len(receiver.requests) == 2
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert superuser_query(harness.database_url, "SELECT count(*) FROM app.outbox WHERE status <> 'processed'") == [
        (0,)
    ]


def wait_for_a_lock(database_url: str) -> None:
    """Until a session of this database waits for another's lock."""
    waiting = "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'"
    for _ in range(500):
        if superuser_query(database_url, waiting) != [(0,)]:
            return
        time.sleep(0.02)
    raise AssertionError("nothing waited for a lock")


# ---------------------------------------------------------------------------------------------------------- secrets


def test_a_rotation_signs_with_both_secrets_for_a_day(harness: Harness, receiver: Receiver) -> None:
    alice, _ = world(harness)
    endpoint = register(harness, alice, receiver.url)["id"]
    old = secret_of(harness, alice, endpoint)
    rotate = f"{PERSONAL}/{endpoint}/rotate-secret"
    rotated = harness.client.post(rotate, json={"version": 1}, headers=alice)
    assert (rotated.status_code, rotated.json()["secret_version"]) == (200, 2)
    assert rotated.json()["previous_secret_valid_until"] == "2026-06-02T12:00:00Z"
    new = secret_of(harness, alice, endpoint)
    assert new != old

    harness.client.post(f"{PERSONAL}/{endpoint}/test", headers=alice)
    harness.clock.advance(hours=24, seconds=1)
    harness.client.post(f"{PERSONAL}/{endpoint}/test", headers=alice)
    during, after = receiver.requests
    assert len(during.headers["webhook-signature"].split(" ")) == 2
    assert signed_by(old, during)
    assert signed_by(new, during)
    assert len(after.headers["webhook-signature"].split(" ")) == 1
    assert signed_by(new, after)
    assert not signed_by(old, after)
    [shown] = harness.client.get(PERSONAL, headers=alice).json()["items"]
    assert shown["previous_secret_valid_until"] is None
    assert [a for a, _ in audit(harness)].count("webhook_endpoint:rotate_secret") == 1


def test_two_who_rotate_at_once_end_one_secret_not_two(harness: Harness, receiver: Receiver) -> None:
    alice, _ = world(harness)
    endpoint = register(harness, alice, receiver.url, path=IN_ACME)["id"]
    rotate = f"{IN_ACME}/{endpoint}/rotate-secret"
    first = harness.client.post(rotate, json={"version": 1}, headers=alice)
    second = harness.client.post(rotate, json={"version": 1}, headers=alice)
    assert (first.status_code, second.status_code) == (200, 409)
    # A version no endpoint can have is refused at the door, not by the database.
    assert harness.client.post(rotate, json={"version": 10**30}, headers=alice).status_code == 422
    assert harness.client.get(IN_ACME, headers=alice).json()["items"][0]["secret_version"] == 2


def test_a_changed_signing_key_changes_every_secret(make_harness: Make, receiver: Receiver) -> None:
    before = make_harness(SANDBOX, outgoing_webhook_http=receiver.http)
    alice = before.login("user_alice")
    endpoint = register(before, alice, receiver.url)["id"]
    old = secret_of(before, alice, endpoint)
    after = make_harness(
        {**SANDBOX, "outgoing_webhooks_signing_key": "another-test-only-key-000000000000"},
        outgoing_webhook_http=receiver.http,
    )
    alice = after.login("user_alice")
    new = secret_of(after, alice, endpoint)
    assert new != old
    after.client.post(f"{PERSONAL}/{endpoint}/test", headers=alice)
    [seen] = receiver.requests
    assert signed_by(new, seen)
    assert not signed_by(old, seen)


def test_the_secret_is_not_stored_and_is_not_cached(harness: Harness, receiver: Receiver) -> None:
    alice, _ = world(harness)
    endpoint = register(harness, alice, receiver.url)["id"]
    response = harness.client.post(f"{PERSONAL}/{endpoint}/secret", headers=alice)
    assert response.headers["cache-control"] == "no-store"
    stored = superuser_query(harness.database_url, "SELECT row_to_json(e)::text FROM app.webhook_endpoints e")
    assert response.json()["secret"].removeprefix("whsec_") not in str(stored)


# ------------------------------------------------------------------------------------------------------------ modes


def test_mock_mode_records_deliveries_and_sends_nothing(make_harness: Make, receiver: Receiver) -> None:
    h = make_harness(outgoing_webhook_http=receiver.http)  # mock is the tests' default, and needs no key
    alice = h.login("user_alice")
    endpoint = register(h, alice, receiver.url)["id"]
    make_project(h, alice)
    [delivery] = deliveries(h, alice, endpoint)
    assert (delivery["status"], delivery["attempts"], receiver.requests) == ("mocked", 1, [])
    assert h.client.get(PERSONAL, headers=alice).json()["sending"] == "mock"
    assert secret_of(h, alice, endpoint).startswith("whsec_")
    assert h.client.post(f"{PERSONAL}/{endpoint}/test", headers=alice).status_code == 200
    assert receiver.requests == []


def test_disabled_mode_makes_no_delivery_and_refuses_what_needs_one(make_harness: Make, receiver: Receiver) -> None:
    on = make_harness(SANDBOX, outgoing_webhook_http=receiver.http)
    alice = on.login("user_alice")
    endpoint = register(on, alice, receiver.url)["id"]
    on.client.post(f"{PERSONAL}/{endpoint}/test", headers=alice)
    [made] = deliveries(on, alice, endpoint)

    off = make_harness({"outgoing_webhooks_mode": "disabled"}, outgoing_webhook_http=receiver.http)
    alice = off.login("user_alice")
    one = f"{PERSONAL}/{endpoint}"
    for response in [
        off.client.post(f"{one}/secret", headers=alice),
        off.client.post(f"{one}/rotate-secret", json={"version": 1}, headers=alice),
        off.client.post(f"{one}/test", headers=alice),
        off.client.post(f"{one}/deliveries/{made['id']}/redeliver", headers=alice),
    ]:
        assert (response.status_code, response.json()["code"]) == (503, "NOT_CONFIGURED")
    assert off.client.get(PERSONAL, headers=alice).json()["sending"] == "off"
    register(off, alice, receiver.url)  # managing endpoints goes on
    make_project(off, alice)
    assert len(deliveries(off, alice, endpoint)) == 1
    assert len(receiver.requests) == 1


def test_a_delivery_waiting_when_sending_is_turned_off_ends(make_harness: Make, receiver: Receiver) -> None:
    on = make_harness(SANDBOX, outgoing_webhook_http=receiver.http)
    alice = on.login("user_alice")
    endpoint = register(on, alice, receiver.url)["id"]
    receiver.statuses = [500]
    make_project(on, alice)

    off = make_harness({"outgoing_webhooks_mode": "disabled"}, outgoing_webhook_http=receiver.http)
    off.clock.current = on.clock.now() + timedelta(hours=1)
    off.container.kernel.outbox.drain()
    [ended] = deliveries(off, off.login("user_alice"), endpoint)
    assert (ended["status"], ended["failure"], ended["attempts"]) == ("failed", "sending_off", 1)
    assert len(receiver.requests) == 1


# ---------------------------------------------------------------------------------------------- the rest of the life


def test_a_deleted_users_own_endpoints_go_and_an_organizations_stay(harness: Harness, receiver: Receiver) -> None:
    alice, _ = world(harness)
    register(harness, alice, receiver.url)
    shared = register(harness, alice, receiver.url, path=IN_ACME)["id"]
    user = harness.container.identity.resolver.personal(VerifiedIdentity("user_alice")).user_id
    with harness.container.kernel.store.as_system() as t:
        t.record(UserDeleted(user_id=user))
    harness.container.kernel.outbox.drain()
    rows = superuser_query(harness.database_url, "SELECT id::text FROM app.webhook_endpoints")
    assert rows == [(shared,)]


def test_the_job_deletes_deliveries_older_than_they_are_kept(harness: Harness, receiver: Receiver) -> None:
    alice, _ = world(harness)
    endpoint = register(harness, alice, receiver.url)["id"]
    harness.client.post(f"{PERSONAL}/{endpoint}/test", headers=alice)
    harness.clock.advance(days=30, seconds=1)
    harness.client.post(f"{PERSONAL}/{endpoint}/test", headers=alice)
    [job] = [j for j in harness.container.kernel.jobs.all() if j.name == "prune-webhook-deliveries"]
    assert job.run() == {"deliveries": 1}
    assert len(deliveries(harness, alice, endpoint)) == 1


def test_log_lines_hold_no_address_and_no_body(
    harness: Harness, receiver: Receiver, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    alice, _ = world(harness)
    register(harness, alice, f"{receiver.url}?token=not-to-be-logged")
    receiver.statuses = [500]
    # The most the product ever logs: LOG_LEVEL=debug, with the HTTP libraries at WARNING (``configure_logging``).
    for library in ("httpx", "httpcore"):
        monkeypatch.setattr(logging.getLogger(library), "level", logging.WARNING)
    with caplog.at_level(logging.DEBUG):
        project = make_project(harness, alice, "a name that stays private")
        drain(harness)
    records = [r for r in caplog.records if r.getMessage() == "outgoing_webhook_delivery"]
    assert [(r.event_name, r.status) for r in records] == [(CREATED, 500), (CREATED, 200)]  # type: ignore[attr-defined]
    everything = caplog.text + " ".join(str(vars(r)) for r in records)
    for private in ("not-to-be-logged", "hooks.test", "a name that stays private", project):
        assert private not in everything, private
