"""The contract of the resources and prompts a module offers to AI agents (AGT-09, AGT-10):
``app.kernel.http.agent_resources``. What breaks it stops the application from starting (``build_mcp``)."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from enum import IntEnum, StrEnum
from typing import Annotated, Any, Literal
from uuid import UUID

import pytest
from pydantic import Field

from app.kernel.authorization import Access, Permission
from app.kernel.http.agent_resources import (
    KIND_PATTERN,
    RESERVED_KIND,
    AgentPrompt,
    AgentResource,
    Attached,
    PromptText,
    ResourceContent,
    ResourceEntry,
    agent_prompt_problems,
    agent_resource_problems,
    basic_resource_scopes,
    validate_agent_resources,
)
from app.kernel.http.schemas import StrictInput
from app.kernel.pagination import PageCursor
from app.kernel.tenancy import Role, TenantContext
from app.modules.mcp import domain

WIDGET_READ = Permission("widget:read", personal=True, org_roles=frozenset({Role.MEMBER}))


def entries(_ctx: TenantContext, _limit: int, _after: PageCursor | None) -> list[ResourceEntry]:
    return [ResourceEntry(UUID(int=1), "A widget", datetime(2026, 1, 1))]


def read(_ctx: TenantContext, _record_id: UUID) -> ResourceContent:
    return ResourceContent("A widget's text")


WIDGETS = AgentResource(
    kind="widgets",
    name="widget",
    title="Widget",
    description="One widget.",
    mime_type="text/plain",
    requirement=WIDGET_READ,
    entries=entries,
    read=read,
)


class AboutWidget(StrictInput):
    widget_id: UUID
    org_id: str | None = Field(default=None, max_length=80)


def about_widget(args: AboutWidget) -> PromptText:
    return PromptText("Say what the widget is.", (Attached("widgets", args.widget_id),))


ABOUT = AgentPrompt(
    name="about_widget",
    title="About a widget",
    description="Says what one widget is.",
    input=AboutWidget,
    requirement=WIDGET_READ,
    render=about_widget,
    attaches=("widgets",),
)


def test_a_resource_and_a_prompt_that_keep_the_contract_are_offered() -> None:
    assert agent_resource_problems([WIDGETS]) == []
    assert agent_prompt_problems([ABOUT], [WIDGETS]) == []
    validate_agent_resources([WIDGETS], [ABOUT])


def test_their_scopes_are_the_permissions_name_unless_they_name_others() -> None:
    assert WIDGETS.scopes == ABOUT.scopes == ("widget:read",)
    assert replace(WIDGETS, scopes=("things:read",)).scopes == ("things:read",)


def test_a_kind_has_the_shape_the_uris_give_one() -> None:
    """The contract's pattern is the URI parser's: every kind it admits can be named, and none it refuses."""
    assert KIND_PATTERN.pattern == domain.KIND_PATTERN
    assert RESERVED_KIND == domain.ORGANIZATIONS_SEGMENT


@pytest.mark.parametrize("kind", ["", "Widgets", "1widgets", "wid gets", "a/b", "a.b", "k" * 65, "orgs"])
def test_a_kind_no_uri_could_name_is_refused(kind: str) -> None:
    [problem] = agent_resource_problems([replace(WIDGETS, kind=kind)])
    assert problem.startswith(f"agent resource {kind!r}: ")


@pytest.mark.parametrize(
    ("changes", "said"),
    [
        ({"name": "Widget"}, "a name is lower case"),
        ({"title": " "}, "needs a title and a description"),
        ({"description": ""}, "needs a title and a description"),
        ({"mime_type": "text"}, "mime type"),
        ({"mime_type": "text/plain; charset=utf-8"}, "mime type"),
        ({"requirement": Access.OWN_ACCOUNT}, "declares one Permission"),
        ({"requirement": "widget:read", "scopes": ("widget:read",)}, "declares one Permission"),
        ({"scopes": ("two words",)}, "not an OAuth scope token"),
    ],
)
def test_a_resource_that_breaks_the_contract_is_named(changes: dict[str, Any], said: str) -> None:
    problems = agent_resource_problems([replace(WIDGETS, **changes)])
    assert any(said in problem for problem in problems), problems


def test_a_resource_without_a_scope_is_refused() -> None:
    """A requirement that is no permission gives no default scope."""
    problems = agent_resource_problems([replace(WIDGETS, requirement=Access.ANY_MEMBER, scopes=())])
    assert any("declares no scope" in problem for problem in problems)


def test_two_resources_share_neither_a_kind_nor_a_template_name() -> None:
    assert agent_resource_problems([WIDGETS, WIDGETS]) == [
        "agent resource 'widgets': another resource has the same kind",
        "agent resource 'widgets': another resource has the same name",
    ]


class Numbered(StrictInput):
    widget_id: int


class Listed(StrictInput):
    widget_ids: list[str]


class Aliased(StrictInput):
    widget_id: str = Field(alias="widget")


class ReadByAnotherName(StrictInput):
    note: str = Field(default="", max_length=200, validation_alias="widget")


class NumberedOrganization(StrictInput):
    org_id: int | None = None


class Worded(StrictInput):
    tone: Literal["short", "long"] = "short"
    note: Annotated[str, Field(max_length=200)] = ""


class Unbounded(StrictInput):
    note: str | None = None


class Style(StrEnum):
    SHORT = "short"
    LONG = "long"


class Styled(StrictInput):
    """An enum class is described by reference in the model's JSON schema, alone and beside null."""

    style: Style = Field(default=Style.SHORT, description="How long")
    other: Style | None = None


class Level(IntEnum):
    ONE = 1


class Levelled(StrictInput):
    level: Level


class Nested(StrictInput):
    inner: AboutWidget


def nothing(_args: Any) -> PromptText:
    return PromptText("Nothing.")


@pytest.mark.parametrize(
    ("changes", "said"),
    [
        ({"name": "About-Widget"}, "a name is lower case"),
        ({"title": ""}, "needs a title and a description"),
        ({"requirement": Access.ANY_MEMBER, "scopes": ("widget:read",)}, "declares one Permission"),
        ({"scopes": ('a"b',)}, "not an OAuth scope token"),
        ({"input": dict}, "StrictInput"),
        ({"input": Numbered}, "widget_id"),
        ({"input": Listed}, "widget_ids"),
        ({"input": Aliased}, "widget_id"),
        ({"input": ReadByAnotherName, "attaches": (), "render": nothing}, "'note' has an alias"),
        ({"input": NumberedOrganization}, "org_id"),
        ({"input": Unbounded, "attaches": (), "render": nothing}, "'note' has no bound"),
        ({"input": Levelled, "attaches": (), "render": nothing}, "'level' is not a string"),
        ({"input": Nested, "attaches": (), "render": nothing}, "'inner' is not a string"),
        ({"attaches": ("gadgets",)}, "attaches 'gadgets'"),
    ],
)
def test_a_prompt_that_breaks_the_contract_is_named(changes: dict[str, Any], said: str) -> None:
    problems = agent_prompt_problems([replace(ABOUT, **changes)], [WIDGETS])
    assert any(said in problem for problem in problems), problems


@pytest.mark.parametrize("model", [Worded, Styled])
def test_a_prompts_arguments_may_be_strings_choices_and_ids(model: type[StrictInput]) -> None:
    assert agent_prompt_problems([replace(ABOUT, input=model, attaches=(), render=nothing)], [WIDGETS]) == []


def test_two_prompts_have_two_names() -> None:
    assert agent_prompt_problems([ABOUT, ABOUT], [WIDGETS]) == [
        "agent prompt 'about_widget': another prompt has the same name"
    ]


def test_what_breaks_the_contract_stops_the_start_and_names_every_problem() -> None:
    with pytest.raises(ValueError, match=r"invalid agent resources and prompts: .*another resource.*gadgets"):
        validate_agent_resources([WIDGETS, WIDGETS], [replace(ABOUT, attaches=("gadgets",))])


def test_only_basic_resources_scopes_are_asked_for_up_front() -> None:
    other = replace(WIDGETS, kind="gadgets", name="gadget", scopes=("gadget:read",), basic=True)
    assert basic_resource_scopes([WIDGETS, other, replace(WIDGETS, basic=True)]) == ("gadget:read", "widget:read")
    assert basic_resource_scopes([WIDGETS]) == ()
