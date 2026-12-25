"""The application factory's middleware order, CORS policy, path matching, body limit, and security requirements."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from typing import Annotated, Any

import anyio
import httpx
import pytest
from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from fastapi.routing import APIRoute, iter_route_contexts
from fastapi.testclient import TestClient
from starlette.middleware import Middleware
from starlette.types import ASGIApp, Receive, Scope, Send

from app.bootstrap import build_container, create_app
from app.kernel.authorization import Access
from app.kernel.http.app import build_fastapi
from app.kernel.http.auth import requires
from app.kernel.http.body_limit import plain_answer
from app.kernel.http.middleware import SECURITY_HEADERS, RequestContextMiddleware
from app.kernel.request_context import request_id_var
from tests.conftest import make_settings


def test_inner_middleware_wraps_the_routes_first_entry_outermost_inside_the_request_context() -> None:
    events: list[str] = []

    class Recorder:
        def __init__(self, app: ASGIApp, *, name: str) -> None:
            self.app = app
            self.name = name

        async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
            events.append(f"enter {self.name}, request ID set: {request_id_var.get() is not None}")
            await self.app(scope, receive, send)
            events.append(f"leave {self.name}")

    router = APIRouter()

    @router.get("/probe")
    async def probe() -> dict[str, str]:
        events.append("route")
        return {}

    app = build_fastapi(
        settings=make_settings(),
        title="t",
        routers=[router],
        inner_middleware=[Middleware(Recorder, name="A"), Middleware(Recorder, name="B")],
        worker_threads=4,
    )
    assert TestClient(app).get("/api/v1/probe").status_code == 200
    assert events == [
        "enter A, request ID set: True",
        "enter B, request ID set: True",
        "route",
        "leave B",
        "leave A",
    ]


# -- CORS (API-04) --------------------------------------------------------------------------------------------
# Browsers reach the API through the web app's rewrites; a direct cross-origin call is allowed from APP_BASE_URL only.

APP_ORIGIN = "https://app.example.com"
PREFLIGHT = {"Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "authorization, content-type"}


def cors_client(app_base_url: str = APP_ORIGIN) -> TestClient:
    router = APIRouter()

    @router.get("/probe")
    async def probe() -> dict[str, str]:
        return {}

    app = build_fastapi(
        settings=make_settings(app_base_url=app_base_url), title="t", routers=[router], worker_threads=4
    )
    return TestClient(app)


@pytest.mark.parametrize("origin", [APP_ORIGIN, "https://other-app.example.org"])
def test_a_preflight_from_the_origin_of_app_base_url_is_answered_and_credentials_are_not_allowed(origin: str) -> None:
    response = cors_client(origin).options("/api/v1/probe", headers={"Origin": origin, **PREFLIGHT})
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin
    assert "access-control-allow-credentials" not in response.headers  # cookies are never accepted (API-04)


@pytest.mark.parametrize(
    "origin", ["https://evil.example", "http://app.example.com", "https://app.example.com.evil.example"]
)
def test_a_preflight_from_any_other_origin_is_refused(origin: str) -> None:
    response = cors_client().options("/api/v1/probe", headers={"Origin": origin, **PREFLIGHT})
    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers


def test_the_app_origin_is_the_configured_one_not_a_fixed_one() -> None:
    other = "https://other-app.example.org"
    response = cors_client(other).options("/api/v1/probe", headers={"Origin": APP_ORIGIN, **PREFLIGHT})
    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers


@pytest.mark.parametrize(
    "asked",
    [
        {"Access-Control-Request-Method": "PATCH"},
        {"Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "x-forwarded-user"},
    ],
    ids=["a method no route uses", "a header no route reads"],
)
def test_a_preflight_for_a_method_or_header_the_api_does_not_take_is_refused(asked: dict[str, str]) -> None:
    response = cors_client().options("/api/v1/probe", headers={"Origin": APP_ORIGIN, **asked})
    assert response.status_code == 400


def test_a_preflight_may_ask_for_every_method_a_route_of_the_application_takes() -> None:
    """A route whose method CORS does not list cannot be called from APP_BASE_URL directly, and nothing else says so."""
    container = build_container(make_settings(app_base_url=APP_ORIGIN))  # connects to nothing
    try:
        app = create_app(container)
        taken = {
            method
            for route in iter_route_contexts(app.routes)
            if isinstance(route.original_route, APIRoute)
            for method in route.methods or ()
        }
        assert {"GET", "POST"} <= taken  # the walk saw the application's routes
        client = TestClient(app)
        refused = [
            method
            for method in sorted(taken)
            if client.options(
                "/api/v1/probe", headers={"Origin": APP_ORIGIN, **PREFLIGHT, "Access-Control-Request-Method": method}
            ).status_code
            != 200
        ]
        assert refused == []
    finally:
        container.close()


def test_a_response_to_another_origin_carries_no_allow_origin_header() -> None:
    """The browser withholds a cross-origin response that lacks the header, whatever the server did with the request."""
    response = cors_client().get("/api/v1/probe", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in response.headers
    allowed = cors_client().get("/api/v1/probe", headers={"Origin": APP_ORIGIN})
    assert allowed.headers["access-control-allow-origin"] == APP_ORIGIN


def test_the_app_origin_may_read_the_headers_the_api_answers_with() -> None:
    """A browser hides from another origin every response header CORS does not expose: the request ID an error is
    reported with, the wait a 429 or a 503 asks for, and the mark of a replayed write."""
    answered = cors_client().get("/api/v1/probe", headers={"Origin": APP_ORIGIN})
    exposed = {name.strip().lower() for name in answered.headers["access-control-expose-headers"].split(",")}
    assert exposed == {"idempotent-replayed", "retry-after", "x-request-id"}


# -- A path is matched exactly; a body over the limit gets one 413 (API-02, SEC-09) -------------------------------
# tests/integration/test_transport_security.py checks both against the real routes.

LIMIT = 2048
CORS_HEADERS = ("access-control-allow-origin", "access-control-allow-credentials", "vary")


def limited_client() -> TestClient:
    router = APIRouter()

    @router.get("/probe")
    async def probe() -> dict[str, str]:
        return {}

    @router.post("/echo")
    async def echo(payload: dict[str, Any]) -> dict[str, Any]:
        return payload

    settings = make_settings(app_base_url=APP_ORIGIN, max_request_body_bytes=LIMIT)
    return TestClient(build_fastapi(settings=settings, title="t", routers=[router], worker_threads=4))


def problem_without_request_id(response: httpx.Response) -> dict[str, Any]:
    """The problem a response carries, less its request ID, after checking that the ID is the response's own."""
    assert response.headers["content-type"] == "application/problem+json"
    body: dict[str, Any] = response.json()
    assert body.pop("request_id") == response.headers["x-request-id"]
    return body


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/v1/probe/"),
        ("POST", "/api/v1/echo/"),
        # A method the path without the slash does not serve: FastAPI's default redirected it all the same.
        ("DELETE", "/api/v1/probe/"),
    ],
)
def test_a_path_with_a_trailing_slash_gets_the_404_problem_of_an_unknown_path_not_a_redirect(
    method: str, path: str
) -> None:
    """FastAPI's default (``redirect_slashes``) answered an empty 307 to the path without the slash, written with
    the scheme the server saw: ``http`` behind a proxy that ends TLS. The API matches a path exactly instead."""
    client = limited_client()
    unknown = client.get("/api/v1/does-not-exist")
    response = client.request(method, path, headers={"X-Forwarded-Proto": "https"}, follow_redirects=False)
    assert response.status_code == 404
    assert "location" not in response.headers
    assert problem_without_request_id(response) == problem_without_request_id(unknown)
    assert response.json()["code"] == "NOT_FOUND"


def chunks(size: int) -> Iterator[bytes]:
    """A body sent in pieces: httpx then sends no Content-Length, so only the count of what arrives can refuse it."""
    for _ in range(size // 1024):
        yield b"x" * 1024


@pytest.mark.parametrize("origin", [APP_ORIGIN, "https://evil.example"])
def test_a_body_over_the_limit_gets_one_413_problem_with_the_cors_headers_whichever_way_it_is_refused(
    origin: str,
) -> None:
    """Refused by its declared length before the app is called, or by the count while the route reads it: one problem,
    with RFC 9110's title, and the CORS headers that a 404 sent to the same origin carries (as the 500 below does)."""
    client = limited_client()
    headers = {"Content-Type": "application/json", "Origin": origin}
    declared = client.post("/api/v1/echo", content=b"x" * (2 * LIMIT), headers=headers)
    streamed = client.post("/api/v1/echo", content=chunks(2 * LIMIT), headers=headers)
    assert ("content-length" in declared.request.headers, "content-length" in streamed.request.headers) == (True, False)
    another_error = client.get("/api/v1/does-not-exist", headers={"Origin": origin})
    assert another_error.status_code == 404
    for response in (declared, streamed):
        assert response.status_code == 413
        assert problem_without_request_id(response) == {
            "type": "about:blank",
            "title": "Content Too Large",
            "status": 413,
            "code": "PAYLOAD_TOO_LARGE",
            "detail": "The request body is too large.",
        }
        cors = {name: response.headers.get(name) for name in CORS_HEADERS}
        assert cors == {name: another_error.headers.get(name) for name in CORS_HEADERS}
    allowed = declared.headers.get("access-control-allow-origin")
    assert allowed == (APP_ORIGIN if origin == APP_ORIGIN else None)
    # The limit's own answer, for an app that takes body_limit.py without this one, says the same.
    assert json.loads(plain_answer().body) == {**problem_without_request_id(declared), "request_id": None}


# -- An exception no handler turned into a response: the 500 problem, with the CORS headers (API-02, API-04) --------
# tests/integration/test_transport_security.py checks it on a real route.

INTERNAL_ERROR = {
    "type": "about:blank",
    "title": "Internal Server Error",
    "status": 500,
    "code": "INTERNAL_ERROR",
    "detail": "An unexpected error occurred.",
}


def failing_client() -> TestClient:
    router = APIRouter()

    @router.get("/fail")
    def fail() -> None:
        raise RuntimeError("an unexpected failure")

    @router.get("/fail-after-the-first-chunk")
    def fail_midway() -> StreamingResponse:
        def chunks() -> Iterator[bytes]:
            yield b"partial"
            raise RuntimeError("an unexpected failure after the response started")

        return StreamingResponse(chunks())

    @router.get("/fail-before-the-first-chunk")
    def fail_after_the_start() -> StreamingResponse:
        def chunks() -> Iterator[bytes]:
            raise RuntimeError("an unexpected failure after the status was sent, before any of the body")
            yield b"never sent"

        return StreamingResponse(chunks())

    settings = make_settings(app_base_url=APP_ORIGIN)
    app = build_fastapi(settings=settings, title="t", routers=[router], worker_threads=4)
    return TestClient(app, raise_server_exceptions=False)


def unhandled(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.name == "app.errors" and r.getMessage() == "unhandled_exception"]


@pytest.mark.parametrize(
    "origin", [APP_ORIGIN, "https://evil.example", None], ids=["the app's origin", "another origin", "no origin"]
)
def test_a_500_for_an_unhandled_exception_carries_the_cors_headers_of_any_other_response(
    origin: str | None, caplog: pytest.LogCaptureFixture
) -> None:
    """The CORS headers a 404 sent with the same Origin carries: the app's origin is allowed to read the 500, any other
    is not. Still the problem, with the request ID and the security headers, and logged once (decided by the owner on
    2026-12-16)."""
    client = failing_client()
    headers = {"Origin": origin} if origin else {}
    another_error = client.get("/api/v1/does-not-exist", headers=headers)
    assert another_error.status_code == 404
    with caplog.at_level(logging.ERROR, logger="app.errors"):
        response = client.get("/api/v1/fail", headers=headers)
    assert response.status_code == 500
    assert problem_without_request_id(response) == INTERNAL_ERROR
    assert {name: response.headers.get(name) for name in CORS_HEADERS} == {
        name: another_error.headers.get(name) for name in CORS_HEADERS
    }
    assert response.headers.get("access-control-allow-origin") == (APP_ORIGIN if origin == APP_ORIGIN else None)
    assert {name.decode(): response.headers.get(name.decode()) for name, _ in SECURITY_HEADERS} == {
        name.decode(): value.decode() for name, value in SECURITY_HEADERS
    }
    [logged] = unhandled(caplog)
    assert logged.exc_info is not None
    assert isinstance(logged.exc_info[1], RuntimeError)


@pytest.mark.parametrize(
    ("path", "body_sent"),
    [("/api/v1/fail-before-the-first-chunk", []), ("/api/v1/fail-after-the-first-chunk", [(b"partial", True)])],
    ids=["after the status, before any of the body", "after the first chunk"],
)
def test_a_response_that_already_started_is_not_replaced_and_the_failure_is_logged_once(
    path: str, body_sent: list[tuple[bytes, bool]], caplog: pytest.LogCaptureFixture
) -> None:
    """A response has started once its status is sent, with or without any of its body: a second response cannot
    follow it. The client keeps what was sent, unfinished, and the server closes the connection when the app returns
    without finishing it. Read at the ASGI level: the test client hands back no body for a response that never
    finished."""
    app = failing_client().app
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.4"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [(b"host", b"testserver"), (b"origin", APP_ORIGIN.encode())],
        "client": ("127.0.0.1", 50000),
        "server": ("testserver", 80),
    }
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    with caplog.at_level(logging.ERROR, logger="app.errors"):
        anyio.run(app, scope, receive, send)
    assert [message["type"] for message in sent] == ["http.response.start"] + ["http.response.body"] * len(body_sent)
    start, *body = sent
    assert start["status"] == 200
    assert (b"access-control-allow-origin", APP_ORIGIN.encode()) in start["headers"]
    assert [(message["body"], message["more_body"]) for message in body] == body_sent
    assert len(unhandled(caplog)) == 1


def test_a_failure_outside_any_request_reaches_the_server_untouched(caplog: pytest.LogCaptureFixture) -> None:
    """The lifespan is not a request. When the shutdown hook raises (closing the container, say), the exception reaches
    the ASGI server, which reports that the shutdown failed: no 500 is sent on a channel that has no responses, and
    nothing is logged as an unhandled request exception."""

    def close() -> None:
        raise RuntimeError("closing failed")

    app = build_fastapi(settings=make_settings(), title="t", routers=[], worker_threads=4, on_shutdown=close)
    lifespan = iter([{"type": "lifespan.startup"}, {"type": "lifespan.shutdown"}])
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return next(lifespan)

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    scope = {"type": "lifespan", "asgi": {"version": "3.0", "spec_version": "2.0"}, "state": {}}
    with caplog.at_level(logging.ERROR, logger="app.errors"), pytest.raises(RuntimeError, match="closing failed"):
        anyio.run(app, scope, receive, send)
    assert [message["type"] for message in sent] == ["lifespan.startup.complete", "lifespan.shutdown.failed"]
    assert unhandled(caplog) == []


def test_an_exception_raised_outside_cors_still_ends_as_the_500_problem(caplog: pytest.LogCaptureFixture) -> None:
    """The request context middleware keeps the conversion for what escapes the one inside CORS: the response still
    carries the request ID and the security headers, and the message never reaches the server."""

    async def raises(scope: Scope, receive: Receive, send: Send) -> None:
        raise RuntimeError("raised outside the middleware inside CORS")

    with caplog.at_level(logging.ERROR, logger="app.errors"):
        response = TestClient(RequestContextMiddleware(raises), raise_server_exceptions=False).get("/anything")
    assert response.status_code == 500
    assert problem_without_request_id(response) == INTERNAL_ERROR
    assert response.headers["x-content-type-options"] == "nosniff"
    assert len(unhandled(caplog)) == 1


# -- Security requirements (API-04) ------------------------------------------------------------------------------
# tests/integration/test_document_metadata.py checks the requirements of the real routes against authentication.


def needs_an_account(_: Annotated[None, requires(Access.OWN_ACCOUNT)]) -> None:
    """A dependency that declares the requirement for the route that uses it."""


def test_an_operation_needs_the_token_when_its_route_a_dependency_of_it_or_its_include_declares_a_requirement() -> None:
    declared, included, public = APIRouter(), APIRouter(), APIRouter()

    @declared.get("/declared", dependencies=[requires(Access.OWN_ACCOUNT)])
    def get_declared() -> dict[str, str]:
        return {}

    @declared.get("/nested", dependencies=[Depends(needs_an_account)])
    def get_nested() -> dict[str, str]:
        return {}

    @included.get("/included")
    def get_included() -> dict[str, str]:
        return {}

    @public.get("/public")
    def get_public() -> dict[str, str]:
        return {}

    app = build_fastapi(settings=make_settings(), title="t", routers=[declared, public], worker_threads=4)
    app.include_router(included, prefix="/api/v1", dependencies=[requires(Access.OWN_ACCOUNT)])
    document = app.openapi()
    assert {path: item["get"]["security"] for path, item in document["paths"].items()} == {
        "/api/v1/declared": [{"bearerAuth": []}],
        "/api/v1/nested": [{"bearerAuth": []}],
        "/api/v1/public": [],
        "/api/v1/included": [{"bearerAuth": []}],
    }
    assert document["components"]["securitySchemes"]["bearerAuth"]["scheme"] == "bearer"


def test_the_requirement_belongs_to_the_operation_not_to_its_path() -> None:
    """A public listing beside a protected create, on one path: each method gets its own requirement."""
    router = APIRouter()

    @router.get("/things")
    def list_things() -> dict[str, str]:
        return {}

    @router.post("/things", dependencies=[requires(Access.OWN_ACCOUNT)])
    def create_thing() -> dict[str, str]:
        return {}

    document = build_fastapi(settings=make_settings(), title="t", routers=[router], worker_threads=4).openapi()
    item = document["paths"]["/api/v1/things"]
    assert {method: operation["security"] for method, operation in item.items()} == {
        "get": [],
        "post": [{"bearerAuth": []}],
    }


def test_a_document_without_a_protected_operation_declares_no_scheme() -> None:
    router = APIRouter()

    @router.get("/public")
    def get_public() -> dict[str, str]:
        return {}

    document = build_fastapi(settings=make_settings(), title="t", routers=[router], worker_threads=4).openapi()
    assert document["paths"]["/api/v1/public"]["get"]["security"] == []
    assert "securitySchemes" not in document.get("components", {})


# -- The access log (OBS-04) -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path", "logged"),
    [
        ("GET", "/api/v1/things/abc", "/api/v1/things/{thing_id}"),
        ("DELETE", "/api/v1/things/abc", "/api/v1/things/{thing_id}"),  # 405: the route that has the path
        ("GET", "/api/v1/things/abc/nothing", "unmatched"),
    ],
)
def test_the_access_log_names_a_route_by_its_whole_template(
    method: str, path: str, logged: str, caplog: pytest.LogCaptureFixture
) -> None:
    """With the prefixes of the routers that include it: an operator filters on the path a client calls."""
    things = APIRouter(prefix="/things")

    @things.get("/{thing_id}")
    def get_thing(thing_id: str) -> dict[str, str]:
        return {"id": thing_id}

    app = build_fastapi(settings=make_settings(), title="t", routers=[things], worker_threads=2)
    with caplog.at_level(logging.INFO, logger="app.access"), TestClient(app) as client:
        client.request(method, path)
    [line] = [r for r in caplog.records if r.name == "app.access"]
    assert line.__dict__["path"] == logged
