"""``requires_flag`` (FLAG-06, T-35), on routes made for the test: it closes a route while its flag is off, after the
sign-in, the context and the permission, with the answer of a path that does not exist, and never stands in for
``requires``."""

# No ``from __future__ import annotations`` here: FastAPI must evaluate the dependency aliases of the probe routes.

from typing import Annotated, Any

import psycopg
import pytest
from fastapi import APIRouter, Depends

from app.kernel.application.tenant_writes import guarded_write
from app.kernel.authorization import ADMIN_ONLY, ALL_ROLES, Access, Permission, authorize
from app.kernel.feature_flags import FeatureFlag
from app.kernel.http.app import API_PREFIX
from app.kernel.http.auth import requires
from app.kernel.tenancy import Role, TenantContext
from app.modules.identity.ports import ExternalMembership
from tests.conftest import Harness, superuser_query
from tests.integration.test_platform import authorization_problems

pytestmark = pytest.mark.db

# The pack's own flag: a probe route needs a flag some module declares.
FLAG = FeatureFlag("feature_flags.example", "")
READ = Permission("probe:read", personal=True, org_roles=ALL_ROLES)
RUN = Permission("probe:run", personal=False, org_roles=ADMIN_ONLY)


@pytest.fixture
def h(harness: Harness) -> Harness:
    harness.directory.set("user_admin", [ExternalMembership("org_a", Role.ADMIN)])
    harness.directory.set("user_member", [ExternalMembership("org_a", Role.MEMBER)])
    mount(harness)
    return harness


def turn(h: Harness, on: bool, **subject: Any) -> None:
    h.container.feature_flags.service.set_rule(FLAG.key, on=on, **subject)


def mount(h: Harness) -> None:
    """The probe routes, added to the running application."""
    auth, flags = h.container.identity.auth, h.container.kernel.flags
    requires_flag = h.container.kernel.requires_flag
    audited = h.container.kernel.transactions(lambda conn: conn)
    personal = Depends(auth.personal)
    organization = Depends(auth.organization)
    router = APIRouter(dependencies=[Depends(auth.authenticate), Depends(h.container.kernel.request_transaction)])

    @router.get("/probe", dependencies=[requires(READ), requires_flag(FLAG, auth.personal)])
    def probe(ctx: Annotated[TenantContext, personal]) -> dict[str, Any]:
        authorize(ctx, READ)
        asked = [flags.enabled(ctx, FLAG), flags.enabled(ctx, FLAG)]
        return {"asked": asked, "public": flags.public_values(ctx)}

    @router.get("/orgs/{org_id}/probe", dependencies=[requires_flag(FLAG, auth.organization), requires(RUN)])
    def admin_probe(ctx: Annotated[TenantContext, organization]) -> dict[str, bool]:
        guarded_write(audited, ctx, RUN, target_type="probe", target_id="x", request_id=None, write=lambda t: None)
        return {"done": True}

    on_router = APIRouter(dependencies=[Depends(auth.authenticate), requires(Access.OWN_ACCOUNT)])

    @on_router.get("/router-probe", dependencies=[requires_flag(FLAG, auth.personal)])
    def router_probe() -> dict[str, bool]:
        return {"done": True}

    wrong = APIRouter(dependencies=[Depends(auth.authenticate)])

    @wrong.get("/undeclared-probe", dependencies=[requires_flag(FLAG, auth.personal)])
    def undeclared(ctx: Annotated[TenantContext, personal]) -> dict[str, bool]:
        return {"done": True}

    @wrong.get("/operator-probe", dependencies=[requires(Access.OPERATOR), requires_flag(FLAG, auth.personal)])
    def operator(ctx: Annotated[TenantContext, personal]) -> dict[str, bool]:
        return {"done": True}

    @wrong.get("/orgs/{org_id}/wrong-context", dependencies=[requires(READ), requires_flag(FLAG, auth.personal)])
    def wrong_context(ctx: Annotated[TenantContext, organization]) -> dict[str, bool]:
        authorize(ctx, READ)
        return {"done": True}

    @router.get("/forgetful-probe", dependencies=[requires(READ), requires_flag(FLAG, auth.personal)])
    def forgetful(ctx: Annotated[TenantContext, personal]) -> dict[str, bool]:
        return {"done": True}  # nothing evaluates READ

    for each in (router, on_router, wrong):
        h.client.app.include_router(each, prefix=API_PREFIX)  # type: ignore[attr-defined]


def get(h: Harness, path: str, user: str | None = "user_admin") -> Any:
    return h.client.get(f"{API_PREFIX}{path}", headers={} if user is None else h.login(user))


def problem_of(response: Any) -> dict[str, Any]:
    body: dict[str, Any] = response.json()
    body.pop("request_id")
    return body


@pytest.mark.parametrize("path", ["/probe", "/router-probe", "/orgs/org_a/probe"])
def test_a_route_closed_by_a_flag_that_is_off_is_answered_as_a_path_that_does_not_exist(h: Harness, path: str) -> None:
    missing = get(h, "/no-such-path")
    closed = get(h, path)
    assert (missing.status_code, closed.status_code) == (404, 404)
    assert problem_of(closed) == problem_of(missing)
    assert closed.headers["content-type"] == missing.headers["content-type"]


@pytest.mark.parametrize("path", ["/probe", "/router-probe", "/orgs/org_a/probe"])
def test_while_the_flag_is_on_the_route_answers(h: Harness, path: str) -> None:
    turn(h, on=True)
    response = get(h, path)
    assert response.status_code == 200, response.text


@pytest.mark.parametrize("on", [False, True])
def test_a_request_without_a_session_is_refused_before_the_flag_is_read(h: Harness, on: bool) -> None:
    turn(h, on=on)
    for path in ("/probe", "/orgs/org_a/probe"):
        assert get(h, path, user=None).status_code == 401


def test_a_closed_route_does_not_hide_that_its_path_exists(h: Harness) -> None:
    """What the guide says under "Close a route": without a session it answers 401, and FastAPI answers a body it cannot
    read, and a method the path does not have, before any check. A path that does not exist answers 404 to each."""
    auth, requires_flag = h.container.identity.auth, h.container.kernel.requires_flag
    router = APIRouter(dependencies=[Depends(auth.authenticate)])

    @router.post("/closed-post", dependencies=[requires(READ), requires_flag(FLAG, auth.personal)])
    def closed_post(body: dict[str, str], ctx: Annotated[TenantContext, Depends(auth.personal)]) -> dict[str, bool]:
        authorize(ctx, READ)
        return {"done": True}

    h.client.app.include_router(router, prefix=API_PREFIX)  # type: ignore[attr-defined]
    as_json = {"Content-Type": "application/json"}
    readable: dict[str, Any] = {"json": {"name": "x"}, "headers": h.login("user_admin")}
    assert h.client.post(f"{API_PREFIX}/closed-post", **readable).status_code == 404  # closed, the flag being off

    requests: list[tuple[str, str, dict[str, Any], int]] = [
        ("POST", "/closed-post", {"json": {"name": "x"}}, 401),  # no session
        ("POST", "/closed-post", {"content": b'{"name":', "headers": as_json}, 422),
        ("POST", "/closed-post", {"content": b'{"name": "\xff"}', "headers": as_json}, 400),
        ("DELETE", "/closed-post", {}, 405),
    ]
    for method, path, request, status in requests:
        closed = h.client.request(method, f"{API_PREFIX}{path}", **request)
        missing = h.client.request(method, f"{API_PREFIX}/no-such-path", **request)
        assert (closed.status_code, missing.status_code) == (status, 404), (method, request)


def test_a_caller_who_is_no_member_of_the_organization_is_told_so_before_the_flag(h: Harness) -> None:
    turn(h, on=True)
    response = get(h, "/orgs/org_a/probe", user="user_outsider")
    assert (response.status_code, response.json()["detail"]) == (404, "The requested resource was not found.")


def audit_entries(h: Harness) -> list[tuple[Any, ...]]:
    return superuser_query(
        h.database_url, "SELECT action, outcome FROM app.audit_log WHERE target_type = 'probe' ORDER BY id"
    )


@pytest.mark.parametrize("on", [False, True])
def test_a_caller_the_permission_refuses_is_refused_and_recorded_as_without_a_flag(h: Harness, on: bool) -> None:
    turn(h, on=on)
    response = get(h, "/orgs/org_a/probe", user="user_member")
    assert (response.status_code, response.json()["code"]) == (403, "FORBIDDEN")
    assert audit_entries(h) == [("probe:run", "denied")]


def test_the_flag_never_grants_what_the_permission_does_not(h: Harness) -> None:
    get(h, "/orgs/org_a/probe")  # mirrors the organization
    turn(h, on=True, organization="org_a")
    assert get(h, "/orgs/org_a/probe").status_code == 200
    assert get(h, "/orgs/org_a/probe", user="user_member").status_code == 403


def test_a_route_that_is_off_runs_nothing(h: Harness) -> None:
    assert get(h, "/orgs/org_a/probe").status_code == 404
    assert audit_entries(h) == []


@pytest.fixture
def rule_reads(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every statement any connection sends that reads the rules."""
    sent: list[str] = []
    execute = psycopg.Connection.execute

    def recording(self: psycopg.Connection, query: Any, params: Any = None, **kwargs: Any) -> Any:
        if "FROM app.feature_flag_rules" in str(query):
            sent.append(str(query))
        return execute(self, query, params, **kwargs)

    monkeypatch.setattr(psycopg.Connection, "execute", recording)
    return sent


def test_the_rules_are_read_once_however_many_questions_a_request_asks(h: Harness, rule_reads: list[str]) -> None:
    turn(h, on=True)
    rule_reads.clear()
    response = get(h, "/probe")
    assert response.json() == {"asked": [True, True], "public": {FLAG.key: True}}
    assert len(rule_reads) == 1


@pytest.mark.parametrize("path", ["/undeclared-probe", "/operator-probe", "/orgs/org_a/wrong-context"])
def test_a_route_that_misuses_requires_flag_fails_before_the_flag_is_read(
    h: Harness, path: str, rule_reads: list[str]
) -> None:
    turn(h, on=True)
    rule_reads.clear()
    response = get(h, path)
    assert (response.status_code, response.json()["code"]) == (500, "INTERNAL_ERROR")
    assert rule_reads == []


def test_the_flags_check_of_the_permission_does_not_count_as_the_use_cases(h: Harness) -> None:
    """A route whose use case never evaluates its permission still fails (TEN-02): the flag's look at it is not one."""
    turn(h, on=True)
    assert get(h, "/forgetful-probe").status_code == 500


def test_the_route_manifest_reports_a_route_closed_by_a_flag_that_declares_no_requires(h: Harness) -> None:
    """The kernel's check of every route (test_platform.py): a flag is no declaration of what authorizes one."""
    undeclared = [p for p in authorization_problems(h.client.app) if "authorization requirements, not one" in p]
    assert undeclared == ["GET /api/v1/undeclared-probe: declares 0 authorization requirements, not one"]
