"""The API's transport guards, pinned by their values (SEC-02, SEC-08, SEC-09, API-02, API-04).

Each guard held before these tests existed, and no test failed when one changed: ``test_platform.py`` checks that four
of the six headers are present, and the job route was tested with a wrong secret and a wrong scheme, never with a secret
that is nearly right. Every expected value is written out here. A test that imports the constant it checks passes
whatever that constant is.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Any

import httpx
import pytest
from fastapi import APIRouter
from fastapi.routing import APIRoute, iter_route_contexts
from fastapi.testclient import TestClient

from app.kernel.http.app import build_fastapi
from app.kernel.jobs import Job
from tests.api_surface import SURFACE
from tests.conftest import Harness, make_settings, superuser_query
from tests.unit.test_platform_config import PRODUCTION, settings

# -- The six headers of every API response (SEC-02) ----------------------------------------------------------

SECURITY_HEADERS = {
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "referrer-policy": "no-referrer",
    "cache-control": "no-store",
    "content-security-policy": "default-src 'none'; frame-ancestors 'none'",
    "cross-origin-resource-policy": "same-origin",
}
OPERATOR = "user_a"


def assert_security_headers(response: httpx.Response) -> None:
    """Each header once, with exactly its value, on a response of any status."""
    request = response.request
    sent = {name: response.headers.get_list(name) for name in SECURITY_HEADERS}
    assert sent == {name: [value] for name, value in SECURITY_HEADERS.items()}, (
        f"{request.method} {request.url.path} answered {response.status_code}"
    )


@pytest.mark.db
def test_a_200_carries_the_six_security_headers(harness: Harness) -> None:
    response = harness.client.get("/api/v1/health")
    assert response.status_code == 200
    assert_security_headers(response)


@pytest.mark.db
def test_a_404_problem_carries_the_six_security_headers(harness: Harness) -> None:
    response = harness.client.get("/api/v1/does-not-exist")
    assert response.status_code == 404, response.text[:200]
    assert response.json()["code"] == "NOT_FOUND"
    assert_security_headers(response)


@pytest.mark.db
def test_a_413_for_a_declared_length_carries_the_six_security_headers(make_harness: Callable[..., Harness]) -> None:
    """Refused by the size limit before the request reaches a route: the limit's own response, not the app's. This
    test sees only the response, which the streamed count would give too; tests/unit/test_body_size_limit.py pins that
    the app is never reached."""
    h = make_harness({"max_request_body_bytes": 2048})
    headers = {**h.login(OPERATOR), "Content-Type": "application/json"}
    response = h.client.post("/api/v1/projects", content=b"x" * 4096, headers=headers)
    assert response.status_code == 413, response.text[:200]
    assert response.json()["code"] == "PAYLOAD_TOO_LARGE"
    assert "content-length" in {name.lower() for name in response.request.headers}
    assert_security_headers(response)


@pytest.mark.db
def test_a_413_for_a_streamed_body_carries_the_six_security_headers(make_harness: Callable[..., Harness]) -> None:
    """A chunked body declares no length; the count of what arrives refuses it, from inside the request."""
    h = make_harness({"max_request_body_bytes": 2048})

    def chunks() -> Any:
        for _ in range(4):
            yield b"x" * 1024

    headers = {**h.login(OPERATOR), "Content-Type": "application/json"}
    response = h.client.post("/api/v1/projects", content=chunks(), headers=headers)
    assert "content-length" not in {name.lower() for name in response.request.headers}
    assert response.status_code == 413, response.text[:200]
    assert response.json()["code"] == "PAYLOAD_TOO_LARGE"
    assert_security_headers(response)


CORS_HEADERS = ("access-control-allow-origin", "access-control-allow-credentials", "vary")


@pytest.mark.db
def test_a_413_is_one_problem_with_the_cors_headers_whichever_way_the_body_is_refused(
    make_harness: Callable[..., Harness],
) -> None:
    """Refused by its declared length before any route, or by the count while the route reads it: one problem, and
    the CORS headers that a 401 sent to the app's origin carries (API-04)."""
    h = make_harness({"max_request_body_bytes": 2048})
    origin = h.container.settings.app_base_url.rstrip("/")

    def chunks() -> Any:
        for _ in range(4):
            yield b"x" * 1024

    headers = {**h.login(OPERATOR), "Content-Type": "application/json", "Origin": origin}
    declared = h.client.post("/api/v1/projects", content=b"x" * 4096, headers=headers)
    streamed = h.client.post("/api/v1/projects", content=chunks(), headers=headers)
    unauthenticated = h.client.post("/api/v1/projects", json={"name": "A project"}, headers={"Origin": origin})
    assert unauthenticated.status_code == 401, unauthenticated.text[:200]
    assert unauthenticated.headers["access-control-allow-origin"] == origin
    problems = []
    for response in (declared, streamed):
        assert response.status_code == 413, response.text[:200]
        assert response.headers["content-type"] == "application/problem+json"
        body = response.json()
        assert body.pop("request_id") == response.headers["x-request-id"]
        problems.append(body)
        assert {name: response.headers.get(name) for name in CORS_HEADERS} == {
            name: unauthenticated.headers.get(name) for name in CORS_HEADERS
        }
    one_problem = {
        "type": "about:blank",
        "title": "Content Too Large",
        "status": 413,
        "code": "PAYLOAD_TOO_LARGE",
        "detail": "The request body is too large.",
    }
    assert problems == [one_problem, one_problem]


# -- A path is matched exactly (API-02) -------------------------------------------------------------------------


def trailing_slash_probes(h: Harness) -> list[str]:
    """Sends every route of ``h``'s app with a slash added, as ``METHOD path``, and returns what it sent; fails a route
    that ends in a slash, and a probe that is not the 404 problem of an unknown path.

    FastAPI's default answered such a path with an empty 307 to the path without the slash, whose Location used the
    scheme the server saw: ``http`` behind a proxy that ends TLS."""
    # tests/integration/test_mcp.py runs it with MCP on.  # pack:mcp
    unknown = h.client.get("/api/v1/does-not-exist")
    assert unknown.status_code == 404
    expected = {name: value for name, value in unknown.json().items() if name != "request_id"}
    probed: list[str] = []
    for context in iter_route_contexts(h.client.app.routes):  # type: ignore[attr-defined]
        if not isinstance(context.original_route, APIRoute) or not context.path_format or not context.methods:
            continue
        assert not context.path_format.endswith("/"), context.path_format
        path = re.sub(r"\{[^}]+\}", "x", context.path_format) + "/"
        for method in sorted(context.methods):
            response = h.client.request(method, path, headers={"X-Forwarded-Proto": "https"}, follow_redirects=False)
            assert (response.status_code, response.headers.get("location")) == (404, None), f"{method} {path}"
            assert response.headers["content-type"] == "application/problem+json"
            body = response.json()
            assert body.pop("request_id") == response.headers["x-request-id"]
            assert body == expected, f"{method} {path}"
            assert_security_headers(response)
            probed.append(f"{method} {path}")
    return probed


@pytest.mark.db
def test_every_route_with_a_trailing_slash_answers_the_404_problem_of_an_unknown_path_not_a_redirect(
    harness: Harness,
) -> None:
    """No route ends in a slash, and each one with a slash added is an unknown path, never a redirect."""
    probed = trailing_slash_probes(harness)
    assert "GET /api/v1/health/" in probed
    assert len(probed) >= SURFACE["served"] - 5, probed  # 20 in the complete template (tests/api_surface.py)


class Exploding:
    """A membership directory whose read raises what no route handles, so that the platform answers 500."""

    def list_user_memberships(self, external_user_id: str) -> Any:
        raise RuntimeError("the provider failed")


# An organization the membership mirror does not hold: resolving it reads the directory.
UNREAD_ORGANIZATION_PROJECTS = "/api/v1/orgs/org_unread/projects"


@pytest.mark.db
def test_a_500_for_an_unhandled_exception_carries_the_six_security_headers(
    make_harness: Callable[..., Harness],
) -> None:
    h = make_harness(directory=Exploding())
    response = h.client.get(UNREAD_ORGANIZATION_PROJECTS, headers=h.login(OPERATOR))
    assert response.status_code == 500, response.text[:200]
    assert response.json()["code"] == "INTERNAL_ERROR"
    assert_security_headers(response)


CORS_HEADERS = ("access-control-allow-origin", "access-control-allow-credentials", "vary")


@pytest.mark.db
@pytest.mark.parametrize("origin", ["app", "https://evil.example", None], ids=["app origin", "another", "none"])
def test_a_500_for_an_unhandled_exception_carries_the_cors_headers_a_404_to_the_same_origin_carries(
    make_harness: Callable[..., Harness], origin: str | None
) -> None:
    """The app's origin may read the 500 as it reads any other error; another origin gets no
    ``Access-Control-Allow-Origin`` (API-04, decided by the owner on 2026-12-16)."""
    h = make_harness(directory=Exploding())
    app_origin = h.container.settings.app_base_url.rstrip("/")
    sent = {"app": app_origin}.get(origin or "", origin)
    headers = {"Origin": sent} if sent else {}
    another_error = h.client.get("/api/v1/does-not-exist", headers=headers)
    assert another_error.status_code == 404, another_error.text[:200]
    response = h.client.get(UNREAD_ORGANIZATION_PROJECTS, headers={**h.login(OPERATOR), **headers})
    assert response.status_code == 500, response.text[:200]
    assert response.json()["code"] == "INTERNAL_ERROR"
    assert {name: response.headers.get(name) for name in CORS_HEADERS} == {
        name: another_error.headers.get(name) for name in CORS_HEADERS
    }
    assert response.headers.get("access-control-allow-origin") == (app_origin if origin == "app" else None)
    assert_security_headers(response)


@pytest.mark.db
def test_a_cors_preflight_carries_the_six_security_headers(harness: Harness) -> None:
    """Answered by the CORS middleware without a route; the middleware around it still adds the headers."""
    origin = harness.container.settings.app_base_url.rstrip("/")
    response = harness.client.options(
        "/api/v1/projects", headers={"Origin": origin, "Access-Control-Request-Method": "POST"}
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin  # it was a preflight the API accepts
    assert_security_headers(response)


# -- The OpenAPI document is not served in production ---------------------------------------------------------


def served(environment: str) -> TestClient:
    """The application factory's app, with one route, for the settings of a production deployment or of the tests."""
    router = APIRouter()

    @router.get("/probe")
    async def probe() -> dict[str, str]:
        return {}

    app_settings = settings(PRODUCTION) if environment == "production" else make_settings()
    app = build_fastapi(settings=app_settings, title="t", routers=[router], worker_threads=4)
    return TestClient(app)


def test_the_openapi_document_is_served_outside_production_and_in_production_it_is_not() -> None:
    """The document lists every route, the hidden ones apart: a deployment that serves the world shows no map of it."""
    production = served("production")
    assert production.get("/api/v1/probe").status_code == 200  # the app serves, so the 404 below is the document's
    refused = production.get("/api/v1/openapi.json")
    assert refused.status_code == 404, refused.text[:200]
    assert refused.json()["code"] == "NOT_FOUND"

    elsewhere = served("test")
    document = elsewhere.get("/api/v1/openapi.json")
    assert document.status_code == 200
    assert "/api/v1/probe" in document.json()["paths"]


@pytest.mark.parametrize("environment", ["production", "test"])
@pytest.mark.parametrize("path", ["/docs", "/redoc", "/api/v1/docs", "/api/v1/redoc"])
def test_the_interactive_documentation_is_served_nowhere(environment: str, path: str) -> None:
    """Swagger UI and ReDoc load their scripts from a CDN, which the API's CSP (default-src 'none') would refuse."""
    assert served(environment).get(path).status_code == 404


# -- The job secret is compared whole (ADR-0003) -----------------------------------------------------------------

CRON_SECRET = "cron-secret-test_only-transport-0123456789abcd"  # test-only value


class Counting:
    """A job that counts its runs."""

    def __init__(self) -> None:
        self.runs = 0

    def __call__(self) -> Mapping[str, int | str | bool]:
        self.runs += 1
        return {"runs": self.runs}


@pytest.fixture
def cron(make_harness: Callable[..., Harness]) -> Harness:
    return make_harness(settings_overrides={"cron_secret": CRON_SECRET})


def register(h: Harness, name: str) -> Counting:
    job = Counting()
    h.container.kernel.jobs.register(Job(name, "A job of the test.", "0 1 * * *", job))
    return job


def call(h: Harness, name: str, authorization: str) -> Any:
    return h.client.get(f"/api/v1/jobs/{name}", headers={"Authorization": authorization})


def job_rows(h: Harness) -> list[tuple[Any, ...]]:
    return superuser_query(h.database_url, "SELECT job_name FROM app.job_runs")


@pytest.mark.db
@pytest.mark.parametrize(
    "token",
    [CRON_SECRET[:-1] + "e", CRON_SECRET + "x", CRON_SECRET[:-1]],
    ids=["its last character changed", "one character more", "one character fewer"],
)
def test_a_secret_that_is_nearly_right_is_refused_and_claims_nothing(cron: Harness, token: str) -> None:
    """A comparison of a prefix, or of the shorter of the two, would let these in: only the whole secret is the secret."""
    assert token != CRON_SECRET
    job = register(cron, "known")
    response = call(cron, "known", f"Bearer {token}")
    assert response.status_code == 401, response.text[:200]
    assert response.json()["code"] == "UNAUTHENTICATED"
    assert (job.runs, job_rows(cron)) == (0, [])


@pytest.mark.db
@pytest.mark.parametrize("scheme", ["Bearer", "bearer", "BEARER"])
def test_the_scheme_of_the_job_secret_is_matched_without_regard_to_case(cron: Harness, scheme: str) -> None:
    """RFC 9110 §11.1: an authentication scheme is a case-insensitive token. Cron sends Bearer; a call by hand may not."""
    job = register(cron, "known")
    response = call(cron, "known", f"{scheme} {CRON_SECRET}")
    assert response.status_code == 200
    assert job.runs == 1
