"""The MCP endpoint over HTTP (DEC-016): ``app.modules.mcp.routes`` and ``module``.

Every request goes through the API's own application factory (``build_fastapi``), so its error handlers and
middleware answer as they do in the deployed API. What the identity module provides (``IdentityModule.agent_auth``:
the access-token check and the resolution of a context) is a fake on tables here, and the rate limiter counts in
memory. The protocol rules on plain data are in ``test_mcp_protocol.py``; the endpoint composed with the real
identity module and database is in ``tests/integration/test_mcp.py``.

Evidence: mocked. No MCP client or Clerk instance took part.
"""

from __future__ import annotations

import base64
import dataclasses
import json
import logging
import threading
from collections import Counter
from collections.abc import AsyncIterator, Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Annotated, Any, Literal
from uuid import NAMESPACE_URL, UUID, uuid5

import anyio
import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from pydantic import AfterValidator, BaseModel, Field, ValidationError

from app import bootstrap
from app.kernel.application.rate_limit import RateLimiter
from app.kernel.authorization import ADMIN_ONLY, ALL_ROLES, Access, Permission, authorize, is_allowed, note_context
from app.kernel.errors import (
    AuthenticationError,
    DependencyUnavailableError,
    DomainError,
    NotConfiguredError,
    NotFoundError,
    ProviderRejectedError,
)
from app.kernel.http.agent_tools import AgentAuth, AgentIdentity, AgentTool
from app.kernel.http.app import API_PREFIX, build_fastapi
from app.kernel.http.auth import Requires, bearer_token
from app.kernel.http.schemas import StrictInput
from app.kernel.infrastructure.config import AppEnv, ConfigError, CoreSettings
from app.kernel.infrastructure.observability import JsonFormatter
from app.kernel.tenancy import ContextKind, Role, TenantContext, VerifiedIdentity
from app.kernel.wiring import Contribution
from app.modules.mcp import module as mcp_module
from app.modules.mcp import routes as mcp_routes
from app.modules.mcp.domain import (
    HEADER_MISMATCH,
    INVALID_PARAMS,
    INVALID_REQUEST,
    METHOD_NOT_FOUND,
    PARSE_ERROR,
    UNSUPPORTED_PROTOCOL_VERSION,
)
from app.modules.mcp.module import McpModule, build_mcp
from app.modules.mcp.routes import LIST_ORGANIZATIONS, MCP_PATH, NoArguments, build_router
from app.modules.mcp.service import ServerInfo
from app.modules.mcp.settings import MCP_RESOURCE_PATH, McpSettings, mcp_problems, mcp_resource
from tests.conftest import make_settings
from tests.frozen_clock import FrozenClock

SERVER = ServerInfo(name="Test API", version="0.1.0")
MODERN = "2026-07-28"
# make_settings' APP_BASE_URL and the endpoint's path.
RESOURCE = "http://localhost:3000/api/v1/mcp"
METADATA_URL = f"{RESOURCE}/oauth-protected-resource"
ENDPOINT = "/api/v1/mcp"
METADATA_PATH = "/api/v1/mcp/oauth-protected-resource"
ISSUER = "https://clerk.example.test"
ALICE, BOB = "user_alice", "user_bob"
CLIENT = "client_test_1"
ORGS_SCOPE = "user:org:read"
META = {"io.modelcontextprotocol/protocolVersion": MODERN, "io.modelcontextprotocol/clientCapabilities": {}}
# The 401's challenge: the metadata, and the scopes of the basic tools (list_widgets, list_organizations).
CHALLENGE = f'Bearer resource_metadata="{METADATA_URL}", scope="user:org:read widget:read"'
# Values that must reach no log line: an argument, a result, the cause of an error.
ARGUMENT_CANARY = "argument-canary-0d4e"
RESULT_CANARY = "result-canary-5be1"
CAUSE_CANARY = "cause-canary-77a9"


# -- The tools these tests offer --------------------------------------------------------------------------------

WIDGET_READ = Permission("widget:read", personal=True, org_roles=ALL_ROLES)
REPORT_READ = Permission("report:read", personal=False, org_roles=ADMIN_ONLY)
# What list_widgets finds for the user alone: names that hide or reorder text, which a result loses, and an emoji
# sequence whose zero-width joiner it keeps.
PERSONAL_WIDGETS = ["Plan\u202eA", "Coder \U0001f469\u200d\U0001f4bb", "Bell\x07", RESULT_CANARY]
SANITIZED_WIDGETS = ["PlanA", "Coder \U0001f469\u200d\U0001f4bb", "Bell", RESULT_CANARY]


class WidgetQuery(StrictInput):
    org_id: str | None = Field(default=None, max_length=64)
    prefix: str = Field(default="", max_length=40)
    limit: int = Field(default=10, ge=1, le=50)


class Widgets(BaseModel):
    kind: str
    org_id: str | None
    role: str | None
    widgets: list[str]


def widgets(ctx: TenantContext, args: Any) -> Widgets:
    authorize(ctx, WIDGET_READ)
    found = PERSONAL_WIDGETS if ctx.kind is ContextKind.PERSONAL else [f"Shared in {ctx.external_org_id}"]
    prefix, limit = getattr(args, "prefix", ""), getattr(args, "limit", 10)
    return Widgets(
        kind=ctx.kind.value,
        org_id=ctx.external_org_id,
        role=ctx.role.value if ctx.role else None,
        widgets=[name for name in found if name.startswith(prefix)][:limit],
    )


class OrgQuery(StrictInput):
    org_id: str = Field(min_length=1, max_length=64)


class Overview(BaseModel):
    org_id: str | None
    role: str | None


def report(ctx: TenantContext, _args: Any) -> Overview:
    authorize(ctx, REPORT_READ)
    return Overview(org_id=ctx.external_org_id, role=ctx.role.value if ctx.role else None)


def overview(ctx: TenantContext, _args: Any) -> Overview:
    # ANY_MEMBER: no permission to evaluate; resolving the organization checked the membership.
    return Overview(org_id=ctx.external_org_id, role=ctx.role.value if ctx.role else None)


FAILURES: dict[str, type[DomainError]] = {
    "not_found": NotFoundError,
    "unavailable": DependencyUnavailableError,
    "unset": NotConfiguredError,
    "rejected": ProviderRejectedError,
}


class FailureQuery(StrictInput):
    failure: Literal["not_found", "unavailable", "unset", "rejected"]


def fail(ctx: TenantContext, args: Any) -> Widgets:
    authorize(ctx, WIDGET_READ)
    raise FAILURES[args.failure]() from TimeoutError(CAUSE_CANARY)


def forget_to_authorize(ctx: TenantContext, _args: Any) -> Widgets:
    return Widgets(kind=ctx.kind.value, org_id=None, role=None, widgets=[])


def return_another_model(ctx: TenantContext, _args: Any) -> Overview:
    authorize(ctx, WIDGET_READ)
    return Overview(org_id=None, role=None)


def return_too_much(ctx: TenantContext, _args: Any) -> Widgets:
    authorize(ctx, WIDGET_READ)
    return Widgets(kind=ctx.kind.value, org_id=None, role=None, widgets=["x" * 1000] * 70)


class Shaped(BaseModel):
    """An output of the kinds a module's list returns: an ID, a time, and a field whose JSON name is an alias."""

    id: UUID
    created_at: datetime
    display_name: str = Field(serialization_alias="displayName")


SHAPED = Shaped(
    id=uuid5(NAMESPACE_URL, "shaped"), created_at=datetime(2026, 12, 11, 9, tzinfo=UTC), display_name="Plan"
)


def shaped(ctx: TenantContext, _args: Any) -> Shaped:
    authorize(ctx, WIDGET_READ)
    return SHAPED


# Inputs whose org_id, once validated, is not the one the raw arguments name: an alias, a default, a validator.
class AliasedOrganization(StrictInput):
    org_id: str | None = Field(default=None, alias="organization")


class DefaultOrganization(StrictInput):
    org_id: str | None = "org_1"


class FilledOrganization(StrictInput):
    org_id: Annotated[str | None, AfterValidator(lambda value: value or "org_1")] = None


# An organization that validates to null: the startup check (_admits_null) asks whether a null validates, so it cannot
# see this one, and the dispatcher's own guard must refuse to run an ANY_MEMBER tool for the user alone.
class NulledOrganization(StrictInput):
    org_id: Annotated[str, AfterValidator(lambda _value: None)]


def tool(
    name: str,
    input_model: type[StrictInput],
    output: type[BaseModel],
    run: Callable[[TenantContext, Any], BaseModel],
    *,
    requirement: Permission | Access = WIDGET_READ,
    **options: Any,
) -> AgentTool:
    return AgentTool(
        name=name,
        title=name.replace("_", " ").capitalize(),
        description=f"The {name} tool of these tests.",
        input=input_model,
        output=output,
        requirement=requirement,
        run=run,
        **options,
    )


LIST_WIDGETS = tool("list_widgets", WidgetQuery, Widgets, widgets, basic=True)
TOOLS = [
    LIST_WIDGETS,
    tool("read_report", OrgQuery, Overview, report, requirement=REPORT_READ),
    tool("org_overview", OrgQuery, Overview, overview, requirement=Access.ANY_MEMBER, scopes=("org:overview",)),
    tool("failing", FailureQuery, Widgets, fail),
    tool("forgetful", NoArguments, Widgets, forget_to_authorize),
    tool("mistyped", NoArguments, Widgets, return_another_model),
    tool("oversized", NoArguments, Widgets, return_too_much),
    tool("shaped", NoArguments, Shaped, shaped),
    tool("aliased_widgets", AliasedOrganization, Widgets, widgets),
    tool("defaulted_widgets", DefaultOrganization, Widgets, widgets),
    tool("filled_widgets", FilledOrganization, Widgets, widgets),
]


# -- Fakes ------------------------------------------------------------------------------------------------------


class Agents:
    """What the identity module gives the endpoint (``IdentityModule.agent_auth``), on tables: the access tokens it
    accepts, and the memberships it finds. ``organization`` answers NotFoundError for an organization outside the
    token's grant or the user's memberships, as the identity module does (TEN-05). Like the context resolver, each
    method notes the context it resolved (``note_context``): a declaration is met only in a context resolved for the
    request (TEN-02)."""

    def __init__(self) -> None:
        self.tokens: dict[str, AgentIdentity] = {}
        self.memberships: dict[tuple[str, str], Role] = {}
        self.gone: set[str] = set()  # users deleted since their token was issued
        self.verified = 0
        self.resolved: list[str | None] = []  # each context resolved: its organization, None for a personal one

    def issue(
        self,
        user: str = ALICE,
        *,
        scopes: Iterable[str] = ("widget:read",),
        orgs: Iterable[str] = (),
        client_id: str = CLIENT,
    ) -> str:
        token = f"mcp-test-token-{len(self.tokens)}-{user}"
        self.tokens[token] = AgentIdentity(
            identity=VerifiedIdentity(external_user_id=user),
            client_id=client_id,
            scopes=frozenset(scopes),
            granted_org_ids=frozenset(orgs),
        )
        return token

    def authenticate(self, request: Request) -> AgentIdentity:
        self.verified += 1
        token = bearer_token(request.headers.get("authorization", ""))
        if token is None or token not in self.tokens:
            raise AuthenticationError()
        return self.tokens[token]

    def personal(self, agent: AgentIdentity) -> TenantContext:
        self.resolved.append(None)
        user = agent.identity.external_user_id
        if user in self.gone:
            raise AuthenticationError()
        return self.noted(
            TenantContext(user_id=uuid5(NAMESPACE_URL, user), external_user_id=user, kind=ContextKind.PERSONAL)
        )

    def organization(self, agent: AgentIdentity, org_id: str) -> TenantContext:
        self.resolved.append(org_id)
        user = agent.identity.external_user_id
        role = self.memberships.get((user, org_id))
        if org_id not in agent.granted_org_ids or role is None:
            raise NotFoundError()
        return self.noted(
            TenantContext(
                user_id=uuid5(NAMESPACE_URL, user),
                external_user_id=user,
                kind=ContextKind.ORGANIZATION,
                org_id=uuid5(NAMESPACE_URL, org_id),
                external_org_id=org_id,
                role=role,
            )
        )

    def noted(self, ctx: TenantContext) -> TenantContext:
        """The context, noted as resolved for the request, as the context resolver notes each it resolves."""
        note_context(ctx)
        return ctx

    def auth(self) -> AgentAuth:
        return AgentAuth(authenticate=self.authenticate, personal=self.personal, organization=self.organization)


class UnnotedAgents(Agents):
    """An identity module that hands the dispatcher contexts it built by hand, resolving none for the request: no
    membership check stands behind them, so a declaration is met in none of them (TEN-02)."""

    def noted(self, ctx: TenantContext) -> TenantContext:
        return ctx


class MembershipOnlyAgents(Agents):
    """An identity module whose ``organization`` checks the membership and not the grant, as the context resolver
    alone would: what the dispatcher must not rely on to keep a call inside the user's consent."""

    def organization(self, agent: AgentIdentity, org_id: str) -> TenantContext:
        return super().organization(dataclasses.replace(agent, granted_org_ids=frozenset({org_id})), org_id)


# How long a call is held at its gate at most, how long an answer that should come while it is held is waited for, and the
# longest wait for a place that the setting takes. None of them is what a test proves: a test goes on as soon as what it
# waits for happens, so a busy machine cannot make it fail, and they only end a test whose product is broken. The wait
# for a place outlasts the wait for an answer, so that an answer that waited for a place is not taken for one that came.
HELD_SECONDS = 60.0
ANSWER_SECONDS = 20.0
PLACE_SECONDS = 30.0


@dataclass
class Gate:
    """Holds the call that reaches it in its thread until the test lets it go, as a slow database call would."""

    entered: threading.Event = field(default_factory=threading.Event)
    release: threading.Event = field(default_factory=threading.Event)
    left: threading.Event = field(default_factory=threading.Event)

    def hold(self) -> None:
        self.entered.set()
        self.release.wait(HELD_SECONDS)  # the test lets go; this only ends a test whose event loop the call blocked
        self.left.set()


class Counters:
    """The rate limiter's counters in memory, where the kernel store keeps them in PostgreSQL."""

    def __init__(self) -> None:
        self.counts: Counter[tuple[str, datetime]] = Counter()

    @contextmanager
    def as_system(self) -> Iterator[Any]:
        yield SimpleNamespace(repo=self)

    def increment_counter(self, bucket: str, window_start: datetime) -> int:
        self.counts[bucket, window_start] += 1
        return self.counts[bucket, window_start]

    def hits(self, user: str = ALICE) -> int:
        return sum(count for (bucket, _), count in self.counts.items() if bucket == f"mcp:user:{user}")


class HeldCounters(Counters):
    """Counters whose first write waits at ``gate``."""

    def __init__(self, gate: Gate) -> None:
        super().__init__()
        self.gate = gate

    def increment_counter(self, bucket: str, window_start: datetime) -> int:
        if not self.gate.entered.is_set():
            self.gate.hold()
        return super().increment_counter(bucket, window_start)


def modern(
    method: str, params: dict[str, Any] | None = None, *, request_id: Any = 1
) -> tuple[dict[str, Any], dict[str, str]]:
    """A 2026-07-28 request that meets every rule of the transport, and its headers."""
    params = params or {}
    body = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": {**params, "_meta": META}}
    headers = {"MCP-Protocol-Version": MODERN, "Mcp-Method": method}
    named = {"tools/call": "name", "resources/read": "uri", "prompts/get": "name"}.get(method)
    if named is not None and isinstance(params.get(named), str):
        headers["Mcp-Name"] = params[named]
    return body, headers


@dataclass
class Endpoint:
    client: TestClient
    agents: Agents
    clock: FrozenClock
    counters: Counters
    module: McpModule
    token: str  # Alice's, with the scope widget:read

    def post(self, body: Any, headers: dict[str, str] | None = None, *, token: str | None = None) -> httpx.Response:
        """POST ``body``, as JSON unless it is bytes, with ``token`` or Alice's."""
        content = body if isinstance(body, bytes) else json.dumps(body).encode()
        sent = {"Authorization": f"Bearer {token or self.token}", "Content-Type": "application/json", **(headers or {})}
        return self.client.post(ENDPOINT, content=content, headers=sent)

    def call(self, method: str, params: dict[str, Any] | None = None, *, token: str | None = None) -> httpx.Response:
        return self.post(*modern(method, params), token=token)

    def tool(self, name: str, arguments: Any = None, *, token: str | None = None) -> httpx.Response:
        params = {"name": name} | ({} if arguments is None else {"arguments": arguments})
        return self.call("tools/call", params, token=token)


def build(
    *,
    enabled: bool = True,
    agents: Agents | None = None,
    tools: Sequence[AgentTool] = TOOLS,
    per_minute: int = 60,
    authorization_server: str | None = ISSUER,
    clock: FrozenClock | None = None,
    counters: Counters | None = None,
    asked: list[tuple[str, int]] | None = None,
    core: CoreSettings | None = None,
    settings: McpSettings | None = None,
) -> McpModule:
    """``build_mcp`` over the fakes; ``asked`` collects what ``agent_auth`` is called with: each resource, and the
    ceiling on its tokens' lifetime. ``core`` holds what the endpoint's admission reads (``DATABASE_POOL_MAX_SIZE``,
    ``DATABASE_CONNECT_TIMEOUT_SECONDS``); ``settings``, if given, replaces ``enabled`` and ``per_minute``."""
    agents = agents or Agents()

    def agent_auth(resource: str, max_lifetime_seconds: int) -> AgentAuth:
        if asked is not None:
            asked.append((resource, max_lifetime_seconds))
        return agents.auth()

    return build_mcp(
        core or make_settings(),
        settings or McpSettings(mcp_enabled=enabled, mcp_requests_per_user_per_minute=per_minute),
        RateLimiter(counters or Counters(), clock or FrozenClock()),  # type: ignore[arg-type]
        agent_auth=agent_auth,
        tools=tools,
        authorization_server=authorization_server,
        server=SERVER,
    )


def app_for(module: McpModule) -> FastAPI:
    return build_fastapi(settings=make_settings(), title="t", routers=module.contribution.routers, worker_threads=4)


def client_for(module: McpModule) -> TestClient:
    return TestClient(app_for(module), raise_server_exceptions=False)


@pytest.fixture
def make_endpoint() -> Callable[..., Endpoint]:
    def factory(*, agents: Agents | None = None, counters: Counters | None = None, **options: Any) -> Endpoint:
        agents, clock, counters = agents or Agents(), FrozenClock(), counters or Counters()
        module = build(agents=agents, clock=clock, counters=counters, **options)
        return Endpoint(client_for(module), agents, clock, counters, module, token=agents.issue())

    return factory


@pytest.fixture
def mcp(make_endpoint: Callable[..., Endpoint]) -> Endpoint:
    return make_endpoint()


@pytest.fixture
def reports(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """Each 5xx sent to error reporting, as (code, level)."""
    found: list[tuple[str, str]] = []
    monkeypatch.setattr(mcp_module, "report_server_error", lambda exc, *, level: found.append((exc.code, level)))
    return found


def result_of(response: httpx.Response) -> dict[str, Any]:
    assert response.status_code == 200, response.text
    return response.json()["result"]


def tool_error_text(response: httpx.Response) -> str:
    result = result_of(response)
    assert result["isError"] is True
    [block] = result["content"]
    return block["text"]


def www_authenticate_scope(response: httpx.Response) -> str:
    assert response.status_code == 403, response.text
    challenge = response.headers["www-authenticate"]
    assert challenge.startswith('Bearer error="insufficient_scope", scope="')
    assert challenge.endswith(f', resource_metadata="{METADATA_URL}"')
    return challenge.split('scope="')[1].split('"')[0]


Sent = tuple[str, str, dict[str, Any] | None]  # a token, a method and its params


def answered_while_held(module: McpModule, gate: Gate, held: Sent, other: Sent) -> tuple[int, int, bool]:
    """Send ``held``, wait until its call waits at ``gate``, then send ``other`` on the same event loop.

    Answers both statuses, and whether ``other`` was answered while ``held`` still waited: true only if the held
    work runs in a worker thread. On the event loop it would hold up every request of the worker, ``other`` too."""
    app = app_for(module)

    async def post(client: httpx.AsyncClient, sent: Sent) -> int:
        token, method, params = sent
        body, headers = modern(method, params)
        headers |= {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        return (await client.post(ENDPOINT, content=json.dumps(body).encode(), headers=headers)).status_code

    async def main() -> tuple[int, int, bool]:
        statuses: dict[str, int] = {}
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:

            async def send_held() -> None:
                statuses["held"] = await post(client, held)

            async with anyio.create_task_group() as tasks:
                tasks.start_soon(send_held)
                await anyio.to_thread.run_sync(gate.entered.wait, HELD_SECONDS)
                statuses["other"] = await post(client, other)
                while_held = not gate.left.is_set()
                gate.release.set()
        return statuses["held"], statuses["other"], while_held

    return anyio.run(main)


async def _post(client: httpx.AsyncClient, sent: Sent) -> httpx.Response:
    token, method, params = sent
    body, headers = modern(method, params)
    headers |= {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    return await client.post(ENDPOINT, content=json.dumps(body).encode(), headers=headers)


@dataclass
class Overlap:
    held: httpx.Response
    other: httpx.Response
    answered_while_held: bool  # whether ``other`` was answered before ``held`` was let go
    seen_while_held: Any  # what the test looked at then


def overlapping(
    module: McpModule, gate: Gate, held: Sent, other: Sent, *, look: Callable[[], Any], within: float = ANSWER_SECONDS
) -> Overlap:
    """Send ``held``; once its call waits at ``gate``, send ``other``, wait up to ``within`` seconds for its answer,
    note what ``look`` sees, and only then let ``held`` go. A test that expects the answer keeps the default; one that
    expects none says how long it looks. Both run on one event loop, as an ASGI server runs a process's requests."""
    app = app_for(module)

    async def main() -> Overlap:
        responses: dict[str, httpx.Response] = {}
        other_answered = anyio.Event()
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:

            async def send(key: str, sent: Sent) -> None:
                responses[key] = await _post(client, sent)
                if key == "other":
                    other_answered.set()

            async with anyio.create_task_group() as tasks:
                tasks.start_soon(send, "held", held)
                await anyio.to_thread.run_sync(gate.entered.wait, HELD_SECONDS)
                tasks.start_soon(send, "other", other)
                with anyio.move_on_after(within):
                    await other_answered.wait()
                answered, seen = other_answered.is_set(), look()
                gate.release.set()
        return Overlap(responses["held"], responses["other"], answered, seen)

    return anyio.run(main)


def in_turn(module: McpModule, *requests: Sent) -> list[int]:
    """The statuses of ``requests``, sent one after another on one event loop (so through one admission)."""
    app = app_for(module)

    async def main() -> list[int]:
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            return [(await _post(client, sent)).status_code for sent in requests]

    return anyio.run(main)


# -- Wiring (module.py) -----------------------------------------------------------------------------------------


def test_mcp_is_off_by_default_and_then_mounts_nothing_and_builds_no_authentication() -> None:
    asked: list[tuple[str, int]] = []
    module = build(enabled=McpSettings().mcp_enabled, asked=asked)
    assert module == McpModule(Contribution(), resource=None)
    assert asked == []
    client = client_for(module)
    assert client.post(ENDPOINT, json={}).status_code == 404
    assert client.get(METADATA_PATH).status_code == 404


@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize(
    ("broken", "problem"),
    [
        (dataclasses.replace(LIST_WIDGETS, name="write_widgets", read_only=False), "only read-only tools"),
        (dataclasses.replace(LIST_WIDGETS, name="list_organizations"), "another tool has the same name"),
    ],
)
def test_the_tools_are_checked_whether_mcp_is_on_or_off(enabled: bool, broken: AgentTool, problem: str) -> None:
    with pytest.raises(ValueError, match=problem):
        build(enabled=enabled, tools=[broken])


@pytest.mark.parametrize("enabled", [False, True])
def test_a_contributed_tool_that_breaks_a_rule_stops_the_container_and_closes_it(
    monkeypatch: pytest.MonkeyPatch, enabled: bool
) -> None:
    """``build_container`` builds the MCP module with the parts built from the modules, so a module's broken tool stops
    startup, MCP on or off, and what composition opened is closed: the modules' closers run."""
    closed: list[str] = []
    build = bootstrap.build_projects

    def with_a_write_tool(*args: Any, **kwargs: Any) -> Any:
        module = build(*args, **kwargs)
        [listing] = module.contribution.agent_tools
        module.contribution.agent_tools.append(dataclasses.replace(listing, name="delete_projects", read_only=False))
        module.contribution.closers.append(lambda: closed.append("projects"))
        return module

    monkeypatch.setattr(bootstrap, "build_projects", with_a_write_tool)
    with pytest.raises(ValueError, match="'delete_projects': only read-only tools"):
        bootstrap.build_container(make_settings(mcp_enabled=enabled))
    assert closed == ["projects"]


def test_the_router_itself_refuses_a_tool_that_breaks_a_rule() -> None:
    """``build_router`` checks the tools it is given, as ``build_mcp`` does, whoever calls it."""
    with pytest.raises(ValueError, match="only read-only tools"):
        build_router(
            resource=RESOURCE,
            auth=Agents().auth(),
            tools=[dataclasses.replace(LIST_WIDGETS, name="write_widgets", read_only=False)],
            rate_limiter=RateLimiter(Counters(), FrozenClock()),  # type: ignore[arg-type]
            requests_per_minute=60,
            admitted_requests=5,
            admission_wait_seconds=5.0,
            server=SERVER,
            authorization_server=None,
            on_server_error=lambda _exc: None,
            read_only=lambda _work: nullcontext(),
        )


def test_on_it_mounts_the_endpoint_and_its_metadata_for_the_resource_app_base_url_names() -> None:
    asked: list[tuple[str, int]] = []
    agents = Agents()
    module = build(asked=asked, agents=agents)
    assert asked == [(RESOURCE, 86_400)]  # and its tokens may live a day at most, the default
    assert module.resource == RESOURCE
    assert module.auth == agents.auth()  # kept, so a route manifest can tell the endpoint's authentication apart
    [router] = module.contribution.routers
    routes = sorted((route.path, sorted(route.methods)) for route in router.routes if isinstance(route, APIRoute))
    assert routes == [("/mcp", ["POST"]), ("/mcp/oauth-protected-resource", ["GET"])]


@pytest.mark.parametrize(
    ("app_base_url", "resource"),
    [
        ("http://localhost:3000", RESOURCE),
        ("HTTPS://App.Example.com:443/", "https://app.example.com/api/v1/mcp"),
        ("https://app.example.com:8443", "https://app.example.com:8443/api/v1/mcp"),
    ],
)
def test_the_resource_is_the_endpoints_url_in_canonical_form(app_base_url: str, resource: str) -> None:
    assert mcp_resource(make_settings(app_base_url=app_base_url)) == resource


def test_the_resource_path_is_the_api_prefix_and_the_routes_path() -> None:
    """The settings may not import the API's prefix or the route's path (the module anatomy), so they name the path
    themselves: it must stay the path the router serves."""
    assert f"{API_PREFIX}{MCP_PATH}" == MCP_RESOURCE_PATH


@pytest.mark.parametrize(
    ("enabled", "app_env", "issuer", "audience", "found"),
    [
        # Off, nothing is checked: the audience may be anything, Clerk may be missing.
        (False, "local", None, RESOURCE, []),
        (True, "test", None, None, []),
        (True, "local", ISSUER, None, []),
        (True, "local", None, None, ["MCP_ENABLED needs Clerk"]),
        # The session tokens' audience may not be the resource, written in any form that names it.
        (True, "test", None, "HTTP://LocalHost:3000/api/v1/mcp/", ["CLERK_AUDIENCE must not be the MCP resource"]),
        (True, "test", None, RESOURCE, ["CLERK_AUDIENCE must not be the MCP resource"]),
        (True, "test", None, "http://localhost:3000/api/v1", []),
        (True, "test", None, "https://localhost:3000/api/v1/mcp", []),
        (True, "test", None, "my-api", []),  # no URL, so no resource
    ],
)
def test_mcp_needs_clerk_and_an_audience_of_its_own(
    enabled: bool, app_env: str, issuer: str | None, audience: str | None, found: list[str]
) -> None:
    core = make_settings().model_copy(update={"app_env": AppEnv(app_env)})  # the other rules of APP_ENV aside
    problems = mcp_problems(McpSettings(mcp_enabled=enabled), core, clerk_issuer=issuer, clerk_audience=audience)
    assert len(problems) == len(found)
    assert all(problem.startswith(start) for problem, start in zip(problems, found, strict=True)), problems


def test_an_app_base_url_that_is_no_origin_is_left_to_the_core_settings() -> None:
    core = make_settings().model_copy(update={"app_base_url": "not a url"})
    assert mcp_problems(McpSettings(mcp_enabled=True), core, clerk_issuer=None, clerk_audience=RESOURCE) == []


def test_the_settings_refuse_to_load_with_an_audience_that_is_the_mcp_resource() -> None:
    assert make_settings(clerk_audience=RESOURCE).mcp_enabled is False  # off: allowed
    with pytest.raises(ConfigError, match="CLERK_AUDIENCE must not be the MCP resource"):
        make_settings(mcp_enabled=True, clerk_audience=RESOURCE)


# Clerk as an environment outside the tests configures it; the keys are fake.
CLERK = {
    "clerk_publishable_key": "pk_test_" + base64.b64encode(b"clerk.example.test$").decode(),
    "clerk_secret_key": "sk_test_" + "o" * 24,
    "clerk_authorized_parties": "http://localhost:3000",
}


@pytest.mark.parametrize("app_env", ["local", "preview"])
def test_outside_the_tests_mcp_turns_on_with_clerk_configured(app_env: str) -> None:
    """The settings hand the Clerk issuer derived from the publishable key to ``mcp_problems``: every other test turns
    MCP on with APP_ENV=test, where its rule on Clerk does not apply."""
    settings = make_settings(app_env=app_env, mcp_enabled=True, **CLERK)
    assert (settings.mcp_enabled, settings.clerk_issuer) == (True, ISSUER)


def test_outside_the_tests_mcp_says_it_needs_clerk() -> None:
    with pytest.raises(ConfigError, match="MCP_ENABLED needs Clerk, which issues the access tokens"):
        make_settings(app_env="local", mcp_enabled=True)


@pytest.mark.parametrize("per_minute", [0, 601])
def test_the_request_limit_is_bounded(per_minute: int) -> None:
    assert McpSettings().mcp_requests_per_user_per_minute == 60
    with pytest.raises(ValidationError):
        McpSettings(mcp_requests_per_user_per_minute=per_minute)


@pytest.mark.parametrize("seconds", [-1, 0, 59, 86_401, 604_800])
def test_the_access_token_lifetime_ceiling_is_a_day_at_most_and_stops_startup_out_of_bounds(seconds: int) -> None:
    """A day by default (decided by the owner on 2026-12-12), and a setting only to lower it: a value out of bounds
    stops startup and names the variable, as every bounded setting does."""
    assert McpSettings().mcp_access_token_max_lifetime_seconds == 86_400
    with pytest.raises(ValidationError):
        McpSettings(mcp_access_token_max_lifetime_seconds=seconds)
    with pytest.raises(ConfigError, match="MCP_ACCESS_TOKEN_MAX_LIFETIME_SECONDS"):
        make_settings(mcp_access_token_max_lifetime_seconds=seconds)


@pytest.mark.parametrize("seconds", [60, 3_600, 86_400])
def test_the_access_token_lifetime_ceiling_reaches_the_identity_modules_authentication(seconds: int) -> None:
    asked: list[tuple[str, int]] = []
    settings = McpSettings(mcp_enabled=True, mcp_access_token_max_lifetime_seconds=seconds)
    build(asked=asked, settings=settings)
    assert asked == [(RESOURCE, seconds)]
    assert make_settings(mcp_access_token_max_lifetime_seconds=seconds).mcp_access_token_max_lifetime_seconds == seconds


def _declarations(dependant: Any) -> list[Permission | Access]:
    found: list[Permission | Access] = []
    for dependency in dependant.dependencies:
        if isinstance(dependency.call, Requires):
            found.append(dependency.call.requirement)
        found += _declarations(dependency)
    return found


def _depends_on(dependant: Any, call: Any) -> bool:
    return any(dependency.call == call or _depends_on(dependency, call) for dependency in dependant.dependencies)


def test_the_endpoint_declares_its_access_and_authentication_and_the_metadata_neither(mcp: Endpoint) -> None:
    """What the route manifest (TEN-02) reads: one declaration, and the agent half of the authentication contract.
    The metadata is public (RFC 9728); neither is part of the web client's contract."""
    [router] = mcp.module.contribution.routers
    routes = {route.path: route for route in router.routes if isinstance(route, APIRoute)}
    endpoint, metadata = routes["/mcp"], routes["/mcp/oauth-protected-resource"]
    assert _declarations(endpoint.dependant) == [Access.OWN_ACCOUNT]
    assert _depends_on(endpoint.dependant, mcp.agents.authenticate)
    assert _declarations(metadata.dependant) == []
    assert not _depends_on(metadata.dependant, mcp.agents.authenticate)
    assert not endpoint.include_in_schema
    assert not metadata.include_in_schema


# -- Discovery and authentication -------------------------------------------------------------------------------


def test_the_protected_resource_metadata_is_public_and_names_the_basic_scopes(mcp: Endpoint) -> None:
    response = mcp.client.get(METADATA_PATH)
    assert response.status_code == 200
    assert response.json() == {
        "resource": RESOURCE,
        "authorization_servers": [ISSUER],
        "scopes_supported": ["user:org:read", "widget:read"],
        "bearer_methods_supported": ["header"],
        "resource_name": "Test API",
    }
    assert mcp.agents.verified == 0


def test_without_an_authorization_server_the_metadata_names_none(make_endpoint: Callable[..., Endpoint]) -> None:
    metadata = make_endpoint(authorization_server=None).client.get(METADATA_PATH).json()
    assert "authorization_servers" not in metadata
    assert metadata["resource"] == RESOURCE


@pytest.mark.parametrize(
    "authorization", [None, "", "Basic dXNlcjpwYXNz", "Bearer", "Bearer ", "Bearer not-a-token-it-issued"]
)
def test_a_request_without_a_token_it_accepts_is_challenged_to_the_metadata_and_the_basic_scopes(
    mcp: Endpoint, authorization: str | None
) -> None:
    body, headers = modern("tools/list")
    if authorization is not None:
        headers["Authorization"] = authorization
    response = mcp.client.post(ENDPOINT, json=body, headers=headers)
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == CHALLENGE
    assert response.headers["content-type"] == "application/problem+json"
    problem = response.json()
    assert (problem["status"], problem["code"], problem["detail"]) == (
        401,
        "UNAUTHENTICATED",
        "Authentication is required.",
    )
    assert mcp.counters.hits() == 0  # a refused token costs no allowance


def test_a_user_whose_context_no_longer_resolves_is_challenged_as_well(mcp: Endpoint) -> None:
    mcp.agents.gone.add(ALICE)
    response = mcp.tool("list_widgets")
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == CHALLENGE
    assert response.json()["code"] == "UNAUTHENTICATED"


def test_the_token_is_verified_once_per_request(mcp: Endpoint) -> None:
    assert mcp.call("tools/list").status_code == 200
    assert mcp.agents.verified == 1


@pytest.mark.parametrize("origin", ["http://localhost:3000", "https://attacker.example", "null", ""])
def test_a_request_with_any_origin_is_refused_before_its_token_is_read(mcp: Endpoint, origin: str) -> None:
    """MCP clients are no browser pages: any Origin, the app's own and an empty one included, is refused, before
    the token is verified or the request counted (DNS rebinding, CSRF)."""
    body, headers = modern("tools/list")
    response = mcp.post(body, {**headers, "Origin": origin})
    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"
    assert (mcp.agents.verified, mcp.counters.hits()) == (0, 0)


@pytest.mark.parametrize("method", ["GET", "DELETE"])
def test_the_endpoint_opens_no_stream_and_ends_no_session(mcp: Endpoint, method: str) -> None:
    response = mcp.client.request(method, ENDPOINT, headers={"Authorization": f"Bearer {mcp.token}"})
    assert response.status_code == 405
    assert response.headers["allow"] == "POST"


def test_each_user_has_a_limit_of_requests_per_minute(make_endpoint: Callable[..., Endpoint]) -> None:
    mcp = make_endpoint(per_minute=2)
    assert [mcp.call("tools/list").status_code for _ in range(2)] == [200, 200]
    refused = mcp.post(b"{")  # the limit comes before the body is parsed
    assert refused.status_code == 429
    assert refused.headers["retry-after"] == "60"
    assert refused.json()["code"] == "RATE_LIMITED"
    assert mcp.call("tools/list", token=mcp.agents.issue(BOB)).status_code == 200  # Bob's limit is his own
    mcp.clock.advance(seconds=60)
    assert mcp.call("tools/list").status_code == 200
    assert {bucket for bucket, _ in mcp.counters.counts} == {f"mcp:user:{ALICE}", f"mcp:user:{BOB}"}


def test_a_request_is_counted_in_a_worker_thread_so_a_slow_count_holds_up_no_other(
    make_endpoint: Callable[..., Endpoint],
) -> None:
    """The count is a database write (``RateLimiter.hit``), run in a worker thread as the write limit runs its own:
    while Alice's count waits, Bob's request is answered."""
    gate = Gate()
    mcp = make_endpoint(counters=HeldCounters(gate))
    bob = mcp.agents.issue(BOB)
    assert answered_while_held(mcp.module, gate, (mcp.token, "tools/list", None), (bob, "tools/list", None)) == (
        200,
        200,
        True,
    )
    assert (mcp.counters.hits(ALICE), mcp.counters.hits(BOB)) == (1, 1)


# -- Admission ---------------------------------------------------------------------------------------------------


def held_tool(gate: Gate) -> AgentTool:
    """A tool whose call waits at ``gate``, as a call waiting on the database would."""

    def held(ctx: TenantContext, _args: Any) -> Widgets:
        authorize(ctx, WIDGET_READ)
        gate.hold()
        return Widgets(kind=ctx.kind.value, org_id=None, role=None, widgets=[])

    return tool("held", NoArguments, Widgets, held)


def admitting(places: int, wait_seconds: float = PLACE_SECONDS) -> CoreSettings:
    """Settings whose request transactions, and so the MCP endpoint, admit ``places`` requests at once."""
    return make_settings(database_pool_max_size=places, database_connect_timeout_seconds=wait_seconds)


def test_requests_past_the_places_wait_at_the_endpoint_and_are_counted_only_once_admitted(
    make_endpoint: Callable[..., Endpoint],
) -> None:
    """At most as many requests as the request transactions admit (``DATABASE_POOL_MAX_SIZE``) are served at once; the
    rest wait, holding no thread, and their count, a write on a worker connection, waits with them. A burst then
    queues here instead of on threads waiting for a connection, which the database refuses past its waiter places
    with a 503, other users' requests included (ADR-0004 §17, "count once the request has its admission place")."""
    gate = Gate()
    mcp = make_endpoint(core=admitting(1), tools=[*TOOLS, held_tool(gate)])
    bob = mcp.agents.issue(BOB)
    seen = overlapping(
        mcp.module,
        gate,
        (mcp.token, "tools/call", {"name": "held"}),
        (bob, "tools/list", None),
        look=lambda: mcp.counters.hits(BOB),
        within=0.5,  # no answer is expected: this is how long it is looked for
    )
    assert (seen.answered_while_held, seen.seen_while_held) == (False, 0)  # Bob waited for the place, uncounted
    assert (seen.held.status_code, seen.other.status_code) == (200, 200)
    assert mcp.counters.hits(BOB) == 1


def test_a_request_that_finds_no_place_in_time_gets_503_and_spends_nothing(
    make_endpoint: Callable[..., Endpoint], caplog: pytest.LogCaptureFixture
) -> None:
    """It waits as long as a request transaction waits for its place (``DATABASE_CONNECT_TIMEOUT_SECONDS``): a backlog
    cannot grow without bound."""
    caplog.set_level(logging.WARNING, logger="app.modules.mcp.routes")
    gate = Gate()
    mcp = make_endpoint(core=admitting(1, wait_seconds=0.2), tools=[*TOOLS, held_tool(gate)])
    held = (mcp.token, "tools/call", {"name": "held"})
    seen = overlapping(mcp.module, gate, held, (mcp.agents.issue(BOB), "tools/list", None), look=lambda: None)
    assert seen.answered_while_held
    assert (seen.other.status_code, seen.other.json()["code"]) == (503, "DEPENDENCY_UNAVAILABLE")
    assert seen.held.status_code == 200
    assert mcp.counters.hits(BOB) == 0
    timeouts = [(r.getMessage(), getattr(r, "limit", None)) for r in caplog.records if r.name == mcp_routes.__name__]
    assert timeouts == [("mcp_admission_timeout", 1)]


def test_a_bad_token_is_refused_at_once_and_never_waits_for_a_place(make_endpoint: Callable[..., Endpoint]) -> None:
    """The token is verified before admission, as for a scoped request: while every place is taken, a request without
    a valid token is answered 401 at once."""
    gate = Gate()
    mcp = make_endpoint(core=admitting(1), tools=[*TOOLS, held_tool(gate)])
    held = (mcp.token, "tools/call", {"name": "held"})
    seen = overlapping(mcp.module, gate, held, ("not-a-token", "tools/list", None), look=lambda: None)
    assert (seen.answered_while_held, seen.other.status_code) == (True, 401)
    assert seen.held.status_code == 200


def test_a_request_gives_its_place_back_however_it_ends(make_endpoint: Callable[..., Endpoint]) -> None:
    """Answered, refused by the user's limit, or failed with a 500: the next request finds the place free."""
    mcp = make_endpoint(core=admitting(1, wait_seconds=0.2), per_minute=1)
    bob, carol = mcp.agents.issue(BOB), mcp.agents.issue("user_carol", scopes=("widget:read",))
    assert in_turn(
        mcp.module,
        (mcp.token, "tools/list", None),
        (mcp.token, "tools/list", None),  # past Alice's limit
        (bob, "tools/call", {"name": "mistyped"}),  # a tool that breaks its contract: 500
        (carol, "tools/list", None),
    ) == [200, 429, 500, 200]


def test_a_body_that_is_slow_to_arrive_holds_no_place(make_endpoint: Callable[..., Endpoint]) -> None:
    """The body is read before the request waits for a place, as a route's declared body is read before its
    dependencies: a client that sends its headers and then stalls its body holds no place. Read after admission,
    as many stalled bodies as there are places would lock every other user out with a 503."""
    mcp = make_endpoint(core=admitting(1, wait_seconds=0.2))
    bob = mcp.agents.issue(BOB)
    app = app_for(mcp.module)
    message, headers = modern("tools/list")
    content = json.dumps(message).encode()
    headers |= {"Authorization": f"Bearer {mcp.token}", "Content-Type": "application/json"}

    async def main() -> tuple[int, int]:
        reading, rest = anyio.Event(), anyio.Event()

        async def stalled() -> AsyncIterator[bytes]:
            yield content[:5]
            reading.set()  # the endpoint asked for more of the body
            await rest.wait()
            yield content[5:]

        statuses: dict[str, int] = {}
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:

            async def send_stalled() -> None:
                statuses["stalled"] = (await client.post(ENDPOINT, content=stalled(), headers=headers)).status_code

            async with anyio.create_task_group() as tasks:
                tasks.start_soon(send_stalled)
                with anyio.fail_after(HELD_SECONDS):
                    await reading.wait()
                statuses["other"] = (await _post(client, (bob, "tools/list", None))).status_code
                rest.set()
        return statuses["stalled"], statuses["other"]

    assert anyio.run(main) == (200, 200)
    assert (mcp.counters.hits(ALICE), mcp.counters.hits(BOB)) == (1, 1)


@pytest.mark.parametrize(
    ("body", "code"),
    [
        (b"{not json", PARSE_ERROR),
        (b"\xff", PARSE_ERROR),
        (b"[" * 60_000, PARSE_ERROR),  # nested deeper than the parser goes, within 64 KiB
        (b'[{"jsonrpc":"2.0","id":1,"method":"tools/list"}]', INVALID_REQUEST),
        (b'{"jsonrpc":"2.0","id":1,"result":{}}', INVALID_REQUEST),
        (b'{"jsonrpc":"2.0","id":1,"method":"tools/list","params":[]}', INVALID_PARAMS),
    ],
)
def test_a_body_that_is_no_json_rpc_request_is_a_json_rpc_error(mcp: Endpoint, body: bytes, code: int) -> None:
    response = mcp.post(body, {"MCP-Protocol-Version": MODERN})
    assert response.status_code == 400
    assert response.headers["content-type"] == "application/json"
    assert response.json()["error"]["code"] == code


def assert_the_one_413(response: httpx.Response) -> None:
    """The problem the API answers for every body it refuses as too large, the platform's limit's and this
    endpoint's own alike (SEC-09; tests/unit/test_app_factory.py). A request with an ``Origin`` header is refused
    before its body is read (403), so this 413 answers only requests without one, to which CORS adds no headers."""
    assert response.status_code == 413
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json() == {
        "type": "about:blank",
        "title": "Content Too Large",
        "status": 413,
        "code": "PAYLOAD_TOO_LARGE",
        "detail": "The request body is too large.",
        "request_id": response.headers["x-request-id"],
    }


def test_a_body_of_64_kib_is_read_and_one_byte_more_is_refused(mcp: Endpoint) -> None:
    body, headers = modern("tools/list")
    encoded = json.dumps(body).encode()
    padded = encoded + b" " * (64 * 1024 - len(encoded))
    assert mcp.post(padded, headers).status_code == 200
    assert_the_one_413(mcp.post(padded + b" ", headers))


def test_a_declared_length_over_64_kib_is_refused_before_the_body_is_read(mcp: Endpoint) -> None:
    body, headers = modern("tools/list")
    assert_the_one_413(mcp.post(body, {**headers, "Content-Length": str(64 * 1024 + 1)}))


def test_a_body_without_a_length_is_refused_once_it_passes_64_kib(mcp: Endpoint) -> None:
    def chunks() -> Iterator[bytes]:
        for _ in range(65):
            yield b" " * 1024
        yield b" "

    headers = {"Authorization": f"Bearer {mcp.token}", "MCP-Protocol-Version": MODERN}
    response = mcp.client.post(ENDPOINT, content=chunks(), headers=headers)
    assert "content-length" not in {name.lower() for name in response.request.headers}
    assert_the_one_413(response)


def test_a_notification_is_accepted_without_a_body(mcp: Endpoint) -> None:
    response = mcp.post({"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert (response.status_code, response.content) == (202, b"")


def test_a_request_without_its_version_header_is_a_header_mismatch(mcp: Endpoint) -> None:
    body, headers = modern("tools/list", request_id="a-7")
    del headers["MCP-Protocol-Version"]
    response = mcp.post(body, headers)
    assert response.status_code == 400
    assert response.json()["id"] == "a-7"
    assert response.json()["error"]["code"] == HEADER_MISMATCH


def test_an_unsupported_version_is_answered_with_the_supported_ones(mcp: Endpoint) -> None:
    body, headers = modern("tools/list")
    body["params"]["_meta"] = {**META, "io.modelcontextprotocol/protocolVersion": "2024-11-05"}
    response = mcp.post(body, {**headers, "MCP-Protocol-Version": "2024-11-05"})
    assert response.status_code == 400
    assert response.json()["id"] == 1
    assert response.json()["error"] == {
        "code": UNSUPPORTED_PROTOCOL_VERSION,
        "message": "Unsupported protocol version",
        "data": {"supported": ["2026-07-28", "2025-11-25", "2025-06-18"], "requested": "2024-11-05"},
    }


def test_a_modern_request_without_meta_is_invalid_params(mcp: Endpoint) -> None:
    body, headers = modern("tools/list")
    del body["params"]["_meta"]
    response = mcp.post(body, headers)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == INVALID_PARAMS


@pytest.mark.parametrize(("header", "value"), [("Mcp-Method", "tools/list"), ("Mcp-Name", "list_organizations")])
def test_a_header_that_is_not_the_message_is_a_header_mismatch_and_nothing_runs(
    mcp: Endpoint, header: str, value: str
) -> None:
    body, headers = modern("tools/call", {"name": "list_widgets"})
    response = mcp.post(body, {**headers, header: value})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == HEADER_MISMATCH
    assert mcp.agents.resolved == []


def test_mcp_name_may_be_sent_in_base64(mcp: Endpoint) -> None:
    body, headers = modern("tools/call", {"name": "list_widgets"})
    encoded = base64.b64encode(b"list_widgets").decode()
    assert result_of(mcp.post(body, {**headers, "Mcp-Name": f"=?base64?{encoded}?="}))["isError"] is False


@pytest.mark.parametrize("method", ["resources/subscribe", "ping", "initialize/extra"])
def test_a_method_this_version_does_not_have_is_404(mcp: Endpoint, method: str) -> None:
    response = mcp.call(method)
    assert response.status_code == 404
    assert response.json() == {
        "jsonrpc": "2.0",
        "id": 1,
        "error": {"code": METHOD_NOT_FOUND, "message": "Method not found."},
    }


def test_discover_names_every_version_served(mcp: Endpoint) -> None:
    assert result_of(mcp.call("server/discover")) == {
        "resultType": "complete",
        "supportedVersions": ["2026-07-28", "2025-11-25", "2025-06-18"],
        "capabilities": {"tools": {}, "resources": {}, "prompts": {}},
        "_meta": {"io.modelcontextprotocol/serverInfo": {"name": "Test API", "version": "0.1.0"}},
        "ttlMs": 300_000,
        "cacheScope": "public",
    }


def test_tools_list_describes_every_tool_to_every_caller(mcp: Endpoint) -> None:
    result = result_of(mcp.call("tools/list", token=mcp.agents.issue(scopes=())))
    assert [described["name"] for described in result["tools"]] == sorted(t.name for t in [*TOOLS, LIST_ORGANIZATIONS])
    [described] = [described for described in result["tools"] if described["name"] == "list_widgets"]
    assert described == {
        "name": "list_widgets",
        "title": "List widgets",
        "description": "The list_widgets tool of these tests.",
        "inputSchema": WidgetQuery.model_json_schema(),
        "outputSchema": Widgets.model_json_schema(mode="serialization"),
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    }
    assert described["inputSchema"]["additionalProperties"] is False
    assert (result["ttlMs"], result["cacheScope"]) == (300_000, "public")


def test_tools_list_issued_no_cursor(mcp: Endpoint) -> None:
    response = mcp.call("tools/list", {"cursor": "page-2"})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == INVALID_PARAMS


@pytest.mark.parametrize(
    ("asked", "served"), [("2025-06-18", "2025-06-18"), ("2025-11-25", "2025-11-25"), ("2024-11-05", "2025-11-25")]
)
def test_a_legacy_client_opens_with_initialize_and_no_session_is_opened(mcp: Endpoint, asked: str, served: str) -> None:
    params = {"protocolVersion": asked, "capabilities": {}, "clientInfo": {"name": "legacy", "version": "1"}}
    response = mcp.post({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": params})
    assert response.status_code == 200
    assert response.json() == {
        "jsonrpc": "2.0",
        "id": 0,
        "result": {
            "protocolVersion": served,
            "capabilities": {"tools": {}, "resources": {}, "prompts": {}},
            "serverInfo": SERVER.as_json(),
        },
    }
    assert "mcp-session-id" not in response.headers


def test_a_legacy_request_is_served_on_its_own_and_a_session_id_is_ignored(mcp: Endpoint) -> None:
    headers = {"MCP-Protocol-Version": "2025-06-18", "Mcp-Session-Id": "a-session-from-elsewhere"}
    ping = mcp.post({"jsonrpc": "2.0", "id": 1, "method": "ping"}, headers)
    assert (ping.status_code, ping.json()) == (200, {"jsonrpc": "2.0", "id": 1, "result": {}})
    params = {"name": "list_widgets", "arguments": {"prefix": "Plan"}}
    call = mcp.post({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": params}, headers)
    structured = {"kind": "personal", "org_id": None, "role": None, "widgets": ["PlanA"]}
    assert result_of(call) == {
        "content": [{"type": "text", "text": json.dumps(structured, separators=(",", ":"))}],
        "structuredContent": structured,
        "isError": False,
    }
    assert "mcp-session-id" not in call.headers


def test_a_legacy_error_about_the_method_is_answered_in_a_200(mcp: Endpoint) -> None:
    body = {"jsonrpc": "2.0", "id": 3, "method": "resources/subscribe"}
    response = mcp.post(body, {"MCP-Protocol-Version": "2025-11-25"})
    assert response.status_code == 200
    assert response.json()["error"]["code"] == METHOD_NOT_FOUND


# -- Tool calls -------------------------------------------------------------------------------------------------


def test_a_tool_without_org_id_runs_for_the_user_alone_and_its_result_is_sanitized(mcp: Endpoint) -> None:
    result = result_of(mcp.tool("list_widgets"))
    structured = {"kind": "personal", "org_id": None, "role": None, "widgets": SANITIZED_WIDGETS}
    assert result == {
        "resultType": "complete",
        "content": [{"type": "text", "text": json.dumps(structured, ensure_ascii=False, separators=(",", ":"))}],
        "structuredContent": structured,
        "isError": False,
        "_meta": {"io.modelcontextprotocol/serverInfo": SERVER.as_json()},
    }
    assert mcp.agents.resolved == [None]


def test_a_null_org_id_names_no_organization(mcp: Endpoint) -> None:
    assert result_of(mcp.tool("list_widgets", {"org_id": None}))["structuredContent"]["kind"] == "personal"


def test_a_tool_runs_in_the_organization_the_call_names(mcp: Endpoint) -> None:
    mcp.agents.memberships[ALICE, "org_1"] = Role.ADMIN
    token = mcp.agents.issue(scopes=("widget:read", ORGS_SCOPE), orgs=("org_1",))
    result = result_of(mcp.tool("list_widgets", {"org_id": "org_1"}, token=token))
    assert result["structuredContent"] == {
        "kind": "organization",
        "org_id": "org_1",
        "role": "admin",
        "widgets": ["Shared in org_1"],
    }
    assert mcp.agents.resolved == ["org_1"]


@pytest.mark.parametrize(("granted", "member"), [((), True), (("org_1",), False)])
def test_an_organization_outside_the_grant_or_the_users_memberships_is_not_found(
    mcp: Endpoint, reports: list[tuple[str, str]], granted: tuple[str, ...], member: bool
) -> None:
    if member:
        mcp.agents.memberships[ALICE, "org_1"] = Role.MEMBER
    token = mcp.agents.issue(scopes=("widget:read", ORGS_SCOPE), orgs=granted)
    assert tool_error_text(mcp.tool("list_widgets", {"org_id": "org_1"}, token=token)) == (
        "NOT_FOUND: The requested resource was not found."
    )
    assert reports == []


@pytest.mark.parametrize(
    ("name", "arguments", "scope"),
    [
        ("list_widgets", {"org_id": "org_1"}, "widget:read"),
        ("defaulted_widgets", {}, "widget:read"),
        ("read_report", {"org_id": "org_1"}, "report:read"),
        ("org_overview", {"org_id": "org_1"}, "org:overview"),
    ],
)
def test_an_organization_outside_the_grant_is_not_found_whatever_the_identity_module_checks(
    make_endpoint: Callable[..., Endpoint], name: str, arguments: dict[str, Any], scope: str
) -> None:
    """The organizations the user let this client act in narrow every call in the dispatcher itself, before any
    context is resolved: an identity module that checked only the membership would not widen them."""
    mcp = make_endpoint(agents=MembershipOnlyAgents())
    mcp.agents.memberships[ALICE, "org_1"] = Role.ADMIN
    elsewhere = mcp.agents.issue(scopes=(scope, ORGS_SCOPE), orgs=("org_2",))
    assert tool_error_text(mcp.tool(name, arguments, token=elsewhere)) == (
        "NOT_FOUND: The requested resource was not found."
    )
    assert mcp.agents.resolved == []
    granted = mcp.agents.issue(scopes=(scope, ORGS_SCOPE), orgs=("org_1",))
    assert result_of(mcp.tool(name, arguments, token=granted))["structuredContent"]["org_id"] == "org_1"


def test_naming_an_organization_needs_the_organizations_scope_and_nothing_is_resolved_without_it(
    mcp: Endpoint,
) -> None:
    mcp.agents.memberships[ALICE, "org_1"] = Role.ADMIN
    response = mcp.tool("list_widgets", {"org_id": "org_1"}, token=mcp.agents.issue(orgs=("org_1",)))
    assert www_authenticate_scope(response) == "user:org:read widget:read"
    assert response.json()["code"] == "FORBIDDEN"
    assert mcp.agents.resolved == []


@pytest.mark.parametrize("scopes", [(), (ORGS_SCOPE,), ("report:read",)])
def test_the_scopes_a_call_lacks_are_asked_for_in_one_challenge(mcp: Endpoint, scopes: tuple[str, ...]) -> None:
    """Step-up (RFC 6750 §3.1): every scope the call needs, so the client asks the user once."""
    token = mcp.agents.issue(scopes=scopes, orgs=("org_1",))
    response = mcp.tool("read_report", {"org_id": "org_1"}, token=token)
    assert www_authenticate_scope(response) == "report:read user:org:read"
    assert mcp.agents.resolved == []


def test_a_tool_scope_the_token_lacks_is_asked_for_before_the_arguments_are_read(mcp: Endpoint) -> None:
    """Without the tool's scope, a client learns nothing of the tool's validation either."""
    token = mcp.agents.issue(scopes=(ORGS_SCOPE,))
    assert www_authenticate_scope(mcp.tool("read_report", {"colour": "red"}, token=token)) == "report:read"


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("aliased_widgets", {"organization": "org_1"}),
        ("defaulted_widgets", {}),
        ("filled_widgets", {"org_id": None}),
    ],
)
def test_the_organizations_scope_is_checked_for_the_organization_the_arguments_validate_to(
    mcp: Endpoint, name: str, arguments: dict[str, Any]
) -> None:
    """The raw arguments name no organization, the validated ones do: the call acts in that one, so it needs the
    organizations scope as any call naming it does."""
    mcp.agents.memberships[ALICE, "org_1"] = Role.ADMIN
    refused = mcp.tool(name, arguments, token=mcp.agents.issue(orgs=("org_1",)))
    assert www_authenticate_scope(refused) == "user:org:read widget:read"
    assert mcp.agents.resolved == []
    token = mcp.agents.issue(scopes=("widget:read", ORGS_SCOPE), orgs=("org_1",))
    served = result_of(mcp.tool(name, arguments, token=token))["structuredContent"]
    assert (served["kind"], served["org_id"]) == ("organization", "org_1")


def test_an_unknown_tool_is_invalid_params(mcp: Endpoint) -> None:
    response = mcp.tool("delete_everything")
    assert response.status_code == 400
    assert response.json() == {"jsonrpc": "2.0", "id": 1, "error": {"code": INVALID_PARAMS, "message": "Unknown tool."}}


@pytest.mark.parametrize("arguments", [[], "org_1", 1, False])
def test_arguments_that_are_no_object_are_invalid_params(mcp: Endpoint, arguments: Any) -> None:
    response = mcp.tool("list_widgets", arguments)
    assert response.status_code == 400
    assert response.json()["id"] == 1
    assert response.json()["error"]["code"] == INVALID_PARAMS


def test_invalid_arguments_are_a_tool_error_that_names_the_fields_and_no_value(mcp: Endpoint) -> None:
    arguments = {"limit": ARGUMENT_CANARY, "prefix": ARGUMENT_CANARY * 3, "colour": ARGUMENT_CANARY}
    response = mcp.tool("list_widgets", arguments)
    assert tool_error_text(response) == (
        "Invalid arguments (see the tool's inputSchema): "
        "prefix: string_too_long; limit: int_parsing; colour: extra_forbidden."
    )
    assert ARGUMENT_CANARY not in response.text
    assert mcp.agents.resolved == []


def test_a_tool_that_evaluates_no_permission_fails_closed(mcp: Endpoint) -> None:
    response = mcp.tool("forgetful")
    assert response.status_code == 500
    assert response.json()["code"] == "INTERNAL_ERROR"


@pytest.mark.parametrize(
    ("name", "arguments", "scopes"),
    [
        ("list_widgets", None, ("widget:read",)),
        ("org_overview", {"org_id": "org_1"}, ("org:overview", ORGS_SCOPE)),
    ],
)
def test_a_tool_meets_its_declaration_only_in_a_context_resolved_for_the_call(
    make_endpoint: Callable[..., Endpoint], name: str, arguments: dict[str, Any] | None, scopes: tuple[str, ...]
) -> None:
    """The rule a route is held to (TEN-02), with the organization the call names as the route's {org_id}: a
    permission granted in a context nothing resolved for the call, or an organization context nothing resolved, meets
    nothing, so the call fails closed. The same call is served where the identity module resolved the context."""
    for agents, status in ((Agents(), 200), (UnnotedAgents(), 500)):
        mcp = make_endpoint(agents=agents)
        mcp.agents.memberships[ALICE, "org_1"] = Role.MEMBER
        response = mcp.tool(name, arguments, token=mcp.agents.issue(scopes=scopes, orgs=("org_1",)))
        assert response.status_code == status, response.text
        if status == 500:
            assert response.json()["code"] == "INTERNAL_ERROR"


def refused_and_went_on(ctx: TenantContext, _args: Any) -> Widgets:
    # Asks, is refused (the permission is not granted for the user alone), and answers regardless.
    is_allowed(ctx, REPORT_READ)
    return Widgets(kind=ctx.kind.value, org_id=None, role=None, widgets=[])


def granted_elsewhere(ctx: TenantContext, _args: Any) -> Widgets:
    # Granted in an organization context built by hand, while the call acts for the user alone.
    elsewhere = TenantContext(
        user_id=ctx.user_id,
        external_user_id=ctx.external_user_id,
        kind=ContextKind.ORGANIZATION,
        org_id=uuid5(NAMESPACE_URL, "org_1"),
        external_org_id="org_1",
        role=Role.ADMIN,
    )
    authorize(elsewhere, WIDGET_READ)
    return Widgets(kind=ctx.kind.value, org_id=None, role=None, widgets=[])


@pytest.mark.parametrize(
    ("declared", "run"),
    [(REPORT_READ, refused_and_went_on), (WIDGET_READ, granted_elsewhere)],
    ids=["refused", "elsewhere"],
)
def test_a_tool_whose_permission_was_refused_or_granted_in_another_context_fails_closed(
    make_endpoint: Callable[..., Endpoint], declared: Permission, run: Callable[[TenantContext, Any], BaseModel]
) -> None:
    """Evaluating the declared permission is not enough (TEN-02): it must be granted, in the context the call acts in."""
    mcp = make_endpoint(tools=[*TOOLS, tool("evasive", NoArguments, Widgets, run, requirement=declared)])
    response = mcp.tool("evasive", token=mcp.agents.issue(scopes=(declared.name,)))
    assert response.status_code == 500
    assert response.json()["code"] == "INTERNAL_ERROR"


def test_a_tool_that_returns_another_model_than_its_output_fails(mcp: Endpoint) -> None:
    response = mcp.tool("mistyped")
    assert response.status_code == 500
    assert response.json()["code"] == "INTERNAL_ERROR"


class DetailedWidgets(Widgets):
    """A richer model than the declared output, as a use case may return: a field no ``outputSchema`` describes."""

    internal_note: str


def return_a_richer_model(ctx: TenantContext, _args: Any) -> Widgets:
    authorize(ctx, WIDGET_READ)
    return DetailedWidgets(kind=ctx.kind.value, org_id=None, role=None, widgets=["a"], internal_note=RESULT_CANARY)


def test_a_tool_answers_with_the_fields_of_its_declared_output_only(make_endpoint: Callable[..., Endpoint]) -> None:
    """As a route's ``response_model`` filters what its handler returns: a subclass's own fields, which the advertised
    ``outputSchema`` does not describe, never reach the model's context."""
    mcp = make_endpoint(tools=[*TOOLS, tool("detailed", NoArguments, Widgets, return_a_richer_model)])
    response = mcp.tool("detailed")
    result = result_of(response)
    expected = {"kind": "personal", "org_id": None, "role": None, "widgets": ["a"]}
    assert result["structuredContent"] == expected
    [block] = result["content"]
    assert json.loads(block["text"]) == expected
    assert RESULT_CANARY not in response.text


def test_a_tool_for_any_member_runs_in_an_organization_the_user_belongs_to(mcp: Endpoint) -> None:
    mcp.agents.memberships[ALICE, "org_1"] = Role.MEMBER
    token = mcp.agents.issue(scopes=("org:overview", ORGS_SCOPE), orgs=("org_1",))
    result = result_of(mcp.tool("org_overview", {"org_id": "org_1"}, token=token))
    assert result["structuredContent"] == {"org_id": "org_1", "role": "member"}


def test_a_tool_for_any_member_whose_organization_validates_to_null_runs_nowhere(
    make_endpoint: Callable[..., Endpoint],
) -> None:
    """The startup check cannot see a validator that turns an organization into null, so the dispatcher refuses to
    run such a call for the user alone, before any context is resolved."""
    nulled = tool(
        "nulled_overview", NulledOrganization, Overview, overview, requirement=Access.ANY_MEMBER, scopes=("org:x",)
    )
    mcp = make_endpoint(tools=[*TOOLS, nulled])
    mcp.agents.memberships[ALICE, "org_1"] = Role.ADMIN
    token = mcp.agents.issue(scopes=("org:x", ORGS_SCOPE), orgs=("org_1",))
    assert tool_error_text(mcp.tool("nulled_overview", {"org_id": "org_1"}, token=token)) == (
        "This tool acts in an organization: pass an org_id that list_organizations names."
    )
    assert mcp.agents.resolved == []


def test_a_tool_runs_in_a_worker_thread_so_a_slow_one_holds_up_no_other_request(
    make_endpoint: Callable[..., Endpoint],
) -> None:
    """The context is resolved and the tool run in a worker thread (``run_in_threadpool``), as a route's blocking
    work is: while a tool waits on the database, another request is answered."""
    gate = Gate()

    def held(ctx: TenantContext, _args: Any) -> Widgets:
        authorize(ctx, WIDGET_READ)
        gate.hold()
        return Widgets(kind=ctx.kind.value, org_id=None, role=None, widgets=[])

    mcp = make_endpoint(tools=[*TOOLS, tool("held", NoArguments, Widgets, held)])
    slow, quick = (mcp.token, "tools/call", {"name": "held"}), (mcp.token, "tools/list", None)
    assert answered_while_held(mcp.module, gate, slow, quick) == (200, 200, True)


def test_a_permission_the_role_lacks_is_a_tool_error(mcp: Endpoint) -> None:
    mcp.agents.memberships[ALICE, "org_1"] = Role.MEMBER
    token = mcp.agents.issue(scopes=("report:read", ORGS_SCOPE), orgs=("org_1",))
    assert tool_error_text(mcp.tool("read_report", {"org_id": "org_1"}, token=token)) == (
        "FORBIDDEN: You do not have permission to perform this action."
    )


@pytest.mark.parametrize(
    ("failure", "text", "reported"),
    [
        ("not_found", "NOT_FOUND: The requested resource was not found.", []),
        (
            "unavailable",
            "DEPENDENCY_UNAVAILABLE: A required service is temporarily unavailable.",
            [("DEPENDENCY_UNAVAILABLE", "error")],
        ),
        (
            "unset",
            "NOT_CONFIGURED: This feature is not configured in this environment.",
            [("NOT_CONFIGURED", "warning")],
        ),
        (
            "rejected",
            "NOT_CONFIGURED: This feature is not configured in this environment.",
            [("NOT_CONFIGURED", "error")],
        ),
    ],
)
def test_a_domain_error_is_a_tool_error_and_a_5xx_is_logged_and_reported_as_the_api_does_one(
    mcp: Endpoint,
    reports: list[tuple[str, str]],
    caplog: pytest.LogCaptureFixture,
    failure: str,
    text: str,
    reported: list[tuple[str, str]],
) -> None:
    caplog.set_level(logging.WARNING, logger="app.modules.mcp.module")
    assert tool_error_text(mcp.tool("failing", {"failure": failure})) == text
    assert reports == reported
    logged = [
        (record.code, record.cause_type)  # type: ignore[attr-defined]
        for record in caplog.records
        if record.getMessage() == "dependency_or_configuration_error"
    ]
    assert logged == [(code, "TimeoutError") for code, _ in reported]


def test_a_5xx_without_a_cause_is_logged_with_none_for_its_cause(
    reports: list[tuple[str, str]], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING, logger="app.modules.mcp.module")
    mcp_module.report_tool_server_error(DependencyUnavailableError())
    logged = [
        (record.code, record.cause_type)  # type: ignore[attr-defined]
        for record in caplog.records
        if record.getMessage() == "dependency_or_configuration_error"
    ]
    assert logged == [("DEPENDENCY_UNAVAILABLE", None)]
    assert reports == [("DEPENDENCY_UNAVAILABLE", "error")]


def test_a_result_over_64_kib_is_a_tool_error_that_says_so(mcp: Endpoint) -> None:
    result = result_of(mcp.tool("oversized"))
    assert "structuredContent" not in result
    assert tool_error_text(mcp.tool("oversized")) == (
        "The result is larger than 65536 bytes. Ask for less, for example a smaller page."
    )


def test_a_result_is_the_output_in_json_by_alias_as_its_output_schema_describes_it(mcp: Endpoint) -> None:
    """An ID and a time become JSON strings, and a field goes by the name the advertised outputSchema gives it
    (serialization mode, by alias), in structuredContent and in the text block alike."""
    expected = {"id": str(SHAPED.id), "created_at": "2026-12-11T09:00:00Z", "displayName": "Plan"}
    result = result_of(mcp.tool("shaped"))
    assert result["structuredContent"] == expected
    assert result["content"] == [{"type": "text", "text": json.dumps(expected, separators=(",", ":"))}]
    [described] = [
        described for described in result_of(mcp.call("tools/list"))["tools"] if described["name"] == "shaped"
    ]
    assert set(described["outputSchema"]["properties"]) == set(expected)


def test_list_organizations_names_the_granted_organizations_the_user_is_in_with_their_role(mcp: Endpoint) -> None:
    mcp.agents.memberships |= {
        (ALICE, "org_1"): Role.ADMIN,
        (ALICE, "org_2"): Role.MEMBER,
        (ALICE, "org_3"): Role.ADMIN,
    }
    token = mcp.agents.issue(scopes=(ORGS_SCOPE,), orgs=("org_2", "org_1", "org_left"))
    assert result_of(mcp.tool("list_organizations", token=token))["structuredContent"] == {
        "organizations": [{"org_id": "org_1", "role": "admin"}, {"org_id": "org_2", "role": "member"}]
    }
    no_grant = mcp.agents.issue(scopes=(ORGS_SCOPE,))
    assert result_of(mcp.tool("list_organizations", token=no_grant))["structuredContent"] == {"organizations": []}


def test_list_organizations_needs_the_organizations_scope(mcp: Endpoint) -> None:
    response = mcp.tool("list_organizations", token=mcp.agents.issue(orgs=("org_1",)))
    assert www_authenticate_scope(response) == "user:org:read"


# -- Logs -------------------------------------------------------------------------------------------------------


def test_each_answered_request_is_one_mcp_request_line(mcp: Endpoint, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="app.modules.mcp.routes")
    mcp.call("tools/list")
    mcp.tool("list_widgets")
    mcp.tool("list_widgets", {"limit": 0})
    mcp.tool("read_report", {"org_id": "org_1"})
    mcp.tool("defaulted_widgets", {})  # names org_1 once validated, and the token lacks the organizations scope
    mcp.tool("failing", {"failure": "not_found"})
    mcp.tool("oversized")
    mcp.tool("forgetful")
    mcp.call("resources/subscribe")
    mcp.post({"jsonrpc": "2.0", "method": "notifications/initialized"})
    mcp.post({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 1}})
    mcp.post(b"{")
    mcp.post(b" " * (64 * 1024 + 1))
    mcp.client.post(ENDPOINT, json={})  # no token: refused before the endpoint answers, so no line
    mcp.agents.gone.add(ALICE)
    mcp.tool("list_widgets")
    fields = ("method", "tool", "outcome", "error_code", "tool_error", "protocol_version", "client_id", "status")
    lines = [
        tuple(getattr(record, f"mcp_{name}") for name in fields)
        for record in caplog.records
        if record.getMessage() == "mcp_request"
    ]
    assert lines == [
        ("tools/list", None, "ok", None, None, MODERN, CLIENT, 200),
        ("tools/call", "list_widgets", "ok", None, None, MODERN, CLIENT, 200),
        ("tools/call", "list_widgets", "invalid_arguments", None, None, MODERN, CLIENT, 200),
        ("tools/call", "read_report", "insufficient_scope", None, None, MODERN, CLIENT, 403),
        ("tools/call", "defaulted_widgets", "insufficient_scope", None, None, MODERN, CLIENT, 403),
        ("tools/call", "failing", "tool_error", None, "NOT_FOUND", MODERN, CLIENT, 200),
        ("tools/call", "oversized", "result_too_large", None, None, MODERN, CLIENT, 200),
        ("tools/call", "forgetful", "error", None, None, MODERN, CLIENT, 500),
        ("other", None, "rpc_error", METHOD_NOT_FOUND, None, MODERN, CLIENT, 404),
        ("notifications/initialized", None, "accepted", None, None, None, CLIENT, 202),
        ("notifications/cancelled", None, "accepted", None, None, None, CLIENT, 202),
        (None, None, "rpc_error", PARSE_ERROR, None, None, CLIENT, 400),
        (None, None, "too_large", None, None, None, CLIENT, 413),
        ("tools/call", "list_widgets", "unauthenticated", None, None, MODERN, CLIENT, 401),
    ]


def test_no_token_argument_result_or_cause_reaches_a_log_line(mcp: Endpoint, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    mcp.tool("list_widgets", {"prefix": ARGUMENT_CANARY})  # a valid argument
    mcp.tool("list_widgets")  # a result that holds RESULT_CANARY
    mcp.tool("list_widgets", {"limit": ARGUMENT_CANARY, ARGUMENT_CANARY: 1})  # invalid ones
    mcp.tool("failing", {"failure": "unavailable"})  # an error caused by an exception that holds CAUSE_CANARY
    lines = "\n".join(JsonFormatter().format(record) for record in caplog.records)
    assert "mcp_request" in lines
    assert "dependency_or_configuration_error" in lines
    for canary in (mcp.token, ARGUMENT_CANARY, RESULT_CANARY, CAUSE_CANARY):
        assert canary not in lines
