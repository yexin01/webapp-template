"""The base of every input a caller sends (SEC-01, SEC-09): what it refuses before any field is looked at.

Each value that fails validation becomes an error of its own, and they are all built before the response lists the
first twenty, on the event loop. A body within the size limit can hold half a million of them, so an input is bounded in
the number of items it holds, not only in bytes."""

from __future__ import annotations

from typing import Any, ClassVar

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient
from pydantic import Field, ValidationError

from app.kernel.http.app import build_fastapi
from app.kernel.strict_input import MAX_INPUT_ITEMS, StrictInput
from tests.conftest import make_settings


class Listed(StrictInput):
    events: list[str] = Field(default_factory=list)
    tables: list[list[int]] = Field(default_factory=list)
    labels: dict[str, str] = Field(default_factory=dict)


class Imported(StrictInput):
    max_items: ClassVar[int] = 5_000
    rows: list[str]


class Measured(StrictInput):
    ratio: float


def only_error(model: type[StrictInput], data: Any) -> str:
    with pytest.raises(ValidationError) as raised:
        model.model_validate(data)
    [error] = raised.value.errors()
    return str(error["msg"])


TOO_MANY = f"Value error, An input holds at most {MAX_INPUT_ITEMS} list items and object members in all."


@pytest.mark.parametrize(
    "data",
    [
        pytest.param({"events": [1] * (MAX_INPUT_ITEMS + 1)}, id="a list of the wrong type"),
        pytest.param({"events": ["a"] * (MAX_INPUT_ITEMS + 1)}, id="a list that would be valid"),
        pytest.param({"tables": [["x"] * 40] * 40}, id="lists that are short each, and long together"),
        pytest.param({"labels": {str(n): 1 for n in range(MAX_INPUT_ITEMS + 1)}}, id="an object's members"),
        pytest.param([1] * (MAX_INPUT_ITEMS + 1), id="a list where the input should be"),
    ],
)
def test_an_input_with_more_items_than_the_bound_is_one_error(data: Any) -> None:
    assert only_error(Listed, data) == TOO_MANY


def test_an_input_at_the_bound_is_read() -> None:
    # The object itself has one member (events), so the list holds one less than the bound.
    assert len(Listed.model_validate({"events": ["a"] * (MAX_INPUT_ITEMS - 1)}).events) == MAX_INPUT_ITEMS - 1


def test_a_model_that_takes_long_lists_says_how_long() -> None:
    assert len(Imported.model_validate({"rows": ["a"] * 4_000}).rows) == 4_000
    assert "at most 5000 " in only_error(Imported, {"rows": ["a"] * 5_000})


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_a_number_that_json_cannot_hold_is_refused(value: float) -> None:
    """A JSON reader takes ``NaN`` and ``Infinity``, which are not JSON: a column refuses them, and a response that
    holds one cannot be written (a 500)."""
    assert only_error(Measured, {"ratio": value}) == "Input should be a finite number"


def test_nul_characters_are_refused_wherever_they_are() -> None:
    for data in ({"events": ["a\x00b"]}, {"labels": {"a\x00b": "c"}}, {"labels": {"a": "c\x00"}}):
        assert only_error(Listed, data) == "Value error, Text must not contain NUL characters."


def test_a_request_body_full_of_wrong_items_is_answered_with_one_error() -> None:
    router = APIRouter()

    @router.post("/listed")
    async def listed(body: Listed) -> dict[str, int]:
        return {"events": len(body.events)}

    client = TestClient(build_fastapi(settings=make_settings(), title="t", routers=[router], worker_threads=4))
    response = client.post("/api/v1/listed", json={"events": [1] * 100_000})
    assert response.status_code == 422
    assert [error["msg"] for error in response.json()["errors"]] == [TOO_MANY]
    assert "errors_truncated" not in response.json()
