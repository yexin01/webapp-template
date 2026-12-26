"""The ``Flags`` port as the module answers it (FLAG-04, FLAG-05): one read of the rules for a request, the public
values for a caller, and a flag that no module declares."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, cast
from uuid import UUID

import pytest

from app.kernel.authorization import recording_evaluations
from app.kernel.errors import InvalidRequestError
from app.kernel.feature_flags import FeatureFlag, FlagDeclarations, one_read_per_request
from app.kernel.ports import Transactions
from app.kernel.tenancy import ContextKind, Role, TenantContext
from app.modules.feature_flags.domain import Rule
from app.modules.feature_flags.ports import FlagRuleRepository
from app.modules.feature_flags.service import FlagService

ALICE = UUID("00000000-0000-4000-8000-00000000a11c")
ACME = UUID("00000000-0000-4000-8000-0000000a0001")

BOARD = FeatureFlag("projects.new_board", "A flag made for a test.", public=True)
ENGINE = FeatureFlag("projects.new_engine", "A private flag made for a test.")
EXPORT = FeatureFlag("reports.export", "A flag made for a test.", default=True, public=True)


class Rules:
    """A repository that gives back the rules it was made with, and records each read."""

    def __init__(self, *rules: Rule) -> None:
        self.rules = list(rules)
        self.reads: list[tuple[UUID, UUID | None]] = []
        self.roles: list[str] = []  # the database role of the block each read was made in

    def visible_rules(self, user_id: UUID, org_id: UUID | None) -> list[Rule]:
        self.reads.append((user_id, org_id))
        return self.rules


class Block:
    def __init__(self, repo: Rules) -> None:
        self.repo = repo


class Tenant:
    """``Transactions`` whose tenant and system blocks hold the fake repository."""

    def __init__(self, repo: Rules) -> None:
        self.repo = repo

    @contextmanager
    def as_tenant(self, ctx: TenantContext) -> Iterator[Block]:
        self.repo.roles.append("app_api")
        yield Block(self.repo)

    @contextmanager
    def as_system(self) -> Iterator[Block]:
        self.repo.roles.append("app_worker")
        yield Block(self.repo)


def declared(*flags: FeatureFlag) -> FlagDeclarations:
    declarations = FlagDeclarations()
    for flag in flags:
        declarations.register(flag.key.split(".")[0], [flag])
    return declarations


def service(rules: Rules, *flags: FeatureFlag) -> FlagService:
    transactions = cast(Transactions[FlagRuleRepository], Tenant(rules))
    return FlagService(transactions, declared(*flags))


def context(org_id: UUID | None = None) -> TenantContext:
    kind = ContextKind.PERSONAL if org_id is None else ContextKind.ORGANIZATION
    return TenantContext(
        kind=kind,
        user_id=ALICE,
        external_user_id="user_a",
        org_id=org_id,
        external_org_id=None if org_id is None else "org_acme",
        role=None if org_id is None else Role.MEMBER,
    )


def on_for_everyone(key: str) -> Rule:
    return Rule(key, None, None, True, 100)


def test_a_request_reads_the_rules_once_however_many_flags_it_asks_for() -> None:
    rules = Rules(on_for_everyone(BOARD.key))
    flags = service(rules, BOARD, ENGINE)

    with one_read_per_request():
        answers = [flags.enabled(context(), BOARD), flags.enabled(context(), ENGINE), flags.enabled(context(), BOARD)]
        flags.public_values(context())

    assert answers == [True, False, True]
    assert rules.reads == [(ALICE, None)]


def test_a_request_that_asks_in_two_contexts_reads_the_rules_of_each_once() -> None:
    rules = Rules()
    flags = service(rules, BOARD)
    with one_read_per_request():
        for ctx in (context(), context(ACME), context(), context(ACME)):
            flags.enabled(ctx, BOARD)
    assert rules.reads == [(ALICE, None), (ALICE, ACME)]


def test_outside_a_request_each_question_reads_the_rules() -> None:
    rules = Rules()
    flags = service(rules, BOARD)
    flags.enabled(context(), BOARD)
    flags.enabled(context(), BOARD)
    assert len(rules.reads) == 2


def test_work_without_a_request_asks_for_a_user_and_an_organization_by_their_ids() -> None:
    rules = Rules(Rule(BOARD.key, ACME, None, True, None))
    flags = service(rules, BOARD)

    with one_read_per_request():  # nothing is kept: each question reads, and as the worker
        answers = [flags.enabled_for(BOARD, user_id=ALICE, org_id=org) for org in (ACME, None, ACME)]

    assert answers == [True, False, True]
    assert rules.reads == [(ALICE, ACME), (ALICE, None), (ALICE, ACME)]
    assert rules.roles == ["app_worker"] * 3


def test_a_flag_that_no_module_declares_cannot_be_asked_for() -> None:
    rules = Rules(on_for_everyone(ENGINE.key))
    with pytest.raises(RuntimeError, match="feature_flags"):
        service(rules, BOARD).enabled(context(), ENGINE)
    with pytest.raises(RuntimeError, match="feature_flags"):
        service(rules, BOARD).enabled_for(ENGINE, user_id=ALICE, org_id=None)
    assert rules.reads == []


def test_a_flag_is_answered_as_it_is_declared_not_as_it_is_passed() -> None:
    flags = service(Rules(), EXPORT)
    again = FeatureFlag(EXPORT.key, "Another object for the same key.", default=False)
    assert flags.enabled(context(), again) is True  # the declared default


def test_the_public_values_are_those_of_the_public_flags_by_key_in_order() -> None:
    rules = Rules(on_for_everyone(BOARD.key), on_for_everyone(ENGINE.key), Rule("reports.gone", None, None, True, 100))
    values = service(rules, ENGINE, BOARD, EXPORT).public_values(context())
    assert list(values.items()) == [("projects.new_board", True), ("reports.export", True)]


def test_a_flag_that_is_not_public_is_answered_on_the_server_and_left_out_of_the_public_values() -> None:
    flags = service(Rules(on_for_everyone(ENGINE.key)), ENGINE, EXPORT)
    assert flags.enabled(context(), ENGINE) is True
    assert flags.public_values(context()) == {"reports.export": True}


def test_with_no_public_flag_the_public_values_read_nothing() -> None:
    rules = Rules()
    assert service(rules, ENGINE).public_values(context()) == {}
    assert rules.reads == []


def test_the_use_case_of_the_routes_asks_for_the_permission() -> None:
    ctx = context()
    with recording_evaluations() as record:
        values: Any = service(Rules(), BOARD).values(ctx)
    assert values == {BOARD.key: False}
    assert "flags:read" in record


def test_a_rule_is_not_set_for_an_organization_and_a_user_at_once() -> None:
    """The command line refuses both by itself; a caller of the service must not get one of them silently dropped."""
    with pytest.raises(InvalidRequestError, match="not both"):
        service(Rules(), BOARD).set_rule(BOARD.key, on=True, organization="org_acme", user=str(ALICE))
