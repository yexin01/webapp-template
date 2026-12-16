"""``list_projects``, the reference module's agent tool (DEC-016): the read of the list routes, through the
same use case, for the caller alone or in an organization the user consented to and belongs to.

Evidence: mocked (access tokens and membership directory), local (PostgreSQL).
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import Any

import pytest

from app.kernel.infrastructure.observability import JsonFormatter
from app.kernel.tenancy import Role
from app.modules.identity.domain import ExternalMembership
from app.modules.projects.routes import ListProjectsArguments, ProjectPage
from tests.conftest import Harness
from tests.mcp_client import (
    ORGS_SCOPE,
    AgentTokenTable,
    call,
    call_tool,
    challenged_scopes,
    result_of,
    structured,
    tool_error,
)

pytestmark = pytest.mark.db

ALICE, BOB = "user_alice", "user_bob"
ACME, GLOBEX = "org_acme", "org_globex"
NOT_FOUND = "NOT_FOUND: The requested resource was not found."


@pytest.fixture
def agents() -> AgentTokenTable:
    return AgentTokenTable()


@pytest.fixture
def h(make_harness: Callable[..., Harness], agents: AgentTokenTable) -> Harness:
    return make_harness({"mcp_enabled": True}, agent_verifier=agents)


def create(h: Harness, user: str, name: str, org: str | None = None) -> dict[str, Any]:
    path = f"/api/v1/orgs/{org}/projects" if org else "/api/v1/projects"
    response = h.client.post(path, json={"name": name}, headers=h.login(user))
    assert response.status_code == 201, response.text
    project: dict[str, Any] = response.json()
    return project


def listed(h: Harness, user: str, org: str | None = None, **query: Any) -> dict[str, Any]:
    """The list route's answer, for the same caller."""
    path = f"/api/v1/orgs/{org}/projects" if org else "/api/v1/projects"
    response = h.client.get(path, params=query, headers=h.login(user))
    assert response.status_code == 200, response.text
    page: dict[str, Any] = response.json()
    return page


def test_for_the_user_alone_it_answers_what_the_list_route_answers(h: Harness, agents: AgentTokenTable) -> None:
    for name in ("first", "second"):
        create(h, ALICE, name)
    create(h, BOB, "bob's")
    alice = structured(call_tool(h.client, agents.issue(ALICE), "list_projects"))
    assert [item["name"] for item in alice["items"]] == ["second", "first"]
    assert alice == listed(h, ALICE)
    bob = structured(call_tool(h.client, agents.issue(BOB), "list_projects"))
    assert [item["name"] for item in bob["items"]] == ["bob's"]  # never Alice's
    assert bob == listed(h, BOB)


def test_in_an_organization_it_answers_what_the_organizations_list_route_answers(
    h: Harness, agents: AgentTokenTable
) -> None:
    h.directory.set(ALICE, [ExternalMembership(ACME, Role.MEMBER)])
    create(h, ALICE, "shared", org=ACME)
    create(h, ALICE, "mine")
    token = agents.issue(ALICE, scopes=("project:read", ORGS_SCOPE), orgs=(ACME,))
    page = structured(call_tool(h.client, token, "list_projects", {"org_id": ACME}))
    assert [item["name"] for item in page["items"]] == ["shared"]
    assert page["can"] == {"create": True, "delete": False}  # a member's, as the route says
    assert page == listed(h, ALICE, org=ACME)


@pytest.mark.parametrize(
    ("member_of", "granted"),
    [
        pytest.param([GLOBEX], (ACME,), id="consented but not a member"),
        pytest.param([ACME], (GLOBEX,), id="a member but not consented"),
        pytest.param([], (ACME,), id="consented, and no organization at all"),
    ],
)
def test_an_organization_outside_the_consent_or_the_memberships_is_not_found(
    h: Harness, agents: AgentTokenTable, member_of: list[str], granted: tuple[str, ...]
) -> None:
    h.directory.set(ALICE, [ExternalMembership(org, Role.ADMIN) for org in member_of])
    token = agents.issue(ALICE, scopes=("project:read", ORGS_SCOPE), orgs=granted)
    assert tool_error(call_tool(h.client, token, "list_projects", {"org_id": ACME})) == NOT_FOUND


def test_a_member_removed_since_is_not_found_once_the_mirror_is_refreshed(h: Harness, agents: AgentTokenTable) -> None:
    """The membership mirror is re-read past its staleness bound (TEN-07, DEC-009), for agents as for sessions."""
    h.directory.set(ALICE, [ExternalMembership(ACME, Role.ADMIN)])
    create(h, ALICE, "shared", org=ACME)
    token = agents.issue(ALICE, scopes=("project:read", ORGS_SCOPE), orgs=(ACME,))
    assert len(structured(call_tool(h.client, token, "list_projects", {"org_id": ACME}))["items"]) == 1
    h.directory.set(ALICE, [])
    h.clock.advance(seconds=h.container.settings.membership_max_staleness_seconds + 1)
    assert tool_error(call_tool(h.client, token, "list_projects", {"org_id": ACME})) == NOT_FOUND


def test_it_pages_as_the_list_route_does(h: Harness, agents: AgentTokenTable) -> None:
    for name in ("one", "two", "three"):
        create(h, ALICE, name)
    token = agents.issue(ALICE)
    first = structured(call_tool(h.client, token, "list_projects", {"limit": 2}))
    assert [item["name"] for item in first["items"]] == ["three", "two"]
    assert first == listed(h, ALICE, limit=2)
    second = structured(call_tool(h.client, token, "list_projects", {"limit": 2, "cursor": first["next_cursor"]}))
    assert [item["name"] for item in second["items"]] == ["one"]
    assert second["next_cursor"] is None
    assert second == listed(h, ALICE, limit=2, cursor=first["next_cursor"])


def test_a_cursor_it_did_not_issue_is_the_list_routes_invalid_request(h: Harness, agents: AgentTokenTable) -> None:
    text = tool_error(call_tool(h.client, agents.issue(ALICE), "list_projects", {"cursor": "not-a-cursor"}))
    assert text.startswith("INVALID_REQUEST: ")
    assert h.client.get("/api/v1/projects?cursor=not-a-cursor", headers=h.login(ALICE)).status_code == 400


@pytest.mark.parametrize(
    ("arguments", "fields"),
    [
        ({"limit": 0}, "limit: greater_than_equal"),
        ({"limit": 101}, "limit: less_than_equal"),
        ({"cursor": "c" * 201}, "cursor: string_too_long"),
        ({"org_id": ""}, "org_id: string_too_short"),
        ({"org_id": "o" * 81}, "org_id: string_too_long"),
        ({"colour": "red"}, "colour: extra_forbidden"),
    ],
)
def test_its_arguments_have_the_list_routes_bounds(
    h: Harness, agents: AgentTokenTable, arguments: dict[str, Any], fields: str
) -> None:
    token = agents.issue(ALICE, scopes=("project:read", ORGS_SCOPE), orgs=(ACME,))
    assert tool_error(call_tool(h.client, token, "list_projects", arguments)) == (
        f"Invalid arguments (see the tool's inputSchema): {fields}."
    )


@pytest.mark.parametrize("limit", [1, 100])
def test_it_takes_the_smallest_and_the_largest_page_the_list_route_takes(
    h: Harness, agents: AgentTokenTable, limit: int
) -> None:
    for name in ("one", "two"):
        create(h, ALICE, name)
    page = structured(call_tool(h.client, agents.issue(ALICE), "list_projects", {"limit": limit}))
    assert len(page["items"]) == min(limit, 2)
    assert page == listed(h, ALICE, limit=limit)


def test_the_longest_organization_id_and_cursor_the_routes_take_are_read_not_refused(
    h: Harness, agents: AgentTokenTable
) -> None:
    """At the bounds, the tool answers as the routes do: no such membership, and a cursor it did not issue."""
    longest_org, longest_cursor = "org_" + "a" * 76, "c" * 200
    token = agents.issue(ALICE, scopes=("project:read", ORGS_SCOPE), orgs=(longest_org,))
    assert tool_error(call_tool(h.client, token, "list_projects", {"org_id": longest_org})) == NOT_FOUND
    assert h.client.get(f"/api/v1/orgs/{longest_org}/projects", headers=h.login(ALICE)).status_code == 404
    refused = tool_error(call_tool(h.client, token, "list_projects", {"cursor": longest_cursor}))
    assert refused.startswith("INVALID_REQUEST: ")
    assert (
        h.client.get("/api/v1/projects", params={"cursor": longest_cursor}, headers=h.login(ALICE)).status_code == 400
    )


def test_it_needs_project_read_and_in_an_organization_the_organizations_scope(
    h: Harness, agents: AgentTokenTable
) -> None:
    h.directory.set(ALICE, [ExternalMembership(ACME, Role.ADMIN)])
    without = agents.issue(ALICE, scopes=(), orgs=(ACME,))
    assert challenged_scopes(call_tool(h.client, without, "list_projects")) == "project:read"
    projects_only = agents.issue(ALICE, scopes=("project:read",), orgs=(ACME,))
    assert challenged_scopes(call_tool(h.client, projects_only, "list_projects", {"org_id": ACME})) == (
        f"project:read {ORGS_SCOPE}"
    )
    assert structured(call_tool(h.client, projects_only, "list_projects"))["items"] == []


def test_it_is_described_with_the_schemas_it_validates_and_answers_with(h: Harness, agents: AgentTokenTable) -> None:
    tools = result_of(call(h.client, agents.issue(ALICE, scopes=()), "tools/list"))["tools"]
    [described] = [tool for tool in tools if tool["name"] == "list_projects"]
    assert described["inputSchema"] == ListProjectsArguments.model_json_schema()
    assert described["outputSchema"] == ProjectPage.model_json_schema(mode="serialization")
    assert described["annotations"] == {
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    }


def test_a_project_name_reaches_the_agent_without_its_invisible_characters_and_no_log_line(
    h: Harness, agents: AgentTokenTable, caplog: pytest.LogCaptureFixture
) -> None:
    """A name a user or another member wrote goes straight into a model's context (T-25): the result loses the
    invisible characters a name may still hold, keeps an emoji's zero-width joiner, and no log line holds it."""
    # Characters names accept (ADR-0005 §10) and results remove: a deprecated format character (U+206A), an
    # interlinear annotation terminator (U+FFFB), and tag characters, which render as nothing.
    hidden = "Plan\u206aA\ufffb\U000e0041\U000e0042"
    emoji = "Coder \U0001f469\u200d\U0001f4bb"
    canary = "project-name-canary-41c7"
    for name in (hidden, emoji, canary):
        create(h, ALICE, name)
    assert [item["name"] for item in listed(h, ALICE)["items"]] == [canary, emoji, hidden]  # stored as written
    caplog.set_level(logging.DEBUG)
    response = call_tool(h.client, agents.issue(ALICE), "list_projects")
    assert [item["name"] for item in structured(response)["items"]] == [canary, emoji, "PlanA"]
    [block] = result_of(response)["content"]
    assert [item["name"] for item in json.loads(block["text"])["items"]] == [canary, emoji, "PlanA"]
    lines = "\n".join(JsonFormatter().format(record) for record in caplog.records)
    assert "mcp_request" in lines
    assert canary not in lines
