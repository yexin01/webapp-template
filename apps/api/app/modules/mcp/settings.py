"""MCP configuration (DEC-016)."""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.kernel.infrastructure.config import AppEnv, CoreSettings, canonical_resource, http_origin

# The MCP endpoint's path under APP_BASE_URL: the API's prefix and the route's own path, which a settings file
# may not import (tests/unit/test_mcp_routes.py ties the three).
MCP_RESOURCE_PATH = "/api/v1/mcp"


class McpSettings(BaseModel):
    # Off by default, and nothing is mounted while it is. Before turning it on (DEC-016): the session verifier
    # refuses Clerk's other token types (AUTH-01), and the web app's @clerk/backend is 3.28.0 or later before
    # CIMD or dynamic client registration is turned on in Clerk (GHSA-wpqf-h9rq-rg73).
    mcp_enabled: bool = False
    # Requests to the MCP endpoint one user may send per minute. A limit of its own: they are not counted as
    # writes (WRITES_PER_USER_PER_MINUTE), although every one is a POST.
    mcp_requests_per_user_per_minute: int = Field(default=60, ge=1, le=600)
    # The longest an access token may live, exp minus iat, in seconds; a longer-lived one is refused (cause
    # lifetime_exceeded). Tokens are verified offline, so a revoked consent or a banned user is refused only once the
    # token expires: this bounds that window (a deleted user is refused once user.deleted is processed, AUTH-07). A
    # day by default and at most (decided by the owner on
    # 2026-12-12, DEC-016). Clerk documents that its OAuth access tokens expire after a day and names no setting to
    # change that (NOT VERIFIED against an instance), so keep the default with Clerk: a lower value refuses every
    # token it issues. At least a minute, a bound against a mistyped value such as 0.
    mcp_access_token_max_lifetime_seconds: int = Field(default=86_400, ge=60, le=86_400)


def mcp_resource(core: CoreSettings) -> str:
    """The MCP endpoint's resource URL (RFC 8707): APP_BASE_URL and ``/api/v1/mcp``, in canonical form.

    Register exactly this value in Clerk as the MCP server's resource: an access token is accepted only if
    one of its audiences names it.
    """
    return canonical_resource(f"{core.app_base_url}{MCP_RESOURCE_PATH}")


def mcp_problems(
    s: McpSettings, core: CoreSettings, *, clerk_issuer: str | None, clerk_audience: str | None
) -> list[str]:
    """What stops MCP from being turned on: nothing while it is off."""
    if not s.mcp_enabled:
        return []
    problems: list[str] = []
    if clerk_issuer is None and core.app_env is not AppEnv.TEST:
        problems.append(
            "MCP_ENABLED needs Clerk, which issues the access tokens: set NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY"
        )
    # An APP_BASE_URL that is no origin is core_problems' to report: no resource can be derived from it.
    if clerk_audience and http_origin(core.app_base_url) is not None:
        try:
            same = canonical_resource(clerk_audience) == mcp_resource(core)
        except ValueError:  # an audience that is no resource URL names no resource, this one included
            same = False
        if same:
            problems.append(
                "CLERK_AUDIENCE must not be the MCP resource (APP_BASE_URL/api/v1/mcp): session tokens and the "
                "access tokens of MCP clients need audiences of their own"
            )
    return problems
