"""A deleted user's remaining token is refused (AUTH-07, decided by the owner on 2026-12-16).

Clerk reports ``user.deleted``. Processing it removes the user's memberships, as before, and marks the user
(``app.users.deleted_at``). A token issued before the deletion verifies offline until it expires (a session token for
about a minute, an MCP access token for up to a day), so the mark is what refuses it: its context gets 401 wherever it
is resolved, on every route and on every agent tool call that gets that far, so it reads and writes no application
data, and opens no Checkout Session and no Stripe customer (the billing effect the owner approved). What is answered
before a context is resolved is answered as for any token: the rate limits, which count requests by Clerk user ID, an
agent's call refused for a reason of its own, and the MCP methods that resolve no context. No membership event and no
membership read gives the user a row or a membership again. The mark erases nothing (DEC-004).

Evidence: mocked (tokens, the membership directory, Stripe), local (PostgreSQL).
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse, urlunparse

import httpx
import psycopg
import pytest

from app.kernel.errors import AuthenticationError
from app.kernel.infrastructure import migrations
from app.kernel.infrastructure.observability import JsonFormatter
from app.kernel.tenancy import Role, VerifiedIdentity
from app.modules.identity.adapters.clerk import ClerkWebhookVerifier
from app.modules.identity.adapters.repository import PgIdentityRepository
from app.modules.identity.domain import ExternalMembership, UserRecord
from tests.conftest import Harness, superuser_query
from tests.integration.test_billing import start_checkout
from tests.integration.test_membership_reconcile import migrate_before
from tests.integration.test_platform import SVIX_SECRET, clerk_send
from tests.integration.test_rls import as_role, as_role_rolled_back
from tests.mcp_client import ORGS_SCOPE, AgentTokenTable, call_tool, structured

pytestmark = pytest.mark.db

ACME = "org_acme"
MIGRATION = "20261216000100"  # the mark's migration: the ones before it are the schema the previous release runs on
Make = Callable[..., Harness]


def world(make_harness: Make, settings: dict[str, Any] | None = None, **overrides: Any) -> Harness:
    return make_harness(settings or {}, identity_webhook_verifier=ClerkWebhookVerifier(SVIX_SECRET), **overrides)


def delete(h: Harness, user: str, msg_id: str | None = None) -> str:
    """Clerk's ``user.deleted`` for ``user``; the status the webhook answers."""
    response = clerk_send(h, "user.deleted", {"id": user, "deleted": True}, msg_id=msg_id)
    assert response.status_code == 200, response.text
    return str(response.json()["status"])


def membership_event(h: Harness, user: str, event: str = "organizationMembership.created") -> str:
    data = {"organization": {"id": ACME}, "public_user_data": {"user_id": user}}
    response = clerk_send(h, event, data)
    assert response.status_code == 200, response.text
    return str(response.json()["status"])


def marks(h: Harness) -> dict[str, Any]:
    """Each user's deletion mark, by Clerk user ID (None: not deleted)."""
    return dict(superuser_query(h.database_url, "SELECT clerk_user_id, deleted_at FROM app.users"))


def memberships_of(h: Harness, user: str) -> int:
    rows = superuser_query(
        h.database_url,
        "SELECT count(*) FROM app.organization_memberships m JOIN app.users u ON u.id = m.user_id "
        "WHERE u.clerk_user_id = %s",
        (user,),
    )
    return int(rows[0][0])


def refused(response: httpx.Response) -> None:
    """401 with the problem of a missing or invalid token, which says nothing about why (AUTH-03)."""
    assert response.status_code == 401, response.text
    assert response.json()["code"] == "UNAUTHENTICATED"


# -- The block ------------------------------------------------------------------------------------------------------


def test_a_deleted_users_remaining_session_token_is_refused_everywhere(make_harness: Make) -> None:
    """Before the deletion the token reads, writes and reaches the organization; after it, the same token gets 401 for
    each, and the checkout neither makes a Stripe customer nor opens a Checkout Session. What the user made is kept:
    the mark erases nothing."""
    h = world(make_harness)
    alice = h.login("user_alice")
    h.directory.set("user_alice", [ExternalMembership(ACME, Role.ADMIN)])
    assert h.client.get("/api/v1/me", headers=alice).status_code == 200
    assert h.client.post("/api/v1/projects", json={"name": "kept"}, headers=alice).status_code == 201
    assert h.client.get(f"/api/v1/orgs/{ACME}/projects", headers=alice).status_code == 200

    assert delete(h, "user_alice") == "processed"

    after = [
        h.client.get("/api/v1/me", headers=alice),
        h.client.post("/api/v1/projects", json={"name": "after"}, headers=alice),
        h.client.get(f"/api/v1/orgs/{ACME}/projects", headers=alice),
        start_checkout(h, alice),
        h.client.get("/api/v1/me", headers=h.login("user_alice")),  # any token that names the user
    ]
    for response in after:
        refused(response)
        assert response.headers["www-authenticate"] == "Bearer"
    assert (h.billing.customer_requests, h.billing.checkout_requests, h.billing.calls) == ([], [], [])
    assert superuser_query(h.database_url, "SELECT name FROM app.projects") == [("kept",)]


def test_the_resolver_refuses_both_contexts_of_a_deleted_user(harness: Harness) -> None:
    """Every route and every agent tool resolves its context here (build_auth, build_agent_auth)."""
    h = harness
    resolver = h.container.identity.resolver
    h.directory.set("user_alice", [ExternalMembership(ACME, Role.ADMIN)])
    assert resolver.organization(VerifiedIdentity("user_alice"), ACME).role is Role.ADMIN
    tx = h.container.kernel.transactions(PgIdentityRepository)
    with tx.as_system() as t:
        user = t.repo.find_user("user_alice")
        assert user is not None
        t.repo.mark_user_deleted(user.user_id, h.clock.now())
    with pytest.raises(AuthenticationError):
        resolver.personal(VerifiedIdentity("user_alice"))
    with pytest.raises(AuthenticationError):
        resolver.organization(VerifiedIdentity("user_alice"), ACME)


class Lines(logging.Handler):
    """The log lines a logger writes, formatted as the API writes them, while the request runs (its ID included)."""

    def __init__(self) -> None:
        super().__init__()
        self.setFormatter(JsonFormatter())
        self.lines: list[dict[str, Any]] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(json.loads(self.format(record)))


def test_the_refusal_is_logged_with_its_cause_and_names_no_user(make_harness: Make) -> None:
    """The response says nothing (AUTH-03), so the operator's log does. The request is refused before it has a user,
    so the line names none: neither the API's user ID nor Clerk's."""
    h = world(make_harness)
    alice = h.login("user_alice")
    assert h.client.get("/api/v1/me", headers=alice).status_code == 200
    assert delete(h, "user_alice") == "processed"
    lines = Lines()
    service_log = logging.getLogger("app.modules.identity.service")
    service_log.addHandler(lines)
    try:
        refused(h.client.get("/api/v1/me", headers=alice))
    finally:
        service_log.removeHandler(lines)
    [line] = [line for line in lines.lines if line["msg"] == "identity_refused"]
    assert (line["level"], line["cause"]) == ("WARNING", "user_deleted")
    assert set(line) <= {"ts", "level", "logger", "msg", "request_id", "cause"}
    assert "user_alice" not in json.dumps(line)


def test_an_agents_access_token_of_a_deleted_user_is_refused(make_harness: Make) -> None:
    """With MCP enabled (DEC-016). An access token lives up to a day, so the mark is what ends it sooner: each tool call
    resolves the user's context, the user's own or an organization's, and gets 401."""
    agents = AgentTokenTable()
    h = world(make_harness, {"mcp_enabled": True}, agent_verifier=agents)
    h.directory.set("user_alice", [ExternalMembership(ACME, Role.ADMIN)])
    token = agents.issue("user_alice", scopes=("project:read", ORGS_SCOPE), orgs=(ACME,))
    assert structured(call_tool(h.client, token, "list_projects"))["items"] == []
    assert structured(call_tool(h.client, token, "list_projects", {"org_id": ACME}))["items"] == []

    assert delete(h, "user_alice") == "processed"

    for response in (
        call_tool(h.client, token, "list_projects"),
        call_tool(h.client, token, "list_projects", {"org_id": ACME}),
        call_tool(h.client, token, "list_organizations"),
    ):
        refused(response)
        # The MCP route's challenge, which points the client to the metadata (RFC 9728).
        assert response.headers["www-authenticate"].startswith('Bearer resource_metadata="')


def test_an_agents_call_refused_before_its_context_is_resolved_is_answered_as_for_any_token(
    make_harness: Make,
) -> None:
    """The mark is read where a context is resolved. A tool call refused before that for a reason of its own (an
    organization the token was not granted, a scope it lacks, a tool that does not exist) gets what a live user's token
    gets for the same call, so the answer holds no user data and does not tell the deletion apart."""
    agents = AgentTokenTable()
    h = world(make_harness, {"mcp_enabled": True}, agent_verifier=agents)
    tokens = {
        user: agents.issue(user, scopes=("project:read", ORGS_SCOPE), orgs=(ACME,))
        for user in ("user_alice", "user_bob")
    }
    for token in tokens.values():
        assert structured(call_tool(h.client, token, "list_projects"))["items"] == []
    assert delete(h, "user_alice") == "processed"
    refused(call_tool(h.client, tokens["user_alice"], "list_projects"))  # the control: a call that resolves a context

    def answers(user: str) -> list[tuple[int, dict[str, Any], str | None]]:
        calls = [
            call_tool(h.client, tokens[user], "list_projects", {"org_id": "org_other"}),  # not granted: none (TEN-05)
            call_tool(h.client, agents.issue(user, scopes=(), orgs=(ACME,)), "list_projects"),  # a scope it lacks
            call_tool(h.client, tokens[user], "no_such_tool"),
        ]
        bodies = [{key: value for key, value in r.json().items() if key != "request_id"} for r in calls]
        return [(r.status_code, body, r.headers.get("www-authenticate")) for r, body in zip(calls, bodies, strict=True)]

    deleted = answers("user_alice")
    assert [status for status, _, _ in deleted] == [200, 403, 400]
    assert "NOT_FOUND" in json.dumps(deleted[0][1])
    assert deleted == answers("user_bob")


# -- Nothing gives a deleted user a row or a membership again ---------------------------------------------------------


def test_a_late_membership_event_gives_a_deleted_user_nothing(make_harness: Make) -> None:
    """Clerk may deliver a membership event after the deletion, while its directory still lists the membership: the
    event is ignored without a read, and nothing comes back."""
    h = world(make_harness)
    alice = h.login("user_alice")
    h.directory.set("user_alice", [ExternalMembership(ACME, Role.ADMIN)])
    assert h.client.get(f"/api/v1/orgs/{ACME}/projects", headers=alice).status_code == 200
    assert delete(h, "user_alice") == "processed"
    assert memberships_of(h, "user_alice") == 0
    reads = h.directory.calls

    assert membership_event(h, "user_alice") == "ignored"
    assert membership_event(h, "user_alice", "organizationMembership.updated") == "ignored"

    assert (memberships_of(h, "user_alice"), h.directory.calls) == (0, reads)
    refused(h.client.get(f"/api/v1/orgs/{ACME}/projects", headers=alice))


def test_a_user_the_app_never_saw_is_marked_so_that_nothing_provisions_them(make_harness: Make) -> None:
    """Deleted before their first request: the mark alone is stored (the Clerk user ID and the time), so a late
    membership event and a remaining token find a deleted user instead of making one. The user left nothing to end,
    so the deletion records no event. An ID that is no Clerk user ID is stored nowhere."""
    h = world(make_harness)
    deleted_at = h.clock.now()
    assert delete(h, "user_never", msg_id="msg_never") == "processed"
    assert delete(h, "org_notauser") == "processed"
    assert marks(h) == {"user_never": deleted_at}
    assert superuser_query(h.database_url, "SELECT count(*) FROM app.outbox") == [(0,)]

    assert membership_event(h, "user_never") == "ignored"
    refused(h.client.get("/api/v1/me", headers=h.login("user_never")))
    h.clock.advance(hours=1)
    assert delete(h, "user_never", msg_id="msg_never_again") == "processed"  # another event for the same deletion

    assert (marks(h), memberships_of(h, "user_never"), h.directory.calls) == ({"user_never": deleted_at}, 0, 0)
    assert h.billing.calls == []


def test_a_deletion_that_races_the_users_first_request_marks_the_row_that_request_made(
    make_harness: Make, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The webhook finds no row for the user, and the user's first request makes one, and stores a membership, before
    the webhook writes its mark-only row. That insert then does nothing, and the webhook reads the row again and handles
    the user as one it knew: marked, the membership removed, the event recorded (billing ends what the user left), and
    the token refused. Were the row not read again, the user would stay unmarked and keep the membership, while the
    event is stored as processed and never retried."""
    h = world(make_harness)
    write_mark_only_row = PgIdentityRepository.insert_deleted_user
    raced: list[int] = []

    def first_request_meanwhile(repo: PgIdentityRepository, external_user_id: str, at: datetime) -> bool:
        # The first request's own writes, each committed by the role that makes it: the user's row (the resolver, as
        # the request), then the membership its organization's read stores (the worker). Then the webhook goes on.
        with as_role(h.database_url, "app_api", clerk_user_id=external_user_id) as conn:
            PgIdentityRepository(conn).insert_user(external_user_id)
        with as_role(h.database_url, "app_worker") as conn:
            racer = PgIdentityRepository(conn)
            user = racer.find_user(external_user_id)
            assert user is not None
            read_at = at - timedelta(seconds=1)
            assert racer.replace_user_memberships(user.user_id, [ExternalMembership(ACME, Role.ADMIN)], read_at)
        raced.append(memberships_of(h, external_user_id))
        return write_mark_only_row(repo, external_user_id, at)

    monkeypatch.setattr(PgIdentityRepository, "insert_deleted_user", first_request_meanwhile)
    assert delete(h, "user_racer") == "processed"
    monkeypatch.undo()

    assert raced == [1]  # the race happened, once, and the request's membership was stored
    assert (marks(h), memberships_of(h, "user_racer")) == ({"user_racer": h.clock.now()}, 0)
    assert superuser_query(h.database_url, "SELECT event_type FROM app.outbox") == [("identity.user_deleted",)]
    refused(h.client.get("/api/v1/me", headers=h.login("user_racer")))


def test_a_repeated_deletion_keeps_the_first_mark(make_harness: Make) -> None:
    """Clerk may deliver the event again (the same message), or another event for the same deletion: the first time
    stays, the memberships stay removed, and the token stays refused."""
    h = world(make_harness)
    alice = h.login("user_alice")
    h.directory.set("user_alice", [ExternalMembership(ACME, Role.ADMIN)])
    assert h.client.get(f"/api/v1/orgs/{ACME}/projects", headers=alice).status_code == 200
    deleted_at = h.clock.now()
    assert delete(h, "user_alice", msg_id="msg_first") == "processed"

    h.clock.advance(hours=1)
    assert delete(h, "user_alice", msg_id="msg_first") == "processed"  # the same message again
    assert delete(h, "user_alice", msg_id="msg_second") == "processed"  # another message

    assert (marks(h), memberships_of(h, "user_alice")) == ({"user_alice": deleted_at}, 0)
    refused(h.client.get("/api/v1/me", headers=alice))


def test_the_repository_never_provisions_or_restores_a_deleted_user(harness: Harness) -> None:
    """The guards beneath the webhook and the resolver: ensuring a deleted user answers None and changes nothing, a
    membership read is refused (False) and writes nothing, however recent, and a later mark keeps the first. The
    mark-only row of a user never seen is written once: for a user with a row it answers False and writes nothing."""
    h = harness
    tx = h.container.kernel.transactions(PgIdentityRepository)
    start, acme = h.clock.now(), [ExternalMembership(ACME, Role.ADMIN)]
    with tx.as_system() as t:
        user = t.repo.ensure_user("user_alice")
        assert user is not None
        assert t.repo.replace_user_memberships(user, acme, start)
        t.repo.mark_user_deleted(user, start + timedelta(seconds=1))
        t.repo.remove_user_memberships(user, start + timedelta(seconds=1))
    with tx.as_system() as t:
        assert t.repo.ensure_user("user_alice") is None
        assert not t.repo.replace_user_memberships(user, acme, start + timedelta(hours=1))
        t.repo.mark_user_deleted(user, start + timedelta(hours=2))
        assert not t.repo.insert_deleted_user("user_alice", start + timedelta(hours=3))
        assert t.repo.find_user("user_alice") == UserRecord(user, deleted=True)
        assert t.repo.find_user("user_nobody") is None
    with tx.as_system() as t:
        assert t.repo.ensure_user("user_bob") is not None
        assert not t.repo.insert_deleted_user("user_bob", start)  # a user with a row is not marked by it
        assert t.repo.insert_deleted_user("user_gone", start)
        assert not t.repo.insert_deleted_user("user_gone", start + timedelta(hours=1))
    assert marks(h) == {"user_alice": start + timedelta(seconds=1), "user_bob": None, "user_gone": start}
    assert memberships_of(h, "user_alice") == 0


def test_a_user_who_was_not_deleted_is_unaffected(make_harness: Make) -> None:
    h = world(make_harness)
    alice, bob = h.login("user_alice"), h.login("user_bob")
    for user in ("user_alice", "user_bob"):
        h.directory.set(user, [ExternalMembership(ACME, Role.MEMBER)])
    assert h.client.get("/api/v1/me", headers=alice).status_code == 200
    assert h.client.get("/api/v1/me", headers=bob).status_code == 200

    assert delete(h, "user_alice") == "processed"

    assert h.client.get("/api/v1/me", headers=bob).status_code == 200
    assert h.client.post("/api/v1/projects", json={"name": "bob's"}, headers=bob).status_code == 201
    assert h.client.get(f"/api/v1/orgs/{ACME}/projects", headers=bob).status_code == 200
    assert start_checkout(h, bob).status_code == 200
    assert membership_event(h, "user_bob") == "processed"
    assert (len(h.billing.checkout_requests), memberships_of(h, "user_bob")) == (1, 1)
    assert marks(h) == {"user_alice": h.clock.now(), "user_bob": None}


# -- Who may set the mark (DB-06, DB-11) ------------------------------------------------------------------------------


def test_only_the_worker_sets_the_mark_and_a_request_can_neither_set_nor_clear_it(db: str) -> None:
    """The worker processes user.deleted, and may write the mark, a deleted user's tombstone included. A request
    (app_api) creates its own user row only unmarked, and holds no UPDATE or DELETE on app.users, so it can neither
    mark a row nor clear a mark. Row-level security stays forced on the table."""
    [(alice,)] = superuser_query(db, "INSERT INTO app.users (clerk_user_id) VALUES ('user_alice') RETURNING id::text")
    own_row = {"clerk_user_id": "user_alice", "user_id": alice}
    with as_role_rolled_back(db, "app_api", clerk_user_id="user_new") as conn:  # the control
        assert conn.execute("INSERT INTO app.users (clerk_user_id) VALUES ('user_new')").rowcount == 1
    refusals = [
        ({"clerk_user_id": "user_new"}, "INSERT INTO app.users (clerk_user_id, deleted_at) VALUES ('user_new', now())"),
        (own_row, "UPDATE app.users SET deleted_at = now() WHERE id = app.ctx_user_id()"),
        (own_row, "UPDATE app.users SET deleted_at = NULL WHERE id = app.ctx_user_id()"),
        (own_row, "DELETE FROM app.users WHERE id = app.ctx_user_id()"),
    ]
    for context, sql in refusals:
        with pytest.raises(psycopg.errors.InsufficientPrivilege), as_role(db, "app_api", **context) as conn:
            conn.execute(sql)
    with as_role_rolled_back(db, "app_worker") as conn:
        assert conn.execute("UPDATE app.users SET deleted_at = now() WHERE id = %s", (alice,)).rowcount == 1
        tombstone = "INSERT INTO app.users (clerk_user_id, deleted_at) VALUES ('user_gone', now())"
        assert conn.execute(tombstone).rowcount == 1
    assert superuser_query(
        db, "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE oid = 'app.users'::regclass"
    ) == [(True, True)]


# -- The migration (MIG-02: expand) -----------------------------------------------------------------------------------


def the_migration() -> Path:
    [path] = migrations.repository_file("supabase", "migrations").glob(f"{MIGRATION}_*.sql")
    return path


def test_the_migration_only_adds() -> None:
    """MIG-02 calls drops, renames, type changes, data rewrites and privileges taken away destructive. The migration
    makes none of them: it adds a column, a column privilege and a condition on the request role's insert policy."""
    statements = "\n".join(line.split("--", 1)[0] for line in the_migration().read_text().splitlines()).upper()
    assert "ADD COLUMN DELETED_AT TIMESTAMPTZ" in statements
    found = re.findall(r"\b(?:DROP|REVOKE|RENAME|TYPE|TRUNCATE|DELETE|UPDATE\s+APP\.|ALTER\s+COLUMN)\b", statements)
    assert found == []


@pytest.fixture
def scratch(db: str) -> Iterator[str]:
    """An empty database of its own: the test applies the migrations itself."""
    name = f"app_scratch_{uuid.uuid4().hex[:10]}"
    superuser_query(db, f'CREATE DATABASE "{name}"')
    yield urlunparse(urlparse(db)._replace(path=f"/{name}"))
    superuser_query(
        db,
        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid()",
        (name,),
    )
    superuser_query(db, f'DROP DATABASE IF EXISTS "{name}"')


def test_the_previous_release_keeps_working_once_the_mark_is_added(scratch: str, tmp_path: Path) -> None:
    """Expand-only, so the migration is applied while the previous release still runs, before the deploy. Its writes of
    a user, as it sends them (identity/adapters/repository.py before the mark), still succeed as the roles that send
    them, and the users it makes are not marked."""
    migrate_before(scratch, MIGRATION, tmp_path)
    [(alice,)] = superuser_query(scratch, "INSERT INTO app.users (clerk_user_id) VALUES ('user_alice') RETURNING id")
    migrations.migrate(scratch)  # the mark's migration, and any after it

    with as_role(scratch, "app_api", clerk_user_id="user_bob") as conn:  # a request: a user's first, then its own row
        assert conn.execute("SELECT id FROM app.users WHERE clerk_user_id = %s", ("user_bob",)).rowcount == 0
        insert = "INSERT INTO app.users (clerk_user_id) VALUES (%s) ON CONFLICT (clerk_user_id) DO NOTHING"
        assert conn.execute(insert, ("user_bob",)).rowcount == 1
    with as_role(scratch, "app_api", clerk_user_id="user_alice", user_id=str(alice)) as conn:
        verified = "SELECT memberships_verified_at FROM app.users WHERE id = app.ctx_user_id()"
        assert conn.execute(verified).rowcount == 1
    with as_role(scratch, "app_worker") as conn:  # webhooks, membership reads, a user's deletion, the reconcile job
        assert conn.execute(insert, ("user_carol",)).rowcount == 1
        locked = "SELECT memberships_verified_at FROM app.users WHERE id = %s FOR NO KEY UPDATE"
        assert conn.execute(locked, (alice,)).rowcount == 1
        writes = [
            "UPDATE app.users SET memberships_verified_at = now(), has_memberships = EXISTS "
            "(SELECT 1 FROM app.organization_memberships m WHERE m.user_id = app.users.id) WHERE id = %s",
            "UPDATE app.users SET memberships_verified_at = GREATEST(memberships_verified_at, now()), "
            "has_memberships = false WHERE id = %s",
            "UPDATE app.users SET memberships_checked_at = now() WHERE id = %s",
        ]
        for write in writes:
            assert conn.execute(write, (alice,)).rowcount == 1
    users = superuser_query(scratch, "SELECT clerk_user_id, deleted_at FROM app.users ORDER BY 1")
    assert users == [("user_alice", None), ("user_bob", None), ("user_carol", None)]
