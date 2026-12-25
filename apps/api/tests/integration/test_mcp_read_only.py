"""A tool call's database work is read-only (DEC-016; decided by the owner on 2026-12-12).

The MCP dispatcher runs each tool inside ``read_only_transactions``: every transaction the tool's use case opens, on
either pool, in its thread or one given its context, starts read-only (``transaction_read_only`` in the setup
statement, transaction-local), so a tool whose use case writes fails, closed, whatever it declares. What serving a call writes happens before the tool runs, each in
a transaction of its own (the endpoint has no request-scoped transaction, ADR-0005 §1): the per-user request counter,
and the identity mirror, which the context resolver writes when it provisions the user and re-reads their memberships.
The block itself is the kernel's, tested in tests/integration/test_read_only_transactions.py.

Evidence: local (PostgreSQL); the access tokens and the membership directory are mocked.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterator
from typing import Any
from uuid import UUID, uuid4

import pytest
from pydantic import Field

from app import bootstrap
from app.kernel.application.rate_limit import RateLimiter
from app.kernel.http.agent_resources import AgentPrompt, AgentResource, PromptText, ResourceContent, ResourceEntry
from app.kernel.http.agent_tools import AgentTool
from app.kernel.http.auth import AuthDeps
from app.kernel.http.schemas import StrictInput
from app.kernel.infrastructure.observability import JsonFormatter
from app.kernel.pagination import PageCursor
from app.kernel.tenancy import Role, TenantContext
from app.kernel.wiring import Kernel
from app.modules.identity.domain import ExternalMembership
from app.modules.projects.domain import PROJECT_CREATE, PROJECT_READ
from app.modules.projects.routes import ProjectPage, page
from app.modules.projects.service import ProjectService
from tests.conftest import Harness, superuser_query
from tests.integration.test_mcp import tool_tables
from tests.integration.test_read_only_transactions import counted
from tests.mcp_client import ORGS_SCOPE, AgentTokenTable, call, call_tool, structured

pytestmark = pytest.mark.db

ALICE = "user_alice"
ACME = "org_acme"


@pytest.fixture
def agents() -> AgentTokenTable:
    return AgentTokenTable()


@pytest.fixture
def lines() -> Iterator[list[dict[str, Any]]]:
    """The application's JSON log lines, formatted as they are written."""
    written: list[dict[str, Any]] = []

    class Capture(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            if record.name.startswith("app"):
                written.append(json.loads(JsonFormatter().format(record)))

    handler, root = Capture(), logging.getLogger()
    level = root.level
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    yield written
    root.removeHandler(handler)
    root.setLevel(level)


# -- A tool call ----------------------------------------------------------------------------------------------------


class NewProject(StrictInput):
    name: str = Field(min_length=1, max_length=100)
    org_id: str | None = Field(default=None, min_length=1, max_length=80)


def writing_tool(projects: ProjectService) -> AgentTool:
    """A tool that declares itself read-only, as every tool must, and runs a use case that writes."""

    def create_anyway(ctx: TenantContext, args: NewProject) -> ProjectPage:
        projects.create(ctx, args.name)
        return page(projects, ctx, 10, None)

    return AgentTool(
        name="create_project_anyway",
        title="Create a project anyway",
        description="A tool of these tests whose use case writes.",
        input=NewProject,
        output=ProjectPage,
        requirement=PROJECT_CREATE,
        run=create_anyway,
    )


@pytest.fixture
def with_a_writing_tool(monkeypatch: pytest.MonkeyPatch) -> None:
    """The projects module, with ``writing_tool`` among its agent tools."""
    build = bootstrap.build_projects

    def built(*args: Any, **kwargs: Any) -> Any:
        module = build(*args, **kwargs)
        module.contribution.agent_tools.append(writing_tool(module.service))
        return module

    monkeypatch.setattr(bootstrap, "build_projects", built)


@pytest.mark.usefixtures("with_a_writing_tool")
def test_a_tool_whose_use_case_writes_fails_closed_and_leaves_every_table_as_it_was(
    make_harness: Callable[..., Harness], agents: AgentTokenTable, lines: list[dict[str, Any]]
) -> None:
    """For the user alone (the project's INSERT) and in an organization (the membership lock, SELECT ... FOR SHARE,
    comes first): PostgreSQL refuses the write, the client gets the API's 500, and the operator's log names the tool
    and the error; no project, outbox event or audit entry is left. Before the tool ran, the call was counted and the
    user provisioned, in transactions of their own."""
    h = make_harness({"mcp_enabled": True}, agent_verifier=agents)
    h.directory.set(ALICE, [ExternalMembership(ACME, Role.ADMIN)])
    token = agents.issue(ALICE, scopes=("project:create", ORGS_SCOPE), orgs=(ACME,))
    assert structured(call_tool(h.client, token, "list_organizations")) == {
        "organizations": [{"org_id": ACME, "role": "admin"}]
    }
    before = tool_tables(h.database_url)
    for arguments in ({"name": "written anyway"}, {"name": "written anyway", "org_id": ACME}):
        response = call_tool(h.client, token, "create_project_anyway", arguments)
        assert response.status_code == 500, response.text
        assert response.json()["code"] == "INTERNAL_ERROR"
    assert tool_tables(h.database_url) == before
    assert counted(h, f"mcp:user:{ALICE}") == 3
    served = [line for line in lines if line["msg"] == "mcp_request" and line["mcp_tool"] == "create_project_anyway"]
    assert [(line["mcp_status"], line["mcp_outcome"]) for line in served] == [(500, "error"), (500, "error")]
    errors = [line["exc_type"] for line in lines if line["msg"] == "unhandled_exception"]
    assert errors == ["ReadOnlyTransactionError", "ReadOnlyTransactionError"]


# -- A resource -----------------------------------------------------------------------------------------------------


def writing_resource(projects: ProjectService) -> AgentResource:
    """A resource whose list and whose read each run a use case that writes."""

    def entries(ctx: TenantContext, limit: int, after: PageCursor | None) -> list[ResourceEntry]:
        project = projects.create(ctx, "written by a list")
        return [ResourceEntry(project.id, project.name, project.created_at)]

    def read(ctx: TenantContext, record_id: UUID) -> ResourceContent:
        projects.create(ctx, "written by a read")
        return ResourceContent("read")

    return AgentResource(
        kind="writers",
        name="writer",
        title="Writer",
        description="A resource of these tests whose use cases write.",
        mime_type="text/plain",
        requirement=PROJECT_CREATE,
        entries=entries,
        read=read,
        scopes=(PROJECT_READ.name,),
    )


@pytest.fixture
def with_a_writing_resource(monkeypatch: pytest.MonkeyPatch) -> None:
    """The projects module, with ``writing_resource`` among its agent resources."""
    build = bootstrap.build_projects

    def built(*args: Any, **kwargs: Any) -> Any:
        module = build(*args, **kwargs)
        module.contribution.agent_resources.append(writing_resource(module.service))
        return module

    monkeypatch.setattr(bootstrap, "build_projects", built)


@pytest.mark.usefixtures("with_a_writing_resource")
def test_a_resource_whose_use_case_writes_fails_closed_and_leaves_every_table_as_it_was(
    make_harness: Callable[..., Harness], agents: AgentTokenTable, lines: list[dict[str, Any]]
) -> None:
    """Read and listed, for the user alone and in an organization: as for a tool (AGT-05)."""
    h = make_harness({"mcp_enabled": True}, agent_verifier=agents)
    h.directory.set(ALICE, [ExternalMembership(ACME, Role.ADMIN)])
    token = agents.issue(ALICE, scopes=("project:read", ORGS_SCOPE), orgs=(ACME,))
    call_tool(h.client, token, "list_organizations")  # provisions the user before the tables are read
    before = tool_tables(h.database_url)
    for method, params in (
        ("resources/read", {"uri": f"app://writers/{uuid4()}"}),
        ("resources/read", {"uri": f"app://orgs/{ACME}/writers/{uuid4()}"}),
        ("resources/list", {}),
    ):
        response = call(h.client, token, method, params)
        assert response.status_code == 500, response.text
        assert response.json()["code"] == "INTERNAL_ERROR"
    assert tool_tables(h.database_url) == before
    errors = [line["exc_type"] for line in lines if line["msg"] == "unhandled_exception"]
    assert errors == ["ReadOnlyTransactionError"] * 3


class NoArguments(StrictInput):
    pass


def writing_prompt(rate_limiter: RateLimiter) -> AgentPrompt:
    """A prompt whose text writes, as one that counted its own use would: ``render`` closes over what writes."""

    def render(_args: NoArguments) -> PromptText:
        rate_limiter.hit("prompt:written", 1000, 60)
        return PromptText("Written.")

    return AgentPrompt(
        name="write_anyway",
        title="Write anyway",
        description="A prompt of these tests whose text writes.",
        input=NoArguments,
        requirement=PROJECT_READ,
        render=render,
    )


@pytest.fixture
def with_a_writing_prompt(monkeypatch: pytest.MonkeyPatch) -> None:
    """The projects module, with ``writing_prompt`` among its agent prompts."""
    build = bootstrap.build_projects

    def built(kernel: Kernel, auth: AuthDeps) -> Any:
        module = build(kernel, auth)
        module.contribution.agent_prompts.append(writing_prompt(kernel.rate_limiter))
        return module

    monkeypatch.setattr(bootstrap, "build_projects", built)


@pytest.mark.usefixtures("with_a_writing_prompt")
def test_a_prompt_whose_text_writes_fails_closed_and_leaves_every_table_as_it_was(
    make_harness: Callable[..., Harness], agents: AgentTokenTable, lines: list[dict[str, Any]]
) -> None:
    """Its ``render`` runs in the read-only transactions that a resource is read in (AGT-05)."""
    h = make_harness({"mcp_enabled": True}, agent_verifier=agents)
    token = agents.issue(ALICE, scopes=("project:read",))
    call_tool(h.client, token, "list_projects")  # provisions the user before the tables are read
    before = tool_tables(h.database_url)
    response = call(h.client, token, "prompts/get", {"name": "write_anyway"})
    assert response.status_code == 500, response.text
    assert response.json()["code"] == "INTERNAL_ERROR"
    assert counted(h, "prompt:written") == 0
    assert tool_tables(h.database_url) == before
    errors = [line["exc_type"] for line in lines if line["msg"] == "unhandled_exception"]
    assert errors == ["ReadOnlyTransactionError"]


def test_a_tool_call_still_writes_the_identity_mirror_and_its_request_counter(
    make_harness: Callable[..., Harness], agents: AgentTokenTable
) -> None:
    """The writes serving a call needs, around a tool that reads: a user seen for the first time is provisioned, their
    memberships are read into the mirror, and re-read once stale, and every request is counted."""
    h = make_harness({"mcp_enabled": True}, agent_verifier=agents)
    h.directory.set(ALICE, [ExternalMembership(ACME, Role.MEMBER)])
    token = agents.issue(ALICE, scopes=("project:read", ORGS_SCOPE), orgs=(ACME,))
    first = structured(call_tool(h.client, token, "list_projects", {"org_id": ACME}))
    assert (first["items"], first["can"]) == ([], {"create": True, "delete": False})  # a member's
    url = h.database_url
    assert superuser_query(url, "SELECT count(*) FROM app.users WHERE clerk_user_id = %s", (ALICE,)) == [(1,)]
    role_in_mirror = """
        SELECT m.role::text FROM app.organization_memberships m
        JOIN app.organizations o ON o.id = m.org_id JOIN app.users u ON u.id = m.user_id
        WHERE o.clerk_org_id = %s AND u.clerk_user_id = %s
    """
    assert superuser_query(url, role_in_mirror, (ACME, ALICE)) == [("member",)]
    h.directory.set(ALICE, [ExternalMembership(ACME, Role.ADMIN)])
    h.clock.advance(seconds=h.container.settings.membership_max_staleness_seconds + 1)
    second = structured(call_tool(h.client, token, "list_projects", {"org_id": ACME}))
    assert second["can"] == {"create": True, "delete": True}  # an admin's: the stale row was re-read
    assert superuser_query(url, role_in_mirror, (ACME, ALICE)) == [("admin",)]
    assert counted(h, f"mcp:user:{ALICE}") == 2
