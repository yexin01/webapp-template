"""Wiring for the MCP module (DEC-016): nothing is mounted unless MCP_ENABLED is true."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from app.kernel.application.rate_limit import RateLimiter
from app.kernel.errors import DomainError, NotConfiguredError, ProviderRejectedError
from app.kernel.http.agent_resources import AgentPrompt, AgentResource, validate_agent_resources
from app.kernel.http.agent_tools import AgentAuth, AgentTool, validate_agent_tools
from app.kernel.infrastructure.config import CoreSettings
from app.kernel.infrastructure.db import read_only_transactions
from app.kernel.infrastructure.observability import report_server_error
from app.kernel.wiring import Contribution
from app.modules.mcp.routes import LIST_ORGANIZATIONS, build_router
from app.modules.mcp.service import ServerInfo
from app.modules.mcp.settings import McpSettings, mcp_resource

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class McpModule:
    contribution: Contribution
    # The resource URL to register in Clerk (``mcp_resource``); None while MCP is off.
    resource: str | None
    # The authentication the endpoint was built with, so a route manifest can tell its routes apart (TEN-02); None
    # while MCP is off.
    auth: AgentAuth | None = None


def build_mcp(
    core: CoreSettings,
    settings: McpSettings,
    rate_limiter: RateLimiter,
    *,
    agent_auth: Callable[[str, int], AgentAuth],
    tools: Sequence[AgentTool],
    authorization_server: str | None,
    server: ServerInfo,
    resources: Sequence[AgentResource] = (),
    prompts: Sequence[AgentPrompt] = (),
) -> McpModule:
    """The MCP module over the tools, resources and prompts the other modules contribute.

    They are checked even while MCP is off, so a module whose tool, resource or prompt breaks a rule
    (``agent_tool_problems``, ``agent_resource_problems``, ``agent_prompt_problems``) fails every test run, not the
    first deployment that turns MCP on. While it is off, the contribution is
    empty: no route, and ``agent_auth`` is not called, so no access-token verifier or key set is built.
    ``agent_auth(resource, max_lifetime_seconds)`` gives the identity module's authentication for tokens issued
    for that resource, refusing one that lives longer (``MCP_ACCESS_TOKEN_MAX_LIFETIME_SECONDS``).
    """
    validate_agent_tools([*tools, LIST_ORGANIZATIONS])
    validate_agent_resources(resources, prompts)
    if not settings.mcp_enabled:
        return McpModule(Contribution(), resource=None)
    resource = mcp_resource(core)
    auth = agent_auth(resource, settings.mcp_access_token_max_lifetime_seconds)
    router = build_router(
        resource=resource,
        auth=auth,
        tools=tools,
        resources=resources,
        prompts=prompts,
        rate_limiter=rate_limiter,
        requests_per_minute=settings.mcp_requests_per_user_per_minute,
        # As many at once as the request transactions admit, waiting as long for a place (request_scope.py).
        admitted_requests=core.database_pool_max_size,
        admission_wait_seconds=core.database_connect_timeout_seconds,
        server=server,
        authorization_server=authorization_server,
        on_server_error=report_tool_server_error,
        # Each tool, resource and prompt runs with its transactions read-only, so one whose use case writes fails
        # (decided by the owner on 2026-12-12, DEC-016).
        read_only=read_only_transactions,
    )
    return McpModule(Contribution(routers=[router]), resource=resource, auth=auth)


def report_tool_server_error(exc: DomainError) -> None:
    """A 5xx error that a tool, a resource or a prompt met, logged and reported as the API's error handler does one
    (``problem.py``).

    The MCP client gets it as a tool error or a JSON-RPC error, so that handler never sees it: without this, a failing
    dependency behind a tool would leave no trace.
    """
    cause = type(exc.__cause__).__name__ if exc.__cause__ is not None else None
    logger.warning("dependency_or_configuration_error", extra={"code": exc.code, "cause_type": cause})
    unset = isinstance(exc, NotConfiguredError) and not isinstance(exc, ProviderRejectedError)
    report_server_error(exc, level="warning" if unset else "error")
