"""Hostile input is refused, never a server error (SEC-01, SEC-08, SEC-13, API-02, T-07, T-20).

Anyone on the internet can send a request, so one that ends in a 500 costs the operator an error log, an error report
and quota for as long as it is sent. A header value is bytes. Starlette decodes it as Latin-1, so every byte is a
character, and code that hands the text to something that takes ASCII only (``hmac.compare_digest``, ``base64``, an
HTTP client) raises. A webhook signature with bytes above 0x7F did that in a provider's SDK: the public webhook answered
500 INTERNAL_ERROR and logged ``unhandled_exception`` for every such request, before any signature check could refuse it.

The sweeps send every case to every route of the app, found as ``test_platform.py`` finds them (the jobs route, which
the contract does not list, included), so a route that a module adds later, one of ``pnpm new:module`` too, is covered
without an edit here. A case passes when the status is below 500 and nothing was logged for an exception that no
handler took: the request middleware logs ``unhandled_exception`` to ``app.errors``.

The header values are ``bytes``, which httpx passes through. Starlette's test client then decodes them and encodes the
text as UTF-8, so the app reads non-ASCII text, as it would behind a server that passes the raw bytes on.
"""

from __future__ import annotations

import base64
import logging
import re
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app.modules.identity.adapters.clerk import ClerkTokenVerifier, ClerkWebhookVerifier
from tests.conftest import Harness
from tests.integration.test_platform import PUBLIC_ROUTES, SECRET_AUTHENTICATED_ROUTES, SVIX_SECRET, _api_routes

pytestmark = pytest.mark.db

CRON_SECRET = "cron-secret-test_only-hostile-input-0123456789abcd"  # test-only value
ISSUER = "https://example-app.clerk.accounts.dev"
APP_ORIGIN = "http://localhost:3000"  # APP_BASE_URL of the test settings
OPERATOR = "user_a"  # the operator tools, the diagnostics routes among them, need one

NOTHING = "00000000-0000-4000-8000-000000000000"  # an ID that names nothing, and parses as a UUID
# What a path parameter is replaced with. Any other, such as the item_id of a module that pnpm new:module generates,
# is replaced with NOTHING.
PATH_PARAMETERS = {
    "org_id": "org_probe",
    "project_id": NOTHING,
    "name": "prune-expired",  # a job that exists, so that a request with the secret would get as far as running it
    "key": "identity",  # an integration the test settings mock: its check calls no provider
}
# The routes the sweeps reach at least, and how many of them are behind a session: the core's, and those each
# integration pack adds. A sweep that lost routes fails; a module added later only adds to them.
SWEPT_AT_LEAST = [
    (16, 10),  # the core
    (1, 1),  # pack:llm
    (2, 2),  # pack:websearch
    (6, 6),  # pack:scholar
    (9, 8),  # pack:stripe
    (2, 2),  # pack:rerank
    (2, 2),  # pack:ocr
]
# The signature headers each webhook's verifier reads: one hostile case for each.
WEBHOOK_HEADERS = {
    "/api/v1/webhooks/clerk": 3,
    "/api/v1/webhooks/stripe": 1,  # pack:stripe
}


@dataclass(frozen=True)
class Hostile:
    """One kind of hostile request: the headers it adds, as bytes, and its body.

    ``signed_in``: also sent with a session, because the routes read it after their authentication.
    ``webhook``: the webhook that reads it, which answers a forgery with 400 WEBHOOK_SIGNATURE_INVALID.
    """

    name: str
    headers: dict[str, bytes]
    body: bytes | None = None
    signed_in: bool = False
    webhook: str | None = None


JSON = {"Content-Type": b"application/json"}


def hostile_cases() -> list[Hostile]:
    """Every kind of hostile request the sweeps send: non-ASCII bytes in each header the API reads, then bad bodies."""
    now = str(int(time.time())).encode()
    return [
        # pack:stripe:start
        Hostile(
            "a Stripe-Signature of non-ASCII bytes",
            {"Stripe-Signature": b"t=" + now + b",v1=" + b"\xe9" * 64},
            webhook="/api/v1/webhooks/stripe",
        ),
        # pack:stripe:end
        # The Clerk verifier needs all three svix headers, so each case gives the other two plausible values.
        Hostile(
            "an svix-id of non-ASCII bytes",
            {"svix-id": b"msg_\xe9\xe9\xe9\xe9", "svix-timestamp": now, "svix-signature": b"v1,AAAA"},
            webhook="/api/v1/webhooks/clerk",
        ),
        Hostile(
            "an svix-timestamp of non-ASCII bytes",
            {"svix-id": b"msg_0000001", "svix-timestamp": b"\xe9" * 10, "svix-signature": b"v1,AAAA"},
            webhook="/api/v1/webhooks/clerk",
        ),
        Hostile(
            "an svix-signature of non-ASCII bytes",
            {"svix-id": b"msg_0000001", "svix-timestamp": now, "svix-signature": b"v1," + b"\xe9" * 16},
            webhook="/api/v1/webhooks/clerk",
        ),
        Hostile("an Authorization token of non-ASCII bytes", {"Authorization": b"Bearer " + b"\xe9" * 40}),
        # A JWT header that parses, so that the verifier goes on to the rest: a payload and a signature that are no base64.
        Hostile(
            "an Authorization token with a JWT header and non-ASCII segments",
            {"Authorization": b"Bearer eyJhbGciOiJSUzI1NiJ9.\xe9\xe9\xe9\xe9.\xe9\xe9\xe9\xe9"},
        ),
        Hostile("an X-Request-ID of non-ASCII bytes", {"X-Request-ID": b"req-" + b"\xe9" * 12}),
        Hostile(
            "an Idempotency-Key of non-ASCII bytes",
            {"Idempotency-Key": b"\xe9" * 16, **JSON},
            body=b'{"name": "a project"}',  # a create that is valid otherwise
            signed_in=True,
        ),
        # pack:stripe:start
        Hostile(
            "an Idempotency-Key of non-ASCII bytes, with a checkout request",
            {"Idempotency-Key": b"\xe9" * 16, **JSON},
            body=b'{"plan": "pro_monthly"}',  # a checkout request that is valid otherwise
            signed_in=True,
        ),
        # pack:stripe:end
        Hostile(
            "a Content-Type of non-ASCII bytes",
            {"Content-Type": b"application/\xe9json; charset=\xe9"},
            body=b'{"name": "a project"}',
            signed_in=True,
        ),
        Hostile("a malformed JSON body", JSON, body=b"{name: nope,}", signed_in=True),
        Hostile("a truncated JSON body", JSON, body=b'{"name": "a project", "plan": "pro_mont', signed_in=True),
        Hostile("a JSON body that is not UTF-8", JSON, body=b'{"name": "\xff\xfe\x80"}', signed_in=True),
    ]


def concrete(path: str) -> str:
    return re.sub(r"\{(\w+)\}", lambda found: PATH_PARAMETERS.get(found.group(1), NOTHING), path)


def swept_routes(h: Harness) -> list[tuple[str, str]]:
    """Every route the app serves, as (method, path): the contract's operations, the routes it does not list, and
    the contract document itself, which is a route wherever the environment serves it."""
    app: Any = h.client.app
    routes = {(method, path) for method, path, _, _ in _api_routes(list(app.routes))}
    if app.openapi_url:
        routes.add(("GET", app.openapi_url))
    return sorted(routes)


def unhandled(records: list[logging.LogRecord]) -> list[logging.LogRecord]:
    """The records of an exception that no handler took: the request middleware logs them to ``app.errors``, and the
    last-resort handler under the same message."""
    return [
        r
        for r in records
        if r.levelno >= logging.ERROR and (r.name == "app.errors" or r.getMessage() == "unhandled_exception")
    ]


def what_was_raised(record: logging.LogRecord) -> str:
    if record.exc_info is None or record.exc_info[1] is None:
        return "no exception"
    error = record.exc_info[1]
    return f"{type(error).__name__}: {error}"


def headers_of(case: Hostile, session: dict[str, str] | None = None) -> list[tuple[bytes, bytes]]:
    return [(name.encode(), value.encode()) for name, value in (session or {}).items()] + [
        (name.encode(), value) for name, value in case.headers.items()
    ]


def sweep(
    h: Harness,
    caplog: pytest.LogCaptureFixture,
    routes: list[tuple[str, str]],
    cases: list[Hostile],
    session: dict[str, str] | None = None,
) -> tuple[int, list[str]]:
    """Sends each case to each route. Returns how many requests it sent and what went wrong, one line per case."""
    problems: list[str] = []
    sent = 0
    for method, path in routes:
        for case in cases:
            caplog.clear()
            response = h.client.request(method, concrete(path), headers=headers_of(case, session), content=case.body)
            sent += 1
            where = f"{method} {path} with {case.name}"
            if response.status_code >= 500:
                problems.append(f"{where}: answered {response.status_code} {response.text[:100]}")
            problems += [f"{where}: logged {r.getMessage()} ({what_was_raised(r)})" for r in unhandled(caplog.records)]
    return sent, problems


@pytest.fixture(scope="module")
def public_key() -> str:
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return (
        private.public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode()
    )


@pytest.fixture
def stranger(make_harness: Callable[..., Harness], public_key: str) -> Harness:
    """The app as a caller with no session sees it: the production token verifier, which no token of these tests
    satisfies, and both webhooks and the jobs route configured, so that a request gets past "not configured"."""
    return make_harness(
        {"cron_secret": CRON_SECRET},
        verifier=ClerkTokenVerifier(issuer=ISSUER, authorized_parties=[APP_ORIGIN], jwt_public_key=public_key),
        identity_webhook_verifier=ClerkWebhookVerifier(SVIX_SECRET),
    )


@pytest.fixture
def signed_in(make_harness: Callable[..., Harness]) -> Harness:
    """The same, with the sessions of the tests (the table verifier), and one user an operator. The limits of a user
    are at their highest, so that no request is answered 429 before the route it was sent to reads it."""
    return make_harness(
        {
            "cron_secret": CRON_SECRET,
            "diagnostics_operator_ids": OPERATOR,
            "writes_per_user_per_minute": 600,
            "llm_checks_per_user_per_minute": 600,  # pack:llm
            "websearch_searches_per_user_per_minute": 600,  # pack:websearch
            "rerank_calls_per_user_per_minute": 600,  # pack:rerank
            "scholar_searches_per_user_per_minute": 600,  # pack:scholar
        },
        identity_webhook_verifier=ClerkWebhookVerifier(SVIX_SECRET),
    )


def test_the_sweep_reaches_every_route_of_the_app(stranger: Harness) -> None:
    """The sweeps are only as good as their list of routes: the contract's operations, the hidden ones, the document."""
    routes = swept_routes(stranger)
    app: Any = stranger.client.app
    documented = {
        (method.upper(), path) for path, operations in app.openapi()["paths"].items() for method in operations
    }
    assert documented <= set(routes)
    assert {
        ("GET", "/api/v1/jobs/{name}"),  # hidden from the contract
        ("GET", "/api/v1/openapi.json"),  # a plain route, not an operation
        ("POST", "/api/v1/webhooks/stripe"),  # pack:stripe
        ("POST", "/api/v1/webhooks/clerk"),
    } <= set(routes)
    assert len(routes) >= sum(every for every, _ in SWEPT_AT_LEAST)
    assert len(hostile_cases()) >= 10


def test_no_route_answers_hostile_input_from_a_stranger_with_a_server_error(
    stranger: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    """SEC-01, SEC-08, SEC-13: every case to every route, with no session. For a route behind a session that is the
    gate: what a stranger can make it do before it refuses. The public routes, the webhooks among them, read the input."""
    caplog.set_level(logging.ERROR)
    routes, cases = swept_routes(stranger), hostile_cases()
    sent, problems = sweep(stranger, caplog, routes, cases)
    assert len(routes) >= sum(every for every, _ in SWEPT_AT_LEAST)
    assert sent == len(routes) * len(cases), f"only {sent} requests were sent"
    assert not problems, "\n".join(problems)


def test_no_route_answers_hostile_input_from_a_signed_in_user_with_a_server_error(
    signed_in: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    """SEC-01, SEC-08, API-02: past the gate, the routes read the body, the Content-Type and the Idempotency-Key."""
    caplog.set_level(logging.ERROR)
    public = PUBLIC_ROUTES | SECRET_AUTHENTICATED_ROUTES
    behind_a_session = [route for route in swept_routes(signed_in) if route not in public]
    cases = [case for case in hostile_cases() if case.signed_in]
    sent, problems = sweep(signed_in, caplog, behind_a_session, cases, signed_in.login(OPERATOR))
    assert len(behind_a_session) >= sum(behind for _, behind in SWEPT_AT_LEAST)
    assert sent == len(behind_a_session) * len(cases), f"only {sent} requests were sent"
    assert not problems, "\n".join(problems)


def cursor(row: str) -> str:
    """A pagination cursor of the shape the API mints, holding ``row`` instead of a row's time and ID."""
    return base64.urlsafe_b64encode(row.encode()).decode().rstrip("=")


# A cursor and a page size are the caller's to send back, and nothing says they send back what they got.
HOSTILE_QUERIES = [
    *(
        f"cursor={cursor(f'{moment}|{NOTHING}')}"
        for moment in (
            "2026-01-01T00:00:00+23:00",  # a UTC offset no database takes
            "0001-01-01T00:00:00+15:59",  # before the first year, in UTC
            "9999-12-31T23:59:59.999999-15:59",
            "2026-01-01T00:00:00",  # no offset
            "2026-01-01",
        )
    ),
    f"cursor={cursor('2026-01-01T00:00:00+00:00|not-an-id')}",
    f"cursor={cursor('2026-01-01T00:00:00+00:00')}",
    "cursor=%ff%fe",
    "cursor=====",
    "cursor=" + "A" * 201,
    "limit=0",
    "limit=-1",
    "limit=101",
    "limit=" + "9" * 30,
    "limit=1e3",
]


def test_no_list_answers_a_hostile_cursor_or_page_size_with_a_server_error(
    signed_in: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    """API-02, API-03: a cursor is checked before the database reads it, and a page size before the query."""
    caplog.set_level(logging.ERROR)
    reads = [(method, path) for method, path in swept_routes(signed_in) if method == "GET"]
    session = signed_in.login(OPERATOR)
    problems = []
    for method, path in reads:
        for query in HOSTILE_QUERIES:
            caplog.clear()
            response = signed_in.client.request(method, f"{concrete(path)}?{query}", headers=session)
            where = f"{method} {path}?{query}"
            if response.status_code >= 500 and path != "/api/v1/ready":
                problems.append(f"{where}: answered {response.status_code} {response.text[:100]}")
            problems += [f"{where}: logged {r.getMessage()} ({what_was_raised(r)})" for r in unhandled(caplog.records)]
    assert ("GET", "/api/v1/projects") in reads
    assert not problems, "\n".join(problems[:20])
    for query in HOSTILE_QUERIES[:4]:  # of the right shape: the database answers them, so the sweep reaches it
        reached = signed_in.client.get(f"/api/v1/projects?{query}", headers=session)
        assert reached.status_code == 200, f"{query}: {reached.text}"


def test_a_webhook_signature_of_non_ascii_bytes_is_refused_as_a_forgery(
    stranger: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    """SEC-13, T-07: a signature that is not valid is 400 WEBHOOK_SIGNATURE_INVALID, whatever it holds. The sweep
    asks for "below 500"; this asks for the answer the contract gives."""
    # BILL-08 for billing's webhook.  # pack:stripe
    caplog.set_level(logging.WARNING)
    forgeries = [case for case in hostile_cases() if case.webhook]
    assert Counter(case.webhook for case in forgeries) == WEBHOOK_HEADERS
    for case in forgeries:
        caplog.clear()
        response = stranger.client.post(case.webhook or "", headers=headers_of(case), content=b'{"type":"x"}')
        assert (response.status_code, response.json()["code"]) == (400, "WEBHOOK_SIGNATURE_INVALID"), case.name
        assert response.headers["content-type"] == "application/problem+json", case.name
        assert unhandled(caplog.records) == [], case.name
