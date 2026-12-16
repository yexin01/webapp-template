"""A problem's title is its status's reason phrase from a fixed table (API-02; decided by the owner on 2026-12-16).

RFC 9457 §4.2.1: a problem of type ``about:blank`` is titled with the status's phrase. The table holds RFC 9110's
phrases (RFC 6585's for 428, 429 and 431, and their RFCs' for the few other 4xx codes a standard defines), so a title no
longer follows Python's ``HTTPStatus``, whose 3.12 phrases are "Request Entity Too Large" for 413 and "Unprocessable
Entity" for 422 (3.13 renamed both). A 4xx or 5xx that no standard names gets its class's name.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from typing import Any

import httpx
import pytest
from fastapi import APIRouter, HTTPException
from fastapi.testclient import TestClient

from app.kernel.errors import (
    AuthenticationError,
    ConflictError,
    DependencyUnavailableError,
    DomainError,
    ForbiddenError,
    InvalidRequestError,
    NotFoundError,
    RateLimitedError,
)
from app.kernel.http.app import build_fastapi
from app.kernel.http.problem import REASON_PHRASES
from tests.architecture.test_errors import _application_errors
from tests.conftest import make_settings

# Written out here, so a typo in the table fails a test: RFC 9110 §15.5 and §15.6, RFC 6585 §3 to §5 (428, 429, 431),
# RFC 4918 §11 (423, 424), RFC 8470 §5.2 (425), RFC 7725 §3 (451). 418 is reserved (RFC 9110 §15.5.19): no phrase.
PHRASES = {
    400: "Bad Request",
    401: "Unauthorized",
    402: "Payment Required",
    403: "Forbidden",
    404: "Not Found",
    405: "Method Not Allowed",
    406: "Not Acceptable",
    407: "Proxy Authentication Required",
    408: "Request Timeout",
    409: "Conflict",
    410: "Gone",
    411: "Length Required",
    412: "Precondition Failed",
    413: "Content Too Large",
    414: "URI Too Long",
    415: "Unsupported Media Type",
    416: "Range Not Satisfiable",
    417: "Expectation Failed",
    421: "Misdirected Request",
    422: "Unprocessable Content",
    423: "Locked",
    424: "Failed Dependency",
    425: "Too Early",
    426: "Upgrade Required",
    428: "Precondition Required",
    429: "Too Many Requests",
    431: "Request Header Fields Too Large",
    451: "Unavailable For Legal Reasons",
    500: "Internal Server Error",
    501: "Not Implemented",
    502: "Bad Gateway",
    503: "Service Unavailable",
    504: "Gateway Timeout",
    505: "HTTP Version Not Supported",
}
# The statuses the platform answers itself, apart from those of a DomainError: an unreadable body, an unknown path, a
# method the path does not serve, a body over the limit, invalid input, and an exception no handler turned into a
# response.
PLATFORM_STATUSES = {400, 404, 405, 413, 422, 500}


@pytest.mark.parametrize(("status", "phrase"), sorted(PHRASES.items()))
def test_each_status_has_its_reason_phrase(status: int, phrase: str) -> None:
    assert REASON_PHRASES[status] == phrase


def test_the_table_holds_these_statuses_and_no_other() -> None:
    assert sorted(REASON_PHRASES) == sorted(PHRASES)


def test_every_status_the_api_answers_with_a_problem_has_a_title() -> None:
    """Every DomainError class of the kernel and the modules (a generated module's included), and the platform's own
    statuses. A class with a status the table lacks (418, or a code no standard defines) is named here: its problem
    would carry only its class's name."""
    errors = _application_errors()
    assert errors, "no DomainError class found"
    missing = sorted(
        f"{cls.__module__}.{cls.__qualname__}: {cls.status}" for cls in errors if cls.status not in REASON_PHRASES
    )
    assert missing == [], "use a status a standard names, and its phrase in REASON_PHRASES (app/kernel/http/problem.py)"
    assert REASON_PHRASES.keys() >= PLATFORM_STATUSES


# -- The titles the API sends, one response per status ---------------------------------------------------------


class _TeapotError(DomainError):  # defined by a test: error_codes() and the status check above leave it out
    code = "TEAPOT"
    status = 418


class _UnnamedStatusError(DomainError):  # a status no standard defines
    code = "UNNAMED"
    status = 499


RAISED: dict[str, Callable[[], DomainError]] = {
    "invalid": InvalidRequestError,
    "unauthenticated": AuthenticationError,
    "forbidden": ForbiddenError,
    "missing": NotFoundError,
    "conflict": ConflictError,
    "limited": partial(RateLimitedError, 5),
    "unavailable": DependencyUnavailableError,
}
LIMIT = 1024


def titled_client() -> TestClient:
    router = APIRouter()

    @router.get("/raise/{name}")
    def raise_named(name: str) -> None:
        raise RAISED[name]()

    @router.get("/teapot")
    def teapot() -> None:
        raise _TeapotError()

    @router.get("/unnamed")
    def unnamed() -> None:
        raise _UnnamedStatusError()

    @router.get("/framework/{status}")
    def framework(status: int) -> None:
        raise HTTPException(status_code=status)

    @router.get("/fail")
    def fail() -> None:
        raise RuntimeError("an unexpected failure")

    @router.post("/echo")
    def echo(payload: dict[str, int]) -> dict[str, int]:
        return payload

    settings = make_settings(max_request_body_bytes=LIMIT)
    return TestClient(build_fastapi(settings=settings, title="t", routers=[router], worker_threads=4))


def problem_of(response: httpx.Response) -> dict[str, Any]:
    assert response.headers["content-type"] == "application/problem+json", response.text[:200]
    body: dict[str, Any] = response.json()
    assert body["type"] == "about:blank"
    assert body["status"] == response.status_code
    return body


@pytest.mark.parametrize("name", sorted(RAISED))
def test_a_domain_error_is_titled_with_its_status_phrase(name: str) -> None:
    response = titled_client().get(f"/api/v1/raise/{name}")
    assert response.status_code == RAISED[name]().status
    assert problem_of(response)["title"] == PHRASES[response.status_code]


def requests_the_platform_answers(client: TestClient) -> dict[int, httpx.Response]:
    return {
        400: client.post("/api/v1/echo", content=b'{"value": "\xff"}', headers={"Content-Type": "application/json"}),
        404: client.get("/api/v1/does-not-exist"),
        405: client.delete("/api/v1/echo"),
        413: client.post("/api/v1/echo", content=b"x" * (LIMIT + 1), headers={"Content-Type": "application/json"}),
        422: client.post("/api/v1/echo", json={"value": "not a number"}),
        500: client.get("/api/v1/fail"),
    }


def test_each_status_the_platform_answers_itself_is_titled_with_its_phrase() -> None:
    """RFC 9110's 413 and 422 among them, which Python 3.12's ``HTTPStatus`` still calls "Request Entity Too Large"
    and "Unprocessable Entity"."""
    answered = requests_the_platform_answers(titled_client())
    assert sorted(answered) == sorted(PLATFORM_STATUSES)
    titles = {status: problem_of(response)["title"] for status, response in answered.items()}
    assert {status: response.status_code for status, response in answered.items()} == {s: s for s in answered}
    assert titles == {status: PHRASES[status] for status in answered}
    assert titles[422] == "Unprocessable Content"
    assert titles[413] == "Content Too Large"


def test_a_status_no_standard_names_keeps_its_status_and_is_titled_with_its_class() -> None:
    """The status check above keeps such a DomainError out of the application, and no route raises an HTTPException;
    were either raised all the same, the client still gets a problem with the status, titled with RFC 9110's name of
    its class, never Python's phrase. A 5xx outside the table is titled the same way, and so is a status Python's
    ``HTTPStatus`` does not know (499, 599), whichever of the two raised it."""
    client = titled_client()
    domain = {"teapot": client.get("/api/v1/teapot"), "unnamed": client.get("/api/v1/unnamed")}
    assert {name: (r.status_code, problem_of(r)["title"], r.json()["code"]) for name, r in domain.items()} == {
        "teapot": (418, "Client Error", "TEAPOT"),
        "unnamed": (499, "Client Error", "UNNAMED"),
    }
    framework = {status: client.get(f"/api/v1/framework/{status}") for status in (418, 499, 502, 507, 599)}
    assert {status: (r.status_code, problem_of(r)["title"], r.json()["code"]) for status, r in framework.items()} == {
        418: (418, "Client Error", "HTTP_ERROR"),
        499: (499, "Client Error", "HTTP_ERROR"),
        502: (502, "Bad Gateway", "HTTP_ERROR"),
        507: (507, "Server Error", "HTTP_ERROR"),
        599: (599, "Server Error", "HTTP_ERROR"),
    }
    # With no description to give, the detail is the title, as for a 507 (Python describes it with an empty string).
    assert {status: framework[status].json()["detail"] for status in (499, 507, 599)} == {
        499: "Client Error",
        507: "Server Error",
        599: "Server Error",
    }


def test_a_status_that_is_not_an_error_is_never_sent_as_a_problem() -> None:
    """A route that raised an HTTPException with a redirect's status: its problem would have no title, so the request
    ends as the 500 problem."""
    response = TestClient(titled_client().app, raise_server_exceptions=False).get("/api/v1/framework/302")
    assert response.status_code == 500
    assert problem_of(response) | {"request_id": None} == {
        "type": "about:blank",
        "title": "Internal Server Error",
        "status": 500,
        "code": "INTERNAL_ERROR",
        "detail": "An unexpected error occurred.",
        "request_id": None,
    }
