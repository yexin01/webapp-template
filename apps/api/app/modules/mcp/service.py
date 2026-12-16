"""MCP results, shaped from plain data (DEC-016).

Framework-free: ``routes.py`` passes in what the tools return and the token's grant. A 2026-07-28 result
carries ``resultType``, the server's identity in ``_meta`` and, for ``server/discover`` and ``tools/list``,
the caching hints; a legacy revision's results have the shapes that revision defines. Whatever a tool
returns is sanitized and held to a size before it reaches a model's context.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from app.kernel.errors import NotFoundError
from app.kernel.tenancy import ContextKind, TenantContext
from app.modules.mcp.domain import (
    INVALID_PARAMS,
    MAX_RESULT_BYTES,
    META,
    META_SERVER_INFO,
    MODERN_VERSION,
    SUPPORTED_VERSIONS,
    Era,
    ProtocolError,
    RequestId,
    era_of,
    json_size,
    sanitize,
    to_json,
)

# Every caller is offered the same tools, whatever their token, so the list may be cached and shared.
CACHE_TTL_MS = 300_000
CACHE_SCOPE = "public"
# As many as the API's validation problem (422) lists.
MAX_ARGUMENT_ERRORS = 20
_MAX_LOCATION_PART = 64


@dataclass(frozen=True, slots=True)
class ServerInfo:
    """How the server names itself (MCP's ``Implementation``): display and debugging only, never trusted."""

    name: str
    version: str

    def as_json(self) -> dict[str, str]:
        return {"name": self.name, "version": self.version}


def complete(result: dict[str, Any], version: str, server: ServerInfo, *, cacheable: bool = False) -> dict[str, Any]:
    """A result under ``version``. 2026-07-28 adds ``resultType: "complete"``, the server's identity in ``_meta``
    and, for a cacheable result, ``ttlMs`` and ``cacheScope``; a legacy result is returned as it is."""
    if era_of(version) is Era.LEGACY:
        return result
    shaped = {"resultType": "complete", **result, META: {META_SERVER_INFO: server.as_json()}}
    if cacheable:
        shaped |= {"ttlMs": CACHE_TTL_MS, "cacheScope": CACHE_SCOPE}
    return shaped


def discover(server: ServerInfo) -> dict[str, Any]:
    """``server/discover``: every version served, legacy ones included (a client may open with ``initialize``)."""
    return complete(
        {"supportedVersions": list(SUPPORTED_VERSIONS), "capabilities": {"tools": {}}},
        MODERN_VERSION,
        server,
        cacheable=True,
    )


def initialize(version: str, server: ServerInfo) -> dict[str, Any]:
    """A legacy client's ``initialize``, answered with the negotiated version. No session is opened: the next
    requests carry their version in ``MCP-Protocol-Version`` and are served on their own."""
    return {"protocolVersion": version, "capabilities": {"tools": {}}, "serverInfo": server.as_json()}


def tools_list(
    descriptors: Sequence[Mapping[str, Any]],
    params: Mapping[str, Any],
    version: str,
    server: ServerInfo,
    request_id: RequestId | None,
) -> dict[str, Any]:
    """``tools/list``: every tool on one page. A cursor was never issued, so one is invalid (-32602)."""
    if params.get("cursor") is not None:
        raise ProtocolError(
            INVALID_PARAMS, "Invalid params: every tool is on one page, so no cursor is valid.", request_id=request_id
        )
    return complete({"tools": [dict(d) for d in descriptors]}, version, server, cacheable=True)


def tool_output(structured: Mapping[str, Any], version: str, server: ServerInfo) -> dict[str, Any]:
    """A tool's output as ``structuredContent``, and the same JSON in a text block for clients that read only
    text (the tools specification asks for both). Sanitized first; over ``MAX_RESULT_BYTES`` it becomes a tool
    error that says so, never a result cut short."""
    clean = sanitize(dict(structured))
    if json_size(clean) > MAX_RESULT_BYTES:
        return tool_error(
            f"The result is larger than {MAX_RESULT_BYTES} bytes. Ask for less, for example a smaller page.",
            version,
            server,
        )
    content = [{"type": "text", "text": to_json(clean)}]
    return complete({"content": content, "structuredContent": clean, "isError": False}, version, server)


def tool_error(text: str, version: str, server: ServerInfo) -> dict[str, Any]:
    """A tool execution error (``isError``), which a model may correct and retry."""
    return complete({"content": [{"type": "text", "text": sanitize(text)}], "isError": True}, version, server)


def invalid_arguments_text(errors: Sequence[tuple[Sequence[str | int], str]]) -> str:
    """The text of a tool error for arguments that the tool's input model refuses: each field, by its location,
    and the kind of error, at most ``MAX_ARGUMENT_ERRORS`` of them. Never a value, not even one a validation
    message would quote: the client holds the input schema for the rest."""
    shown = [f"{_location(location)}: {kind}" for location, kind in errors[:MAX_ARGUMENT_ERRORS]]
    more = f"; and {len(errors) - MAX_ARGUMENT_ERRORS} more" if len(errors) > MAX_ARGUMENT_ERRORS else ""
    return "Invalid arguments (see the tool's inputSchema): " + "; ".join(shown) + more + "."


def _location(location: Sequence[str | int]) -> str:
    return ".".join(str(part)[:_MAX_LOCATION_PART] for part in location) or "(the arguments)"


def list_organizations(granted: Iterable[str], resolve: Callable[[str], TenantContext]) -> list[dict[str, str]]:
    """The organizations of the grant in which the user is a member, with their role, sorted by ID.

    ``resolve`` checks one organization against the membership mirror (DEC-009) and raises ``NotFoundError``
    for one the user is not in, which is left out. The grant names organizations; only membership gives a role.
    """
    found = []
    for org in sorted(set(granted)):
        try:
            ctx = resolve(org)
        except NotFoundError:
            continue
        if ctx.kind is not ContextKind.ORGANIZATION or ctx.external_org_id != org or ctx.role is None:
            raise RuntimeError("The organization resolver answered with another context than the one asked for.")
        found.append({"org_id": org, "role": ctx.role.value})
    return found
