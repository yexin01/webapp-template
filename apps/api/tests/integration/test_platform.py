"""Cross-cutting behavior: route manifest, error contract, limits, resilience,
telemetry leakage, identity webhooks, and migration safety."""

from __future__ import annotations

import base64
import json
import logging
import re
import time
import uuid
from collections import Counter
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fastapi import APIRouter
from fastapi.routing import APIRoute
from starlette.routing import compile_path
from svix.webhooks import Webhook

from app.bootstrap import declarations, registered_permissions
from app.kernel.authorization import Access, Permission
from app.kernel.http.auth import Requires
from app.kernel.infrastructure import migrations
from app.kernel.infrastructure.observability import JsonFormatter
from app.kernel.tenancy import Role
from app.modules.identity.adapters.clerk import ClerkWebhookVerifier
from app.modules.identity.domain import ExternalMembership
from tests.api_surface import SURFACE
from tests.conftest import Harness, superuser_query
from tests.waiting import wait_until

pytestmark = pytest.mark.db

PUBLIC_ROUTES = {
    ("GET", "/api/v1/health"),
    ("GET", "/api/v1/ready"),
    ("GET", "/api/v1/openapi.json"),
    # Authenticated by webhook signature on the raw body instead of a session.
    ("POST", "/api/v1/webhooks/stripe"),  # pack:stripe
    ("POST", "/api/v1/webhooks/clerk"),
    # The browser's CSP violation reports: no session is read, and nothing is stored (kernel/http/csp_reports.py).
    ("POST", "/api/v1/csp-reports"),
    # pack:files:start
    # The local store of mock mode: the signed token in the query says what a request may do (test_files_api).
    ("PUT", "/api/v1/file-store"),
    ("GET", "/api/v1/file-store"),
    # pack:files:end
}
# Authenticated by a bearer secret of its own (CRON_SECRET), not a session, and hidden from the
# contract; test_outbox_jobs checks that it refuses a missing or wrong secret.
SECRET_AUTHENTICATED_ROUTES = {("GET", "/api/v1/jobs/{name}")}

Discovered = tuple[str, str, APIRoute, tuple[Any, ...]]


def _api_routes(routes: list[Any], prefix: str = "", inherited: tuple[Any, ...] = ()) -> list[Discovered]:
    """Every ``APIRoute`` of the app, hidden ones included, as (method, full path, route, include dependencies).

    FastAPI 0.143 keeps an included router as one ``_IncludedRouter`` (``original_router`` plus an
    include context with the prefix and dependencies); a ``Mount``, or older FastAPI versions, expose
    ``routes`` instead.
    """
    found: list[Discovered] = []
    for route in routes:
        if isinstance(route, APIRoute):
            found += [(method, prefix + route.path_format, route, inherited) for method in sorted(route.methods)]
        elif (included := getattr(route, "original_router", None)) is not None:
            context = route.include_context
            found += _api_routes(included.routes, prefix + context.prefix, inherited + tuple(context.dependencies))
        elif (nested := getattr(route, "routes", None)) is not None:
            found += _api_routes(list(nested), prefix + getattr(route, "path", ""), inherited)
    return found


def _requires_auth(dependant: Any, authenticate: Any) -> bool:
    return any(d.call is authenticate or _requires_auth(d, authenticate) for d in dependant.dependencies)


def unprotected_routes(app: Any, authenticate: Any) -> list[tuple[str, str]]:
    """Routes neither allowlisted nor depending on ``authenticate``, directly, through another
    dependency, or through the include that added them."""
    allowlisted = PUBLIC_ROUTES | SECRET_AUTHENTICATED_ROUTES
    return sorted(
        (method, path)
        for method, path, route, inherited in _api_routes(list(app.routes))
        if (method, path) not in allowlisted
        and not _requires_auth(route.dependant, authenticate)
        and not any(getattr(d, "dependency", None) is authenticate for d in inherited)
    )


def unreachable_routes(routes: list[Any]) -> list[str]:
    """The routes no request reaches: an earlier route of the same method matches their path first. FastAPI serves
    the first match and says nothing, and the OpenAPI document describes the last of two routes of one path."""
    earlier: list[tuple[str, re.Pattern[str], str]] = []
    found = []
    for method, path, _, _ in _api_routes(routes):
        sample = re.sub(r"\{[^}]*\}", "0", path)
        if match := next((known for seen, pattern, known in earlier if seen == method and pattern.match(sample)), None):
            found.append(f"{method} {path} is never reached: {method} {match} is matched first")
        earlier.append((method, compile_path(path)[0], path))
    return found


def test_no_route_hides_another(harness: Harness) -> None:
    assert unreachable_routes(list(harness.client.app.routes)) == []  # type: ignore[attr-defined]


def test_the_hidden_route_check_reports_a_duplicate_and_a_path_behind_a_parameter(harness: Harness) -> None:
    app = harness.client.app
    router = APIRouter(prefix="/api/v1/probe-things")
    router.add_api_route("", lambda: None, methods=["GET"])
    router.add_api_route("/{thing_id}", lambda thing_id: None, methods=["GET"])
    router.add_api_route("/mine", lambda: None, methods=["GET"])
    router.add_api_route("/mine", lambda: None, methods=["POST"])  # reached: no other POST matches it
    app.include_router(router)  # type: ignore[attr-defined]
    again = APIRouter(prefix="/api/v1/probe-things")
    again.add_api_route("", lambda: None, methods=["GET"])
    app.include_router(again)  # type: ignore[attr-defined]

    assert unreachable_routes(list(app.routes)) == [  # type: ignore[attr-defined]
        "GET /api/v1/probe-things/mine is never reached: GET /api/v1/probe-things/{thing_id} is matched first",
        "GET /api/v1/probe-things is never reached: GET /api/v1/probe-things is matched first",
    ]


def test_route_manifest_every_route_declares_authentication(harness: Harness) -> None:
    """TEN-02: every route is authenticated unless explicitly allowlisted, checked on the routes the
    app serves (not on an anonymous probe, which a route refusing an empty header would also pass)."""
    app = harness.client.app
    discovered = {(method, path) for method, path, _, _ in _api_routes(list(app.routes))}  # type: ignore[attr-defined]
    operations = {(m.upper(), p) for p, ops in app.openapi()["paths"].items() for m in ops}  # type: ignore[attr-defined]
    assert len(operations) >= SURFACE["operations"] - 4  # 20 in the complete template (tests/api_surface.py)
    assert operations <= discovered, "route discovery missed operations of the contract"
    assert discovered >= SECRET_AUTHENTICATED_ROUTES, "route discovery missed routes hidden from the contract"
    assert unprotected_routes(app, harness.container.identity.auth.authenticate) == []


def test_the_route_manifest_reports_a_route_that_skips_authentication(harness: Harness) -> None:
    """The check itself: a route that only looks for an Authorization header (an anonymous probe gets
    401, yet any token is accepted), or one hidden from the contract, is reported."""
    from fastapi import APIRouter, Request

    from app.kernel.errors import AuthenticationError

    router = APIRouter()

    @router.get("/manifest-probe/header-only")
    def header_only(request: Request) -> dict[str, str]:
        if not request.headers.get("authorization"):
            raise AuthenticationError()
        return {"data": "any token works"}

    @router.get("/manifest-probe/hidden", include_in_schema=False)
    def hidden() -> dict[str, str]:
        return {"data": "anyone"}

    app = harness.client.app
    app.include_router(router, prefix="/api/v1")  # type: ignore[attr-defined]
    assert unprotected_routes(app, harness.container.identity.auth.authenticate) == [
        ("GET", "/api/v1/manifest-probe/header-only"),
        ("GET", "/api/v1/manifest-probe/hidden"),
    ]


def _declarations(dependant: Any) -> list[Permission | Access]:
    found: list[Permission | Access] = []
    for dependency in dependant.dependencies:
        if isinstance(dependency.call, Requires):
            found.append(dependency.call.requirement)
        found += _declarations(dependency)
    return found


def authorization_problems(app: Any) -> list[str]:
    """Routes that do not declare, exactly once, what authorizes them (TEN-02).

    The declaration is ``requires(...)`` in the route's ``dependencies``: a permission a module
    registers in its domain (``registered_permissions``, the list startup checks every declaration
    against), or an ``Access`` kind for a route no permission governs. An access kind must fit the
    path: ``ANY_MEMBER`` names an organization in it, the others do not.
    """
    registered = registered_permissions()
    problems = []
    allowlisted = PUBLIC_ROUTES | SECRET_AUTHENTICATED_ROUTES
    for method, path, route, _ in _api_routes(list(app.routes)):
        if (method, path) in allowlisted:
            continue
        declared = _declarations(route.dependant)
        if len(declared) != 1:
            problems.append(f"{method} {path}: declares {len(declared)} authorization requirements, not one")
            continue
        [requirement] = declared
        if isinstance(requirement, Permission):
            if requirement not in registered:
                problems.append(f"{method} {path}: {requirement.name} is not a permission a module registers")
        elif (requirement is Access.ANY_MEMBER) != ("{org_id}" in path):
            problems.append(f"{method} {path}: {requirement.value!r} does not fit the path")
    return sorted(problems)


def test_route_manifest_every_route_declares_what_authorizes_it(harness: Harness) -> None:
    """TEN-02: not only authentication. Each route says which permission, or which kind of access,
    it needs, and a permission it names is evaluated while the route runs (see test_authorization)."""
    app = harness.client.app
    assert authorization_problems(app) == []
    declared = [d for _, _, route, _ in _api_routes(list(app.routes)) for d in _declarations(route.dependant)]  # type: ignore[attr-defined]
    kinds = {
        Access.OWN_ACCOUNT,
        Access.OPERATOR,
        Access.ANY_MEMBER,  # pack:stripe
    }
    assert kinds <= set(declared)
    # The permissions the routes declare, at least: the core's projects (read, create, delete), and each pack's.
    permissions = [
        3,
        1,  # pack:llm
        2,  # pack:stripe
        2,  # pack:import-export
    ]
    assert len({d for d in declared if isinstance(d, Permission)}) >= sum(permissions)


def test_startup_reads_what_every_route_the_app_serves_declares(harness: Harness) -> None:
    """TEN-02 at startup: ``build_container`` refuses a permission no module registers, reading what each route of the
    contributions declares, through the includes that added it too (the modules' and those of the parts built from them:
    ``declarations``). On the routes the app serves, that is exactly what this manifest finds on each route itself: no
    declaration goes unseen at startup, and none comes from an include, since a route declares its requirement itself.
    The routes startup does not read (health, jobs) declare nothing."""
    app = harness.client.app
    served = Counter(
        (f"{method} {path}", requirement)
        for method, path, route, _ in _api_routes(list(app.routes))  # type: ignore[attr-defined]
        for requirement in _declarations(route.dependant)
    )
    read = declarations(harness.container.contributions())
    by_routes = Counter(read)
    by_routes -= Counter(item for item in read if item[0].startswith("agent tool "))  # pack:mcp
    by_routes -= Counter(item for item in read if item[0].startswith(("agent resource ", "agent prompt ")))  # pack:mcp
    by_routes -= Counter(item for item in read if item[0].startswith("model tool "))  # pack:assistant
    by_routes -= Counter(item for item in read if item[0].startswith("search source "))  # pack:app-search
    by_routes -= Counter(item for item in read if item[0].startswith("first step "))  # pack:first-steps
    by_routes -= Counter(item for item in read if item[0].startswith("row format "))  # pack:import-export
    assert by_routes == served
    permissions = {requirement for _, requirement in read if isinstance(requirement, Permission)}
    assert len(permissions) >= SURFACE["permissions"] - 1  # 5 in the complete template (tests/api_surface.py)
    assert permissions <= registered_permissions()


def test_the_route_manifest_reports_a_route_without_a_valid_authorization_declaration(harness: Harness) -> None:
    """A route that authenticates, resolves its context, and even calls ``authorize``, but declares nothing
    for the manifest, declares two things, declares a permission no module registers, or an access kind
    that does not fit its path."""
    from fastapi import APIRouter, Depends

    from app.kernel.http.auth import requires
    from app.modules.projects.domain import PROJECT_READ

    auth = harness.container.identity.auth
    unregistered = Permission("thing:do", personal=True)
    router = APIRouter(dependencies=[Depends(auth.authenticate)])

    @router.get("/manifest-probe/none")
    def none() -> dict[str, str]:
        return {}

    @router.get("/manifest-probe/two", dependencies=[requires(PROJECT_READ), requires(Access.OWN_ACCOUNT)])
    def two() -> dict[str, str]:
        return {}

    @router.get("/manifest-probe/unregistered", dependencies=[requires(unregistered)])
    def unknown_permission() -> dict[str, str]:
        return {}

    @router.get("/manifest-probe/orgs/{org_id}/own", dependencies=[requires(Access.OWN_ACCOUNT)])
    def own_in_org(org_id: str) -> dict[str, str]:
        return {}

    @router.get("/manifest-probe/member", dependencies=[requires(Access.ANY_MEMBER)])
    def member_without_org() -> dict[str, str]:
        return {}

    @router.get("/manifest-probe/ok", dependencies=[requires(PROJECT_READ)])
    def declared_ok() -> dict[str, str]:
        return {}

    app = harness.client.app
    app.include_router(router, prefix="/api/v1")  # type: ignore[attr-defined]
    assert authorization_problems(app) == [
        "GET /api/v1/manifest-probe/member: 'any member' does not fit the path",
        "GET /api/v1/manifest-probe/none: declares 0 authorization requirements, not one",
        "GET /api/v1/manifest-probe/orgs/{org_id}/own: 'own account' does not fit the path",
        "GET /api/v1/manifest-probe/two: declares 2 authorization requirements, not one",
        "GET /api/v1/manifest-probe/unregistered: thing:do is not a permission a module registers",
    ]


def test_unauthenticated_probe_of_every_protected_route(harness: Harness) -> None:
    probed = []
    for path, ops in harness.client.app.openapi()["paths"].items():  # type: ignore[attr-defined]
        for method in ops:
            if (method.upper(), path) in PUBLIC_ROUTES:
                continue
            probe = path.replace("{org_id}", "org_probe").replace(
                "{project_id}", "00000000-0000-4000-8000-000000000000"
            )
            r = harness.client.request(method.upper(), probe, json={})
            assert r.status_code == 401, (method, path, r.status_code)
            probed.append((method, path))
    assert probed, "no protected route was probed: the loop checked nothing"


def test_error_contract_and_security_headers(harness: Harness) -> None:
    r = harness.client.get("/api/v1/does-not-exist", headers={"X-Request-ID": "req-test-12345"})
    assert r.status_code == 404
    assert r.headers["content-type"] == "application/problem+json"
    body = r.json()
    assert set(body) >= {"type", "title", "status", "code", "detail", "request_id"}
    assert body["request_id"] == "req-test-12345"
    assert r.headers["x-request-id"] == "req-test-12345"
    for header in ("x-content-type-options", "x-frame-options", "content-security-policy", "cache-control"):
        assert header in r.headers


def test_malicious_request_id_replaced(harness: Harness) -> None:
    r = harness.client.get("/api/v1/health", headers={"X-Request-ID": "<script>alert(1)</script>"})
    assert "<" not in r.headers["x-request-id"]


def test_body_size_limit(make_harness: Any) -> None:
    h = make_harness({"max_request_body_bytes": 2048})
    headers = h.login("user_a")
    r = h.client.post("/api/v1/projects", content=b"x" * 4096, headers={**headers, "Content-Type": "application/json"})
    assert r.status_code == 413
    assert r.json()["code"] == "PAYLOAD_TOO_LARGE"


def test_body_size_limit_without_content_length(make_harness: Any) -> None:
    """A chunked body has no Content-Length; the streaming count still answers 413."""
    h = make_harness({"max_request_body_bytes": 2048})

    def chunks() -> Any:
        for _ in range(4):
            yield b"x" * 1024

    headers = {**h.login("user_a"), "Content-Type": "application/json"}
    r = h.client.post("/api/v1/projects", content=chunks(), headers=headers)
    assert "content-length" not in {k.lower() for k in r.request.headers}
    assert r.status_code == 413
    assert r.json()["code"] == "PAYLOAD_TOO_LARGE"


class ExplodingDirectory:
    """A membership directory whose read raises ``message``, as a bug in an adapter would."""

    def __init__(self, message: str) -> None:
        self.message = message

    def list_user_memberships(self, external_user_id: str) -> Any:
        raise RuntimeError(self.message)


# An organization the membership mirror does not hold: resolving it reads the directory.
UNKNOWN_ORGANIZATION_PROJECTS = "/api/v1/orgs/org_unread/projects"


def test_unhandled_errors_are_sanitized(make_harness: Any) -> None:
    h = make_harness(directory=ExplodingDirectory("secret detail sk_test_LEAKCANARY0000 at /internal/path"))
    r = h.client.get(UNKNOWN_ORGANIZATION_PROJECTS, headers=h.login("user_a"))
    assert r.status_code == 500
    assert r.json()["code"] == "INTERNAL_ERROR"
    assert "LEAKCANARY" not in r.text
    assert "internal" not in r.text
    # Correlated like every other response (OBS-05), with the security headers.
    assert r.json()["request_id"] == r.headers["x-request-id"]
    assert r.headers["x-content-type-options"] == "nosniff"


def test_unhandled_error_message_never_reaches_the_logs(make_harness: Any, capsys: pytest.CaptureFixture[str]) -> None:
    """The raw exception message stays out of the application's log lines; only its type is logged."""
    import logging

    from app.kernel.infrastructure.observability import JsonFormatter

    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.addHandler(handler)
    try:
        h = make_harness(directory=ExplodingDirectory("detail sk_test_LEAKCANARY0000 alice@example.com"))
        r = h.client.get(UNKNOWN_ORGANIZATION_PROJECTS, headers=h.login("user_a"))
    finally:
        root.removeHandler(handler)
    assert r.status_code == 500
    captured = capsys.readouterr()
    assert "LEAKCANARY" not in captured.out + captured.err
    assert '"exc_type": "RuntimeError"' in captured.err


def test_pagination_is_bounded_and_cursor_based(harness: Harness) -> None:
    headers = harness.login("user_a")
    for i in range(5):
        harness.client.post("/api/v1/projects", json={"name": f"p{i}"}, headers=headers)
    first = harness.client.get("/api/v1/projects?limit=2", headers=headers).json()
    assert len(first["items"]) == 2
    assert first["next_cursor"]
    second = harness.client.get(f"/api/v1/projects?limit=2&cursor={first['next_cursor']}", headers=headers).json()
    assert {p["id"] for p in first["items"]}.isdisjoint({p["id"] for p in second["items"]})
    assert harness.client.get("/api/v1/projects?limit=1000", headers=headers).status_code == 422
    assert harness.client.get("/api/v1/projects?cursor=!!!", headers=headers).status_code == 400


def test_project_name_validation(harness: Harness) -> None:
    headers = harness.login("user_a")
    for name in ("", "   ", "x" * 121):
        assert harness.client.post("/api/v1/projects", json={"name": name}, headers=headers).status_code in (400, 422)


def test_text_with_a_nul_character_is_invalid_input_not_a_server_error(harness: Harness) -> None:
    """PostgreSQL text cannot hold U+0000, so every input model refuses it (API-02)."""
    headers = harness.login("user_a")
    harness.directory.set("user_a", [ExternalMembership("org_nul", Role.ADMIN)])
    for path in ("/api/v1/projects", "/api/v1/orgs/org_nul/projects"):
        response = harness.client.post(path, json={"name": "a\u0000b"}, headers=headers)
        assert response.status_code == 422, path
        assert response.json()["code"] == "VALIDATION_FAILED"
        assert "a\\u0000b" not in response.text  # the submitted value is never echoed (JSON escapes NUL)


def test_a_body_of_many_unknown_keys_is_refused_as_one_error(harness: Harness) -> None:
    """Each unknown key would be a validation error of its own, and building them for a body within the
    size limit costs many times its size in memory. Past what a response lists, the body is refused as
    a whole, with one error (§15.3)."""
    headers = {**harness.login("user_a"), "Content-Type": "application/json"}
    body = '{"name":"x",' + ",".join(f'"k{i}":0' for i in range(20_000)) + "}"
    response = harness.client.post("/api/v1/projects", content=body, headers=headers)
    assert response.status_code == 422
    problem = response.json()
    assert problem["code"] == "VALIDATION_FAILED"
    assert [(error["loc"], error["type"]) for error in problem["errors"]] == [(["body"], "value_error")]
    assert "Too many unknown fields." in problem["errors"][0]["msg"]
    assert "errors_truncated" not in problem


def test_a_validation_response_lists_at_most_20_errors(harness: Harness) -> None:
    """A body can fail in more ways than a response lists: it copies the first 20 errors, and says
    that there were more."""
    headers = {**harness.login("user_a"), "Content-Type": "application/json"}
    body = "{" + ",".join(f'"k{i}":0' for i in range(20)) + "}"  # 20 unknown keys and no name: 21 errors
    problem = harness.client.post("/api/v1/projects", content=body, headers=headers).json()
    assert problem["code"] == "VALIDATION_FAILED"
    assert len(problem["errors"]) == 20
    assert problem["errors_truncated"] is True
    one = harness.client.post("/api/v1/projects", json={"name": ""}, headers=headers).json()
    assert len(one["errors"]) == 1
    assert "errors_truncated" not in one


def test_the_contract_declares_the_validation_problem_the_api_returns(harness: Harness) -> None:
    """DEC-007: the OpenAPI document is the frontend's source of truth, so its 422 is the problem body
    with field errors that the API sends, under the content type it sends it with, not FastAPI's default
    {"detail": [...]} as application/json."""
    from app.kernel.http.schemas import ValidationProblem

    document = harness.client.app.openapi()  # type: ignore[attr-defined]
    declared = [
        operation["responses"]["422"]["content"]["application/problem+json"]["schema"]
        for path_item in document["paths"].values()
        for operation in path_item.values()
        if "422" in operation["responses"]
    ]
    assert len(declared) >= SURFACE["declares_422"]  # 10 in the complete template (tests/api_surface.py)
    assert all(schema == {"$ref": "#/components/schemas/ValidationProblem"} for schema in declared)
    schemas = document["components"]["schemas"]
    assert "HTTPValidationError" not in schemas
    assert "ValidationError" not in schemas
    assert set(schemas["ValidationProblem"]["required"]) == {
        "type",
        "title",
        "status",
        "code",
        "detail",
        "request_id",
        "errors",
    }
    headers = {**harness.login("user_a"), "Content-Type": "application/json"}
    truncated = "{" + ",".join(f'"k{i}":0' for i in range(20)) + "}"
    refused_whole = '{"name":"x",' + ",".join(f'"k{i}":0' for i in range(100)) + "}"
    for body in ('{"name": ""}', truncated, refused_whole):
        response = harness.client.post("/api/v1/projects", content=body, headers=headers)
        assert response.status_code == 422
        ValidationProblem.model_validate(response.json(), strict=True)


@pytest.mark.parametrize(
    ("method", "path", "allowed"),
    [
        ("PUT", "/api/v1/health", {"GET"}),
        # One route per method share these paths; Allow names the methods of all of them.
        ("PUT", "/api/v1/projects", {"GET", "POST"}),
        ("DELETE", "/api/v1/orgs/org_probe/projects", {"GET", "POST"}),
        ("PATCH", "/api/v1/projects/00000000-0000-4000-8000-000000000000", {"DELETE"}),
    ],
)
def test_method_not_allowed_names_the_allowed_methods(
    harness: Harness, method: str, path: str, allowed: set[str]
) -> None:
    """RFC 9110 §15.5.6: a 405 carries Allow, listing every method the target resource supports."""
    response = harness.client.request(method, path)
    assert response.status_code == 405
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["code"] == "METHOD_NOT_ALLOWED"
    assert {m.strip() for m in response.headers["allow"].split(",")} == allowed


def test_deeply_nested_input_is_invalid_not_a_server_error(harness: Harness) -> None:
    headers = harness.login("user_a")
    body = '{"name": ' + "[" * 900 + "]" * 900 + "}"  # deep, yet within what the JSON parser accepts
    response = harness.client.post(
        "/api/v1/projects", content=body, headers={**headers, "Content-Type": "application/json"}
    )
    assert response.status_code == 422


# -- Resilience -----------------------------------------------------------------


def test_readiness_reports_database_unavailable(make_harness: Any) -> None:
    from app.kernel.infrastructure.db import Database

    dead = Database(
        "postgresql://u:p@127.0.0.1:1/x",
        api_pool_size=1,
        worker_pool_size=1,
        connect_timeout=1,
        statement_timeout_ms=1000,
    )
    h = make_harness(database=dead)
    assert h.client.get("/api/v1/health").status_code == 200
    r = h.client.get("/api/v1/ready")
    assert r.status_code == 503
    assert r.json() == {"status": "not_ready", "checks": {"database": "unavailable"}}
    r = h.client.get("/api/v1/me", headers=h.login("user_a"))
    assert r.status_code == 503
    assert "127.0.0.1" not in r.text


# Only a broken product comes near these: a right one answers as soon as nothing holds it, so a slow machine has the
# whole of them to spare. One that waits for a request thread, or for what a test holds back, waits for good.
NEVER_ANSWERS_SECONDS = 30.0
GIVE_UP_SECONDS = 60.0


@asynccontextmanager
async def no_request_thread_free() -> AsyncIterator[None]:
    """Takes every request thread that is free (a place of AnyIO's default limiter), starting none, until the block
    ends: whatever needs one meanwhile waits for it, however long that is."""
    import anyio

    threads = anyio.to_thread.current_default_thread_limiter()
    takers = [object() for _ in range(int(threads.available_tokens))]
    for taker in takers:
        await threads.acquire_on_behalf_of(taker)
    try:
        yield
    finally:
        for taker in takers:
            threads.release_on_behalf_of(taker)


def test_a_readiness_flood_holds_one_thread_and_liveness_stays_fast(make_harness: Any) -> None:
    """API-06: concurrent /ready calls share one database check per instance, so a flood of them
    (anonymous, during an outage) holds at most one thread, and /health never waits for a thread.

    The first check is held back until the test has looked, with every caller waiting for it: nothing asserted here
    depends on how long anything takes."""
    import threading

    import anyio
    import httpx

    from app.kernel.errors import DependencyUnavailableError
    from app.kernel.infrastructure.db import REQUEST_THREADS, Database
    from tests.integration.test_request_admission import silent_database

    callers = REQUEST_THREADS + 5
    checks = 0
    lock = threading.Lock()
    checking, go_on = threading.Event(), threading.Event()
    statuses: list[tuple[int, Any]] = []
    with silent_database() as url:
        database = Database(url, api_pool_size=5, worker_pool_size=3, connect_timeout=1.0, statement_timeout_ms=1000)
        transaction = database.transaction

        @contextmanager
        def counted(role: str, context: Any) -> Iterator[Any]:
            nonlocal checks
            with lock:
                checks += 1
                first = checks == 1
            if not first:  # only a product that does not share the check: fail it at once, so the flood ends and counts
                raise DependencyUnavailableError()
            checking.set()
            go_on.wait(GIVE_UP_SECONDS)
            with transaction(role, context) as conn:  # the database never answers: the connect timeout ends this
                yield conn

        database.transaction = counted  # type: ignore[method-assign]
        h = make_harness(database=database)

        async def main() -> tuple[int, int | None, int]:
            threads = anyio.to_thread.current_default_thread_limiter()
            threads.total_tokens = REQUEST_THREADS  # as at startup
            transport = httpx.ASGITransport(app=h.client.app)
            async with httpx.AsyncClient(transport=transport, base_url="http://api.test") as client:

                async def ready() -> None:
                    response = await client.get("/api/v1/ready")
                    statuses.append((response.status_code, response.json()))

                health = None
                with anyio.fail_after(GIVE_UP_SECONDS):
                    async with anyio.create_task_group() as tg:
                        try:
                            for _ in range(callers):
                                tg.start_soon(ready)
                            while not checking.is_set():
                                await anyio.sleep(0.01)
                            # Every caller has arrived, and waits. That holds while /ready awaits nothing before
                            # the shared check: a caller that first waited for something else would count as
                            # arrived here, and could start a second check once this one is let go.
                            await anyio.wait_all_tasks_blocked()
                            held_by_the_flood = int(threads.borrowed_tokens)
                            with anyio.move_on_after(NEVER_ANSWERS_SECONDS):
                                async with no_request_thread_free():
                                    health = (await client.get("/api/v1/health")).status_code
                            answered_meanwhile = len(statuses)
                        finally:
                            go_on.set()
                return held_by_the_flood, health, answered_meanwhile

        held_by_the_flood, health, answered_meanwhile = anyio.run(main)
    assert checks == 1, f"{checks} checks of the database for {callers} callers"
    assert held_by_the_flood == 0, f"the flood holds {held_by_the_flood} request threads"
    assert health == 200, "/health had no answer while the flood waited for its check and no request thread was free"
    assert answered_meanwhile == 0, f"{answered_meanwhile} /ready calls answered while the only check was still held"
    not_ready = {"status": "not_ready", "checks": {"database": "unavailable"}}
    assert statuses == [(503, not_ready)] * callers


def get_while_every_request_thread_is_busy(app: Any, path: str) -> int:
    """The status of ``GET path`` while no request thread is free. They stay taken for as long as the request runs, so
    one that needs a request thread never answers, however long it is given."""
    import anyio
    import httpx

    async def main() -> int | None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://api.test") as client:
            with anyio.move_on_after(GIVE_UP_SECONDS):
                async with no_request_thread_free():
                    return (await client.get(path)).status_code
        return None

    status = anyio.run(main)
    assert status is not None, f"GET {path} had no answer while every request thread was busy: it waits for one"
    return status


def test_liveness_needs_no_thread(harness: Harness) -> None:
    """API-06: /health makes no dependency call, so it answers even when every request thread is
    busy, for example waiting for a database that stopped responding."""
    assert get_while_every_request_thread_is_busy(harness.client.app, "/api/v1/health") == 200


def test_readiness_checks_the_database_on_a_thread_of_its_own(make_harness: Any) -> None:
    """API-06: the database check needs a thread, but never one of the request threads, so /ready
    still answers when they are all busy, for example with threads waiting for connections."""
    # The check waits for its connection as long as the connect timeout: a busy machine can take more than the 5 s of
    # the default to open the first one, and /ready would then say 503.
    h = make_harness({"database_connect_timeout_seconds": 30})
    assert get_while_every_request_thread_is_busy(h.client.app, "/api/v1/ready") == 200


# -- Telemetry leakage (OBS-08) -------------------------------------------------


def test_logs_do_not_contain_tokens_or_bodies(harness: Harness, caplog: pytest.LogCaptureFixture) -> None:
    canary_token = harness.verifier.issue("user_a")
    secret_name = "sk_test_NAMECANARY12345 owner@example.com"
    with caplog.at_level(logging.DEBUG):
        harness.client.post(
            "/api/v1/projects?token=" + canary_token,
            json={"name": secret_name},
            headers={"Authorization": f"Bearer {canary_token}", "Cookie": "__session=COOKIECANARY"},
        )
    formatter = JsonFormatter()
    rendered = "\n".join(formatter.format(r) for r in caplog.records)
    for canary in (canary_token, "NAMECANARY", "owner@example.com", "COOKIECANARY"):
        assert canary not in rendered


def test_analytics_events_are_allowlisted(harness: Harness) -> None:
    headers = harness.login("user_a")
    harness.client.post("/api/v1/projects", json={"name": "sk_test_PROPCANARY123 me@example.com"}, headers=headers)
    harness.container.kernel.analytics.capture(uuid.uuid4(), "custom_event", {"email": "x@example.com"})
    serialized = json.dumps(harness.analytics.events)
    assert "PROPCANARY" not in serialized
    assert "example.com" not in serialized
    assert {e[1] for e in harness.analytics.events} <= {
        "project_created",
        "checkout_started",  # pack:stripe
        "billing_portal_opened",  # pack:stripe
        "llm_check_run",  # pack:llm
    }


# -- Clerk identity webhooks ----------------------------------------------------

SVIX_SECRET = "whsec_" + base64.b64encode(b"test-only-clerk-signing-secret!!").decode()


def clerk_send(
    h: Harness, event_type: str, data: dict[str, Any], msg_id: str | None = None, timestamp: int | None = None
) -> Any:
    payload = json.dumps({"type": event_type, "data": data, "object": "event"}).encode()
    msg_id = msg_id or f"msg_{time.time_ns()}"
    ts = int(time.time()) if timestamp is None else timestamp
    from datetime import UTC, datetime

    signature = Webhook(SVIX_SECRET).sign(msg_id, datetime.fromtimestamp(ts, UTC), payload.decode())
    headers = {
        "svix-id": msg_id,
        "svix-timestamp": str(ts),
        "svix-signature": signature,
        "content-type": "application/json",
    }
    return h.client.post("/api/v1/webhooks/clerk", content=payload, headers=headers)


@pytest.fixture
def clerk_harness(make_harness: Any) -> Harness:
    return make_harness(identity_webhook_verifier=ClerkWebhookVerifier(SVIX_SECRET))


def test_membership_webhook_resyncs_from_directory(clerk_harness: Harness) -> None:
    h = clerk_harness
    headers = h.login("user_m")
    h.directory.set("user_m", [ExternalMembership("org_hook", Role.MEMBER)])
    assert h.client.get("/api/v1/orgs/org_hook/projects", headers=headers).status_code == 200

    h.directory.set("user_m", [])  # removed in Clerk
    r = clerk_send(
        h,
        "organizationMembership.deleted",
        {"organization": {"id": "org_hook"}, "public_user_data": {"user_id": "user_m"}},
    )
    assert r.json()["status"] == "processed"
    # Access revoked immediately, without waiting for the staleness bound.
    assert h.client.get("/api/v1/orgs/org_hook/projects", headers=headers).status_code == 404


def test_out_of_order_membership_created_does_not_resurrect(clerk_harness: Harness) -> None:
    h = clerk_harness
    h.login("user_m")
    h.directory.set("user_m", [])
    clerk_send(
        h,
        "organizationMembership.created",
        {"organization": {"id": "org_hook"}, "public_user_data": {"user_id": "user_m"}},
    )
    assert superuser_query(h.database_url, "SELECT count(*) FROM app.organization_memberships") == [(0,)]


def test_org_deleted_revokes_all_memberships(clerk_harness: Harness) -> None:
    h = clerk_harness
    headers = h.login("user_m")
    h.directory.set("user_m", [ExternalMembership("org_gone", Role.ADMIN)])
    h.client.get("/api/v1/orgs/org_gone/projects", headers=headers)
    clerk_send(h, "organization.deleted", {"id": "org_gone", "deleted": True})
    assert h.client.get("/api/v1/orgs/org_gone/projects", headers=headers).status_code == 404


def test_a_refresh_that_read_the_directory_before_the_deletion_cannot_bring_the_organization_back(
    clerk_harness: Harness,
) -> None:
    """A refresh whose provider read predates organization.deleted still lists the organization. The soft delete
    stays, so the refresh adds no membership; otherwise the organization is readable again until the staleness
    bound."""
    h = clerk_harness
    headers = h.login("user_m")
    h.directory.set("user_m", [ExternalMembership("org_gone", Role.ADMIN)])
    assert h.client.get("/api/v1/orgs/org_gone/projects", headers=headers).status_code == 200
    clerk_send(h, "organization.deleted", {"id": "org_gone", "deleted": True})
    assert h.client.get("/api/v1/orgs/org_gone/projects", headers=headers).status_code == 404
    user_id = superuser_query(h.database_url, "SELECT id FROM app.users WHERE clerk_user_id = 'user_m'")[0][0]
    h.clock.advance(seconds=1)  # a read at least as recent as the last one applied
    h.container.identity.resolver.refresh_memberships(user_id, "user_m")  # the directory still lists the organization
    assert superuser_query(h.database_url, "SELECT count(*) FROM app.organization_memberships") == [(0,)]
    assert h.client.get("/api/v1/orgs/org_gone/projects", headers=headers).status_code == 404


def test_a_membership_row_left_in_a_deleted_organization_grants_nothing(clerk_harness: Harness) -> None:
    """Should a membership row ever be in a deleted organization (a refresh holds the organization, so one no longer
    leaves it there: test_membership_guards.py), the lookup ignores it (TEN-05)."""
    h = clerk_harness
    headers = h.login("user_m")
    h.directory.set("user_m", [ExternalMembership("org_gone", Role.ADMIN)])
    assert h.client.get("/api/v1/orgs/org_gone/projects", headers=headers).status_code == 200
    superuser_query(h.database_url, "UPDATE app.organizations SET deleted_at = now() WHERE clerk_org_id = 'org_gone'")
    assert superuser_query(h.database_url, "SELECT count(*) FROM app.organization_memberships") == [(1,)]
    assert h.client.get("/api/v1/orgs/org_gone/projects", headers=headers).status_code == 404


@pytest.mark.parametrize(
    "org", ["org_", "org_" + "a" * 65, "org_a-b", "org_abc.def", "ORG_abc", "organization"], ids=lambda v: v[:12]
)
def test_a_malformed_organization_identifier_is_not_found_without_asking_the_provider(
    harness: Harness, org: str
) -> None:
    """TEN-05: malformed identifiers are answered like unknown ones, and none of them costs a provider read."""
    headers = harness.login("user_m")
    assert harness.client.get("/api/v1/projects", headers=headers).status_code == 200  # the user exists
    calls = harness.directory.calls
    assert harness.client.get(f"/api/v1/orgs/{org}/projects", headers=headers).status_code == 404
    assert harness.directory.calls == calls
    # A well-formed organization the user is not in does ask, so the count above can move.
    assert harness.client.get("/api/v1/orgs/org_unknown/projects", headers=headers).status_code == 404
    assert harness.directory.calls == calls + 1


def test_clerk_webhook_forgery_and_duplicates(clerk_harness: Harness) -> None:
    h = clerk_harness
    payload = json.dumps({"type": "user.deleted", "data": {"id": "user_x"}}).encode()
    bad = {
        "svix-id": "msg_1",
        "svix-timestamp": str(int(time.time())),
        "svix-signature": "v1,AAAA",
        "content-type": "application/json",
    }
    assert h.client.post("/api/v1/webhooks/clerk", content=payload, headers=bad).status_code == 400
    assert h.client.post("/api/v1/webhooks/clerk", content=payload).status_code == 400
    # Malformed signature headers and non-UTF-8 bodies are rejected as unauthenticated, never a 500.
    for signature, body in (("v1", payload), ("v1,a,b", payload), ("v1,AAAA", b"\xff\xfe")):
        malformed = {**bad, "svix-signature": signature}
        assert h.client.post("/api/v1/webhooks/clerk", content=body, headers=malformed).status_code == 400
    first = clerk_send(h, "user.deleted", {"id": "user_x"}, msg_id="msg_same")
    second = clerk_send(h, "user.deleted", {"id": "user_x"}, msg_id="msg_same")
    assert first.json()["status"] == second.json()["status"] == "processed"


def test_a_clerk_webhook_signed_an_hour_ago_is_refused_and_leaves_no_trace(clerk_harness: Harness) -> None:
    """SEC-13: a captured, correctly signed delivery cannot be replayed later (the signature covers the timestamp).
    The refusal is a 400 and nothing is recorded, so the same message signed now is still processed."""
    h = clerk_harness
    stale = clerk_send(h, "user.deleted", {"id": "user_x"}, msg_id="msg_replay", timestamp=int(time.time()) - 3600)
    assert stale.status_code == 400
    assert stale.json()["code"] == "WEBHOOK_SIGNATURE_INVALID"
    assert superuser_query(h.database_url, "SELECT count(*) FROM app.identity_events") == [(0,)]
    fresh = clerk_send(h, "user.deleted", {"id": "user_x"}, msg_id="msg_replay")
    assert (fresh.status_code, fresh.json()["status"]) == (200, "processed")


# -- Migration safety -------------------------------------------------------------


def test_migrations_are_idempotent(db: str) -> None:
    assert migrations.migrate(db) == []


def test_modified_migration_is_detected(db: str, tmp_path: Path) -> None:
    for src in migrations.discover():
        (tmp_path / src.path.name).write_text(src.path.read_text() + "\n-- edited after apply\n")
    with pytest.raises(migrations.MigrationError, match="modified after being applied"):
        migrations.migrate(db, tmp_path)


def test_a_migration_numbered_before_an_applied_one_is_refused(db: str, tmp_path: Path) -> None:
    for src in migrations.discover():
        (tmp_path / src.path.name).write_text(src.path.read_text())
    (tmp_path / "20200101000000_late_branch.sql").write_text("SELECT 1;\n")
    with pytest.raises(migrations.MigrationError, match="numbered before"):
        migrations.migrate(db, tmp_path)


def test_concurrent_migration_runs_apply_each_migration_once(db: str, tmp_path: Path) -> None:
    """Three runs at once. The test holds the migration lock until all three wait for it, and holds the new migration
    back until all three wait again: they overlap however slowly each one starts."""
    import threading

    for src in migrations.discover():
        (tmp_path / src.path.name).write_text(src.path.read_text())
    (tmp_path / "29991231000000_concurrent.sql").write_text(
        # No limit on the wait for what the test holds: the runner sets one on a migration's waits.
        "SET LOCAL lock_timeout = 0; SELECT pg_advisory_xact_lock(hashtextextended('app_test_held_back', 0)); "
        "CREATE TABLE app.concurrent_probe (id int);\n"
    )
    results: list[list[str]] = []
    errors: list[BaseException] = []

    def run() -> None:
        try:
            results.append(migrations.migrate(db, tmp_path))
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    def waiting_on_a_lock(statement: str = "") -> int:
        query = (
            "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
            "AND wait_event = 'advisory' AND strpos(query, %s) > 0"
        )
        return int(superuser_query(db, query, (statement,))[0][0])

    threads = [threading.Thread(target=run, daemon=True) for _ in range(3)]
    try:
        with psycopg.connect(db) as held_back, psycopg.connect(db) as earlier_run:
            held_back.execute("SELECT pg_advisory_xact_lock(hashtextextended('app_test_held_back', 0))")
            earlier_run.execute(migrations._LOCK)
            for t in threads:
                t.start()
            wait_until(
                lambda: waiting_on_a_lock() == 3, "the runs did not wait for the migration lock", GIVE_UP_SECONDS
            )
            earlier_run.commit()  # each run now reads the ledger, before any of them applies the new migration
            wait_until(
                lambda: waiting_on_a_lock() == 3 and waiting_on_a_lock("app_test_held_back") > 0,
                "the runs did not meet at the new migration",
                GIVE_UP_SECONDS,
            )
            held_back.commit()
        for t in threads:
            t.join(GIVE_UP_SECONDS)
        assert not errors
        assert sorted(len(r) for r in results) == [0, 0, 1]
    finally:
        for t in threads:
            if t.ident is not None:  # started: it ends once the locks above are gone, before the clean-up
                t.join(GIVE_UP_SECONDS)
        superuser_query(db, "DROP TABLE IF EXISTS app.concurrent_probe")
        superuser_query(db, "DELETE FROM public.app_schema_migrations WHERE version = '29991231000000'")


SUPABASE_CLIENT_ROLES = ("anon", "authenticated", "service_role")
LEDGER_WRITES = "SELECT, INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER"


@contextmanager
def supabase_client_roles(url: str) -> Iterator[None]:
    """Supabase's three client roles, created if the server lacks them and dropped afterwards if this made them.

    Roles belong to the whole server, which other test sessions share, so a role that already exists is left alone.
    """
    made: list[str] = []
    for role in SUPABASE_CLIENT_ROLES:
        if not superuser_query(url, "SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)):
            try:
                superuser_query(url, f"CREATE ROLE {role} NOLOGIN")
                made.append(role)
            except (psycopg.errors.DuplicateObject, psycopg.errors.UniqueViolation):
                pass  # another session made it first
    try:
        yield
    finally:
        for role in made:
            superuser_query(url, f"DROP OWNED BY {role}")
            superuser_query(url, f"DROP ROLE IF EXISTS {role}")


def test_the_migration_ledger_is_private(db: str) -> None:
    """On Supabase, ``public`` is exposed through the Data API, and its tables start out granted to anon,
    authenticated, and service_role (which also bypasses row-level security). The ledger must not be."""
    assert superuser_query(
        db, "SELECT relrowsecurity FROM pg_class WHERE oid = 'public.app_schema_migrations'::regclass"
    ) == [(True,)]
    with supabase_client_roles(db):
        for role in SUPABASE_CLIENT_ROLES:  # what Supabase's default privileges give a new table in public
            superuser_query(db, f"GRANT ALL ON public.app_schema_migrations TO {role}")
        migrations.migrate(db)  # the ledger statements run on every migrate, so an existing ledger is fixed too
        for role in ("app_api", "app_worker", *SUPABASE_CLIENT_ROLES):
            privilege = f"SELECT has_table_privilege(%s, 'public.app_schema_migrations', '{LEDGER_WRITES}')"
            assert superuser_query(db, privilege, (role,)) == [(False,)], role
            read = "SELECT has_table_privilege(%s, 'public.app_schema_migrations', 'SELECT')"
            assert superuser_query(db, read, (role,)) == [(False,)], role


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://u:p@localhost/app",
        "postgresql://u:p@127.0.0.1:5432/app",
        "postgresql://u:p@[::1]/app",
        "postgresql:///app?host=/var/run/postgresql",
    ],
)
def test_local_database_urls_are_recognized(url: str) -> None:
    assert migrations.is_local_database(url)


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://u:p@db.example.com:5432/app",
        "postgresql://u:p@10.0.0.5/app",
        # libpq parameters override the URL's host.
        "postgresql://u:p@localhost/app?host=db.example.com",
        "postgresql://u:p@127.0.0.1/app?hostaddr=203.0.113.7",
        "postgresql://u:p@localhost,db.example.com/app",
        "postgresql://u:p@localhost/app?service=production",
        "not a connection string",
    ],
)
def test_non_local_database_urls_are_detected(url: str) -> None:
    assert not migrations.is_local_database(url)


def test_environment_overrides_count_for_locality(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PGHOST", "db.example.com")
    assert not migrations.is_local_database("postgresql:///app")


def test_development_commands_refuse_other_environments(monkeypatch: pytest.MonkeyPatch) -> None:
    from app import cli

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost/app")
    assert cli.main(["seed"]) == 1
    assert cli.main(["reset", "--yes"]) == 1


@pytest.mark.parametrize("url", ["postgresql://u:p@db.example.com:5432/app", "postgresql://u:p@10.0.0.5/app"])
def test_destructive_commands_refuse_non_local_targets(url: str) -> None:
    with pytest.raises(migrations.UnsafeTargetError):
        migrations.reset(url)
    with pytest.raises(migrations.UnsafeTargetError):
        migrations.seed(url)
