"""A route's declaration is met by the context it runs in (TEN-02).

``requires`` fails a request that completes without meeting its declaration (a 500; what it wrote through the request
transaction is rolled back): a permission granted in a context that does not fit the path, an organization route that never
verified the membership, an operator route that never asked the operator policy, a refusal the route went on after. The routes below each
break one of these rules while satisfying the route-manifest checks, and are mounted on the app the way those
tests mount their probes. A static twin checks the real routes: the context dependency a route uses is the one
its declaration and path name, and its declaration is checked before its request transaction commits.
"""

# No ``from __future__ import annotations``: FastAPI must evaluate the probe routes' dependency annotations.

import uuid
from collections import Counter
from typing import Annotated, Any

import pytest
from fastapi import APIRouter, Depends
from fastapi.dependencies.utils import get_parameterless_sub_dependant

from app.kernel.authorization import Access, Permission, authorize, is_allowed, recording_evaluations
from app.kernel.errors import NotFoundError
from app.kernel.http.auth import AuthDeps, Requires, requires
from app.kernel.tenancy import ContextKind, Role, TenantContext, VerifiedIdentity
from app.modules.identity.domain import ExternalMembership
from app.modules.projects.domain import PROJECT_CREATE, PROJECT_DELETE, PROJECT_READ
from tests.api_surface import SURFACE
from tests.conftest import Harness, superuser_query
from tests.integration.test_platform import _api_routes, _declarations

pytestmark = pytest.mark.db

ACME = "org_acme"
ELSEWHERE = "org_elsewhere"
OPERATORS = {"diagnostics_operator_ids": "user_op"}
CALLERS = ("op", "admin", "member", "outsider")
PROBES = "/api/v1/route-contexts"
WRITES = f"{PROBES}/writes"


@pytest.fixture
def world(make_harness: Any) -> Harness:
    """An operator with no organization, an admin and a member of Acme, and an admin of another organization."""
    harness: Harness = make_harness(OPERATORS)
    harness.directory.set("user_op", [])
    harness.directory.set("user_admin", [ExternalMembership(ACME, Role.ADMIN)])
    harness.directory.set("user_member", [ExternalMembership(ACME, Role.MEMBER)])
    harness.directory.set("user_outsider", [ExternalMembership(ELSEWHERE, Role.ADMIN)])
    return harness


def statuses(harness: Harness, method: str, path: str, *callers: str) -> dict[str, int]:
    """What each caller gets from ``path``."""
    return {
        who: harness.client.request(method, path, headers=harness.login(f"user_{who}")).status_code for who in callers
    }


def mount_probes(harness: Harness) -> None:
    """Routes that pass the manifest, each skipping what its declaration names, and a fitting twin of each."""
    auth = harness.container.identity.auth
    diagnostics = harness.container.diagnostics.service
    router = APIRouter(prefix="/route-contexts", dependencies=[Depends(auth.authenticate)])

    # OPERATOR. The first never asks the operator policy.
    @router.get("/operator/never-asked", dependencies=[requires(Access.OPERATOR)])
    def operator_never_asked(ctx: Annotated[TenantContext, Depends(auth.personal)]) -> dict[str, str]:
        return {"data": "for operators"}

    @router.get("/operator/asks", dependencies=[requires(Access.OPERATOR)])
    def operator_asks(ctx: Annotated[TenantContext, Depends(auth.personal)]) -> dict[str, str]:
        if not diagnostics.may_use(ctx):
            raise NotFoundError()
        return {"data": "for operators"}

    # ANY_MEMBER, on an organization's path. The first only authenticates, so it never verifies the membership.
    @router.get("/orgs/{org_id}/members/authenticates-only", dependencies=[requires(Access.ANY_MEMBER)])
    def members_authenticate_only(org_id: str) -> dict[str, str]:
        return {"data": f"for the members of {org_id}"}

    @router.get("/orgs/{org_id}/members/resolves", dependencies=[requires(Access.ANY_MEMBER)])
    def members_resolve(ctx: Annotated[TenantContext, Depends(auth.organization)]) -> dict[str, str]:
        return {"data": "for the members"}

    # ANY_MEMBER, with the organization resolved before the declaration runs: by a route dependency listed first,
    # and by the include (below). The sign-in opened the request's record, so both resolutions count.
    @router.get(
        "/orgs/{org_id}/members/resolves-first",
        dependencies=[Depends(auth.organization), requires(Access.ANY_MEMBER)],
    )
    def members_resolve_first(org_id: str) -> dict[str, str]:
        return {"data": f"for the members of {org_id}"}

    by_include = APIRouter(prefix="/route-contexts-by-include")

    @by_include.get("/orgs/{org_id}/members", dependencies=[requires(Access.ANY_MEMBER)])
    def members_through_the_include(org_id: str) -> dict[str, str]:
        return {"data": f"for the members of {org_id}"}

    # A permission on an organization's path. The personal context grants every permission to its own user,
    # so authorizing in it serves anyone who is signed in.
    @router.delete("/orgs/{org_id}/things/in-personal", status_code=204, dependencies=[requires(PROJECT_DELETE)])
    def delete_in_personal(ctx: Annotated[TenantContext, Depends(auth.personal)]) -> None:
        authorize(ctx, PROJECT_DELETE)

    @router.get("/orgs/{org_id}/things/in-personal", dependencies=[requires(PROJECT_READ)])
    def read_in_personal(ctx: Annotated[TenantContext, Depends(auth.personal)]) -> dict[str, str]:
        authorize(ctx, PROJECT_READ)
        return {"data": "the things"}

    @router.delete("/orgs/{org_id}/things/in-organization", status_code=204, dependencies=[requires(PROJECT_DELETE)])
    def delete_in_organization(ctx: Annotated[TenantContext, Depends(auth.organization)]) -> None:
        authorize(ctx, PROJECT_DELETE)

    # A permission granted in the organization of the path, in a context built by hand: it carries the role it is
    # given, and no membership check stands behind it.
    @router.delete("/orgs/{org_id}/things/built-by-hand", status_code=204, dependencies=[requires(PROJECT_DELETE)])
    def delete_in_a_context_built_by_hand(org_id: str, ctx: Annotated[TenantContext, Depends(auth.personal)]) -> None:
        built = TenantContext(
            ctx.user_id, ctx.external_user_id, ContextKind.ORGANIZATION, uuid.uuid4(), org_id, Role.ADMIN
        )
        authorize(built, PROJECT_DELETE)

    # A permission asked in the right context, whose answer is never used.
    @router.delete("/orgs/{org_id}/things/ignores-the-answer", status_code=204, dependencies=[requires(PROJECT_DELETE)])
    def delete_ignoring_the_answer(ctx: Annotated[TenantContext, Depends(auth.organization)]) -> None:
        is_allowed(ctx, PROJECT_DELETE)

    # A permission granted in another organization the request also resolved (a move between organizations, say):
    # the organization of the path was resolved too, so only the organization of the grant tells them apart.
    @router.delete(
        "/orgs/{org_id}/things/in-another-organization", status_code=204, dependencies=[requires(PROJECT_DELETE)]
    )
    def delete_in_another_organization(
        identity: Annotated[VerifiedIdentity, Depends(auth.authenticate)],
        ctx: Annotated[TenantContext, Depends(auth.organization)],
    ) -> None:
        authorize(harness.container.identity.resolver.organization(identity, ELSEWHERE), PROJECT_DELETE)

    harness.client.app.include_router(router, prefix="/api/v1")  # type: ignore[attr-defined]
    harness.client.app.include_router(  # type: ignore[attr-defined]
        by_include, prefix="/api/v1", dependencies=[Depends(auth.authenticate), Depends(auth.organization)]
    )


@pytest.fixture
def probed(world: Harness) -> Harness:
    mount_probes(world)
    return world


def test_an_operator_route_that_never_asks_the_policy_fails_closed(probed: Harness) -> None:
    """Every signed-in caller was served the operator's data."""
    assert statuses(probed, "GET", f"{PROBES}/operator/never-asked", *CALLERS) == dict.fromkeys(CALLERS, 500)
    # The same route asking the policy: the operator is served, and the others are refused as before. So is the real one.
    served = {"op": 200, "admin": 404, "member": 404, "outsider": 404}
    assert statuses(probed, "GET", f"{PROBES}/operator/asks", *CALLERS) == served
    assert statuses(probed, "GET", "/api/v1/diagnostics/integrations", *CALLERS) == served
    assert statuses(probed, "POST", "/api/v1/diagnostics/integrations/database/check", *CALLERS) == served


def test_a_members_route_that_only_authenticates_fails_closed(probed: Harness) -> None:
    """Every signed-in caller was served an organization's data, members or not."""
    assert statuses(probed, "GET", f"{PROBES}/orgs/{ACME}/members/authenticates-only", *CALLERS) == dict.fromkeys(
        CALLERS, 500
    )
    # The same route resolving the organization: the members are served, the others get the 404 of a non-member. So does the real one.
    served = {"op": 404, "admin": 200, "member": 200, "outsider": 404}
    assert statuses(probed, "GET", f"{PROBES}/orgs/{ACME}/members/resolves", *CALLERS) == served
    assert statuses(probed, "GET", f"/api/v1/orgs/{ACME}/projects", *CALLERS) == served
    assert statuses(probed, "GET", f"/api/v1/orgs/{ACME}/entitlement", *CALLERS) == served  # pack:stripe


def test_a_members_route_that_resolves_the_organization_before_its_declaration_is_served(probed: Harness) -> None:
    """A context resolved before the declaration runs, by the route or by its include, is recorded: the record is
    opened with the sign-in, not by the declaration."""
    served = {"op": 404, "admin": 200, "member": 200, "outsider": 404}
    assert statuses(probed, "GET", f"{PROBES}/orgs/{ACME}/members/resolves-first", *CALLERS) == served
    assert statuses(probed, "GET", f"/api/v1/route-contexts-by-include/orgs/{ACME}/members", *CALLERS) == served


def test_a_permission_granted_in_a_context_built_by_hand_fails_closed(probed: Harness) -> None:
    """The context names the path's organization and a role that is granted, so it fits; but the request never
    resolved it, so no membership check stands behind it. Every signed-in caller, member or not, was served."""
    built_by_hand = f"{PROBES}/orgs/{ACME}/things/built-by-hand"
    assert statuses(probed, "DELETE", built_by_hand, *CALLERS) == dict.fromkeys(CALLERS, 500)


def test_a_permission_authorized_in_the_personal_context_on_an_organization_path_fails_closed(probed: Harness) -> None:
    """The caller was served in the organization's name, whatever their role in it, or none."""
    in_personal = f"{PROBES}/orgs/{ACME}/things/in-personal"
    assert statuses(probed, "DELETE", in_personal, *CALLERS) == dict.fromkeys(CALLERS, 500)
    assert statuses(probed, "GET", in_personal, *CALLERS) == dict.fromkeys(CALLERS, 500)
    # The same route authorizing in the organization: the admin may delete, the member may not, the outsider is no member.
    in_organization = f"{PROBES}/orgs/{ACME}/things/in-organization"
    assert statuses(probed, "DELETE", in_organization, *CALLERS) == {
        "op": 404,
        "admin": 204,
        "member": 403,
        "outsider": 404,
    }
    # The real route.
    created = probed.client.post(
        f"/api/v1/orgs/{ACME}/projects", json={"name": "acme's"}, headers=probed.login("user_admin")
    )
    assert created.status_code == 201
    real = f"/api/v1/orgs/{ACME}/projects/{created.json()['id']}"
    assert statuses(probed, "DELETE", real, "member", "outsider", "op") == {"member": 403, "outsider": 404, "op": 404}
    assert statuses(probed, "DELETE", real, "admin") == {"admin": 204}


def test_a_route_that_goes_on_after_a_refusal_fails_closed(probed: Harness) -> None:
    """``is_allowed`` was asked, the answer was no, and the route served the member anyway."""
    ignoring = f"{PROBES}/orgs/{ACME}/things/ignores-the-answer"
    # The admin's answer was yes, so the route cannot be told from one that acted on it.
    assert statuses(probed, "DELETE", ignoring, "admin", "member", "outsider", "op") == {
        "admin": 204,
        "member": 500,
        "outsider": 404,
        "op": 404,
    }


def test_a_permission_granted_in_another_organization_the_request_resolved_fails_closed(probed: Harness) -> None:
    """A member of Acme, who may not delete there, and an admin of another organization, who may: the route resolved
    both and authorized in the other. The caller was served in Acme's name."""
    probed.directory.set(
        "user_twofold", [ExternalMembership(ACME, Role.MEMBER), ExternalMembership(ELSEWHERE, Role.ADMIN)]
    )
    in_another = f"{PROBES}/orgs/{ACME}/things/in-another-organization"
    assert statuses(probed, "DELETE", in_another, "twofold") == {"twofold": 500}
    # A caller who belongs to only one of the two is refused by the membership check of the other, as before.
    assert statuses(probed, "DELETE", in_another, "admin", "outsider") == {"admin": 404, "outsider": 404}


def test_the_resolver_notes_each_context_it_returns_and_none_it_refuses(world: Harness) -> None:
    """Contexts are noted where they are resolved. The personal context the organization's resolution reads the
    membership with is not one a route is handed, so it is not noted."""
    resolver = world.container.identity.resolver
    admin = VerifiedIdentity("user_admin")
    with recording_evaluations() as record:
        resolver.personal(admin)
        resolver.organization(admin, ACME)
    assert record.contexts == [(ContextKind.PERSONAL, None), (ContextKind.ORGANIZATION, ACME)]

    with recording_evaluations() as record:
        for identity, organization in ((VerifiedIdentity("user_outsider"), ACME), (admin, "not an organization")):
            with pytest.raises(NotFoundError):
                resolver.organization(identity, organization)
    assert record.contexts == []


# -- A request that fails the rule is rolled back --------------------------------------------


def mount_writers(harness: Harness) -> None:
    """Routes that write a project through the request's transaction, then break the rule."""
    auth = harness.container.identity.auth
    projects = harness.container.projects.service
    router = APIRouter(
        prefix="/route-contexts/writes",
        dependencies=[
            Depends(auth.authenticate),
            Depends(harness.container.kernel.request_transaction, scope="function"),
        ],
    )

    @router.post(
        "/in-personal-on-an-organization-path/{org_id}", status_code=201, dependencies=[requires(PROJECT_CREATE)]
    )
    def create_in_personal(ctx: Annotated[TenantContext, Depends(auth.personal)]) -> dict[str, str]:
        projects.create(ctx, "written-in-personal")  # granted PROJECT_CREATE, in a context that does not fit the path
        return {"data": "served"}

    @router.post(
        "/members-that-authenticate-only/{org_id}", status_code=201, dependencies=[requires(Access.ANY_MEMBER)]
    )
    def create_without_membership(ctx: Annotated[TenantContext, Depends(auth.personal)]) -> dict[str, str]:
        projects.create(ctx, "written-without-membership")
        return {"data": "served"}

    @router.post("/operator-that-never-asks", status_code=201, dependencies=[requires(Access.OPERATOR)])
    def create_without_operator(ctx: Annotated[TenantContext, Depends(auth.personal)]) -> dict[str, str]:
        projects.create(ctx, "written-without-operator")
        return {"data": "served"}

    @router.post("/refused-and-went-on/{org_id}", status_code=201, dependencies=[requires(PROJECT_DELETE)])
    def create_after_a_refusal(ctx: Annotated[TenantContext, Depends(auth.organization)]) -> dict[str, str]:
        is_allowed(ctx, PROJECT_DELETE)  # a member is told no, and the route goes on
        projects.create(ctx, "written-after-a-refusal")
        return {"data": "served"}

    @router.post("/in-organization/{org_id}", status_code=201, dependencies=[requires(PROJECT_CREATE)])
    def create_in_organization(ctx: Annotated[TenantContext, Depends(auth.organization)]) -> dict[str, str]:
        projects.create(ctx, "written-in-organization")
        return {"data": "served"}

    harness.client.app.include_router(router, prefix="/api/v1")  # type: ignore[attr-defined]


@pytest.fixture
def writers(world: Harness) -> Harness:
    """The members' memberships are mirrored first, so these requests never read them from the identity provider.
    The last test below takes that path: the read commits the request's transaction early (``Transactions.release``),
    and the route writes in a new one, which the 500 rolls back as well."""
    for who in ("admin", "member"):
        listed = world.client.get(f"/api/v1/orgs/{ACME}/projects", headers=world.login(f"user_{who}"))
        assert listed.status_code == 200
    mount_writers(world)
    return world


def stored(harness: Harness, name: str) -> tuple[int, int]:
    """How many projects of that name, and how many outbox events, the database holds."""
    projects = superuser_query(harness.database_url, "SELECT count(*) FROM app.projects WHERE name = %s", (name,))
    events = superuser_query(harness.database_url, "SELECT count(*) FROM app.outbox")
    return projects[0][0], events[0][0]


@pytest.mark.parametrize(
    ("path", "caller", "written"),
    [
        pytest.param(
            f"{WRITES}/in-personal-on-an-organization-path/{ACME}",
            "admin",
            "written-in-personal",
            id="a permission in the wrong context",
        ),
        pytest.param(
            f"{WRITES}/members-that-authenticate-only/{ACME}",
            "admin",
            "written-without-membership",
            id="a membership never verified",
        ),
        pytest.param(
            f"{WRITES}/operator-that-never-asks", "op", "written-without-operator", id="an operator policy never asked"
        ),
        pytest.param(
            f"{WRITES}/refused-and-went-on/{ACME}",
            "member",
            "written-after-a-refusal",
            id="a refusal the route went on after",
        ),
    ],
)
def test_what_a_request_wrote_before_failing_the_rule_is_not_committed(
    writers: Harness, path: str, caller: str, written: str
) -> None:
    response = writers.client.post(path, headers=writers.login(f"user_{caller}"))
    assert response.status_code == 500
    assert response.json()["code"] == "INTERNAL_ERROR"
    assert "served" not in response.text
    assert stored(writers, written) == (0, 0)  # neither the project nor the event the use case recorded


def test_what_a_request_wrote_is_committed_when_it_meets_the_rule(writers: Harness) -> None:
    """The control for the tests above: the same write, in the context the path names, is stored."""
    response = writers.client.post(f"{WRITES}/in-organization/{ACME}", headers=writers.login("user_admin"))
    assert response.status_code == 201
    assert stored(writers, "written-in-organization") == (1, 1)


def test_what_a_request_wrote_after_a_membership_refresh_is_not_committed_either(world: Harness) -> None:
    """The refusal the route went on after, as above, with nothing mirrored yet: resolving the organization reads the
    member's memberships from the identity provider before the route writes."""
    mount_writers(world)
    response = world.client.post(f"{WRITES}/refused-and-went-on/{ACME}", headers=world.login("user_member"))
    assert response.status_code == 500
    assert world.directory.calls == 1  # the membership was read from the provider in this request
    assert stored(world, "written-after-a-refusal") == (0, 0)


# -- The real routes depend on the context they declare (static twin) -----------------------


def depends_on(dependant: Any, call: Any) -> bool:
    return any(d.call is call or depends_on(d, call) for d in dependant.dependencies)


def context_wanted(requirement: Permission | Access, path: str) -> str | None:
    """The context dependency a declaration and path call for, or None when they call for none.

    A permission or any-member access on an organization's path needs the organization's context. Every other
    permission, any-member access, and the operator routes need the personal context. Own-account routes name
    no context of their own.
    """
    if requirement is Access.OWN_ACCOUNT:
        return None
    if requirement is Access.OPERATOR:
        return "personal"
    return "organization" if "{org_id}" in path else "personal"


def context_dependencies(app: Any, auth: AuthDeps) -> list[tuple[str, str, str, bool]]:
    """For each route that declares one requirement calling for a context: its method, path, that context, and
    whether the route depends on the context dependency, anywhere in its tree or through the include that added it."""
    found = []
    for method, path, route, inherited in _api_routes(list(app.routes)):
        declared = _declarations(route.dependant)
        if len(declared) != 1 or (wanted := context_wanted(declared[0], path)) is None:
            continue  # a route that declares none, or several, is reported by the manifest
        call = auth.organization if wanted == "organization" else auth.personal
        uses = depends_on(route.dependant, call) or any(getattr(d, "dependency", None) is call for d in inherited)
        found.append((method, path, wanted, uses))
    return found


def context_problems(app: Any, auth: AuthDeps) -> list[str]:
    return sorted(
        f"{method} {path}: calls for auth.{wanted}, which the route does not depend on"
        for method, path, wanted, uses in context_dependencies(app, auth)
        if not uses
    )


def test_every_real_route_depends_on_the_context_its_declaration_and_path_name(harness: Harness) -> None:
    """The run-time rule fails a request that was served in the wrong context. This finds the route before one is sent."""
    app, auth = harness.client.app, harness.container.identity.auth
    assert context_problems(app, auth) == []
    examined = Counter(wanted for _, _, wanted, _ in context_dependencies(app, auth))
    # 4 and 8 in the complete template (tests/api_surface.py).
    assert examined["organization"] >= SURFACE["organization_routes"] - 1
    assert examined["personal"] >= SURFACE["personal_routes"] - 3


def test_the_context_check_reports_a_route_that_breaks_it(harness: Harness) -> None:
    """Routes that declare what their path and requirement say, and depend on another context or none."""
    app, auth = harness.client.app, harness.container.identity.auth
    router = APIRouter(prefix="/context-probe", dependencies=[Depends(auth.authenticate)])

    @router.get("/orgs/{org_id}/members", dependencies=[requires(Access.ANY_MEMBER)])
    def members_that_only_authenticate() -> dict[str, str]:
        return {}

    @router.delete("/orgs/{org_id}/things/{thing_id}", dependencies=[requires(PROJECT_DELETE)])
    def delete_in_personal(ctx: Annotated[TenantContext, Depends(auth.personal)]) -> None:
        authorize(ctx, PROJECT_DELETE)

    @router.get("/operator", dependencies=[requires(Access.OPERATOR)])
    def operator_without_a_context() -> dict[str, str]:
        return {}

    @router.get("/things", dependencies=[requires(PROJECT_READ)])
    def read_in_organization(ctx: Annotated[TenantContext, Depends(auth.organization)]) -> dict[str, str]:
        return {}

    # What fits is not reported, whether the dependency is the route's or its include's.
    @router.get("/fits/orgs/{org_id}", dependencies=[requires(PROJECT_READ)])
    def read_in_the_organization(ctx: Annotated[TenantContext, Depends(auth.organization)]) -> dict[str, str]:
        return {}

    @router.get("/fits", dependencies=[requires(PROJECT_READ)])
    def read_in_personal(ctx: Annotated[TenantContext, Depends(auth.personal)]) -> dict[str, str]:
        return {}

    included = APIRouter(prefix="/context-probe-included")

    @included.get("/orgs/{org_id}/things", dependencies=[requires(PROJECT_READ)])
    def read_through_the_include() -> dict[str, str]:
        return {}

    app.include_router(router, prefix="/api/v1")
    app.include_router(
        included, prefix="/api/v1", dependencies=[Depends(auth.authenticate), Depends(auth.organization)]
    )
    assert context_problems(app, auth) == [
        "DELETE /api/v1/context-probe/orgs/{org_id}/things/{thing_id}: calls for auth.organization, which the route does not depend on",
        "GET /api/v1/context-probe/operator: calls for auth.personal, which the route does not depend on",
        "GET /api/v1/context-probe/orgs/{org_id}/members: calls for auth.organization, which the route does not depend on",
        "GET /api/v1/context-probe/things: calls for auth.personal, which the route does not depend on",
    ]


# -- A declaration is checked before the request transaction commits (static twin) -----------------------------


def resolution_order(dependants: list[Any]) -> list[Any]:
    """The calls of ``dependants`` in the order FastAPI runs them, each one's own dependencies first. A yield
    dependency of a route ends in the reverse of that order, and a call used twice runs only the first time."""
    found: list[Any] = []
    for dependant in dependants:
        found += resolution_order(dependant.dependencies)
        found.append(dependant.call)
    return found


def checked_after_the_commit(app: Any, transaction: Any) -> list[str]:
    """Routes whose declaration runs before their request transaction, so ``requires`` checks it after the commit:
    a request that breaks the rule would answer 500 with what it wrote stored."""
    found = []
    for method, path, route, inherited in _api_routes(list(app.routes)):
        includes = [get_parameterless_sub_dependant(depends=d, path=route.path_format) for d in inherited]
        order = resolution_order([*includes, *route.dependant.dependencies])
        declared = next((at for at, call in enumerate(order) if isinstance(call, Requires)), None)
        if declared is not None and transaction in order and declared < order.index(transaction):
            found.append(f"{method} {path}: requires() runs before the request transaction; list it on the route")
    return sorted(found)


def test_every_real_route_checks_its_declaration_before_its_transaction_commits(harness: Harness) -> None:
    app, transaction = harness.client.app, harness.container.kernel.request_transaction
    assert checked_after_the_commit(app, transaction) == []
    in_a_transaction = [
        route
        for *_, route, inherited in _api_routes(list(app.routes))
        if transaction in resolution_order(route.dependant.dependencies)
    ]
    assert len(in_a_transaction) >= 3  # the project routes, at least: else the check above looked at nothing


def test_a_declaration_listed_before_the_transaction_is_reported_and_would_keep_its_writes(writers: Harness) -> None:
    auth, transaction = writers.container.identity.auth, writers.container.kernel.request_transaction
    router = APIRouter(
        prefix="/declared-first",
        dependencies=[
            Depends(auth.authenticate),
            requires(PROJECT_DELETE),
            Depends(transaction, scope="function"),
        ],
    )

    @router.post("/{org_id}", status_code=201)
    def create(ctx: Annotated[TenantContext, Depends(auth.organization)]) -> dict[str, str]:
        writers.container.projects.service.create(ctx, "written-before-the-check")  # never asks PROJECT_DELETE
        return {"data": "served"}

    writers.client.app.include_router(router, prefix="/api/v1")  # type: ignore[attr-defined]
    assert checked_after_the_commit(writers.client.app, transaction) == [
        "POST /api/v1/declared-first/{org_id}: requires() runs before the request transaction; list it on the route"
    ]
    response = writers.client.post(f"/api/v1/declared-first/{ACME}", headers=writers.login("user_admin"))
    assert response.status_code == 500
    assert stored(writers, "written-before-the-check") == (1, 1)  # why the static check above exists
