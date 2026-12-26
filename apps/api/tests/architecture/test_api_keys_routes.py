"""Which routes take an API key (KEY-02, T-40): the two project lists, and only a route that could.

A key is a second way into the API, so a route takes one only when it says so, and a route that comes to take one is a
change to this file. Before you add one, look at what it does with a key: it must be a read, it must spend no money
(no provider call), and it must say no more than the permission it declares lets its owner read.
"""

from __future__ import annotations

import inspect
from typing import Any

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.routing import APIRoute, iter_route_contexts

from app.bootstrap import build_container, create_app
from app.kernel.authorization import Access, Permission
from app.kernel.http.api_keys import API_KEY_AUTH, accepted_permission, document_api_keys
from app.kernel.http.auth import Requires, requires
from tests.conftest import make_settings

# "METHOD /path" -> the permission for which the route takes a key.
TAKING = {
    "GET /api/v1/projects": "project:read",  # the person's own projects
    "GET /api/v1/orgs/{org_id}/projects": "project:read",  # an organization's projects
}


def _calls(dependant: Any) -> list[Any]:
    """Every dependency a request to the route runs, those of its router included."""
    return [call for d in dependant.dependencies for call in (d.call, *_calls(d))]


def test_the_routes_that_take_a_key_are_the_ones_listed_here() -> None:
    container = build_container(make_settings(api_keys_enabled=True))
    taking: dict[str, str] = {}
    for context in iter_route_contexts(create_app(container).routes):
        route = context.original_route
        if not isinstance(route, APIRoute):
            continue
        calls = _calls(route.dependant)
        declared = [call for call in calls if isinstance(call, Requires) and call.accepts_api_key]
        if not declared:
            continue
        where = f"{'/'.join(sorted(route.methods))} {context.path_format}"
        permission = accepted_permission(route)
        assert permission is not None, f"{where} says it takes a key, and takes none"
        # A key is signed in by the wrapper that makes the rest of its request read-only, and the request has one
        # transaction, begun after it.
        assert container.identity.auth.authenticate in calls, f"{where} is not signed in as other routes are"
        assert container.kernel.request_transaction in calls, f"{where} has no request transaction"
        # The context is the key's, restricted to what it holds: a context resolved another way would give the key all
        # that its owner may do (KEY-05).
        contexts = (container.identity.auth.personal, container.identity.auth.organization)
        assert any(context in calls for context in contexts), f"{where} does not take its context from the key"
        taking[where] = permission.name
    assert taking == TAKING


def test_the_document_names_the_permission_a_key_needs_where_one_is_taken_and_nowhere_else() -> None:
    """KEY-11: the web app's reference shows an operation's description as it is, so the permission stands there. The
    requirement itself names none: a name added to the published one is a breaking change of the contract."""
    container = build_container(make_settings())
    try:
        document = create_app(container).openapi()
    finally:
        container.close()
    said: dict[str, str] = {}
    for path, item in document["paths"].items():
        for method, operation in item.items():
            if {API_KEY_AUTH: []} in operation["security"]:
                said[f"{method.upper()} {path}"] = operation["description"].split("\n\n")[-1]
            else:
                assert not any(API_KEY_AUTH in requirement for requirement in operation["security"]), path
                assert "An API key that holds" not in operation["description"], path
    assert said == {where: f"An API key that holds `{name}` may call it too." for where, name in TAKING.items()}


def test_an_operation_that_says_nothing_of_itself_still_names_the_permission_a_key_needs() -> None:
    app = FastAPI(description="About.")
    taken = requires(Permission("probe:read", personal=True), accepts_api_key=True)
    app.add_api_route("/probes", lambda: None, dependencies=[taken])
    app.add_api_route("/probes", lambda: None, methods=["POST"])

    item = document_api_keys(app.openapi(), app.routes)["paths"]["/probes"]

    assert item["get"]["description"] == "An API key that holds `probe:read` may call it too."
    assert item["get"]["security"] == [{API_KEY_AUTH: []}]
    assert "description" not in item["post"]
    assert "security" not in item["post"]


def test_a_key_is_taken_only_by_a_get_alone_that_says_so_once() -> None:
    read = Permission("probe:read", personal=True)
    taking = requires(read, accepts_api_key=True)
    again = requires(Permission("other:read", personal=True), accepts_api_key=True)
    router = APIRouter()
    for path, methods, declarations in (
        ("/get", ["GET"], [taking]),
        ("/silent", ["GET"], [requires(read)]),
        ("/post", ["POST"], [taking]),
        ("/get-and-post", ["GET", "POST"], [taking]),
        ("/twice", ["GET"], [taking, again]),
    ):
        router.add_api_route(path, lambda: None, methods=methods, dependencies=declarations)

    taken = {route.path: accepted_permission(route) for route in router.routes if isinstance(route, APIRoute)}

    assert taken == {"/get": read, "/silent": None, "/post": None, "/get-and-post": None, "/twice": None}


def test_while_keys_are_off_the_sign_in_is_the_session_s_own() -> None:
    """KEY-01: off, nothing sits between a request and the session's sign-in, as without the pack."""
    container = build_container(make_settings())
    try:
        assert not inspect.isasyncgenfunction(container.identity.auth.authenticate)
    finally:
        container.close()


@pytest.mark.parametrize(
    "requirement",
    [Permission("probe:write", personal=True), Permission("probe:delete", personal=True), *Access],
    ids=str,
)
def test_only_a_read_permission_can_take_a_key(requirement: Permission | Access) -> None:
    with pytest.raises(ValueError, match="read permission"):
        requires(requirement, accepts_api_key=True)
    requires(requirement)  # and without a key it is declared as before
