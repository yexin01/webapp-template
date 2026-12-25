"""OBS-08: what the API's production telemetry setup puts on the wire holds none of the canaries.

``tests/telemetry_child.py`` starts the application the way production does (``bootstrap``: JSON logging, the
telemetry clients, the composition root) in a process of its own, because a telemetry SDK may patch libraries for
good. It sends requests and errors that carry canary secrets, emails, tokens, and prompt text, and the telemetry
providers talk to a loopback stub. This test reads the bytes the stub received, and the child's log output, and
looks for the canaries in raw bodies, headers, and paths: whatever each provider is sent.

The scrubber unit tests prove the hooks work on dicts built by hand; this proves the process sends nothing
around them. A signed-in user's request runs through the production Clerk verifier and directory against a stub
provider, in a database of its own: the Clerk IDs travel in the request path and in the path of the call to the
provider, which must receive no trace header. Mocked: loopback only, no network access; the database is local.
"""

from __future__ import annotations

import gzip
import json
import os
import socket  # pack:sentry
import subprocess
import sys
import uuid
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse, urlunparse

import pytest
from sentry_sdk.envelope import Envelope  # pack:sentry

from app.kernel.infrastructure import migrations
from tests.conftest import superuser_query
from tests.stub_server import Recorded, Stub, stub_server
from tests.telemetry_child import (
    CANARIES,
    CLERK_ORG,
    CLERK_USER,
    EMAIL,
    STRIPE_CUSTOMER,  # pack:stripe
)

pytestmark = pytest.mark.db

API_DIR = Path(__file__).resolve().parents[2]
ENVELOPE = "/api/1/envelope/"  # pack:sentry
# What a tracing SDK puts on an outgoing request to continue a trace; a provider has no use for any of them.
TRACE_HEADERS = {
    "sentry-trace",  # pack:sentry
    "baggage",
    "traceparent",
}
# The app's own calls to the provider stub, in order: the signed-in user's memberships, with their Clerk ID in the
# path, and the canary route's calls, with a query string and with a provider's ID in the path.
PROVIDER_CALLS = [
    f"/v1/users/{CLERK_USER}/organization_memberships",
    "/v1/customers",
    f"/v1/organizations/{CLERK_ORG}",
    f"/v1/customers/{STRIPE_CUSTOMER}",  # pack:stripe
]
# The telemetry providers the child sends to: with none, nothing is sent at all.
PROVIDERS = [
    "sentry",  # pack:sentry
    "posthog",  # pack:posthog
]


def body_of(request: Recorded) -> bytes:
    return gzip.decompress(request.body) if request.headers.get("content-encoding") == "gzip" else request.body


def forms(canary: str) -> set[bytes]:
    """How a canary can appear in bytes: as written, URL-encoded, and JSON-escaped."""
    return {
        canary.encode(),
        quote(canary).encode(),
        quote(canary, safe="").encode(),
        json.dumps(canary)[1:-1].encode(),
        canary.replace(" ", "+").encode(),
    }


def leaks(wire: list[Recorded], canaries: Iterable[str] = CANARIES) -> list[str]:
    found = []
    for request in wire:
        headers = "\n".join(f"{k}: {v}" for k, v in request.headers.items()).encode()
        for where, data in (("body", body_of(request)), ("headers", headers), ("path", request.path.encode())):
            found += [
                f"{request.path} {where}: {form.decode()}"
                for canary in canaries
                for form in forms(canary)
                if form in data
            ]
    return found


class Telemetry:
    """What the telemetry providers received, decoded."""

    def __init__(self, wire: list[Recorded]) -> None:
        self.wire = wire
        self.envelopes = [Envelope.deserialize(body_of(r)) for r in wire if r.path == ENVELOPE]  # pack:sentry
        self.posthog = [r.json() for r in wire if r.path.startswith("/batch")]  # pack:posthog

    # pack:sentry:start
    def items(self, kind: str) -> list[dict[str, Any]]:
        return [i.payload.json for e in self.envelopes for i in e.items if i.type == kind]

    # pack:sentry:end
    # pack:posthog:start
    @property
    def sent(self) -> list[dict[str, Any]]:
        return [event for batch in self.posthog for event in batch["batch"]]

    # pack:posthog:end


@pytest.fixture(scope="module")
def wire_database(database_url: str) -> Iterator[str]:
    """A migrated database of its own, where the child creates the user and organization of its session."""
    name = f"app_wire_{uuid.uuid4().hex[:10]}"
    superuser_query(database_url, f'CREATE DATABASE "{name}"')
    url = urlunparse(urlparse(database_url)._replace(path=f"/{name}"))
    migrations.migrate(url)
    yield url
    superuser_query(
        database_url,
        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid()",
        (name,),
    )
    superuser_query(database_url, f'DROP DATABASE IF EXISTS "{name}"')


def clerk_answer(request: Recorded) -> tuple[int, Any]:
    """The provider: the memberships of the signed-in user, and an empty answer to anything else."""
    if request.path.split("?")[0].endswith("/organization_memberships"):
        return 200, {"data": [{"organization": {"id": CLERK_ORG}, "role": "org:admin"}]}
    return 200, {}


@pytest.fixture(scope="module")
def run(tmp_path_factory: pytest.TempPathFactory, wire_database: str) -> tuple[dict[str, Any], list[Recorded], str]:
    stubs: list[Stub] = []

    def telemetry(request: Recorded) -> tuple[int, Any]:
        if request.path.startswith("/__seen"):
            marker = request.path.split("marker=", 1)[1].replace("+", " ").encode()
            seen = [r for r in list(stubs[0].requests) if r.path != request.path and marker in body_of(r)]
            return 200, {"seen": bool(seen)}
        return 200, {"status": 1}

    result = tmp_path_factory.mktemp("wire") / "result.json"
    with stub_server(telemetry) as received, stub_server(clerk_answer) as provider:
        stubs.append(received)
        # A clean environment: the settings come from the child's own arguments, never from a developer's shell.
        env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "VIRTUAL_ENV", "LANG", "TMPDIR")}
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        child = subprocess.run(  # noqa: S603 - this interpreter, running a module of this repository
            [sys.executable, "-m", "tests.telemetry_child", received.url, provider.url, wire_database, str(result)],
            cwd=API_DIR,
            env=env,
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
        assert child.returncode == 0, child.stderr[-3000:]
        wire = [r for r in received.requests if not r.path.startswith("/__seen")]
        provider_requests = list(provider.requests)
    outcome = json.loads(result.read_text())
    # Arguments of the child that no payload has a use for: its database's URL and a path in this run's temporary
    # directory, which is often in a home directory or names the user.
    outcome["arguments"] = [wire_database, str(result)]
    outcome["provider_calls"] = [r.path for r in provider_requests]
    outcome["provider_headers"] = [set(r.headers) for r in provider_requests]
    return outcome, wire, child.stdout + child.stderr


def test_the_run_exercised_what_it_claims_to(run: tuple[dict[str, Any], list[Recorded], str]) -> None:
    """Not vacuous: each path sent something, and the answers are the ones the routes give."""
    outcome, wire, _ = run
    assert outcome["statuses"] == {
        "me": 401,
        "unmatched": 404,
        "organization": 200,
        "unmatched_organization": 404,
        "probe": 404,
        "organization_boom": 500,
        "boom": 500,
        "unavailable": 503,
        "misuse": 500,
        "body": 500,
        "capture": 200,
    }
    # The app's own calls went out.
    assert [p.split("?")[0] for p in outcome["provider_calls"]] == PROVIDER_CALLS
    telemetry = Telemetry(wire)
    assert bool(telemetry.wire) == bool(PROVIDERS)
    # pack:sentry:start
    # Transactions, spans, breadcrumbs, log events and the 5xx the API chose.
    events, transactions = telemetry.items("event"), telemetry.items("transaction")
    assert len(transactions) >= 6
    errors = {e["exception"]["values"][-1]["type"] for e in events if e.get("exception")}
    assert {"RuntimeError", "DependencyUnavailableError"} <= errors
    assert any(e.get("tags", {}).get("error_code") == "DEPENDENCY_UNAVAILABLE" for e in events), "the 5xx the API chose"
    assert any("logentry" in e for e in events), "an event made from an ERROR log record"
    assert any(c.get("category") == "httplib" for e in events for c in e.get("breadcrumbs", {}).get("values", []))
    assert any(s.get("op") == "http.client" for t in transactions for s in t.get("spans", [])), "a span"
    # pack:sentry:end
    # pack:posthog:start
    # The queued event and the one sent at once, which PostHog received in whichever order.
    sent = {e["event"]: e for e in telemetry.sent}
    assert sorted(sent) == ["integration_test_sent", "project_created"]
    assert sent["integration_test_sent"]["properties"]["source"] == "api"
    assert all(e["distinct_id"] for e in sent.values())
    assert "email" not in sent["project_created"]["properties"]
    # What the SDK adds of its own, each named in docs/data-inventory.md: the server's runtime, never its name.
    added = {key for event in sent.values() for key in event["properties"] if key.startswith("$")}
    assert {"$lib", "$lib_version", "$geoip_disable"} <= added
    assert added <= {
        *("$lib", "$lib_version", "$geoip_disable", "$is_server"),
        *("$python_runtime", "$python_version", "$os", "$os_version", "$os_distro"),
    }
    # pack:posthog:end


# pack:sentry:start
def test_ids_in_paths_are_replaced_not_dropped(run: tuple[dict[str, Any], list[Recorded], str]) -> None:
    """The calls to the providers and the routes are still told apart in Sentry, without the IDs in their paths."""
    _, wire, _ = run
    telemetry = Telemetry(wire)
    events, transactions = telemetry.items("event"), telemetry.items("transaction")
    calls = {s["data"]["url"] for t in transactions for s in t.get("spans", []) if s.get("op") == "http.client"}
    assert {u.partition("/v1/")[2] for u in calls} >= {
        "users/{id}/organization_memberships",
        "organizations/{id}",
        "customers/{id}",  # pack:stripe
    }
    crumbs = {c.get("data", {}).get("url") for e in events for c in e.get("breadcrumbs", {}).get("values", [])}
    assert any(u and u.endswith("/v1/organizations/{id}") for u in crumbs)
    assert any(u and u.endswith("/v1/customers/{id}") for u in crumbs)  # pack:stripe
    assert "http://testserver/api/v1/orgs/{org_id}/projects" in {t["request"]["url"] for t in transactions}
    assert "http://testserver/api/v1/_canary/orgs/{org_id}/boom" in {e["request"]["url"] for e in events}


# pack:sentry:end


# pack:sentry:start
def test_a_request_no_route_matched_is_unmatched_with_its_origin_only(
    run: tuple[dict[str, Any], list[Recorded], str],
) -> None:
    """OBS-08: the three requests no route matched (two with IDs in their paths, one with an opaque token) are named
    ``unmatched``, and their URL keeps its origin only; the routes that matched keep their templates."""
    _, wire, _ = run
    transactions = Telemetry(wire).items("transaction")
    unmatched = [t for t in transactions if t["transaction"] == "unmatched"]
    assert len(unmatched) == 3
    assert [(t["transaction_info"], t["request"]["url"]) for t in unmatched] == [
        ({"source": "custom"}, "http://testserver")
    ] * 3
    assert [t["transaction"] for t in transactions if t["transaction_info"]["source"] == "url"] == []
    assert "/api/v1/orgs/{org_id}/projects" in {t["transaction"] for t in transactions}
    sent = json.dumps(unmatched)
    assert "/nothing" not in sent
    assert "/reset/" not in sent


# pack:sentry:end


# pack:sentry:start
def test_no_payload_holds_a_home_or_repository_path(run: tuple[dict[str, Any], list[Recorded], str]) -> None:
    """OBS-08: a stack frame's file path is sent relative to the repository, from its package folder on, or not at all:
    the absolute path of the API's folder, which holds every file of this process's own, and the home folder that
    usually holds it and this interpreter, never leave."""
    _, wire, _ = run
    events = Telemetry(wire).items("event")
    # A cause that was never raised (``raise ... from ValueError(...)``) has no stack trace.
    stacks = [v["stacktrace"] for e in events for v in e.get("exception", {}).get("values", []) if "stacktrace" in v]
    frames = [frame for stack in stacks for frame in stack["frames"]]
    assert frames, "Sentry received no stack frame"
    # Not vacuous: the canary routes' own frames are there, relative to the repository.
    assert "apps/api/tests/telemetry_child.py" in {f.get("abs_path") for f in frames}
    assert [f["abs_path"] for f in frames if f.get("abs_path", "").startswith("/")] == []
    # The API's folder, not the repository root alone: a short root (``/app``, a usual container folder) occurs by
    # chance in the relative paths sent (``apps/api/app/...``) and in route names (``/projects`` for ``/project``).
    assert leaks(wire, [str(API_DIR)]) == []
    home = str(Path.home())
    # A short or root home folder can occur in a payload by chance: the repository check above stands alone then.
    if len(home) >= 8:
        assert leaks(wire, [home]) == []


# pack:sentry:end


def test_no_trace_header_reaches_a_provider(run: tuple[dict[str, Any], list[Recorded], str]) -> None:
    """A provider gets no trace header: one holds the trace ID, and the baggage the release, environment and routes.

    The calls to the provider stub are httpx calls, and the analytics provider's batches are sent from the request
    here too.
    """
    outcome = run[0]
    assert len(outcome["provider_headers"]) == len(PROVIDER_CALLS)
    assert [headers & TRACE_HEADERS for headers in outcome["provider_headers"]] == [set()] * len(PROVIDER_CALLS)
    # pack:posthog:start
    # PostHog's is a ``requests`` call.
    # The child calls it by another name than the error monitor's host: that SDK never adds a header to its own.
    posthog = [r for r in run[1] if r.path.startswith("/batch")]
    assert posthog, "PostHog received a batch"
    assert [set(r.headers) & TRACE_HEADERS for r in posthog] == [set()] * len(posthog)
    # pack:posthog:end


def test_no_canary_reaches_a_telemetry_provider(run: tuple[dict[str, Any], list[Recorded], str]) -> None:
    _, wire, _ = run
    assert bool(wire) == bool(PROVIDERS), "nothing was sent"
    assert leaks(wire) == []


def test_no_canary_reaches_the_log_output(run: tuple[dict[str, Any], list[Recorded], str]) -> None:
    _, _, output = run
    assert output.strip(), "nothing was logged"
    assert [c for c in CANARIES if any(form.decode() in output for form in forms(c))] == []


# pack:sentry:start
def test_the_events_carry_the_request_id_and_no_user(
    run: tuple[dict[str, Any], list[Recorded], str],
) -> None:
    _, wire, _ = run
    events = Telemetry(wire).items("event")
    assert events, "Sentry received no event"
    assert all(e.get("tags", {}).get("request_id") for e in events)
    assert not [e for e in events if "user" in e]


# pack:sentry:end


# pack:sentry:start
def test_no_payload_names_the_machine_or_holds_the_process_arguments(
    run: tuple[dict[str, Any], list[Recorded], str],
) -> None:
    """OBS-02: the SDK names the machine (``server_name``) on every event and transaction, and copies the process's
    arguments into ``extra``. On a developer's laptop the host name often names a person, and the arguments hold
    paths in a home directory."""
    outcome, wire, _ = run
    telemetry = Telemetry(wire)
    items = telemetry.items("event") + telemetry.items("transaction")
    assert items, "Sentry received nothing"
    assert [i["server_name"] for i in items if "server_name" in i] == []
    assert [i["extra"]["sys.argv"] for i in items if "sys.argv" in i.get("extra", {})] == []
    assert leaks(wire, outcome["arguments"]) == []
    host = socket.gethostname()
    # The host name wherever it might be put. A name the run uses itself (the stubs answer at localhost) or a short
    # one can occur in a payload by chance: for those, the check of ``server_name`` above stands alone.
    if len(host) >= 8 and host not in ("localhost", "testserver"):
        assert leaks(wire, [host]) == []


# pack:sentry:end


# pack:sentry:start
def test_a_transaction_carries_the_ids_of_its_request(
    run: tuple[dict[str, Any], list[Recorded], str], wire_database: str
) -> None:
    """OBS-02: the request ID on every transaction, and the internal user and organization IDs on a signed-in one,
    although Sentry ends the transaction after the request's context is gone. The request ID leads an operator from
    an event to the transaction of its request."""
    _, wire, _ = run
    telemetry = Telemetry(wire)
    events, transactions = telemetry.items("event"), telemetry.items("transaction")
    tags = [t.get("tags", {}) for t in transactions]
    request_ids = [t.get("request_id") for t in tags]
    assert transactions, "Sentry received no transaction"
    assert all(request_ids), "a transaction without its request ID"
    assert len(set(request_ids)) == len(request_ids), "each transaction has a request of its own"
    assert {e["tags"]["request_id"] for e in events} <= set(request_ids)
    [(user_id,)] = superuser_query(
        wire_database, "SELECT id::text FROM app.users WHERE clerk_user_id = %s", (CLERK_USER,)
    )
    [(org_id,)] = superuser_query(
        wire_database, "SELECT id::text FROM app.organizations WHERE clerk_org_id = %s", (CLERK_ORG,)
    )
    signed_in = [
        {name: t[name] for name in ("user_id", "org_id") if name in t} | {"url": transaction["request"]["url"]}
        for transaction, t in zip(transactions, tags, strict=True)
        if "user_id" in t or "org_id" in t
    ]
    # Only the signed-in request's route signs anyone in; the others name no one.
    assert signed_in == [
        {"user_id": user_id, "org_id": org_id, "url": "http://testserver/api/v1/orgs/{org_id}/projects"},
    ]


# pack:sentry:end


def test_events_were_at_the_telemetry_providers_when_the_request_returned(
    run: tuple[dict[str, Any], list[Recorded], str],
) -> None:
    """OBS-06 on a serverless instance: the request flushed what it queued before it answered the next call."""
    outcome, _, _ = run
    assert outcome["arrived"] == {
        "organization_boom": True,  # pack:sentry
        "boom": True,  # pack:sentry
        "unavailable": True,  # pack:sentry
        "misuse": True,  # pack:sentry
        "capture": True,  # pack:posthog
    }


def test_the_checker_finds_a_canary_where_one_is_hidden() -> None:
    """The scan has teeth: every form it knows is found in every place it looks."""
    hidden = Recorded("POST", "/x", {"x-test": quote(EMAIL, safe="")}, gzip.compress(f'{{"a": "{EMAIL}"}}'.encode()))
    hidden.headers["content-encoding"] = "gzip"
    assert len(leaks([hidden])) >= 2
    assert leaks([Recorded("GET", f"/a?email={EMAIL}", {}, b"")])
    assert leaks([Recorded("POST", "/x", {}, quote(EMAIL).encode())])
    assert not leaks([Recorded("POST", "/x", {"a": "b"}, b'{"email": "[REDACTED]"}')])
