"""The OpenAPI document says which operations take a key, with which scope, and the application does what it says
(KEY-11, API-04). Both sides are read for every secured operation, so one that a module adds later is held too."""

from __future__ import annotations

import re
from typing import Any

import pytest

from app.kernel.authorization import Permission
from app.kernel.http.app import API_KEY_AUTH, BEARER_AUTH
from app.kernel.http.auth import route_requirements
from app.modules.projects.domain import PROJECT_READ
from tests.conftest import Harness

pytestmark = pytest.mark.db

UNKNOWN = "00000000-0000-4000-8000-00000000dead"
CURRENT = ("GET", "/api/v1/api-keys/current")


def operations(harness: Harness) -> dict[tuple[str, str], dict[str, Any]]:
    paths = harness.client.app.openapi()["paths"]  # type: ignore[attr-defined]
    return {(method.upper(), path): op for path, item in paths.items() for method, op in item.items()}


def key_scopes(operation: dict[str, Any]) -> list[str] | None:
    """The scopes the document asks of a key; None when the operation lists no key."""
    found = [alternative[API_KEY_AUTH] for alternative in operation["security"] if API_KEY_AUTH in alternative]
    return found[0] if found else None


def test_the_document_offers_a_key_where_a_route_declares_a_permission(harness: Harness) -> None:
    declared = dict(route_requirements(harness.client.app.routes))  # type: ignore[attr-defined]
    offered = {key: scopes for key, op in operations(harness).items() if (scopes := key_scopes(op)) is not None}
    expected = {
        (method, path): [requirement.name]
        for (method, path), requirement in ((tuple(route.split(" ", 1)), r) for route, r in declared.items())
        if isinstance(requirement, Permission)
    }
    assert offered == {**expected, CURRENT: []}
    assert expected, "no route declares a permission: nothing was compared"


def test_each_operation_that_takes_a_key_says_what_a_key_can_be_answered(harness: Harness) -> None:
    document = harness.client.app.openapi()  # type: ignore[attr-defined]
    scheme = document["components"]["securitySchemes"][API_KEY_AUTH]
    assert (scheme["type"], scheme["scheme"]) == ("http", "bearer")
    assert API_KEY_AUTH in document["info"]["description"]
    for (method, path), operation in operations(harness).items():
        if key_scopes(operation) is None:
            continue
        # A key is a second way in: the session stays the first.
        assert operation["security"][0] == {BEARER_AUTH: []}, (method, path)
        assert {"401", "403", "429"} <= set(operation["responses"]), (method, path)
        assert "Retry-After" in operation["responses"]["429"]["headers"], (method, path)


def test_the_application_takes_a_key_exactly_where_the_document_says(harness: Harness) -> None:
    """A personal key with one scope is sent to every secured operation of the document."""
    user = harness.login("user_alice")
    body = {"name": "ci", "scopes": [PROJECT_READ.name], "expires_in_days": 1}
    made = harness.client.post("/api/v1/api-keys", json=body, headers=user)
    assert made.status_code == 201, made.text
    headers = {"Authorization": f"Bearer {made.json()['key']}"}
    wrong = []
    taken = 0
    for (method, path), operation in operations(harness).items():
        if not operation["security"]:
            continue
        url = re.sub(r"\{[^}]+\}", UNKNOWN, path.replace("{org_id}", "org_acme"))
        response = harness.client.request(method, url, headers=headers)
        detail = response.json().get("detail", "") if response.content else ""
        scopes = key_scopes(operation)
        if scopes is None:
            expected = response.status_code == 403 and "does not accept a key" in detail
        elif scopes and scopes != [PROJECT_READ.name]:
            expected = response.status_code == 403 and f"does not have the scope {scopes[0]}" in detail
        elif "{org_id}" in path:
            expected = response.status_code == 403 and "another context" in detail
        else:
            taken += 1
            expected = response.status_code not in (401, 403)
        if not expected:
            wrong.append(f"{method} {path} (scopes {scopes}): {response.status_code} {detail}")
    assert wrong == []
    assert taken >= 2  # the list of projects, and what a key is
