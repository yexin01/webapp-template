"""The codes a problem can carry are part of the contract: the ``ErrorCode`` enum of the OpenAPI document.

They are the platform's own codes and the ``code`` of every ``DomainError`` class the application defines, listed
when the document is built, so a module that declares an error adds its code with no kernel edit (API-07). A client
then compares codes it can type, and treats one it does not know by the response's status. The session-wide
recorder (tests/openapi_contract.py) checks every problem a test provokes against the committed list.
"""

from __future__ import annotations

import importlib
import json
import pkgutil

from fastapi import APIRouter, HTTPException
from fastapi.testclient import TestClient
from pydantic import BaseModel

import app.kernel
import app.modules
from app.kernel.errors import AuthenticationError, ConflictError, DomainError, RateLimitedError
from app.kernel.http.app import build_fastapi
from app.kernel.http.problem import PLATFORM_CODES, error_codes
from tests.conftest import make_settings
from tests.openapi_contract import CONTRACT_PATH


class ProbeOutcomeError(ConflictError):
    """Defined by a test, not by the application: the document must not list its code."""

    code = "TEST_ONLY_OUTCOME"


def _application_errors() -> list[type[DomainError]]:
    """Every error class defined in ``app``, found by importing all of its kernel and module packages."""
    for package in (app.kernel, app.modules):
        for found in pkgutil.walk_packages(package.__path__, f"{package.__name__}."):
            importlib.import_module(found.name)
    classes: list[type[DomainError]] = []
    pending = DomainError.__subclasses__()
    while pending:
        cls = pending.pop()
        pending += cls.__subclasses__()
        if cls.__module__.startswith("app."):
            classes.append(cls)
    return classes


def _application_codes() -> set[str]:
    return {cls.code for cls in _application_errors()}


def _committed() -> dict[str, object]:
    schemas: dict[str, object] = json.loads(CONTRACT_PATH.read_text())["components"]["schemas"]
    return schemas


def test_the_committed_document_lists_every_code_the_api_answers_with() -> None:
    """A stale document (``pnpm contracts`` not run after an error was added), or an error class that the
    document's generator never loads, fails here by name."""
    expected = sorted(_application_codes() | PLATFORM_CODES)
    committed = _committed()["ErrorCode"]
    assert committed["enum"] == expected  # type: ignore[index]
    assert committed["type"] == "string"  # type: ignore[index]
    assert error_codes() == expected
    assert {"NOT_FOUND", "RATE_LIMITED", "BUDGET_EXCEEDED", "VALIDATION_FAILED", "INTERNAL_ERROR"} <= set(expected)


def test_a_problem_refers_to_the_enum_and_a_validation_problem_has_one_code() -> None:
    schemas = _committed()
    assert schemas["Problem"]["properties"]["code"] == {"$ref": "#/components/schemas/ErrorCode"}  # type: ignore[index]
    assert schemas["ValidationProblem"]["properties"]["code"] == {"const": "VALIDATION_FAILED", "type": "string"}  # type: ignore[index]


def test_an_error_class_a_test_defines_is_left_out() -> None:
    """Tests define errors of their own (tests/unit/test_error_taxonomy.py): loaded, they are still no outcome of
    the API, so they must not reach the document."""
    loaded: set[type[DomainError]] = set()
    pending = DomainError.__subclasses__()
    while pending:
        cls = pending.pop()
        loaded.add(cls)
        pending += cls.__subclasses__()
    assert ProbeOutcomeError in loaded
    assert "TEST_ONLY_OUTCOME" not in error_codes()
    assert "CONFLICT" in error_codes()


class Thing(BaseModel):
    """At module level: annotations are strings here, and FastAPI resolves them in the module's namespace."""

    name: str


def _client() -> TestClient:
    router = APIRouter()

    @router.post("/things")
    def create_thing(body: Thing) -> dict[str, str]:
        return {"name": body.name}

    @router.get("/teapot")
    def teapot() -> None:
        raise HTTPException(status_code=418)

    app = build_fastapi(settings=make_settings(), title="t", routers=[router], worker_threads=4)
    return TestClient(app, raise_server_exceptions=False)


def test_a_body_that_cannot_be_read_is_a_400_invalid_request_problem() -> None:
    """FastAPI answers 400 for a JSON body it cannot decode (here, not UTF-8); JSON it reads but cannot parse is a
    422. The code is the one a refused request carries, not a framework fallback a client cannot act on."""
    response = _client().post(
        "/api/v1/things", content=b'{"name": "\xff"}', headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 400
    assert response.headers["content-type"] == "application/problem+json"
    body = response.json()
    assert body["code"] == "INVALID_REQUEST"
    assert body["detail"] == "The request body could not be read."
    assert body["status"] == 400
    assert body["request_id"] == response.headers["x-request-id"]


def test_json_that_cannot_be_parsed_is_still_a_422_validation_problem() -> None:
    response = _client().post("/api/v1/things", content=b'{"name": ', headers={"Content-Type": "application/json"})
    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_FAILED"


def test_any_other_framework_status_is_a_problem_with_the_fallback_code() -> None:
    """No route raises an HTTPException today; if one does, the client still gets a problem with a listed code."""
    response = _client().get("/api/v1/teapot")
    assert response.status_code == 418
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["code"] == "HTTP_ERROR"
    assert "HTTP_ERROR" in error_codes()


def test_every_error_of_a_status_whose_header_the_document_declares_sends_it() -> None:
    """The document declares ``WWW-Authenticate`` on every 401 and ``Retry-After`` on every 429 (``errors()``), and
    problem.py sends them for these two classes and theirs: a 401 or 429 of another class would send neither."""
    classes = _application_errors()
    assert len(classes) >= 10
    by_status = {401: AuthenticationError, 429: RateLimitedError}
    wrong = [
        f"{cls.__module__}.{cls.__name__}"
        for cls in classes
        if cls.status in by_status and not issubclass(cls, by_status[cls.status])
    ]
    assert wrong == []
    assert {cls.status for cls in classes} >= set(by_status)
