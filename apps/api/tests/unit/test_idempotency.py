"""What an ``Idempotency-Key`` stands for, without a database (API-05): the request's fingerprint, the key's scope
and lock, and what the logs show of it. The behavior against PostgreSQL is in tests/integration/test_idempotency.py.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi import APIRouter
from fastapi.routing import APIRoute

from app.kernel.authorization import Access
from app.kernel.http.auth import requires
from app.kernel.http.idempotency import _declared_permission, fingerprint, key_digest
from app.kernel.infrastructure.idempotency import KeyScope
from app.modules.projects.domain import PROJECT_CREATE

USER = uuid.UUID(int=1)
ORG = uuid.UUID(int=2)
OTHER_ORG = uuid.UUID(int=3)


def test_spacing_and_the_order_of_object_keys_do_not_change_the_fingerprint() -> None:
    compact = fingerprint({}, [], b'{"name":"Roadmap","tags":["a","b"],"meta":{"x":1,"y":2}}')
    spaced = fingerprint({}, [], b'{ "meta": {"y": 2, "x": 1},\n  "tags": ["a", "b"], "name": "Roadmap" }')
    escaped = fingerprint({}, [], b'{"name":"Road\\u006dap","tags":["a","b"],"meta":{"x":1,"y":2}}')
    assert compact == spaced == escaped
    assert len(compact) == 32  # SHA-256, as the table's CHECK requires


def test_the_order_of_query_parameters_does_not_change_the_fingerprint_but_the_order_of_a_lists_values_does() -> None:
    assert fingerprint({}, [("a", "1"), ("b", "2")], b"") == fingerprint({}, [("b", "2"), ("a", "1")], b"")
    assert fingerprint({}, [("tag", "x"), ("tag", "y")], b"") != fingerprint({}, [("tag", "y"), ("tag", "x")], b"")


@pytest.mark.parametrize(
    ("path", "query", "body"),
    [
        pytest.param({"org_id": "org_a"}, [], b'{"name":"Budget"}', id="another body"),
        pytest.param({"org_id": "org_a"}, [], b'{"name":"Roadmap","extra":null}', id="another field"),
        pytest.param({"org_id": "org_a"}, [], b'{"name":["Roadmap"]}', id="another type"),
        pytest.param({"org_id": "org_b"}, [], b'{"name":"Roadmap"}', id="another path parameter"),
        pytest.param({"org_id": "org_a"}, [("dry_run", "1")], b'{"name":"Roadmap"}', id="another query"),
        pytest.param({"org_id": "org_a"}, [], b"", id="no body"),
    ],
)
def test_another_request_has_another_fingerprint(
    path: dict[str, str], query: list[tuple[str, str]], body: bytes
) -> None:
    request = fingerprint({"org_id": "org_a"}, [], b'{"name":"Roadmap"}')
    assert request == fingerprint({"org_id": "org_a"}, [], b'{"name":"Roadmap"}')
    assert fingerprint(path, query, body) != request


def test_a_body_that_is_not_json_has_a_fingerprint_no_json_body_has() -> None:
    assert fingerprint({}, [], b"not json") == fingerprint({}, [], b"not json")
    assert fingerprint({}, [], b"not json") != fingerprint({}, [], b'"not json"')
    assert fingerprint({}, [], b"not json") != fingerprint({}, [], b"not  json")


def test_the_digest_in_the_logs_is_short_and_does_not_hold_the_key() -> None:
    key = "0c7d5e1a-test-only-idempotency-key"
    digest = key_digest(key)
    assert len(digest) == 12
    assert int(digest, 16) >= 0  # hex digits
    assert key not in digest
    assert digest != key_digest(key + "x")


@pytest.mark.parametrize(
    ("left", "right"),
    [
        pytest.param(
            KeyScope(USER, None, "POST", "/a", 'b","c'),
            KeyScope(USER, None, "POST", '/a","b', "c"),
            id="a quote in the key or the route",
        ),
        pytest.param(KeyScope(USER, None, "POST", "/a", "k"), KeyScope(USER, ORG, "POST", "/a", "k"), id="the context"),
        pytest.param(
            KeyScope(USER, ORG, "POST", "/a", "k"), KeyScope(USER, OTHER_ORG, "POST", "/a", "k"), id="the organization"
        ),
        pytest.param(KeyScope(USER, None, "POST", "/a", "k"), KeyScope(ORG, None, "POST", "/a", "k"), id="the user"),
        pytest.param(KeyScope(USER, None, "POST", "/a", "k"), KeyScope(USER, None, "PUT", "/a", "k"), id="the method"),
        pytest.param(KeyScope(USER, None, "POST", "/a", "k"), KeyScope(USER, None, "POST", "/b", "k"), id="the route"),
        pytest.param(KeyScope(USER, None, "POST", "/a", "k"), KeyScope(USER, None, "POST", "/a", "j"), id="the key"),
    ],
)
def test_two_scopes_never_share_a_lock(left: KeyScope, right: KeyScope) -> None:
    assert left.lock_name() != right.lock_name()
    assert left.lock_name() == KeyScope(left.user_id, left.org_id, left.method, left.route, left.key).lock_name()


def _route(*dependencies: object) -> APIRoute:
    router = APIRouter()

    @router.post("/things", status_code=201, dependencies=list(dependencies))  # type: ignore[arg-type]
    def create_thing() -> None:
        return None

    route = router.routes[0]
    assert isinstance(route, APIRoute)
    return route


def test_the_permission_a_replay_needs_is_the_one_the_route_declares() -> None:
    assert _declared_permission(_route(requires(PROJECT_CREATE))) is PROJECT_CREATE
    assert _declared_permission(_route(requires(Access.ANY_MEMBER))) is None  # met by the context's resolution
    assert _declared_permission(_route(requires(Access.OWN_ACCOUNT))) is None


def test_an_operator_route_cannot_take_a_key() -> None:
    with pytest.raises(RuntimeError, match="an operator route cannot take an Idempotency-Key"):
        _declared_permission(_route(requires(Access.OPERATOR)))
