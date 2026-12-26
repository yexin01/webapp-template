"""What the OpenAPI document says about each operation besides its inputs and outputs (API-04).

``security`` comes from the routes: an operation whose route declares what authorizes it (``requires``) needs the
bearer token, and every other one says it needs none. The tests compare that with an independent signal, the
routes that depend on ``authenticate``, so a public route cannot ask for a token and a protected one cannot look
open. Operation IDs are the handlers' names: a client generator or a tool turns each into a function name, so they
are unique, snake_case, and start with a verb.
"""

from __future__ import annotations

import itertools
import re
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi import APIRouter

from app.kernel.http.api_keys import API_KEY_AUTH  # pack:api-keys
from app.kernel.http.app import API_VERSION, BEARER_AUTH
from tests.api_surface import SURFACE
from tests.conftest import Harness
from tests.integration.test_platform import _api_routes, _requires_auth

pytestmark = pytest.mark.db

OPEN_OPERATIONS = {
    ("GET", "/api/v1/health"),
    ("GET", "/api/v1/ready"),
    # Authenticated by the provider's signature on the raw body instead of a session.
    ("POST", "/api/v1/webhooks/stripe"),  # pack:stripe
    ("POST", "/api/v1/webhooks/clerk"),
    # The browser's CSP violation reports: anyone may send one, and no session is read.
    ("POST", "/api/v1/csp-reports"),
}
# The verbs an operation ID starts with. A new kind of operation may need a new one: add it here.
VERBS = ("get", "list", "create", "delete", "start", "open", "sync", "run", "receive", "mark", "set")
VERBS += ("complete",)  # pack:files
VERBS += ("export",)  # pack:audit
OPERATION_ID = re.compile(rf"(?:{'|'.join(VERBS)})(?:_[a-z0-9]+)+")
PYPROJECT = Path(__file__).resolve().parents[2] / "pyproject.toml"


def _operations(document: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
    return {(method.upper(), path): op for path, item in document["paths"].items() for method, op in item.items()}


def operation_id_problems(app: Any) -> list[str]:
    """Operations whose ID is not their handler's name, not snake_case led by one of ``VERBS``, or not unique."""
    handlers = {(method, path): route.name for method, path, route, _ in _api_routes(list(app.routes))}
    problems = []
    first: dict[str, str] = {}
    for (method, path), operation in sorted(_operations(app.openapi()).items(), key=lambda item: item[0][::-1]):
        where, operation_id = f"{method} {path}", operation.get("operationId")
        if operation_id != handlers.get((method, path)):
            problems.append(f"{where}: {operation_id!r} is not the handler's name")
        if not OPERATION_ID.fullmatch(operation_id or ""):
            problems.append(f"{where}: {operation_id!r} is not snake_case led by a verb of VERBS")
        if operation_id in first:
            problems.append(f"{where}: {operation_id!r} is already the ID of {first[operation_id]}")
        first.setdefault(operation_id or "", where)
    return problems


def test_an_operation_asks_for_the_bearer_token_exactly_when_its_route_authenticates(harness: Harness) -> None:
    app = harness.client.app
    authenticate = harness.container.identity.auth.authenticate
    authenticated = {
        (method, path)
        for method, path, route, inherited in _api_routes(list(app.routes))  # type: ignore[attr-defined]
        if _requires_auth(route.dependant, authenticate)
        or any(getattr(d, "dependency", None) is authenticate for d in inherited)
    }
    operations = _operations(app.openapi())  # type: ignore[attr-defined]
    secured = {key for key, operation in operations.items() if operation["security"] == [{BEARER_AUTH: []}]}
    # pack:api-keys:start
    # The two operations that also take an API key name it beside the session token (KEY-02).
    either = [{BEARER_AUTH: []}, {API_KEY_AUTH: []}]
    taking_keys = {key for key, operation in operations.items() if operation["security"] == either}
    assert taking_keys == {("GET", "/api/v1/projects"), ("GET", "/api/v1/orgs/{org_id}/projects")}
    secured |= taking_keys
    # pack:api-keys:end
    unsecured = {key for key, operation in operations.items() if operation["security"] == []}
    assert len(secured) >= SURFACE["secured"] - 4  # 15 in the complete template (tests/api_surface.py)
    assert secured | unsecured == set(operations), "an operation has a security requirement of another kind"
    assert secured == set(operations) & authenticated
    assert unsecured == OPEN_OPERATIONS


def test_the_bearer_scheme_is_declared_once_and_no_requirement_applies_by_default(harness: Harness) -> None:
    document = harness.client.app.openapi()  # type: ignore[attr-defined]
    assert "security" not in document
    schemes = document["components"]["securitySchemes"]
    declared = [BEARER_AUTH]
    declared.append(API_KEY_AUTH)  # pack:api-keys
    assert list(schemes) == declared
    assert {key: schemes[BEARER_AUTH][key] for key in ("type", "scheme", "bearerFormat")} == {
        "type": "http",
        "scheme": "bearer",
        "bearerFormat": "JWT",
    }


def test_operation_ids_are_the_handler_names_unique_snake_case_and_led_by_a_verb(harness: Harness) -> None:
    app = harness.client.app
    assert len(_operations(app.openapi())) >= SURFACE["operations"] - 4  # type: ignore[attr-defined]
    assert operation_id_problems(app) == []


def test_the_operation_id_check_reports_a_duplicate_a_name_without_a_verb_and_an_id_set_by_hand(
    harness: Harness,
) -> None:
    """A module whose handler takes a name another module uses (a generated ``integrations`` module would repeat
    ``list_integrations``): FastAPI only warns, and generated clients would get two functions of one name."""
    router = APIRouter()

    @router.get("/id-probe/projects")
    def list_projects() -> dict[str, str]:
        return {}

    @router.get("/id-probe/camel")
    def probeCamel() -> dict[str, str]:  # noqa: N802 - the name under test
        return {}

    @router.get("/id-probe/set-by-hand", operation_id="get_something_else")
    def get_set_by_hand() -> dict[str, str]:
        return {}

    app = harness.client.app
    app.include_router(router, prefix="/api/v1")  # type: ignore[attr-defined]
    app.openapi_schema = None  # type: ignore[attr-defined]
    with pytest.warns(UserWarning, match="Duplicate Operation ID list_projects"):
        problems = operation_id_problems(app)
    assert problems == [
        "GET /api/v1/id-probe/camel: 'probeCamel' is not snake_case led by a verb of VERBS",
        "GET /api/v1/id-probe/set-by-hand: 'get_something_else' is not the handler's name",
        "GET /api/v1/projects: 'list_projects' is already the ID of GET /api/v1/id-probe/projects",
    ]


def test_the_webhooks_declare_the_signed_json_body_they_read(harness: Harness) -> None:
    """Their handlers read the raw bytes the signature covers, so FastAPI sees no body: each declares it."""
    operations = _operations(harness.client.app.openapi())  # type: ignore[attr-defined]
    webhooks = sorted(key for key in OPEN_OPERATIONS if "/webhooks/" in key[1])
    assert webhooks == [
        ("POST", "/api/v1/webhooks/clerk"),
        ("POST", "/api/v1/webhooks/stripe"),  # pack:stripe
    ]
    # Any JSON object: the provider's event, which the API does not describe field by field.
    any_object = {"application/json": {"schema": {"type": "object", "additionalProperties": True}}}
    for key in webhooks:
        body = operations[key]["requestBody"]
        assert body["required"] is True, key
        assert body["content"] == any_object, key
        assert "sign" in body["description"], key


def test_every_operation_has_a_summary_and_a_description(harness: Harness) -> None:
    operations = _operations(harness.client.app.openapi())  # type: ignore[attr-defined]
    assert len(operations) >= SURFACE["operations"] - 4  # 20 in the complete template (tests/api_surface.py)
    assert [f"{m} {p}" for (m, p), op in sorted(operations.items()) if not op.get("summary", "").strip()] == []
    assert [f"{m} {p}" for (m, p), op in sorted(operations.items()) if not op.get("description", "").strip()] == []


def test_the_document_states_its_version_license_and_conventions(harness: Harness) -> None:
    document = harness.client.app.openapi()  # type: ignore[attr-defined]
    info = document["info"]
    assert info["version"] == API_VERSION
    assert re.fullmatch(r"\d+\.\d+\.\d+", API_VERSION), "scripts/check-contract-compat.mjs compares major.minor.patch"
    # The repository's license: change both together.
    project_license = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["project"]["license"]
    assert info["license"] == {"name": project_license, "identifier": project_license}
    for term in (f"`{BEARER_AUTH}`", "`ErrorCode`", "`WWW-Authenticate: Bearer`", "`Retry-After`", "`X-Request-ID`"):
        assert term in info["description"], term
    assert "ErrorCode" in document["components"]["schemas"]
    # A rule named in bold opens a paragraph of its own: one line below the one before, it runs into that paragraph,
    # on the API reference page and in every other reading of the Markdown.
    lines = info["description"].splitlines()
    run_on = [line[:40] for before, line in itertools.pairwise(lines) if line.startswith("**") and before]
    assert run_on == []


def test_without_a_token_an_operation_answers_401_unless_it_cannot_read_the_body(
    make_harness: Callable[..., Harness],
) -> None:
    """The description's authentication paragraph, against the server. A body the API cannot read is refused before
    the token is checked, so a client must not take "no token" to mean 401 alone; those answers carry no challenge."""
    harness = make_harness({"max_request_body_bytes": 2048})
    description = harness.client.app.openapi()["info"]["description"]  # type: ignore[attr-defined]
    paragraph = next(part for part in description.split("\n\n") if part.startswith("**Authentication.**"))
    as_json = {"Content-Type": "application/json"}
    answers = {
        (401, "UNAUTHENTICATED"): harness.client.post("/api/v1/projects", json={"name": "A project"}),
        (413, "PAYLOAD_TOO_LARGE"): harness.client.post("/api/v1/projects", content=b"x" * 4096, headers=as_json),
        (400, "INVALID_REQUEST"): harness.client.post("/api/v1/projects", content=b'{"name": "\xff"}', headers=as_json),
        (422, "VALIDATION_FAILED"): harness.client.post("/api/v1/projects", content=b'{"name":', headers=as_json),
    }
    for (status, code), response in answers.items():
        assert (response.status_code, response.json()["code"]) == (status, code), response.text
        assert response.headers.get("www-authenticate") == ("Bearer" if status == 401 else None), status
        assert str(status) in paragraph, f"the description does not say when {status} comes"
    assert "`WWW-Authenticate: Bearer`" in paragraph
