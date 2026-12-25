"""The MCP endpoint composed into the application (DEC-016): off by default, and on, with the identity module's real
authentication of agents, the context resolver, PostgreSQL and the tools the modules contribute.

The access tokens are a table (``tests/mcp_client.py``); the Clerk access-token verifier is tested on signed tokens in
``tests/unit/test_clerk_access_tokens.py``, and the protocol in ``tests/unit/test_mcp_routes.py``. The tools'
own behaviour is in ``test_mcp_tools.py``.

Evidence: mocked (tokens and membership directory), local (PostgreSQL).
"""

from __future__ import annotations

import asyncio
import base64
import dataclasses
import json
import logging
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from typing import Any
from urllib.parse import urlsplit  # pack:files

import anyio
import httpx
import psycopg
import pytest
from psycopg import sql

from app.bootstrap import API_TITLE
from app.kernel.authorization import Access, Permission
from app.kernel.http.agent_resources import AgentPrompt, AgentResource
from app.kernel.http.agent_tools import AgentTool
from app.kernel.http.app import API_VERSION
from app.kernel.infrastructure.observability import JsonFormatter
from app.kernel.tenancy import Role
from app.kernel.wiring import Contribution
from app.modules.identity.domain import ExternalMembership
from app.modules.mcp.module import McpModule
from tests.conftest import Harness, make_settings, superuser_query
from tests.integration.test_platform import (
    _api_routes,
    authorization_problems,
    registered_permissions,
    unprotected_routes,
)
from tests.integration.test_transport_security import trailing_slash_probes
from tests.integration.test_write_limit import NOT_COUNTED, uncounted_write_routes
from tests.mcp_client import (
    CLIENT_ID,
    ENDPOINT,
    METADATA_PATH,
    ORGS_SCOPE,
    AgentTokenTable,
    call,
    call_tool,
    call_tool_at_once,
    challenged_scopes,
    result_of,
    structured,
    tool_error,
)
from tests.rag_helpers import add_text, added  # pack:rag

pytestmark = pytest.mark.db

ALICE, BOB = "user_alice", "user_bob"
ACME, GLOBEX = "org_acme", "org_globex"
ISSUER = "https://example.clerk.accounts.dev"
PUBLISHABLE = "pk_test_" + base64.b64encode(b"example.clerk.accounts.dev$").decode()
RESOURCE = "http://localhost:3000/api/v1/mcp"
METADATA_URL = f"{RESOURCE}/oauth-protected-resource"


@pytest.fixture
def agents() -> AgentTokenTable:
    return AgentTokenTable()


@pytest.fixture
def make_mcp(make_harness: Callable[..., Harness], agents: AgentTokenTable) -> Callable[..., Harness]:
    """A harness with MCP on, its access tokens read from ``agents``."""

    def factory(**settings: Any) -> Harness:
        return make_harness({"mcp_enabled": True, **settings}, agent_verifier=agents)

    return factory


@pytest.fixture
def lines() -> Iterator[list[dict[str, Any]]]:
    """The application's JSON log lines, formatted as they are written: while the request's context is current."""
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


def contributed_tools(h: Harness) -> list[AgentTool]:
    return [tool for contribution in h.container.module_contributions() for tool in contribution.agent_tools]


# -- Off by default (AGT-01) -----------------------------------------------------------------------------------


def test_mcp_is_off_by_default_so_nothing_is_mounted_and_both_paths_answer_404(harness: Harness) -> None:
    assert harness.container.settings.mcp_enabled is False
    assert harness.container.mcp == McpModule(Contribution(), resource=None, auth=None)
    assert not [path for _, path, _, _ in _api_routes(list(harness.client.app.routes)) if path.startswith(ENDPOINT)]  # type: ignore[attr-defined]
    assert call(harness.client, "any-token", "tools/list").status_code == 404
    assert harness.client.get(METADATA_PATH).status_code == 404


def test_while_mcp_is_off_no_access_token_verifier_is_built(make_harness: Callable[..., Harness]) -> None:
    """The identity module builds the agents' authentication only when MCP asks for it, so an ``agent_verifier``
    override is read by nothing, and refused as any override nothing reads is."""
    with pytest.raises(TypeError, match="unknown overrides: agent_verifier"):
        make_harness(agent_verifier=AgentTokenTable())


def test_an_empty_mcp_enabled_is_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """``.env.example`` ships ``MCP_ENABLED=`` empty: the settings read an empty variable as unset."""
    monkeypatch.setenv("MCP_ENABLED", "")
    assert make_settings().mcp_enabled is False
    monkeypatch.setenv("MCP_ENABLED", "true")
    assert make_settings().mcp_enabled is True


# -- On: discovery, authentication and the per-user limit (AGT-03, AGT-06, AGT-08) ----------------------------


def test_on_the_metadata_names_the_resource_clerk_and_the_basic_scopes(make_mcp: Callable[..., Harness]) -> None:
    h = make_mcp(clerk_publishable_key=PUBLISHABLE)
    assert h.container.mcp.resource == RESOURCE
    assert h.client.get(METADATA_PATH).json() == {
        "resource": RESOURCE,
        "authorization_servers": [ISSUER],
        "scopes_supported": ["project:read", ORGS_SCOPE],
        "bearer_methods_supported": ["header"],
        "resource_name": API_TITLE,
    }
    refused = call(h.client, None, "tools/list")
    assert refused.status_code == 401
    assert refused.headers["www-authenticate"] == (
        f'Bearer resource_metadata="{METADATA_URL}", scope="project:read {ORGS_SCOPE}"'
    )


def test_on_the_server_names_the_api_and_lists_the_contributed_tools_and_its_own(
    make_mcp: Callable[..., Harness], agents: AgentTokenTable
) -> None:
    h = make_mcp()
    token = agents.issue(ALICE, scopes=())
    discovered = result_of(call(h.client, token, "server/discover"))
    assert discovered["_meta"]["io.modelcontextprotocol/serverInfo"] == {
        "name": API_TITLE,
        "version": API_VERSION,
    }
    names = [tool["name"] for tool in result_of(call(h.client, token, "tools/list"))["tools"]]
    assert names == sorted({"list_organizations", *(tool.name for tool in contributed_tools(h))})
    assert "list_projects" in names


def test_a_session_token_is_no_access_token_and_an_access_token_no_session_token(
    make_mcp: Callable[..., Harness], agents: AgentTokenTable
) -> None:
    """Each kind of token is refused where the other is accepted (AGT-03, T-26): the endpoint reads access tokens
    only, and every other route session tokens only."""
    h = make_mcp()
    session = h.login(ALICE)["Authorization"].removeprefix("Bearer ")
    refused = call(h.client, session, "tools/list")
    assert refused.status_code == 401
    assert refused.json()["code"] == "UNAUTHENTICATED"
    agent = agents.issue(ALICE)
    assert call(h.client, agent, "tools/list").status_code == 200
    assert h.client.get("/api/v1/projects", headers={"Authorization": f"Bearer {agent}"}).status_code == 401


def test_a_token_for_a_session_someone_else_started_is_refused_unless_impersonation_is_enabled(
    make_mcp: Callable[..., Harness], agents: AgentTokenTable, lines: list[dict[str, Any]]
) -> None:
    """The rule for sessions (ADM-03): ``act`` is a 403, not a 401, and is let through only when enabled, then logged."""
    acting = agents.issue(ALICE, actor="user_support")
    refused = call(make_mcp().client, acting, "tools/list")
    assert refused.status_code == 403
    assert refused.json()["code"] == "FORBIDDEN"
    assert any(line["msg"] == "actor_session_refused" for line in lines)
    allowed = call(make_mcp(clerk_allow_impersonation=True).client, acting, "tools/list")
    assert allowed.status_code == 200
    assert [line["actor_external_id"] for line in lines if line["msg"] == "actor_session"] == ["user_support"]


def test_each_user_has_a_limit_of_their_own_and_spends_none_of_the_write_allowance(
    make_mcp: Callable[..., Harness], agents: AgentTokenTable
) -> None:
    h = make_mcp(mcp_requests_per_user_per_minute=2, writes_per_user_per_minute=1)
    alice = agents.issue(ALICE)
    assert [call(h.client, alice, "tools/list").status_code for _ in range(2)] == [200, 200]
    refused = call(h.client, alice, "tools/list")
    assert refused.status_code == 429
    assert refused.headers["retry-after"] == "60"
    assert call(h.client, agents.issue(BOB), "tools/list").status_code == 200  # Bob's limit is his own
    buckets = [key for (key,) in superuser_query(h.database_url, "SELECT bucket_key FROM app.rate_limit_counters")]
    assert sorted(key.split(":")[0] for key in buckets) == ["mcp", "mcp"]
    created = h.client.post("/api/v1/projects", json={"name": "after"}, headers=h.login(ALICE))
    assert created.status_code == 201  # the one write allowed is still there


def test_a_burst_waits_for_admission_and_past_the_limit_gets_429_while_other_users_write(
    make_mcp: Callable[..., Harness], agents: AgentTokenTable
) -> None:
    """A client that fans out its tool calls sends them at once. They wait at the endpoint's admission, holding no
    thread, and each is counted once it has its place: past the user's limit the answer is 429 with Retry-After, and
    the burst takes none of the database's waiter places from the session routes, whose writes meanwhile succeed.
    Without the admission, most of such a burst got 503, and so did some of the other users' writes (ADR-0004 §17)."""
    h = make_mcp()  # 60 requests per user per minute
    writers = [f"user_writer{i}" for i in range(4)]
    for user, name in [(ALICE, "mine"), *[(writer, "first") for writer in writers]]:
        assert h.client.post("/api/v1/projects", json={"name": name}, headers=h.login(user)).status_code == 201
    token = agents.issue(ALICE)

    async def main() -> list[httpx.Response]:
        transport = httpx.ASGITransport(app=h.client.app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            burst = [call_tool_at_once(client, token, "list_projects") for _ in range(90)]
            writes = [
                client.post("/api/v1/projects", json={"name": f"w{i}"}, headers=h.login(writers[i % len(writers)]))
                for i in range(20)
            ]
            return list(await asyncio.gather(*burst, *writes))

    answers = anyio.run(main)
    calls, written = answers[:90], answers[90:]
    assert Counter(response.status_code for response in calls) == {200: 60, 429: 30}
    assert all([item["name"] for item in structured(r)["items"]] == ["mine"] for r in calls if r.status_code == 200)
    assert {response.headers["retry-after"] for response in calls if response.status_code == 429} == {"60"}
    assert [response.status_code for response in written] == [201] * 20


def test_each_answered_request_is_one_mcp_request_line_naming_the_client_and_no_token(
    make_mcp: Callable[..., Harness], agents: AgentTokenTable, lines: list[dict[str, Any]]
) -> None:
    h = make_mcp()
    token = agents.issue(ALICE)
    assert call_tool(h.client, token, "list_projects", {"limit": 5}).status_code == 200
    [line] = [line for line in lines if line["msg"] == "mcp_request"]
    assert (line["mcp_method"], line["mcp_tool"], line["mcp_outcome"], line["mcp_client_id"]) == (
        "tools/call",
        "list_projects",
        "ok",
        CLIENT_ID,
    )
    assert token not in json.dumps(lines)


def test_list_organizations_leaves_no_organization_on_the_requests_log_line(
    make_mcp: Callable[..., Harness], agents: AgentTokenTable, lines: list[dict[str, Any]]
) -> None:
    """It resolves each organization of the grant, and each resolution names its organization on the request's log
    line (OBS-04): the call acts for the user alone, so the line names the user and no organization."""
    h = make_mcp()
    h.directory.set(ALICE, [ExternalMembership(ACME, Role.ADMIN), ExternalMembership(GLOBEX, Role.MEMBER)])
    token = agents.issue(ALICE, scopes=(ORGS_SCOPE,), orgs=(ACME, GLOBEX))
    response = call(h.client, token, "tools/call", {"name": "list_organizations"}, **{"X-Request-ID": "mcp-orgs-0001"})
    assert structured(response) == {
        "organizations": [{"org_id": ACME, "role": "admin"}, {"org_id": GLOBEX, "role": "member"}]
    }
    [access] = [line for line in lines if line["logger"] == "app.access" and line.get("request_id") == "mcp-orgs-0001"]
    [(user,)] = superuser_query(h.database_url, "SELECT id::text FROM app.users WHERE clerk_user_id = %s", (ALICE,))
    assert access["user_id"] == user
    assert "org_id" not in access


def test_list_organizations_leaves_no_organization_on_the_log_line_when_it_fails_part_way(
    make_mcp: Callable[..., Harness], agents: AgentTokenTable, lines: list[dict[str, Any]]
) -> None:
    """One organization resolved, the next one's resolution fails (its miss re-reads a directory that is down): the
    call is a tool error, and the line still names no organization, not the one resolved before the failure."""
    h = make_mcp()
    h.directory.set(ALICE, [ExternalMembership(ACME, Role.ADMIN)])
    token = agents.issue(ALICE, scopes=(ORGS_SCOPE,), orgs=(ACME, GLOBEX))
    listed = structured(call(h.client, token, "tools/call", {"name": "list_organizations"}))
    assert listed == {"organizations": [{"org_id": ACME, "role": "admin"}]}  # the mirror knows Acme; Globex is a miss
    h.clock.advance(seconds=31)  # past the miss cooldown: the next miss on Globex reads the directory again
    h.directory.available = False
    response = call(h.client, token, "tools/call", {"name": "list_organizations"}, **{"X-Request-ID": "mcp-orgs-0002"})
    assert tool_error(response).startswith("DEPENDENCY_UNAVAILABLE: ")
    [access] = [line for line in lines if line["logger"] == "app.access" and line.get("request_id") == "mcp-orgs-0002"]
    assert "user_id" in access
    assert "org_id" not in access


# -- The route manifest with MCP on (TEN-02) -------------------------------------------------------------------


def test_with_mcp_on_the_route_manifests_find_exactly_the_two_mcp_routes(make_mcp: Callable[..., Harness]) -> None:
    """The manifests of tests/integration/test_platform.py and test_write_limit.py run on the default app, where MCP
    is off. On, each finds the MCP routes and nothing else new, for the reason it should:

    - neither depends on the session's ``authenticate``: the POST depends on the agents' own, and the metadata on
      none, being public (RFC 9728);
    - the POST declares ``OWN_ACCOUNT`` (each tool declares its own requirement, checked by the dispatcher), and the
      metadata nothing;
    - the POST is a write route that the write limit does not count: it has a limit of its own.
    """
    h = make_mcp()
    app = h.client.app
    post, metadata = ("POST", ENDPOINT), ("GET", METADATA_PATH)
    assert unprotected_routes(app, h.container.identity.auth.authenticate) == sorted([metadata, post])
    agent_auth = h.container.mcp.auth
    assert agent_auth is not None
    by_agents = unprotected_routes(app, agent_auth.authenticate)
    assert metadata in by_agents
    assert post not in by_agents
    assert authorization_problems(app) == [f"GET {METADATA_PATH}: declares 0 authorization requirements, not one"]
    assert uncounted_write_routes(app) == sorted([*NOT_COUNTED, post])


# -- A path is matched exactly, the MCP paths too (API-02) ------------------------------------------------------


def test_with_mcp_on_its_paths_with_a_trailing_slash_answer_the_404_problem_not_a_redirect(
    make_mcp: Callable[..., Harness],
) -> None:
    """The sweep of tests/integration/test_transport_security.py runs on the default app, where MCP is off."""
    probed = trailing_slash_probes(make_mcp())
    assert {f"POST {ENDPOINT}/", f"GET {METADATA_PATH}/"} <= set(probed)


# -- The tool manifest ------------------------------------------------------------------------------------------

# A tool whose arguments are required beyond org_id: the arguments a call of the manifest may pass it.
EXAMPLE_ARGUMENTS: dict[str, dict[str, Any]] = {}


def tool_manifest_problems(tools: Sequence[AgentTool]) -> list[str]:
    """A ``Permission`` a tool declares must be one a module's domain registers, as for a route (TEN-02): the same list
    (``registered_permissions``, the app's own) that startup checks every contributed tool against, which the tool
    contract's check (``agent_tool_problems``) leaves to the composition root."""
    registered = registered_permissions()
    return sorted(
        f"{tool.name}: {tool.requirement.name} is not a permission a module registers"
        for tool in tools
        if isinstance(tool.requirement, Permission) and tool.requirement not in registered
    )


def test_every_contributed_tool_declares_a_registered_permission_or_an_access_kind(harness: Harness) -> None:
    tools = contributed_tools(harness)
    assert "list_projects" in [tool.name for tool in tools]
    assert tool_manifest_problems(tools) == []


# The JSON Schema keywords that bound a value.
BOUNDS = ("type", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "minLength", "maxLength", "pattern")


def bounds(schema: dict[str, Any]) -> list[dict[str, Any]]:
    """What bounds a parameter or an argument: its own keywords, or those of each alternative but null."""
    return [
        {key: value for key, value in branch.items() if key in BOUNDS}
        for branch in schema.get("anyOf", [schema])
        if branch.get("type") != "null"
    ]


def test_a_tool_that_reads_as_a_list_route_takes_its_parameters_bounds_and_defaults(harness: Harness) -> None:
    """A tool named as its module's list routes (``list_<module>``, and ``list_org_<module>`` in an organization), as
    ``list_projects`` and every generated module's tool are, accepts exactly what they accept: each parameter's bounds
    and, for a query parameter, its default are the argument's. The organization is optional for the tool, so its
    null is not compared."""
    operations = {
        operation["operationId"]: operation
        for path in harness.client.app.openapi()["paths"].values()
        for method, operation in path.items()
        if method == "get"
    }
    compared: list[str] = []
    for tool in contributed_tools(harness):
        arguments = tool.input.model_json_schema()["properties"]
        routes = [operations.get(tool.name), operations.get(tool.name.replace("list_", "list_org_", 1))]
        for parameter in [parameter for route in routes if route for parameter in route.get("parameters", [])]:
            name, schema = parameter["name"], parameter["schema"]
            assert name in arguments, f"{tool.name} takes no {name}"
            assert bounds(arguments[name]) == bounds(schema), (tool.name, name)
            if parameter["in"] == "query":
                assert arguments[name].get("default") == schema.get("default"), (tool.name, name)
            compared.append(f"{tool.name}.{name}")
    assert {"list_projects.limit", "list_projects.cursor", "list_projects.org_id"} <= set(compared)


def test_the_tool_manifest_reports_a_permission_no_module_registers(harness: Harness) -> None:
    [listing] = [tool for tool in contributed_tools(harness) if tool.name == "list_projects"]
    made_up = dataclasses.replace(listing, name="made_up", requirement=Permission("made_up:thing", personal=True))
    # The same name as a registered one, granted to other roles: not the permission the module registers either.
    redefined = dataclasses.replace(listing, name="redefined", requirement=Permission("project:read", personal=True))
    assert tool_manifest_problems([listing, made_up, redefined]) == [
        "made_up: made_up:thing is not a permission a module registers",
        "redefined: project:read is not a permission a module registers",
    ]


def test_every_contributed_tool_needs_its_scopes_and_serves_its_caller_alone_and_in_an_organization(
    make_mcp: Callable[..., Harness], agents: AgentTokenTable
) -> None:
    """Each tool a module contributes, those a module adds later included, is called as an agent would call it: its
    scopes are asked for when the token lacks them, and with them it answers, for the user alone where it may and in
    an organization the user consented to and belongs to. An answer means the tool met its declaration: the
    dispatcher fails closed (a 500) when the declared permission was not granted in the context the call resolved."""
    h = make_mcp()
    h.directory.set(ALICE, [ExternalMembership(ACME, Role.MEMBER)])
    tools = contributed_tools(h)
    assert tools
    for tool in tools:
        arguments = EXAMPLE_ARGUMENTS.get(tool.name, {})
        without = agents.issue(ALICE, scopes=(), orgs=(ACME,))
        assert challenged_scopes(call_tool(h.client, without, tool.name, arguments)) == " ".join(sorted(tool.scopes))
        token = agents.issue(ALICE, scopes=(*tool.scopes, ORGS_SCOPE), orgs=(ACME,))
        if tool.requirement is not Access.ANY_MEMBER:
            assert isinstance(structured(call_tool(h.client, token, tool.name, arguments)), dict), tool.name
        if tool.takes_organization:
            served = structured(call_tool(h.client, token, tool.name, {**arguments, "org_id": ACME}))
            assert isinstance(served, dict), tool.name


# What serving a call writes, whatever the tool: the identity mirror (the call's context is resolved) and the request
# counters (the per-user limit). Every other table in schema app is the tools' to leave as it is (AGT-05).
SERVING_TABLES = ("users", "organizations", "organization_memberships", "rate_limit_counters")


def tool_tables(url: str) -> dict[str, str]:
    """Each table in schema app but ``SERVING_TABLES``, with a digest of its rows."""
    with psycopg.connect(url, autocommit=True) as conn:
        names = [
            str(name)
            for (name,) in conn.execute(
                "SELECT tablename::text FROM pg_tables WHERE schemaname = 'app' AND NOT tablename::text = ANY(%s)",
                (list(SERVING_TABLES),),
            ).fetchall()
        ]
        digest = sql.SQL("SELECT md5(coalesce(string_agg(t::text, ',' ORDER BY t::text), '')) FROM {} AS t")
        return {name: str(conn.execute(digest.format(sql.Identifier("app", name))).fetchall()[0][0]) for name in names}


def test_no_contributed_tool_writes_whatever_it_declares(
    make_mcp: Callable[..., Harness], agents: AgentTokenTable
) -> None:
    """Tools are read-only (AGT-05, DEC-016). The startup check holds what a tool declares (``read_only``), and this
    holds what it does: each contributed tool, those a module adds later included, is called for the user alone and in
    an organization, over rows of the reference module, and no table but those serving the call changes."""
    h = make_mcp()
    h.directory.set(ALICE, [ExternalMembership(ACME, Role.ADMIN)])
    session = h.login(ALICE)
    for path in ("/api/v1/projects", f"/api/v1/orgs/{ACME}/projects"):
        assert h.client.post(path, json={"name": "left as it is"}, headers=session).status_code == 201
    before = tool_tables(h.database_url)
    assert "projects" in before
    tools = contributed_tools(h)
    assert tools
    for tool in tools:
        arguments = EXAMPLE_ARGUMENTS.get(tool.name, {})
        token = agents.issue(ALICE, scopes=(*tool.scopes, ORGS_SCOPE), orgs=(ACME,))
        if tool.requirement is not Access.ANY_MEMBER:
            assert isinstance(structured(call_tool(h.client, token, tool.name, arguments)), dict), tool.name
        if tool.takes_organization:
            served = structured(call_tool(h.client, token, tool.name, {**arguments, "org_id": ACME}))
            assert isinstance(served, dict), tool.name
    assert tool_tables(h.database_url) == before


# -- Resources and prompts (AGT-09, AGT-10) ----------------------------------------------------------------------------


def contributed_resources(h: Harness) -> list[AgentResource]:
    return [found for contribution in h.container.module_contributions() for found in contribution.agent_resources]


def contributed_prompts(h: Harness) -> list[AgentPrompt]:
    return [found for contribution in h.container.module_contributions() for found in contribution.agent_prompts]


def seeded_project(h: Harness, user: str, org: str | None) -> str:
    path = "/api/v1/projects" if org is None else f"/api/v1/orgs/{org}/projects"
    response = h.client.post(path, json={"name": "left as it is"}, headers=h.login(user))
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


# For each kind of resource, what puts one record of the user's own (no org) or of an organization in place and returns
# its ID; and for each prompt, its arguments from those IDs. The test below fails for a kind or a prompt that has none,
# so that a module which offers one adds its own.
SEEDERS: dict[str, Callable[[Harness, str, str | None], str]] = {"projects": seeded_project}
PROMPT_ARGUMENTS: dict[str, Callable[[dict[str, str]], dict[str, str]]] = {
    "summarize_project": lambda ids: {"project_id": ids["projects"]},
}
# pack:rag:start


def seeded_document(h: Harness, user: str, org: str | None) -> str:
    return added(add_text(h, user, "A seeded document", "Its only words.", org=org))


SEEDERS["knowledge"] = seeded_document
# pack:rag:end
# pack:files:start


def seeded_file(h: Harness, user: str, org: str | None) -> str:
    base = "/api/v1/files" if org is None else f"/api/v1/orgs/{org}/files"
    headers = h.login(user)
    body = {"name": "seeded.txt", "media_type": "text/plain", "size_bytes": 5}
    created = h.client.post(base, json=body, headers=headers).json()
    address = urlsplit(created["upload"]["url"])
    target = f"{address.path}?{address.query}"
    assert h.client.put(target, content=b"words", headers=created["upload"]["headers"]).status_code == 200
    file_id: str = created["file"]["id"]
    assert h.client.post(f"{base}/{file_id}/complete", headers=headers).status_code == 200
    return file_id


SEEDERS["files"] = seeded_file
# pack:files:end


def listed_uris(h: Harness, token: str) -> list[str]:
    uris: list[str] = []
    params: dict[str, Any] = {}
    while True:
        result = result_of(call(h.client, token, "resources/list", params))
        uris += [entry["uri"] for entry in result["resources"]]
        if "nextCursor" not in result:
            return uris
        params = {"cursor": result["nextCursor"]}


def test_every_contributed_resource_and_prompt_needs_its_scopes_serves_its_caller_and_writes_nothing(
    make_mcp: Callable[..., Harness], agents: AgentTokenTable
) -> None:
    """Each resource and prompt a module contributes, those a module adds later included, is read as an agent reads it,
    for the user alone and in an organization: its scopes are asked for when the token lacks them, with them it is
    listed and answers, and no table but those serving a request changes (AGT-05)."""
    h = make_mcp()
    h.directory.set(ALICE, [ExternalMembership(ACME, Role.ADMIN)])
    resources, prompts = contributed_resources(h), contributed_prompts(h)
    kinds = {resource.kind for resource in resources}
    assert "projects" in kinds
    assert kinds <= set(SEEDERS), "a new kind of resource needs a seeder here"
    names = {prompt.name for prompt in prompts}
    assert "summarize_project" in names
    assert names <= set(PROMPT_ARGUMENTS), "a new prompt needs its arguments here"
    owners = (None, ACME)
    ids = {org: {kind: SEEDERS[kind](h, ALICE, org) for kind in kinds} for org in owners}
    h.clock.advance(hours=2)
    h.container.kernel.outbox.drain()  # nothing of the seeding is left to run while the calls are made
    before = tool_tables(h.database_url)

    def uri_of(kind: str, org: str | None) -> str:
        return f"app://{'' if org is None else f'orgs/{org}/'}{kind}/{ids[org][kind]}"

    for resource in resources:
        for org in owners:
            uri, organization = uri_of(resource.kind, org), set() if org is None else {ORGS_SCOPE}
            without = agents.issue(ALICE, scopes=(), orgs=(ACME,))
            refused = call(h.client, without, "resources/read", {"uri": uri})
            assert challenged_scopes(refused) == " ".join(sorted({*resource.scopes, *organization})), uri
            token = agents.issue(ALICE, scopes=(*resource.scopes, ORGS_SCOPE), orgs=(ACME,))
            [content] = result_of(call(h.client, token, "resources/read", {"uri": uri}))["contents"]
            assert (content["uri"], content["mimeType"]) == (uri, resource.mime_type), uri
            assert uri in listed_uris(h, token), uri
    for prompt in prompts:
        attached = [scope for resource in resources if resource.kind in prompt.attaches for scope in resource.scopes]
        scopes = {*prompt.scopes, *attached}
        for org in owners if prompt.takes_organization else (None,):
            arguments = PROMPT_ARGUMENTS[prompt.name](ids[org]) | ({} if org is None else {"org_id": org})
            params = {"name": prompt.name, "arguments": arguments}
            without = agents.issue(ALICE, scopes=(), orgs=(ACME,))
            needed = scopes | (set() if org is None else {ORGS_SCOPE})
            assert challenged_scopes(call(h.client, without, "prompts/get", params)) == " ".join(sorted(needed))
            token = agents.issue(ALICE, scopes=(*scopes, ORGS_SCOPE), orgs=(ACME,))
            messages = result_of(call(h.client, token, "prompts/get", params))["messages"]
            embedded = [m["content"]["resource"]["uri"] for m in messages if m["content"]["type"] == "resource"]
            assert embedded == [uri_of(kind, org) for kind in prompt.attaches], prompt.name
    assert tool_tables(h.database_url) == before
