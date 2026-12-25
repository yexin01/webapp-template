"""Every input a caller sends says how much it can hold, and that fits what ``StrictInput`` admits (SEC-09).

``StrictInput`` refuses an input with more than ``max_items`` list items and object members in all. So each list,
set or mapping field declares a bound of its own, and the largest input its fields admit fits under ``max_items``.
Otherwise a list that nothing bounds holds as many items as the whole input may, or a request the fields call valid is
refused. The models are found, not listed: every ``StrictInput`` of ``app``, the bodies of the routes and the
arguments of the tools among them.
"""

from __future__ import annotations

import importlib
import pkgutil
from collections.abc import Collection, Mapping
from types import UnionType
from typing import Annotated, Any, ClassVar, Literal, Union, get_args, get_origin

import annotated_types
import pytest
from fastapi.routing import iter_route_contexts
from pydantic import BaseModel, Field, ValidationError
from pydantic.fields import FieldInfo

import app.kernel
import app.modules
from app.bootstrap import build_container, create_app
from app.kernel.strict_input import StrictInput
from tests.conftest import make_settings

# The fields whose length the model's own validator checks, because a "maxItems" added to a published field is a
# change the contract check calls breaking: the bound, an item of it, and what else the input needs. Each is proven
# below: so many items are taken, one more is refused.
CHECKED_BY_THE_MODEL: dict[str, tuple[int, str, dict[str, Any]]] = {
    # pack:websearch:start
    "app.modules.websearch.routes.WebSearchRequest.include_domains": (10, "a{}.example.com", {"query": "q"}),
    "app.modules.websearch.routes.WebSearchRequest.exclude_domains": (10, "a{}.example.com", {"query": "q"}),
    # pack:websearch:end
    # pack:outgoing-webhooks:start
    "app.modules.outgoing_webhooks.routes.WebhookEndpointCreate.events": (
        100,
        "project.created",
        {"url": "https://example.com/hook"},
    ),
    "app.modules.outgoing_webhooks.routes.WebhookEndpointChange.events": (100, "project.created", {}),
    # pack:outgoing-webhooks:end
}


def _name(model: type[BaseModel]) -> str:
    return f"{model.__module__}.{model.__qualname__}"


def _application_inputs() -> dict[str, type[StrictInput]]:
    """Every ``StrictInput`` defined in ``app``, found by importing all of its kernel and module packages."""
    for package in (app.kernel, app.modules):
        for found in pkgutil.walk_packages(package.__path__, f"{package.__name__}."):
            importlib.import_module(found.name)
    found_models: dict[str, type[StrictInput]] = {}
    pending = StrictInput.__subclasses__()
    while pending:
        model = pending.pop()
        pending += model.__subclasses__()
        if model.__module__.startswith("app."):
            found_models[_name(model)] = model
    return found_models


def _declared(metadata: list[Any]) -> int | None:
    """The length bound among a field's metadata, or among what ``Annotated`` adds to a type."""
    for item in metadata:
        if isinstance(item, FieldInfo):
            bound = _declared(item.metadata)
        elif isinstance(item, annotated_types.MaxLen | annotated_types.Len):
            bound = item.max_length
        else:
            continue
        if bound is not None:
            return bound
    return None


class _Walk:
    """The most list items and object members a valid input holds, and why that cannot be said of one."""

    def __init__(self, checked: Mapping[str, int]) -> None:
        self.checked = checked
        self.problems: list[str] = []

    def model(self, model: type[BaseModel], inside: tuple[type[BaseModel], ...] = ()) -> int:
        if model in inside:
            self.problems.append(f"{_name(model)} holds itself, so nothing bounds how much an input holds")
            return 0
        if not issubclass(model, StrictInput):
            self.problems.append(f"{_name(model)} is part of an input and is not a StrictInput")
        total = len(model.model_fields)
        for name, field in model.model_fields.items():
            where = f"{_name(model)}.{name}"
            bound = _declared(field.metadata) or self.checked.get(where)
            total += self.value(field.annotation, bound, where, (*inside, model))
        return total

    def value(self, annotation: Any, bound: int | None, where: str, inside: tuple[type[BaseModel], ...]) -> int:
        origin = get_origin(annotation)
        arguments = get_args(annotation)
        if origin is Annotated:
            return self.value(arguments[0], _declared(list(arguments[1:])) or bound, where, inside)
        if origin in (Union, UnionType):
            return max(self.value(one, bound, where, inside) for one in arguments)
        if origin is Literal:
            return 0
        kind = origin or annotation
        if kind is Any or kind is object or not isinstance(kind, type):
            self.problems.append(f"{where}: nothing says what {annotation} holds")
            return 0
        if issubclass(kind, BaseModel):
            return self.model(kind, inside)
        if issubclass(kind, str | bytes) or not issubclass(kind, Collection):
            return 0
        if kind is tuple and arguments and arguments[-1] is not Ellipsis:
            return len(arguments) + sum(self.value(one, None, where, inside) for one in arguments)
        if bound is None or not arguments:
            self.problems.append(f"{where}: {annotation} has no bound (Field(max_length=...)) or no item type")
            return 0
        # A mapping's items are its values: its keys are strings, counted as its members.
        item = arguments[1] if issubclass(kind, Mapping) else arguments[0]
        return bound + bound * self.value(item, None, where, inside)


def _problems(model: type[StrictInput], checked: Mapping[str, int]) -> list[str]:
    walk = _Walk(checked)
    largest = walk.model(model)
    if not walk.problems and largest > model.max_items:
        walk.problems.append(
            f"{_name(model)}: its fields admit {largest} items and max_items is {model.max_items}; "
            "raise max_items or lower a bound"
        )
    return walk.problems


def test_every_input_of_the_application_says_how_much_it_holds() -> None:
    checked = {where: bound for where, (bound, _item, _rest) in CHECKED_BY_THE_MODEL.items()}
    inputs = _application_inputs()
    assert "app.modules.projects.routes.ProjectCreate" in inputs  # found, so the check below says something
    assert [problem for model in inputs.values() for problem in _problems(model, checked)] == []


@pytest.mark.parametrize("where", sorted(CHECKED_BY_THE_MODEL))
def test_a_bound_the_model_checks_itself_is_real(where: str) -> None:
    bound, item, rest = CHECKED_BY_THE_MODEL[where]
    model_name, field = where.rsplit(".", 1)
    model = _application_inputs()[model_name]

    def takes(count: int) -> bool:
        try:
            model.model_validate({**rest, field: [item.format(number) for number in range(count)]})
        except ValidationError:
            return False
        return True

    assert takes(bound), f"{where} takes fewer than {bound} items"
    assert not takes(bound + 1), f"{where} takes more than {bound} items"


def test_every_request_body_of_a_route_is_a_strict_input() -> None:
    """``max_items`` and the other refusals hold only for a body that is one."""
    served = create_app(build_container(make_settings()))
    bodies = {
        f"{sorted(context.methods or ())} {context.path}": context.body_field.field_info.annotation
        for context in iter_route_contexts(served.routes)
        if getattr(context, "body_field", None) is not None
    }
    assert any(path.endswith("/api/v1/projects") for path in bodies)  # found, so the check below says something
    assert {
        path: body for path, body in bodies.items() if not (isinstance(body, type) and issubclass(body, StrictInput))
    } == {}


class _Bounded(StrictInput):
    names: list[str] = Field(max_length=3)
    pairs: list[Annotated[list[int], Field(max_length=2)]] | None = Field(default=None, max_length=4)
    extra: dict[str, str] = Field(default_factory=dict, max_length=5)
    point: tuple[int, int] = (0, 0)


class _Unbounded(StrictInput):
    names: list[str]


class _UnboundedInside(StrictInput):
    rows: list[list[str]] = Field(max_length=3)


class _Anything(StrictInput):
    value: Any


class _BareMapping(StrictInput):
    value: dict = Field(max_length=3)  # type: ignore[type-arg]


class _Plain(BaseModel):
    name: str


class _HoldsPlain(StrictInput):
    inner: _Plain


class _Tree(StrictInput):
    children: list[_Tree] = Field(max_length=2)


class _TooLarge(StrictInput):
    max_items: ClassVar[int] = 10
    names: list[str] = Field(max_length=11)


def test_the_largest_input_counts_items_and_members_at_every_depth() -> None:
    walk = _Walk({})
    # 4 members; 3 names; 4 lists of pairs, each of 2; 5 members of the mapping; 2 of the point.
    assert walk.model(_Bounded) == 4 + 3 + (4 + 4 * 2) + 5 + 2
    assert walk.problems == []


@pytest.mark.parametrize(
    ("model", "said"),
    [
        (_Unbounded, "has no bound"),
        (_UnboundedInside, "has no bound"),
        (_Anything, "nothing says what"),
        (_BareMapping, "no item type"),
        (_HoldsPlain, "is not a StrictInput"),
        (_Tree, "holds itself"),
        (_TooLarge, "max_items is 10"),
    ],
)
def test_an_input_nothing_bounds_is_found(model: type[StrictInput], said: str) -> None:
    problems = _problems(model, {})
    assert problems
    assert said in problems[0]
