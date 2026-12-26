"""What a route's declaration says about a key (``app.kernel.access_keys``, TEN-02), whatever issues keys.

Here the keys are a stand-in connected to the kernel's outlet: each token it knows names a user, a context and scopes.
So this is the platform's side of the contract alone. ``authenticate`` hands a key-shaped token to what is connected,
and ``admit_key`` holds the key to what the matched route declares, before any context is resolved and before the
handler, whatever order the route lists its dependencies in. A context then keeps only what the key names.
"""

# No ``from __future__ import annotations``: FastAPI must evaluate the probe routes' dependency annotations.

import uuid
from typing import Annotated, Any

import anyio
import httpx
import pytest
from fastapi import APIRouter, Depends

from app.kernel.access_keys import AccessKeyOutlet, NoAccessKeys, VerifiedKey
from app.kernel.authorization import ALL_ROLES, Access, Permission, authorize, is_allowed
from app.kernel.errors import AuthenticationError, ForbiddenError
from app.kernel.http.auth import requires
from app.kernel.infrastructure.db import WORKER_ROLE
from app.kernel.tenancy import ContextKind, KeyGrant, Role, TenantContext, VerifiedIdentity
from app.modules.identity.domain import ExternalMembership
from app.modules.projects.domain import PROJECT_CREATE, PROJECT_DELETE, PROJECT_READ
from tests.conftest import Harness
from tests.waiter_places import waiting_for_a_connection

pytestmark = pytest.mark.db

ACME = "org_acme"
OTHER = "org_other"
PREFIX = "stand-in-key."
PROBES = "/api/v1/keys-probe"


class StandInKeys:
    """Keys by their token, as a module that issues them would answer."""

    def __init__(self) -> None:
        self.known: dict[str, VerifiedIdentity] = {}
        self.asked: list[str] = []
        self.counted: list[uuid.UUID] = []
        self.limited = False

    def add(self, user: str, *scopes: str, org: str | None = None) -> dict[str, str]:
        token = f"{PREFIX}{len(self.known)}"
        self.known[token] = VerifiedIdentity(user, key=KeyGrant(uuid.uuid4(), org, frozenset(scopes)))
        return {"Authorization": f"Bearer {token}"}

    def recognizes(self, token: str) -> bool:
        return token.startswith(PREFIX)

    def verify(self, token: str) -> VerifiedKey:
        self.asked.append(token)
        if token not in self.known:
            raise AuthenticationError()
        identity = self.known[token]
        assert identity.key is not None
        self.counted.append(identity.key.key_id)
        return VerifiedKey(identity, retry_after_seconds=7 if self.limited else None)


@pytest.fixture
def world(make_harness: Any) -> tuple[Harness, StandInKeys]:
    harness: Harness = make_harness()
    harness.directory.set("user_a", [ExternalMembership(ACME, Role.ADMIN), ExternalMembership(OTHER, Role.ADMIN)])
    keys = StandInKeys()
    harness.container.kernel.access_keys.connect(keys)
    mount_probes(harness)
    return harness, keys


ran: list[str] = []


def mount_probes(harness: Harness) -> None:
    auth = harness.container.identity.auth
    ran.clear()
    router = APIRouter(prefix="/keys-probe")

    @router.get("/own", dependencies=[requires(Access.OWN_ACCOUNT)])
    def own(identity: Annotated[VerifiedIdentity, Depends(auth.authenticate)]) -> dict[str, str]:
        ran.append("own")
        return {}

    @router.get("/orgs/{org_id}/member", dependencies=[requires(Access.ANY_MEMBER)])
    def member(ctx: Annotated[TenantContext, Depends(auth.organization)]) -> dict[str, str]:
        ran.append("member")
        return {}

    @router.get("/operator", dependencies=[requires(Access.OPERATOR)])
    def operator(ctx: Annotated[TenantContext, Depends(auth.personal)]) -> dict[str, str]:
        ran.append("operator")
        return {}

    @router.get("/nothing-declared")
    def nothing_declared(ctx: Annotated[TenantContext, Depends(auth.personal)]) -> dict[str, str]:
        ran.append("nothing")
        return {}

    # Signs in and resolves no context: nothing but ``admit_key`` holds a key to this path's organization.
    @router.get("/orgs/{org_id}/unresolved", dependencies=[requires(PROJECT_READ)])
    def unresolved(identity: Annotated[VerifiedIdentity, Depends(auth.authenticate)]) -> dict[str, str]:
        ran.append("unresolved")
        return {}

    # A permission whose declaration comes before the sign-in (no router-level authenticate) ...
    @router.get("/read", dependencies=[requires(PROJECT_READ)])
    def read(ctx: Annotated[TenantContext, Depends(auth.personal)]) -> dict[str, Any]:
        ran.append("read")
        allowed = is_allowed(ctx, PROJECT_READ)
        return {"read": allowed, "create": is_allowed(ctx, PROJECT_CREATE)}

    # ... and after it, with the context resolved by a dependency listed first.
    @router.get("/read-late", dependencies=[Depends(auth.authenticate), requires(PROJECT_READ)])
    def read_late(ctx: Annotated[TenantContext, Depends(auth.personal)]) -> dict[str, Any]:
        is_allowed(ctx, PROJECT_READ)
        ran.append("read-late")
        return {}

    @router.get("/orgs/{org_id}/read", dependencies=[requires(PROJECT_READ)])
    def org_read(ctx: Annotated[TenantContext, Depends(auth.organization)]) -> dict[str, Any]:
        ran.append("org-read")
        return {"read": is_allowed(ctx, PROJECT_READ), "delete": is_allowed(ctx, PROJECT_DELETE)}

    @router.get("/about", dependencies=[requires(Access.OWN_ACCOUNT, answers_keys=True)])
    def about(ctx: Annotated[TenantContext, Depends(auth.key_context)]) -> dict[str, Any]:
        ran.append("about")
        return {"org": ctx.external_org_id, "scopes": sorted(ctx.scopes or ())}

    included = APIRouter()

    @included.get("/declared-by-the-include")
    def declared_by_the_include(ctx: Annotated[TenantContext, Depends(auth.personal)]) -> dict[str, Any]:
        is_allowed(ctx, PROJECT_READ)
        ran.append("included")
        return {}

    router.include_router(included, dependencies=[requires(PROJECT_READ)])
    harness.client.app.include_router(router, prefix="/api/v1")  # type: ignore[attr-defined]


def get(harness: Harness, path: str, headers: dict[str, str]) -> Any:
    return harness.client.get(f"{PROBES}{path}", headers=headers)


def test_without_anything_that_issues_keys_none_is_recognized() -> None:
    for keys in (NoAccessKeys(), AccessKeyOutlet()):
        assert keys.recognizes("anything") is False
        with pytest.raises(AuthenticationError):
            keys.verify("anything")


def test_a_token_no_module_recognizes_goes_to_the_session_verifier(world: tuple[Harness, StandInKeys]) -> None:
    harness, keys = world
    response = get(harness, "/read", {"Authorization": "Bearer not-written-as-a-key"})
    assert (response.status_code, response.json()["code"]) == (401, "UNAUTHENTICATED")
    assert keys.asked == []


def test_a_key_nothing_knows_is_refused_as_an_unknown_session_is(world: tuple[Harness, StandInKeys]) -> None:
    harness, _ = world
    response = get(harness, "/read", {"Authorization": f"Bearer {PREFIX}unknown"})
    assert (response.status_code, response.json()["code"]) == (401, "UNAUTHENTICATED")
    assert response.headers["www-authenticate"] == "Bearer"
    assert ran == []


@pytest.mark.parametrize("path", ["/own", f"/orgs/{ACME}/member", "/operator", "/nothing-declared"])
def test_a_route_that_declares_no_permission_refuses_every_key(world: tuple[Harness, StandInKeys], path: str) -> None:
    """An access kind, or nothing at all: whatever the key's scopes and context, and before the handler runs."""
    harness, keys = world
    every = (PROJECT_READ.name, PROJECT_CREATE.name, PROJECT_DELETE.name)
    for headers in (keys.add("user_a", *every), keys.add("user_a", *every, org=ACME)):
        response = get(harness, path, headers)
        assert (response.status_code, response.json()["code"]) == (403, "FORBIDDEN"), response.text
        assert "does not accept a key" in response.json()["detail"]
    assert ran == []


@pytest.mark.parametrize("path", ["/read", "/read-late", "/declared-by-the-include"])
def test_a_permission_route_takes_a_key_that_names_the_permission_in_its_context(
    world: tuple[Harness, StandInKeys], path: str
) -> None:
    harness, keys = world
    assert get(harness, path, keys.add("user_a", PROJECT_READ.name)).status_code == 200
    ran_once = list(ran)
    for headers, why in (
        (keys.add("user_a", PROJECT_CREATE.name, PROJECT_DELETE.name), "does not have the scope project:read"),
        (keys.add("user_a", PROJECT_READ.name, org=ACME), "made for another context"),
    ):
        response = get(harness, path, headers)
        assert (response.status_code, response.json()["code"]) == (403, "FORBIDDEN"), response.text
        assert why in response.json()["detail"]
    assert ran == ran_once, "a refused key reached the handler"


def test_an_organization_route_takes_only_a_key_of_that_organization(world: tuple[Harness, StandInKeys]) -> None:
    harness, keys = world
    mine = keys.add("user_a", PROJECT_READ.name, org=ACME)
    assert get(harness, f"/orgs/{ACME}/read", mine).status_code == 200
    for path, headers in (
        (f"/orgs/{OTHER}/read", mine),
        (f"/orgs/{ACME}/read", keys.add("user_a", PROJECT_READ.name)),
        ("/read", mine),
    ):
        response = get(harness, path, headers)
        assert response.status_code == 403, (path, response.text)
    assert ran == ["org-read"]
    # Before any context is resolved: also where the handler would resolve none.
    for headers in (keys.add("user_a", PROJECT_READ.name), keys.add("user_a", PROJECT_READ.name, org=OTHER)):
        response = get(harness, f"/orgs/{ACME}/unresolved", headers)
        assert (response.status_code, response.json()["detail"]) == (403, "This key was made for another context.")
    assert "unresolved" not in ran


def test_a_key_narrows_what_its_user_may_do_to_its_scopes(world: tuple[Harness, StandInKeys]) -> None:
    harness, keys = world
    session = harness.login("user_a")
    assert get(harness, "/read", session).json() == {"read": True, "create": True}
    assert get(harness, "/read", keys.add("user_a", PROJECT_READ.name)).json() == {"read": True, "create": False}
    organization = keys.add("user_a", PROJECT_READ.name, org=ACME)
    assert get(harness, f"/orgs/{ACME}/read", organization).json() == {"read": True, "delete": False}


def test_a_scope_never_adds_to_what_the_user_holds(world: tuple[Harness, StandInKeys]) -> None:
    """A member does not hold project:delete (ADMIN_ONLY), so a key that names it does not give it."""
    harness, keys = world
    harness.directory.set("user_b", [ExternalMembership(ACME, Role.MEMBER)])
    headers = keys.add("user_b", PROJECT_READ.name, PROJECT_DELETE.name, org=ACME)
    assert get(harness, f"/orgs/{ACME}/read", headers).json() == {"read": True, "delete": False}


@pytest.mark.parametrize(("org", "scopes"), [(None, []), (ACME, ["project:read"])])
def test_a_route_that_answers_keys_takes_any_key_and_no_session(
    world: tuple[Harness, StandInKeys], org: str | None, scopes: list[str]
) -> None:
    harness, keys = world
    response = get(harness, "/about", keys.add("user_a", *scopes, org=org))
    assert response.json() == {"org": org, "scopes": scopes}
    response = get(harness, "/about", harness.login("user_a"))
    assert (response.status_code, response.json()["code"]) == (403, "FORBIDDEN")


def test_a_key_of_an_organization_its_user_left_is_dead(world: tuple[Harness, StandInKeys]) -> None:
    harness, keys = world
    headers = keys.add("user_a", PROJECT_READ.name, org=ACME)
    assert get(harness, f"/orgs/{ACME}/read", headers).status_code == 200
    harness.directory.set("user_a", [])
    harness.clock.advance(seconds=301)  # past MEMBERSHIP_MAX_STALENESS_SECONDS: the mirror is read again
    assert get(harness, f"/orgs/{ACME}/read", headers).status_code == 404
    assert get(harness, "/about", headers).status_code == 404


def test_each_request_of_a_key_is_counted_whether_or_not_its_route_takes_it(
    world: tuple[Harness, StandInKeys],
) -> None:
    harness, keys = world
    headers = keys.add("user_a", PROJECT_READ.name)
    assert [get(harness, path, headers).status_code for path in ("/read", "/own", "/about")] == [200, 403, 200]
    assert len(keys.counted) == 3
    get(harness, "/read", harness.login("user_a"))
    assert len(keys.counted) == 3, "a session is not counted as a key"


def test_a_key_that_asked_too_often_waits_and_only_where_it_is_taken(world: tuple[Harness, StandInKeys]) -> None:
    """429 is what an operation that takes keys answers; one that refuses them still says so."""
    harness, keys = world
    headers = keys.add("user_a", PROJECT_READ.name)
    keys.limited = True
    for path in ("/read", "/about"):
        response = get(harness, path, headers)
        assert (response.status_code, response.json()["code"]) == (429, "RATE_LIMITED"), path
        assert response.headers["retry-after"] == "7"
    assert get(harness, "/own", headers).status_code == 403
    assert ran == []


@pytest.mark.parametrize("key_org", [None, ACME])
def test_the_resolver_gives_a_key_no_other_context(world: tuple[Harness, StandInKeys], key_org: str | None) -> None:
    """Behind ``admit_key``: whatever asks for a context with a key's identity gets the key's own or none."""
    harness, _ = world
    identity = VerifiedIdentity("user_a", key=KeyGrant(uuid.uuid4(), key_org, frozenset()))
    resolver = harness.container.identity.resolver
    for asked in (None, ACME, OTHER):
        if asked == key_org:
            assert _context(resolver, identity, asked).scopes == frozenset()
        else:
            with pytest.raises(ForbiddenError):
                _context(resolver, identity, asked)


def _context(resolver: Any, identity: VerifiedIdentity, org: str | None) -> TenantContext:
    return resolver.personal(identity) if org is None else resolver.organization(identity, org)


@pytest.mark.parametrize("role", [None, Role.ADMIN])
def test_scopes_of_a_context_narrow_every_permission(role: Role | None) -> None:
    permission = Permission("probe:do", personal=True, org_roles=ALL_ROLES)
    organization = {} if role is None else {"org_id": uuid.uuid4(), "external_org_id": ACME, "role": role}
    kind = ContextKind.PERSONAL if role is None else ContextKind.ORGANIZATION
    for scopes, allowed in ((None, True), (frozenset({"probe:do"}), True), (frozenset(), False)):
        ctx = TenantContext(uuid.uuid4(), "user_a", kind, scopes=scopes, **organization)  # type: ignore[arg-type]
        assert is_allowed(ctx, permission) is allowed, scopes


@pytest.mark.parametrize(
    ("kind", "role", "scopes", "told"),
    [
        (ContextKind.PERSONAL, None, frozenset({"probe:see"}), "This key does not have the scope probe:do."),
        (ContextKind.ORGANIZATION, Role.ADMIN, frozenset(), "This key does not have the scope probe:do."),
        # Adding the scope would not help where the user may not do it, nor is a session refused for a key's reason.
        (ContextKind.ORGANIZATION, Role.MEMBER, frozenset(), ForbiddenError.default_message),
        (ContextKind.ORGANIZATION, Role.MEMBER, None, ForbiddenError.default_message),
    ],
    ids=["own-account", "administrator", "role-refuses", "session"],
)
def test_a_key_refused_past_its_routes_scope_is_told_which_it_lacks(
    kind: ContextKind, role: Role | None, scopes: frozenset[str] | None, told: str
) -> None:
    """An operation can ask for a second permission, past the one its route declares and a key is admitted by."""
    organization = {} if role is None else {"org_id": uuid.uuid4(), "external_org_id": ACME, "role": role}
    ctx = TenantContext(uuid.uuid4(), "user_a", kind, scopes=scopes, **organization)  # type: ignore[arg-type]
    with pytest.raises(ForbiddenError) as refused:
        authorize(ctx, Permission("probe:do", personal=True, org_roles=frozenset({Role.ADMIN})))
    assert str(refused.value) == told


class LookedUpKeys(StandInKeys):
    """Keys that are looked up in the database, as a module that issues them looks them up: in a worker transaction,
    before anyone is known."""

    def __init__(self, harness: Harness) -> None:
        super().__init__()
        self._database = harness.container.kernel.database

    def verify(self, token: str) -> VerifiedKey:
        with self._database.transaction(WORKER_ROLE, {}) as conn:
            conn.execute("SELECT 1")
        return super().verify(token)


def test_a_burst_of_keys_waits_its_turn_and_leaves_the_worker_places_to_others(
    make_harness: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A key costs a lookup before anyone is known, so anyone can ask for as many as they like, made-up keys too. More
    of them at once than there are places to wait for a worker connection must neither be refused nor take those
    places from a signed-in user, whose write is counted on such a connection (ARCH-08, T-35)."""
    harness: Harness = make_harness({"database_connect_timeout_seconds": 30})  # only ends a broken test
    harness.directory.set("user_a", [])
    keys = LookedUpKeys(harness)
    harness.container.kernel.access_keys.connect(keys)
    database = harness.container.kernel.database
    burst = 3 * database.role_waiters_limits[WORKER_ROLE]
    by_key, session = keys.add("user_a", PROJECT_READ.name), harness.login("user_a")
    assert harness.client.get("/api/v1/projects", headers=session).status_code == 200  # the user is known from here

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
        transport = httpx.ASGITransport(app=harness.client.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:

            async def ask_with_the_key() -> None:
                read.append((await client.get("/api/v1/projects", headers=by_key)).status_code)

            async def write() -> None:
                response = await client.post("/api/v1/projects", json={"name": "mine"}, headers=session)
                wrote.append(response.status_code)

            with anyio.fail_after(60):  # only ends a broken test
                async with anyio.create_task_group() as group:
                    for _ in range(burst):
                        group.start_soon(ask_with_the_key)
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
    assert read == [200] * burst


def _queued(gates: list[anyio.Semaphore]) -> int:
    return sum(gate.statistics().tasks_waiting for gate in gates)
