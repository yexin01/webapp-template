"""The contract of the tools modules offer to the assistant (design R6).

A tool that breaks a rule stops the application from starting, so each rule has a refusal test here.
"""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import BaseModel, Field

from app.kernel.authorization import ALL_ROLES, Access, Permission
from app.kernel.http.schemas import StrictInput
from app.kernel.model_tools import ModelTool, model_tool_problems, validate_model_tools
from app.kernel.tenancy import TenantContext

READ = Permission("widget:read", personal=True, org_roles=ALL_ROLES)


class ReadPage(StrictInput):
    url: str = Field(description="The address to read.")
    depth: int = 1
    other: str | None = None


class Loose(BaseModel):
    url: str


def _run(_ctx: TenantContext, _args: Any) -> str:
    return "read"


def tool(**overrides: Any) -> ModelTool:
    fields: dict[str, Any] = {
        "name": "read_page",
        "label": "Read a page",
        "description": "The text of a page.",
        "input": ReadPage,
        "requirement": READ,
        "run": _run,
    }
    return ModelTool(**(fields | overrides))


@pytest.mark.parametrize("requirement", [READ, Access.OWN_ACCOUNT, Access.ANY_MEMBER])
def test_a_valid_tool_has_no_problem(requirement: Permission | Access) -> None:
    valid = tool(requirement=requirement, opens="url", untrusted=True)
    assert model_tool_problems([valid]) == []
    validate_model_tools([valid])


def test_a_tool_is_trusted_and_opens_nothing_unless_it_says_so() -> None:
    assert (tool().untrusted, tool().opens) == (False, None)


@pytest.mark.parametrize(
    ("overrides", "problem"),
    [
        ({"name": "Read-Page"}, "a name is lower case"),
        ({"name": "r" * 65}, "at most 64 characters"),
        ({"label": " "}, "needs a label and a description"),
        ({"description": ""}, "needs a label and a description"),
        ({"input": Loose}, "must be a StrictInput model"),
        ({"opens": "address"}, "is not a string argument"),
        ({"opens": "depth"}, "is not a string argument"),
        ({"opens": "other"}, "is not a string argument"),
        ({"requirement": Access.OPERATOR}, "operator operations are not offered"),
        ({"requirement": "widget:read"}, "not a Permission or an Access kind"),
    ],
)
def test_startup_refuses_a_tool_that_breaks_a_rule(overrides: dict[str, Any], problem: str) -> None:
    [found] = model_tool_problems([tool(**overrides)])
    assert problem in found
    with pytest.raises(ValueError, match="invalid model tools"):
        validate_model_tools([tool(**overrides)])


def test_two_tools_never_share_a_name() -> None:
    assert model_tool_problems([tool(), tool()]) == ["model tool 'read_page': another tool has the same name"]
