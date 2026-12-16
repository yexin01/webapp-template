"""What a module offers to AI agents, and how the MCP surface authenticates them (DEC-016).

A module contributes ``AgentTool`` objects next to its routers. Like a route, each tool declares
exactly one requirement (TEN-02): a ``Permission`` its domain registers, or an ``Access`` kind. The
MCP module runs a tool with a ``TenantContext`` that the identity module resolves, inside the same
fail-closed evaluation as ``requires`` (``app.kernel.http.auth``), so the module's use case still
decides through ``authorize()``. The OAuth scopes of the token and the organizations the user
consented to only narrow what a call may reach; they never grant anything.

Tools are read-only until the owner decides on write tools (DEC-016): a tool not declared read-only
stops the application from starting, as an invalid tool does. The database enforces it: the MCP
module runs each tool inside ``app.kernel.infrastructure.db.read_only_transactions``, so every
transaction its use case opens, in the tool's thread or one given its context, is read-only, and a
tool that writes fails closed (500), whatever it declares. The tool manifest test
(tests/integration/test_mcp.py) also calls every contributed tool and fails if the call changed a
table other than those serving it.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Annotated, Any, Protocol

from pydantic import BaseModel, RootModel, TypeAdapter, ValidationError
from pydantic.fields import FieldInfo

from app.kernel.authorization import Access, Permission
from app.kernel.http.schemas import StrictInput

# canonical_resource is defined beside http_origin, whose rule it follows, so a module's settings may use it too.
from app.kernel.infrastructure.config import canonical_resource as canonical_resource
from app.kernel.tenancy import TenantContext, VerifiedIdentity

# A tool's argument that names the organization to act in; without it the tool acts in the personal context.
ORG_ID_ARGUMENT = "org_id"

_TOOL_NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
# RFC 6749 §3.3: scope-token = 1*( %x21 / %x23-5B / %x5D-7E ), bounded here. The tools' own scopes and the scopes
# an access token carries are held to this one grammar.
_SCOPE_TOKEN = re.compile(r"^[\x21\x23-\x5b\x5d-\x7e]{1,128}$")


@dataclass(frozen=True, slots=True)
class AgentIdentity:
    """A verified OAuth access token: the user, the client acting for them, and what they consented to.

    ``granted_org_ids`` are the Clerk organization IDs the user chose at consent. Each is still
    checked against the membership mirror (DEC-009) before it is used.
    """

    identity: VerifiedIdentity
    client_id: str
    scopes: frozenset[str]
    granted_org_ids: frozenset[str]


class AgentTokenVerifier(Protocol):
    def verify(self, token: str) -> AgentIdentity: ...


@dataclass(frozen=True, slots=True)
class AgentAuth:
    """The agent half of the authentication contract; ``AuthDeps`` is the session half.

    - ``authenticate`` is a FastAPI dependency that verifies the bearer access token.
    - ``personal`` resolves the caller's personal context.
    - ``organization`` resolves an organization the user consented to and belongs to; any other
      answers ``NotFoundError``, as an unknown one does (TEN-05).
    """

    authenticate: Callable[..., AgentIdentity]
    personal: Callable[[AgentIdentity], TenantContext]
    organization: Callable[[AgentIdentity, str], TenantContext]


@dataclass(frozen=True)
class AgentTool:
    """One read-only operation offered to agents.

    ``scopes`` default to the name of the requirement's ``Permission`` (``project:read``). A
    ``basic`` tool's scopes are the ones the MCP surface names up front, in its ``401`` challenge
    and its metadata; any other scope is asked for by the ``403`` of the call that needs it.
    ``run(ctx, args)`` calls the same use case as the route and adds no authorization of its own.
    """

    name: str
    title: str
    description: str
    input: type[StrictInput]
    output: type[BaseModel]
    requirement: Permission | Access
    run: Callable[[TenantContext, Any], BaseModel]
    scopes: tuple[str, ...] = ()
    basic: bool = False
    read_only: bool = True

    def __post_init__(self) -> None:
        if not self.scopes and isinstance(self.requirement, Permission):
            object.__setattr__(self, "scopes", (self.requirement.name,))

    @property
    def takes_organization(self) -> bool:
        """Whether a call may name an organization (``org_id``); without one it acts for the user alone."""
        model = self.input
        return isinstance(model, type) and issubclass(model, BaseModel) and ORG_ID_ARGUMENT in model.model_fields


def agent_tool_problems(tools: Sequence[AgentTool]) -> list[str]:
    """What is wrong with a set of tools, one line per problem; empty when they may be offered.

    A requirement is checked here for its kind and its fit. Whether a ``Permission`` is one a module registers is
    checked by the composition root, which alone knows the modules: startup refuses a tool, as a route, that declares
    one no module's ``domain.py`` defines (``app.bootstrap.registered_permissions``, TEN-02)."""
    problems: list[str] = []
    seen: set[str] = set()
    for tool in tools:
        where = f"agent tool {tool.name!r}"
        if not _TOOL_NAME.fullmatch(tool.name):
            problems.append(f"{where}: a name is lower case, starts with a letter, and has at most 64 characters")
        if tool.name in seen:
            problems.append(f"{where}: another tool has the same name")
        seen.add(tool.name)
        if not tool.title.strip() or not tool.description.strip():
            problems.append(f"{where}: needs a title and a description")
        if not (isinstance(tool.input, type) and issubclass(tool.input, StrictInput)):
            problems.append(f"{where}: its input must be a StrictInput model")
        output = tool.output
        if not (isinstance(output, type) and issubclass(output, BaseModel)) or issubclass(output, RootModel):
            # MCP's structuredContent and outputSchema are JSON objects; a RootModel's JSON need not be one.
            problems.append(f"{where}: its output must be a pydantic model with fields, not a RootModel")
        if not tool.scopes:
            problems.append(f"{where}: declares no scope")
        problems += [
            f"{where}: {scope!r} is not an OAuth scope token" for scope in tool.scopes if not is_scope_token(scope)
        ]
        problems += _requirement_problems(tool, where)
        if not tool.read_only:
            problems.append(f"{where}: only read-only tools are offered until write tools are decided (DEC-016)")
    return problems


def is_scope_token(scope: object) -> bool:
    """Whether ``scope`` is one OAuth scope token (RFC 6749 §3.3), at most 128 characters long."""
    return isinstance(scope, str) and _SCOPE_TOKEN.fullmatch(scope) is not None


def _requirement_problems(tool: AgentTool, where: str) -> list[str]:
    requirement = tool.requirement
    if isinstance(requirement, Permission):
        return []
    if requirement is Access.OPERATOR:
        return [f"{where}: operator operations are not offered to agents"]
    if not isinstance(requirement, Access):
        return [f"{where}: declares {requirement!r}, not a Permission or an Access kind"]
    names_organization = tool.takes_organization
    if requirement is Access.ANY_MEMBER:
        field = tool.input.model_fields.get(ORG_ID_ARGUMENT) if names_organization else None
        # A required argument may still accept null, which would run the tool for the user alone.
        if field is None or not field.is_required() or _admits_null(field):
            return [f"{where}: {requirement.value!r} needs a required {ORG_ID_ARGUMENT!r} argument that is never null"]
    elif names_organization:
        return [f"{where}: {requirement.value!r} acts for the user alone, so it takes no {ORG_ID_ARGUMENT!r}"]
    return []


def _admits_null(field: FieldInfo) -> bool:
    """Whether validation lets a null through as this field's value, asked of pydantic itself, so every way of
    writing the type counts (``str | None``, ``Any``, ``Literal[..., None]``, a ``type`` alias of one). A type for
    which no validator can be built here counts as one that does: refused, never let through."""
    annotation: Any = field.annotation  # pydantic types it as optional; a field it built has one
    if field.metadata:
        annotation = Annotated[annotation, *field.metadata]
    try:
        TypeAdapter(annotation).validate_python(None)
    except ValidationError:
        return False
    except Exception:  # noqa: BLE001 - see the docstring: fail closed
        return True
    return True


def validate_agent_tools(tools: Sequence[AgentTool]) -> None:
    """Refuse to start with a tool that ``agent_tool_problems`` reports."""
    if problems := agent_tool_problems(tools):
        raise ValueError("invalid agent tools: " + "; ".join(problems))


def basic_scopes(tools: Sequence[AgentTool]) -> tuple[str, ...]:
    """The scopes of the ``basic`` tools, sorted and once each."""
    return tuple(sorted({scope for tool in tools if tool.basic for scope in tool.scopes}))
