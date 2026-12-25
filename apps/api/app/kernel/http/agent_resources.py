"""The resources and prompts a module offers to AI agents, beside its tools (AGT-09, AGT-10).

A module builds its ``AgentResource``s and ``AgentPrompt``s as it builds its ``AgentTool``s and passes them in its
``Contribution``; the ``mcp`` module serves them with MCP's ``resources/*`` and ``prompts/*`` methods. The rules are
the tools': each declares a ``Permission`` its domain registers, the MCP module resolves the context and runs the read
in a read-only transaction, and the module's use case still decides through ``authorize()``.

A module never writes a URI: it names a kind and a record's ID. The MCP module writes ``app://{kind}/{id}`` for one of
the caller's own records and ``app://orgs/{org_id}/{kind}/{id}`` for an organization's, and reads them back. A prompt's
text comes from the module's own code and the caller's arguments only; a record goes into a prompt as an attached
resource, which the MCP module reads as ``resources/read`` does, with the caller's rights.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from app.kernel.authorization import Permission
from app.kernel.http.agent_tools import ORG_ID_ARGUMENT, is_scope_token
from app.kernel.http.schemas import StrictInput
from app.kernel.pagination import PageCursor
from app.kernel.tenancy import TenantContext

# The URI's segment for a kind, as the MCP module parses one (a test holds the two patterns to each other).
KIND_PATTERN = re.compile(r"[a-z][a-z0-9_-]{0,63}")
RESERVED_KIND = "orgs"  # what an organization's URI starts with
_NAME = re.compile(r"[a-z][a-z0-9_]{0,63}")
_MIME_TYPE = re.compile(r"[a-z]+/[a-z0-9.+-]{1,100}")
_BOUNDED_FORMATS = frozenset({"uuid", "date", "date-time", "time"})  # a string format that bounds its length


@dataclass(frozen=True, slots=True)
class ResourceEntry:
    """One record the caller may read, as the resource list shows it."""

    record_id: UUID
    name: str  # as a person knows the record; the MCP module cleans and bounds it
    created_at: datetime  # with record_id, where the next page goes on


@dataclass(frozen=True, slots=True)
class ResourceContent:
    """What a record's resource holds: a text, or an object sent as JSON."""

    value: str | Mapping[str, Any]
    truncated: bool = False  # the module left some of the text out


@dataclass(frozen=True)
class AgentResource:
    """One kind of record that agents may read.

    ``entries(ctx, limit, after)`` lists the context's records newest first, after ``after``, as a list route does;
    ``read(ctx, record_id)`` returns one, and raises ``NotFoundError`` for one that is not the context's. Both call
    the same use case as a route and add no authorization of their own. ``scopes`` default to the permission's name;
    a ``basic`` resource's are asked for up front, as a basic tool's are.
    """

    kind: str
    name: str  # the URI template's name, as in "project"
    title: str
    description: str
    mime_type: str
    requirement: Permission
    entries: Callable[[TenantContext, int, PageCursor | None], Sequence[ResourceEntry]]
    read: Callable[[TenantContext, UUID], ResourceContent]
    scopes: tuple[str, ...] = ()
    basic: bool = False

    def __post_init__(self) -> None:
        if not self.scopes and isinstance(self.requirement, Permission):
            object.__setattr__(self, "scopes", (self.requirement.name,))


@dataclass(frozen=True, slots=True)
class Attached:
    """A record that a prompt's messages carry, as its resource."""

    kind: str
    record_id: UUID


@dataclass(frozen=True, slots=True)
class PromptText:
    """What a prompt says: the text of the request to the model, and the records that go with it."""

    text: str
    attached: tuple[Attached, ...] = ()


@dataclass(frozen=True)
class AgentPrompt:
    """One template offered to agents, for the user to choose.

    ``render(args)`` writes its text from the validated arguments alone: it gets no context, so it can read no record.
    What the prompt is about goes in ``attached``, of the kinds ``attaches`` names, and the MCP module reads each with
    the caller's rights. The arguments are strings on the wire; one named ``org_id`` names the organization whose
    records are attached, and without it they are the caller's own.
    """

    name: str
    title: str
    description: str
    input: type[StrictInput]
    requirement: Permission
    render: Callable[[Any], PromptText]
    attaches: tuple[str, ...] = ()
    scopes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.scopes and isinstance(self.requirement, Permission):
            object.__setattr__(self, "scopes", (self.requirement.name,))

    @property
    def takes_organization(self) -> bool:
        model = self.input
        return isinstance(model, type) and issubclass(model, StrictInput) and ORG_ID_ARGUMENT in model.model_fields


def agent_resource_problems(resources: Sequence[AgentResource]) -> list[str]:
    """What is wrong with a set of resources, one line per problem; empty when they may be offered.

    Whether a ``Permission`` is one a module registers is checked by the composition root, as for tools (TEN-02).
    """
    problems: list[str] = []
    kinds: set[str] = set()
    names: set[str] = set()
    for resource in resources:
        where = f"agent resource {resource.kind!r}"
        if not KIND_PATTERN.fullmatch(resource.kind) or resource.kind == RESERVED_KIND:
            problems.append(f"{where}: a kind is lower case, starts with a letter, and is not {RESERVED_KIND!r}")
        if resource.kind in kinds:
            problems.append(f"{where}: another resource has the same kind")
        kinds.add(resource.kind)
        if not _NAME.fullmatch(resource.name):
            problems.append(f"{where}: a name is lower case, starts with a letter, and has at most 64 characters")
        if resource.name in names:
            problems.append(f"{where}: another resource has the same name")
        names.add(resource.name)
        if not resource.title.strip() or not resource.description.strip():
            problems.append(f"{where}: needs a title and a description")
        if not _MIME_TYPE.fullmatch(resource.mime_type):
            problems.append(f"{where}: {resource.mime_type!r} is no mime type")
        problems += _requirement_and_scope_problems(resource.requirement, resource.scopes, where)
    return problems


def agent_prompt_problems(prompts: Sequence[AgentPrompt], resources: Sequence[AgentResource]) -> list[str]:
    """What is wrong with a set of prompts, one line per problem; empty when they may be offered."""
    problems: list[str] = []
    kinds = {resource.kind for resource in resources}
    seen: set[str] = set()
    for prompt in prompts:
        where = f"agent prompt {prompt.name!r}"
        if not _NAME.fullmatch(prompt.name):
            problems.append(f"{where}: a name is lower case, starts with a letter, and has at most 64 characters")
        if prompt.name in seen:
            problems.append(f"{where}: another prompt has the same name")
        seen.add(prompt.name)
        if not prompt.title.strip() or not prompt.description.strip():
            problems.append(f"{where}: needs a title and a description")
        if not (isinstance(prompt.input, type) and issubclass(prompt.input, StrictInput)):
            problems.append(f"{where}: its input must be a StrictInput model")
        else:
            problems += _argument_problems(prompt.input, where)
        unknown = [kind for kind in prompt.attaches if kind not in kinds]
        problems += [f"{where}: attaches {kind!r}, which no resource has" for kind in unknown]
        problems += _requirement_and_scope_problems(prompt.requirement, prompt.scopes, where)
    return problems


def validate_agent_resources(resources: Sequence[AgentResource], prompts: Sequence[AgentPrompt]) -> None:
    """Refuse to start with a resource or a prompt that breaks its contract."""
    if problems := agent_resource_problems(resources) + agent_prompt_problems(prompts, resources):
        raise ValueError("invalid agent resources and prompts: " + "; ".join(problems))


def basic_resource_scopes(resources: Sequence[AgentResource]) -> tuple[str, ...]:
    """The scopes of the ``basic`` resources, sorted and once each."""
    return tuple(sorted({scope for resource in resources if resource.basic for scope in resource.scopes}))


def _requirement_and_scope_problems(requirement: object, scopes: tuple[str, ...], where: str) -> list[str]:
    problems = []
    if not isinstance(requirement, Permission):
        problems.append(f"{where}: declares one Permission, not {requirement!r}")
    if not scopes:
        problems.append(f"{where}: declares no scope")
    problems += [f"{where}: {scope!r} is not an OAuth scope token" for scope in scopes if not is_scope_token(scope)]
    return problems


def _referred(schema: Mapping[str, Any], definitions: Mapping[str, Any]) -> Mapping[str, Any]:
    """``schema``, or what it refers to: an enum class is described once, under ``$defs``."""
    if (reference := schema.get("$ref")) is None:
        return schema
    return {**definitions[reference.removeprefix("#/$defs/")], **schema}


def _argument_problems(model: type[StrictInput], where: str) -> list[str]:
    """MCP's prompt arguments are strings, named as the model's fields are, and each has a bound."""
    problems = [
        f"{where}: the argument {name!r} has an alias; an argument is named by its field"
        for name, field in model.model_fields.items()
        if field.alias is not None or field.validation_alias is not None
    ]
    if problems:
        return problems
    document = model.model_json_schema()
    definitions = document.get("$defs", {})
    for name, schema in document["properties"].items():
        branches = [_referred(branch, definitions) for branch in schema.get("anyOf", [schema])]
        branches = [branch for branch in branches if branch.get("type") != "null"]
        if not branches or any(branch.get("type") != "string" for branch in branches):
            problems.append(f"{where}: the argument {name!r} is not a string")
        elif not all(
            branch.keys() & {"maxLength", "enum", "const"} or branch.get("format") in _BOUNDED_FORMATS
            for branch in branches
        ):
            problems.append(f"{where}: the argument {name!r} has no bound: a max_length, a choice, an ID or a date")
    return problems
