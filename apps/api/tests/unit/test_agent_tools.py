"""The agent-tool contract (DEC-016, AGT-04, AGT-05): what a module may offer to MCP clients.

A tool that breaks a rule stops the application from starting, as a duplicate probe does, so each
rule has a refusal test here. ``canonical_resource`` is the one form in which the MCP surface
advertises its resource and the access-token verifier compares an audience.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

import pytest
from pydantic import AfterValidator, BaseModel, BeforeValidator, Field, RootModel

from app.kernel.authorization import ALL_ROLES, Access, Permission
from app.kernel.http.agent_tools import (
    AgentTool,
    agent_tool_problems,
    basic_scopes,
    canonical_resource,
    validate_agent_tools,
)
from app.kernel.http.schemas import StrictInput
from app.kernel.tenancy import TenantContext

READ = Permission("widget:read", personal=True, org_roles=ALL_ROLES)


class NoArguments(StrictInput):
    pass


class MaybeOrganization(StrictInput):
    org_id: str | None = None


class InOrganization(StrictInput):
    org_id: str


class Result(BaseModel):
    count: int


class LooseInput(BaseModel):
    org_id: str | None = None


def _run(_ctx: TenantContext, _args: Any) -> Result:
    return Result(count=0)


def tool(**overrides: Any) -> AgentTool:
    fields: dict[str, Any] = {
        "name": "list_widgets",
        "title": "List widgets",
        "description": "The caller's widgets, newest first.",
        "input": MaybeOrganization,
        "output": Result,
        "requirement": READ,
        "run": _run,
    }
    return AgentTool(**(fields | overrides))


def test_a_valid_tool_has_no_problem_and_takes_its_permission_as_its_scope() -> None:
    valid = tool()
    assert agent_tool_problems([valid]) == []
    validate_agent_tools([valid])
    assert valid.scopes == ("widget:read",)
    assert valid.takes_organization
    assert valid.read_only
    assert not valid.basic


def test_declared_scopes_replace_the_default() -> None:
    assert tool(scopes=("widgets", "widget:list")).scopes == ("widgets", "widget:list")


def test_an_access_kind_has_no_default_scope_and_must_declare_one() -> None:
    own = tool(requirement=Access.OWN_ACCOUNT, input=NoArguments)
    assert own.scopes == ()
    assert agent_tool_problems([own]) == ["agent tool 'list_widgets': declares no scope"]
    assert agent_tool_problems([tool(requirement=Access.OWN_ACCOUNT, input=NoArguments, scopes=("me:read",))]) == []


@pytest.mark.parametrize("name", ["", "List", "1tool", "list-widgets", "list widgets", "a" * 65, "liste_é"])
def test_a_tool_name_is_lower_case_and_bounded(name: str) -> None:
    [problem] = agent_tool_problems([tool(name=name)])
    assert "a name is lower case" in problem


def test_a_64_character_name_is_allowed() -> None:
    assert agent_tool_problems([tool(name="a" * 64)]) == []


def test_two_tools_may_not_share_a_name() -> None:
    assert agent_tool_problems([tool(), tool()]) == ["agent tool 'list_widgets': another tool has the same name"]


@pytest.mark.parametrize(("title", "description"), [("", "Lists."), ("List", " "), ("  ", "")])
def test_a_tool_needs_a_title_and_a_description(title: str, description: str) -> None:
    assert agent_tool_problems([tool(title=title, description=description)]) == [
        "agent tool 'list_widgets': needs a title and a description"
    ]


def test_the_input_must_be_strict_and_the_output_a_model() -> None:
    problems = agent_tool_problems([tool(input=LooseInput, output=dict)])
    assert problems == [
        "agent tool 'list_widgets': its input must be a StrictInput model",
        "agent tool 'list_widgets': its output must be a pydantic model with fields, not a RootModel",
    ]


class ResultList(RootModel[list[Result]]):
    pass


def test_the_output_is_no_root_model() -> None:
    """MCP's ``structuredContent`` is a JSON object; a root model's JSON may be a list or a string."""
    assert agent_tool_problems([tool(output=ResultList)]) == [
        "agent tool 'list_widgets': its output must be a pydantic model with fields, not a RootModel"
    ]


@pytest.mark.parametrize("scope", ["", "has space", 'quo"te', "back\\slash", "tab\t", "é", "a" * 129])
def test_each_scope_is_an_oauth_scope_token(scope: str) -> None:
    assert agent_tool_problems([tool(scopes=(scope,))]) == [
        f"agent tool 'list_widgets': {scope!r} is not an OAuth scope token"
    ]


def test_scope_tokens_allow_the_characters_rfc_6749_allows() -> None:
    assert agent_tool_problems([tool(scopes=("user:org:read", "https://example.com/read", "a!#[]~"))]) == []


def test_operator_operations_are_never_offered() -> None:
    problems = agent_tool_problems([tool(requirement=Access.OPERATOR, input=NoArguments, scopes=("ops",))])
    assert problems == ["agent tool 'list_widgets': operator operations are not offered to agents"]


def test_a_requirement_is_a_permission_or_an_access_kind() -> None:
    problems = agent_tool_problems([tool(requirement="widget:read", scopes=("widget:read",))])
    assert problems == ["agent tool 'list_widgets': declares 'widget:read', not a Permission or an Access kind"]


class NullableOrganization(StrictInput):
    org_id: str | None


class AnyOrganization(StrictInput):
    org_id: Any


class ObjectOrganization(StrictInput):
    org_id: object


class LiteralOrganization(StrictInput):
    org_id: Literal["org_a", None]


class AnnotatedOrganization(StrictInput):
    org_id: Annotated[str | None, Field(max_length=80)]


type MaybeOrganizationId = str | None
type Nullable[T] = T | None


class AliasedOrganization(StrictInput):
    org_id: MaybeOrganizationId


class GenericAliasOrganization(StrictInput):
    org_id: Nullable[str]


@pytest.mark.parametrize(
    "model",
    [
        NoArguments,
        MaybeOrganization,
        NullableOrganization,
        AnyOrganization,
        ObjectOrganization,
        LiteralOrganization,
        AnnotatedOrganization,
        AliasedOrganization,
        GenericAliasOrganization,
    ],
)
def test_any_member_needs_a_required_organization_that_is_never_null(model: type[StrictInput]) -> None:
    """A required ``org_id`` that accepts null would let a call name no organization, and run for the user alone.
    Whether it does is asked of pydantic, so a ``type`` alias of a nullable type is found too."""
    problems = agent_tool_problems([tool(requirement=Access.ANY_MEMBER, input=model, scopes=("org:read",))])
    assert problems == ["agent tool 'list_widgets': 'any member' needs a required 'org_id' argument that is never null"]
    # Each of these models does accept a null org_id: the rule refuses what validation would let through.
    if "org_id" in model.model_fields:
        assert model.model_validate({"org_id": None}).org_id is None  # type: ignore[attr-defined]


def test_an_input_that_is_no_model_is_reported_not_raised() -> None:
    """The startup check names every problem; a tool whose input is no model must not crash it first."""
    problems = agent_tool_problems([tool(requirement=Access.ANY_MEMBER, input=dict, scopes=("org:read",))])
    assert problems == [
        "agent tool 'list_widgets': its input must be a StrictInput model",
        "agent tool 'list_widgets': 'any member' needs a required 'org_id' argument that is never null",
    ]


def _never_null(value: str | None) -> str:
    if value is None:
        raise ValueError("an organization is named")
    return value


class BoundedOrganization(StrictInput):
    org_id: Annotated[str, Field(min_length=1, max_length=80)]


class CheckedOrganization(StrictInput):
    org_id: Annotated[str | None, AfterValidator(_never_null)]


class CrashingOrganization(StrictInput):
    # A null makes its validator raise AttributeError, which pydantic passes on instead of a ValidationError.
    org_id: Annotated[str, BeforeValidator(lambda value: value.strip())]


def test_any_member_refuses_an_organization_whose_validation_of_null_crashes() -> None:
    """Fail closed: when asking pydantic about a null raises anything but a ValidationError, the field counts as
    admitting null, so the tool is refused at startup and no call without org_id meets the crash."""
    problems = agent_tool_problems([tool(requirement=Access.ANY_MEMBER, input=CrashingOrganization, scopes=("o:r",))])
    assert problems == ["agent tool 'list_widgets': 'any member' needs a required 'org_id' argument that is never null"]
    with pytest.raises(AttributeError):
        CrashingOrganization.model_validate({"org_id": None})


@pytest.mark.parametrize("model", [InOrganization, BoundedOrganization, CheckedOrganization])
def test_any_member_with_a_required_organization_is_valid(model: type[StrictInput]) -> None:
    """A type that admits null is fine when a validator refuses it: validation is what is asked."""
    assert agent_tool_problems([tool(requirement=Access.ANY_MEMBER, input=model, scopes=("o:r",))]) == []


def test_own_account_takes_no_organization() -> None:
    problems = agent_tool_problems([tool(requirement=Access.OWN_ACCOUNT, input=MaybeOrganization, scopes=("me",))])
    assert problems == ["agent tool 'list_widgets': 'own account' acts for the user alone, so it takes no 'org_id'"]


def test_only_read_only_tools_are_offered() -> None:
    assert agent_tool_problems([tool(read_only=False)]) == [
        "agent tool 'list_widgets': only read-only tools are offered until write tools are decided (DEC-016)"
    ]


def test_validation_names_every_problem_at_once() -> None:
    with pytest.raises(ValueError, match="invalid agent tools") as raised:
        validate_agent_tools([tool(name="Bad", read_only=False)])
    assert "a name is lower case" in str(raised.value)
    assert "only read-only tools" in str(raised.value)


def test_basic_scopes_are_those_of_the_basic_tools_sorted_once_each() -> None:
    tools = [
        tool(name="a", scopes=("z:read", "a:read"), basic=True),
        tool(name="b", scopes=("a:read",), basic=True),
        tool(name="c", scopes=("secret:read",)),
    ]
    assert basic_scopes(tools) == ("a:read", "z:read")
    assert basic_scopes([]) == ()


@pytest.mark.parametrize(
    ("url", "canonical"),
    [
        ("https://app.example.com/api/v1/mcp", "https://app.example.com/api/v1/mcp"),
        ("HTTPS://App.Example.COM/api/v1/mcp/", "https://app.example.com/api/v1/mcp"),
        ("https://app.example.com:443/api/v1/mcp", "https://app.example.com/api/v1/mcp"),
        ("http://localhost:80/api/v1/mcp", "http://localhost/api/v1/mcp"),
        ("http://localhost:3000/api/v1/mcp//", "http://localhost:3000/api/v1/mcp"),
        ("https://app.example.com:8443", "https://app.example.com:8443"),
        ("https://app.example.com/", "https://app.example.com"),
        ("http://[::1]:3000/api/v1/mcp", "http://[::1]:3000/api/v1/mcp"),
        # The path keeps its case: only the scheme and the host are case-insensitive.
        ("https://app.example.com/API/v1/MCP", "https://app.example.com/API/v1/MCP"),
        ("http://127.0.0.1:8000/api/v1/mcp", "http://127.0.0.1:8000/api/v1/mcp"),
        ("https://app.example.com:/api/v1/mcp", "https://app.example.com/api/v1/mcp"),
        # Percent-encoding is kept as it is: decoding it would make two spellings of one resource equal.
        ("https://app.example.com/api/v1/%6Dcp", "https://app.example.com/api/v1/%6Dcp"),
        ("https://app.example.com/a-b._~!$&'()*+,;=:@/mcp", "https://app.example.com/a-b._~!$&'()*+,;=:@/mcp"),
        # Only a trailing "/" goes: any other character at the end of the path names another resource.
        ("https://app.example.com/api/v1/mcp~", "https://app.example.com/api/v1/mcp~"),
        ("https://app.example.com/api/v1/mcp~/", "https://app.example.com/api/v1/mcp~"),
        ("https://app.example.com/api/v1/mcp/~", "https://app.example.com/api/v1/mcp/~"),
        ("https://app.example.com/api/v1/mcp.", "https://app.example.com/api/v1/mcp."),
        ("https://app.example.com/api/v1/mcp_", "https://app.example.com/api/v1/mcp_"),
        ("https://app.example.com/api/v1/mcp-", "https://app.example.com/api/v1/mcp-"),
    ],
)
def test_canonical_resource(url: str, canonical: str) -> None:
    assert canonical_resource(url) == canonical
    assert canonical_resource(canonical) == canonical


@pytest.mark.parametrize(
    "url",
    [
        "",
        "app.example.com/api/v1/mcp",
        "/api/v1/mcp",
        "ftp://app.example.com/mcp",
        "https://",
        "https://user:secret@app.example.com/api/v1/mcp",
        "https://user@app.example.com/api/v1/mcp",
        "https://app.example.com:99999/api/v1/mcp",
        "https://app.example.com:port/api/v1/mcp",
        "https://app.example.com\\@evil.example/api/v1/mcp",
        "https://app_example.com\\evil/api/v1/mcp",
        "https://*.example.com/api/v1/mcp",
        "https://[not-an-address]/api/v1/mcp",
    ],
)
def test_canonical_resource_refuses_what_is_not_an_http_resource(url: str) -> None:
    with pytest.raises(ValueError, match="resource"):
        canonical_resource(url)


@pytest.mark.parametrize(
    "url",
    [
        # urlsplit drops these, so each would otherwise read as https://app.example.com/api/v1/mcp.
        "https://app.example.com/api/v1/mcp\n",
        "https://app.example.com/api/v1/mcp\t",
        "https://app.example.com/api/v1/mcp\r\n",
        "https://app.exa\tmple.com/api/v1/mcp",
        "\x00https://app.example.com/api/v1/mcp",
        " https://app.example.com/api/v1/mcp",
        "https://app.example.com/api/v1/mcp ",
        "https://app.example.com/api/v1/m cp",
        "https://app.example.com/api/v1/mcp\x7f",
        "https://app.example.com/api/v1/mcp\u00a0",
        "https://app.example.com/api/v1/mcp\u200b",
        "https://\u0430pp.example.com/api/v1/mcp",
        # RFC 8707 §2: no fragment, and a query is advised against; a URL with one never names the resource.
        "https://app.example.com/api/v1/mcp?x=1",
        "https://app.example.com/api/v1/mcp?",
        "https://app.example.com/api/v1/mcp#top",
        "https://app.example.com/api/v1/mcp#",
        "https://app.example.com?/api/v1/mcp",
        # Visible ASCII that RFC 3986 does not allow in a URI; a quote or a backslash would also end or escape the
        # quoted string of a WWW-Authenticate challenge that names the resource.
        'https://app.example.com/api/v1/mcp"',
        'https://app.example.com/api/v1/mcp", scope="admin',
        "https://app.example.com/api/v1/mcp\\",
        "https://app.example.com/api/v1/<mcp>",
        "https://app.example.com/api/v1/{mcp}",
        "https://app.example.com/api/v1/m|cp",
        "https://app.example.com/api/v1/m^cp",
        "https://app.example.com/api/v1/m`cp",
        # A percent sign that starts no percent-encoded octet.
        "https://app.example.com/api/v1/mcp%",
        "https://app.example.com/api/v1/mcp%2",
        "https://app.example.com/api/v1/mcp%zz",
    ],
)
def test_canonical_resource_refuses_whitespace_controls_and_what_is_beyond_ascii_and_a_query_or_fragment(
    url: str,
) -> None:
    """Fail closed (DEC-016): ``urlsplit`` deletes some characters and keeps others, so any character RFC 3986 does
    not allow in a URI, and any query or fragment, refuses the URL instead of being normalized away."""
    with pytest.raises(ValueError, match="resource"):
        canonical_resource(url)
