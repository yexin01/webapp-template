"""Keys of the app's API (KEY-01 to KEY-08, T-38 to T-41), through the routes.

Keys are made through the management routes with a session, as a person makes them; no key is written here as a
literal. Evidence: mocked (tokens, the membership directory, the identity events), local (PostgreSQL).
"""

# No ``from __future__ import annotations``: FastAPI must evaluate the probe routes' dependency annotations.

import asyncio
import logging
import threading
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Annotated, Any

import anyio
import httpx
import psycopg
import pytest
from fastapi import APIRouter, Depends

from app.bootstrap import API_KEY_PREFIX
from app.kernel.authorization import ADMIN_ONLY, Permission, authorize
from app.kernel.http.auth import requires
from app.kernel.infrastructure.db import WORKER_ROLE
from app.kernel.infrastructure.observability import JsonFormatter
from app.kernel.notices import Notice
from app.kernel.ports import AuditEntry
from app.kernel.tenancy import ContextKind, Role, TenantContext, VerifiedIdentity
from app.modules.api_keys import domain as keys_domain
from app.modules.api_keys.adapters import PgApiKeyRepository
from app.modules.identity.adapters.clerk import ClerkWebhookVerifier
from app.modules.identity.adapters.repository import PgIdentityRepository
from app.modules.identity.domain import ExternalMembership
from app.modules.projects.adapters import PgProjectRepository
from app.modules.projects.domain import PROJECT_READ
from tests.conftest import Harness, superuser_query
from tests.integration.test_platform import SVIX_SECRET, _api_routes, _requires_auth, clerk_send
from tests.integration.test_query_counts import counting_round_trips
from tests.waiter_places import waiting_for_a_connection
from tests.waiting import wait_until

pytestmark = pytest.mark.db

ACME = "org_acme"
GLOBEX = "org_globex"
PERSONAL = "/api/v1/api-keys"
IN_ACME = f"/api/v1/orgs/{ACME}/api-keys"
PROJECTS = "/api/v1/projects"
ACME_PROJECTS = f"/api/v1/orgs/{ACME}/projects"
ON = {"api_keys_enabled": True, "writes_per_user_per_minute": 600}
# The routes that take a key: the two that list projects (KEY-02; tests/architecture/test_api_keys_routes.py).
TAKING = {("GET", "/api/v1/projects"), ("GET", "/api/v1/orgs/{org_id}/projects")}
PROBES = "/api/v1/key-probes"
# A read only an organization's admins hold, for the probe routes.
PROBE_READ = Permission("probe:read", personal=True, org_roles=ADMIN_ONLY)
Make = Callable[..., Harness]


@pytest.fixture
def harness(make_harness: Make) -> Harness:
    return make_harness(ON)


def world(harness: Harness) -> tuple[dict[str, str], dict[str, str]]:
    """Alice administers Acme and Globex, Bob is a member of Acme."""
    harness.directory.set("user_alice", [ExternalMembership(ACME, Role.ADMIN), ExternalMembership(GLOBEX, Role.ADMIN)])
    harness.directory.set("user_bob", [ExternalMembership(ACME, Role.MEMBER)])
    return harness.login("user_alice"), harness.login("user_bob")


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def make_key(
    harness: Harness,
    session: dict[str, str],
    path: str = PERSONAL,
    *,
    name: str = "ci",
    permissions: tuple[str, ...] = ("project:read",),
    **more: Any,
) -> dict[str, Any]:
    body = {"name": name, "permissions": list(permissions), **more}
    response = harness.client.post(path, json=body, headers=session)
    assert response.status_code == 201, response.text
    return response.json()


def make_project(harness: Harness, session: dict[str, str], name: str, path: str = PROJECTS) -> None:
    response = harness.client.post(path, json={"name": name}, headers=session)
    assert response.status_code == 201, response.text


def get(harness: Harness, path: str, token: str) -> Any:
    return harness.client.get(path, headers=bearer(token))


def refusal(response: Any) -> tuple[int, dict[str, Any], dict[str, str]]:
    """A refusal as a client sees it, without what differs at every request."""
    body = {key: value for key, value in response.json().items() if key != "request_id"}
    headers = {
        key: value for key, value in response.headers.items() if key not in ("x-request-id", "content-length", "date")
    }
    return response.status_code, body, headers


def unknown_token_refusal(harness: Harness) -> tuple[int, dict[str, Any], dict[str, str]]:
    refused = refusal(get(harness, PROJECTS, "not-a-token"))
    assert refused[0] == 401
    return refused


def no_lookup(monkeypatch: pytest.MonkeyPatch) -> list[bytes]:
    """Record every lookup of a key, and fail it: for a request that must be refused without one."""
    lookups: list[bytes] = []

    def lookup(_self: PgApiKeyRepository, key_hash: bytes) -> None:
        lookups.append(key_hash)
        raise AssertionError("a key was looked up")

    monkeypatch.setattr(PgApiKeyRepository, "find_by_hash", lookup)
    return lookups


def audit(harness: Harness) -> list[tuple[str, str, str | None]]:
    return superuser_query(
        harness.database_url,
        "SELECT action, outcome, target_id FROM app.audit_log WHERE action LIKE 'api_key:%%' ORDER BY id",
    )


def listed(harness: Harness, session: dict[str, str], path: str = PERSONAL) -> list[dict[str, Any]]:
    response = harness.client.get(path, headers=session)
    assert response.status_code == 200, response.text
    return response.json()["items"]


def mount_probes(harness: Harness) -> None:
    """Routes that take a key and then try what a key must never do, or ask for more than a key may hold."""
    auth = harness.container.identity.auth
    kernel = harness.container.kernel
    projects = kernel.transactions(PgProjectRepository)
    router = APIRouter(
        prefix="/key-probes",
        dependencies=[Depends(auth.authenticate), Depends(kernel.request_transaction, scope="function")],
    )

    @router.get("/writes-as-tenant", dependencies=[requires(PROJECT_READ, accepts_api_key=True)])
    def writes_as_tenant(ctx: Annotated[TenantContext, Depends(auth.personal)]) -> dict[str, str]:
        authorize(ctx, PROJECT_READ)
        with projects.as_tenant(ctx) as t:
            t.repo.create(ctx, "written by a probe")
        return {"written": "as the caller"}

    @router.get("/writes-as-system", dependencies=[requires(PROJECT_READ, accepts_api_key=True)])
    def writes_as_system(ctx: Annotated[TenantContext, Depends(auth.personal)]) -> dict[str, str]:
        authorize(ctx, PROJECT_READ)
        with projects.as_system() as t:
            t.audit(AuditEntry(ctx.user_id, None, "probe:write", "probe", None, "succeeded", None))
        return {"written": "as the worker"}

    @router.get("/orgs/{org_id}/admins-only", dependencies=[requires(PROBE_READ, accepts_api_key=True)])
    def admins_only(ctx: Annotated[TenantContext, Depends(auth.organization)]) -> dict[str, str]:
        authorize(ctx, PROBE_READ)
        return {"data": "for admins"}

    @router.post("/posts", dependencies=[requires(PROJECT_READ, accepts_api_key=True)])
    def posts(ctx: Annotated[TenantContext, Depends(auth.personal)]) -> dict[str, str]:
        authorize(ctx, PROJECT_READ)
        return {"posted": "with a session"}

    harness.client.app.include_router(router, prefix="/api/v1")  # type: ignore[attr-defined]
    harness.container.api_keys.service.offer(
        [PROBE_READ]
    )  # as startup offers the permission of a route that takes keys


def writes_of_probes(harness: Harness) -> tuple[int, int]:
    [(projects,)] = superuser_query(
        harness.database_url, "SELECT count(*) FROM app.projects WHERE name = 'written by a probe'"
    )
    [(entries,)] = superuser_query(
        harness.database_url, "SELECT count(*) FROM app.audit_log WHERE action = 'probe:write'"
    )
    return projects, entries


# ------------------------------------------------------------------------------------------------ signing in with one


def test_a_key_reads_the_projects_of_the_context_it_was_made_in(harness: Harness) -> None:
    alice, bob = world(harness)
    make_project(harness, alice, "mine")
    make_project(harness, alice, "the team's", ACME_PROJECTS)

    mine = get(harness, PROJECTS, make_key(harness, alice)["key"])
    assert mine.status_code == 200, mine.text
    assert [project["name"] for project in mine.json()["items"]] == ["mine"]
    # What the key may not do is not offered to it either.
    assert mine.json()["can"] == {"create": False, "delete": False}

    team = get(harness, ACME_PROJECTS, make_key(harness, bob, IN_ACME)["key"])
    assert team.status_code == 200, team.text
    assert [project["name"] for project in team.json()["items"]] == ["the team's"]


def test_a_key_is_refused_on_every_other_route_without_a_lookup(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    alice, _ = world(harness)
    token = make_key(harness, alice, IN_ACME)["key"]
    unknown = unknown_token_refusal(harness)
    authenticate = harness.container.identity.auth.authenticate
    others = [
        (method, path)
        for method, path, route, inherited in _api_routes(list(harness.client.app.routes))  # type: ignore[attr-defined]
        if (method, path) not in TAKING
        and (
            _requires_auth(route.dependant, authenticate)
            or any(getattr(d, "dependency", None) is authenticate for d in inherited)
        )
    ]
    assert len(others) > 10
    lookups = no_lookup(monkeypatch)
    for method, path in others:
        address = path.replace("{org_id}", ACME)
        while "{" in address:
            start, end = address.index("{"), address.index("}")
            address = address[:start] + str(uuid.uuid4()) + address[end + 1 :]
        response = harness.client.request(method, address, headers=bearer(token))
        assert refusal(response) == unknown, f"{method} {path}"
    assert lookups == []


@pytest.mark.parametrize(
    "mistype",
    [
        lambda token: token[:-1],
        lambda token: token + "0",
        lambda token: token[:-1] + ("0" if token[-1] != "0" else "1"),
        lambda token: token[: len(API_KEY_PREFIX)] + token[len(API_KEY_PREFIX) :][::-1],
        lambda _: API_KEY_PREFIX,
        lambda token: token.upper(),
    ],
    ids=["cut", "longer", "checksum", "reversed", "prefix-alone", "other-case"],
)
def test_a_mistyped_key_is_refused_without_a_lookup(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, mistype: Callable[[str], str]
) -> None:
    alice, _ = world(harness)
    token = make_key(harness, alice)["key"]
    unknown = unknown_token_refusal(harness)
    lookups = no_lookup(monkeypatch)

    assert refusal(get(harness, PROJECTS, mistype(token))) == unknown
    assert lookups == []


def test_every_refusal_reads_like_an_unknown_token(harness: Harness) -> None:
    alice, bob = world(harness)
    unknown = unknown_token_refusal(harness)
    never_made = keys_domain.new_key(API_KEY_PREFIX)
    short_lived = make_key(harness, alice, expires_in_days=1)["key"]
    revoked = make_key(harness, alice)
    assert harness.client.delete(f"{PERSONAL}/{revoked['id']}", headers=alice).status_code == 204
    removed = make_key(harness, bob, IN_ACME)["key"]
    harness.directory.set("user_bob", [])
    harness.clock.advance(days=1)

    for token, path in [
        (never_made, PROJECTS),
        (short_lived, PROJECTS),
        (revoked["key"], PROJECTS),
        (removed, ACME_PROJECTS),
        (make_key(harness, alice)["key"], ACME_PROJECTS),  # another context's path
        (make_key(harness, alice)["key"], "/api/v1/me"),  # a route that takes no key
    ]:
        assert refusal(get(harness, path, token)) == unknown, path


def test_a_key_works_only_on_the_paths_of_its_own_context(harness: Harness) -> None:
    alice, _ = world(harness)
    make_project(harness, alice, "globex's", f"/api/v1/orgs/{GLOBEX}/projects")
    personal = make_key(harness, alice)["key"]
    acme = make_key(harness, alice, IN_ACME)["key"]
    unknown = unknown_token_refusal(harness)

    for token, path in [
        (personal, ACME_PROJECTS),
        (acme, PROJECTS),
        (acme, f"/api/v1/orgs/{GLOBEX}/projects"),  # an organization the owner administers too
        (acme, "/api/v1/orgs/org_elsewhere/projects"),
    ]:
        assert refusal(get(harness, path, token)) == unknown, path
    assert get(harness, PROJECTS, personal).status_code == 200
    assert get(harness, ACME_PROJECTS, acme).status_code == 200


def test_an_expired_key_is_refused(harness: Harness) -> None:
    alice, _ = world(harness)
    token = make_key(harness, alice, expires_in_days=1)["key"]
    harness.clock.advance(hours=23, minutes=59, seconds=59)
    assert get(harness, PROJECTS, token).status_code == 200
    harness.clock.advance(seconds=1)
    assert refusal(get(harness, PROJECTS, token)) == unknown_token_refusal(harness)


def test_a_removed_member_s_key_stops_within_the_bound_of_their_session(harness: Harness) -> None:
    _, bob = world(harness)
    token = make_key(harness, bob, IN_ACME)["key"]
    assert get(harness, ACME_PROJECTS, token).status_code == 200
    harness.directory.set("user_bob", [])
    # Until the membership is read again (at most 300 s, DEC-009), the key works, as Bob's session would.
    assert get(harness, ACME_PROJECTS, token).status_code == 200
    assert harness.client.get(ACME_PROJECTS, headers=bob).status_code == 200
    harness.clock.advance(seconds=301)
    assert refusal(get(harness, ACME_PROJECTS, token)) == unknown_token_refusal(harness)
    assert harness.client.get(ACME_PROJECTS, headers=bob).status_code == 404


def refused_for(caplog: pytest.LogCaptureFixture) -> list[str]:
    """Why each refused key was refused, as the operator reads it: two checks can refuse one key, and this names which."""
    return [record.cause for record in caplog.records if record.getMessage() == "api_key_refused"]  # type: ignore[attr-defined]


def test_a_deleted_user_s_keys_are_refused_at_once_and_then_removed(
    make_harness: Make, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    harness = make_harness(ON, identity_webhook_verifier=ClerkWebhookVerifier(SVIX_SECRET))
    alice, bob = world(harness)
    kept = make_key(harness, alice)["key"]
    gone = [make_key(harness, bob)["key"], make_key(harness, bob, IN_ACME)["key"]]

    # The mark without the event, as it stands between the identity module's commit and the handling of UserDeleted.
    [(bobs_id,)] = superuser_query(harness.database_url, "SELECT id FROM app.users WHERE clerk_user_id = 'user_bob'")
    with harness.container.kernel.transactions(PgIdentityRepository).as_system() as t:
        t.repo.mark_user_deleted(bobs_id, harness.clock.now())
    unknown = unknown_token_refusal(harness)
    assert refusal(get(harness, PROJECTS, gone[0])) == unknown
    assert refusal(get(harness, ACME_PROJECTS, gone[1])) == unknown
    assert refused_for(caplog) == ["owner_gone", "owner_gone"]  # the key's own row says so, before anything is resolved

    assert clerk_send(harness, "user.deleted", {"id": "user_bob", "deleted": True}).status_code == 200
    harness.clock.advance(hours=2)
    harness.container.kernel.outbox.drain()
    assert superuser_query(harness.database_url, "SELECT count(*) FROM app.api_keys") == [(1,)]
    assert get(harness, PROJECTS, kept).status_code == 200


def test_a_deleted_organization_s_keys_are_refused(make_harness: Make, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    harness = make_harness(ON, identity_webhook_verifier=ClerkWebhookVerifier(SVIX_SECRET))
    alice, _ = world(harness)
    acme = make_key(harness, alice, IN_ACME)["key"]
    personal = make_key(harness, alice)["key"]

    assert clerk_send(harness, "organization.deleted", {"id": ACME, "deleted": True}).status_code == 200
    assert refusal(get(harness, ACME_PROJECTS, acme)) == unknown_token_refusal(harness)
    assert refused_for(caplog)[:1] == ["owner_gone"]
    assert get(harness, PROJECTS, personal).status_code == 200


def test_a_key_holds_what_both_it_and_the_role_grant_at_that_moment(harness: Harness) -> None:
    alice, bob = world(harness)
    mount_probes(harness)
    admins = f"{PROBES}/orgs/{ACME}/admins-only"

    refused = harness.client.post(IN_ACME, json={"name": "ci", "permissions": ["probe:read"]}, headers=bob)
    assert refused.status_code == 403
    narrow = make_key(harness, alice, IN_ACME)["key"]
    wide = make_key(harness, alice, IN_ACME, permissions=("probe:read",))["key"]
    bobs = make_key(harness, bob, IN_ACME)["key"]

    assert get(harness, admins, narrow).status_code == 403  # the role grants it, the key does not
    assert get(harness, admins, wide).status_code == 200
    assert get(harness, ACME_PROJECTS, wide).status_code == 403  # the key holds only probe:read

    # A role that grows never widens a key; one that shrinks narrows it.
    harness.directory.set("user_bob", [ExternalMembership(ACME, Role.ADMIN)])
    harness.directory.set("user_alice", [ExternalMembership(ACME, Role.MEMBER)])
    harness.clock.advance(seconds=301)
    assert get(harness, admins, bobs).status_code == 403
    assert get(harness, admins, wide).status_code == 403
    assert get(harness, ACME_PROJECTS, narrow).status_code == 200


def test_a_key_cannot_write_through_a_route_that_takes_it(harness: Harness) -> None:
    alice, _ = world(harness)
    mount_probes(harness)
    token = make_key(harness, alice)["key"]

    assert get(harness, f"{PROBES}/writes-as-tenant", token).status_code == 500
    assert get(harness, f"{PROBES}/writes-as-system", token).status_code == 500
    assert writes_of_probes(harness) == (0, 0)
    # The same routes with a session write: the probes do what they say, and only the key is refused.
    assert harness.client.get(f"{PROBES}/writes-as-tenant", headers=alice).status_code == 200
    assert harness.client.get(f"{PROBES}/writes-as-system", headers=alice).status_code == 200
    assert writes_of_probes(harness) == (1, 1)


@pytest.mark.parametrize(
    "request_of",
    [
        lambda token: {"params": {"access_token": token}},
        lambda token: {"params": {"api_key": token}},
        lambda token: {"cookies": {"__session": token}},
        lambda token: {"headers": {"X-Api-Key": token}},
        lambda token: {"headers": {"Authorization": token}},
        lambda token: {"headers": {"Authorization": f"Token {token}"}},
    ],
    ids=["query", "query-api-key", "cookie", "x-api-key", "no-scheme", "other-scheme"],
)
def test_a_key_comes_only_as_a_bearer_token(harness: Harness, request_of: Callable[[str], dict[str, Any]]) -> None:
    alice, _ = world(harness)
    token = make_key(harness, alice)["key"]
    given = request_of(token)
    harness.client.cookies.update(given.pop("cookies", {}))
    assert refusal(harness.client.get(PROJECTS, **given)) == unknown_token_refusal(harness)


def test_a_token_with_the_prefix_and_a_dot_is_a_session_token(harness: Harness) -> None:
    """A JWT has dots, so it goes to the session verifier whatever it starts with."""
    jwt_like = f"{API_KEY_PREFIX}header.payload.signature"
    harness.verifier.tokens[jwt_like] = "user_alice"
    assert get(harness, "/api/v1/me", jwt_like).status_code == 200


def test_a_sessions_token_is_verified_off_the_event_loop_while_keys_are_on(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verifying a session may wait for the identity provider's signing keys: on the event loop, every request waits."""
    alice, _ = world(harness)
    on_the_loop: list[bool] = []
    verify = harness.verifier.verify

    def recorded(token: str) -> VerifiedIdentity:
        try:
            asyncio.get_running_loop()
            on_the_loop.append(True)
        except RuntimeError:
            on_the_loop.append(False)
        return verify(token)

    monkeypatch.setattr(harness.verifier, "verify", recorded)
    assert harness.client.get("/api/v1/me", headers=alice).status_code == 200
    assert on_the_loop == [False]


def test_a_browser_on_another_origin_gets_nothing_more_for_a_key(harness: Harness) -> None:
    alice, _ = world(harness)
    token = make_key(harness, alice)["key"]
    preflight = harness.client.options(
        PROJECTS,
        headers={
            "Origin": "https://elsewhere.example",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization",
        },
    )
    assert "access-control-allow-origin" not in preflight.headers
    response = harness.client.get(PROJECTS, headers={**bearer(token), "Origin": "https://elsewhere.example"})
    assert "access-control-allow-origin" not in response.headers


# pack:mcp:start
def test_the_mcp_endpoint_never_takes_a_key(make_harness: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    harness = make_harness({**ON, "mcp_enabled": True})
    alice, _ = world(harness)
    token = make_key(harness, alice)["key"]
    lookups = no_lookup(monkeypatch)
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    response = harness.client.post("/api/v1/mcp", json=body, headers=bearer(token))
    assert response.status_code == 401, response.text
    assert lookups == []


# pack:mcp:end
def test_off_no_key_is_taken_and_none_is_made(make_harness: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    on = make_harness(ON)
    made = make_key(on, on.login("user_alice"))
    off = make_harness({"writes_per_user_per_minute": 600})  # API_KEYS_ENABLED is false unless set (KEY-01)
    session = off.login("user_alice")
    lookups = no_lookup(monkeypatch)

    assert refusal(get(off, PROJECTS, made["key"])) == unknown_token_refusal(off)
    assert lookups == []
    answer = off.client.get(PERSONAL, headers=session).json()
    assert answer["enabled"] is False
    assert [key["id"] for key in answer["items"]] == [made["id"]]  # still listed, so it can be revoked
    refused = off.client.post(PERSONAL, json={"name": "ci", "permissions": ["project:read"]}, headers=session)
    assert (refused.status_code, refused.json()["code"]) == (503, "NOT_CONFIGURED")
    assert off.client.delete(f"{PERSONAL}/{made['id']}", headers=session).status_code == 204


# ----------------------------------------------------------------------------------------- the limit, use and audit


def test_each_key_has_a_request_limit_of_its_own(make_harness: Make) -> None:
    harness = make_harness({**ON, "api_keys_requests_per_key_per_minute": 3})
    alice, _ = world(harness)
    first, second = make_key(harness, alice)["key"], make_key(harness, alice)["key"]

    assert [get(harness, PROJECTS, first).status_code for _ in range(3)] == [200, 200, 200]
    limited = get(harness, PROJECTS, first)
    assert (limited.status_code, limited.json()["code"]) == (429, "RATE_LIMITED")
    assert int(limited.headers["retry-after"]) == 60
    assert get(harness, PROJECTS, second).status_code == 200
    assert harness.client.get(PROJECTS, headers=alice).status_code == 200
    harness.clock.advance(seconds=60)
    assert get(harness, PROJECTS, first).status_code == 200


def test_last_used_is_written_at_most_once_a_minute(harness: Harness) -> None:
    alice, _ = world(harness)
    token = make_key(harness, alice)["key"]

    def last_used() -> datetime | None:
        value = listed(harness, alice)[0]["last_used_at"]
        return None if value is None else datetime.fromisoformat(value)

    assert last_used() is None
    first = harness.clock.now()
    assert get(harness, PROJECTS, token).status_code == 200
    assert last_used() == first
    harness.clock.advance(seconds=59)
    assert get(harness, PROJECTS, token).status_code == 200
    assert last_used() == first
    harness.clock.advance(seconds=1)
    assert get(harness, PROJECTS, token).status_code == 200
    assert last_used() == first + timedelta(seconds=60)


def test_a_failure_to_write_last_used_does_not_fail_the_request(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    alice, _ = world(harness)
    token = make_key(harness, alice)["key"]

    def refused(_self: PgApiKeyRepository, *_args: Any) -> None:
        raise psycopg.errors.InsufficientPrivilege("permission denied")

    monkeypatch.setattr(PgApiKeyRepository, "note_use", refused)
    assert get(harness, PROJECTS, token).status_code == 200
    assert listed(harness, alice)[0]["last_used_at"] is None


def test_a_revoked_key_is_refused_and_its_use_audited_once_a_minute(harness: Harness) -> None:
    alice, _ = world(harness)
    made = make_key(harness, alice)
    token = made["key"]
    assert harness.client.delete(f"{PERSONAL}/{made['id']}", headers=alice).status_code == 204
    unknown = unknown_token_refusal(harness)

    def uses() -> list[tuple[str, str, str | None]]:
        return [entry for entry in audit(harness) if entry[0] == "api_key:use_revoked"]

    assert refusal(get(harness, PROJECTS, token)) == unknown
    assert refusal(get(harness, PROJECTS, token)) == unknown
    assert uses() == [("api_key:use_revoked", "denied", made["id"])]
    harness.clock.advance(seconds=60)
    assert refusal(get(harness, PROJECTS, token)) == unknown
    assert len(uses()) == 2
    # Where it would not have been taken anyway, it is not recorded: a route that takes no key, another context.
    harness.clock.advance(seconds=60)
    assert refusal(get(harness, "/api/v1/me", token)) == unknown
    assert refusal(get(harness, ACME_PROJECTS, token)) == unknown
    assert len(uses()) == 2


def test_a_revocation_ends_the_key_from_the_next_request(harness: Harness) -> None:
    """A request already taken finishes; nothing about the key is kept between requests."""
    alice, _ = world(harness)
    made = make_key(harness, alice)
    token = made["key"]
    reached, release = threading.Event(), threading.Event()
    auth = harness.container.identity.auth
    router = APIRouter(dependencies=[Depends(auth.authenticate)])

    @router.get("/key-probes/slow", dependencies=[requires(PROJECT_READ, accepts_api_key=True)])
    def slow(ctx: Annotated[TenantContext, Depends(auth.personal)]) -> dict[str, str]:
        authorize(ctx, PROJECT_READ)
        reached.set()
        release.wait(timeout=30)
        return {"data": "read"}

    harness.client.app.include_router(router, prefix="/api/v1")  # type: ignore[attr-defined]
    answers: list[int] = []
    taken = threading.Thread(target=lambda: answers.append(get(harness, f"{PROBES}/slow", token).status_code))
    try:
        taken.start()
        assert reached.wait(timeout=30)
        assert harness.client.delete(f"{PERSONAL}/{made['id']}", headers=alice).status_code == 204
    finally:
        release.set()
        taken.join(timeout=30)
    assert answers == [200]
    assert refusal(get(harness, PROJECTS, token)) == unknown_token_refusal(harness)


def test_no_key_reaches_a_log_or_an_error(harness: Harness, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    alice, _ = world(harness)
    made = make_key(harness, alice)
    token = made["key"]
    random_part = token[len(API_KEY_PREFIX) :]
    bodies = [
        get(harness, PROJECTS, token).text,
        get(harness, ACME_PROJECTS, token).text,
        get(harness, PROJECTS, token[:-1]).text,
        harness.client.get(PROJECTS, params={"api_key": token}).text,
        harness.client.post(PERSONAL, json={"name": token, "permissions": [token]}, headers=alice).text,
    ]
    harness.client.delete(f"{PERSONAL}/{made['id']}", headers=alice)
    bodies.append(get(harness, PROJECTS, token).text)
    bodies.append(harness.client.get(PERSONAL, headers=alice).text)

    # The application's own lines: the test client (httpx) logs the address it asks for, which is the caller's side.
    lines = [
        JsonFormatter().format(record)
        for record in caplog.records
        if record.name.split(".")[0] not in ("httpx", "httpcore")
    ]
    assert any("api_key_refused" in line for line in lines)
    for text in [*lines, *bodies]:
        assert random_part not in text
        assert keys_domain.key_hash(token).hex() not in text
    assert superuser_query(
        harness.database_url,
        "SELECT count(*) FROM app.audit_log WHERE coalesce(target_id, '') LIKE %s",
        (f"%{random_part[:12]}%",),
    ) == [(0,)]


# ------------------------------------------------------------------------------------------------ a person's own keys


def test_a_key_is_shown_once_and_stored_hashed(harness: Harness) -> None:
    alice, _ = world(harness)
    made = make_key(harness, alice, name="  nightly export  ")
    token = made["key"]
    assert keys_domain.well_formed(token, API_KEY_PREFIX)
    now = harness.clock.now()
    assert made == {
        "id": made["id"],
        "name": "nightly export",
        "hint": token[len(API_KEY_PREFIX) :][:4],
        "permissions": ["project:read"],
        "organization_scoped": False,
        "created_at": made["created_at"],
        "expires_at": made["expires_at"],
        "last_used_at": None,
        "key": token,
    }
    assert datetime.fromisoformat(made["created_at"]) == now
    assert datetime.fromisoformat(made["expires_at"]) == now + timedelta(days=90)

    shown = harness.client.get(PERSONAL, headers=alice)
    assert shown.json()["items"] == [{key: value for key, value in made.items() if key != "key"}]
    assert shown.json()["can"] == {"create": True, "revoke": True}
    assert shown.json()["enabled"] is True
    assert shown.json()["permissions"] == ["project:read"]
    assert token not in shown.text

    [(stored,)] = superuser_query(harness.database_url, "SELECT key_hash FROM app.api_keys")
    assert bytes(stored) == keys_domain.key_hash(token)
    [(row,)] = superuser_query(harness.database_url, "SELECT row_to_json(k)::text FROM app.api_keys k")
    assert token[len(API_KEY_PREFIX) + 4 :] not in row
    assert audit(harness) == [("api_key:create", "succeeded", made["id"])]


def test_each_person_sees_and_revokes_only_their_own_keys(harness: Harness) -> None:
    alice, bob = world(harness)
    alices = make_key(harness, alice, IN_ACME, name="alice's")
    bobs = make_key(harness, bob, IN_ACME, name="bob's")
    make_key(harness, alice, name="alice's own")

    assert [key["name"] for key in listed(harness, alice, IN_ACME)] == ["alice's"]
    assert [key["name"] for key in listed(harness, bob, IN_ACME)] == ["bob's"]
    assert [key["name"] for key in listed(harness, alice)] == ["alice's own"]
    assert harness.client.delete(f"{IN_ACME}/{bobs['id']}", headers=alice).status_code == 404
    assert harness.client.delete(f"{PERSONAL}/{alices['id']}", headers=alice).status_code == 404
    assert harness.client.delete(f"{IN_ACME}/{alices['id']}", headers=alice).status_code == 204
    assert harness.client.delete(f"{IN_ACME}/{alices['id']}", headers=alice).status_code == 404  # already revoked
    assert harness.client.get(f"/api/v1/orgs/{GLOBEX}/api-keys", headers=bob).status_code == 404
    assert get(harness, ACME_PROJECTS, bobs["key"]).status_code == 200


def test_a_key_manages_no_keys(harness: Harness) -> None:
    alice, _ = world(harness)
    made = make_key(harness, alice)
    token = made["key"]
    unknown = unknown_token_refusal(harness)
    body = {"name": "more", "permissions": ["project:read"]}
    for response in [
        harness.client.get(PERSONAL, headers=bearer(token)),
        harness.client.post(PERSONAL, json=body, headers=bearer(token)),
        harness.client.delete(f"{PERSONAL}/{made['id']}", headers=bearer(token)),
    ]:
        assert refusal(response) == unknown
    assert [key["id"] for key in listed(harness, alice)] == [made["id"]]


def test_a_session_someone_else_started_makes_no_key(make_harness: Make) -> None:
    harness = make_harness({**ON, "clerk_allow_impersonation": True})
    acting = harness.login("user_alice", actor="user_support")
    refused = harness.client.post(PERSONAL, json={"name": "ci", "permissions": ["project:read"]}, headers=acting)
    assert refused.status_code == 403
    assert audit(harness) == [("api_key:create", "denied", None)]
    answer = harness.client.get(PERSONAL, headers=acting).json()
    assert answer["can"] == {"create": False, "revoke": True}


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({"name": "ci", "permissions": ["project:create"]}, 400),
        ({"name": "ci", "permissions": ["api_key:read"]}, 400),
        ({"name": "ci", "permissions": ["no:read"]}, 400),
        ({"name": "ci", "permissions": []}, 422),
        ({"name": "ci", "permissions": ["project:read"] * 21}, 422),
        ({"name": "ci", "permissions": "project:read"}, 422),
        ({"name": "", "permissions": ["project:read"]}, 422),
        ({"name": "   ", "permissions": ["project:read"]}, 422),  # outer whitespace goes first
        ({"name": "x" * 101, "permissions": ["project:read"]}, 422),
        ({"name": "a\u202eb", "permissions": ["project:read"]}, 400),
        ({"name": "a\nb", "permissions": ["project:read"]}, 400),
        ({"name": "\u2066\u2069", "permissions": ["project:read"]}, 400),
        ({"name": "a\u0000b", "permissions": ["project:read"]}, 422),
        ({"name": "ci", "permissions": ["project:read"], "expires_in_days": 0}, 422),
        ({"name": "ci", "permissions": ["project:read"], "expires_in_days": 366}, 422),
        ({"name": "ci", "permissions": ["project:read"], "key": "mine"}, 422),
    ],
)
def test_a_key_is_made_only_as_asked_in_its_bounds(harness: Harness, body: dict[str, Any], status: int) -> None:
    alice, _ = world(harness)
    response = harness.client.post(PERSONAL, json=body, headers=alice)
    assert response.status_code == status, response.text
    assert superuser_query(harness.database_url, "SELECT count(*) FROM app.api_keys") == [(0,)]


def test_a_key_of_a_year_and_a_list_that_forgets_old_ones(harness: Harness) -> None:
    alice, _ = world(harness)
    year = make_key(harness, alice, name="a year", expires_in_days=365)
    assert datetime.fromisoformat(year["expires_at"]) == harness.clock.now() + timedelta(days=365)
    harness.clock.advance(seconds=1)  # a second apart, so that the list has one order
    make_key(harness, alice, name="a day", expires_in_days=1)
    harness.clock.advance(days=30, seconds=1)
    assert [key["name"] for key in listed(harness, alice)] == ["a day", "a year"]
    harness.clock.advance(days=1)
    assert [key["name"] for key in listed(harness, alice)] == ["a year"]


def test_ten_live_keys_in_each_context(harness: Harness) -> None:
    alice, _ = world(harness)
    made = [make_key(harness, alice, name=f"key {number}") for number in range(10)]
    body = {"name": "one more", "permissions": ["project:read"]}
    eleventh = harness.client.post(PERSONAL, json=body, headers=alice)
    assert (eleventh.status_code, eleventh.json()["code"]) == (409, "CONFLICT")
    for number in range(10):
        make_key(harness, alice, IN_ACME, name=f"team {number}")  # another context has ten of its own
    assert harness.client.post(IN_ACME, json=body, headers=alice).status_code == 409
    assert harness.client.delete(f"{PERSONAL}/{made[0]['id']}", headers=alice).status_code == 204
    make_key(harness, alice, expires_in_days=1)
    assert harness.client.post(PERSONAL, json=body, headers=alice).status_code == 409
    harness.clock.advance(days=1)  # an expired key counts no more
    make_key(harness, alice)


def test_two_creations_at_once_never_make_an_eleventh_key(harness: Harness) -> None:
    alice, _ = world(harness)
    for number in range(9):
        make_key(harness, alice, name=f"key {number}")
    statuses: list[int] = []

    def create() -> None:
        body = {"name": "at once", "permissions": ["project:read"]}
        statuses.append(harness.client.post(PERSONAL, json=body, headers=alice).status_code)

    threads = [threading.Thread(target=create) for _ in range(2)]

    def waiting() -> int:
        [(count,)] = superuser_query(
            harness.database_url,
            "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'",
        )
        return count

    # No key can be added while this holds the table, so both creations are under way at once: the second waits for
    # the first (its owner's lock), and without that both would count nine and add one each.
    with psycopg.connect(harness.database_url) as holder:
        holder.execute("LOCK TABLE app.api_keys IN SHARE MODE")
        for thread in threads:
            thread.start()
        wait_until(lambda: waiting() == 2, "both creations are under way")
    for thread in threads:
        thread.join(timeout=30)
    assert sorted(statuses) == [201, 409]
    assert superuser_query(harness.database_url, "SELECT count(*) FROM app.api_keys") == [(10,)]


@pytest.mark.parametrize("made_up", [True, False], ids=["made-up keys", "one key of a user"])
def test_a_burst_of_keys_leaves_the_worker_places_to_signed_in_users(
    make_harness: Make, monkeypatch: pytest.MonkeyPatch, made_up: bool
) -> None:
    """A key is looked up before anyone is known, so anyone can ask about as many as they like, made-up ones too
    (T-39). More of them at once than there are places to wait for a worker connection must neither be refused for it
    nor take those places from a signed-in user, whose write is counted on such a connection (ARCH-08)."""
    harness = make_harness(
        {**ON, "api_keys_requests_per_key_per_minute": 6000, "database_connect_timeout_seconds": 30}
    )  # the long wait only ends a broken test
    alice, _ = world(harness)
    database = harness.container.kernel.database
    burst = 3 * database.role_waiters_limits[WORKER_ROLE]
    key = make_key(harness, alice)["key"]
    # What Clerk says of the owner is read once and kept for the burst: a first use is a read of the provider, which
    # has slots of its own (KEY-05).
    assert get(harness, PROJECTS, key).status_code == 200
    tokens = [keys_domain.new_key(API_KEY_PREFIX) if made_up else key for _ in range(burst)]

    gates: list[anyio.Semaphore] = []
    semaphore = anyio.Semaphore

    def recorded(initial_value: int) -> anyio.Semaphore:
        gates.append(semaphore(initial_value))
        return gates[-1]

    monkeypatch.setattr(anyio, "Semaphore", recorded)
    pool = database._pool(WORKER_ROLE)
    held = [pool.getconn() for _ in range(pool.max_size)]
    read: list[int] = []
    wrote: list[int] = []

    async def together() -> None:
        transport = httpx.ASGITransport(app=harness.client.app)  # type: ignore[arg-type]
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:

            async def ask_with_a_key(token: str) -> None:
                read.append((await client.get(PROJECTS, headers=bearer(token))).status_code)

            async def write() -> None:
                response = await client.post(PROJECTS, json={"name": "mine"}, headers=alice)
                wrote.append(response.status_code)

            with anyio.fail_after(60):  # only ends a broken test
                async with anyio.create_task_group() as group:
                    for token in tokens:
                        group.start_soon(ask_with_a_key, token)
                    # Each request of the burst is answered, waits for a connection, or waits for its turn.
                    while len(read) + waiting_for_a_connection(database) + _queued(gates) < burst:
                        await anyio.sleep(0.01)
                    before = waiting_for_a_connection(database)
                    group.start_soon(write)
                    while not wrote and waiting_for_a_connection(database) <= before:
                        await anyio.sleep(0.01)
                    while held:
                        pool.putconn(held.pop())

    try:
        anyio.run(together)
    finally:
        while held:
            pool.putconn(held.pop())
    assert wrote == [201], "a signed-in user's write was refused for the keys asked about at the same time"
    assert read == [401 if made_up else 200] * burst


def _queued(gates: list[anyio.Semaphore]) -> int:
    return sum(gate.statistics().tasks_waiting for gate in gates)


def test_no_other_method_takes_a_key_even_where_the_route_declares_it(harness: Harness) -> None:
    alice, _ = world(harness)
    mount_probes(harness)
    token = make_key(harness, alice)["key"]

    assert refusal(harness.client.post(f"{PROBES}/posts", headers=bearer(token))) == unknown_token_refusal(harness)
    assert harness.client.post(f"{PROBES}/posts", headers=alice).status_code == 200  # the route is there


def test_a_revoked_key_leaves_the_list_and_is_revoked_once(harness: Harness) -> None:
    alice, _ = world(harness)
    gone = make_key(harness, alice, name="gone")["id"]
    kept = make_key(harness, alice, name="kept")["id"]

    assert harness.client.delete(f"{PERSONAL}/{gone}", headers=alice).status_code == 204
    assert harness.client.delete(f"{PERSONAL}/{gone}", headers=alice).status_code == 404
    assert [key["id"] for key in harness.client.get(PERSONAL, headers=alice).json()["items"]] == [kept]


def test_a_revoked_key_is_audited_only_where_it_would_have_been_taken(harness: Harness) -> None:
    """KEY-06: used where it could not have been taken, a revoked key tells nothing worth an entry."""
    alice, _ = world(harness)
    mount_probes(harness)
    narrow = make_key(harness, alice, IN_ACME)  # project:read, which the probe does not ask for
    assert harness.client.delete(f"{IN_ACME}/{narrow['id']}", headers=alice).status_code == 204
    used = "SELECT count(*) FROM app.audit_log WHERE action = 'api_key:use_revoked'"

    assert get(harness, f"{PROBES}/orgs/{ACME}/admins-only", narrow["key"]).status_code == 401
    assert superuser_query(harness.database_url, used) == [(0,)]
    harness.clock.advance(seconds=61)  # one look a minute for each key
    assert get(harness, ACME_PROJECTS, narrow["key"]).status_code == 401
    assert superuser_query(harness.database_url, used) == [(1,)]


def test_the_adapter_keeps_to_the_contexts_own_keys_without_row_level_security(harness: Harness) -> None:
    """TEN-03: the adapter's predicates are a second guard. As the administrator no policy applies."""
    alice, bob = world(harness)
    mine = make_key(harness, alice)["id"]
    ours = make_key(harness, alice, IN_ACME)["id"]
    make_key(harness, bob, IN_ACME)
    [(user,)] = superuser_query(harness.database_url, "SELECT id FROM app.users WHERE clerk_user_id = 'user_alice'")
    [(org,)] = superuser_query(
        harness.database_url, "SELECT id FROM app.organizations WHERE clerk_org_id = %s", (ACME,)
    )
    personal = TenantContext(user, "user_alice", ContextKind.PERSONAL)
    team = TenantContext(user, "user_alice", ContextKind.ORGANIZATION, org, ACME, Role.ADMIN)
    now = harness.clock.now()

    with psycopg.connect(harness.database_url) as conn:
        repo = PgApiKeyRepository(conn)
        for ctx, own, other in ((personal, mine, ours), (team, ours, mine)):
            assert [str(key.id) for key in repo.listed(ctx, now, 10)] == [own]
            assert repo.count_live(ctx, now) == 1
            assert not repo.revoke(ctx, uuid.UUID(other), now)
            assert repo.revoke(ctx, uuid.UUID(own), now)
            assert not repo.revoke(ctx, uuid.UUID(own), now)  # ended once: the time of its end is not written again
        conn.rollback()

        # The operator's end of every key of a user writes no key's end twice either.
        assert repo.revoke(personal, uuid.UUID(mine), now)
        assert repo.revoke_all_of_user(user, now) == [(uuid.UUID(ours), org)]
        conn.rollback()


@pytest.mark.parametrize(
    ("path", "keys_path", "most"), [(PROJECTS, PERSONAL, 20), (ACME_PROJECTS, IN_ACME, 24)], ids=["personal", "org"]
)
def test_a_request_with_a_key_makes_a_bounded_number_of_round_trips(
    harness: Harness, path: str, keys_path: str, most: int
) -> None:
    """ARCH-08: what a key's request costs, whatever the number of rows. The guide names these numbers."""
    alice, _ = world(harness)
    token = make_key(harness, alice, keys_path)["key"]
    assert get(harness, path, token).status_code == 200  # reads the owner at the provider, writes "last used"

    def trips() -> int:
        with counting_round_trips() as counted:
            assert get(harness, path, token).status_code == 200
        return counted.total

    few = trips()
    for number in range(20):
        make_project(harness, alice, f"p{number}", path)
    assert trips() == few <= most


# -- the notice of a new key (KEY-12) ------------------------------------------------------------------------------


class Told:
    """The kernel's notifier, keeping what it is told."""

    def __init__(self) -> None:
        self.notices: list[Notice] = []

    def notify(self, notice: Notice) -> None:
        self.notices.append(notice)


def test_a_new_key_is_told_to_the_one_who_made_it(make_harness: Make) -> None:
    told = Told()
    harness = make_harness(ON, notifier=told)
    alice, bob = world(harness)
    mine = make_key(harness, alice, name="Nightly export")
    theirs = make_key(harness, bob, IN_ACME, name="Acme sync")
    harness.container.kernel.outbox.drain()
    harness.container.kernel.outbox.drain()  # once, however often the events are looked at

    users = dict(superuser_query(harness.database_url, "SELECT clerk_user_id, id FROM app.users"))
    [(acme,)] = superuser_query(
        harness.database_url, "SELECT id FROM app.organizations WHERE clerk_org_id = %s", (ACME,)
    )
    assert [(n.user_id, n.org_id, n.kind, n.title, n.link, n.key) for n in told.notices] == [
        (users[user], org, "api_keys.key_created", f"New API key: {name}", "/api-keys", f"api_keys.key_created:{made}")
        for user, org, name, made in (
            ("user_alice", None, "Nightly export", mine["id"]),
            ("user_bob", acme, "Acme sync", theirs["id"]),
        )
    ]
    assert {"api_keys.key_created"} <= {kind.name for kind in harness.container.kernel.notice_kinds.all()}
    # Never the key, its hash, or a part of its random characters (the list shows the first four, and no more).
    for notice, made in zip(told.notices, (mine, theirs), strict=True):
        said = f"{notice.title} {notice.body} {notice.link} {notice.key}"
        secret = made["key"].removeprefix(API_KEY_PREFIX)
        assert not [start for start in range(len(secret) - 7) if secret[start : start + 8] in said]
        assert keys_domain.key_hash(made["key"]).hex() not in said


def test_a_creation_that_is_refused_tells_nobody(make_harness: Make) -> None:
    told = Told()
    harness = make_harness(ON, notifier=told)
    alice, bob = world(harness)
    for _ in range(10):
        make_key(harness, alice)
    body = {"name": "one more", "permissions": ["project:read"]}
    assert harness.client.post(PERSONAL, json=body, headers=alice).status_code == 409
    mount_probes(harness)  # a permission that only an administrator holds
    assert harness.client.post(IN_ACME, json={**body, "permissions": ["probe:read"]}, headers=bob).status_code == 403
    harness.container.kernel.outbox.drain()

    assert len(told.notices) == 10


def test_a_key_whose_notice_cannot_be_recorded_is_not_made(make_harness: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    """In one transaction with the key, or not at all: here the event cannot be written."""
    told = Told()
    harness = make_harness(ON, notifier=told)
    alice, _ = world(harness)

    def refused(*_: Any) -> None:
        raise psycopg.errors.InsufficientPrivilege("the outbox takes no event")

    monkeypatch.setattr("app.kernel.infrastructure.db.insert_outbox_event", refused)
    body = {"name": "ci", "permissions": ["project:read"]}
    assert harness.client.post(PERSONAL, json=body, headers=alice).status_code == 500
    assert superuser_query(harness.database_url, "SELECT count(*) FROM app.api_keys") == [(0,)]
    assert told.notices == []


def test_a_key_that_is_gone_when_its_notice_is_due_tells_nobody(make_harness: Make) -> None:
    """Its user was deleted meanwhile: the event is done with, not tried again for ever."""
    told = Told()

    class NotYet:
        tried = 0

        def notify(self, notice: Notice) -> None:
            NotYet.tried += 1
            if NotYet.tried == 1:
                raise RuntimeError("the store of notices did not answer")
            told.notify(notice)

    harness = make_harness(ON, notifier=NotYet())
    alice, _ = world(harness)
    make_key(harness, alice)
    harness.container.kernel.outbox.drain()
    superuser_query(harness.database_url, "DELETE FROM app.api_keys")
    harness.clock.advance(hours=2)
    harness.container.kernel.outbox.drain()

    assert told.notices == []
    event = "SELECT status FROM app.outbox WHERE event_type = 'api_keys.key_created'"
    assert superuser_query(harness.database_url, event) == [("processed",)]


# pack:notifications:start
def test_the_notice_of_a_new_key_stands_among_the_user_s_notifications(harness: Harness) -> None:
    _, bob = world(harness)
    make_key(harness, bob, IN_ACME, name="Acme sync")
    harness.container.kernel.outbox.drain()

    [notice] = harness.client.get("/api/v1/notifications", headers=bob).json()["items"]
    assert (notice["title"], notice["link"]) == ("New API key: Acme sync", "/api-keys")


# pack:notifications:end
