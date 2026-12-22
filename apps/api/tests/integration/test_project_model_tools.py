"""The projects the assistant may read are the caller's own, as the route lists them (design R6, TEN-03)."""

from __future__ import annotations

import pytest

from app.kernel.model_tools import ModelTool
from app.kernel.tenancy import Role
from app.modules.identity.domain import ExternalMembership
from app.modules.projects.tools import ListProjects
from tests.conftest import Harness
from tests.model_tool_rules import assert_never_repeats_arguments, assert_result_is_kept_whole

pytestmark = pytest.mark.db

ACME = "org_acme"


def the_tool(harness: Harness) -> ModelTool:
    [tool] = [tool for tool in harness.container.model_tools() if tool.name == "list_projects"]
    return tool


def create(harness: Harness, user: str, name: str, org: str | None = None) -> None:
    path = "/api/v1/projects" if org is None else f"/api/v1/orgs/{org}/projects"
    assert harness.client.post(path, json={"name": name}, headers=harness.login(user)).status_code == 201


def test_list_projects_reads_the_callers_projects_newest_first(harness: Harness) -> None:
    for name in ("first", "second", "third"):
        create(harness, "user_alice", name)
    create(harness, "user_bob", "not alice's")
    tool, alice = the_tool(harness), harness.context("user_alice")

    listed = tool.run(alice, ListProjects(limit=2)).model_dump()
    assert [project["name"] for project in listed["projects"]] == ["third", "second"]
    assert listed["has_more"] is True

    everything = tool.run(alice, ListProjects()).model_dump()
    assert [project["name"] for project in everything["projects"]] == ["third", "second", "first"]
    assert everything["has_more"] is False


def test_in_an_organization_it_reads_that_organizations_projects(harness: Harness) -> None:
    harness.directory.set("user_alice", [ExternalMembership(ACME, Role.ADMIN)])
    create(harness, "user_alice", "mine")
    create(harness, "user_alice", "ours", ACME)

    listed = the_tool(harness).run(harness.context("user_alice", ACME), ListProjects()).model_dump()
    assert [project["name"] for project in listed["projects"]] == ["ours"]


def test_a_name_another_member_may_have_written_is_declared_untrusted(harness: Harness) -> None:
    assert the_tool(harness).untrusted


def test_what_it_returns_repeats_no_argument(harness: Harness) -> None:
    """AST-05: what a result contains may be opened, so an argument never comes back."""
    create(harness, "user_alice", "first")
    assert_never_repeats_arguments(the_tool(harness), harness.context("user_alice"), {"limit": 1})


def test_what_it_returns_is_never_more_than_the_assistant_keeps(harness: Harness) -> None:
    """AST-04: as many projects as one answer lists, under the longest names."""
    for number in range(50):
        create(harness, "user_alice", f"{number:02d}" + '"' * 118)

    assert_result_is_kept_whole(the_tool(harness), harness.context("user_alice"), {"limit": 50})
