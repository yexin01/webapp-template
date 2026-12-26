"""The contract of the tools modules offer to the assistant (design R6).

A tool that breaks a rule stops the application from starting, so each rule has a refusal test here.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any
from urllib.parse import quote
from uuid import uuid4

import pytest
from pydantic import BaseModel, Field

from app.kernel.authorization import ALL_ROLES, Access, Permission
from app.kernel.errors import NotFoundError
from app.kernel.model_tools import (
    MAX_RESULT_CHARACTERS,
    ModelTool,
    fitting,
    model_tool_problems,
    validate_model_tools,
)
from app.kernel.strict_input import StrictInput
from app.kernel.tenancy import ContextKind, TenantContext
from tests.model_tool_rules import assert_never_repeats_arguments

READ = Permission("widget:read", personal=True, org_roles=ALL_ROLES)
CALLER = TenantContext(uuid4(), "user_1", ContextKind.PERSONAL)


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


def test_a_tools_result_is_data_unless_it_says_otherwise_and_it_opens_nothing() -> None:
    """AST-04, T-28: a tool that forgets to say so must not hand others' text to the model as if it were ours."""
    assert (tool().untrusted, tool().opens) == (True, None)


def test_a_tool_tells_the_model_its_inputs_schema_unless_it_says_its_parameters() -> None:
    """A tool of another system says what arguments it takes, and its input only bounds them."""
    assert tool().schema() == ReadPage.model_json_schema()
    said = {"type": "object", "properties": {"q": {"type": "string"}}, "required": ["q"]}
    assert tool(parameters=said).schema() == said
    assert model_tool_problems([tool(parameters=said)]) == []


def test_a_tools_result_teaches_addresses_unless_it_says_it_cannot_promise_to_repeat_no_argument() -> None:
    assert (tool().teaches_addresses, tool().parameters) == (True, None)


def test_a_tool_names_no_document_unless_it_says_which() -> None:
    assert tool().documents is None
    assert model_tool_problems([tool(documents=lambda value: [value])]) == []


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
        ({"documents": "title"}, "documents is a function of the result"),
        ({"parameters": {"type": "string"}}, "parameters is the JSON schema of an object"),
        ({"parameters": {}}, "parameters is the JSON schema of an object"),
        ({"parameters": {"type": "object"}, "opens": "url"}, "which parameters replaces"),
    ],
)
def test_startup_refuses_a_tool_that_breaks_a_rule(overrides: dict[str, Any], problem: str) -> None:
    [found] = model_tool_problems([tool(**overrides)])
    assert problem in found
    with pytest.raises(ValueError, match="invalid model tools"):
        validate_model_tools([tool(**overrides)])


def test_two_tools_never_share_a_name() -> None:
    assert model_tool_problems([tool(), tool()]) == ["model tool 'read_page': another tool has the same name"]


class Search(StrictInput):
    query: str
    tags: list[str] = Field(default_factory=list)
    site: str | None = None
    limit: int = 5


def _tool_that_answers(answer: Callable[[Search], str]) -> ModelTool:
    return tool(input=Search, run=lambda _ctx, args: answer(args))


def _missing(args: Search) -> str:
    raise NotFoundError(f"Nothing was found for {args.query}.")


@pytest.mark.parametrize(
    "answer",
    [
        lambda args: f"Results for {args.query}",
        lambda args: ",".join(args.tags),
        lambda args: str(args.site).upper(),
        lambda args: quote(args.query),
        _missing,
    ],
)
def test_the_rule_finds_a_tool_that_repeats_an_argument(answer: Callable[[Search], str]) -> None:
    """AST-05: a result that repeats an argument could teach the assistant an address the model composed."""
    with pytest.raises(AssertionError, match="repeats"):
        assert_never_repeats_arguments(_tool_that_answers(answer), CALLER)


class _Named(BaseModel):
    named: str = Field(exclude=True)  # what the model is not given, so only ``documents`` can repeat it


def test_the_rule_finds_a_tool_whose_documents_repeat_an_argument() -> None:
    """The titles are shown to the user with the answer, so what the model wrote must not pass for a document's."""
    echo = tool(input=Search, run=lambda _ctx, args: _Named(named=args.query), documents=lambda found: [found.named])
    with pytest.raises(AssertionError, match="repeats"):
        assert_never_repeats_arguments(echo, CALLER)


def test_the_rule_passes_a_tool_that_repeats_none() -> None:
    assert_never_repeats_arguments(_tool_that_answers(lambda args: "Nothing was found."), CALLER)


def test_an_argument_given_to_the_rule_holds_its_marker() -> None:
    with pytest.raises(AssertionError, match="marker"):
        assert_never_repeats_arguments(_tool_that_answers(lambda args: "fine"), CALLER, {"query": "plain"})


class Row(BaseModel):
    text: str


class Rows(BaseModel):
    rows: list[Row]


def test_a_result_holds_the_first_items_that_fit_each_whole() -> None:
    """What a tool returns stays within ``MAX_RESULT_CHARACTERS``, and no item past the first that does not fit is
    read."""
    rows = [Row(text="x" * 5_000) for _ in range(10)]
    read: list[int] = []

    def each() -> Iterator[Row]:
        for number, row in enumerate(rows):
            read.append(number)
            yield row

    result = Rows(rows=[])
    result.rows = fitting(result, each())

    assert result.rows == rows[:3]
    assert len(result.model_dump_json()) <= MAX_RESULT_CHARACTERS == 18_000
    assert read == [0, 1, 2, 3]
