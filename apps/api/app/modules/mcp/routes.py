"""The MCP endpoint (DEC-016): ``POST /api/v1/mcp`` (Streamable HTTP, stateless) and its protected-resource
metadata, ``GET /api/v1/mcp/oauth-protected-resource`` (RFC 9728).

``module.py`` mounts this router only when ``MCP_ENABLED`` is true. Both routes are hidden from the OpenAPI
document, as the jobs router is: they are no part of the web client's contract.

The POST runs in this order. Any ``Origin`` header is refused (403): MCP clients are not browser pages.
The access token is verified (``AgentAuth.authenticate``); a refusal is a 401 whose challenge points to
the metadata and names the basic scopes. The body, one JSON-RPC message of at most 64 KiB (413 past it), is
read before the request waits for an admission place, as a route's declared body is read before its
dependencies, so a body that is slow to arrive holds no place. The request then waits for an admission place
(``_Admission``; 503 if none frees in time), and only then counts against the user's own limit (429). Then
the message is answered. A tool runs as its module's route would: in the
context the identity module resolves, inside a recording of the permissions evaluated, so a tool whose
declared permission nothing evaluated fails closed (500). Its use case runs with every transaction it opens
read-only, in its thread or one given its context (``read_only_transactions``), so a tool that writes fails
closed too (500); counting the request and resolving the context, which
write the request counters and the identity mirror, happen before, in transactions of their own. The token's
scopes and the organizations the user consented to only narrow what a call may reach, and the dispatcher checks
both itself, before any context is resolved: a scope the call lacks is a 403 that asks for it, an organization
outside the grant a NOT_FOUND.

One ``mcp_request`` log line per answered request names the method, the tool, the outcome, the protocol
version and the OAuth client; never an argument, a result or a token.
"""

# No ``from __future__ import annotations`` here: FastAPI must evaluate the annotations of the dependencies
# and the endpoint that ``build_router`` defines.

import logging
from collections.abc import AsyncIterator, Callable, Coroutine, Mapping, Sequence
from contextlib import AbstractContextManager, asynccontextmanager
from dataclasses import dataclass
from typing import Annotated, Any

import anyio
from anyio.lowlevel import RunVar
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field, TypeAdapter, ValidationError
from starlette.concurrency import run_in_threadpool

from app.kernel.application.rate_limit import RateLimiter
from app.kernel.authorization import Access, recording_evaluations
from app.kernel.errors import (
    AuthenticationError,
    DependencyUnavailableError,
    DomainError,
    ForbiddenError,
    NotFoundError,
)
from app.kernel.http.agent_tools import (
    ORG_ID_ARGUMENT,
    AgentAuth,
    AgentIdentity,
    AgentTool,
    basic_scopes,
    validate_agent_tools,
)
from app.kernel.http.auth import requires
from app.kernel.http.body_limit import PayloadTooLargeError
from app.kernel.http.problem import problem
from app.kernel.http.schemas import StrictInput
from app.kernel.request_context import bind_tenant
from app.kernel.tenancy import Role, TenantContext
from app.modules.mcp import domain, service
from app.modules.mcp.service import ServerInfo

logger = logging.getLogger(__name__)

MCP_PATH = "/mcp"
METADATA_PATH = "/mcp/oauth-protected-resource"
WINDOW_SECONDS = 60


class NoArguments(StrictInput):
    """A tool that takes no arguments."""


class OrganizationAccess(BaseModel):
    org_id: str = Field(description="The organization's ID: pass it as org_id to a tool that takes one")
    role: Role = Field(description="The user's role in the organization")


class Organizations(BaseModel):
    organizations: list[OrganizationAccess]


def _run_by_the_dispatcher(_ctx: TenantContext, _args: Any) -> BaseModel:
    raise RuntimeError("list_organizations reads the token's grant, so the dispatcher runs it")


# Built in: it reads the grant in the token, which no module's tool sees.
LIST_ORGANIZATIONS = AgentTool(
    name="list_organizations",
    title="List organizations",
    description=(
        "The organizations you let this client act in, in which you are still a member, with your role in each. "
        "Pass an org_id from here to a tool that takes one; without one, a tool acts for you alone."
    ),
    input=NoArguments,
    output=Organizations,
    requirement=Access.OWN_ACCOUNT,
    run=_run_by_the_dispatcher,
    scopes=(domain.ORGANIZATIONS_SCOPE,),
    basic=True,
)


def build_router(
    *,
    resource: str,
    auth: AgentAuth,
    tools: Sequence[AgentTool],
    rate_limiter: RateLimiter,
    requests_per_minute: int,
    admitted_requests: int,
    admission_wait_seconds: float,
    server: ServerInfo,
    authorization_server: str | None,
    on_server_error: Callable[[DomainError], None],
    read_only: Callable[[str], AbstractContextManager[None]],
) -> APIRouter:
    """The MCP routes for ``resource``, the canonical URL of ``POST /api/v1/mcp``, over ``tools`` and the built-in
    ``list_organizations``. A tool that ``agent_tool_problems`` reports stops the router being built.

    At most ``admitted_requests`` POSTs are served at once; the others wait up to ``admission_wait_seconds`` for a
    place (``_Admission``). ``on_server_error`` is told of each 5xx ``DomainError`` a tool meets, which the client gets
    as a tool error and the API's error handler therefore never sees (``module.py`` logs and reports it as that
    handler would). ``read_only(work)`` is entered around each tool's ``run``: every transaction opened inside it is
    read-only, and a write raises an error that names ``work`` (``module.py`` gives the database's own)."""
    offered = [*tools, LIST_ORGANIZATIONS]
    validate_agent_tools(offered)
    scopes = basic_scopes(offered)
    metadata_url = f"{resource}/oauth-protected-resource"
    challenge = f'Bearer resource_metadata="{metadata_url}"' + (f', scope="{" ".join(scopes)}"' if scopes else "")
    metadata: dict[str, Any] = {"resource": resource}
    if authorization_server:
        metadata["authorization_servers"] = [authorization_server]
    # The basic scopes only: the rest are asked for by the 403 of the call that needs one.
    metadata |= {"scopes_supported": list(scopes), "bearer_methods_supported": ["header"], "resource_name": server.name}
    dispatcher = _Dispatcher(auth, offered, server, metadata_url, on_server_error, read_only)
    admission = _Admission(admitted_requests, admission_wait_seconds)

    async def refuse_browsers(request: Request) -> None:
        # Any Origin, an empty one included: no browser page may call this endpoint (DNS rebinding, CSRF).
        if "origin" in request.headers:
            raise ForbiddenError("This endpoint serves MCP clients, not browser pages.")

    async def read_body(request: Request, agent: Annotated[AgentIdentity, Depends(auth.authenticate)]) -> bytes:
        # After the token is verified, so a bad token has nothing read, and before the admission place: a client that
        # stalls its body then holds no place, so it cannot lock the other users out by holding all of them.
        return await dispatcher.read(request, agent)

    async def admitted(_agent: Annotated[AgentIdentity, Depends(auth.authenticate)]) -> AsyncIterator[None]:
        # After the token is verified, so a bad token never takes a place; held until the request is answered.
        async with admission.place():
            yield

    async def limit(agent: Annotated[AgentIdentity, Depends(auth.authenticate)]) -> None:
        # A limit of its own: these POSTs are protocol reads and do not count as writes (SEC-09). Counted once the
        # request has its place, as a write is (write_limit.py), so a burst waits at the admission, not on threads.
        key = f"mcp:user:{agent.identity.external_user_id}"
        await run_in_threadpool(rate_limiter.hit, key, requests_per_minute, WINDOW_SECONDS)

    async def mcp(
        request: Request,
        agent: Annotated[AgentIdentity, Depends(auth.authenticate)],
        body: Annotated[bytes, Depends(read_body)],  # read once, by the dependency the route lists before admitted
    ) -> Response:
        return await dispatcher.respond(request, agent, body)

    async def protected_resource_metadata() -> JSONResponse:
        return JSONResponse(metadata)

    router = APIRouter(tags=["mcp"])
    router.add_api_route(
        MCP_PATH,
        mcp,
        methods=["POST"],
        dependencies=[
            Depends(refuse_browsers),
            requires(Access.OWN_ACCOUNT),
            Depends(read_body),
            Depends(admitted, scope="function"),
            Depends(limit),
        ],
        include_in_schema=False,
        route_class_override=_challenging(challenge),
    )
    # Public, as RFC 9728 means it: a client reads it before it holds a token.
    router.add_api_route(METADATA_PATH, protected_resource_metadata, methods=["GET"], include_in_schema=False)
    return router


def _challenging(challenge: str) -> type[APIRoute]:
    """A route class that answers an ``AuthenticationError`` with ``challenge`` in ``WWW-Authenticate`` instead of
    the kernel's bare ``Bearer``, so a 401 points an MCP client to the metadata and the scopes to ask for (RFC 9728
    §5.1). The body is the API's usual problem."""

    class ChallengingRoute(APIRoute):
        def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
            handler = super().get_route_handler()

            async def route(request: Request) -> Response:
                try:
                    return await handler(request)
                except AuthenticationError as exc:
                    return problem(exc.status, exc.code, exc.public_message, headers={"WWW-Authenticate": challenge})

            return route

    return ChallengingRoute


class _Admission:
    """At most ``places`` MCP requests at once, per event loop (an ASGI server runs one per process).

    The endpoint has no request-scoped transaction, so ``request_transaction``'s gate does not admit it; this is its
    own, with the same size and wait (``build_mcp``). A request past the places waits here, holding no thread and no
    connection, before its count takes a worker connection; if no place frees within the wait, it gets a 503, so a
    backlog cannot grow without bound. Without it, a burst from one client waited on threads for connections, and the
    database refused the excess with a 503 at once, other users' requests too (ADR-0004 §17, which rejected counting
    before admission for the same reason). A place is held while a call waits on Clerk for memberships: only MCP
    requests queue behind it.
    """

    def __init__(self, places: int, wait_seconds: float) -> None:
        self._places = places
        self._wait_seconds = wait_seconds
        self._gates: RunVar[anyio.Semaphore] = RunVar(f"mcp_admission_{id(self)}")

    def _gate(self) -> anyio.Semaphore:
        try:
            return self._gates.get()
        except LookupError:
            gate = anyio.Semaphore(self._places)
            self._gates.set(gate)
            return gate

    @asynccontextmanager
    async def place(self) -> AsyncIterator[None]:
        gate = self._gate()
        admitted = False
        with anyio.move_on_after(self._wait_seconds):
            await gate.acquire()
            admitted = True
        if not admitted:
            logger.warning("mcp_admission_timeout", extra={"limit": self._places})
            raise DependencyUnavailableError("The server is busy with other MCP requests. Try again shortly.")
        try:
            yield
        finally:
            gate.release()


@dataclass
class _Trace:
    """What the ``mcp_request`` log line says about one request: known names and codes only."""

    client_id: str
    method: str | None = None
    tool: str | None = None
    version: str | None = None
    outcome: str = "error"
    error_code: int | None = None  # a JSON-RPC error's code
    tool_error: str | None = None  # the code of the DomainError a tool met (NOT_FOUND, DEPENDENCY_UNAVAILABLE, ...)

    def log(self, status: int) -> None:
        logger.info(
            "mcp_request",
            extra={
                "mcp_method": self.method,
                "mcp_tool": self.tool,
                "mcp_outcome": self.outcome,
                "mcp_error_code": self.error_code,
                "mcp_tool_error": self.tool_error,
                "mcp_protocol_version": self.version,
                "mcp_client_id": self.client_id,
                "mcp_status": status,
            },
        )


class _Dispatcher:
    def __init__(
        self,
        auth: AgentAuth,
        tools: Sequence[AgentTool],
        server: ServerInfo,
        metadata_url: str,
        on_server_error: Callable[[DomainError], None],
        read_only: Callable[[str], AbstractContextManager[None]],
    ) -> None:
        self._auth = auth
        self._read_only = read_only
        self._tools = {tool.name: tool for tool in tools}
        # Each output is written by its declared model, as a route's response_model writes what its handler returns:
        # a subclass's own fields, which the outputSchema does not describe, are left out.
        self._outputs: dict[str, TypeAdapter[Any]] = {tool.name: TypeAdapter(tool.output) for tool in tools}
        self._descriptors = [_descriptor(tool) for tool in sorted(tools, key=lambda tool: tool.name)]
        self._server = server
        self._metadata_url = metadata_url
        self._on_server_error = on_server_error

    async def read(self, request: Request, agent: AgentIdentity) -> bytes:
        """The request's body (``_read_body``), read before the request waits for its admission place. A request
        that ends here, refused as too large (413) or failed, has its ``mcp_request`` line written here."""
        trace = _Trace(client_id=agent.client_id)
        try:
            return await _read_body(request)
        except PayloadTooLargeError:
            trace.outcome = "too_large"
            trace.log(413)
            raise
        except BaseException:
            trace.log(500)
            raise

    async def respond(self, request: Request, agent: AgentIdentity, body: bytes) -> Response:
        trace = _Trace(client_id=agent.client_id)
        status = 500
        try:
            response = await self._respond(request, body, agent, trace)
            status = response.status_code
            return response
        except AuthenticationError:  # the user's context could not be resolved: the route class answers 401
            trace.outcome, status = "unauthenticated", 401
            raise
        finally:
            trace.log(status)

    async def _respond(self, request: Request, body: bytes, agent: AgentIdentity, trace: _Trace) -> Response:
        try:
            message = domain.parse_message(body)
        except domain.ProtocolError as error:
            return _error(error, None, trace)
        trace.method = message.method if message.method in domain.KNOWN_METHODS else "other"
        if message.is_notification:
            trace.outcome = "accepted"
            return Response(status_code=202)
        era: domain.Era | None = None
        try:
            version = domain.served_version(message, request.headers.getlist(domain.VERSION_HEADER))
            trace.version, era = version, domain.era_of(version)
            if era is domain.Era.MODERN:
                headers = {name: request.headers.getlist(name) for name in (domain.METHOD_HEADER, domain.NAME_HEADER)}
                domain.check_modern_request(message, version, headers)
            if message.method not in domain.methods(version):
                raise domain.ProtocolError(domain.METHOD_NOT_FOUND, "Method not found.", request_id=message.id)
            if message.method == "tools/call":
                return await self._call(message, version, agent, trace)
            result = self._answer(message, version)
        except domain.ProtocolError as error:
            return _error(error, era, trace)
        trace.outcome = "ok"
        return JSONResponse(domain.result_response(message.id, result))

    def _answer(self, message: domain.Message, version: str) -> dict[str, Any]:
        if message.method == "server/discover":
            return service.discover(self._server)
        if message.method == "initialize":
            return service.initialize(version, self._server)
        if message.method == "ping":
            return {}
        return service.tools_list(self._descriptors, message.params, version, self._server, message.id)

    async def _call(self, message: domain.Message, version: str, agent: AgentIdentity, trace: _Trace) -> Response:
        tool = self._tools.get(domain.tool_name(message))
        if tool is None:
            raise domain.ProtocolError(domain.INVALID_PARAMS, "Unknown tool.", request_id=message.id)
        trace.tool = tool.name
        arguments = message.params.get("arguments", {})
        if not isinstance(arguments, dict):
            raise domain.ProtocolError(
                domain.INVALID_PARAMS, "Invalid params: arguments is an object.", request_id=message.id
            )
        # The tool's own scopes, before its arguments are read. The challenge also asks for the organizations scope
        # when the arguments seem to name an organization, so one step-up is enough.
        if not set(tool.scopes) <= agent.scopes:
            trace.outcome = "insufficient_scope"
            return self._insufficient_scope(
                _needed_scopes(tool, names_organization=_names_organization(tool, arguments))
            )
        try:
            args = tool.input.model_validate(arguments)
        except ValidationError as exc:
            trace.outcome = "invalid_arguments"
            found = exc.errors(include_url=False, include_input=False, include_context=False)
            text = service.invalid_arguments_text([(error["loc"], error["type"]) for error in found])
            return _result(message, service.tool_error(text, version, self._server))
        # The organization the call acts in is the validated one: an alias, a default or a validator of the tool's
        # input cannot make it differ from the one the organizations scope was checked for.
        org_id = getattr(args, ORG_ID_ARGUMENT, None) if tool.takes_organization else None
        if not (needed := _needed_scopes(tool, names_organization=org_id is not None)) <= agent.scopes:
            trace.outcome = "insufficient_scope"
            return self._insufficient_scope(needed)
        result = await run_in_threadpool(self._run, tool, args, org_id, agent, version, trace)
        return _result(message, result)

    def _run(
        self, tool: AgentTool, args: StrictInput, org_id: str | None, agent: AgentIdentity, version: str, trace: _Trace
    ) -> dict[str, Any]:
        """Resolve the context and run the tool, in one thread, so the recording sees what the tool evaluates."""
        if tool.requirement is Access.ANY_MEMBER and org_id is None:
            trace.outcome = "invalid_arguments"
            text = "This tool acts in an organization: pass an org_id that list_organizations names."
            return service.tool_error(text, version, self._server)
        with recording_evaluations() as evaluated:
            try:
                if org_id is not None and org_id not in agent.granted_org_ids:
                    # The organizations the user let this client act in narrow every call, whatever the resolver checks
                    # (AgentAuth.organization does too): any other is answered as one that does not exist (TEN-05).
                    raise NotFoundError()
                # Resolving the context writes the identity mirror (a user seen first, memberships re-read), so it runs
                # before the tool, in transactions of its own; list_organizations only resolves contexts.
                ctx = self._auth.organization(agent, org_id) if org_id is not None else self._auth.personal(agent)
                if tool is LIST_ORGANIZATIONS:
                    try:
                        output: BaseModel = self._organizations(agent)
                    finally:
                        # Resolving each organization put it on the request's log line (OBS-04): the call acts for the
                        # user alone, so the line names no organization, whichever was checked last, even if one failed.
                        bind_tenant(ctx.user_id, ctx.org_id)
                else:
                    # Tools are read-only (DEC-016, AGT-05): the database refuses a write of the use case, whatever the
                    # tool declares, and the error that raises is no DomainError, so the call fails closed (500).
                    with self._read_only(f"Agent tool {tool.name!r}"):
                        output = tool.run(ctx, args)
            except AuthenticationError:
                raise
            except DomainError as exc:
                trace.outcome, trace.tool_error = "tool_error", exc.code
                if exc.status >= 500:
                    self._on_server_error(exc)
                # The code and the public message the HTTP API gives for it, as a result the model can act on.
                return service.tool_error(f"{exc.code}: {exc.public_message}", version, self._server)
        # The rule a route's declaration is held to (TEN-02, Requires), with the organization the call acts in as the
        # route's {org_id}: a Permission must be granted in the context the call resolved, not one built by hand;
        # ANY_MEMBER needs that organization's context resolved. Within a request, ``evaluated`` is its record.
        if (unmet := evaluated.unmet(tool.requirement, org_id)) is not None:
            raise RuntimeError(f"Agent tool {tool.name!r}: {unmet}")
        if not isinstance(output, tool.output):
            raise TypeError(f"Agent tool {tool.name!r} returned a {type(output).__name__}, not {tool.output.__name__}.")
        written = self._outputs[tool.name].dump_python(output, mode="json", by_alias=True)
        result = service.tool_output(written, version, self._server)
        trace.outcome = "result_too_large" if result["isError"] else "ok"
        return result

    def _organizations(self, agent: AgentIdentity) -> Organizations:
        found = service.list_organizations(agent.granted_org_ids, lambda org: self._auth.organization(agent, org))
        return Organizations.model_validate({"organizations": found})

    def _insufficient_scope(self, needed: frozenset[str]) -> JSONResponse:
        """403 with the scopes this call needs, so the client can ask the user for them (step-up, RFC 6750 §3.1)."""
        challenge = (
            f'Bearer error="insufficient_scope", scope="{" ".join(sorted(needed))}", '
            f'resource_metadata="{self._metadata_url}"'
        )
        return problem(
            403,
            ForbiddenError.code,
            "The access token lacks a scope this tool needs.",
            headers={"WWW-Authenticate": challenge},
        )


def _needed_scopes(tool: AgentTool, *, names_organization: bool) -> frozenset[str]:
    """The tool's scopes, and the organizations scope when the call names an organization."""
    needed = set(tool.scopes)
    if names_organization:
        needed.add(domain.ORGANIZATIONS_SCOPE)
    return frozenset(needed)


def _names_organization(tool: AgentTool, arguments: Mapping[str, Any]) -> bool:
    """Whether arguments not yet validated seem to name an organization: a hint for a challenge, never a decision."""
    return tool.takes_organization and arguments.get(ORG_ID_ARGUMENT) is not None


def _descriptor(tool: AgentTool) -> dict[str, Any]:
    return {
        "name": tool.name,
        "title": tool.title,
        "description": tool.description,
        "inputSchema": tool.input.model_json_schema(),
        "outputSchema": tool.output.model_json_schema(mode="serialization"),
        # Every tool is read-only until write tools are decided (DEC-016, AGT-05).
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False},
    }


async def _read_body(request: Request) -> bytes:
    """The body, refused with 413 past ``MAX_BODY_BYTES`` before more of it is read."""
    declared = request.headers.get("content-length", "")
    if declared.isascii() and declared.isdigit() and int(declared) > domain.MAX_BODY_BYTES:
        raise PayloadTooLargeError()
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > domain.MAX_BODY_BYTES:
            raise PayloadTooLargeError()
    return bytes(body)


def _result(message: domain.Message, result: dict[str, Any]) -> JSONResponse:
    return JSONResponse(domain.result_response(message.id, result))


def _error(error: domain.ProtocolError, era: domain.Era | None, trace: _Trace) -> JSONResponse:
    trace.outcome, trace.error_code = "rpc_error", error.code
    return JSONResponse(domain.error_response(error), status_code=domain.http_status(error.code, era))
