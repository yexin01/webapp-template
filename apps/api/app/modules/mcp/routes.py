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
the message is answered. A tool, a resource (AGT-09) and a prompt (AGT-10) run as the module's route
would: in the context the identity module resolves, inside a recording of the permissions evaluated, so one
whose declared permission nothing evaluated fails closed (500). The use case runs with every transaction it opens
read-only, in its thread or one given its context (``read_only_transactions``), so one that writes fails
closed too (500); counting the request and resolving the context, which
write the request counters and the identity mirror, happen before, in transactions of their own. The token's
scopes and the organizations the user consented to only narrow what a call may reach, and the dispatcher checks
both itself, before any context is resolved: a scope the call lacks is a 403 that asks for it, an organization
outside the grant a NOT_FOUND. A resource that is not the caller's to read, for whatever reason, is answered as
one that does not exist.

One ``mcp_request`` log line per answered request names the method, the tool, the resource's kind or the prompt,
the outcome, the protocol version and the OAuth client; never a URI, a cursor, an argument, a result or a token.
"""

# No ``from __future__ import annotations`` here: FastAPI must evaluate the annotations of the dependencies
# and the endpoint that ``build_router`` defines.

import logging
from collections.abc import AsyncIterator, Callable, Coroutine, Iterable, Mapping, Sequence
from contextlib import AbstractContextManager, asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

import anyio
from anyio.lowlevel import RunVar
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field, TypeAdapter, ValidationError
from starlette.concurrency import run_in_threadpool

from app.kernel.application.rate_limit import RateLimiter
from app.kernel.authorization import Access, EvaluationRecord, Permission, authorize, recording_evaluations
from app.kernel.errors import (
    AuthenticationError,
    DependencyUnavailableError,
    DomainError,
    ForbiddenError,
    NotFoundError,
)
from app.kernel.http.agent_resources import (
    AgentPrompt,
    AgentResource,
    PromptText,
    basic_resource_scopes,
    validate_agent_resources,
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
from app.kernel.pagination import PageCursor
from app.kernel.request_context import bind_tenant
from app.kernel.tenancy import Role, TenantContext
from app.modules.mcp import domain, service
from app.modules.mcp.service import ResourceKind, ServerInfo

logger = logging.getLogger(__name__)

MCP_PATH = "/mcp"
METADATA_PATH = "/mcp/oauth-protected-resource"
WINDOW_SECONDS = 60
NOT_FOUND = "Resource not found."
NOTHING_FOUND_FOR_A_PROMPT = "Invalid params: what the prompt's arguments name was not found."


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
    resources: Sequence[AgentResource] = (),
    prompts: Sequence[AgentPrompt] = (),
) -> APIRouter:
    """The MCP routes for ``resource``, the canonical URL of ``POST /api/v1/mcp``, over ``tools`` and the built-in
    ``list_organizations``, and over ``resources`` and ``prompts``. One that breaks its contract
    (``agent_tool_problems``, ``agent_resource_problems``, ``agent_prompt_problems``) stops the router being built.

    At most ``admitted_requests`` POSTs are served at once; the others wait up to ``admission_wait_seconds`` for a
    place (``_Admission``). ``on_server_error`` is told of each 5xx ``DomainError`` a tool, a resource or a prompt
    meets, which the client gets as a tool error or a JSON-RPC error and the API's error handler therefore never sees
    (``module.py`` logs and reports it as that handler would). ``read_only(work)`` is entered around each tool's
    ``run`` and each resource's list and read: every transaction opened inside it is read-only, and a write raises an
    error that names ``work`` (``module.py`` gives the database's own)."""
    offered = [*tools, LIST_ORGANIZATIONS]
    validate_agent_tools(offered)
    validate_agent_resources(resources, prompts)
    scopes = tuple(sorted({*basic_scopes(offered), *basic_resource_scopes(resources)}))
    metadata_url = f"{resource}/oauth-protected-resource"
    challenge = f'Bearer resource_metadata="{metadata_url}"' + (f', scope="{" ".join(scopes)}"' if scopes else "")
    metadata: dict[str, Any] = {"resource": resource}
    if authorization_server:
        metadata["authorization_servers"] = [authorization_server]
    # The basic scopes only: the rest are asked for by the 403 of the call that needs one.
    metadata |= {"scopes_supported": list(scopes), "bearer_methods_supported": ["header"], "resource_name": server.name}
    dispatcher = _Dispatcher(auth, offered, resources, prompts, server, metadata_url, on_server_error, read_only)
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
    resource: str | None = None  # the kind of resource read, one that is offered
    prompt: str | None = None  # the name of the prompt asked for, one that is offered
    version: str | None = None
    outcome: str = "error"
    error_code: int | None = None  # a JSON-RPC error's code
    tool_error: str | None = None  # the code of the DomainError a tool, a read or a prompt met

    def log(self, status: int) -> None:
        logger.info(
            "mcp_request",
            extra={
                "mcp_method": self.method,
                "mcp_tool": self.tool,
                "mcp_resource": self.resource,
                "mcp_prompt": self.prompt,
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
        resources: Sequence[AgentResource],
        prompts: Sequence[AgentPrompt],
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
        self._resources = {resource.kind: resource for resource in resources}
        self._kinds = [ResourceKind(r.kind, r.name, r.title, r.description, r.mime_type) for r in resources]
        self._prompts = {prompt.name: prompt for prompt in prompts}
        self._prompt_descriptors = [_prompt_descriptor(p) for p in sorted(prompts, key=lambda p: p.name)]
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
            match message.method:
                case "tools/call":
                    return await self._call(message, version, agent, trace)
                case "resources/list":
                    return await self._list_resources(message, version, agent, trace)
                case "resources/read":
                    return await self._read_resource(message, version, agent, trace)
                case "prompts/get":
                    return await self._get_prompt(message, version, agent, trace)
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
        if message.method == "resources/templates/list":
            return service.templates_list(self._kinds, message.params, version, self._server, message.id)
        if message.method == "prompts/list":
            return service.prompts_list(self._prompt_descriptors, message.params, version, self._server, message.id)
        return service.tools_list(self._descriptors, message.params, version, self._server, message.id)

    async def _call(self, message: domain.Message, version: str, agent: AgentIdentity, trace: _Trace) -> Response:
        tool = self._tools.get(domain.request_name(message))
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

    # -- Resources (AGT-09) --------------------------------------------------------------------------------------

    async def _list_resources(
        self, message: domain.Message, version: str, agent: AgentIdentity, trace: _Trace
    ) -> Response:
        cursor = message.params.get("cursor")
        position = domain.decode_position(cursor) if isinstance(cursor, str) else None
        if cursor is not None and position is None:
            raise domain.ProtocolError(
                domain.INVALID_PARAMS, "Invalid params: the cursor is not this server's.", request_id=message.id
            )
        # Only what the token may read is listed; organizations only with the scope that lets a call name one.
        readable = [kind for kind in self._kinds if set(self._resources[kind.kind].scopes) <= agent.scopes]
        organizations = sorted(agent.granted_org_ids) if domain.ORGANIZATIONS_SCOPE in agent.scopes else []
        return await run_in_threadpool(
            self._run_list, readable, organizations, position, message, version, agent, trace
        )

    def _run_list(
        self,
        kinds: Sequence[ResourceKind],
        organizations: Sequence[str],
        position: domain.ListPosition | None,
        message: domain.Message,
        version: str,
        agent: AgentIdentity,
        trace: _Trace,
    ) -> Response:
        with recording_evaluations() as evaluated:
            try:
                personal = self._auth.personal(agent)

                def resolve(org: str | None) -> TenantContext | None:
                    if org is None:
                        return personal
                    try:
                        return self._auth.organization(agent, org)
                    except NotFoundError:  # left since the grant, or never joined
                        return None

                def entries(
                    ctx: TenantContext, kind: str, limit: int, after: PageCursor | None
                ) -> list[tuple[UUID, str, datetime]]:
                    resource = self._resources[kind]
                    try:
                        with self._read_only(f"Agent resource {kind!r}"):
                            found = resource.entries(ctx, limit, after)
                    except ForbiddenError:  # a role that may not read this kind sees none of it
                        return []
                    self._met(f"Agent resource {kind!r}", evaluated, resource.requirement, ctx.external_org_id)
                    return [(entry.record_id, entry.name, entry.created_at) for entry in found]

                try:
                    listed, cursor = service.list_resources(
                        kinds, organizations, position, resolve=resolve, entries=entries, request_id=message.id
                    )
                finally:
                    # The call acts for the user alone, whichever organizations were read (OBS-04).
                    bind_tenant(personal.user_id, None)
            except AuthenticationError:
                raise
            except DomainError as exc:
                return self._failed(exc, message, version, trace)
        trace.outcome = "ok"
        return _result(message, service.resources_list_result(listed, cursor, version, self._server))

    async def _read_resource(
        self, message: domain.Message, version: str, agent: AgentIdentity, trace: _Trace
    ) -> Response:
        ref = domain.parse_resource_uri(domain.request_name(message))
        resource = None if ref is None else self._resources.get(ref.kind)
        if ref is None or resource is None:
            return self._not_found(message, version, trace)
        trace.resource = resource.kind
        needed = _needed(resource.scopes, names_organization=ref.org_id is not None)
        if not needed <= agent.scopes:
            trace.outcome = "insufficient_scope"
            return self._insufficient_scope(needed)
        return await run_in_threadpool(self._run_read, resource, ref, message, version, agent, trace)

    def _run_read(
        self,
        resource: AgentResource,
        ref: domain.ResourceRef,
        message: domain.Message,
        version: str,
        agent: AgentIdentity,
        trace: _Trace,
    ) -> Response:
        with recording_evaluations() as evaluated:
            try:
                found = self._read_record(resource, ref, self._context(agent, ref.org_id), evaluated)
            except (NotFoundError, ForbiddenError):
                return self._not_found(message, version, trace)
            except AuthenticationError:
                raise
            except DomainError as exc:
                return self._failed(exc, message, version, trace)
        result = service.read_result(found, version, self._server)
        if result is None:
            return self._too_large(message, version, trace)
        trace.outcome = "ok"
        return _result(message, result)

    def _context(self, agent: AgentIdentity, org_id: str | None) -> TenantContext:
        """The context a read acts in, resolved by the identity module; NotFoundError for an organization the user
        did not let this client act in, or is not in (TEN-05)."""
        if org_id is None:
            return self._auth.personal(agent)
        if org_id not in agent.granted_org_ids:
            raise NotFoundError()
        return self._auth.organization(agent, org_id)

    def _read_record(
        self, resource: AgentResource, ref: domain.ResourceRef, ctx: TenantContext, evaluated: EvaluationRecord
    ) -> service.Found:
        """One record, read by its module's use case in read-only transactions (AGT-05)."""
        where = f"Agent resource {resource.kind!r}"
        with self._read_only(where):
            content = resource.read(ctx, ref.record_id)
        self._met(where, evaluated, resource.requirement, ref.org_id)
        return service.Found(domain.resource_uri(ref), resource.mime_type, content.value, content.truncated)

    # -- Prompts (AGT-10) ----------------------------------------------------------------------------------------

    async def _get_prompt(self, message: domain.Message, version: str, agent: AgentIdentity, trace: _Trace) -> Response:
        prompt = self._prompts.get(domain.request_name(message))
        if prompt is None:
            raise domain.ProtocolError(domain.INVALID_PARAMS, "Unknown prompt.", request_id=message.id)
        trace.prompt = prompt.name
        arguments = message.params.get("arguments", {})
        if not isinstance(arguments, dict) or not all(isinstance(value, str) for value in arguments.values()):
            raise domain.ProtocolError(
                domain.INVALID_PARAMS, "Invalid params: arguments is an object of strings.", request_id=message.id
            )
        # The prompt's scopes and those of the records it may attach, before its arguments are read.
        scopes = {*prompt.scopes, *(s for kind in prompt.attaches for s in self._resources[kind].scopes)}
        named = prompt.takes_organization and ORG_ID_ARGUMENT in arguments
        if not (needed := _needed(scopes, names_organization=named)) <= agent.scopes:
            trace.outcome = "insufficient_scope"
            return self._insufficient_scope(needed)
        try:
            args = prompt.input.model_validate(arguments)
        except ValidationError as exc:
            return self._invalid_arguments(prompt, exc, message, version, trace)
        # As for a tool: the organization acted in is the validated one.
        org_id = getattr(args, ORG_ID_ARGUMENT, None) if prompt.takes_organization else None
        if not (needed := _needed(scopes, names_organization=org_id is not None)) <= agent.scopes:
            trace.outcome = "insufficient_scope"
            return self._insufficient_scope(needed)
        return await run_in_threadpool(self._run_prompt, prompt, args, org_id, message, version, agent, trace)

    def _run_prompt(
        self,
        prompt: AgentPrompt,
        args: StrictInput,
        org_id: str | None,
        message: domain.Message,
        version: str,
        agent: AgentIdentity,
        trace: _Trace,
    ) -> Response:
        where = f"Agent prompt {prompt.name!r}"
        with recording_evaluations() as evaluated:
            try:
                ctx = self._context(agent, org_id)
                # ``render`` gets no context, but it may close over a service: it writes no more than a read does.
                with self._read_only(where):
                    said: PromptText = prompt.render(args)
                attached = []
                for record in said.attached:
                    if record.kind not in prompt.attaches:
                        raise RuntimeError(f"{where} attaches {record.kind!r}, which it does not declare")
                    ref = domain.ResourceRef(record.kind, record.record_id, org_id)
                    attached.append(self._read_record(self._resources[record.kind], ref, ctx, evaluated))
                # After the reads, so that each read is held to its own evaluation and not to this one.
                authorize(ctx, prompt.requirement)
            except (NotFoundError, ForbiddenError):
                error = domain.ProtocolError(domain.INVALID_PARAMS, NOTHING_FOUND_FOR_A_PROMPT, request_id=message.id)
                return _error(error, domain.era_of(version), trace, outcome="not_found")
            except AuthenticationError:
                raise
            except DomainError as exc:
                return self._failed(exc, message, version, trace)
        self._met(where, evaluated, prompt.requirement, org_id)
        result = service.prompt_result(prompt.description, said.text, attached, version, self._server)
        if result is None:
            return self._too_large(message, version, trace, "prompt")
        trace.outcome = "ok"
        return _result(message, result)

    def _invalid_arguments(
        self, prompt: AgentPrompt, exc: ValidationError, message: domain.Message, version: str, trace: _Trace
    ) -> Response:
        """-32602 naming the prompt's own arguments and the kind of error: never a value, or a key the client made."""
        fields = prompt.input.model_fields
        found = [
            (error["loc"] if not error["loc"] or error["loc"][0] in fields else ("(unknown argument)",), error["type"])
            for error in exc.errors(include_url=False, include_input=False, include_context=False)
        ]
        text = service.invalid_arguments_text(found, see="the prompt's arguments")
        error = domain.ProtocolError(domain.INVALID_PARAMS, text, request_id=message.id)
        return _error(error, domain.era_of(version), trace, outcome="invalid_arguments")

    # -- Answers -------------------------------------------------------------------------------------------------

    def _met(self, where: str, evaluated: EvaluationRecord, requirement: Permission, org_id: str | None) -> None:
        """The rule a route's declaration is held to (TEN-02), for a resource's list or read and a prompt: its
        permission granted in the context resolved for ``org_id`` (None: the personal one), else a 500."""
        if (unmet := evaluated.unmet(requirement, org_id)) is not None:
            raise RuntimeError(f"{where}: {unmet}")

    def _not_found(self, message: domain.Message, version: str, trace: _Trace) -> JSONResponse:
        """Every resource the caller may not read is answered as one that does not exist, its URI not repeated."""
        era = domain.era_of(version)
        code = domain.RESOURCE_NOT_FOUND if era is domain.Era.LEGACY else domain.INVALID_PARAMS
        return _error(domain.ProtocolError(code, NOT_FOUND, request_id=message.id), era, trace, outcome="not_found")

    def _too_large(self, message: domain.Message, version: str, trace: _Trace, what: str = "resource") -> JSONResponse:
        text = f"The {what} is larger than this server returns."
        error = domain.ProtocolError(domain.INTERNAL_ERROR, text, request_id=message.id)
        return _error(error, domain.era_of(version), trace, outcome="result_too_large")

    def _failed(self, exc: DomainError, message: domain.Message, version: str, trace: _Trace) -> JSONResponse:
        """A use case's error for a resource or a prompt: -32603 with the code and public message the HTTP API gives
        for it (a tool gives them as its result)."""
        if exc.status >= 500:
            self._on_server_error(exc)
        trace.tool_error = exc.code
        error = domain.ProtocolError(domain.INTERNAL_ERROR, f"{exc.code}: {exc.public_message}", request_id=message.id)
        return _error(error, domain.era_of(version), trace, outcome="error")

    def _insufficient_scope(self, needed: frozenset[str]) -> JSONResponse:
        """403 with the scopes this call needs, so the client can ask the user for them (step-up, RFC 6750 §3.1)."""
        challenge = (
            f'Bearer error="insufficient_scope", scope="{" ".join(sorted(needed))}", '
            f'resource_metadata="{self._metadata_url}"'
        )
        return problem(
            403,
            ForbiddenError.code,
            "The access token lacks a scope this request needs.",
            headers={"WWW-Authenticate": challenge},
        )


def _needed_scopes(tool: AgentTool, *, names_organization: bool) -> frozenset[str]:
    return _needed(tool.scopes, names_organization=names_organization)


def _needed(scopes: Iterable[str], *, names_organization: bool) -> frozenset[str]:
    """``scopes``, and the organizations scope when the call names an organization."""
    needed = set(scopes)
    if names_organization:
        needed.add(domain.ORGANIZATIONS_SCOPE)
    return frozenset(needed)


def _names_organization(tool: AgentTool, arguments: Mapping[str, Any]) -> bool:
    """Whether arguments not yet validated seem to name an organization: a hint for a challenge, never a decision."""
    return tool.takes_organization and arguments.get(ORG_ID_ARGUMENT) is not None


def _prompt_descriptor(prompt: AgentPrompt) -> dict[str, Any]:
    arguments = [
        {"name": name}
        | ({"description": field.description} if field.description else {})
        | {"required": field.is_required()}
        for name, field in prompt.input.model_fields.items()
    ]
    return {"name": prompt.name, "title": prompt.title, "description": prompt.description, "arguments": arguments}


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


def _error(
    error: domain.ProtocolError, era: domain.Era | None, trace: _Trace, *, outcome: str = "rpc_error"
) -> JSONResponse:
    trace.outcome, trace.error_code = outcome, error.code
    return JSONResponse(domain.error_response(error), status_code=domain.http_status(error.code, era))
