"""OBS-02 / OBS-08: performance traces reach Sentry scrubbed, like error events.

Transactions (and the spans inside them) skip ``before_send``. Their names,
request data, span descriptions and span data can hold URLs with query
strings: Clerk tickets, handshake tokens, providers' session IDs, API keys.
"""

from __future__ import annotations

import copy
import json
import logging
import uuid
from typing import Any

import pytest
import sentry_sdk
from fastapi.testclient import TestClient
from sentry_sdk.envelope import Envelope
from sentry_sdk.integrations.asgi import SentryAsgiMiddleware
from sentry_sdk.transport import Transport

from app.kernel.http.middleware import RequestContextMiddleware
from app.kernel.infrastructure import sentry as adapter
from app.kernel.infrastructure.redaction import MAX_TEXT_LENGTH, REDACTED, TRUNCATED, redact_text
from app.kernel.infrastructure.sentry import (
    MAX_SPAN_TEXT,
    scrub_breadcrumb,
    scrub_event,
    scrub_transaction,
    sentry_options,
    tag_transaction,
)
from app.kernel.request_context import bind_tenant
from tests.conftest import make_settings
from tests.cpu_budget import within

DSN = "https://public@o0.ingest.example/0"
TICKET = "CANARYTICKET42"
EMAIL = "canary.person@example.com"
TOKEN = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJDQU5BUlkifQ.c2lnbmF0dXJlQ0FOQVJZ"
SECRET = "sk_" + "live_CANARY1234567890"
CANARIES = [TICKET, EMAIL, TOKEN, SECRET, "CANARY"]
TRACE_ID = "771a43a4192642f0b136d5159a501700"


def assert_clean(value: Any) -> None:
    text = json.dumps(value, default=str)
    assert not [canary for canary in CANARIES if canary in text], text


def transaction_event(source: str = "url") -> dict[str, Any]:
    """A transaction as sentry-sdk 2.72 builds it, with tokens wherever they can appear.

    Its name is the request's URL (``source`` "url"), as the SDK names a request no route matched, unless ``source``
    says the name came from elsewhere ("custom": a name the application set)."""
    return {
        "type": "transaction",
        "transaction": f"GET /api/v1/invites/{EMAIL}?__clerk_ticket={TICKET}",
        "transaction_info": {"source": source},
        "contexts": {
            "trace": {
                "trace_id": TRACE_ID,
                "span_id": "bf25ad57950b5e81",
                "parent_span_id": "b6b1f6f6f6f6f6f6",
                "op": "http.server",
                "description": None,
                "origin": "auto.http.starlette",
                "status": "ok",
                # Received from the caller in the baggage header, and sent on in the envelope header.
                "dynamic_sampling_context": {
                    "trace_id": TRACE_ID,
                    "public_key": "public",
                    "sample_rate": "1.0",
                    "sampled": "true",
                    "transaction": f"GET /sign-up?__clerk_ticket={TICKET}",
                    "release": f"web@1 https://app.example.com/sign-up?__clerk_ticket={TICKET}",
                },
                "data": {
                    "thread.id": "8274370944",
                    "thread.name": "MainThread",
                    "http.response.status_code": 200,
                    "url": f"https://api.example.com/api/v1/x?token={TICKET}",
                },
            },
            "response": {"status_code": 200},
        },
        "tags": {"asgi.type": "http", "note": f"for {EMAIL}"},
        "extra": {"payload": {"email": EMAIL, "list": [TOKEN]}},
        "user": {"id": "user_1", "email": EMAIL, "ip_address": "203.0.113.7"},
        "request": {
            "method": "GET",
            "url": f"https://api.example.com/api/v1/invites?__clerk_ticket={TICKET}#{TICKET}",
            "query_string": f"__clerk_ticket={TICKET}",
            "fragment": TICKET,
            "headers": {"Authorization": f"Bearer {TOKEN}", "Accept": "application/json"},
            "cookies": {"__session": TOKEN},
            "env": {"REMOTE_ADDR": "203.0.113.7"},
        },
        "spans": [
            {
                # An outgoing request, as the httpx and stdlib integrations record it.
                "trace_id": TRACE_ID,
                "span_id": "b681dd5fa19ffcf8",
                "parent_span_id": "bf25ad57950b5e81",
                "same_process_as_parent": True,
                "op": "http.client",
                "description": "GET https://api.clerk.com/v1/users",
                "start_timestamp": "2026-10-15T19:01:24.750381Z",
                "timestamp": "2026-10-15T19:01:24.750408Z",
                "origin": "auto.http.httpx",
                "status": "ok",
                "tags": {"status": "ok"},
                "data": {
                    "http.method": "GET",
                    "url": "https://api.clerk.com/v1/users",
                    "http.query": f"email_address={EMAIL}&__clerk_ticket={TICKET}",
                    "http.fragment": TICKET,
                    "http.response.status_code": 200,
                    "reason": "OK",
                    "thread.id": "8274370944",
                },
            },
            {
                # A span with OpenTelemetry attribute names and a URL in its description.
                "op": "http.server",
                "description": f"POST /api/v1/webhooks/clerk?token={TICKET}",
                "data": {
                    "http.url": f"https://api.example.com/api/v1/webhooks/clerk?token={TICKET}",
                    "http.target": f"/api/v1/webhooks/clerk?token={TICKET}",
                    "url.full": f"https://api.example.com/x?__clerk_handshake={TOKEN}#{TICKET}",
                    "url.query": f"__clerk_db_jwt={TOKEN}",
                    "url.fragment": TICKET,
                    "url.path": "/x",
                    "url": f"api.example.com/hooks?ticket={TICKET}",
                    "user.email": EMAIL,
                    "user.id": "user_1",
                    "server.address": "api.example.com",
                },
            },
            {
                "op": "db",
                "description": f"SELECT id FROM users WHERE email = '{EMAIL}'",
                "data": {"db.system": "postgresql", "db.params": [EMAIL, SECRET], "token": TICKET},
            },
        ],
        "measurements": {},
        "environment": "test",
    }


def test_sentry_scrubs_transactions_and_sends_every_span_inside_one() -> None:
    options = sentry_options(make_settings(error_reporting_mode="sandbox", sentry_dsn=DSN))
    assert options["before_send_transaction"] is scrub_transaction
    # Streamed spans would skip before_send_transaction.
    assert options["trace_lifecycle"] == "static"


def test_sentry_adds_no_trace_header_to_an_outgoing_call() -> None:
    """Without a list, sentry-sdk adds sentry-trace and baggage to every call (test_telemetry_wire.py sends some)."""
    options = sentry_options(make_settings(error_reporting_mode="sandbox", sentry_dsn=DSN))
    assert options["trace_propagation_targets"] == []


class TestScrubTransaction:
    def test_no_token_or_personal_data_is_left(self) -> None:
        assert_clean(scrub_transaction(transaction_event(), {}))

    def test_urls_keep_only_their_origin_and_path(self) -> None:
        """A name the application set (source "custom") is kept, as its request's path is, without what follows."""
        scrubbed = scrub_transaction(transaction_event("custom"), {})
        assert scrubbed["transaction"] == f"GET /api/v1/invites/{REDACTED}"
        assert scrubbed["request"] == {
            "method": "GET",
            "url": "https://api.example.com/api/v1/invites",
            "headers": {"Authorization": REDACTED, "Accept": "application/json"},
            "cookies": REDACTED,
            "env": REDACTED,
        }
        trace = scrubbed["contexts"]["trace"]
        assert trace["dynamic_sampling_context"]["transaction"] == "GET /sign-up"
        assert trace["dynamic_sampling_context"]["release"] == "web@1 https://app.example.com/sign-up"
        assert trace["data"]["url"] == "https://api.example.com/api/v1/x"

    def test_a_request_no_route_matched_is_unmatched_and_keeps_only_its_origin(self) -> None:
        """OBS-02: a name that is the request's URL (no route matched) becomes ``unmatched``, and its request's URL
        keeps no path: a scanner's probe or a token in a path never reaches Sentry. The URLs of the trace context
        and the spans are scrubbed as before."""
        scrubbed = scrub_transaction(transaction_event(), {})
        assert scrubbed["transaction"] == "unmatched"
        assert scrubbed["transaction_info"] == {"source": "custom"}
        assert scrubbed["request"] == {
            "method": "GET",
            "url": "https://api.example.com",
            "headers": {"Authorization": REDACTED, "Accept": "application/json"},
            "cookies": REDACTED,
            "env": REDACTED,
        }
        assert "invites" not in json.dumps({k: scrubbed[k] for k in ("transaction", "request")})
        trace = scrubbed["contexts"]["trace"]
        assert trace["dynamic_sampling_context"]["transaction"] == "GET /sign-up"
        assert trace["data"]["url"] == "https://api.example.com/api/v1/x"
        assert scrubbed["spans"][0]["description"] == "GET https://api.clerk.com/v1/users"

    def test_spans_drop_query_strings_fragments_and_user_fields(self) -> None:
        client, server, db = scrub_transaction(transaction_event(), {})["spans"]
        assert client["description"] == "GET https://api.clerk.com/v1/users"
        assert client["data"] == {
            "http.method": "GET",
            "url": "https://api.clerk.com/v1/users",
            "http.response.status_code": 200,
            "reason": "OK",
            "thread.id": "8274370944",
        }
        assert server["description"] == "POST /api/v1/webhooks/clerk"
        assert server["data"] == {
            "http.url": "https://api.example.com/api/v1/webhooks/clerk",
            "http.target": "/api/v1/webhooks/clerk",
            "url.full": "https://api.example.com/x",
            "url.path": "/x",
            "url": "api.example.com/hooks",
            "server.address": "api.example.com",
        }
        assert db["description"] == f"SELECT id FROM users WHERE email = '{REDACTED}'"
        assert db["data"] == {"db.system": "postgresql", "db.params": [REDACTED, REDACTED], "token": REDACTED}

    @pytest.mark.parametrize("source", ["url", "custom"])
    def test_everything_else_is_kept(self, source: str) -> None:
        event, scrubbed = transaction_event(source), scrub_transaction(transaction_event(source), {})
        assert "user" not in scrubbed
        for key in ("type", "measurements", "environment"):
            assert scrubbed[key] == event[key]
        # A name the application set stays its own; an unmatched request's name is now one too (OBS-02).
        assert scrubbed["transaction_info"] == {"source": "custom"}
        trace = scrubbed["contexts"]["trace"]
        for key in ("trace_id", "span_id", "parent_span_id", "op", "description", "origin", "status"):
            assert trace[key] == event["contexts"]["trace"][key]
        assert trace["data"]["thread.name"] == "MainThread"
        assert scrubbed["contexts"]["response"] == {"status_code": 200}
        assert scrubbed["tags"] == {"asgi.type": "http", "note": f"for {REDACTED}"}
        span = scrubbed["spans"][0]
        for key in ("trace_id", "span_id", "parent_span_id", "same_process_as_parent", "op", "origin", "status"):
            assert span[key] == event["spans"][0][key]

    @pytest.mark.parametrize(("source", "name"), [("custom", "GET /a/"), ("url", "unmatched")])
    def test_megabyte_values_are_scrubbed_in_well_under_100_ms(self, source: str, name: str) -> None:
        """OBS-06: the scrubber's work stays bounded whatever a span holds."""
        # Without the cap, a quadratic pattern would take minutes on these values rather than fail.
        assert redact_text("x " * MAX_TEXT_LENGTH).endswith(TRUNCATED)
        event = transaction_event(source)
        event["transaction"] = "GET /" + "a/?#" * 250_000
        event["request"]["url"] = "https://api.example.com/" + "a/?#" * 250_000
        description, url = "GET /" + "eyJ-" * 250_000, "https://h/?" + "a@" * 500_000
        event["spans"] = [{"description": description, "data": {"url": url, "note": url[8:]}} for _ in range(10)]
        # A copy each time: the scrubber changes the event it is given, and a second run would find it short.
        scrubbed = within(0.1, lambda: scrub_transaction(copy.deepcopy(event), {}))
        assert scrubbed["transaction"] == name
        assert scrubbed["spans"][0]["data"]["url"] == "https://h/"


# The IDs of the providers, as they appear in the paths of calls the API makes.
CLERK_USER, CLERK_ORG = "user_CANARYCLERKUSER1", "org_CANARYCLERKORG1"
STRIPE_CUSTOMER, STRIPE_SESSION = "cus_CANARYCUSTOMER1", "cs_test_CANARYSESSION1"  # pack:stripe
# An ID with a mode in it, as some providers give their objects: two underscores.
SESSION_IN_TEST_MODE = "sess_test_CANARYSESSION1"


class TestProviderIds:
    """A path holds the IDs of the provider it calls and of the organization it is about; Sentry gets ``{id}`` for each."""

    ROUTE = "/api/v1/orgs/{org_id}/projects"

    @staticmethod
    def request_event(transaction: str, source: str, url: str, **extra: Any) -> dict[str, Any]:
        trace = {"trace_id": TRACE_ID, "span_id": "bf25ad57950b5e81", "op": "http.server"}
        return {
            "transaction": transaction,
            "transaction_info": {"source": source},
            "request": {"method": "GET", "url": url},
            "contexts": {"trace": trace},
            **extra,
        }

    @pytest.mark.parametrize(
        ("url", "scrubbed"),
        [
            pytest.param(
                f"https://api.clerk.com/v1/users/{CLERK_USER}/organization_memberships",
                "https://api.clerk.com/v1/users/{id}/organization_memberships",
                id="a Clerk user",
            ),
            pytest.param(
                f"https://api.clerk.com/v1/users/{CLERK_USER}",
                "https://api.clerk.com/v1/users/{id}",
                id="a Clerk user, at the end",
            ),
            pytest.param(
                f"https://api.example.com/v1/sessions/{SESSION_IN_TEST_MODE}/expire",
                "https://api.example.com/v1/sessions/{id}/expire",
                id="an ID with its mode, which has two underscores",
            ),
            pytest.param(
                f"https://api.clerk.com/v1/organizations/{CLERK_ORG}?include_members_count=true",
                "https://api.clerk.com/v1/organizations/{id}",
                id="a Clerk organization, before a query string",
            ),
            # pack:stripe:start
            pytest.param(
                f"https://api.stripe.com/v1/customers/{STRIPE_CUSTOMER}",
                "https://api.stripe.com/v1/customers/{id}",
                id="a Stripe customer, at the end",
            ),
            pytest.param(
                f"https://api.stripe.com/v1/checkout/sessions/{STRIPE_SESSION}/expire",
                "https://api.stripe.com/v1/checkout/sessions/{id}/expire",
                id="a Checkout Session, which has two underscores",
            ),
            pytest.param(
                f"https://api.stripe.com/v1/prices/price_{'1Abc' * 6}?expand[]=product",
                "https://api.stripe.com/v1/prices/{id}",
                id="a price, before a query string",
            ),
            # pack:stripe:end
            pytest.param(
                f"https://api.example.com/v1/{CLERK_USER}/a/{CLERK_ORG}/b",
                "https://api.example.com/v1/{id}/a/{id}/b",
                id="two IDs of a kind nobody listed",
            ),
            pytest.param(
                "https://api.clerk.com/v1/jwks",
                "https://api.clerk.com/v1/jwks",
                id="a path without an ID",
            ),
            # pack:stripe:start
            pytest.param(
                "https://api.stripe.com/v1/billing_portal/configurations",
                "https://api.stripe.com/v1/billing_portal/configurations",
                id="a Stripe path without an ID",
            ),
            # pack:stripe:end
            pytest.param(
                "https://api.clerk.com/v1/users/me/organization_memberships",
                "https://api.clerk.com/v1/users/me/organization_memberships",
                id="a segment that is a word",
            ),
            pytest.param(
                "https://api.example.com/v1/user_short/org_1234567/a_b",
                "https://api.example.com/v1/user_short/org_1234567/a_b",
                id="segments too short to be IDs",
            ),
            pytest.param(
                "https://api.example.com/v1/orgs/{org_id}/projects/{project_id}",
                "https://api.example.com/v1/orgs/{org_id}/projects/{project_id}",
                id="a route template",
            ),
        ],
    )
    def test_a_path_segment_shaped_like_an_id_is_replaced(self, url: str, scrubbed: str) -> None:
        crumb = {"type": "http", "category": "httplib", "data": {"url": url, "http.method": "GET"}}
        assert scrub_breadcrumb(crumb, {})["data"]["url"] == scrubbed
        span = {"op": "http.client", "description": f"GET {url}", "data": {"url": url}}
        [scrubbed_span] = scrub_transaction({"type": "transaction", "spans": [span]}, {})["spans"]
        assert scrubbed_span["description"] == f"GET {scrubbed}"
        assert scrubbed_span["data"]["url"] == scrubbed

    @pytest.mark.parametrize(
        "origin",
        [
            pytest.param("https://api.example.com", id="a host"),
            pytest.param("http://127.0.0.1:8000", id="a port"),
            # The SDK builds the URL from the Host header, which a caller sets: it must not stop the report.
            pytest.param("http://[::1", id="a malformed host, which urllib.parse refuses"),
        ],
    )
    def test_the_url_of_a_matched_route_is_its_template(self, origin: str) -> None:
        url = f"{origin}/api/v1/orgs/{CLERK_ORG}/projects?limit=5&cursor=abc"
        for scrub, extra in ((scrub_transaction, {"type": "transaction"}), (scrub_event, {})):
            event = self.request_event(self.ROUTE, "route", url, **extra)
            scrubbed = scrub(event, {})
            assert_clean(scrubbed)
            assert scrubbed["request"]["url"] == f"{origin}/api/v1/orgs/{{org_id}}/projects"
            assert scrubbed["transaction"] == self.ROUTE

    @pytest.mark.parametrize(
        ("transaction", "source", "url", "kept"),
        [
            pytest.param(
                f"/api/v1/orgs/{CLERK_ORG}/nothing",
                "custom",
                f"https://api.example.com/api/v1/orgs/{CLERK_ORG}/nothing",
                "https://api.example.com/api/v1/orgs/{id}/nothing",
                id="a name the application set: the path stays, without its IDs",
            ),
            pytest.param(
                "GET /api/v1/other",
                "route",
                "https://api.example.com/api/v1/orgs/org_ABCDEFGHIJ/projects",
                "https://api.example.com/api/v1/orgs/{id}/projects",
                id="a transaction name that is not a path",
            ),
            pytest.param(
                "/api/v1/other",
                "component",
                "https://api.example.com/api/v1/real",
                "https://api.example.com/api/v1/real",
                id="a name that is not a route's",
            ),
            pytest.param(
                "/api/v1/x", "route", "/api/v1/real/user_ABCDEFGHIJ", "/api/v1/x", id="a URL without an origin"
            ),
        ],
    )
    def test_a_request_without_a_route_template_keeps_its_path_without_ids(
        self, transaction: str, source: str, url: str, kept: str
    ) -> None:
        scrubbed = scrub_event(self.request_event(transaction, source, url), {})
        assert scrubbed["request"]["url"] == kept
        assert "user_ABCDEFGHIJ" not in json.dumps(scrubbed)

    @pytest.mark.parametrize(
        ("source", "name"),
        [("custom", "/api/v1/orgs/{id}/nothing"), ("url", "unmatched")],
        ids=["a name the application set", "a request no route matched"],
    )
    def test_ids_in_the_transaction_name_and_the_trace_context_are_replaced(self, source: str, name: str) -> None:
        event = self.request_event(f"/api/v1/orgs/{CLERK_ORG}/nothing", source, "https://h/x")
        event["contexts"]["trace"]["dynamic_sampling_context"] = {"transaction": f"/api/v1/orgs/{CLERK_ORG}/nothing"}
        scrubbed = scrub_event(event, {})
        assert scrubbed["transaction"] == name
        assert scrubbed["contexts"]["trace"]["dynamic_sampling_context"]["transaction"] == "/api/v1/orgs/{id}/nothing"


# What a scanner tries, and what a careless link puts in a path: none of it is a route.
PROBES = [
    pytest.param("/.env", id="a probe for a file"),
    pytest.param("/wp-login.php?redirect_to=%2Fadmin", id="a probe with a query"),
    pytest.param("/api/v1/reset/CANARYRESETTOKEN7", id="an opaque token in a path"),
    pytest.param(f"/api/v1/orgs/{CLERK_ORG}/nothing", id="a provider's ID in a path"),
    pytest.param(f"/api/v1/invites/{EMAIL}#{TICKET}", id="an email address in a path, and a fragment"),
    pytest.param("/api/v1/projects/", id="a trailing slash"),
]


class TestUnmatchedRequests:
    """OBS-02: a request no route matched reaches Sentry as ``unmatched``, with its origin and no path.

    The SDK names a request's transaction after its URL (source "url") only when no route matched it: a matched
    route's transaction carries the route's template (``TestProviderIds``). The ``{id}`` rule and redaction cannot
    recognize every token a path can hold, so the path goes. The platform's request log keeps it.
    """

    @pytest.mark.parametrize("path", PROBES)
    @pytest.mark.parametrize("scrub", [scrub_event, scrub_transaction], ids=["error event", "transaction"])
    def test_its_name_is_unmatched_and_its_url_its_origin(self, scrub: Any, path: str) -> None:
        origin = "https://api.example.com"
        trace = {"trace_id": TRACE_ID, "span_id": "bf25ad57950b5e81", "op": "http.server"}
        event = {
            "transaction": f"{origin}{path}",
            "transaction_info": {"source": "url"},
            "request": {"method": "GET", "url": f"{origin}{path}", "query_string": path.partition("?")[2]},
            "contexts": {"trace": trace},
            "spans": [],
        }
        scrubbed = scrub(event, {})
        assert scrubbed["transaction"] == "unmatched"
        assert scrubbed["transaction_info"] == {"source": "custom"}
        assert scrubbed["request"] == {"method": "GET", "url": origin}
        sent = json.dumps(scrubbed)
        assert path.strip("/").split("/")[-1].partition("?")[0] not in sent
        assert_clean(scrubbed)

    @pytest.mark.parametrize(
        "url",
        [
            "/x/CANARYPATH",
            # The target of `OPTIONS *<anything>`, which uvicorn passes on, follows the host directly.
            "http://localhost:8000*CANARYPATH",
            "http://localhost*CANARYPATH",
            "https://someone:CANARYPATH@api.example.com/",
        ],
    )
    def test_a_url_without_an_origin_is_dropped(self, url: str) -> None:
        event = {"transaction": url, "transaction_info": {"source": "url"}, "request": {"url": url}}
        scrubbed = scrub_event(event, {})
        assert scrubbed["transaction"] == "unmatched"
        assert scrubbed["request"] == {}

    @pytest.mark.parametrize("origin", ["http://localhost:8000", "http://[::1]:8000", "https://api.example.com"])
    def test_an_origin_with_a_port_or_an_address_is_kept(self, origin: str) -> None:
        event = {"transaction": f"{origin}/x", "transaction_info": {"source": "url"}, "request": {"url": f"{origin}/x"}}
        assert scrub_event(event, {})["request"] == {"url": origin}

    def test_the_real_sdk_names_a_request_no_route_matched_unmatched(self) -> None:
        """Through Sentry's ASGI middleware, which names a request after its URL until a framework names its route
        (none does here): the transaction and an error event of the request alike."""

        async def fails_on_boom(scope: dict[str, Any], receive: Any, send: Any) -> None:
            if scope["path"].endswith("/boom"):
                sentry_sdk.capture_exception(ValueError("probe failed"))
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

        items = _traced(
            RequestContextMiddleware(fails_on_boom), "/api/v1/reset/CANARYRESETTOKEN7?token=x", "/.git/CANARYPROBE/boom"
        )
        transactions = [item for item in items if item.get("type") == "transaction"]
        [event] = [item for item in items if "exception" in item]
        assert len(transactions) == 2
        for item in [*transactions, event]:
            assert item["transaction"] == "unmatched"
            assert item["request"]["url"] == "http://testserver"
            assert item["tags"]["request_id"].startswith("req-tagged-")
        assert "CANARY" not in json.dumps(items)


class TestScrubbingCost:
    """OBS-06: before_send_transaction runs where a request's transaction ends, on the event loop.

    The SDK sends up to 1,000 spans per transaction (max_spans), with text of
    any length, and a caller can have any request traced (sentry-trace ...-1).
    """

    SPANS = 1_000

    @pytest.fixture
    def read(self, monkeypatch: pytest.MonkeyPatch) -> list[str]:
        """The text each call hands to redact_text, up to where it stops reading."""
        read: list[str] = []

        def recording(value: str, *, max_length: int = MAX_TEXT_LENGTH) -> str:
            read.append(value[:max_length])
            return redact_text(value, max_length=max_length)

        monkeypatch.setattr(adapter, "redact_text", recording)
        return read

    @staticmethod
    def transaction(descriptions: list[str]) -> dict[str, Any]:
        spans = [
            {
                "trace_id": TRACE_ID,
                "span_id": f"{i:016x}",
                "parent_span_id": "bf25ad57950b5e81",
                "same_process_as_parent": True,
                "op": "db",
                "description": description,
                "start_timestamp": f"2026-10-15T19:01:24.{i:06d}Z",
                "timestamp": f"2026-10-15T19:01:25.{i:06d}Z",
                "origin": "auto.db.sqlalchemy",
                "status": "ok",
                "data": {"db.system": "postgresql", "thread.name": "MainThread", "url": f"https://h/{i}?token={i}"},
            }
            for i, description in enumerate(descriptions)
        ]
        trace = {"trace_id": TRACE_ID, "span_id": "bf25ad57950b5e81", "op": "http.server"}
        return {"type": "transaction", "transaction": "GET /x", "contexts": {"trace": trace}, "spans": spans}

    def test_a_transaction_at_the_span_limit_is_scrubbed_within_a_text_budget(self, read: list[str]) -> None:
        # Distinct queries of nearly 4 KB, each holding an address: 4 MB of text in all.
        descriptions = [f"SELECT {i} FROM t WHERE email = '{EMAIL}'" + " AND n = $1" * 360 for i in range(self.SPANS)]
        event = self.transaction(descriptions)

        def scrub() -> Any:
            read.clear()  # what this run reads, not what one before it read
            return scrub_transaction(copy.deepcopy(event), {})

        scrubbed = within(0.1, scrub)

        assert sum(map(len, read)) <= MAX_SPAN_TEXT + 64  # the transaction's name and its trace context
        assert_clean(scrubbed)
        spans = scrubbed["spans"]
        assert spans[0]["description"] == descriptions[0].replace(EMAIL, REDACTED)
        assert spans[-1]["description"] == TRUNCATED
        assert spans[-1]["data"] == {"db.system": "postgresql", "thread.name": "MainThread", "url": TRUNCATED}
        for span, original in zip(spans, event["spans"], strict=True):
            # IDs and timestamps stay whole, and text seen before the budget ran out is kept.
            for key in ("trace_id", "span_id", "parent_span_id", "start_timestamp", "timestamp", "op", "status"):
                assert span[key] == original[key]

    def test_text_repeated_across_spans_is_scrubbed_once(self, read: list[str]) -> None:
        """A query run in a loop (an N+1) keeps its description on every span, however long the loop."""
        query = f"SELECT id FROM projects WHERE owner = '{EMAIL}' AND name LIKE $1" + " OR name LIKE $1" * 240
        scrubbed = scrub_transaction(self.transaction([query] * self.SPANS), {})
        expected = query.replace(EMAIL, REDACTED)
        assert [span["description"] for span in scrubbed["spans"]] == [expected] * self.SPANS
        assert read.count(query) == 1


@pytest.mark.parametrize(
    ("source", "name", "url"),
    [
        ("custom", f"GET /api/v1/invites/{REDACTED}", "https://api.example.com/api/v1/invites"),
        ("url", "unmatched", "https://api.example.com"),
    ],
    ids=["a name the application set", "a request no route matched"],
)
def test_error_events_scrub_urls_and_the_trace_context_like_transactions(source: str, name: str, url: str) -> None:
    event = transaction_event(source)
    for key in ("type", "spans"):
        event.pop(key)
    event["exception"] = {"values": [{"type": "ValueError", "value": f"failed for {EMAIL}"}]}
    scrubbed = scrub_event(event, {})
    assert_clean(scrubbed)
    assert scrubbed["transaction"] == name
    assert scrubbed["request"]["url"] == url
    assert scrubbed["contexts"]["trace"]["dynamic_sampling_context"]["transaction"] == "GET /sign-up"


def test_error_events_send_no_trace_context_data() -> None:
    """Like any other context's ``data``; only a transaction keeps it (its root span's), scrubbed like a span's."""
    trace = {
        "trace_id": TRACE_ID,
        "span_id": "bf25ad57950b5e81",
        "op": "http.server",
        "data": {"thread.name": "MainThread", "customer": "Jane Q. Public", "note": "https://h/p?opaque=OPAQUE"},
    }
    event = {"exception": {"values": [{"type": "ValueError", "value": "x"}]}, "contexts": {"trace": trace}}
    assert scrub_event(copy.deepcopy(event), {})["contexts"]["trace"] == {**trace, "data": REDACTED}
    transaction = {"type": "transaction", "contexts": {"trace": copy.deepcopy(trace)}, "spans": []}
    assert scrub_transaction(transaction, {})["contexts"]["trace"]["data"] == {
        "thread.name": "MainThread",
        "customer": "Jane Q. Public",
        "note": "https://h/p",
    }


def test_http_breadcrumbs_keep_no_query_string_or_fragment() -> None:
    """The httpx and stdlib integrations record each outgoing request's raw query in a breadcrumb."""
    crumb = {
        "type": "http",
        "category": "httplib",
        "data": {
            "http.method": "GET",
            "url": f"https://api.example.com/v1/items?key={TICKET}",
            "http.query": f"key={TICKET}",
            "http.fragment": TICKET,
            "http.status_code": 200,
            "reason": "OK",
        },
    }
    scrubbed = scrub_breadcrumb(crumb, {})
    assert scrubbed["data"] == {
        "http.method": "GET",
        "url": "https://api.example.com/v1/items",
        "http.status_code": 200,
        "reason": "OK",
    }


class _Capture(Transport):
    def __init__(self) -> None:
        super().__init__()
        self.envelopes: list[Envelope] = []

    def capture_envelope(self, envelope: Envelope) -> None:
        self.envelopes.append(envelope)


def _app(propagated: list[str | None]) -> Any:
    """An ASGI app that records what a request handler can put on a trace: the user, an outgoing call, an error.

    It also records the trace header an outgoing call of each request carries in ``propagated``.
    """

    async def app(scope: dict[str, Any], receive: Any, send: Any) -> None:
        sentry_sdk.set_user({"id": "user_1", "email": EMAIL})
        with sentry_sdk.start_span(op="http.client", name="GET https://api.clerk.com/v1/users") as span:
            span.set_data("url", "https://api.clerk.com/v1/users")
            span.set_data("http.query", f"email_address={EMAIL}")
            span.set_data("http.fragment", TICKET)
            propagated.append(sentry_sdk.get_traceparent())
        sentry_sdk.capture_exception(ValueError(f"lookup failed for {EMAIL}"))
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    return app


# A caller's trace, sent as sampled, whose sampling context names a page with a ticket in its query.
CALLER_SAMPLED = {
    "sentry-trace": f"{TRACE_ID}-b6b1f6f6f6f6f6f6-1",
    "baggage": f"sentry-trace_id={TRACE_ID},sentry-public_key=public,sentry-sampled=true,"
    f"sentry-transaction=GET%20%2Fsign-up%3F__clerk_ticket%3D{TICKET}",
}


def _send_requests(sample_rate: float, *headers: dict[str, str]) -> tuple[list[tuple[Any, str, Any]], list[str | None]]:
    """What the API sends Sentry for one request per ``headers``: each item's envelope headers, type, and payload.

    And the trace header each request's outgoing calls carry. The caller is a
    plain client, as a browser or another service is: with tracing off,
    sentry-sdk's httpx integration makes a client in this process send this
    process's trace header instead of the one it was given.
    """
    transport = _Capture()
    propagated: list[str | None] = []
    options = sentry_options(
        make_settings(error_reporting_mode="sandbox", sentry_dsn=DSN, sentry_traces_sample_rate=sample_rate)
    )
    # No integration, so no library stays patched for the rest of the run.
    sentry_sdk.init(**options, transport=transport, default_integrations=False, integrations=[])
    try:
        client = TestClient(SentryAsgiMiddleware(_app(propagated), transaction_style="url", mechanism_type="test"))
        for request_headers in headers:
            assert client.get(f"/invites/{EMAIL}?__clerk_ticket={TICKET}", headers=request_headers).text == "ok"
        sentry_sdk.flush(timeout=2)
    finally:
        sentry_sdk.get_client().close()
        sentry_sdk.get_global_scope().set_client(None)
    sent = [
        (envelope.headers, item.type, item.payload.json) for envelope in transport.envelopes for item in envelope.items
    ]
    return sent, propagated


def test_at_a_rate_of_0_no_caller_can_have_a_request_traced() -> None:
    """OBS-07: a rate of 0 alone would still trace each request whose caller sends a sampled trace.

    Each request still continues its caller's trace, so its error events link
    to it, and the header it would pass on says not sampled (no call carries
    one: ``trace_propagation_targets`` is empty). A request without one starts
    a trace of its own.
    """
    sent, propagated = _send_requests(0.0, CALLER_SAMPLED, {}, {})
    assert "transaction" not in {kind for _, kind, _ in sent}
    assert_clean(sent)
    traces = [payload["contexts"]["trace"]["trace_id"] for _, kind, payload in sent if kind == "event"]
    assert traces[0] == TRACE_ID
    assert len(set(traces)) == 3
    assert len(propagated) == 3
    for trace, header in zip(traces, propagated, strict=True):
        assert header is not None
        assert header.startswith(f"{trace}-")
        assert header.endswith("-0")


@pytest.mark.parametrize(
    ("headers", "traced"),
    [
        pytest.param({}, True, id="no trace"),
        pytest.param({"sentry-trace": f"{TRACE_ID}-b6b1f6f6f6f6f6f6"}, True, id="a trace without a decision"),
        pytest.param({"sentry-trace": f"{TRACE_ID}-b6b1f6f6f6f6f6f6-0"}, False, id="a trace the caller declined"),
    ],
)
def test_the_api_samples_a_request_unless_its_caller_declined(headers: dict[str, str], traced: bool) -> None:
    """The browser sends no decision (no tracesSampleRate in apps/web/src/lib/sentry-reporting.ts), so
    SENTRY_TRACES_SAMPLE_RATE applies to the requests pages make. A browser rate of 0 would send "-0",
    which no API rate overrides (sentry-sdk inherits the caller's decision)."""
    sent, _ = _send_requests(1.0, headers)
    assert ("transaction" in {kind for _, kind, _ in sent}) is traced


@pytest.mark.parametrize(
    ("sample_rate", "headers"),
    [
        pytest.param(0.01, CALLER_SAMPLED, id="a trace the caller sent as sampled"),
        pytest.param(1.0, {}, id="a new trace"),
    ],
)
def test_a_traced_request_reaches_sentry_scrubbed(sample_rate: float, headers: dict[str, str]) -> None:
    sent, _ = _send_requests(sample_rate, headers)
    assert {"event", "transaction"} <= {kind for _, kind, _ in sent}
    assert_clean(sent)
    [transaction] = [payload for _, kind, payload in sent if kind == "transaction"]
    # No framework names a route here, so the request is one no route matched (OBS-02).
    assert transaction["transaction"] == "unmatched"
    assert transaction["request"]["url"] == "http://testserver"
    assert "user" not in transaction
    assert transaction["spans"][0]["data"]["url"] == "https://api.clerk.com/v1/users"
    assert "http.query" not in transaction["spans"][0]["data"]


# -- The machine and the process: neither is named (OBS-02) -----------------------------------------------------------


@pytest.mark.parametrize("scrub", [scrub_event, scrub_transaction], ids=["error event", "transaction"])
def test_no_event_names_the_machine_or_the_process_arguments(scrub: Any) -> None:
    """sentry-sdk puts the host name on every event and transaction (``server_name``, ``socket.gethostname()``), and
    its argv integration the process's arguments (``extra["sys.argv"]``). On a developer's machine the first often
    names a person and the second holds paths in a home directory. The rest of ``extra`` stays."""
    event = {
        "server_name": "janes-laptop.local",
        "extra": {"sys.argv": ["/home/jane/app/.venv/bin/uvicorn", "--port", "8000"], "job": "drain-outbox"},
        "contexts": {"trace": {"trace_id": TRACE_ID, "span_id": "bf25ad57950b5e81"}},
        "spans": [],
    }
    scrubbed = scrub(event, {})
    assert "server_name" not in scrubbed
    assert scrubbed["extra"] == {"job": "drain-outbox"}
    assert "jane" not in json.dumps(scrubbed)


# -- A request's transaction carries its IDs, as its error events do (ADR-0004, OBS-04, OBS-05) -----------------------

USER_ID, ORG_ID = uuid.UUID(int=1), uuid.UUID(int=2)


def _traced(app: Any, *paths: str) -> list[dict[str, Any]]:
    """What Sentry receives for one request to each path, with Sentry's middleware outermost, as in production."""
    transport = _Capture()
    options = sentry_options(make_settings(error_reporting_mode="sandbox", sentry_dsn=DSN, sentry_traces_sample_rate=1))
    sentry_sdk.init(**options, transport=transport, default_integrations=False, integrations=[])
    try:
        client = TestClient(SentryAsgiMiddleware(app, transaction_style="url"))
        for number, path in enumerate(paths):
            assert client.get(path, headers={"X-Request-ID": f"req-tagged-{number:04d}"}).status_code == 200
        sentry_sdk.flush(timeout=2)
    finally:
        sentry_sdk.get_client().close()
        sentry_sdk.get_global_scope().set_client(None)
    return [item.payload.json for envelope in transport.envelopes for item in envelope.items]


async def _signs_in_on_org_paths(scope: dict[str, Any], receive: Any, send: Any) -> None:
    """Binds the request to a user, and to an organization on ``/orgs`` paths, as the auth dependencies do."""
    if scope["path"].startswith("/orgs"):
        bind_tenant(USER_ID, ORG_ID)
    elif scope["path"].startswith("/me"):
        bind_tenant(USER_ID, None)
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"ok"})


def test_a_transaction_carries_the_request_id_and_the_internal_ids_of_its_request() -> None:
    """Sentry's middleware ends the transaction after the request's context is gone, so the request middleware tags
    it first. A request that never had a tenant context carries its request ID only."""
    items = _traced(RequestContextMiddleware(_signs_in_on_org_paths), "/orgs/1/projects", "/me", "/health")
    tags = [item.get("tags", {}) for item in items if item.get("type") == "transaction"]
    assert [{k: v for k, v in t.items() if k in ("request_id", "user_id", "org_id")} for t in tags] == [
        {"request_id": "req-tagged-0000", "user_id": str(USER_ID), "org_id": str(ORG_ID)},
        {"request_id": "req-tagged-0001", "user_id": str(USER_ID)},
        {"request_id": "req-tagged-0002"},
    ]


def test_the_ids_go_on_the_transaction_never_on_a_scope_an_event_outlives_the_request_with() -> None:
    """An event captured once the request's context is gone, still inside Sentry's request scope, carries none of the
    request's IDs: a scope tag would have put them there."""

    async def reports_after_the_request(scope: dict[str, Any], receive: Any, send: Any) -> None:
        await RequestContextMiddleware(_signs_in_on_org_paths)(scope, receive, send)
        sentry_sdk.capture_message("after the request's context")

    items = _traced(reports_after_the_request, "/orgs/1/projects")
    [late] = [item for item in items if item.get("message") == "after the request's context"]
    assert not {"request_id", "user_id", "org_id"} & set(late.get("tags", {}))
    [transaction] = [item for item in items if item.get("type") == "transaction"]
    assert transaction["tags"]["org_id"] == str(ORG_ID)


def test_tagging_a_transaction_does_nothing_while_sentry_is_off_or_outside_a_transaction(
    caplog: pytest.LogCaptureFixture,
) -> None:
    assert not sentry_sdk.is_initialized()
    tag_transaction()
    sentry_sdk.init(
        **sentry_options(make_settings(error_reporting_mode="sandbox", sentry_dsn=DSN)),
        transport=_Capture(),
        default_integrations=False,
        integrations=[],
    )
    try:
        with caplog.at_level(logging.WARNING):
            tag_transaction()  # Sentry is on, but no transaction is running
    finally:
        sentry_sdk.get_client().close()
        sentry_sdk.get_global_scope().set_client(None)
    assert caplog.records == []


def test_tagging_a_transaction_never_raises(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    """It runs in the request middleware's ``finally``, before the request's context is reset (OBS-06)."""

    def broken() -> None:
        raise RuntimeError("the SDK broke")

    monkeypatch.setattr(adapter.sentry_sdk, "get_current_span", broken)
    with caplog.at_level(logging.WARNING):
        tag_transaction()
    assert [r.getMessage() for r in caplog.records] == ["transaction_tag_failed"]
