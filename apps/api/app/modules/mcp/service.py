"""MCP results, shaped from plain data (DEC-016).

Framework-free: ``routes.py`` passes in what the tools, resources and prompts return and the token's grant. A
2026-07-28 result carries ``resultType``, the server's identity in ``_meta`` and, but for a tool call and a
prompt, the caching hints: a list every caller is given alike may be shared, what a caller alone may read may
not. A legacy revision's results have the shapes that revision defines. Whatever a module returns is cleaned of
what hides text and held to a size before it reaches a model's context.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from app.kernel.errors import NotFoundError
from app.kernel.pagination import DEFAULT_PAGE_SIZE, PageCursor
from app.kernel.tenancy import ContextKind, TenantContext
from app.kernel.text import one_line, shows_something, visible
from app.modules.mcp.domain import (
    INVALID_PARAMS,
    MAX_RESULT_BYTES,
    META,
    META_SERVER_INFO,
    MODERN_VERSION,
    SUPPORTED_VERSIONS,
    Era,
    ListPosition,
    ProtocolError,
    RequestId,
    ResourceRef,
    cut,
    encode_position,
    era_of,
    json_size,
    resource_uri,
    sanitize,
    to_json,
)

# Every caller is offered the same tools, templates and prompts, whatever their token, so those lists may be cached
# and shared.
CACHE_TTL_MS = 300_000
CACHE_SCOPE = "public"
# What a caller alone may read (the resource list and a resource) is stale at once, and no one else's to be given.
PRIVATE_TTL_MS = 0
PRIVATE_SCOPE = "private"
# What the server declares it offers: no subscription and no change notice.
CAPABILITIES: Mapping[str, Mapping[str, Any]] = {"tools": {}, "resources": {}, "prompts": {}}
# As many as the API's validation problem (422) lists.
MAX_ARGUMENT_ERRORS = 20
_MAX_LOCATION_PART = 64
# A page of the resource list, and the most times one request asks a module for records of one kind in one context:
# a token may grant many organizations, most with nothing to list, and the cursor goes on where a page stops.
LIST_PAGE_SIZE = DEFAULT_PAGE_SIZE
MAX_LIST_CALLS = 12
MAX_NAME_LENGTH = 200
NO_NAME = "(no name)"
NO_TEXT = "[There is no text here.]"
CUT_NOTE = "\n\n[The text is cut here: it is longer than this server returns.]"


@dataclass(frozen=True, slots=True)
class ServerInfo:
    """How the server names itself (MCP's ``Implementation``): display and debugging only, never trusted."""

    name: str
    version: str

    def as_json(self) -> dict[str, str]:
        return {"name": self.name, "version": self.version}


def complete(
    result: dict[str, Any], version: str, server: ServerInfo, *, cacheable: bool = False, private: bool = False
) -> dict[str, Any]:
    """A result under ``version``. 2026-07-28 adds ``resultType: "complete"``, the server's identity in ``_meta``
    and, for a result that every caller is given (``cacheable``) or that only this caller may be given
    (``private``), ``ttlMs`` and ``cacheScope``; a legacy result is returned as it is."""
    if era_of(version) is Era.LEGACY:
        return result
    shaped = {"resultType": "complete", **result, META: {META_SERVER_INFO: server.as_json()}}
    if private:
        shaped |= {"ttlMs": PRIVATE_TTL_MS, "cacheScope": PRIVATE_SCOPE}
    elif cacheable:
        shaped |= {"ttlMs": CACHE_TTL_MS, "cacheScope": CACHE_SCOPE}
    return shaped


def discover(server: ServerInfo) -> dict[str, Any]:
    """``server/discover``: every version served, legacy ones included (a client may open with ``initialize``)."""
    return complete(
        {"supportedVersions": list(SUPPORTED_VERSIONS), "capabilities": CAPABILITIES},
        MODERN_VERSION,
        server,
        cacheable=True,
    )


def initialize(version: str, server: ServerInfo) -> dict[str, Any]:
    """A legacy client's ``initialize``, answered with the negotiated version. No session is opened: the next
    requests carry their version in ``MCP-Protocol-Version`` and are served on their own."""
    return {"protocolVersion": version, "capabilities": CAPABILITIES, "serverInfo": server.as_json()}


def tools_list(
    descriptors: Sequence[Mapping[str, Any]],
    params: Mapping[str, Any],
    version: str,
    server: ServerInfo,
    request_id: RequestId | None,
) -> dict[str, Any]:
    """``tools/list``: every tool on one page. A cursor was never issued, so one is invalid (-32602)."""
    _on_one_page(params, "tool", request_id)
    return complete({"tools": [dict(d) for d in descriptors]}, version, server, cacheable=True)


def prompts_list(
    descriptors: Sequence[Mapping[str, Any]],
    params: Mapping[str, Any],
    version: str,
    server: ServerInfo,
    request_id: RequestId | None,
) -> dict[str, Any]:
    """``prompts/list``: every prompt on one page, as ``tools/list`` lists the tools."""
    _on_one_page(params, "prompt", request_id)
    return complete({"prompts": [dict(d) for d in descriptors]}, version, server, cacheable=True)


def templates_list(
    kinds: Sequence[ResourceKind],
    params: Mapping[str, Any],
    version: str,
    server: ServerInfo,
    request_id: RequestId | None,
) -> dict[str, Any]:
    """``resources/templates/list``: for each kind, the URIs of your own records and of an organization's."""
    _on_one_page(params, "resource template", request_id)
    templates = []
    for kind in kinds:
        title = kind.title
        templates += [
            {
                "uriTemplate": f"app://{kind.kind}/{{id}}",
                "name": kind.name,
                "title": title,
                "description": f"{kind.description} Your own, by its id.",
                "mimeType": kind.mime_type,
            },
            {
                "uriTemplate": f"app://orgs/{{org_id}}/{kind.kind}/{{id}}",
                "name": f"organization_{kind.name}",
                "title": f"Organization {title[:1].lower()}{title[1:]}",
                "description": f"{kind.description} An organization's, by the organization's id and its own.",
                "mimeType": kind.mime_type,
            },
        ]
    return complete({"resourceTemplates": templates}, version, server, cacheable=True)


def _on_one_page(params: Mapping[str, Any], what: str, request_id: RequestId | None) -> None:
    if params.get("cursor") is not None:
        message = f"Invalid params: every {what} is on one page, so no cursor is valid."
        raise ProtocolError(INVALID_PARAMS, message, request_id=request_id)


@dataclass(frozen=True, slots=True)
class ResourceKind:
    """What a result needs of one kind of resource; its requirement, list and read stay with ``routes.py``."""

    kind: str
    name: str
    title: str
    description: str
    mime_type: str


def list_resources(
    kinds: Sequence[ResourceKind],
    organizations: Sequence[str],
    position: ListPosition | None,
    *,
    resolve: Callable[[str | None], TenantContext | None],
    entries: Callable[[TenantContext, str, int, PageCursor | None], Sequence[tuple[UUID, str, datetime]]],
    request_id: RequestId | None,
) -> tuple[list[dict[str, str]], str | None]:
    """A page of the resource list, and the cursor of the next one, if the list goes on.

    The list walks the caller's own records, then each of ``organizations``, and in each the ``kinds`` in turn,
    newest first: ``resolve(org)`` gives a context, or None for an organization the user is not in, which is left
    out; ``entries`` gives ``(record ID, name, created_at)`` after a position (none for a role that may not read).
    A request asks ``entries`` at most ``MAX_LIST_CALLS`` times, so a page may be short, or empty, while the list
    goes on. A ``position`` outside what the caller may list (-32602) was not issued for it.
    """
    contexts: list[str | None] = [None, *organizations]
    names = [kind.kind for kind in kinds]
    if position is not None and (position.org_id not in contexts or position.kind not in names):
        raise ProtocolError(INVALID_PARAMS, "Invalid params: the cursor is not this server's.", request_id=request_id)
    if not kinds:
        return [], None
    first = (0, 0) if position is None else (contexts.index(position.org_id), names.index(position.kind))
    listed: list[dict[str, str]] = []
    calls = 0
    for c, org in enumerate(contexts[first[0] :], start=first[0]):
        ctx: TenantContext | None = None
        for k in range(first[1] if c == first[0] else 0, len(kinds)):
            after = position.after if position is not None and (c, k) == first else None
            if len(listed) == LIST_PAGE_SIZE or calls == MAX_LIST_CALLS:
                return listed, encode_position(ListPosition(org, names[k], after))
            calls += 1
            if ctx is None and (ctx := resolve(org)) is None:
                break
            room = LIST_PAGE_SIZE - len(listed)
            found = entries(ctx, names[k], room + 1, after)  # one more tells whether the kind goes on
            listed += [_entry(kinds[k], org, record_id, name) for record_id, name, _ in found[:room]]
            if len(found) > room:
                record_id, _, created_at = found[room - 1]
                return listed, encode_position(ListPosition(org, names[k], PageCursor(created_at, record_id)))
    return listed, None


def _entry(kind: ResourceKind, org: str | None, record_id: UUID, name: str) -> dict[str, str]:
    owner = "yours" if org is None else f"of organization {org}"
    return {
        "uri": resource_uri(ResourceRef(kind.kind, record_id, org)),
        "name": one_line(name, MAX_NAME_LENGTH) or NO_NAME,
        "description": f"{kind.title}, {owner}." if org is None else f"{kind.title} {owner}.",
        "mimeType": kind.mime_type,
    }


def resources_list_result(
    listed: Sequence[Mapping[str, str]], next_cursor: str | None, version: str, server: ServerInfo
) -> dict[str, Any]:
    result: dict[str, Any] = {"resources": sanitize([dict(entry) for entry in listed])}
    if next_cursor is not None:
        result["nextCursor"] = next_cursor
    return complete(result, version, server, private=True)


@dataclass(frozen=True, slots=True)
class Found:
    """What a resource's read gave, and how the result names it."""

    uri: str
    mime_type: str
    value: str | Mapping[str, Any]
    truncated: bool = False


def cut_to_size(text: str, truncated: bool, room: int) -> str:
    """``text`` as it is, if it was not cut before and takes at most ``room`` bytes as JSON; else its longest
    beginning that does, with ``CUT_NOTE`` saying that something was left out."""
    if not truncated and json_size(text) <= room:
        return text
    low, high = 0, min(len(text), room)  # a character takes at least one byte
    while low < high:
        middle = (low + high + 1) // 2
        low, high = (middle, high) if json_size(cut(text, middle) + CUT_NOTE) <= room else (low, middle - 1)
    return cut(text, low) + CUT_NOTE


def _contents(found: Found, room: int) -> dict[str, str] | None:
    """One resource's contents, its text at most ``room`` bytes as JSON: a text is cleaned and cut to fit, and an
    object is cleaned and sent whole, or not at all (None), since half a JSON object is none."""
    if isinstance(found.value, str):
        text = visible(found.value)
        text = cut_to_size(text if shows_something(text) else NO_TEXT, found.truncated, room)
    else:
        text = to_json(sanitize(dict(found.value)))
        if json_size(text) > room:
            return None
    return {"uri": found.uri, "mimeType": found.mime_type, "text": text}


def read_result(found: Found, version: str, server: ServerInfo) -> dict[str, Any] | None:
    """``resources/read``: the record's contents, within ``MAX_RESULT_BYTES``; None for an object too large."""

    def wrap(contents: dict[str, str]) -> dict[str, Any]:
        return complete({"contents": [contents]}, version, server, private=True)

    # What the result takes besides the text, whose quotes the empty string holds.
    room = MAX_RESULT_BYTES - json_size(wrap({"uri": found.uri, "mimeType": found.mime_type, "text": ""})) + 2
    contents = _contents(found, room)
    return None if contents is None else wrap(contents)


def prompt_result(
    description: str, text: str, attached: Sequence[Found], version: str, server: ServerInfo
) -> dict[str, Any] | None:
    """``prompts/get``: the prompt's text, then each attached record as its resource, within ``MAX_RESULT_BYTES``
    (the records share what the text leaves). None when no result can be: an attached object too large, or a text
    that leaves too little for what is attached, or is itself over the bound."""
    first = {"role": "user", "content": {"type": "text", "text": sanitize(text)}}

    def wrap(contents: Sequence[dict[str, str]]) -> dict[str, Any]:
        messages = [first, *({"role": "user", "content": {"type": "resource", "resource": c}} for c in contents)]
        return complete({"description": sanitize(description), "messages": messages}, version, server)

    empty = [{"uri": f.uri, "mimeType": f.mime_type, "text": ""} for f in attached]
    room = (MAX_RESULT_BYTES - json_size(wrap(empty))) // max(1, len(attached)) + 2
    contents = [_contents(found, room) for found in attached]
    if any(c is None for c in contents):
        return None
    result = wrap([c for c in contents if c is not None])
    return result if json_size(result) <= MAX_RESULT_BYTES else None  # the whole, whatever it is made of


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


def invalid_arguments_text(
    errors: Sequence[tuple[Sequence[str | int], str]], *, see: str = "the tool's inputSchema"
) -> str:
    """The text of a tool error for arguments that the tool's input model refuses: each field, by its location,
    and the kind of error, at most ``MAX_ARGUMENT_ERRORS`` of them. Never a value, not even one a validation
    message would quote: the client holds the input schema (``see``) for the rest."""
    shown = [f"{_location(location)}: {kind}" for location, kind in errors[:MAX_ARGUMENT_ERRORS]]
    more = f"; and {len(errors) - MAX_ARGUMENT_ERRORS} more" if len(errors) > MAX_ARGUMENT_ERRORS else ""
    return f"Invalid arguments (see {see}): " + "; ".join(shown) + more + "."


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
