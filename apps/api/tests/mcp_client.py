"""What the MCP integration tests share: access tokens on a table, and requests as a 2026-07-28 client sends them.

``AgentTokenTable`` is the agent half of ``TokenTableVerifier`` (tests/conftest.py): passed to ``make_harness`` as
``agent_verifier``, it stands in for the Clerk access-token verifier, which ``tests/unit/test_clerk_access_tokens.py``
tests on signed tokens. Everything behind it is the application's own: the identity module's ``build_agent_auth``,
the context resolver and the membership mirror, the tools and their services, and PostgreSQL.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Any

import httpx
from fastapi.testclient import TestClient

from app.kernel.errors import AuthenticationError
from app.kernel.http.agent_tools import AgentIdentity
from app.kernel.tenancy import VerifiedIdentity

ENDPOINT = "/api/v1/mcp"
METADATA_PATH = "/api/v1/mcp/oauth-protected-resource"
MODERN = "2026-07-28"
META = {"io.modelcontextprotocol/protocolVersion": MODERN, "io.modelcontextprotocol/clientCapabilities": {}}
CLIENT_ID = "client_test_mcp"
ORGS_SCOPE = "user:org:read"


class AgentTokenTable:
    """Maps opaque test tokens to the identities an access token carries. Unknown tokens are rejected."""

    def __init__(self) -> None:
        self.tokens: dict[str, AgentIdentity] = {}

    def issue(
        self,
        user: str,
        *,
        scopes: Iterable[str] = ("project:read",),
        orgs: Iterable[str] = (),
        actor: str | None = None,
        client_id: str = CLIENT_ID,
    ) -> str:
        token = f"mcp-test-token-{len(self.tokens)}"
        self.tokens[token] = AgentIdentity(
            identity=VerifiedIdentity(external_user_id=user, actor_external_id=actor),
            client_id=client_id,
            scopes=frozenset(scopes),
            granted_org_ids=frozenset(orgs),
        )
        return token

    def verify(self, token: str) -> AgentIdentity:
        try:
            return self.tokens[token]
        except KeyError:
            raise AuthenticationError() from None


def request(
    token: str | None, method: str, params: dict[str, Any] | None = None, **headers: str
) -> tuple[bytes, dict[str, str]]:
    """The body and headers of one request that meets every rule of the 2026-07-28 transport, with ``token`` as its
    bearer token."""
    params = params or {}
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": {**params, "_meta": META}}
    sent = {"Content-Type": "application/json", "MCP-Protocol-Version": MODERN, "Mcp-Method": method, **headers}
    named = {"tools/call": "name", "resources/read": "uri", "prompts/get": "name"}.get(method)
    if named is not None:
        sent["Mcp-Name"] = params[named]
    if token is not None:
        sent["Authorization"] = f"Bearer {token}"
    return json.dumps(body).encode(), sent


def call(
    client: TestClient, token: str | None, method: str, params: dict[str, Any] | None = None, **headers: str
) -> httpx.Response:
    content, sent = request(token, method, params, **headers)
    return client.post(ENDPOINT, content=content, headers=sent)


def call_tool(
    client: TestClient, token: str | None, name: str, arguments: dict[str, Any] | None = None
) -> httpx.Response:
    return call(client, token, "tools/call", {"name": name, "arguments": arguments or {}})


async def call_tool_at_once(
    client: httpx.AsyncClient, token: str | None, name: str, arguments: dict[str, Any] | None = None
) -> httpx.Response:
    """``call_tool`` on an ASGI client, for requests sent at the same time on one event loop."""
    content, sent = request(token, "tools/call", {"name": name, "arguments": arguments or {}})
    return await client.post(ENDPOINT, content=content, headers=sent)


def result_of(response: httpx.Response) -> dict[str, Any]:
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()["result"]
    return result


def structured(response: httpx.Response) -> dict[str, Any]:
    """The result of a tool call that succeeded."""
    result = result_of(response)
    assert result["isError"] is False, result
    content: dict[str, Any] = result["structuredContent"]
    return content


def tool_error(response: httpx.Response) -> str:
    """The text of a tool call's error result."""
    result = result_of(response)
    assert result["isError"] is True, result
    [block] = result["content"]
    text: str = block["text"]
    return text


def challenged_scopes(response: httpx.Response) -> str:
    """The scopes a 403 ``insufficient_scope`` challenge asks for."""
    assert response.status_code == 403, response.text
    challenge = response.headers["www-authenticate"]
    assert challenge.startswith('Bearer error="insufficient_scope", scope="'), challenge
    return challenge.split('scope="')[1].split('"')[0]
