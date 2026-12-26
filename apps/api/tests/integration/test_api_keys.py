"""API keys through the routes (KEY-01 to KEY-12, T-35, T-36): what a key may do, when it is dead, what is kept of
it, its bounds, and who sees and revokes it. The other tenant's side is test_api_keys_sweep.py, the database's
test_api_keys_rls.py."""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import uuid
from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest

from app.kernel.notices import Notice
from app.kernel.tenancy import Role
from app.modules.api_keys import service as keys_service
from app.modules.api_keys.adapters import PgApiKeyRepository
from app.modules.api_keys.domain import well_formed
from app.modules.identity.adapters.clerk import ClerkWebhookVerifier
from app.modules.identity.domain import ExternalMembership
from tests.conftest import Harness, superuser_query
from tests.integration.test_contract_conformance import _clerk_signed
from tests.integration.test_platform import SVIX_SECRET
from tests.lock_waits import wait_for_lock_wait
from tests.membership_races import DOWNGRADE, REMOVE, change_after_resolution

pytestmark = pytest.mark.db

ACME = "org_acme"
OTHER = "org_other"
PERSONAL = "/api/v1/api-keys"
IN_ACME = f"/api/v1/orgs/{ACME}/api-keys"
CURRENT = f"{PERSONAL}/current"
PROJECTS = "/api/v1/projects"
ACME_PROJECTS = f"/api/v1/orgs/{ACME}/projects"
READ, CREATE, DELETE = "project:read", "project:create", "project:delete"
STALE = 301  # past MEMBERSHIP_MAX_STALENESS_SECONDS: the membership is read again
GIVE_UP_SECONDS = 60.0  # ends a broken test; nothing measures it

Make = Callable[..., Harness]
Headers = dict[str, str]


def world(harness: Harness) -> tuple[Headers, Headers]:
    """Alice administers Acme and Other, and Bob is a member of Acme."""
    harness.directory.set("user_alice", [ExternalMembership(ACME, Role.ADMIN), ExternalMembership(OTHER, Role.ADMIN)])
    harness.directory.set("user_bob", [ExternalMembership(ACME, Role.MEMBER)])
    return harness.login("user_alice"), harness.login("user_bob")


@pytest.fixture
def harness(make_harness: Make) -> Harness:
    return make_harness(identity_webhook_verifier=ClerkWebhookVerifier(SVIX_SECRET))


def bearer(key: str) -> Headers:
    return {"Authorization": f"Bearer {key}"}


def make(
    harness: Harness, headers: Headers, *scopes: str, path: str = PERSONAL, name: str = "ci", days: int = 90
) -> tuple[str, dict[str, Any]]:
    body = {"name": name, "scopes": list(scopes or (READ,)), "expires_in_days": days}
    response = harness.client.post(path, json=body, headers=headers)
    assert response.status_code == 201, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()["key"], response.json()["api_key"]


def status(harness: Harness, method: str, path: str, headers: Headers, **kwargs: Any) -> int:
    return harness.client.request(method, path, headers=headers, **kwargs).status_code


def listed(harness: Harness, headers: Headers, path: str = PERSONAL) -> dict[str, Any]:
    response = harness.client.get(path, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def names_of(harness: Harness, headers: Headers, path: str = PERSONAL) -> list[str]:
    return [item["name"] for item in listed(harness, headers, path)["items"]]


def clerk(harness: Harness, kind: str, identifier: str) -> None:
    payload = json.dumps({"type": kind, "data": {"id": identifier, "deleted": True}}).encode()
    response = harness.client.post("/api/v1/webhooks/clerk", content=payload, headers=_clerk_signed(payload))
    assert response.status_code == 200, response.text


def whole_database(harness: Harness) -> str:
    """Every row of every table of the application, as text."""
    tables = superuser_query(
        harness.database_url,
        "SELECT table_name FROM information_schema.tables WHERE table_schema = 'app' AND table_type = 'BASE TABLE'",
    )
    rows: list[str] = []
    for (table,) in tables:
        rows += [r for (r,) in superuser_query(harness.database_url, f'SELECT t::text FROM app."{table}" t')]
    return "\n".join(rows)


# -- What is kept of a key -----------------------------------------------------------------------------------------------


def test_a_key_is_told_once_and_only_its_digest_is_kept(harness: Harness, caplog: pytest.LogCaptureFixture) -> None:
    alice, _ = world(harness)
    with caplog.at_level(logging.DEBUG):
        key, item = make(harness, alice, READ, name="nightly export")
        assert status(harness, "GET", PROJECTS, bearer(key)) == 200
        assert status(harness, "GET", PROJECTS, bearer(key[:-1] + "0" if key[-1] != "0" else key[:-1] + "1")) == 401
        page = listed(harness, alice)
        assert status(harness, "DELETE", f"{PERSONAL}/{item['id']}", alice) == 204

    assert well_formed(key)
    assert (item["start"], item["last_four"]) == (key[:8], key[-4:])
    [shown] = page["items"]
    assert key not in json.dumps(page)
    assert shown["start"] == key[:8]
    logged = "\n".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)
    assert key not in logged
    assert hashlib.sha256(key.encode()).hexdigest() not in logged

    key, item = make(harness, alice, READ)
    [(digest, start, last_four)] = superuser_query(
        harness.database_url, "SELECT key_digest, key_start, key_last_four FROM app.api_keys"
    )
    assert (bytes(digest), start, last_four) == (hashlib.sha256(key.encode()).digest(), key[:8], key[-4:])
    everything = whole_database(harness)
    assert key not in everything
    assert key[4:-4] not in everything
    assert superuser_query(
        harness.database_url, "SELECT count(*) FROM app.audit_log WHERE action = 'api_key:create'"
    ) == [(2,)]


# -- What a key may do ---------------------------------------------------------------------------------------------------


def test_a_key_calls_what_its_scopes_name_and_nothing_else(harness: Harness) -> None:
    alice, _ = world(harness)
    assert status(harness, "POST", PROJECTS, alice, json={"name": "mine"}) == 201
    reader, _item = make(harness, alice, READ)
    writer, _item = make(harness, alice, CREATE)

    assert [p["name"] for p in harness.client.get(PROJECTS, headers=bearer(reader)).json()["items"]] == ["mine"]
    refused = harness.client.post(PROJECTS, json={"name": "no"}, headers=bearer(reader))
    assert (refused.status_code, refused.json()["code"]) == (403, "FORBIDDEN")
    assert "does not have the scope project:create" in refused.json()["detail"]
    assert status(harness, "GET", PROJECTS, bearer(writer)) == 403
    assert status(harness, "POST", PROJECTS, bearer(writer), json={"name": "by a key"}) == 201
    assert sorted(p["name"] for p in harness.client.get(PROJECTS, headers=alice).json()["items"]) == [
        "by a key",
        "mine",
    ]


def test_a_key_works_only_in_the_context_it_was_made_for(harness: Harness) -> None:
    alice, _ = world(harness)
    personal, _item = make(harness, alice, READ)
    shared, _item = make(harness, alice, READ, path=IN_ACME)

    assert status(harness, "GET", PROJECTS, bearer(personal)) == 200
    assert status(harness, "GET", ACME_PROJECTS, bearer(shared)) == 200
    for path, key in (
        (ACME_PROJECTS, personal),
        (PROJECTS, shared),
        (f"/api/v1/orgs/{OTHER}/projects", shared),  # Alice administers it too: the key was not made for it
        ("/api/v1/orgs/org_nobody/projects", shared),
    ):
        response = harness.client.get(path, headers=bearer(key))
        assert (response.status_code, response.json()["code"]) == (403, "FORBIDDEN"), path


def test_no_key_manages_keys(harness: Harness) -> None:
    alice, _ = world(harness)
    everything = listed(harness, alice)["scopes"]
    _, victim = make(harness, alice, READ)
    for key, base in (
        (make(harness, alice, *everything)[0], PERSONAL),
        (make(harness, alice, *listed(harness, alice, IN_ACME)["scopes"], path=IN_ACME)[0], IN_ACME),
    ):
        body = {"name": "x", "scopes": [READ], "expires_in_days": 1}
        for method, path, kwargs in (
            ("GET", base, {}),
            ("POST", base, {"json": body}),
            ("DELETE", f"{base}/{victim['id']}", {}),
        ):
            response = harness.client.request(method, path, headers=bearer(key), **kwargs)
            assert (response.status_code, response.json()["code"]) == (403, "FORBIDDEN"), (method, path)
    assert len(listed(harness, alice)["items"]) == 2  # nothing was made or revoked by a key


def test_a_key_is_told_what_it_is(harness: Harness) -> None:
    alice, _ = world(harness)
    personal, mine = make(harness, alice, READ, CREATE, name="mine", days=30)
    shared, _item = make(harness, alice, DELETE, path=IN_ACME, name="acme")

    answer = harness.client.get(CURRENT, headers=bearer(personal)).json()
    assert answer == {
        "id": mine["id"],
        "name": "mine",
        "context": "personal",
        "organization_id": None,
        "scopes": [CREATE, READ],
        "created_at": mine["created_at"],
        "expires_at": mine["expires_at"],
    }
    answer = harness.client.get(CURRENT, headers=bearer(shared)).json()
    assert (answer["context"], answer["organization_id"], answer["scopes"]) == ("organization", ACME, [DELETE])
    response = harness.client.get(CURRENT, headers=alice)  # a session is no key
    assert (response.status_code, response.json()["code"]) == (403, "FORBIDDEN")


def test_a_key_sent_any_other_way_is_not_accepted(harness: Harness) -> None:
    alice, _ = world(harness)
    key, _item = make(harness, alice, READ)
    assert harness.client.get(f"{PROJECTS}?api_key={key}").status_code == 401
    assert harness.client.get(PROJECTS, headers={"Cookie": f"api_key={key}"}).status_code == 401
    assert harness.client.get(PROJECTS, headers={"X-API-Key": key}).status_code == 401
    assert harness.client.get(PROJECTS, headers={"Authorization": f"Token {key}"}).status_code == 401


# pack:mcp:start
def test_the_mcp_endpoint_refuses_a_key(make_harness: Make) -> None:
    harness = make_harness({"mcp_enabled": True})
    alice, _ = world(harness)
    key, _item = make(harness, alice, *listed(harness, alice)["scopes"])
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    headers = {**bearer(key), "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-06-18"}
    response = harness.client.post("/api/v1/mcp", json=message, headers=headers)
    assert response.status_code == 401, response.text


# pack:mcp:end


# -- When a key is dead ----------------------------------------------------------------------------------------------------


def test_a_key_expires(harness: Harness) -> None:
    alice, _ = world(harness)
    key, _item = make(harness, alice, READ, days=30)
    harness.clock.advance(days=30, seconds=-1)
    assert status(harness, "GET", PROJECTS, bearer(key)) == 200
    harness.clock.advance(seconds=1)
    for path in (PROJECTS, CURRENT):
        response = harness.client.get(path, headers=bearer(key))
        assert (response.status_code, response.json()["code"]) == (401, "UNAUTHENTICATED")
    [shown] = listed(harness, harness.login("user_alice"))["items"]
    assert shown["expired"] is True


def test_a_revoked_key_is_refused_at_once(harness: Harness) -> None:
    alice, _ = world(harness)
    key, item = make(harness, alice, READ)
    assert status(harness, "GET", PROJECTS, bearer(key)) == 200
    assert status(harness, "DELETE", f"{PERSONAL}/{item['id']}", alice) == 204
    assert status(harness, "GET", PROJECTS, bearer(key)) == 401
    assert status(harness, "GET", CURRENT, bearer(key)) == 401
    assert status(harness, "DELETE", f"{PERSONAL}/{item['id']}", alice) == 404  # it is gone


def test_every_dead_key_is_refused_alike(harness: Harness, caplog: pytest.LogCaptureFixture) -> None:
    """A caller cannot tell an unknown key from a revoked or an expired one; the log can."""
    alice, _ = world(harness)
    revoked, item = make(harness, alice, READ)
    status(harness, "DELETE", f"{PERSONAL}/{item['id']}", alice)
    expired, _item = make(harness, alice, READ, days=1)
    harness.clock.advance(days=2)
    unknown = keys_service.new_key()
    with caplog.at_level(logging.WARNING):
        answers = [harness.client.get(PROJECTS, headers=bearer(k)) for k in (revoked, expired, unknown, "uak_short")]
    bodies = {(r.status_code, r.json()["code"], r.json()["detail"]) for r in answers}
    assert len(bodies) == 1
    assert next(iter(bodies))[0] == 401
    causes = [r.cause for r in caplog.records if r.getMessage() == "key_rejected"]  # type: ignore[attr-defined]
    assert causes == ["unknown", "expired", "unknown", "malformed"]


def test_a_malformed_key_costs_no_query(harness: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    looked: list[bytes] = []
    original = PgApiKeyRepository.lookup
    monkeypatch.setattr(PgApiKeyRepository, "lookup", lambda self, d: looked.append(d) or original(self, d))
    for token in ("uak_", "uak_nope", "uak_" + "A" * 49, "uak_" + "A" * 4000):
        assert status(harness, "GET", PROJECTS, bearer(token)) == 401
    assert looked == []
    assert status(harness, "GET", PROJECTS, bearer(keys_service.new_key())) == 401
    assert len(looked) == 1


def test_the_digest_is_compared_in_constant_time(harness: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    alice, _ = world(harness)
    key, _item = make(harness, alice, READ)
    compared: list[tuple[bytes, bytes]] = []
    original = keys_service.hmac.compare_digest
    monkeypatch.setattr(keys_service.hmac, "compare_digest", lambda a, b: compared.append((a, b)) or original(a, b))
    assert status(harness, "GET", PROJECTS, bearer(key)) == 200
    digest = hashlib.sha256(key.encode()).digest()
    assert compared == [(digest, digest)]

    # Whatever the lookup answers, a row of another digest signs nobody in.
    lookup = PgApiKeyRepository.lookup
    monkeypatch.setattr(
        PgApiKeyRepository,
        "lookup",
        lambda self, d: replace(lookup(self, d), digest=bytes(32)),  # type: ignore[type-var]
    )
    assert status(harness, "GET", PROJECTS, bearer(key)) == 401


def test_turned_off_every_key_is_refused_and_none_is_made(make_harness: Make) -> None:
    on = make_harness()
    alice, _ = world(on)
    key, item = make(on, alice, READ)
    off = make_harness({"api_keys_enabled": False})
    alice_off, _ = world(off)

    for path in (PROJECTS, CURRENT):
        response = off.client.get(path, headers=bearer(key))
        assert (response.status_code, response.json()["code"]) == (401, "UNAUTHENTICATED")
    page = listed(off, alice_off)
    assert (page["enabled"], page["can"]["create"], [i["id"] for i in page["items"]]) == (False, False, [item["id"]])
    body = {"name": "x", "scopes": [READ], "expires_in_days": 1}
    response = off.client.post(PERSONAL, json=body, headers=alice_off)
    assert (response.status_code, response.json()["code"]) == (503, "NOT_CONFIGURED")
    assert status(off, "DELETE", f"{PERSONAL}/{item['id']}", alice_off) == 204  # it can still be revoked
    assert listed(on, alice)["enabled"] is True


def test_a_removed_members_key_is_dead(harness: Harness) -> None:
    _, bob = world(harness)
    key, _item = make(harness, bob, READ, path=IN_ACME)
    assert status(harness, "GET", ACME_PROJECTS, bearer(key)) == 200
    harness.directory.set("user_bob", [])
    harness.clock.advance(seconds=STALE)
    for path in (ACME_PROJECTS, CURRENT):
        response = harness.client.get(path, headers=bearer(key))
        assert (response.status_code, response.json()["code"]) == (404, "NOT_FOUND"), path


def test_a_downgraded_members_key_is_narrower(harness: Harness) -> None:
    alice, _ = world(harness)
    project = harness.client.post(ACME_PROJECTS, json={"name": "kept"}, headers=alice).json()["id"]
    key, _item = make(harness, alice, READ, DELETE, path=IN_ACME)
    harness.directory.set("user_alice", [ExternalMembership(ACME, Role.MEMBER)])
    harness.clock.advance(seconds=STALE)
    response = harness.client.delete(f"{ACME_PROJECTS}/{project}", headers=bearer(key))
    assert (response.status_code, response.json()["code"]) == (403, "FORBIDDEN")
    assert status(harness, "GET", ACME_PROJECTS, bearer(key)) == 200  # reading is a member's


def test_a_deleted_users_keys_are_refused_and_deleted(harness: Harness) -> None:
    alice, bob = world(harness)
    personal, _item = make(harness, bob, READ)
    shared, _item = make(harness, bob, READ, path=IN_ACME)
    make(harness, alice, READ, path=IN_ACME, name="stays")

    clerk(harness, "user.deleted", "user_bob")

    for key in (personal, shared):
        assert status(harness, "GET", CURRENT, bearer(key)) == 401
    assert superuser_query(harness.database_url, "SELECT name FROM app.api_keys") == [("stays",)]


def test_the_keys_of_a_deleted_organization_are_dead(harness: Harness) -> None:
    alice, _ = world(harness)
    key, _item = make(harness, alice, READ, path=IN_ACME)
    harness.directory.set("user_alice", [ExternalMembership(OTHER, Role.ADMIN)])
    clerk(harness, "organization.deleted", ACME)
    assert status(harness, "GET", ACME_PROJECTS, bearer(key)) == 401


# -- Bounds ------------------------------------------------------------------------------------------------------------


def test_ten_keys_per_user_and_context(harness: Harness) -> None:
    alice, bob = world(harness)
    for _ in range(10):
        make(harness, alice, READ, days=1)
    body = {"name": "x", "scopes": [READ], "expires_in_days": 1}
    response = harness.client.post(PERSONAL, json=body, headers=alice)
    assert (response.status_code, response.json()["code"]) == (409, "CONFLICT")
    assert "10" in response.json()["detail"]
    for _ in range(10):
        make(harness, alice, READ, path=IN_ACME, days=1)  # another context has its own count
    assert status(harness, "POST", IN_ACME, alice, json=body) == 409
    make(harness, bob, READ)  # and so does another user
    harness.clock.advance(days=2)  # expired keys count until they are deleted or revoked
    alice = harness.login("user_alice")
    assert status(harness, "POST", PERSONAL, alice, json=body) == 409
    [first, *_] = listed(harness, alice)["items"]
    assert status(harness, "DELETE", f"{PERSONAL}/{first['id']}", alice) == 204
    assert status(harness, "POST", PERSONAL, alice, json=body) == 201


def test_another_members_keys_count_against_nobodys_ten(harness: Harness) -> None:
    """KEY-07: per user and context. An administrator sees every member's keys, and counts only their own."""
    alice, bob = world(harness)
    for _ in range(10):
        make(harness, bob, READ, path=IN_ACME, days=1)
    make(harness, alice, READ, path=IN_ACME)


def test_two_keys_made_at_once_do_not_pass_the_limit(harness: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    """KEY-07: with nine keys, two requests arrive together; the lock on the user's count lets one look at a time."""
    alice, _ = world(harness)
    for _ in range(9):
        make(harness, alice, READ)
    count = PgApiKeyRepository.count_for_new_key
    counted: list[int] = []
    both = threading.Event()  # a second request counted while the first had not committed
    queued: list[bool] = []

    def count_then_wait(self: PgApiKeyRepository, ctx: Any) -> int:
        found = count(self, ctx)
        counted.append(found)
        if len(counted) > 1:
            both.set()
        else:  # the first goes on once the other request waits for this lock
            wait_for_lock_wait(harness.database_url, timeout=GIVE_UP_SECONDS, or_until=both)
            queued.append(not both.is_set())
        return found

    monkeypatch.setattr(PgApiKeyRepository, "count_for_new_key", count_then_wait)
    body = {"name": "x", "scopes": [READ], "expires_in_days": 1}
    answers: list[int] = []
    senders = [
        threading.Thread(target=lambda: answers.append(status(harness, "POST", PERSONAL, alice, json=body)))
        for _ in range(2)
    ]
    for sender in senders:
        sender.start()
    for sender in senders:
        sender.join(2 * GIVE_UP_SECONDS)
    assert queued == [True]
    assert (sorted(answers), counted) == ([201, 409], [9, 10])


@pytest.mark.parametrize(("change", "answer"), [(DOWNGRADE, 400), (REMOVE, 404)], ids=["downgraded", "removed"])
def test_the_role_is_read_again_as_a_key_is_made(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, change: str, answer: int
) -> None:
    """KEY-03, TEN-07: what commits after the request's context was resolved names no scope and makes no key."""
    alice, _ = world(harness)
    listed(harness, alice, IN_ACME)  # Alice is known to be Acme's administrator
    change_after_resolution(harness, monkeypatch, change)

    body = {"name": "late", "scopes": [DELETE], "expires_in_days": 1}  # project:delete is an administrator's alone
    assert status(harness, "POST", IN_ACME, alice, json=body) == answer
    assert superuser_query(harness.database_url, "SELECT count(*) FROM app.api_keys") == [(0,)]
    # KEY-09: who lost their membership is recorded as refused; a scope the new role lacks is bad input, not a refusal.
    refusals = superuser_query(harness.database_url, "SELECT action, outcome FROM app.audit_log")
    assert refusals == ([("api_key:create", "denied")] if change == REMOVE else [])


def test_requests_per_key_per_minute_are_bounded(make_harness: Make) -> None:
    harness = make_harness({"api_key_requests_per_minute": 3})
    alice, _ = world(harness)
    key, _item = make(harness, alice, READ)
    other, _item = make(harness, alice, READ)
    assert [status(harness, "GET", PROJECTS, bearer(key)) for _ in range(3)] == [200, 200, 200]
    harness.clock.advance(seconds=20)  # the window is a minute of the clock, so 40 seconds of it are left
    response = harness.client.get(PROJECTS, headers=bearer(key))
    assert (response.status_code, response.json()["code"]) == (429, "RATE_LIMITED")
    assert response.headers["retry-after"] == "40"
    assert status(harness, "GET", CURRENT, bearer(key)) == 429
    assert status(harness, "GET", PROJECTS, bearer(other)) == 200  # each key has its own
    assert status(harness, "GET", PROJECTS, alice) == 200  # and a session is not counted as a key
    harness.clock.advance(seconds=39)
    assert status(harness, "GET", PROJECTS, bearer(key)) == 429
    harness.clock.advance(seconds=1)
    assert status(harness, "GET", PROJECTS, bearer(key)) == 200


def test_two_requests_at_once_at_the_edge_of_a_keys_limit_pass_once(
    make_harness: Make, monkeypatch: pytest.MonkeyPatch
) -> None:
    """KEY-07: both have looked the key up, in a transaction still open, before either is counted."""
    harness = make_harness({"api_key_requests_per_minute": 2})
    alice, _ = world(harness)
    key, _item = make(harness, alice, READ)
    assert status(harness, "GET", PROJECTS, bearer(key)) == 200  # one request of the minute's two is left
    looked = threading.Barrier(2)
    lookup = PgApiKeyRepository.lookup

    def both_look_first(repo: PgApiKeyRepository, digest: bytes) -> Any:
        found = lookup(repo, digest)
        looked.wait(GIVE_UP_SECONDS)
        return found

    monkeypatch.setattr(PgApiKeyRepository, "lookup", both_look_first)
    answers: list[int] = []
    senders = [
        threading.Thread(target=lambda: answers.append(status(harness, "GET", PROJECTS, bearer(key)))) for _ in range(2)
    ]
    for sender in senders:
        sender.start()
    for sender in senders:
        sender.join(2 * GIVE_UP_SECONDS)
    assert sorted(answers) == [200, 429]


def counted_and_used(harness: Harness) -> tuple[int, int]:
    """The requests counted against keys, and the keys whose use is noted."""
    [(counted,)] = superuser_query(
        harness.database_url,
        "SELECT coalesce(sum(hits), 0)::int FROM app.rate_limit_counters WHERE bucket_key LIKE 'api-key:%%'",
    )
    [(used,)] = superuser_query(
        harness.database_url, "SELECT count(*) FROM app.api_keys WHERE last_used_at IS NOT NULL"
    )
    return counted, used


@pytest.mark.parametrize("dead", ["unknown", "expired", "another digest"])
def test_a_key_that_is_not_good_counts_and_notes_nothing(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, dead: str
) -> None:
    alice, _ = world(harness)
    key, item = make(harness, alice, READ, days=1)
    if dead == "unknown":
        assert status(harness, "DELETE", f"{PERSONAL}/{item['id']}", alice) == 204
        key, _item = make(harness, alice, READ, days=1)
        superuser_query(harness.database_url, "UPDATE app.api_keys SET key_digest = sha256('x')")
    elif dead == "expired":
        harness.clock.advance(days=1)
    else:  # a query that answered another key's row: the comparison in the application refuses it
        lookup = PgApiKeyRepository.lookup

        def another(repo: PgApiKeyRepository, digest: bytes) -> Any:
            found = lookup(repo, digest)
            assert found is not None
            return replace(found, digest=hashlib.sha256(b"another").digest())

        monkeypatch.setattr(PgApiKeyRepository, "lookup", another)

    assert status(harness, "GET", PROJECTS, bearer(key)) == 401
    assert counted_and_used(harness) == (0, 0)


def test_a_request_is_counted_whatever_its_route_answers(make_harness: Make) -> None:
    """A route that refuses the key says so whatever the count; only one that takes it answers 429."""
    harness = make_harness({"api_key_requests_per_minute": 2})
    alice, _ = world(harness)
    key, _item = make(harness, alice, READ)
    refused = {"json": {"name": "a"}}  # the key does not name project:create
    assert [status(harness, "POST", PROJECTS, bearer(key), **refused) for _ in range(2)] == [403, 403]
    assert counted_and_used(harness) == (2, 1)
    assert status(harness, "GET", PROJECTS, bearer(key)) == 429
    assert status(harness, "POST", PROJECTS, bearer(key), **refused) == 403


def test_a_keys_writes_count_as_its_users(make_harness: Make) -> None:
    harness = make_harness({"writes_per_user_per_minute": 3})
    alice, bob = world(harness)
    key, _item = make(harness, alice, CREATE)  # one write
    assert status(harness, "POST", PROJECTS, alice, json={"name": "a"}) == 201
    assert status(harness, "POST", PROJECTS, bearer(key), json={"name": "b"}) == 201
    assert status(harness, "POST", PROJECTS, bearer(key), json={"name": "c"}) == 429
    assert status(harness, "POST", PROJECTS, alice, json={"name": "c"}) == 429
    assert status(harness, "POST", PROJECTS, bob, json={"name": "c"}) == 201


def test_a_use_is_noted_at_most_once_in_five_minutes(harness: Harness) -> None:
    alice, _ = world(harness)
    key, _item = make(harness, alice, READ)

    def used() -> Any:
        [(at,)] = superuser_query(harness.database_url, "SELECT last_used_at FROM app.api_keys")
        return at

    assert used() is None
    assert listed(harness, alice)["items"][0]["last_used_at"] is None
    status(harness, "GET", PROJECTS, bearer(key))
    first = used()
    assert first == harness.clock.now()
    harness.clock.advance(minutes=4, seconds=59)
    status(harness, "GET", PROJECTS, bearer(key))
    assert used() == first
    harness.clock.advance(seconds=1)
    status(harness, "GET", PROJECTS, bearer(key))
    assert used() == first + timedelta(minutes=5)


def test_a_use_another_request_noted_meanwhile_is_not_written_again(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """KEY-08: two requests read the key before either noted its use; the second writes nothing over the first."""
    alice, _ = world(harness)
    key, _item = make(harness, alice, READ)
    assert status(harness, "GET", PROJECTS, bearer(key)) == 200
    noted = superuser_query(harness.database_url, "SELECT last_used_at FROM app.api_keys")
    lookup = PgApiKeyRepository.lookup

    def read_before_it_was_noted(repo: PgApiKeyRepository, digest: bytes) -> Any:
        found = lookup(repo, digest)
        assert found is not None
        return replace(found, last_used_at=None)

    monkeypatch.setattr(PgApiKeyRepository, "lookup", read_before_it_was_noted)
    harness.clock.advance(minutes=1)
    assert status(harness, "GET", PROJECTS, bearer(key)) == 200
    assert superuser_query(harness.database_url, "SELECT last_used_at FROM app.api_keys") == noted


def test_the_job_deletes_keys_thirty_days_after_they_expired(harness: Harness) -> None:
    alice, _ = world(harness)
    make(harness, alice, READ, days=1, name="old")
    make(harness, alice, READ, days=3, name="newer")
    [job] = [j for j in harness.container.kernel.jobs.all() if j.name == "prune-api-keys"]

    harness.clock.advance(days=31, seconds=-1)
    assert job.run() == {"keys": 0}
    harness.clock.advance(seconds=1)
    assert job.run() == {"keys": 1}
    assert superuser_query(harness.database_url, "SELECT name FROM app.api_keys") == [("newer",)]
    harness.clock.advance(days=2)
    assert job.run() == {"keys": 1}


# -- What a user may ask for ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("change", "status_code", "code"),
    [
        ({"name": ""}, 422, "VALIDATION_FAILED"),
        ({"name": "   "}, 422, "VALIDATION_FAILED"),
        ({"name": "x" * 121}, 422, "VALIDATION_FAILED"),
        ({"name": "a\u202eb"}, 400, "INVALID_REQUEST"),
        ({"name": "a\u200bb"}, 400, "INVALID_REQUEST"),
        ({"name": "a\nb"}, 400, "INVALID_REQUEST"),
        ({"expires_in_days": 0}, 422, "VALIDATION_FAILED"),
        ({"expires_in_days": 367}, 422, "VALIDATION_FAILED"),
        ({"expires_in_days": None}, 422, "VALIDATION_FAILED"),
        ({"scopes": []}, 422, "VALIDATION_FAILED"),
        ({"scopes": ["project:read"] * 101}, 422, "VALIDATION_FAILED"),
        ({"scopes": ["nothing:real"]}, 400, "INVALID_REQUEST"),
        ({"scopes": ["api_key:create"]}, 400, "INVALID_REQUEST"),
        ({"scopes": ["api_key:manage_all"]}, 400, "INVALID_REQUEST"),
        ({"extra": 1}, 422, "VALIDATION_FAILED"),
    ],
)
def test_what_a_key_cannot_be_made_of(harness: Harness, change: dict[str, Any], status_code: int, code: str) -> None:
    alice, _ = world(harness)
    body = {"name": "ci", "scopes": [READ], "expires_in_days": 90, **change}
    body = {name: value for name, value in body.items() if value is not None}
    response = harness.client.post(PERSONAL, json=body, headers=alice)
    assert (response.status_code, response.json()["code"]) == (status_code, code), response.text
    assert superuser_query(harness.database_url, "SELECT count(*) FROM app.api_keys") == [(0,)]


def test_an_expiry_is_required_and_the_longest_is_366_days(harness: Harness) -> None:
    alice, _ = world(harness)
    assert status(harness, "POST", PERSONAL, alice, json={"name": "ci", "scopes": [READ]}) == 422
    _, item = make(harness, alice, READ, days=366)
    lifetime = harness.clock.now() + timedelta(days=366)
    assert item["expires_at"].startswith(f"{lifetime:%Y-%m-%dT%H:%M:%S}")


def test_the_offered_scopes_are_what_the_caller_holds(harness: Harness) -> None:
    alice, bob = world(harness)
    admin = listed(harness, alice, IN_ACME)["scopes"]
    member = listed(harness, bob, IN_ACME)["scopes"]
    assert DELETE in admin
    assert DELETE not in member
    assert READ in member
    assert not [s for s in admin + member if s.startswith("api_key:")]
    refused = harness.client.post(IN_ACME, json={"name": "x", "scopes": [DELETE], "expires_in_days": 1}, headers=bob)
    assert (refused.status_code, refused.json()["code"]) == (400, "INVALID_REQUEST")


def test_a_session_someone_else_started_cannot_make_a_key(make_harness: Make) -> None:
    """A key outlives the session that made it, so support acting as a user leaves none behind."""
    harness = make_harness({"clerk_allow_impersonation": True})
    alice, _ = world(harness)
    _, item = make(harness, alice, READ)
    support = harness.login("user_alice", actor="user_support")
    body = {"name": "left behind", "scopes": [READ], "expires_in_days": 366}
    for path in (PERSONAL, IN_ACME):
        response = harness.client.post(path, json=body, headers=support)
        assert (response.status_code, response.json()["code"]) == (403, "FORBIDDEN")
    assert listed(harness, support)["can"]["create"] is False
    assert names_of(harness, support) == ["ci"]
    # KEY-09: the attempt is in the audit log of the context it was made in, with who made it.
    denied = superuser_query(
        harness.database_url,
        "SELECT o.clerk_org_id, a.action, a.impersonator_clerk_id, a.target_id FROM app.audit_log a "
        "LEFT JOIN app.organizations o ON o.id = a.org_id WHERE a.outcome = 'denied' ORDER BY a.id",
    )
    assert denied == [(None, "api_key:create", "user_support", None), (ACME, "api_key:create", "user_support", None)]
    assert status(harness, "DELETE", f"{PERSONAL}/{item['id']}", support) == 204  # revoking takes access away


# -- Who sees and revokes ------------------------------------------------------------------------------------------------


def test_a_member_sees_and_revokes_their_own_and_an_administrator_all(harness: Harness) -> None:
    alice, bob = world(harness)
    _, hers = make(harness, alice, READ, path=IN_ACME, name="alice's")
    harness.clock.advance(seconds=1)  # newest first
    his_key, his = make(harness, bob, READ, path=IN_ACME, name="bob's")

    admin = listed(harness, alice, IN_ACME)
    assert [(i["name"], i["mine"]) for i in admin["items"]] == [("bob's", False), ("alice's", True)]
    assert admin["can"] == {"create": True, "manage_all": True}
    assert his_key not in json.dumps(admin)
    member = listed(harness, bob, IN_ACME)
    assert [(i["name"], i["mine"]) for i in member["items"]] == [("bob's", True)]
    assert member["can"] == {"create": True, "manage_all": False}

    assert status(harness, "DELETE", f"{IN_ACME}/{hers['id']}", bob) == 404
    assert names_of(harness, alice, IN_ACME) == ["bob's", "alice's"]
    assert status(harness, "DELETE", f"{IN_ACME}/{his['id']}", alice) == 204
    assert status(harness, "GET", ACME_PROJECTS, bearer(his_key)) == 401


def test_nobody_reaches_the_keys_of_another_context(harness: Harness) -> None:
    alice, bob = world(harness)
    _, personal = make(harness, alice, READ, name="alice personal")
    _, shared = make(harness, alice, READ, path=IN_ACME, name="alice acme")
    in_other = f"/api/v1/orgs/{OTHER}/api-keys"

    assert names_of(harness, bob) == []
    assert names_of(harness, alice, in_other) == []
    for method, path, headers in (
        ("DELETE", f"{PERSONAL}/{personal['id']}", bob),
        ("DELETE", f"{PERSONAL}/{shared['id']}", alice),  # an organization's key is not a personal one
        ("DELETE", f"{IN_ACME}/{personal['id']}", alice),  # nor the other way
        ("DELETE", f"{in_other}/{shared['id']}", alice),
    ):
        assert status(harness, method, path, headers) == 404, path
    stranger = harness.login("user_stranger")
    assert status(harness, "GET", IN_ACME, stranger) == 404
    body = {"name": "x", "scopes": [READ], "expires_in_days": 1}
    assert status(harness, "POST", IN_ACME, stranger, json=body) == 404
    assert names_of(harness, alice) == ["alice personal"]
    assert names_of(harness, alice, IN_ACME) == ["alice acme"]


def test_the_list_pages_newest_first(harness: Harness) -> None:
    alice, _ = world(harness)
    for name in ("first", "second", "third"):
        make(harness, alice, READ, name=name)
        harness.clock.advance(seconds=1)
    first = listed(harness, alice, f"{PERSONAL}?limit=2")
    assert [i["name"] for i in first["items"]] == ["third", "second"]
    rest = harness.client.get(PERSONAL, params={"limit": 2, "cursor": first["next_cursor"]}, headers=alice).json()
    assert ([i["name"] for i in rest["items"]], rest["next_cursor"]) == (["first"], None)


# -- Audit and notice ----------------------------------------------------------------------------------------------------


def test_making_and_revoking_are_audited_in_both_contexts(harness: Harness) -> None:
    alice, bob = world(harness)
    for path, headers in ((PERSONAL, alice), (IN_ACME, bob)):
        _, item = make(harness, headers, READ, path=path)
        assert status(harness, "DELETE", f"{path}/{item['id']}", headers) == 204
    rows = superuser_query(
        harness.database_url,
        "SELECT u.clerk_user_id, o.clerk_org_id, a.action, a.target_type, a.target_id IS NOT NULL, a.outcome "
        "FROM app.audit_log a JOIN app.users u ON u.id = a.actor_user_id "
        "LEFT JOIN app.organizations o ON o.id = a.org_id WHERE a.target_type = 'api_key' ORDER BY a.id",
    )
    assert rows == [
        ("user_alice", None, "api_key:create", "api_key", True, "succeeded"),
        ("user_alice", None, "api_key:delete", "api_key", True, "succeeded"),
        ("user_bob", ACME, "api_key:create", "api_key", True, "succeeded"),
        ("user_bob", ACME, "api_key:delete", "api_key", True, "succeeded"),
    ]


class Told:
    def __init__(self) -> None:
        self.notices: list[Notice] = []

    def notify(self, notice: Notice) -> None:
        self.notices.append(notice)


def test_the_user_is_told_that_a_key_was_made_in_their_name(harness: Harness) -> None:
    told = Told()
    harness.container.kernel.notifier.connect(told)
    alice, _ = world(harness)
    _, item = make(harness, alice, READ, name="deploy")
    _, shared = make(harness, alice, READ, path=IN_ACME, name="acme deploy")

    [personal, organization] = told.notices
    [(user_id,)] = superuser_query(harness.database_url, "SELECT id FROM app.users WHERE clerk_user_id = 'user_alice'")
    assert (personal.user_id, personal.org_id, personal.kind) == (user_id, None, "api_keys.created")
    assert organization.org_id is not None
    assert organization.body == personal.body  # neither names its key: an event carries no free text
    assert "can act for you until" in personal.body
    assert personal.link == "/api-keys"
    assert {personal.key, organization.key} == {f"api_keys.created:{item['id']}", f"api_keys.created:{shared['id']}"}


def test_the_outbox_holds_nothing_its_user_typed(harness: Harness) -> None:
    # An event carries internal IDs and small facts (docs/architecture.md, "Payloads"): a key's name is free text,
    # which may name a person, and a processed event stays for days, a dead one until somebody deletes it.
    alice, _ = world(harness)
    make(harness, alice, READ, name="Dana's laptop")
    [(payload,)] = superuser_query(harness.database_url, "SELECT payload::text FROM app.outbox")
    assert "laptop" not in payload


def test_a_key_that_was_not_made_tells_nobody(harness: Harness) -> None:
    told = Told()
    harness.container.kernel.notifier.connect(told)
    alice, _ = world(harness)
    body = {"name": "x", "scopes": ["nothing:real"], "expires_in_days": 1}
    assert status(harness, "POST", PERSONAL, alice, json=body) == 400
    harness.container.kernel.outbox.drain()
    assert told.notices == []
    assert superuser_query(harness.database_url, "SELECT count(*) FROM app.outbox") == [(0,)]


def test_an_id_that_is_not_a_keys_is_not_found(harness: Harness) -> None:
    alice, _ = world(harness)
    for base in (PERSONAL, IN_ACME):
        assert status(harness, "DELETE", f"{base}/{uuid.uuid4()}", alice) == 404
