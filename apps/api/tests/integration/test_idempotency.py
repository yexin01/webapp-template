"""An optional ``Idempotency-Key`` on creates (API-05): a create sent again with its key takes effect once.

The project creates take the kernel dependency (``app.kernel.http.idempotency``), as each create of a generated
module does. A request sent again with its key gets the first response back, marked ``Idempotent-Replayed: true``,
and writes nothing: no second project, outbox event or audit entry. The same key with another request is a 422, and
while the first request still holds the key, a 409. A request that failed stored nothing, so the same key runs it
again. A key lives 24 hours by the application's clock, and ``prune-expired`` deletes it after.
"""

# No ``from __future__ import annotations``: FastAPI must evaluate the probe routes' dependency annotations.

import json
import logging
import threading
from collections.abc import Callable
from datetime import timedelta
from typing import Annotated, Any

import httpx
import psycopg
import pytest
from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel

from app.kernel.application.tenant_writes import guarded_write
from app.kernel.authorization import Permission, authorize
from app.kernel.http.auth import requires
from app.kernel.http.idempotency import HEADER, REPLAYED_HEADER, IdempotentCreate, key_digest
from app.kernel.infrastructure.observability import JsonFormatter
from app.kernel.request_context import request_id_var
from app.kernel.tenancy import Role, TenantContext
from app.modules.identity.domain import ExternalMembership
from app.modules.projects.adapters import PgProjectRepository
from app.modules.projects.domain import PROJECT_CREATE
from tests.conftest import Harness, superuser_query
from tests.idempotency import key_in_flight, key_scope, stored_keys

pytestmark = pytest.mark.db

KEY = "0c7d5e1a-test-only-idempotency-key"
ACME = "org_acme"
GLOBEX = "org_globex"
# Each context's create: its path, and the route template a key is stored under (the request log's path).
CONTEXTS = {
    "personal": ("/api/v1/projects", "/projects", None),
    "organization": (f"/api/v1/orgs/{ACME}/projects", "/orgs/{org_id}/projects", ACME),
}
CRON_SECRET = "cron-secret-test_only-idempotency-0123456789"  # test-only value
NOTHING = {"projects": 0, "events": 0, "audit entries": 0, "keys": 0}
ONCE = {"projects": 1, "events": 1, "audit entries": 0, "keys": 1}


def caller(h: Harness, who: str = "user_a") -> dict[str, str]:
    """Sign in ``who``, a member of Acme and Globex. A first read mirrors the user and the Acme membership, so a test
    can name them in the database."""
    h.directory.set(who, [ExternalMembership(ACME, Role.MEMBER), ExternalMembership(GLOBEX, Role.MEMBER)])
    headers = h.login(who)
    assert h.client.get(f"/api/v1/orgs/{ACME}/projects", headers=headers).status_code == 200
    return headers


def create(h: Harness, path: str, headers: dict[str, str], name: str = "Roadmap", key: str = KEY) -> httpx.Response:
    return h.client.post(path, json={"name": name}, headers={**headers, HEADER: key})


def written(h: Harness) -> dict[str, int]:
    """What the creates left in the database."""

    def count(table: str) -> int:
        return int(superuser_query(h.database_url, f"SELECT count(*) FROM app.{table}")[0][0])

    return {
        "projects": count("projects"),
        "events": count("outbox"),
        "audit entries": count("audit_log"),
        "keys": count("idempotency_keys"),
    }


@pytest.mark.parametrize("context", CONTEXTS)
def test_a_create_sent_again_with_its_key_gets_the_first_response_and_writes_nothing(
    harness: Harness, context: str
) -> None:
    h = harness
    path, route, _ = CONTEXTS[context]
    headers = caller(h)
    first = create(h, path, headers)
    assert first.status_code == 201, first.text
    assert REPLAYED_HEADER not in first.headers
    again = create(h, path, headers)
    assert again.status_code == 201
    assert again.headers[REPLAYED_HEADER] == "true"
    assert again.headers["content-type"] == first.headers["content-type"] == "application/json"
    assert again.content == first.content
    assert written(h) == ONCE
    [(key, method, stored_route, status, body, created_at, expires_at)] = stored_keys(h.database_url)
    assert (key, method, stored_route, status, body) == (KEY, "POST", route, 201, first.text)
    assert (created_at, expires_at - created_at) == (h.clock.now(), timedelta(hours=24))


def test_the_same_request_spaced_differently_is_the_same_request(harness: Harness) -> None:
    h = harness
    headers = caller(h)
    spaced = h.client.post(
        "/api/v1/projects",
        content=b'{ "name" :  "Roadmap" }',
        headers={**headers, HEADER: KEY, "Content-Type": "application/json"},
    )
    assert spaced.status_code == 201
    again = create(h, "/api/v1/projects", headers)
    assert (again.status_code, again.headers.get(REPLAYED_HEADER)) == (201, "true")
    assert written(h) == ONCE


@pytest.mark.parametrize("context", CONTEXTS)
def test_the_same_key_with_another_request_is_refused_and_writes_nothing(harness: Harness, context: str) -> None:
    h = harness
    path, _, _ = CONTEXTS[context]
    headers = caller(h)
    assert create(h, path, headers).status_code == 201
    refused = create(h, path, headers, name="Another")
    assert refused.status_code == 422
    problem = refused.json()
    assert problem["code"] == "VALIDATION_FAILED"
    assert problem["errors"] == [
        {
            "loc": ["header", HEADER],
            "msg": "This key was already used for a different request. Use a new key for a new request.",
            "type": "idempotency_key_reused",
        }
    ]
    assert written(h) == ONCE
    # The first request's response is still there for it.
    assert create(h, path, headers).headers.get(REPLAYED_HEADER) == "true"


def test_the_same_key_with_another_query_is_another_request(harness: Harness) -> None:
    """The fingerprint covers the query as well as the body, whether the route reads the query or not."""
    h = harness
    headers = caller(h)
    assert create(h, "/api/v1/projects", headers).status_code == 201
    refused = h.client.post("/api/v1/projects?team=red", json={"name": "Roadmap"}, headers={**headers, HEADER: KEY})
    assert (refused.status_code, refused.json()["errors"][0]["type"]) == (422, "idempotency_key_reused")
    assert written(h) == ONCE


def test_without_a_key_each_create_takes_effect(harness: Harness) -> None:
    h = harness
    headers = caller(h)
    for _ in range(2):
        created = h.client.post("/api/v1/projects", json={"name": "Roadmap"}, headers=headers)
        assert created.status_code == 201
        assert REPLAYED_HEADER not in created.headers
    assert written(h) == {"projects": 2, "events": 2, "audit entries": 0, "keys": 0}


def test_a_key_is_one_per_user_context_and_route(harness: Harness) -> None:
    h = harness
    alice, bob = caller(h, "user_alice"), caller(h, "user_bob")
    for path, headers in (
        ("/api/v1/projects", alice),
        ("/api/v1/projects", bob),  # another user
        (f"/api/v1/orgs/{ACME}/projects", alice),  # another context, and route
        (f"/api/v1/orgs/{GLOBEX}/projects", alice),  # another organization, on the same route
        (f"/api/v1/orgs/{ACME}/projects", bob),
    ):
        created = create(h, path, headers)
        assert (created.status_code, created.headers.get(REPLAYED_HEADER)) == (201, None), path
    assert written(h) == {"projects": 5, "events": 5, "audit entries": 0, "keys": 5}


def test_a_create_the_domain_refuses_stores_nothing_so_the_same_key_runs_again(harness: Harness) -> None:
    h = harness
    headers = caller(h)
    refused = create(h, "/api/v1/projects", headers, name="Road\u200bmap")  # a zero-width space: the domain says no
    assert (refused.status_code, refused.json()["code"]) == (400, "INVALID_REQUEST")
    assert written(h) == NOTHING
    fixed = create(h, "/api/v1/projects", headers)  # the same key, with the name corrected
    assert (fixed.status_code, fixed.headers.get(REPLAYED_HEADER)) == (201, None)
    assert written(h) == ONCE


def test_a_create_by_a_non_member_stores_nothing_so_the_same_key_runs_once_they_join(harness: Harness) -> None:
    h = harness
    h.directory.set("user_late", [])
    headers = h.login("user_late")
    refused = create(h, f"/api/v1/orgs/{ACME}/projects", headers)
    assert refused.status_code == 404
    assert written(h) == NOTHING
    h.directory.set("user_late", [ExternalMembership(ACME, Role.MEMBER)])
    h.clock.advance(seconds=h.container.settings.membership_max_staleness_seconds + 1)
    joined = create(h, f"/api/v1/orgs/{ACME}/projects", headers)
    assert (joined.status_code, joined.headers.get(REPLAYED_HEADER)) == (201, None)
    assert written(h) == ONCE


def test_a_create_that_fails_with_a_server_error_stores_nothing(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = harness
    headers = caller(h)
    original = PgProjectRepository.create
    calls: list[str] = []

    def fails_once(self: PgProjectRepository, ctx: TenantContext, name: str) -> Any:
        calls.append(name)
        if len(calls) == 1:
            raise RuntimeError("the first insert fails (a test's failure)")
        return original(self, ctx, name)

    monkeypatch.setattr(PgProjectRepository, "create", fails_once)
    failed = create(h, "/api/v1/projects", headers)
    assert (failed.status_code, failed.json()["code"]) == (500, "INTERNAL_ERROR")
    assert written(h) == NOTHING
    again = create(h, "/api/v1/projects", headers)
    assert (again.status_code, again.headers.get(REPLAYED_HEADER)) == (201, None)
    assert written(h) == ONCE


@pytest.mark.parametrize("context", CONTEXTS)
def test_a_key_still_in_flight_is_refused_and_runs_once_it_is_free(harness: Harness, context: str) -> None:
    """The key's lock is held as a first request that is still running holds it: the retry is refused at once,
    without waiting for it, and runs when it is sent again after."""
    h = harness
    path, route, org = CONTEXTS[context]
    headers = caller(h)
    scope = key_scope(h.database_url, user="user_a", org=org, route=route, key=KEY)
    with key_in_flight(h.database_url, scope):
        busy = create(h, path, headers)
    assert busy.status_code == 409
    assert busy.json()["code"] == "IDEMPOTENCY_KEY_IN_USE"
    assert written(h) == NOTHING
    after = create(h, path, headers)
    assert (after.status_code, after.headers.get(REPLAYED_HEADER)) == (201, None)
    assert written(h) == ONCE


def test_two_requests_with_one_key_at_the_same_time_create_once(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first request is held inside its create, with the key's lock taken: the second is refused (409), and once
    the first commits, a third gets its response back."""
    h = harness
    headers = caller(h)
    original = PgProjectRepository.create
    inside, go_on = threading.Event(), threading.Event()

    def held(self: PgProjectRepository, ctx: TenantContext, name: str) -> Any:
        inside.set()
        assert go_on.wait(10), "the test never let the first create go on"
        return original(self, ctx, name)

    monkeypatch.setattr(PgProjectRepository, "create", held)
    outcomes: list[httpx.Response] = []
    first = threading.Thread(target=lambda: outcomes.append(create(h, "/api/v1/projects", headers)))
    first.start()
    try:
        assert inside.wait(10), "the first request never reached its create"
        second = create(h, "/api/v1/projects", headers)
    finally:
        go_on.set()
        first.join(20)
    assert not first.is_alive()
    assert second.status_code == 409
    assert second.json()["code"] == "IDEMPOTENCY_KEY_IN_USE"
    [original_response] = outcomes
    assert original_response.status_code == 201
    third = create(h, "/api/v1/projects", headers)
    assert (third.status_code, third.headers.get(REPLAYED_HEADER)) == (201, "true")
    assert third.content == original_response.content
    assert written(h) == ONCE


def test_another_key_is_not_held_up_by_a_create_still_in_flight(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A key's lock covers that key only: while a user's create is held inside its create, with its key's lock taken,
    the same user's create with another key (from another tab, say) runs to the end."""
    h = harness
    headers = caller(h)
    original = PgProjectRepository.create
    inside, go_on = threading.Event(), threading.Event()

    def holds_the_first(self: PgProjectRepository, ctx: TenantContext, name: str) -> Any:
        if name == "First":
            inside.set()
            assert go_on.wait(10), "the test never let the first create go on"
        return original(self, ctx, name)

    monkeypatch.setattr(PgProjectRepository, "create", holds_the_first)
    outcomes: list[httpx.Response] = []
    first = threading.Thread(
        target=lambda: outcomes.append(create(h, "/api/v1/projects", headers, name="First", key="key-of-one-tab"))
    )
    first.start()
    try:
        assert inside.wait(10), "the first request never reached its create"
        second = create(h, "/api/v1/projects", headers, name="Second", key="key-of-another-tab")
    finally:
        go_on.set()
        first.join(20)
    assert not first.is_alive()
    assert (second.status_code, second.headers.get(REPLAYED_HEADER)) == (201, None), second.text
    assert [response.status_code for response in outcomes] == [201]
    assert written(h) == {"projects": 2, "events": 2, "audit entries": 0, "keys": 2}


def test_a_keys_lock_is_apart_from_the_single_value_advisory_locks(harness: Harness) -> None:
    """The migration runner and the modules lock one 64-bit value, the ``hashtextextended`` of a name. A key's lock is in
    PostgreSQL's other advisory-lock space, a pair of 32-bit values, so no key a client chooses can collide with theirs:
    here the one 64-bit value the key's own scope hashes to is held, and the create still goes on."""
    h = harness
    headers = caller(h)
    scope = key_scope(h.database_url, user="user_a", route="/projects", key=KEY)
    with psycopg.connect(h.database_url) as conn, conn.transaction(force_rollback=True):
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (scope.lock_name(),))
        created = create(h, "/api/v1/projects", headers)
    assert (created.status_code, created.headers.get(REPLAYED_HEADER)) == (201, None), created.text
    assert written(h) == ONCE


def test_a_key_expires_after_24_hours_and_then_starts_again(harness: Harness) -> None:
    h = harness
    headers = caller(h)
    first = create(h, "/api/v1/projects", headers)
    assert first.status_code == 201
    h.clock.advance(hours=23, minutes=59, seconds=59)
    assert create(h, "/api/v1/projects", headers).headers.get(REPLAYED_HEADER) == "true"
    h.clock.advance(seconds=1)  # 24 hours after the first: the key has expired
    renewed = create(h, "/api/v1/projects", headers, name="Another")  # not a 422: the old request is forgotten
    assert (renewed.status_code, renewed.headers.get(REPLAYED_HEADER)) == (201, None)
    assert written(h) == {"projects": 2, "events": 2, "audit entries": 0, "keys": 1}
    [(_, _, _, _, body, created_at, _)] = stored_keys(h.database_url)
    assert (json.loads(body)["name"], created_at) == ("Another", h.clock.now())


def test_renewing_an_expired_key_leaves_the_callers_other_keys(harness: Harness) -> None:
    """A request that finds its key expired deletes that key's row only: the caller's other keys in the same context
    still answer their retries."""
    h = harness
    headers = caller(h)
    assert create(h, "/api/v1/projects", headers, key="old-key").status_code == 201
    h.clock.advance(hours=20)
    young = create(h, "/api/v1/projects", headers, name="Young", key="young-key")
    assert young.status_code == 201
    h.clock.advance(hours=4)  # the old key expired now; the young one has 20 hours to go
    renewed = create(h, "/api/v1/projects", headers, name="Renewed", key="old-key")
    assert (renewed.status_code, renewed.headers.get(REPLAYED_HEADER)) == (201, None)
    retried = create(h, "/api/v1/projects", headers, name="Young", key="young-key")
    assert (retried.status_code, retried.headers.get(REPLAYED_HEADER), retried.content) == (201, "true", young.content)
    assert sorted(key for (key, *_) in stored_keys(h.database_url)) == ["old-key", "young-key"]
    assert written(h)["projects"] == 3


def test_the_prune_job_deletes_only_expired_keys(make_harness: Callable[..., Harness]) -> None:
    h = make_harness({"cron_secret": CRON_SECRET})
    headers = caller(h)
    assert create(h, "/api/v1/projects", headers, key="key-of-the-first-day").status_code == 201
    h.clock.advance(hours=12)
    assert create(h, "/api/v1/projects", headers, key="key-of-noon").status_code == 201
    h.clock.advance(hours=12)  # the first key expires now, the second in 12 hours
    pruned = h.client.get("/api/v1/jobs/prune-expired", headers={"Authorization": f"Bearer {CRON_SECRET}"})
    assert pruned.status_code == 200, pruned.text
    assert pruned.json()["summary"]["idempotency_keys"] == 1
    assert [key for (key, *_) in stored_keys(h.database_url)] == ["key-of-noon"]


@pytest.mark.parametrize(
    "key",
    [
        pytest.param(b"", id="empty"),
        pytest.param(b"k" * 256, id="256 characters"),
        pytest.param(b"two words", id="a space"),
        pytest.param(b"tab\there", id="a tab"),
        pytest.param("clé".encode(), id="not ASCII"),
    ],
)
def test_a_key_outside_its_bounds_is_refused_before_the_create_runs(harness: Harness, key: bytes) -> None:
    h = harness
    headers = caller(h)
    raw = [(name.encode(), value.encode()) for name, value in headers.items()] + [(HEADER.encode(), key)]
    refused = h.client.post("/api/v1/projects", json={"name": "Roadmap"}, headers=raw)
    assert refused.status_code == 422
    problem = refused.json()
    assert problem["code"] == "VALIDATION_FAILED"
    assert [error["loc"] for error in problem["errors"]] == [["header", HEADER]]
    assert written(h) == NOTHING


def test_a_key_of_255_visible_characters_is_accepted(harness: Harness) -> None:
    h = harness
    headers = caller(h)
    longest = ("!~" * 128)[:255]  # the first and the last visible ASCII character
    assert create(h, "/api/v1/projects", headers, key=longest).status_code == 201
    assert create(h, "/api/v1/projects", headers, key=longest).headers.get(REPLAYED_HEADER) == "true"
    assert [key for (key, *_) in stored_keys(h.database_url)] == [longest]


def test_the_log_events_name_a_key_by_its_digest_only(harness: Harness, caplog: pytest.LogCaptureFixture) -> None:
    h = harness
    headers = caller(h)
    caplog.set_level(logging.DEBUG)
    assert create(h, "/api/v1/projects", headers).status_code == 201
    assert create(h, "/api/v1/projects", headers).status_code == 201  # a replay
    assert create(h, "/api/v1/projects", headers, name="Another").status_code == 422
    with key_in_flight(h.database_url, key_scope(h.database_url, user="user_a", route="/projects", key=KEY)):
        assert create(h, "/api/v1/projects", headers).status_code == 409
    events = {r.getMessage(): r for r in caplog.records if r.name == "app.kernel.http.idempotency"}
    assert {name: record.levelname for name, record in events.items()} == {
        "idempotent_create_replayed": "INFO",
        "idempotency_key_reused": "WARNING",
        "idempotency_key_in_use": "INFO",
    }
    for record in events.values():
        fields = {name: record.__dict__[name] for name in ("route", "method", "key_digest")}
        assert fields == {"route": "/projects", "method": "POST", "key_digest": key_digest(KEY)}
    lines = [JsonFormatter().format(record) for record in caplog.records]
    assert [line for line in lines if KEY in line] == []


# -- The rules a route that takes the dependency must follow ---------------------------------------------------------

PROBES = "/api/v1/idempotency-probes"
# Granted to an organization's admins only, so a member can be told no.
PROBE_CREATE = Permission("probe:create", personal=False, org_roles=frozenset({Role.ADMIN}))
# The same grants, for a create whose use case audits what it allows and what it refuses (guarded_write).
PROBE_AUDITED = Permission("probe:create_audited", personal=False, org_roles=frozenset({Role.ADMIN}))


class Probe(BaseModel):
    number: int


def mount_probes(h: Harness) -> list[str]:
    """Routes that take the dependency, two of which break its rules. Returns the creates that ran, by route. Each
    use case evaluates its permission, as a real one does (``requires``)."""
    auth = h.container.identity.auth
    kernel = h.container.kernel
    ran: list[str] = []
    in_transaction = APIRouter(
        prefix="/idempotency-probes",
        dependencies=[Depends(auth.authenticate), Depends(kernel.request_transaction, scope="function")],
    )
    outside = APIRouter(prefix="/idempotency-probes", dependencies=[Depends(auth.authenticate)])

    @in_transaction.post(
        "/orgs/{org_id}/for-admins", response_model=Probe, status_code=201, dependencies=[requires(PROBE_CREATE)]
    )
    def for_admins(
        ctx: Annotated[TenantContext, Depends(auth.organization)],
        idempotent: Annotated[IdempotentCreate, Depends(kernel.idempotent_creates.dependency)],
    ) -> Probe | Response:
        def run() -> Probe:
            authorize(ctx, PROBE_CREATE)
            ran.append("for-admins")
            return Probe(number=len(ran))

        return idempotent.run(ctx, run)

    @in_transaction.post(
        "/orgs/{org_id}/audited", response_model=Probe, status_code=201, dependencies=[requires(PROBE_AUDITED)]
    )
    def audited(
        ctx: Annotated[TenantContext, Depends(auth.organization)],
        idempotent: Annotated[IdempotentCreate, Depends(kernel.idempotent_creates.dependency)],
    ) -> Probe | Response:
        writes = kernel.transactions(lambda conn: conn)

        def write(_: object) -> Probe:
            ran.append("audited")
            return Probe(number=len(ran))

        def run() -> Probe:
            return guarded_write(
                writes,
                ctx,
                PROBE_AUDITED,
                target_type="probe",
                target_id="audited",
                request_id=request_id_var.get(),
                write=write,
            )

        return idempotent.run(ctx, run)

    def counting(path: str) -> None:
        """A personal create at ``path`` that counts its runs: two of them make two create routes of one context."""

        def create_probe(
            ctx: Annotated[TenantContext, Depends(auth.personal)],
            idempotent: Annotated[IdempotentCreate, Depends(kernel.idempotent_creates.dependency)],
        ) -> Probe | Response:
            def run() -> Probe:
                authorize(ctx, PROJECT_CREATE)
                ran.append(path)
                return Probe(number=len(ran))

            return idempotent.run(ctx, run)

        in_transaction.add_api_route(
            path,
            create_probe,
            methods=["POST"],
            name=f"create_probe_{path.strip('/')}",
            response_model=Probe,
            status_code=201,
            dependencies=[requires(PROJECT_CREATE)],
        )

    counting("/notes")
    counting("/tasks")

    @in_transaction.post(
        "/boxes/{box}/parts", response_model=Probe, status_code=201, dependencies=[requires(PROJECT_CREATE)]
    )
    def parts(
        box: int,
        ctx: Annotated[TenantContext, Depends(auth.personal)],
        idempotent: Annotated[IdempotentCreate, Depends(kernel.idempotent_creates.dependency)],
        size: int = 1,
    ) -> Probe | Response:
        def run() -> Probe:
            authorize(ctx, PROJECT_CREATE)
            ran.append(f"box {box}, size {size}")
            return Probe(number=len(ran))

        return idempotent.run(ctx, run)

    @in_transaction.post("/filtered", response_model=Probe, status_code=201, dependencies=[requires(PROJECT_CREATE)])
    def filtered(
        ctx: Annotated[TenantContext, Depends(auth.personal)],
        idempotent: Annotated[IdempotentCreate, Depends(kernel.idempotent_creates.dependency)],
    ) -> dict[str, object] | Response:
        def run() -> dict[str, object]:
            authorize(ctx, PROJECT_CREATE)
            ran.append("filtered")
            return {"number": len(ran), "internal": "not for clients"}  # the response model names only number

        return idempotent.run(ctx, run)

    @in_transaction.post("/releases", response_model=Probe, status_code=201, dependencies=[requires(PROJECT_CREATE)])
    def releases(
        ctx: Annotated[TenantContext, Depends(auth.personal)],
        idempotent: Annotated[IdempotentCreate, Depends(kernel.idempotent_creates.dependency)],
    ) -> Probe | Response:
        def run() -> Probe:
            authorize(ctx, PROJECT_CREATE)
            kernel.database.release_request_transaction()  # commits, and ends the key's lock with it
            ran.append("releases")
            return Probe(number=len(ran))

        return idempotent.run(ctx, run)

    @outside.post("/outside", response_model=Probe, status_code=201, dependencies=[requires(PROJECT_CREATE)])
    def outside_the_request_transaction(
        ctx: Annotated[TenantContext, Depends(auth.personal)],
        idempotent: Annotated[IdempotentCreate, Depends(kernel.idempotent_creates.dependency)],
    ) -> Probe | Response:
        def run() -> Probe:
            authorize(ctx, PROJECT_CREATE)
            ran.append("outside")
            return Probe(number=len(ran))

        return idempotent.run(ctx, run)

    h.client.app.include_router(in_transaction, prefix="/api/v1")  # type: ignore[attr-defined]
    h.client.app.include_router(outside, prefix="/api/v1")  # type: ignore[attr-defined]
    return ran


def audit_entries(h: Harness) -> list[tuple[str, str]]:
    """The audit log's actions and outcomes, oldest first."""
    rows = superuser_query(h.database_url, "SELECT action, outcome FROM app.audit_log ORDER BY id")
    return [(action, outcome) for action, outcome in rows]


def test_an_answer_from_the_key_alone_is_refused_to_a_caller_who_may_no_longer_create(harness: Harness) -> None:
    """A replay, a reused key's 422 and an in-flight key's 409 are answered without the use case, so the dependency
    checks the route's permission first: once the admin is a member, each is a 403. While still an admin, the same
    requests get those answers, so each 403 comes from that check and not from the use case."""
    h = harness
    ran = mount_probes(h)
    path = f"{PROBES}/orgs/{ACME}/for-admins"
    h.directory.set("user_admin", [ExternalMembership(ACME, Role.ADMIN)])
    headers = {**h.login("user_admin"), HEADER: KEY}
    first = h.client.post(path, headers=headers)
    assert (first.status_code, first.json()) == (201, {"number": 1})
    in_flight = {**headers, HEADER: "key-in-flight"}
    held = key_scope(
        h.database_url,
        user="user_admin",
        org=ACME,
        route="/idempotency-probes/orgs/{org_id}/for-admins",
        key=in_flight[HEADER],
    )

    def answers() -> list[int]:
        with key_in_flight(h.database_url, held):
            busy = h.client.post(path, headers=in_flight)
        replay = h.client.post(path, headers=headers)
        reused = h.client.post(f"{path}?again=1", headers=headers)
        return [busy.status_code, replay.status_code, reused.status_code]

    assert answers() == [409, 201, 422]
    h.directory.set("user_admin", [ExternalMembership(ACME, Role.MEMBER)])
    h.clock.advance(seconds=h.container.settings.membership_max_staleness_seconds + 1)
    assert answers() == [403, 403, 403]
    assert ran == ["for-admins"]


@pytest.mark.parametrize("probe", ["releases", "outside"])
def test_a_route_whose_create_is_not_in_the_keys_transaction_fails_and_stores_nothing(
    harness: Harness, probe: str
) -> None:
    """A route that releases the request transaction before its create, or runs outside it, would store the key in
    another transaction than the create's, with the lock gone: its first keyed request fails instead."""
    h = harness
    ran = mount_probes(h)
    failed = h.client.post(f"{PROBES}/{probe}", headers={**h.login("user_a"), HEADER: KEY})
    assert failed.status_code == 500
    assert written(h)["keys"] == 0
    assert ran == (["releases"] if probe == "releases" else [])


def test_a_create_that_audits_its_refusals_audits_one_with_or_without_a_key(harness: Harness) -> None:
    """NT-07, ADM-01: the dependency leaves a first request to the use case, which decides and audits a refusal if it
    audits them, so adding a key to a refused create does not drop its audit entry."""
    h = harness
    ran = mount_probes(h)
    h.directory.set("user_member", [ExternalMembership(ACME, Role.MEMBER)])
    member = h.login("user_member")
    path = f"{PROBES}/orgs/{ACME}/audited"
    without = h.client.post(path, headers=member)
    keyed = h.client.post(path, headers={**member, HEADER: KEY})
    assert [(r.status_code, r.json()["code"]) for r in (without, keyed)] == [(403, "FORBIDDEN")] * 2
    assert audit_entries(h) == [("probe:create_audited", "denied")] * 2
    assert (ran, written(h)["keys"]) == ([], 0)


def test_a_replay_of_an_audited_create_writes_no_second_audit_entry(harness: Harness) -> None:
    h = harness
    ran = mount_probes(h)
    h.directory.set("user_admin", [ExternalMembership(ACME, Role.ADMIN)])
    headers = {**h.login("user_admin"), HEADER: KEY}
    path = f"{PROBES}/orgs/{ACME}/audited"
    first = h.client.post(path, headers=headers)
    again = h.client.post(path, headers=headers)
    assert (first.status_code, again.status_code, again.headers.get(REPLAYED_HEADER)) == (201, 201, "true")
    assert again.content == first.content
    assert audit_entries(h) == [("probe:create_audited", "succeeded")]
    assert ran == ["audited"]


def test_the_same_key_sent_to_another_create_route_is_another_request(harness: Harness) -> None:
    """A key is one per route too: the same key and body sent to a second create of the same context is not held up
    while the first route's request with the key runs, and creates there rather than replay the other's response."""
    h = harness
    ran = mount_probes(h)
    headers = {**caller(h), HEADER: KEY}
    notes = key_scope(h.database_url, user="user_a", route="/idempotency-probes/notes", key=KEY)
    with key_in_flight(h.database_url, notes):
        held = h.client.post(f"{PROBES}/notes", headers=headers)
        free = h.client.post(f"{PROBES}/tasks", headers=headers)
    assert held.status_code == 409  # the lock held is the first route's
    assert (free.status_code, free.headers.get(REPLAYED_HEADER)) == (201, None)
    first_route = h.client.post(f"{PROBES}/notes", headers=headers)
    assert (first_route.status_code, first_route.headers.get(REPLAYED_HEADER)) == (201, None)
    assert ran == ["/tasks", "/notes"]
    assert sorted(route for (_, _, route, *_) in stored_keys(h.database_url)) == [
        "/idempotency-probes/notes",
        "/idempotency-probes/tasks",
    ]


def test_the_same_key_with_another_path_parameter_or_query_is_another_request(harness: Harness) -> None:
    """The key's scope is the route's template, so the fingerprint is what tells two of its paths, or two queries,
    apart: the same key and body for another box, or another size, is refused, and nothing more runs."""
    h = harness
    ran = mount_probes(h)
    headers = {**h.login("user_a"), HEADER: KEY}
    assert h.client.post(f"{PROBES}/boxes/1/parts", headers=headers).status_code == 201
    for other in (f"{PROBES}/boxes/2/parts", f"{PROBES}/boxes/1/parts?size=2"):
        refused = h.client.post(other, headers=headers)
        assert (refused.status_code, refused.json()["errors"][0]["type"]) == (422, "idempotency_key_reused"), other
    replayed = h.client.post(f"{PROBES}/boxes/1/parts", headers=headers)
    assert (replayed.status_code, replayed.headers.get(REPLAYED_HEADER)) == (201, "true")
    assert ran == ["box 1, size 1"]


def test_a_keyed_create_sends_and_stores_only_what_the_response_model_names(harness: Harness) -> None:
    """A keyed create answers what FastAPI would send without a key: the route's response_model leaves out what it
    does not name, in the first response, the stored body and the replay."""
    h = harness
    ran = mount_probes(h)
    headers = h.login("user_a")
    plain = h.client.post(f"{PROBES}/filtered", headers=headers)
    first = h.client.post(f"{PROBES}/filtered", headers={**headers, HEADER: KEY})
    again = h.client.post(f"{PROBES}/filtered", headers={**headers, HEADER: KEY})
    assert [response.json() for response in (plain, first, again)] == [{"number": 1}, {"number": 2}, {"number": 2}]
    assert again.headers.get(REPLAYED_HEADER) == "true"
    [(_, _, _, _, body, _, _)] = stored_keys(h.database_url)
    assert json.loads(body) == {"number": 2}
    assert ran == ["filtered", "filtered"]
