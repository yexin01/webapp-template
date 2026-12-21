"""A deleted user's remaining access token is refused on the MCP endpoint (AUTH-07, DEC-016).

An access token issued before the deletion verifies offline for up to a day, so the deletion mark is what refuses it:
each tool call that gets that far resolves the user's context and gets 401, as a route does for a session token
(tests/integration/test_deleted_user_block.py). What is answered before a context is resolved is answered as for any
token: an agent's call refused for a reason of its own, and the MCP methods that resolve no context.

Evidence: mocked (tokens, the membership directory), local (PostgreSQL).
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from app.kernel.tenancy import Role
from app.modules.identity.domain import ExternalMembership
from tests.integration.test_deleted_user_block import ACME, Make, delete, refused, world
from tests.mcp_client import ORGS_SCOPE, AgentTokenTable, call_tool, structured

pytestmark = pytest.mark.db


def test_an_agents_access_token_of_a_deleted_user_is_refused(make_harness: Make) -> None:
    """With MCP enabled (DEC-016). An access token lives up to a day, so the mark is what ends it sooner: each tool call
    resolves the user's context, the user's own or an organization's, and gets 401."""
    agents = AgentTokenTable()
    h = world(make_harness, {"mcp_enabled": True}, agent_verifier=agents)
    h.directory.set("user_alice", [ExternalMembership(ACME, Role.ADMIN)])
    token = agents.issue("user_alice", scopes=("project:read", ORGS_SCOPE), orgs=(ACME,))
    assert structured(call_tool(h.client, token, "list_projects"))["items"] == []
    assert structured(call_tool(h.client, token, "list_projects", {"org_id": ACME}))["items"] == []

    assert delete(h, "user_alice") == "processed"

    for response in (
        call_tool(h.client, token, "list_projects"),
        call_tool(h.client, token, "list_projects", {"org_id": ACME}),
        call_tool(h.client, token, "list_organizations"),
    ):
        refused(response)
        # The MCP route's challenge, which points the client to the metadata (RFC 9728).
        assert response.headers["www-authenticate"].startswith('Bearer resource_metadata="')


def test_an_agents_call_refused_before_its_context_is_resolved_is_answered_as_for_any_token(
    make_harness: Make,
) -> None:
    """The mark is read where a context is resolved. A tool call refused before that for a reason of its own (an
    organization the token was not granted, a scope it lacks, a tool that does not exist) gets what a live user's token
    gets for the same call, so the answer holds no user data and does not tell the deletion apart."""
    agents = AgentTokenTable()
    h = world(make_harness, {"mcp_enabled": True}, agent_verifier=agents)
    tokens = {
        user: agents.issue(user, scopes=("project:read", ORGS_SCOPE), orgs=(ACME,))
        for user in ("user_alice", "user_bob")
    }
    for token in tokens.values():
        assert structured(call_tool(h.client, token, "list_projects"))["items"] == []
    assert delete(h, "user_alice") == "processed"
    refused(call_tool(h.client, tokens["user_alice"], "list_projects"))  # the control: a call that resolves a context

    def answers(user: str) -> list[tuple[int, dict[str, Any], str | None]]:
        calls = [
            call_tool(h.client, tokens[user], "list_projects", {"org_id": "org_other"}),  # not granted: none (TEN-05)
            call_tool(h.client, agents.issue(user, scopes=(), orgs=(ACME,)), "list_projects"),  # a scope it lacks
            call_tool(h.client, tokens[user], "no_such_tool"),
        ]
        bodies = [{key: value for key, value in r.json().items() if key != "request_id"} for r in calls]
        return [(r.status_code, body, r.headers.get("www-authenticate")) for r, body in zip(calls, bodies, strict=True)]

    deleted = answers("user_alice")
    assert [status for status, _, _ in deleted] == [200, 403, 400]
    assert "NOT_FOUND" in json.dumps(deleted[0][1])
    assert deleted == answers("user_bob")
