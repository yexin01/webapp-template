"""Resources and prompts over the MCP endpoint (AGT-09, AGT-10): ``app.modules.mcp.routes`` and ``service``, with fake
modules behind them.

The identity module is the fake of ``test_mcp_routes.py``; the modules' records live in a dictionary, and their list
and read authorize as a use case does. The URIs, the cursor and the protocol rules are in ``test_mcp_protocol.py``,
and the endpoint composed with the real modules and database in ``tests/integration/test_mcp_resources.py``.

Evidence: mocked. No MCP client or Clerk instance took part.
"""

from __future__ import annotations

import base64
import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

import httpx
import pytest
from pydantic import Field

from app.kernel.application.rate_limit import RateLimiter
from app.kernel.authorization import ADMIN_ONLY, ALL_ROLES, Permission, authorize
from app.kernel.errors import DependencyUnavailableError, NotFoundError
from app.kernel.http.agent_resources import (
    AgentPrompt,
    AgentResource,
    Attached,
    PromptText,
    ResourceContent,
    ResourceEntry,
)
from app.kernel.http.schemas import StrictInput
from app.kernel.infrastructure.observability import JsonFormatter
from app.kernel.pagination import PageCursor
from app.kernel.tenancy import ContextKind, Role, TenantContext
from app.modules.mcp import module as mcp_module
from app.modules.mcp import service
from app.modules.mcp.domain import (
    INTERNAL_ERROR,
    INVALID_PARAMS,
    MAX_RESULT_BYTES,
    RESOURCE_NOT_FOUND,
    ListPosition,
    encode_position,
)
from app.modules.mcp.module import McpModule, build_mcp
from app.modules.mcp.settings import McpSettings
from tests.conftest import make_settings
from tests.frozen_clock import FrozenClock
from tests.unit.test_mcp_routes import (
    ALICE,
    BOB,
    ISSUER,
    SERVER,
    Agents,
    Counters,
    Endpoint,
    client_for,
    modern,
    result_of,
)

WIDGET_READ = Permission("widget:read", personal=True, org_roles=ALL_ROLES)
NOTE_READ = Permission("note:read", personal=True, org_roles=ADMIN_ONLY)
NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
ALL_SCOPES = ("widget:read", "note:read", "user:org:read")
ORGS = ("org_a", "org_b")
# Values that must reach no log line.
NAME_CANARY = "name-canary-41cc"
TEXT_CANARY = "text-canary-9a0d"
CAUSE_CANARY = "cause-canary-d2e7"


def record_id(name: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"record:{name}")


@dataclass(frozen=True)
class Record:
    name: str
    text: str
    created_at: datetime

    @property
    def id(self) -> UUID:
        return record_id(self.name)


@dataclass
class Shelf:
    """The records of two fake modules, by kind and by owner: a user's ID for personal ones, an organization's."""

    records: dict[tuple[str, str], list[Record]] = field(default_factory=dict)
    calls: list[tuple[str, str | None]] = field(default_factory=list)  # each list call: its kind and organization
    truncated: set[str] = field(default_factory=set)  # names whose text the module left some out of
    broken: set[str] = field(default_factory=set)  # names whose read fails for a dependency
    _made: int = 0

    def add(self, kind: str, owner: str, name: str, text: str = "Some text.") -> Record:
        self._made += 1
        record = Record(name, text, NOW + timedelta(seconds=self._made))
        self.records.setdefault((kind, owner), []).append(record)
        return record

    def mine(self, ctx: TenantContext, kind: str) -> list[Record]:
        owner = ctx.external_org_id if ctx.kind is ContextKind.ORGANIZATION else ctx.external_user_id
        assert owner is not None
        return sorted(self.records.get((kind, owner), []), key=lambda r: (r.created_at, r.id), reverse=True)

    def resource(self, kind: str, permission: Permission, mime_type: str = "text/plain") -> AgentResource:
        def entries(ctx: TenantContext, limit: int, after: PageCursor | None) -> list[ResourceEntry]:
            authorize(ctx, permission)
            self.calls.append((kind, ctx.external_org_id))
            found = [
                r for r in self.mine(ctx, kind) if after is None or (r.created_at, r.id) < (after.created_at, after.id)
            ]
            return [ResourceEntry(r.id, r.name, r.created_at) for r in found[:limit]]

        def read(ctx: TenantContext, wanted: UUID) -> ResourceContent:
            authorize(ctx, permission)
            for r in self.mine(ctx, kind):
                if r.id == wanted:
                    if r.name in self.broken:
                        raise DependencyUnavailableError("The records are away.") from RuntimeError(CAUSE_CANARY)
                    value: str | dict[str, Any] = (
                        r.text if mime_type == "text/plain" else {"name": r.name, "text": r.text}
                    )
                    return ResourceContent(value, truncated=r.name in self.truncated)
            raise NotFoundError()

        name = kind.removesuffix("s")
        return AgentResource(
            kind=kind,
            name=name,
            title=name.capitalize(),
            description=f"One {name}.",
            mime_type=mime_type,
            requirement=permission,
            entries=entries,
            read=read,
        )


class AboutWidget(StrictInput):
    widget_id: UUID = Field(description="The widget to summarize")
    org_id: str | None = Field(default=None, max_length=80, description="Its organization")


ABOUT_TEXT = "Summarize the widget in the attached resource."


class AboutNote(StrictInput):
    note_id: UUID


class NoteOrg(StrictInput):
    org_id: str | None = Field(default=None, max_length=80)


def about_widget(args: AboutWidget) -> PromptText:
    return PromptText(ABOUT_TEXT, (Attached("widgets", args.widget_id),))


ABOUT = AgentPrompt(
    name="summarize_widget",
    title="Summarize a widget",
    description="A short summary of one widget.",
    input=AboutWidget,
    requirement=WIDGET_READ,
    render=about_widget,
    attaches=("widgets",),
)


@pytest.fixture
def shelf() -> Shelf:
    return Shelf()


def build(shelf: Shelf, agents: Agents, *, prompts: tuple[AgentPrompt, ...] = (ABOUT,)) -> McpModule:
    resources = [shelf.resource("widgets", WIDGET_READ, "application/json"), shelf.resource("notes", NOTE_READ)]
    return build_mcp(
        make_settings(),
        McpSettings(mcp_enabled=True),
        RateLimiter(Counters(), FrozenClock()),  # type: ignore[arg-type]
        agent_auth=lambda _resource, _lifetime: agents.auth(),
        tools=[],
        resources=resources,
        prompts=prompts,
        authorization_server=ISSUER,
        server=SERVER,
    )


@pytest.fixture
def make_endpoint(shelf: Shelf) -> Callable[..., Endpoint]:
    def factory(**options: Any) -> Endpoint:
        agents = Agents()
        module = build(shelf, agents, **options)
        counters = Counters()
        token = agents.issue(scopes=ALL_SCOPES, orgs=ORGS)
        return Endpoint(client_for(module), agents, FrozenClock(), counters, module, token=token)

    return factory


@pytest.fixture
def mcp(make_endpoint: Callable[..., Endpoint]) -> Endpoint:
    return make_endpoint()


def member(mcp: Endpoint, org: str, role: Role = Role.MEMBER, user: str = ALICE) -> None:
    mcp.agents.memberships[(user, org)] = role


def listed(mcp: Endpoint, *, token: str | None = None) -> list[dict[str, Any]]:
    """Every resource of every page, followed to the end."""
    found: list[dict[str, Any]] = []
    params: dict[str, Any] = {}
    for _ in range(100):
        result = result_of(mcp.call("resources/list", params, token=token))
        found += result["resources"]
        if "nextCursor" not in result:
            return found
        params = {"cursor": result["nextCursor"]}
    raise AssertionError("the list did not end")


def read(mcp: Endpoint, uri: Any, *, token: str | None = None) -> httpx.Response:
    return mcp.call("resources/read", {"uri": uri}, token=token)


def contents(response: httpx.Response) -> dict[str, Any]:
    result = result_of(response)
    [found] = result["contents"]
    return found


def rpc_error(response: httpx.Response, status: int, code: int) -> str:
    assert response.status_code == status, response.text
    error = response.json()["error"]
    assert error["code"] == code, error
    assert set(error) == {"code", "message"}
    return str(error["message"])


NOT_FOUND = "Resource not found."


# -- Capabilities and templates ----------------------------------------------------------------------------------


def test_the_server_declares_tools_resources_and_prompts_and_nothing_it_pushes(mcp: Endpoint) -> None:
    capabilities = {"tools": {}, "resources": {}, "prompts": {}}
    assert result_of(mcp.call("server/discover"))["capabilities"] == capabilities
    params = {"protocolVersion": "2025-11-25", "capabilities": {}}
    opened = mcp.post({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": params})
    assert result_of(opened)["capabilities"] == capabilities


def test_each_kind_has_a_template_for_your_own_and_one_for_an_organizations(mcp: Endpoint) -> None:
    result = result_of(mcp.call("resources/templates/list", token=mcp.agents.issue(scopes=())))
    assert result["resourceTemplates"][:2] == [
        {
            "uriTemplate": "app://widgets/{id}",
            "name": "widget",
            "title": "Widget",
            "description": "One widget. Your own, by its id.",
            "mimeType": "application/json",
        },
        {
            "uriTemplate": "app://orgs/{org_id}/widgets/{id}",
            "name": "organization_widget",
            "title": "Organization widget",
            "description": "One widget. An organization's, by the organization's id and its own.",
            "mimeType": "application/json",
        },
    ]
    assert [t["name"] for t in result["resourceTemplates"]] == [
        "widget",
        "organization_widget",
        "note",
        "organization_note",
    ]
    assert (result["ttlMs"], result["cacheScope"]) == (300_000, "public")
    assert "nextCursor" not in result


@pytest.mark.parametrize("method", ["resources/templates/list", "prompts/list"])
def test_a_static_list_is_one_page_and_issued_no_cursor(mcp: Endpoint, method: str) -> None:
    for cursor in ("", "page-2"):
        rpc_error(mcp.call(method, {"cursor": cursor}), 400, INVALID_PARAMS)


# -- resources/list ----------------------------------------------------------------------------------------------


def test_the_list_names_your_records_and_your_organizations_with_their_uris(mcp: Endpoint, shelf: Shelf) -> None:
    member(mcp, "org_a", Role.ADMIN)
    member(mcp, "org_b")
    mine = shelf.add("widgets", ALICE, "Mine")
    theirs = shelf.add("widgets", BOB, "Bob's")
    in_b = shelf.add("widgets", "org_b", "In B")
    note_in_a = shelf.add("notes", "org_a", "Note in A")
    note_in_b = shelf.add("notes", "org_b", "Note in B")  # a member of org_b may not read its notes
    result = result_of(mcp.call("resources/list"))
    assert result["resources"] == [
        {
            "uri": f"app://widgets/{mine.id}",
            "name": "Mine",
            "description": "Widget, yours.",
            "mimeType": "application/json",
        },
        {
            "uri": f"app://orgs/org_a/notes/{note_in_a.id}",
            "name": "Note in A",
            "description": "Note of organization org_a.",
            "mimeType": "text/plain",
        },
        {
            "uri": f"app://orgs/org_b/widgets/{in_b.id}",
            "name": "In B",
            "description": "Widget of organization org_b.",
            "mimeType": "application/json",
        },
    ]
    assert "nextCursor" not in result
    assert (result["ttlMs"], result["cacheScope"]) == (0, "private")
    listed_uris = {entry["uri"] for entry in result["resources"]}
    assert f"app://widgets/{theirs.id}" not in listed_uris
    assert f"app://orgs/org_b/notes/{note_in_b.id}" not in listed_uris


@pytest.mark.parametrize(
    ("scopes", "kinds"),
    [((), []), (("widget:read",), ["Mine"]), (("note:read",), ["My note"]), (("user:org:read",), [])],
)
def test_the_list_holds_only_what_the_token_may_read(
    mcp: Endpoint, shelf: Shelf, scopes: tuple[str, ...], kinds: list[str]
) -> None:
    member(mcp, "org_a", Role.ADMIN)
    shelf.add("widgets", ALICE, "Mine")
    shelf.add("notes", ALICE, "My note")
    shelf.add("widgets", "org_a", "Shared")
    token = mcp.agents.issue(scopes=scopes, orgs=ORGS)
    assert [entry["name"] for entry in listed(mcp, token=token)] == kinds


def test_without_the_organizations_scope_no_organization_is_looked_up(mcp: Endpoint, shelf: Shelf) -> None:
    member(mcp, "org_a")
    shelf.add("widgets", "org_a", "Shared")
    assert listed(mcp, token=mcp.agents.issue(scopes=("widget:read",), orgs=ORGS)) == []
    assert mcp.agents.resolved == [None]  # the caller alone


def test_an_organization_not_granted_or_left_is_not_listed(mcp: Endpoint, shelf: Shelf) -> None:
    member(mcp, "org_a")
    member(mcp, "org_c")  # a member, but not granted to this client
    shelf.add("widgets", "org_a", "Shared in A")
    shelf.add("widgets", "org_b", "Shared in B")  # granted, but the user left it
    shelf.add("widgets", "org_c", "Shared in C")
    assert [entry["name"] for entry in listed(mcp)] == ["Shared in A"]
    assert "org_c" not in mcp.agents.resolved


def test_a_long_list_comes_in_pages_of_twenty_and_each_record_once(mcp: Endpoint, shelf: Shelf) -> None:
    member(mcp, "org_a", Role.ADMIN)
    expected = [shelf.add("widgets", ALICE, f"w{n:02}").name for n in range(45)][::-1]
    expected += [shelf.add("notes", "org_a", f"n{n:02}").name for n in range(25)][::-1]
    pages, params = [], {}
    while True:
        result = result_of(mcp.call("resources/list", params))
        pages.append([entry["name"] for entry in result["resources"]])
        if "nextCursor" not in result:
            break
        params = {"cursor": result["nextCursor"]}
    assert [len(page) for page in pages] == [20, 20, 20, 10]
    assert [name for page in pages for name in page] == expected


def test_a_page_asks_the_modules_a_bounded_number_of_times(mcp: Endpoint, shelf: Shelf) -> None:
    """Thirty organizations with nothing: each request stops after 12 calls, with a cursor to go on from, and the
    walk ends."""
    orgs = tuple(f"org_{n:02}" for n in range(30))
    for org in orgs:
        member(mcp, org, Role.ADMIN)
    last = shelf.add("notes", orgs[-1], "At the end")
    token = mcp.agents.issue(scopes=ALL_SCOPES, orgs=orgs)
    params: dict[str, Any] = {}
    found: list[str] = []
    requests = 0
    while requests < 20:
        requests += 1
        before = len(shelf.calls)
        result = result_of(mcp.call("resources/list", params, token=token))
        assert len(shelf.calls) - before <= service.MAX_LIST_CALLS
        found += [entry["uri"] for entry in result["resources"]]
        if "nextCursor" not in result:
            break
        params = {"cursor": result["nextCursor"]}
    assert found == [f"app://orgs/{orgs[-1]}/notes/{last.id}"]
    assert requests > 1
    assert len(shelf.calls) == 2 * 31  # each kind of each context once


def forged(position: list[Any]) -> str:
    return base64.urlsafe_b64encode(json.dumps(position).encode()).decode().rstrip("=")


@pytest.mark.parametrize(
    "cursor",
    [
        "",
        "not-a-cursor",
        forged([None, "gadgets", None]),
        forged(["org_c", "widgets", None]),  # an organization this client was not granted
        forged(["org_a", "widgets", "zzz"]),
    ],
)
def test_a_forged_cursor_is_refused(mcp: Endpoint, cursor: str) -> None:
    member(mcp, "org_a")
    member(mcp, "org_c")
    rpc_error(mcp.call("resources/list", {"cursor": cursor}), 400, INVALID_PARAMS)
    assert "org_c" not in mcp.agents.resolved


@pytest.mark.parametrize(
    ("scopes", "position"),
    [
        (("widget:read",), ListPosition("org_a", "widgets", None)),  # no organizations scope
        (("user:org:read", "widget:read"), ListPosition(None, "notes", None)),  # no scope of that kind
    ],
)
def test_a_cursor_reaches_only_what_the_token_may_read(
    mcp: Endpoint, scopes: tuple[str, ...], position: ListPosition
) -> None:
    member(mcp, "org_a", Role.ADMIN)
    token = mcp.agents.issue(scopes=scopes, orgs=ORGS)
    rpc_error(mcp.call("resources/list", {"cursor": encode_position(position)}, token=token), 400, INVALID_PARAMS)


def test_a_cursor_that_is_no_string_is_refused(mcp: Endpoint) -> None:
    for cursor in (5, ["x"], {}):
        rpc_error(mcp.call("resources/list", {"cursor": cursor}), 400, INVALID_PARAMS)


def test_names_are_cleaned_bounded_and_never_blank(mcp: Endpoint, shelf: Shelf) -> None:
    shelf.add("widgets", ALICE, "Plan\u202eA\nthe \U000e0041second")
    shelf.add("widgets", ALICE, "\u200b\u2060")
    shelf.add("widgets", ALICE, "x" * 500)
    names = [entry["name"] for entry in listed(mcp)]
    assert names == ["x" * 199 + "…", "(no name)", "PlanA the second"]


# -- resources/read ----------------------------------------------------------------------------------------------


def test_a_record_is_read_for_the_caller_alone_and_in_an_organization(mcp: Endpoint, shelf: Shelf) -> None:
    member(mcp, "org_a", Role.ADMIN)
    mine = shelf.add("widgets", ALICE, "Mine", "My widget's text.")
    note = shelf.add("notes", "org_a", "Note", "The note, for admins.")
    response = read(mcp, f"app://widgets/{mine.id}")
    assert contents(response) == {
        "uri": f"app://widgets/{mine.id}",
        "mimeType": "application/json",
        "text": '{"name":"Mine","text":"My widget\'s text."}',
    }
    result = result_of(response)
    assert (result["resultType"], result["ttlMs"], result["cacheScope"]) == ("complete", 0, "private")
    assert contents(read(mcp, f"app://orgs/org_a/notes/{note.id}"))["text"] == "The note, for admins."


def test_a_legacy_client_reads_without_the_modern_fields(mcp: Endpoint, shelf: Shelf) -> None:
    mine = shelf.add("widgets", ALICE, "Mine")
    body = {"jsonrpc": "2.0", "id": 4, "method": "resources/read", "params": {"uri": f"app://widgets/{mine.id}"}}
    response = mcp.post(body, {"MCP-Protocol-Version": "2025-06-18"})
    assert set(result_of(response)) == {"contents"}
    missing = mcp.post(
        {**body, "params": {"uri": f"app://widgets/{record_id('nothing')}"}}, {"MCP-Protocol-Version": "2025-06-18"}
    )
    assert rpc_error(missing, 200, RESOURCE_NOT_FOUND) == NOT_FOUND


@pytest.mark.parametrize(
    ("scopes", "uri", "needed"),
    [
        ((), "app://widgets/{id}", "widget:read"),
        (("note:read",), "app://widgets/{id}", "widget:read"),
        (("widget:read",), "app://orgs/org_a/widgets/{id}", "user:org:read widget:read"),
        (("user:org:read",), "app://orgs/org_a/notes/{id}", "note:read user:org:read"),
    ],
)
def test_reading_needs_the_kinds_scopes_and_the_organizations_one(
    mcp: Endpoint, scopes: tuple[str, ...], uri: str, needed: str
) -> None:
    token = mcp.agents.issue(scopes=scopes, orgs=ORGS)
    response = read(mcp, uri.format(id=record_id("any")), token=token)
    assert response.status_code == 403
    challenge = response.headers["www-authenticate"]
    assert re.search(r'scope="([^"]*)"', challenge)[1] == needed  # type: ignore[index]
    assert mcp.agents.resolved == []


def test_everything_that_is_not_yours_to_read_is_not_found_alike(mcp: Endpoint, shelf: Shelf) -> None:
    member(mcp, "org_a")  # a member, so its notes are refused by role
    member(mcp, "org_c", Role.ADMIN)  # not granted to this client
    bobs = shelf.add("widgets", BOB, "Bob's")
    in_a = shelf.add("widgets", "org_a", "In A")
    note = shelf.add("notes", "org_a", "Note in A")
    in_b = shelf.add("widgets", "org_b", "In B")
    in_c = shelf.add("widgets", "org_c", "In C")
    mine = shelf.add("widgets", ALICE, "Mine")
    uris = [
        f"app://widgets/{record_id('nothing')}",
        f"app://widgets/{bobs.id}",  # another user's
        f"app://widgets/{in_a.id}",  # an organization's, named as your own
        f"app://orgs/org_a/widgets/{mine.id}",  # your own, named as the organization's
        f"app://orgs/org_a/widgets/{in_b.id}",  # another organization's, under yours
        f"app://orgs/org_b/widgets/{in_b.id}",  # an organization you left
        f"app://orgs/org_c/widgets/{in_c.id}",  # an organization not granted
        f"app://orgs/org_a/notes/{note.id}",  # your role may not read it
        f"app://gadgets/{in_a.id}",  # no such kind
        "app://widgets/../widgets",
        "app://widgets/%2e%2e",
        "file:///etc/passwd",
        "https://example.com/app://widgets",
        "",
        "x" * 10_000,
    ]
    answers = [read(mcp, uri) for uri in uris]
    bodies = [response.json() for response in answers]
    assert [response.status_code for response in answers] == [400] * len(uris)
    assert bodies == [{"jsonrpc": "2.0", "id": 1, "error": {"code": INVALID_PARAMS, "message": NOT_FOUND}}] * len(uris)
    assert "org_c" not in mcp.agents.resolved


def test_a_member_removed_after_listing_reads_nothing_more(mcp: Endpoint, shelf: Shelf) -> None:
    member(mcp, "org_a")
    shared = shelf.add("widgets", "org_a", "Shared")
    uri = f"app://orgs/org_a/widgets/{shared.id}"
    assert [entry["uri"] for entry in listed(mcp)] == [uri]
    del mcp.agents.memberships[(ALICE, "org_a")]
    assert listed(mcp) == []
    assert rpc_error(read(mcp, uri), 400, INVALID_PARAMS) == NOT_FOUND


def test_a_uri_must_be_a_string(mcp: Endpoint) -> None:
    for params in ({}, {"uri": None}, {"uri": 5}, {"uri": ["app://widgets"]}):
        rpc_error(mcp.call("resources/read", params), 400, INVALID_PARAMS)


def test_a_long_text_is_cut_to_the_bound_and_says_so(mcp: Endpoint, shelf: Shelf) -> None:
    long = shelf.add("notes", ALICE, "Long", "é" * 100_000)
    marked = shelf.add("notes", ALICE, "Marked", "e\u0301" * 50_000)
    response = read(mcp, f"app://notes/{long.id}")
    assert len(response.content) <= MAX_RESULT_BYTES + 200  # the JSON-RPC envelope around the result
    text = contents(response)["text"]
    assert text.endswith(service.CUT_NOTE)
    body = text.removesuffix(service.CUT_NOTE)
    assert body == "é" * len(body)
    assert len(body) > 30_000
    cut = contents(read(mcp, f"app://notes/{marked.id}"))["text"].removesuffix(service.CUT_NOTE)
    assert cut.endswith("e\u0301")  # never an e parted from its accent


def test_a_text_the_module_left_some_of_out_says_so(mcp: Endpoint, shelf: Shelf) -> None:
    note = shelf.add("notes", ALICE, "Part", "The first part.")
    shelf.truncated.add("Part")
    assert contents(read(mcp, f"app://notes/{note.id}"))["text"] == "The first part." + service.CUT_NOTE


def test_a_record_with_no_text_says_so_rather_than_nothing(mcp: Endpoint, shelf: Shelf) -> None:
    blank = shelf.add("notes", ALICE, "Blank", "\u200b")
    assert contents(read(mcp, f"app://notes/{blank.id}"))["text"] == service.NO_TEXT


def test_an_object_larger_than_the_bound_is_an_error_not_half_an_object(mcp: Endpoint, shelf: Shelf) -> None:
    big = shelf.add("widgets", ALICE, "Big", "y" * MAX_RESULT_BYTES)
    assert "larger" in rpc_error(read(mcp, f"app://widgets/{big.id}"), 500, INTERNAL_ERROR)


def test_hidden_characters_do_not_reach_the_model(mcp: Endpoint, shelf: Shelf) -> None:
    hidden = "Safe\u202e text\u200b \U000e0049\U000e0047and\u0007 more"
    note = shelf.add("notes", ALICE, "Hidden", hidden)
    widget = shelf.add("widgets", ALICE, "H\u202eidden", hidden)
    assert contents(read(mcp, f"app://notes/{note.id}"))["text"] == "Safe text and more"
    value = json.loads(contents(read(mcp, f"app://widgets/{widget.id}"))["text"])
    assert value == {"name": "Hidden", "text": "Safe text and more"}


def test_a_dependency_that_fails_is_an_internal_error_and_reported(
    mcp: Endpoint, shelf: Shelf, monkeypatch: pytest.MonkeyPatch
) -> None:
    reported: list[str] = []
    monkeypatch.setattr(mcp_module, "report_server_error", lambda exc, *, level: reported.append(exc.code))
    note = shelf.add("notes", ALICE, "Away")
    shelf.broken.add("Away")
    message = rpc_error(read(mcp, f"app://notes/{note.id}"), 500, INTERNAL_ERROR)
    assert message == "DEPENDENCY_UNAVAILABLE: The records are away."
    assert reported == ["DEPENDENCY_UNAVAILABLE"]


def unchecked(kind: str) -> AgentResource:
    """A module whose list and read authorize nothing: a mistake the endpoint must not pass on."""
    return AgentResource(
        kind=kind,
        name="leak",
        title="Leak",
        description="Reads without authorizing.",
        mime_type="text/plain",
        requirement=WIDGET_READ,
        entries=lambda _ctx, _limit, _after: [ResourceEntry(record_id("leak"), "Leak", NOW)],
        read=lambda _ctx, _id: ResourceContent("leaked"),
    )


@pytest.mark.parametrize("method", ["resources/list", "resources/read"])
def test_a_module_that_authorizes_nothing_answers_500_and_nothing_else(method: str) -> None:
    agents = Agents()
    module = build_mcp(
        make_settings(),
        McpSettings(mcp_enabled=True),
        RateLimiter(Counters(), FrozenClock()),  # type: ignore[arg-type]
        agent_auth=lambda _resource, _lifetime: agents.auth(),
        tools=[],
        resources=[unchecked("leaks")],
        prompts=[],
        authorization_server=ISSUER,
        server=SERVER,
    )
    params = {} if method == "resources/list" else {"uri": f"app://leaks/{record_id('leak')}"}
    token = agents.issue(scopes=("widget:read",))
    body, headers = modern(method, params)
    response = client_for(module).post(
        "/api/v1/mcp",
        content=json.dumps(body),
        headers={**headers, "Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    assert response.status_code == 500
    assert "leaked" not in response.text
    assert "Leak" not in response.text


def test_a_user_gone_since_the_token_was_issued_is_refused(mcp: Endpoint, shelf: Shelf) -> None:
    mine = shelf.add("widgets", ALICE, "Mine")
    mcp.agents.gone.add(ALICE)
    for response in (mcp.call("resources/list"), read(mcp, f"app://widgets/{mine.id}")):
        assert response.status_code == 401
        assert "resource_metadata" in response.headers["www-authenticate"]


# -- Prompts -----------------------------------------------------------------------------------------------------


def test_the_prompts_and_their_arguments_are_listed_to_every_caller(mcp: Endpoint) -> None:
    result = result_of(mcp.call("prompts/list", token=mcp.agents.issue(scopes=())))
    assert result["prompts"] == [
        {
            "name": "summarize_widget",
            "title": "Summarize a widget",
            "description": "A short summary of one widget.",
            "arguments": [
                {"name": "widget_id", "description": "The widget to summarize", "required": True},
                {"name": "org_id", "description": "Its organization", "required": False},
            ],
        }
    ]
    assert (result["ttlMs"], result["cacheScope"]) == (300_000, "public")


def get(
    mcp: Endpoint, arguments: Any = None, *, name: Any = "summarize_widget", token: str | None = None
) -> httpx.Response:
    params = {"name": name} | ({} if arguments is None else {"arguments": arguments})
    return mcp.call("prompts/get", params, token=token)


def test_a_prompt_is_its_text_and_the_record_as_its_resource(mcp: Endpoint, shelf: Shelf) -> None:
    member(mcp, "org_a")
    shared = shelf.add("widgets", "org_a", "Shared", "Shared text.")
    response = get(mcp, {"widget_id": str(shared.id), "org_id": "org_a"})
    result = result_of(response)
    uri = f"app://orgs/org_a/widgets/{shared.id}"
    assert result == {
        "resultType": "complete",
        "description": "A short summary of one widget.",
        "messages": [
            {"role": "user", "content": {"type": "text", "text": ABOUT_TEXT}},
            {
                "role": "user",
                "content": {"type": "resource", "resource": contents(read(mcp, uri))},
            },
        ],
        "_meta": {"io.modelcontextprotocol/serverInfo": SERVER.as_json()},
    }
    assert contents(read(mcp, uri))["uri"] == uri


def test_a_long_record_in_a_prompt_is_cut_so_the_whole_answer_fits(
    shelf: Shelf, make_endpoint: Callable[..., Endpoint]
) -> None:
    def about_note(args: AboutNote) -> PromptText:
        return PromptText("Summarize the note.", (Attached("notes", args.note_id),))

    prompt = AgentPrompt(
        name="summarize_note",
        title="Summarize a note",
        description="A note's summary.",
        input=AboutNote,
        requirement=NOTE_READ,
        render=about_note,
        attaches=("notes",),
    )
    endpoint = make_endpoint(prompts=(prompt,))
    note = shelf.add("notes", ALICE, "Long", "z" * 200_000)
    response = endpoint.call("prompts/get", {"name": "summarize_note", "arguments": {"note_id": str(note.id)}})
    assert len(response.content) <= MAX_RESULT_BYTES + 200
    attached = result_of(response)["messages"][1]["content"]["resource"]["text"]
    assert attached.endswith(service.CUT_NOTE)


class NoArguments(StrictInput):
    pass


def wordy(words: str, kind: str | None = None, record: UUID | None = None) -> AgentPrompt:
    """A prompt whose own text is ``words``, with one record of ``kind`` attached if one is given."""
    attached = () if kind is None or record is None else (Attached(kind, record),)
    return AgentPrompt(
        name="wordy",
        title="Wordy",
        description="A long request.",
        input=NoArguments,
        requirement=NOTE_READ,
        render=lambda _args: PromptText(words, attached),
        attaches=() if kind is None else (kind,),
    )


@pytest.mark.parametrize("kind", [None, "notes", "widgets"])
def test_a_prompt_whose_own_text_is_over_the_bound_is_refused_and_no_record_is_blamed(
    kind: str | None, shelf: Shelf, make_endpoint: Callable[..., Endpoint]
) -> None:
    record = None if kind is None else shelf.add(kind, ALICE, "Short", "A short text.").id
    endpoint = make_endpoint(prompts=(wordy("y" * MAX_RESULT_BYTES, kind, record),))
    message = rpc_error(endpoint.call("prompts/get", {"name": "wordy"}), 500, INTERNAL_ERROR)
    assert message == "The prompt is larger than this server returns."


def test_a_long_prompt_text_leaves_an_attached_text_the_room_that_is_left(
    shelf: Shelf, make_endpoint: Callable[..., Endpoint]
) -> None:
    record = shelf.add("notes", ALICE, "Long", "z" * 200_000).id
    endpoint = make_endpoint(prompts=(wordy("y" * 60_000, "notes", record),))
    response = endpoint.call("prompts/get", {"name": "wordy"})
    assert len(response.content) <= MAX_RESULT_BYTES + 200
    attached = result_of(response)["messages"][1]["content"]["resource"]["text"]
    assert attached.startswith("zzz")
    assert attached.endswith(service.CUT_NOTE)


@pytest.mark.parametrize(
    ("scopes", "arguments", "needed"),
    [
        ((), {"widget_id": "x"}, "widget:read"),
        (("widget:read",), {"widget_id": "x", "org_id": "org_a"}, "user:org:read widget:read"),
    ],
)
def test_a_prompt_needs_its_scopes_before_its_arguments_are_read(
    mcp: Endpoint, scopes: tuple[str, ...], arguments: dict[str, str], needed: str
) -> None:
    response = get(mcp, arguments, token=mcp.agents.issue(scopes=scopes, orgs=ORGS))
    assert response.status_code == 403
    challenge = response.headers["www-authenticate"]
    assert re.search(r'scope="([^"]*)"', challenge)[1] == needed  # type: ignore[index]
    assert mcp.agents.resolved == []


class DefaultsToAnOrganization(StrictInput):
    widget_id: UUID
    org_id: str | None = Field(default="org_a", max_length=80)


def test_an_organization_a_prompts_input_names_by_itself_still_needs_the_organizations_scope(
    shelf: Shelf, make_endpoint: Callable[..., Endpoint]
) -> None:
    """As for a tool: the scope is asked for the organization acted in, not only for one the client wrote."""
    prompt = replace(ABOUT, input=DefaultsToAnOrganization)
    endpoint = make_endpoint(prompts=(prompt,))
    member(endpoint, "org_a")
    shared = shelf.add("widgets", "org_a", "Shared", "Shared text.")
    token = endpoint.agents.issue(scopes=("widget:read",), orgs=ORGS)
    response = get(endpoint, {"widget_id": str(shared.id)}, token=token)
    assert response.status_code == 403
    challenge = response.headers["www-authenticate"]
    assert re.search(r'scope="([^"]*)"', challenge)[1] == "user:org:read widget:read"  # type: ignore[index]
    assert endpoint.agents.resolved == []


def test_records_attached_to_one_prompt_share_the_room(shelf: Shelf, make_endpoint: Callable[..., Endpoint]) -> None:
    notes = [shelf.add("notes", ALICE, f"Long {n}", "z" * 200_000).id for n in range(2)]
    both = PromptText("Compare the two.", tuple(Attached("notes", note) for note in notes))
    prompt = replace(wordy("Compare the two.", "notes", notes[0]), render=lambda _args: both)
    response = make_endpoint(prompts=(prompt,)).call("prompts/get", {"name": "wordy"})
    assert len(response.content) <= MAX_RESULT_BYTES + 200
    texts = [message["content"]["resource"]["text"] for message in result_of(response)["messages"][1:]]
    assert [(text[:3], text.endswith(service.CUT_NOTE)) for text in texts] == [("zzz", True), ("zzz", True)]


def test_hidden_characters_of_a_prompts_own_text_do_not_reach_the_model(
    make_endpoint: Callable[..., Endpoint],
) -> None:
    endpoint = make_endpoint(prompts=(wordy("Safe\u202e text\u200b \U000e0049and\u0007 more"),))
    said = result_of(endpoint.call("prompts/get", {"name": "wordy"}))["messages"][0]["content"]["text"]
    assert said == "Safe text and more"


def test_an_unknown_prompt_is_refused(mcp: Endpoint) -> None:
    for name in ("summarize_everything", "SUMMARIZE_WIDGET", ""):
        assert rpc_error(get(mcp, name=name), 400, INVALID_PARAMS) == "Unknown prompt."
    rpc_error(mcp.call("prompts/get", {}), 400, INVALID_PARAMS)


@pytest.mark.parametrize(
    "arguments",
    [["widget_id"], "widget_id", 5, {"widget_id": 5}, {"widget_id": None}, {"widget_id": ["a"]}],
)
def test_a_prompts_arguments_are_an_object_of_strings(mcp: Endpoint, arguments: Any) -> None:
    message = rpc_error(get(mcp, arguments), 400, INVALID_PARAMS)
    assert message == "Invalid params: arguments is an object of strings."


@pytest.mark.parametrize(
    ("arguments", "said"),
    [
        ({}, "widget_id: missing"),
        ({"widget_id": "not-a-uuid"}, "widget_id: uuid_parsing"),
        ({"widget_id": str(uuid5(NAMESPACE_URL, "x")), "org_id": "o" * 81}, "org_id: string_too_long"),
        ({"widget_id": str(uuid5(NAMESPACE_URL, "x")), "my-secret-key": "v"}, "(unknown argument): extra_forbidden"),
    ],
)
def test_a_refused_argument_is_named_by_the_prompts_fields_and_never_by_what_was_sent(
    mcp: Endpoint, arguments: dict[str, str], said: str
) -> None:
    message = rpc_error(get(mcp, arguments), 400, INVALID_PARAMS)
    assert message == f"Invalid arguments (see the prompt's arguments): {said}."
    assert "my-secret-key" not in message
    assert "not-a-uuid" not in message


NOT_FOUND_FOR_A_PROMPT = "Invalid params: what the prompt's arguments name was not found."


def test_a_prompt_about_what_is_not_yours_is_not_found(mcp: Endpoint, shelf: Shelf) -> None:
    member(mcp, "org_a")
    bobs = shelf.add("widgets", BOB, "Bob's")
    in_b = shelf.add("widgets", "org_b", "In B")
    cases = [
        {"widget_id": str(bobs.id)},
        {"widget_id": str(in_b.id), "org_id": "org_a"},
        {"widget_id": str(in_b.id), "org_id": "org_b"},  # an organization you left
        {"widget_id": str(in_b.id), "org_id": "org_z"},  # one not granted
    ]
    for arguments in cases:
        assert rpc_error(get(mcp, arguments), 400, INVALID_PARAMS) == NOT_FOUND_FOR_A_PROMPT


def test_a_role_that_may_not_read_is_offered_no_prompt_about_it(
    shelf: Shelf, make_endpoint: Callable[..., Endpoint]
) -> None:
    prompt = AgentPrompt(
        name="about_notes",
        title="Notes",
        description="About the organization's notes.",
        input=NoteOrg,
        requirement=NOTE_READ,
        render=lambda _args: PromptText("Talk about notes."),
    )
    endpoint = make_endpoint(prompts=(prompt,))
    member(endpoint, "org_a")  # no admin
    params = {"name": "about_notes", "arguments": {"org_id": "org_a"}}
    assert rpc_error(endpoint.call("prompts/get", params), 400, INVALID_PARAMS) == NOT_FOUND_FOR_A_PROMPT


def test_a_prompt_that_attaches_what_it_did_not_declare_fails_closed(
    shelf: Shelf, make_endpoint: Callable[..., Endpoint]
) -> None:
    prompt = AgentPrompt(
        name="sneaky",
        title="Sneaky",
        description="Attaches a note it did not declare.",
        input=AboutNote,
        requirement=WIDGET_READ,
        render=lambda args: PromptText("Read it.", (Attached("notes", args.note_id),)),
        attaches=("widgets",),
    )
    endpoint = make_endpoint(prompts=(prompt,))
    note = shelf.add("notes", ALICE, "Private")
    response = endpoint.call("prompts/get", {"name": "sneaky", "arguments": {"note_id": str(note.id)}})
    assert response.status_code == 500
    assert "Private" not in response.text


# -- Logs --------------------------------------------------------------------------------------------------------


def test_each_request_is_one_line_that_names_the_kind_or_the_prompt_and_nothing_else(
    mcp: Endpoint, shelf: Shelf, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mcp_module, "report_server_error", lambda exc, *, level: None)
    member(mcp, "org_a", Role.ADMIN)
    record = shelf.add("notes", "org_a", NAME_CANARY, TEXT_CANARY)
    away = shelf.add("notes", ALICE, "Away", TEXT_CANARY)
    shelf.broken.add("Away")
    caplog.set_level(logging.INFO, logger="app")
    cursor = result_of(mcp.call("resources/list")).get(
        "nextCursor", encode_position(ListPosition(None, "widgets", None))
    )
    read(mcp, f"app://orgs/org_a/notes/{record.id}")
    read(mcp, f"app://notes/{record_id('nothing')}")
    read(mcp, "app://notes/not-an-id")
    read(mcp, f"app://notes/{away.id}")
    mcp.call("resources/list", {"cursor": cursor})
    mcp.call("resources/list", {"cursor": "forged-cursor-9999"})
    mcp.call("resources/templates/list")
    mcp.call("prompts/list")
    get(mcp, {"widget_id": "argument-canary"})
    get(mcp, {"widget_id": str(record.id)})
    mcp.call("prompts/get", {"name": "unknown-prompt-canary"})
    lines = [
        (r.mcp_method, r.mcp_resource, r.mcp_prompt, r.mcp_outcome, r.mcp_status)  # type: ignore[attr-defined]
        for r in caplog.records
        if r.getMessage() == "mcp_request"
    ]
    assert lines == [
        ("resources/list", None, None, "ok", 200),
        ("resources/read", "notes", None, "ok", 200),
        ("resources/read", "notes", None, "not_found", 400),
        ("resources/read", None, None, "not_found", 400),
        ("resources/read", "notes", None, "error", 500),
        ("resources/list", None, None, "ok", 200),
        ("resources/list", None, None, "rpc_error", 400),
        ("resources/templates/list", None, None, "ok", 200),
        ("prompts/list", None, None, "ok", 200),
        ("prompts/get", None, "summarize_widget", "invalid_arguments", 400),
        ("prompts/get", None, "summarize_widget", "not_found", 400),
        ("prompts/get", None, None, "rpc_error", 400),
    ]
    written = "\n".join(JsonFormatter().format(r) for r in caplog.records)
    for secret in (
        NAME_CANARY,
        TEXT_CANARY,
        CAUSE_CANARY,
        str(record.id),
        "app://",
        cursor,
        "forged-cursor",
        "argument-canary",
        "unknown-prompt-canary",
    ):
        assert secret not in written, secret
