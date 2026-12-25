"""The list of first steps (STEP-02, STEP-03): which steps a caller is told of, what "done" and "complete" mean, and
putting the list away. No database: the store of dismissals is a fake, and each step's check is its own function."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace

import pytest

from app.kernel.authorization import ADMIN_ONLY, ALL_ROLES, Permission
from app.kernel.errors import DomainError, ForbiddenError, NotFoundError
from app.kernel.first_steps import FirstStep, FirstSteps
from app.kernel.tenancy import ContextKind, Role, TenantContext
from app.modules.first_steps.domain import Checklist, StepState
from app.modules.first_steps.service import FirstStepsService

USER, ORG = uuid.uuid4(), uuid.uuid4()
PERSONAL = TenantContext(USER, "user_a", ContextKind.PERSONAL)
MEMBER = TenantContext(USER, "user_a", ContextKind.ORGANIZATION, ORG, "org_x", Role.MEMBER)
ADMIN = replace(MEMBER, role=Role.ADMIN)

ADD = Permission("thing:add", personal=True, org_roles=ALL_ROLES)
MANAGE = Permission("thing:manage", personal=False, org_roles=ADMIN_ONLY)


class Dismissals:
    """The store's rows, as (user, organization or None)."""

    def __init__(self) -> None:
        self.rows: set[tuple[uuid.UUID, uuid.UUID | None]] = set()
        self.role: Role | None = Role.MEMBER  # the membership a write reads again under a lock

    def is_dismissed(self, ctx: TenantContext) -> bool:
        return (ctx.user_id, ctx.org_id) in self.rows

    def dismiss(self, ctx: TenantContext) -> None:
        self.rows.add((ctx.user_id, ctx.org_id))

    def restore(self, ctx: TenantContext) -> None:
        self.rows.discard((ctx.user_id, ctx.org_id))


class Tx:
    def __init__(self, repo: Dismissals) -> None:
        self.repo = repo

    def lock_my_role(self, org_id: uuid.UUID) -> Role | None:
        return self.repo.role


class Transactions:
    def __init__(self, repo: Dismissals) -> None:
        self.repo = repo

    @contextmanager
    def as_tenant(self, ctx: TenantContext) -> Iterator[Tx]:
        yield Tx(self.repo)


class Check:
    """A step's check: whether the thing is there, and who asked."""

    def __init__(self, answer: bool | Exception = False) -> None:
        self.answer = answer
        self.asked: list[TenantContext] = []

    def __call__(self, ctx: TenantContext) -> bool:
        self.asked.append(ctx)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def step(key: str, done: Callable[[TenantContext], bool], permission: Permission = ADD) -> FirstStep:
    return FirstStep(key, f"Title of {key}", f"About {key}.", "/things", permission, done)


def service(*steps: FirstStep, dismissals: Dismissals | None = None) -> FirstStepsService:
    registry = FirstSteps()
    registry.register("things", steps)
    return FirstStepsService(Transactions(dismissals or Dismissals()), registry)  # type: ignore[arg-type]


def test_the_steps_are_listed_in_their_order_each_as_its_check_says() -> None:
    first, second = Check(True), Check(False)

    listed = service(step("things.first", first), step("things.second", second)).list(PERSONAL)

    assert listed == Checklist(
        steps=(
            StepState("things.first", "Title of things.first", "About things.first.", "/things", True),
            StepState("things.second", "Title of things.second", "About things.second.", "/things", False),
        ),
        dismissed=False,
    )
    assert not listed.complete
    assert first.asked == second.asked == [PERSONAL]


@pytest.mark.parametrize("ctx", [PERSONAL, MEMBER], ids=["personal", "member"])
def test_a_step_whose_permission_the_caller_lacks_is_neither_listed_nor_asked(ctx: TenantContext) -> None:
    manage, add = Check(True), Check(True)

    listed = service(step("things.manage", manage, MANAGE), step("things.add", add)).list(ctx)

    assert [s.key for s in listed.steps] == ["things.add"]
    assert manage.asked == []
    assert listed.complete  # every listed step is done


def test_an_admin_is_told_the_step_for_admins() -> None:
    listed = service(step("things.manage", Check(False), MANAGE)).list(ADMIN)

    assert [s.key for s in listed.steps] == ["things.manage"]
    assert not listed.complete


@pytest.mark.parametrize(
    ("steps", "complete"),
    [
        ((), False),  # nothing to do is not a list that was done
        ((step("things.manage", Check(True), MANAGE),), False),  # the only step is not this caller's
        ((step("things.add", Check(True)), step("things.share", Check(True))), True),
        ((step("things.add", Check(True)), step("things.share", Check(False))), False),
    ],
    ids=["no step", "no step for the caller", "all done", "one open"],
)
def test_the_list_is_complete_when_it_has_a_step_and_every_step_is_done(
    steps: tuple[FirstStep, ...], complete: bool
) -> None:
    assert service(*steps).list(MEMBER).complete is complete


class PlanRequiredError(DomainError):
    """A 403 that is no ``ForbiddenError``, as a check of a plan raises one."""

    code = "PLAN_REQUIRED"
    status = 403


@pytest.mark.parametrize("refusal", [ForbiddenError(), PlanRequiredError()], ids=["permission", "plan"])
def test_a_check_that_the_module_refuses_leaves_its_step_out(
    refusal: DomainError, caplog: pytest.LogCaptureFixture
) -> None:
    """A read refused to this caller, because it asks for more than the step's permission or for something their plan
    lacks, leaves the step out, and the route answers, never a 403 (the route asked ``is_allowed`` first)."""
    refused, other = Check(refusal), Check(True)

    with caplog.at_level(logging.WARNING):
        listed = service(step("things.refused", refused), step("things.add", other)).list(PERSONAL)

    assert [s.key for s in listed.steps] == ["things.add"]
    [record] = [r for r in caplog.records if r.message == "first_step_check_refused"]
    assert record.step == "things.refused"  # type: ignore[attr-defined]
    assert str(USER) not in caplog.text


@pytest.mark.parametrize("error", [NotFoundError(), RuntimeError("the database is away")])
def test_a_check_that_fails_otherwise_fails_the_list(error: Exception) -> None:
    listing = service(step("things.add", Check(True)), step("things.share", Check(error)))

    with pytest.raises(type(error)):
        listing.list(PERSONAL)


def test_the_list_says_whether_the_caller_put_it_away_here() -> None:
    dismissals = Dismissals()
    listing = service(step("things.add", Check(False)), dismissals=dismissals)
    dismissals.rows.add((USER, ORG))

    assert listing.list(MEMBER).dismissed
    assert not listing.list(PERSONAL).dismissed


@pytest.mark.parametrize("ctx", [PERSONAL, MEMBER], ids=["personal", "member"])
def test_putting_the_list_away_and_showing_it_again(ctx: TenantContext) -> None:
    dismissals = Dismissals()
    listing = service(dismissals=dismissals)

    assert listing.set_dismissed(ctx, True) is True
    assert listing.set_dismissed(ctx, True) is True
    assert dismissals.rows == {(USER, ctx.org_id)}

    assert listing.set_dismissed(ctx, False) is False
    assert listing.set_dismissed(ctx, False) is False
    assert dismissals.rows == set()


def test_a_member_removed_since_the_request_began_changes_nothing() -> None:
    dismissals = Dismissals()
    dismissals.role = None

    with pytest.raises(NotFoundError):
        service(dismissals=dismissals).set_dismissed(MEMBER, True)

    assert dismissals.rows == set()
