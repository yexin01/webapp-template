"""No key reaches another tenant's row by any operation, and no key passes a route that declares an access kind (T-36).

Two sweeps, each driven by what the application has, so that a module added later is covered without an edit here:

- the contract sweep (test_contract_conformance.py), which every module adds its requests to: each request is first
  made, at the moment its target exists, with the keys of a user who has nothing to do with it, a personal key and an
  organization key that name every permission that user holds. No row of anyone else is added, changed or removed, and
  nothing of anyone else is answered;
- every route of the application, with the same keys: what each declares decides what they get.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator, Mapping
from typing import Any
from urllib.parse import urlparse

import httpx
import psycopg
import pytest
from fastapi.routing import APIRoute, iter_route_contexts

from app.kernel.authorization import Access, Permission
from app.kernel.http.auth import Requires, requirements_of
from app.kernel.tenancy import Role
from app.modules.identity.adapters.clerk import ClerkWebhookVerifier
from app.modules.identity.domain import ExternalMembership
from app.modules.projects.domain import PROJECT_CREATE, PROJECT_READ
from tests.conftest import Harness
from tests.integration import test_contract_conformance as conformance
from tests.integration.test_platform import SVIX_SECRET, _requires_auth
from tests.openapi_contract import Record

pytestmark = pytest.mark.db

API = "/api/v1"
THEM = "user_mallory"
THEIR_ORG = "org_mallory"
UNKNOWN = conformance.UNKNOWN
# Counters, and the events the dispatcher leases and marks: what any request moves, whoever makes it.
VOLATILE = {"rate_limit_counters", "outbox"}
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")

Make = Callable[..., Harness]
Headers = dict[str, str]


def key_of(harness: Harness, headers: Headers, base: str, scopes: list[str] | None = None) -> str:
    """A key made through the routes, naming ``scopes``, or every permission its maker holds there."""
    scopes = scopes or harness.client.get(base, headers=headers).json()["scopes"]
    body = {"name": "swept", "scopes": scopes, "expires_in_days": 30}
    response = harness.client.post(base, json=body, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()["key"]


def their_keys(harness: Harness, scopes: list[str] | None = None) -> dict[str, str]:
    """The attacker: an administrator of an organization of their own, with a key for each of their contexts."""
    harness.directory.set(THEM, [ExternalMembership(THEIR_ORG, Role.ADMIN)])
    them = harness.login(THEM)
    return {
        "personal": key_of(harness, them, f"{API}/api-keys", scopes),
        "organization": key_of(harness, them, f"{API}/orgs/{THEIR_ORG}/api-keys", scopes),
    }


class Database:
    """Every row of every table of the application, read as the administrator."""

    def __init__(self, url: str) -> None:
        self._conn = psycopg.connect(url, autocommit=True)
        tables = self._conn.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'app' AND table_type = 'BASE TABLE' ORDER BY table_name"
        ).fetchall()
        self._sql = " UNION ALL ".join(
            f"SELECT '{table}', to_jsonb(t)::text FROM app.\"{table}\" t"
            for (table,) in tables
            if table not in VOLATILE
        )

    def rows(self) -> set[tuple[str, str]]:
        return set(self._conn.execute(self._sql).fetchall())  # type: ignore[arg-type]

    def close(self) -> None:
        self._conn.close()


def scalars(value: Any) -> Iterator[str]:
    if isinstance(value, dict):
        for item in value.values():
            yield from scalars(item)
    elif isinstance(value, list):
        for item in value:
            yield from scalars(item)
    elif isinstance(value, str):
        yield value


def not_the_attackers(rows: set[tuple[str, str]]) -> set[tuple[str, str]]:
    """The rows that are not the attacker's. A row is theirs when it names them, or a row of theirs, so that a child
    row without an owner column of its own counts as its parent's."""
    theirs = {THEM, THEIR_ORG}
    remaining = [(row, json.loads(row[1])) for row in rows]
    while True:
        claimed = [data for _, data in remaining if theirs.intersection(scalars(data))]
        if not claimed:
            return {row for row, _ in remaining}
        theirs.update(str(data["id"]) for data in claimed if _UUID.fullmatch(str(data.get("id", ""))))
        remaining = [(row, data) for row, data in remaining if not theirs.intersection(scalars(data))]


def identifiers_of_others(rows: set[tuple[str, str]]) -> set[str]:
    """What names a row, a user or an organization that is not the attacker's."""
    found = {"user_a", "user_b", conformance.ORG, conformance.OTHER_ORG}
    for _, text in not_the_attackers(rows):
        identifier = str(json.loads(text).get("id", ""))
        if _UUID.fullmatch(identifier):
            found.add(identifier)
    return found


def names_any(value: Any, identifiers: set[str]) -> bool:
    """Whether a value of ``value``, never the name of a field, holds one of ``identifiers``."""
    return any(identifier in scalar for scalar in scalars(value) for identifier in identifiers)


def requirement_of(harness: Harness, method: str, template: str) -> Requires | None:
    """What the route that serves ``template`` declares, the include's declaration counted."""
    for context in iter_route_contexts(harness.client.app.routes):  # type: ignore[attr-defined]
        if context.path_format == template and method in (context.methods or ()):
            assert context.dependant is not None
            found = requirements_of(context.dependant.dependencies)
            return found[0] if found else None
    return None


class Attacked(conformance.Sweep):
    """The contract sweep, each request of it first made with the attacker's keys."""

    def __init__(self, harness: Harness, keys: dict[str, str], database: Database) -> None:
        super().__init__(harness)
        self.keys = keys
        self.database = database
        self.attacks = 0
        self.problems: list[str] = []

    def __call__(self, method: str, path: str, expect: int, **kwargs: Any) -> httpx.Response:
        operation = conformance.CONTRACT.operation(method, urlparse(path).path)
        if operation is not None and operation.spec.get("security"):
            for context, key in self.keys.items():
                self.attack(context, key, method, path, operation.template, kwargs)
        return super().__call__(method, path, expect, **kwargs)

    def attack(self, context: str, key: str, method: str, path: str, template: str, kwargs: Mapping[str, Any]) -> None:
        headers = {n: v for n, v in kwargs.get("headers", {}).items() if n.lower() != "authorization"}
        sent = {name: value for name, value in kwargs.items() if name != "headers"}
        before = self.database.rows()
        response = self.harness.client.request(
            method, path, headers={**headers, "Authorization": f"Bearer {key}"}, **sent
        )
        after = self.database.rows()
        self.attacks += 1
        what = f"{method} {path} with the {context} key: {response.status_code}"
        record = Record(
            method,
            urlparse(str(response.request.url)).path,
            response.status_code,
            response.headers.get("content-type", ""),
            response.content,
            {name.lower(): value for name, value in response.headers.items()},
        )
        self.problems += [f"{what}: {problem}" for problem in conformance.CONTRACT.conformance(record)]

        # Added, changed or removed: a row that names somebody else is theirs, whoever else it names too. A row
        # that names nobody, such as a count the whole platform shares, is nobody's.
        others = identifiers_of_others(before)
        for table, row in sorted(before ^ after):
            if names_any(json.loads(row), others):
                self.problems.append(f"{what}: a row of another in app.{table} changed: {row[:200]}")

        asked = f"{path} {json.dumps(sent, default=str)}"
        named = {identifier for identifier in others if identifier in asked}
        answered = response.json() if "json" in response.headers.get("content-type", "") else None
        leaked = sorted(i for i in others - named if names_any(answered, {i}))
        if leaked:
            self.problems.append(f"{what}: answered what names another: {leaked[:3]}")
        if named and response.status_code not in (400, 401, 403, 404, 422):
            self.problems.append(f"{what}: a request that names another's was not refused")
        declared = requirement_of(self.harness, method, template)
        takes_none = declared is not None and isinstance(declared.requirement, Access) and not declared.answers_keys
        refusal = 403
        # pack:mcp:start
        # Agent access signs in on its own, and answers a key as any other credential it does not know.
        if template == f"{API}/mcp":
            refusal = 401
        # pack:mcp:end
        if takes_none and response.status_code != refusal:
            # The framework refuses a body it cannot read (400) before anyone signs in: then a request with no
            # credential is refused the same way, and no route took anything.
            unsigned = self.harness.client.request(method, path, headers=headers, **sent)
            if not response.status_code == unsigned.status_code == 400:
                self.problems.append(f"{what}: a route that declares no permission took a key")


def test_the_contract_sweep_with_another_tenants_keys_reaches_nothing_of_anyone(make_harness: Make) -> None:
    harness = make_harness(
        {**conformance.SETTINGS, "api_key_requests_per_minute": 100_000},
        identity_webhook_verifier=ClerkWebhookVerifier(SVIX_SECRET),
    )
    harness.directory.set("user_a", [ExternalMembership(conformance.ORG, Role.ADMIN)])
    harness.directory.set("user_b", [ExternalMembership(conformance.OTHER_ORG, Role.MEMBER)])
    keys = their_keys(harness)
    database = Database(harness.database_url)
    try:
        sweep = Attacked(harness, keys, database)
        conformance.test_every_operation_answers_as_the_document_says_when_signed_in(sweep)
        assert sweep.problems == []
        # Not a count of today's operations: the sweep must have run, each request of it with both keys.
        assert sweep.attacks >= 2 * len(sweep.answered)
    finally:
        database.close()


# -- Every route of the application --------------------------------------------------------------------------------------


def routes_that_declare(harness: Harness) -> list[tuple[str, str, Requires, bool]]:
    """Each operation of the application with a declaration: its method, path, declaration, and whether it signs in
    with a session (``AuthDeps.authenticate``)."""
    authenticate = harness.container.identity.auth.authenticate
    found = []
    for context in iter_route_contexts(harness.client.app.routes):  # type: ignore[attr-defined]
        if not isinstance(context.original_route, APIRoute) or context.dependant is None:
            continue
        declared = requirements_of(context.dependant.dependencies)
        if not declared:
            continue
        signs_in = _requires_auth(context.dependant, authenticate)
        found += [(method, context.path_format, declared[0], signs_in) for method in sorted(context.methods or ())]
    return found


def url(template: str, org: str) -> str:
    return re.sub(r"\{([^}]+)\}", lambda m: org if m[1] == "org_id" else UNKNOWN, template)


def answer(harness: Harness, method: str, path: str, key: str) -> tuple[int, str]:
    response = harness.client.request(method, path, headers={"Authorization": f"Bearer {key}"})
    detail = response.json().get("detail", "") if "json" in response.headers.get("content-type", "") else ""
    return response.status_code, detail if isinstance(detail, str) else ""


def held(make_harness: Make, **settings: Any) -> Harness:
    harness = make_harness({"api_key_requests_per_minute": 100_000, "writes_per_user_per_minute": 600, **settings})
    harness.directory.set("user_a", [ExternalMembership(conformance.ORG, Role.ADMIN)])
    return harness


def test_every_route_holds_another_tenants_keys_to_what_it_declares(make_harness: Make) -> None:
    harness = held(make_harness)
    keys = their_keys(harness)
    routes = routes_that_declare(harness)
    wrong: list[str] = []
    seen: dict[str, int] = {"access": 0, "permission": 0}
    for method, template, declared, signs_in in routes:
        on_org = "{org_id}" in template
        requirement = declared.requirement
        for context, key in keys.items():
            for org in {conformance.ORG, THEIR_ORG} if on_org else {THEIR_ORG}:
                status, detail = answer(harness, method, url(template, org), key)
                what = f"{method} {template} ({org if on_org else 'no organization'}), {context} key: {status} {detail}"
                if not signs_in:  # agent access has its own sign-in, which takes no key
                    expected = status in (401, 403, 404)
                elif declared.answers_keys:
                    expected = status == 200
                elif isinstance(requirement, Access):
                    seen["access"] += 1
                    expected = status == 403 and "does not accept a key" in detail
                else:
                    seen["permission"] += 1
                    fits = (context == "organization") == on_org and (not on_org or org == THEIR_ORG)
                    # Refused for what the key is: outside its context, or without this scope where it is.
                    refused = status == 403 and ("another context" in detail or "not have the scope" in detail)
                    expected = status != 401 and refused != fits
                if not expected:
                    wrong.append(what)
    assert wrong == []
    assert min(seen.values()) > 0, "no route of one kind was requested: the sweep checked nothing"


def test_every_permission_route_refuses_a_key_without_its_permission(make_harness: Make) -> None:
    """Two keys of one permission each: every permission route gets the one that lacks its permission."""
    harness = held(make_harness)
    them = their_keys(harness, [PROJECT_READ.name])
    other = {
        "personal": key_of(harness, harness.login(THEM), f"{API}/api-keys", [PROJECT_CREATE.name]),
        "organization": key_of(harness, harness.login(THEM), f"{API}/orgs/{THEIR_ORG}/api-keys", [PROJECT_CREATE.name]),
    }
    checked, wrong = 0, []
    for method, template, declared, signs_in in routes_that_declare(harness):
        requirement = declared.requirement
        if not signs_in or not isinstance(requirement, Permission):
            continue
        context = "organization" if "{org_id}" in template else "personal"
        key = (other if requirement == PROJECT_READ else them)[context]
        status, detail = answer(harness, method, url(template, THEIR_ORG), key)
        checked += 1
        if status != 403 or f"does not have the scope {requirement.name}" not in detail:
            wrong.append(f"{method} {template}: {status} {detail}")
    assert wrong == []
    assert checked > 0


def test_a_removed_members_key_is_dead_on_every_route(make_harness: Make) -> None:
    harness = held(make_harness)
    key = their_keys(harness)["organization"]
    harness.directory.set(THEM, [])
    harness.clock.advance(seconds=301)
    checked, wrong = 0, []
    for method, template, declared, signs_in in routes_that_declare(harness):
        if not signs_in or not isinstance(declared.requirement, Permission) or "{org_id}" not in template:
            continue
        status, detail = answer(harness, method, url(template, THEIR_ORG), key)
        checked += 1
        # 404 of a non-member; 422 or 400 where the input is refused before the context is resolved.
        if status not in (404, 422):
            wrong.append(f"{method} {template}: {status} {detail}")
    assert wrong == []
    assert checked > 0


def test_every_operation_that_takes_a_key_answers_429_past_the_keys_limit(make_harness: Make) -> None:
    harness = held(make_harness, api_key_requests_per_minute=1)
    keys = their_keys(harness)
    for key in keys.values():
        assert (
            harness.client.get(f"{API}/api-keys/current", headers={"Authorization": f"Bearer {key}"}).status_code == 200
        )
    taking = [
        op for op in conformance.CONTRACT.operations if any("apiKeyAuth" in s for s in op.spec.get("security", []))
    ]
    assert taking
    for operation in taking:
        context = "organization" if "{org_id}" in operation.template else "personal"
        response = harness.client.request(
            operation.method,
            url(operation.template, THEIR_ORG),
            headers={"Authorization": f"Bearer {keys[context]}"},
        )
        assert (response.status_code, response.json()["code"]) == (429, "RATE_LIMITED"), operation.template
        assert int(response.headers["retry-after"]) >= 1
