"""What the browser gets (FLAG-05), one read for a request (FLAG-04) and the rules of deleted users and
organizations, over HTTP.

The projects module of these tests also declares a public and a private flag, as a module of an application would.
Rules are set with the service the operator's command uses (``test_feature_flags_command.py`` tests the command).
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import psycopg
import pytest
from fastapi import APIRouter, Depends

from app import bootstrap
from app.kernel.feature_flags import FeatureFlag
from app.kernel.http.app import API_PREFIX
from app.kernel.tenancy import ContextKind, Role, TenantContext
from app.modules.identity.adapters.clerk import ClerkWebhookVerifier
from app.modules.identity.ports import ExternalMembership
from app.modules.projects.domain import ProjectCreated
from tests.conftest import Harness, superuser_query
from tests.integration.test_platform import SVIX_SECRET, clerk_send

pytestmark = pytest.mark.db

BOARD = FeatureFlag("projects.new_board", "A public flag made for the tests.", public=True)
ENGINE = FeatureFlag("projects.new_engine", "A private flag made for the tests.")
EXAMPLE = "feature_flags.example"
PERSONAL = "/api/v1/feature-flags"


@pytest.fixture
def declaring(monkeypatch: pytest.MonkeyPatch) -> None:
    """The projects module declares BOARD and ENGINE, as its own contribution would."""
    build_projects = bootstrap.build_projects

    def with_flags(*args: Any) -> Any:
        module = build_projects(*args)
        module.contribution.feature_flags += [BOARD, ENGINE]
        return module

    monkeypatch.setattr(bootstrap, "build_projects", with_flags)


@pytest.fixture
def flags(declaring: None, make_harness: Any) -> Harness:
    h: Harness = make_harness(identity_webhook_verifier=ClerkWebhookVerifier(SVIX_SECRET))
    h.directory.set("user_a", [ExternalMembership("org_a", Role.MEMBER), ExternalMembership("org_b", Role.ADMIN)])
    h.directory.set("user_b", [ExternalMembership("org_b", Role.MEMBER)])
    return h


def user_id(h: Harness, user: str) -> str:
    response = h.client.get("/api/v1/me", headers=h.login(user))
    assert response.status_code == 200
    return str(response.json()["user_id"])


def set_rule(h: Harness, key: str, on: bool = True, **subject: Any) -> None:
    h.container.feature_flags.service.set_rule(key, on=on, **subject)


def get(h: Harness, user: str, org: str | None = None) -> dict[str, Any]:
    path = PERSONAL if org is None else f"/api/v1/orgs/{org}/feature-flags"
    response = h.client.get(path, headers=h.login(user))
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def test_the_answer_is_the_callers_value_of_each_public_flag_and_nothing_else(flags: Harness) -> None:
    alice, bob = user_id(flags, "user_a"), user_id(flags, "user_b")
    set_rule(flags, BOARD.key, user=alice)
    set_rule(flags, BOARD.key, on=False, user=bob)
    set_rule(flags, ENGINE.key)  # on for everyone, and private: never in an answer

    response = flags.client.get(PERSONAL, headers=flags.login("user_a"))
    assert response.status_code == 200
    assert response.json() == {"flags": {EXAMPLE: False, BOARD.key: True}}
    assert list(response.json()["flags"]) == sorted([EXAMPLE, BOARD.key])
    assert ENGINE.key not in response.text
    assert response.headers["cache-control"] == "no-store"  # a caller's own values are cached by no one
    assert get(flags, "user_b") == {"flags": {EXAMPLE: False, BOARD.key: False}}


def test_an_organizations_rule_acts_on_its_path_only(flags: Harness) -> None:
    get(flags, "user_a", "org_a")  # the first request in an organization mirrors it and the membership
    set_rule(flags, BOARD.key, organization="org_a")

    assert get(flags, "user_a", "org_a")["flags"][BOARD.key] is True
    assert get(flags, "user_a", "org_b")["flags"][BOARD.key] is False
    assert get(flags, "user_a")["flags"][BOARD.key] is False
    assert get(flags, "user_b", "org_b")["flags"][BOARD.key] is False


@pytest.mark.parametrize("path", [PERSONAL, "/api/v1/orgs/org_a/feature-flags"])
def test_without_a_session_there_is_no_answer(flags: Harness, path: str) -> None:
    response = flags.client.get(path)
    assert (response.status_code, response.json()["code"]) == (401, "UNAUTHENTICATED")


def test_an_organization_the_caller_is_no_member_of_is_not_found(flags: Harness) -> None:
    response = flags.client.get("/api/v1/orgs/org_a/feature-flags", headers=flags.login("user_b"))
    assert (response.status_code, response.json()["code"]) == (404, "NOT_FOUND")


def test_a_rule_that_changes_acts_on_the_next_request(flags: Harness) -> None:
    assert get(flags, "user_a")["flags"][EXAMPLE] is False
    set_rule(flags, EXAMPLE)
    assert get(flags, "user_a")["flags"][EXAMPLE] is True
    flags.container.feature_flags.service.clear_rule(EXAMPLE)
    assert get(flags, "user_a")["flags"][EXAMPLE] is False


@pytest.fixture
def rule_reads(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every statement any connection sends that names the rules' table."""
    sent: list[str] = []
    execute = psycopg.Connection.execute

    def recording(self: psycopg.Connection, query: Any, params: Any = None, **kwargs: Any) -> Any:
        if "app.feature_flag_rules" in str(query):
            sent.append(str(query))
        return execute(self, query, params, **kwargs)

    monkeypatch.setattr(psycopg.Connection, "execute", recording)
    return sent


def test_a_request_reads_the_rules_once_and_one_that_asks_for_none_reads_none(
    flags: Harness, rule_reads: list[str]
) -> None:
    assert get(flags, "user_a")["flags"].keys() == {EXAMPLE, BOARD.key}  # two flags asked
    assert len(rule_reads) == 1
    assert rule_reads[0].startswith("SELECT")

    rule_reads.clear()
    assert flags.client.get("/api/v1/me", headers=flags.login("user_a")).status_code == 200
    assert flags.client.get("/api/v1/projects", headers=flags.login("user_a")).status_code == 200
    assert rule_reads == []


def test_a_request_keeps_what_it_read_and_the_handler_of_its_event_reads_anew(flags: Harness) -> None:
    kernel, auth = flags.container.kernel, flags.container.identity.auth
    mine = user_id(flags, "user_a")  # a user who is stored, so that the command's kind of write can name them
    own = kernel.transactions(lambda conn: conn)
    asked: list[TenantContext] = []
    after: list[bool] = []
    kernel.handlers.subscribe(
        ProjectCreated, "test.flags", lambda event: after.append(kernel.flags.enabled(asked[0], BOARD))
    )
    router = APIRouter(dependencies=[Depends(auth.authenticate), Depends(kernel.request_transaction, scope="function")])

    @router.get("/changes-a-rule")
    def changes_a_rule(ctx: TenantContext = Depends(auth.personal)) -> list[bool]:  # noqa: B008 - a probe
        asked.append(ctx)
        before = kernel.flags.enabled(ctx, BOARD)
        set_rule(flags, BOARD.key, user=mine)  # committed at once, in a transaction of its own
        with own.as_tenant(ctx) as t:
            t.record(ProjectCreated(project_id=uuid4(), user_id=ctx.user_id, org_id=None, context=ContextKind.PERSONAL))
        return [before, kernel.flags.enabled(ctx, BOARD)]

    flags.client.app.include_router(router, prefix=API_PREFIX)  # type: ignore[attr-defined]

    response = flags.client.get(f"{API_PREFIX}/changes-a-rule", headers=flags.login("user_a"))

    assert (response.status_code, response.json()) == (200, [False, False])
    assert after == [True]


def rules_of(h: Harness) -> list[tuple[Any, ...]]:
    return superuser_query(
        h.database_url,
        "SELECT r.key, o.clerk_org_id, u.clerk_user_id FROM app.feature_flag_rules r "
        "LEFT JOIN app.organizations o ON o.id = r.org_id LEFT JOIN app.users u ON u.id = r.user_id ORDER BY 1, 2, 3",
    )


def test_a_user_or_organization_that_clerk_deletes_takes_their_rules(flags: Harness) -> None:
    set_rule(flags, BOARD.key, user=user_id(flags, "user_a"))
    set_rule(flags, BOARD.key, user=user_id(flags, "user_b"))
    get(flags, "user_a", "org_a")
    set_rule(flags, BOARD.key, organization="org_a")
    set_rule(flags, ENGINE.key)

    assert clerk_send(flags, "user.deleted", {"id": "user_b", "deleted": True}).json()["status"] == "processed"
    assert clerk_send(flags, "organization.deleted", {"id": "org_a", "deleted": True}).json()["status"] == "processed"

    assert rules_of(flags) == [(BOARD.key, None, "user_a"), (ENGINE.key, None, None)]
