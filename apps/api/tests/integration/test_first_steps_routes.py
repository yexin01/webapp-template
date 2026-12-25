"""The first-steps routes (STEP-03, STEP-04): the steps a caller is told of in one context, and putting the list away
there, for themselves alone."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from app.kernel.authorization import authorize
from app.kernel.errors import ForbiddenError
from app.kernel.first_steps import FirstStep
from app.kernel.tenancy import Role, TenantContext
from app.modules.billing.domain import PRO_INSIGHT  # pack:stripe
from app.modules.identity.domain import ExternalMembership
from app.modules.projects.domain import PROJECT_DELETE, PROJECT_READ
from tests.conftest import Harness, superuser_query
from tests.integration.test_first_steps_steps import ACME, ALICE, BOB, GLOBEX, SHIPPED, base

pytestmark = pytest.mark.db

KEYS = [shipped.key for shipped in SHIPPED]


@pytest.fixture
def people(make_harness: Callable[..., Harness]) -> Harness:
    """Alice belongs to Acme as a member and to Globex as its admin, Bob to Acme as its admin."""
    harness = make_harness()
    harness.directory.set(ALICE, [ExternalMembership(ACME, Role.MEMBER), ExternalMembership(GLOBEX, Role.ADMIN)])
    harness.directory.set(BOB, [ExternalMembership(ACME, Role.ADMIN)])
    return harness


def get(harness: Harness, user: str, org: str | None = None) -> httpx.Response:
    return harness.client.get(f"{base(org)}/first-steps", headers=harness.login(user))


def read(harness: Harness, user: str, org: str | None = None) -> dict[str, Any]:
    response = get(harness, user, org)
    assert response.status_code == 200, response.text
    return dict(response.json())


def put(harness: Harness, user: str, org: str | None, dismissed: bool) -> httpx.Response:
    path = f"{base(org)}/first-steps/dismissal"
    return harness.client.put(path, json={"dismissed": dismissed}, headers=harness.login(user))


def rows(harness: Harness) -> int:
    [(count,)] = superuser_query(harness.database_url, "SELECT count(*) FROM app.first_steps_dismissals")
    return int(count)


def also(harness: Harness, key: str, permission: Any, done: Callable[[TenantContext], bool]) -> None:
    """One more step of the projects module, registered as composition does."""
    step = FirstStep(key, "Another step", "About it.", "/dashboard", permission, done)
    harness.container.first_steps.steps.register("projects", [step])


@pytest.mark.parametrize("org", [None, ACME], ids=["personal", "organization"])
def test_a_new_context_is_told_each_shipped_step_open(people: Harness, org: str | None) -> None:
    body = read(people, ALICE, org)

    shipped = [
        "files.upload",  # pack:files
        "projects.create",
        "rag.add_document",  # pack:rag
        "assistant.ask",  # pack:assistant
    ]
    assert [step["key"] for step in body["steps"] if step["key"] in KEYS] == shipped
    assert not any(step["done"] for step in body["steps"])
    assert (body["complete"], body["dismissed"]) == (False, False)
    [projects] = [step for step in body["steps"] if step["key"] == "projects.create"]
    assert projects == {
        "key": "projects.create",
        "title": "Create a project",
        "description": "Name your first project on the dashboard.",
        "path": "/dashboard",
        "done": False,
    }


def test_the_list_is_complete_once_every_step_is_done(people: Harness) -> None:
    for shipped in SHIPPED:
        shipped.add(people, ALICE, None)

    body = read(people, ALICE)

    assert {step["key"] for step in body["steps"] if step["done"]} >= set(KEYS)
    assert body["complete"] is all(step["done"] for step in body["steps"])


def test_putting_the_list_away_is_the_callers_own_and_of_that_context(people: Harness) -> None:
    response = put(people, ALICE, None, True)

    assert response.status_code == 200
    assert response.json() == {"dismissed": True}
    assert read(people, ALICE)["dismissed"] is True
    assert read(people, ALICE, ACME)["dismissed"] is False
    assert read(people, BOB)["dismissed"] is False

    assert put(people, ALICE, ACME, True).status_code == 200
    assert read(people, ALICE, ACME)["dismissed"] is True
    assert read(people, BOB, ACME)["dismissed"] is False  # a member's list is their own
    assert read(people, ALICE, GLOBEX)["dismissed"] is False

    assert put(people, ALICE, None, False).json() == {"dismissed": False}
    assert read(people, ALICE)["dismissed"] is False
    assert read(people, ALICE, ACME)["dismissed"] is True


@pytest.mark.parametrize("org", [None, ACME], ids=["personal", "organization"])
def test_the_same_change_twice_changes_nothing_more(people: Harness, org: str | None) -> None:
    for dismissed, kept in ((True, 1), (False, 0)):
        answers = [put(people, ALICE, org, dismissed) for _ in range(2)]

        assert [(a.status_code, a.json()) for a in answers] == [(200, {"dismissed": dismissed})] * 2
        assert rows(people) == kept


@pytest.mark.parametrize("org", [None, ACME], ids=["personal", "organization"])
def test_the_largest_valid_request_is_taken(people: Harness, org: str | None) -> None:
    """The body holds one field and ``false`` is its longest value, so no valid request is larger than this one."""
    headers = {**people.login(ALICE), "Content-Type": "application/json"}

    response = people.client.put(f"{base(org)}/first-steps/dismissal", content=b'{"dismissed": false}', headers=headers)

    assert (response.status_code, response.json()) == (200, {"dismissed": False})


@pytest.mark.parametrize(
    ("body", "status"),
    [
        (b"{}", 422),
        (b'{"dismissed": null}', 422),
        (b'{"dismissed": true, "user_id": "00000000-0000-4000-8000-00000000a11c"}', 422),
        (b"[true]", 422),
        (b'{"dismissed": "\xff"}', 400),
    ],
    ids=["empty", "null", "another-field", "not-an-object", "not-text"],
)
@pytest.mark.parametrize("org", [None, ACME], ids=["personal", "organization"])
def test_a_body_that_is_not_a_dismissal_is_refused(people: Harness, org: str | None, body: bytes, status: int) -> None:
    headers = {**people.login(ALICE), "Content-Type": "application/json"}

    response = people.client.put(f"{base(org)}/first-steps/dismissal", content=body, headers=headers)

    assert response.status_code == status, response.text
    assert rows(people) == 0


def test_a_member_is_not_told_a_step_that_needs_an_admin(people: Harness) -> None:
    """STEP-03: a step whose permission the caller lacks is not listed, and its module is not asked."""
    asked: list[TenantContext] = []
    also(people, "projects.tidy", PROJECT_DELETE, lambda ctx: not asked.append(ctx))

    member = get(people, ALICE, ACME)
    admin = read(people, ALICE, GLOBEX)

    assert "projects.tidy" not in member.text
    assert "Another step" not in member.text
    assert [step["done"] for step in admin["steps"] if step["key"] == "projects.tidy"] == [True]
    assert [ctx.external_org_id for ctx in asked] == [GLOBEX]


def test_a_step_whose_module_refuses_the_read_is_left_out_and_the_rest_is_answered(
    people: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    """A module whose list asks for more than the step's permission: no 403 reaches the caller of the list."""
    also(people, "projects.audit", PROJECT_READ, lambda ctx: authorize(ctx, PROJECT_DELETE) is None)

    with caplog.at_level(logging.WARNING):
        member = read(people, ALICE, ACME)
    admin = read(people, ALICE, GLOBEX)

    assert "projects.create" in [step["key"] for step in member["steps"]]
    assert "projects.audit" not in [step["key"] for step in member["steps"]]
    assert "projects.audit" in [step["key"] for step in admin["steps"]]
    assert [r.step for r in caplog.records if r.message == "first_step_check_refused"] == ["projects.audit"]  # type: ignore[attr-defined]


def test_a_check_refused_inside_its_transaction_leaves_the_rest_of_the_list(people: Harness) -> None:
    """A module that refuses once its block is open rolls back that block, never what the list asks next."""
    tx = people.container.kernel.transactions(lambda conn: None)

    def refused(ctx: TenantContext) -> bool:
        with tx.as_tenant(ctx):
            raise ForbiddenError("not for this caller")

    also(people, "projects.audit", PROJECT_READ, refused)
    add_project = next(shipped.add for shipped in SHIPPED if shipped.key == "projects.create")
    add_project(people, ALICE, ACME)

    body = read(people, ALICE, ACME)

    assert "projects.audit" not in [step["key"] for step in body["steps"]]
    assert [step["done"] for step in body["steps"] if step["key"] == "projects.create"] == [True]
    assert body["dismissed"] is False


# pack:stripe:start
def test_a_step_behind_a_plan_is_left_out_for_a_caller_without_it(people: Harness) -> None:
    """Billing refuses with its own 403, ``ENTITLEMENT_REQUIRED``: it leaves the step out too, never the list."""
    billing = people.container.billing.service
    also(people, "projects.insight", PROJECT_READ, lambda ctx: billing.require_feature(ctx, PRO_INSIGHT) is None)

    keys = [step["key"] for step in read(people, ALICE)["steps"]]

    assert "projects.create" in keys
    assert "projects.insight" not in keys


# pack:stripe:end


def test_a_check_that_fails_fails_the_request(people: Harness) -> None:
    def broken(ctx: TenantContext) -> bool:
        raise RuntimeError("the store is away")

    also(people, "projects.broken", PROJECT_READ, broken)

    response = get(people, ALICE)

    assert response.status_code == 500
    assert "the store is away" not in response.text


def test_a_caller_outside_the_organization_reads_and_changes_nothing(people: Harness) -> None:
    for user, org in ((BOB, GLOBEX), (ALICE, "org_nobody")):
        assert get(people, user, org).status_code == 404
        assert put(people, user, org, True).status_code == 404
    assert rows(people) == 0
