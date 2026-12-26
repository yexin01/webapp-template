"""Deny-by-default authorization policy (TEN-02, ADM-01)."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest

from app.kernel.authorization import (
    Access,
    Evaluation,
    EvaluationRecord,
    Permission,
    authorize,
    is_allowed,
    note_context,
    note_operator_grant,
    recording_evaluations,
)
from app.kernel.errors import ForbiddenError, NotFoundError
from app.kernel.tenancy import ContextKind, Role, TenantContext
from app.modules.audit.domain import AUDIT_EXPORT, AUDIT_READ  # pack:audit
from app.modules.billing.domain import BILLING_MANAGE, PRO_FEATURE_USE  # pack:stripe
from app.modules.first_steps.domain import FIRST_STEPS_USE  # pack:first-steps
from app.modules.identity.domain import is_valid_external_org_id, role_from_external
from app.modules.llm.domain import LLM_CHECK  # pack:llm
from app.modules.nlp.domain import NLP_RUN  # pack:nlp
from app.modules.ocr.domain import OCR_RUN  # pack:ocr
from app.modules.outgoing_webhooks.domain import WEBHOOK_MANAGE  # pack:outgoing-webhooks
from app.modules.projects.domain import PROJECT_CREATE, PROJECT_DELETE, PROJECT_READ
from app.modules.rerank.domain import RERANK_RUN  # pack:rerank
from app.modules.scholar.domain import SCHOLAR_RUN  # pack:scholar
from app.modules.scrape.domain import SCRAPE_RUN  # pack:scrape
from app.modules.websearch.domain import WEB_SEARCH_RUN  # pack:websearch

USER = uuid.uuid4()
ORG = uuid.uuid4()
ALL = (
    PROJECT_READ,
    PROJECT_CREATE,
    PROJECT_DELETE,
    BILLING_MANAGE,  # pack:stripe
    PRO_FEATURE_USE,  # pack:stripe
    LLM_CHECK,  # pack:llm
    WEB_SEARCH_RUN,  # pack:websearch
    SCRAPE_RUN,  # pack:scrape
    SCHOLAR_RUN,  # pack:scholar
    WEBHOOK_MANAGE,  # pack:outgoing-webhooks
    RERANK_RUN,  # pack:rerank
    OCR_RUN,  # pack:ocr
    NLP_RUN,  # pack:nlp
    FIRST_STEPS_USE,  # pack:first-steps
    AUDIT_READ,  # pack:audit
    AUDIT_EXPORT,  # pack:audit
)


def personal() -> TenantContext:
    return TenantContext(USER, "user_a", ContextKind.PERSONAL)


def org(role: Role, external_org_id: str = "org_x") -> TenantContext:
    return TenantContext(USER, "user_a", ContextKind.ORGANIZATION, ORG, external_org_id, role)


def resolved(ctx: TenantContext) -> TenantContext:
    """``ctx`` as the context resolver hands it to a route: noted for the request (TEN-02)."""
    note_context(ctx)
    return ctx


def test_personal_context_allows_own_actions() -> None:
    for permission in ALL:
        assert is_allowed(personal(), permission)


def test_permissions_are_denied_unless_granted() -> None:
    """A new permission grants nothing until a context or role is listed explicitly."""
    bare = Permission("thing:do", personal=False)
    assert not is_allowed(personal(), bare)
    assert not is_allowed(org(Role.ADMIN), bare)
    assert not is_allowed(org(Role.MEMBER), bare)


def test_permission_names_are_validated() -> None:
    with pytest.raises(ValueError, match="resource:verb"):
        Permission("Delete Everything", personal=True)


def test_a_member_reads_and_creates_but_cannot_delete() -> None:
    ctx = org(Role.MEMBER)
    assert is_allowed(ctx, PROJECT_READ)
    assert is_allowed(ctx, PROJECT_CREATE)
    assert not is_allowed(ctx, PROJECT_DELETE)
    assert not is_allowed(ctx, BILLING_MANAGE)  # pack:stripe


def test_an_admin_can_delete_in_the_organization() -> None:
    ctx = org(Role.ADMIN)
    assert is_allowed(ctx, PROJECT_DELETE)
    assert not is_allowed(ctx, BILLING_MANAGE)  # pack:stripe


def test_authorize_raises_forbidden() -> None:
    with pytest.raises(ForbiddenError):
        authorize(org(Role.MEMBER), PROJECT_DELETE)


def test_context_invariants() -> None:
    with pytest.raises(ValueError, match="personal"):
        TenantContext(USER, "user_a", ContextKind.PERSONAL, ORG, "org_x", Role.ADMIN)
    with pytest.raises(ValueError, match="organization"):
        TenantContext(USER, "user_a", ContextKind.ORGANIZATION)


@pytest.mark.parametrize(
    ("raw", "role"),
    [("org:admin", Role.ADMIN), ("org:member", Role.MEMBER), ("org:owner", Role.MEMBER), ("", Role.MEMBER)],
)
def test_unknown_roles_map_to_least_privilege(raw: str, role: Role) -> None:
    assert role_from_external(raw) is role


@pytest.mark.parametrize("value", ["org_abc123", "org_A1"])
def test_valid_org_ids(value: str) -> None:
    assert is_valid_external_org_id(value)


@pytest.mark.parametrize("value", ["", "org_", "org_../x", "user_abc", "org_" + "a" * 65, "org_abc'--"])
def test_invalid_org_ids(value: str) -> None:
    assert not is_valid_external_org_id(value)


# -- A route's declared permission must be evaluated (TEN-02) ------------------------------


def declared_app(handler: Any, requirement: Any, path: str = "/probe") -> Any:
    from fastapi import APIRouter
    from fastapi.testclient import TestClient

    from app.kernel.http.app import build_fastapi
    from app.kernel.http.auth import requires
    from tests.conftest import make_settings

    router = APIRouter()
    router.get(path, dependencies=[requires(requirement)])(handler)
    app = build_fastapi(settings=make_settings(), title="t", routers=[router], worker_threads=4)
    return TestClient(app, raise_server_exceptions=False)


def test_a_route_that_evaluates_its_declared_permission_is_served() -> None:
    def handler() -> dict[str, str]:
        authorize(resolved(personal()), PROJECT_READ)
        return {"data": "ok"}

    assert declared_app(handler, PROJECT_READ).get("/api/v1/probe").status_code == 200


def test_a_route_that_never_evaluates_its_declared_permission_fails_closed() -> None:
    """A forgotten ``authorize`` would serve every member; the route answers 500 instead."""

    def handler() -> dict[str, str]:
        return {"data": "served to every member"}

    response = declared_app(handler, PROJECT_DELETE).get("/api/v1/probe")
    assert response.status_code == 500
    assert response.json()["code"] == "INTERNAL_ERROR"
    assert "served" not in response.text


def test_a_route_that_evaluates_another_permission_fails_closed() -> None:
    def handler() -> dict[str, str]:
        authorize(personal(), PROJECT_READ)
        return {}

    assert declared_app(handler, PROJECT_DELETE).get("/api/v1/probe").status_code == 500


def test_a_refusal_is_not_turned_into_a_500() -> None:
    def handler() -> dict[str, str]:
        raise ForbiddenError()

    assert declared_app(handler, PROJECT_DELETE).get("/api/v1/probe").status_code == 403


def test_a_route_with_an_access_kind_evaluates_nothing() -> None:
    def handler() -> dict[str, str]:
        return {}

    assert declared_app(handler, Access.OWN_ACCOUNT).get("/api/v1/probe").status_code == 200


def test_evaluations_are_recorded_only_inside_a_route() -> None:
    assert is_allowed(personal(), PROJECT_READ)  # outside any recording: nothing to keep
    with recording_evaluations() as seen:
        is_allowed(personal(), PROJECT_READ)
        authorize(org(Role.ADMIN), PROJECT_DELETE)
    assert seen == {"project:read", "project:delete"}


# -- ... and met in the context the path names (TEN-02) -------------------------------------

ORG_PATH = "/probe/orgs/{org_id}"
BARE = Permission("thing:do", personal=False)  # granted nowhere


def served(handler: Any, requirement: Any, *, org: bool = False) -> Any:
    """The response of a route that declares ``requirement``, on a path that names the organization ``org_x`` or none."""
    path, url = (ORG_PATH, "/api/v1/probe/orgs/org_x") if org else ("/probe", "/api/v1/probe")
    return declared_app(handler, requirement, path).get(url)


def record_of(*acts: Callable[[], object]) -> EvaluationRecord:
    with recording_evaluations() as record:
        for act in acts:
            act()
    return record


@pytest.mark.parametrize(
    ("ctx", "permission", "org_path"),
    [
        pytest.param(personal(), BARE, False, id="refused in the personal context"),
        pytest.param(org(Role.MEMBER), PROJECT_DELETE, True, id="refused in the organization of the path"),
    ],
)
def test_a_permission_that_was_only_refused_fails_closed(
    ctx: TenantContext, permission: Permission, org_path: bool
) -> None:
    """A route that asks, is told no, and goes on anyway would serve a caller who was refused."""

    def handler() -> dict[str, str]:
        is_allowed(ctx, permission)  # the answer is not acted on
        return {"data": "served"}

    response = served(handler, permission, org=org_path)
    assert response.status_code == 500
    assert response.json()["code"] == "INTERNAL_ERROR"
    assert "served" not in response.text


@pytest.mark.parametrize(
    ("ctx", "org_path", "status"),
    [
        pytest.param(personal(), False, 200, id="granted in the personal context, on a path naming no organization"),
        pytest.param(org(Role.ADMIN), True, 200, id="granted in the organization the path names"),
        pytest.param(personal(), True, 500, id="granted in the personal context, on an organization's path"),
        pytest.param(org(Role.ADMIN, "org_y"), True, 500, id="granted in another organization"),
        pytest.param(org(Role.ADMIN), False, 500, id="granted in an organization, on a path naming none"),
    ],
)
def test_a_permission_must_be_granted_in_the_context_the_path_names(
    ctx: TenantContext, org_path: bool, status: int
) -> None:
    def handler() -> dict[str, str]:
        authorize(resolved(ctx), PROJECT_DELETE)  # every context above is granted it
        return {"data": "served"}

    response = served(handler, PROJECT_DELETE, org=org_path)
    assert response.status_code == status
    assert ("served" in response.text) == (status == 200)  # a 500 never carries what the route returned


def test_one_grant_in_the_fitting_context_is_enough() -> None:
    """The use cases ask about more than they enforce (a page's capabilities): only the declared permission, in
    the context of the path, decides."""

    def handler() -> dict[str, str]:
        is_allowed(org(Role.MEMBER), PROJECT_DELETE)  # refused
        is_allowed(personal(), PROJECT_DELETE)  # granted, in the wrong context
        is_allowed(org(Role.ADMIN, "org_y"), PROJECT_DELETE)  # granted, in the wrong organization
        is_allowed(org(Role.MEMBER), Permission("thing:do", personal=False))  # another permission, refused
        is_allowed(org(Role.MEMBER), BILLING_MANAGE)  # pack:stripe
        authorize(resolved(org(Role.ADMIN)), PROJECT_DELETE)  # granted where the path names
        return {}

    assert served(handler, PROJECT_DELETE, org=True).status_code == 200


@pytest.mark.parametrize(
    ("ctx", "org_path"),
    [
        pytest.param(personal(), False, id="the personal context"),
        pytest.param(org(Role.ADMIN), True, id="the organization the path names"),
    ],
)
def test_a_permission_granted_in_a_context_the_request_never_resolved_fails_closed(
    ctx: TenantContext, org_path: bool
) -> None:
    """A context built by hand fits the path and is granted, but no membership check stands behind it: it carries
    whatever organization and role it was given."""

    def handler() -> dict[str, str]:
        authorize(ctx, PROJECT_DELETE)
        return {"data": "served"}

    response = served(handler, PROJECT_DELETE, org=org_path)
    assert response.status_code == 500
    assert "served" not in response.text


def test_another_organization_resolved_does_not_stand_for_the_path() -> None:
    def handler() -> dict[str, str]:
        resolved(org(Role.ADMIN, "org_y"))
        authorize(org(Role.ADMIN), PROJECT_DELETE)  # the organization of the path, never resolved
        return {}

    assert served(handler, PROJECT_DELETE, org=True).status_code == 500


def handler_granted_in_another_resolved_organization() -> dict[str, str]:
    """Resolves the organization of the path and another one (a move between organizations, say), and is granted
    only in the other one."""
    resolved(org(Role.MEMBER))  # the path's organization, where the caller may not delete
    authorize(resolved(org(Role.ADMIN, "org_y")), PROJECT_DELETE)
    return {"data": "served"}


def handler_granted_in_the_personal_context_after_a_refusal() -> dict[str, str]:
    """Refused in the organization of the path, then granted in the personal context, which it also resolved."""
    is_allowed(resolved(org(Role.MEMBER)), PROJECT_DELETE)  # refused: a member may not delete
    authorize(resolved(personal()), PROJECT_DELETE)
    return {"data": "served"}


@pytest.mark.parametrize(
    "handler",
    [handler_granted_in_another_resolved_organization, handler_granted_in_the_personal_context_after_a_refusal],
)
def test_a_grant_that_does_not_fit_the_path_fails_closed_although_the_path_context_was_resolved(handler: Any) -> None:
    """The context of the path was resolved, so only the grant's own context (its kind and organization) tells
    these from a route that was granted where its path names."""
    response = served(handler, PROJECT_DELETE, org=True)
    assert response.status_code == 500
    assert "served" not in response.text


def test_a_grant_in_the_resolved_context_with_the_locked_role_is_enough() -> None:
    """A use case may ask again with the role it locked in its transaction (the project delete does): the
    organization is the one resolved, only the role is fresher, so the declaration is met."""

    def handler() -> dict[str, str]:
        ctx = resolved(org(Role.MEMBER))
        authorize(replace(ctx, role=Role.ADMIN), PROJECT_DELETE)
        return {}

    assert served(handler, PROJECT_DELETE, org=True).status_code == 200


@pytest.mark.parametrize(("opened_first", "status"), [(True, 200), (False, 500)])
def test_a_context_resolved_before_the_declaration_counts_once_the_record_is_open(
    opened_first: bool, status: int
) -> None:
    """The sign-in opens the request's record (``recording_request``), so a context resolved by a dependency that
    runs before the route's declaration is recorded. Without it, the resolution happens before any record exists."""
    from fastapi import APIRouter, Depends
    from fastapi.testclient import TestClient

    from app.kernel.http.app import build_fastapi
    from app.kernel.http.auth import recording_request, requires
    from tests.conftest import make_settings

    def resolve() -> None:  # a sync dependency, as the context resolvers are: it runs in a copy of the context
        note_context(org(Role.MEMBER))

    def handler() -> dict[str, str]:
        return {}

    opened = [Depends(recording_request)] if opened_first else []
    router = APIRouter(dependencies=[*opened, Depends(resolve)])
    router.get(ORG_PATH, dependencies=[requires(Access.ANY_MEMBER)])(handler)
    app = build_fastapi(settings=make_settings(), title="t", routers=[router], worker_threads=4)
    with TestClient(app, raise_server_exceptions=False) as client:
        assert client.get("/api/v1/probe/orgs/org_x").status_code == status


def test_a_recording_opened_inside_another_adds_to_it() -> None:
    with recording_evaluations() as outer:
        with recording_evaluations() as inner:
            authorize(personal(), PROJECT_READ)
        assert inner is outer
        authorize(personal(), PROJECT_CREATE)  # the inner block left the record open
    assert outer == {"project:read", "project:create"}
    assert record_of() is not outer  # once closed, the next recording is a new one


@pytest.mark.parametrize(
    ("resolved", "status"),
    [
        pytest.param([], 500, id="no context resolved: the route only authenticates"),
        pytest.param([personal()], 500, id="only the personal context resolved"),
        pytest.param([org(Role.MEMBER, "org_y")], 500, id="another organization resolved"),
        pytest.param([org(Role.MEMBER)], 200, id="the organization of the path resolved"),
        pytest.param(
            [personal(), org(Role.MEMBER, "org_y"), org(Role.ADMIN)],
            200,
            id="the organization of the path among others",
        ),
    ],
)
def test_any_member_needs_the_organization_of_the_path_resolved(resolved: list[TenantContext], status: int) -> None:
    def handler() -> dict[str, str]:
        for ctx in resolved:
            note_context(ctx)
        return {"data": "served"}

    response = served(handler, Access.ANY_MEMBER, org=True)
    assert response.status_code == status
    assert ("served" in response.text) == (status == 200)


def test_any_member_on_a_path_naming_no_organization_fails_closed() -> None:
    def handler() -> dict[str, str]:
        note_context(org(Role.MEMBER))
        return {}

    assert served(handler, Access.ANY_MEMBER).status_code == 500


@pytest.mark.parametrize(
    ("answer", "status"),
    [
        pytest.param(None, 500, id="the policy was never asked"),
        pytest.param(False, 500, id="the policy refused"),
        pytest.param(True, 200, id="the policy granted"),
    ],
)
def test_operator_needs_a_grant_of_the_operator_policy(answer: bool | None, status: int) -> None:
    def handler() -> dict[str, str]:
        if answer is not None:
            assert note_operator_grant(answer) is answer
        return {"data": "served"}

    response = served(handler, Access.OPERATOR)
    assert response.status_code == status
    assert ("served" in response.text) == (status == 200)


@pytest.mark.parametrize(
    ("requirement", "org_path"), [(Access.ANY_MEMBER, True), (Access.OPERATOR, False), (PROJECT_DELETE, True)]
)
def test_a_refusal_is_not_turned_into_a_500_whatever_the_declaration(requirement: Any, org_path: bool) -> None:
    """A non-member, a caller who is no operator, and a denied one are refused as before: the check is for requests
    that complete."""

    def handler() -> dict[str, str]:
        raise NotFoundError()

    assert served(handler, requirement, org=org_path).status_code == 404


@pytest.mark.parametrize(
    ("ctx", "org_path", "why"),
    [
        pytest.param(None, False, "nothing evaluated it", id="never evaluated"),
        pytest.param(org(Role.MEMBER), True, "was a refusal", id="evaluated, never granted"),
        pytest.param(personal(), True, "does not fit", id="granted in a context that does not fit the path"),
        pytest.param(org(Role.ADMIN), True, "never resolved", id="granted in a context the request never resolved"),
    ],
)
def test_the_failure_says_which_way_the_declaration_was_missed(
    caplog: pytest.LogCaptureFixture, ctx: TenantContext | None, org_path: bool, why: str
) -> None:
    def handler() -> dict[str, str]:
        if ctx is not None:
            is_allowed(ctx, PROJECT_DELETE)
        return {}

    with caplog.at_level(logging.ERROR, logger="app.errors"):
        assert served(handler, PROJECT_DELETE, org=org_path).status_code == 500
    [logged] = [r for r in caplog.records if r.name == "app.errors"]
    assert logged.exc_info is not None
    assert why in str(logged.exc_info[1])


def test_an_unmet_declaration_has_a_message_of_its_own() -> None:
    never = record_of().unmet(PROJECT_DELETE, "org_x")
    refused = record_of(lambda: is_allowed(org(Role.MEMBER), PROJECT_DELETE)).unmet(PROJECT_DELETE, "org_x")
    misplaced = record_of(lambda: is_allowed(personal(), PROJECT_DELETE)).unmet(PROJECT_DELETE, "org_x")
    unresolved = record_of(lambda: note_context(personal())).unmet(Access.ANY_MEMBER, "org_x")
    ungranted = record_of(lambda: note_operator_grant(False)).unmet(Access.OPERATOR, None)
    built = record_of(lambda: authorize(org(Role.ADMIN), PROJECT_DELETE)).unmet(PROJECT_DELETE, "org_x")

    assert never == "A route declares project:delete but nothing evaluated it. Call authorize()."
    messages = {never, refused, misplaced, unresolved, ungranted, built}
    assert None not in messages
    assert len(messages) == 6
    assert "AuthDeps.organization" in str(built)
    assert "AuthDeps.personal" in str(
        record_of(lambda: authorize(personal(), PROJECT_DELETE)).unmet(PROJECT_DELETE, None)
    )
    assert "the personal context" in str(
        record_of(lambda: is_allowed(org(Role.ADMIN), PROJECT_DELETE)).unmet(PROJECT_DELETE, None)
    )
    assert "organization context of its path" in str(misplaced)


def test_a_declaration_that_was_met_has_nothing_unmet() -> None:
    assert record_of(lambda: authorize(resolved(personal()), PROJECT_DELETE)).unmet(PROJECT_DELETE, None) is None
    assert (
        record_of(lambda: authorize(resolved(org(Role.ADMIN)), PROJECT_DELETE)).unmet(PROJECT_DELETE, "org_x") is None
    )
    assert record_of(lambda: note_context(org(Role.MEMBER))).unmet(Access.ANY_MEMBER, "org_x") is None
    assert record_of(lambda: note_operator_grant(True)).unmet(Access.OPERATOR, None) is None
    assert record_of().unmet(Access.OWN_ACCOUNT, None) is None  # nothing is asked of a sign-in alone
    assert record_of().unmet(Access.OWN_ACCOUNT, "org_x") is None


def test_the_record_keeps_each_evaluation_each_context_and_the_operator_grant() -> None:
    with recording_evaluations() as record:
        is_allowed(personal(), PROJECT_READ)
        is_allowed(org(Role.MEMBER), PROJECT_DELETE)
        note_context(personal())
        note_context(org(Role.MEMBER, "org_y"))
        assert note_operator_grant(False) is False
        assert not record.operator_granted
        assert note_operator_grant(True) is True
    assert record == {"project:read", "project:delete"}
    assert record.evaluations == [
        Evaluation("project:read", ContextKind.PERSONAL, None, True),
        Evaluation("project:delete", ContextKind.ORGANIZATION, "org_x", False),
    ]
    assert record.contexts == [(ContextKind.PERSONAL, None), (ContextKind.ORGANIZATION, "org_y")]
    assert record.operator_granted


def test_a_grant_can_be_noted_without_an_answer() -> None:
    with recording_evaluations() as record:
        note_operator_grant()
    assert record.operator_granted


def test_a_route_that_asks_once_per_item_adds_one_entry_not_one_per_call() -> None:
    with recording_evaluations() as record:
        for _ in range(100):
            is_allowed(org(Role.MEMBER), PROJECT_DELETE)
            note_context(org(Role.MEMBER))
        is_allowed(org(Role.ADMIN), PROJECT_DELETE)  # another answer is another entry
    assert record.evaluations == [
        Evaluation("project:delete", ContextKind.ORGANIZATION, "org_x", False),
        Evaluation("project:delete", ContextKind.ORGANIZATION, "org_x", True),
    ]
    assert record.contexts == [(ContextKind.ORGANIZATION, "org_x")]


def test_notes_are_kept_only_inside_a_recording() -> None:
    note_context(org(Role.ADMIN))  # outside any recording: nothing to keep, and nothing breaks
    assert note_operator_grant(True) is True
    assert note_operator_grant(False) is False
    record = record_of()
    assert record == set()
    assert record.evaluations == []
    assert record.contexts == []
    assert not record.operator_granted
